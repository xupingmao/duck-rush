/**
 * DirPanel —— 可复用的目录/文件列表组件（文件选择器统一内核）
 *
 * 用法：
 *   var panel = new DirPanel(document.getElementById('dirPanel'), {
 *       list: function (dir) { return DuckCgi.apiRequest('/api/csv/browse', { dir: dir }); },
 *       activePath: state.path,
 *       actions: [ ... ] // 可选，默认新建文件/新建文件夹/上一级/刷新
 *   });
 *   panel.on('open', function (e) { loadFile(e.entry.path); });
 *   panel.on('select', function (e) { choose(e.path); }); // selectable: true 时触发
 *   panel.on('newFile', function (e) { createFile(e.dir); });
 *   panel.browse(dir);
 *   panel.setActive(path);
 *
 * 不同后端的 browse 响应可通过 DirPanel.adaptList 归一化为统一结构：
 *   list: DirPanel.adaptList(function (dir) { return ...; })
 *
 * 图标：默认使用内置 SVG（currentColor 描边，自动适配深浅主题）。
 * actions[i].icon 与 icon(entry, isDir) 可返回内置图标名、自定义 <svg> 字符串或纯文本。
 */
(function (global) {
    'use strict';

    /** 内置 SVG 图标路径（24x24 viewBox，线性描边，继承 currentColor）。 */
    var ICONS = {
        newFile: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>' +
            '<path d="M14 2v6h6"/><path d="M12 18v-6"/><path d="M9 15h6"/>',
        newDir: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>' +
            '<path d="M12 11v6"/><path d="M9 14h6"/>',
        folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
        up: '<path d="M12 19V5"/><path d="M5 12l7-7 7 7"/>',
        parent: '<path d="M7 14l-4-4 4-4"/><path d="M3 10h10a7 7 0 0 1 7 7v3"/>',
        refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
        go: '<path d="M5 12h14"/><path d="M13 5l7 7-7 7"/>',
        image: '<rect x="3" y="3" width="18" height="18" rx="2"/>' +
            '<circle cx="8.5" cy="8.5" r="1.5"/><path d="M21 15l-5-5L5 21"/>',
        md: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>' +
            '<path d="M14 2v6h6"/><path d="M8 13h8"/><path d="M8 17h5"/>',
        file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>' +
            '<path d="M14 2v6h6"/>'
    };

    var DEFAULT_ACTIONS = [
        { id: 'newFile', icon: 'newFile', title: '新建文件' },
        { id: 'newDir', icon: 'newDir', title: '新建文件夹' },
        { id: 'up', icon: 'up', title: '上一级', builtin: true },
        { id: 'refresh', icon: 'refresh', title: '刷新', builtin: true }
    ];

    function esc(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    function hasIcon(name) {
        return Object.prototype.hasOwnProperty.call(ICONS, name);
    }

    function iconSvg(paths) {
        return '<svg class="dp-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
            'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" ' +
            'aria-hidden="true" focusable="false">' + paths + '</svg>';
    }

    /** 渲染图标：内置名称转 SVG，自定义 SVG 原样输出，其余按纯文本转义。 */
    function renderIcon(value, cls) {
        if (value === null || value === undefined || value === '') { return ''; }
        var text = String(value);
        var content;
        if (hasIcon(text)) {
            content = iconSvg(ICONS[text]);
        } else if (/^\s*<svg[\s>]/i.test(text)) {
            content = text;
        } else {
            content = esc(text.trim());
        }
        return '<span class="' + cls + '">' + content + '</span>';
    }

    /** 返回路径的父目录，兼容 Windows 反斜杠与 POSIX 斜杠（保留根目录分隔符）。 */
    function parentDir(path) {
        var text = String(path || '').replace(/[\\/]+$/, '');
        var idx = Math.max(text.lastIndexOf('/'), text.lastIndexOf('\\'));
        if (idx < 0) { return ''; }
        var parent = text.slice(0, idx);
        if (/^[A-Za-z]:$/.test(parent)) { return parent + '/'; }
        if (parent === '') { return text.charAt(0) === '\\' ? '\\' : '/'; }
        return parent;
    }

    /** 拼接目录与名称，沿用目录原有分隔符。 */
    function joinPath(dir, name) {
        var clean = String(dir || '').replace(/[\\/]+$/, '');
        if (!clean) { return String(name || ''); }
        var sep = clean.indexOf('\\') >= 0 ? '\\' : '/';
        return clean + sep + String(name || '');
    }

    /** 兼容 snake_case（csv_api）与 camelCase（markdown_api）的目录标记。 */
    function isDirEntry(entry) {
        if (!entry) { return false; }
        if (entry.is_dir !== undefined) { return !!entry.is_dir; }
        if (entry.isDir !== undefined) { return !!entry.isDir; }
        return false;
    }

    /** 返回内置图标名，供 renderIcon 转为 SVG。 */
    function defaultIcon(entry, isDir) {
        if (isDir) { return 'folder'; }
        if (entry && entry.isImage) { return 'image'; }
        if (entry && entry.isMd) { return 'md'; }
        return 'file';
    }

    /** 把各后端 browse 响应归一化为 { dir, parent, entries, truncated }。 */
    function normalizeBrowse(data, options) {
        var opts = options || {};
        var raw = Array.isArray(data) ? { entries: data } : (data || {});
        var dir = typeof raw.dir === 'string' ? raw.dir : '';
        var derived = parentDir(dir);
        var parent = raw.parent !== undefined && raw.parent !== null ? String(raw.parent) : derived;
        if (!parent || parent === dir) { parent = ''; }
        var rawEntries = Array.isArray(raw.entries) ? raw.entries : [];
        var entries = rawEntries.map(function (entry) {
            var item = Object.assign({}, entry || {});
            if (item.is_dir === undefined && item.isDir !== undefined) {
                item.is_dir = !!item.isDir;
            } else if (item.is_dir === undefined && item.isDir === undefined) {
                item.is_dir = !!opts.defaultIsDir;
            }
            if (!item.name && item.path) {
                item.name = String(item.path).split(/[\\/]/).pop();
            }
            if (!item.path && item.name) {
                item.path = joinPath(dir, item.name);
            }
            return item;
        });
        return {
            dir: dir,
            parent: parent,
            entries: entries,
            truncated: !!raw.truncated,
            raw: raw
        };
    }

    /** 包装任意异步 list 回调，统一输出 normalizeBrowse 结构。 */
    function adaptList(listFn, options) {
        return function (dir) {
            return Promise.resolve(listFn(dir)).then(function (data) {
                return normalizeBrowse(data, options);
            });
        };
    }

    /** 判断条目是否属于当前选择模式（dir / file / both）。 */
    function matchesSelectMode(entry, mode) {
        var isDir = isDirEntry(entry);
        if (mode === 'dir') { return isDir; }
        if (mode === 'file') { return !isDir; }
        return true;
    }

    /** 生成目录列表 HTML（纯函数，便于单元测试）。 */
    function buildItemsHtml(data, opts) {
        var options = opts || {};
        var activePath = options.activePath || '';
        var selectedPath = options.selectedPath || '';
        var icon = typeof options.icon === 'function' ? options.icon : defaultIcon;
        var badge = typeof options.badge === 'function' ? options.badge : null;
        var emptyText = options.emptyText || '该目录下没有文件';
        var selectable = !!options.selectable;
        var selectMode = options.selectMode || 'both';
        var selectLabel = options.selectLabel || '选定';
        var resolved = normalizeBrowse(data);
        var dir = resolved.dir;
        var parent = resolved.parent;
        var entries = resolved.entries;
        var html = '<div class="dp-item dp-parent" data-parent="' + esc(parent) + '">' +
            renderIcon('parent', 'dp-item-icon') +
            '<span class="dp-item-name">..  上一级</span></div>';
        for (var i = 0; i < entries.length; i++) {
            var entry = entries[i];
            var isDir = isDirEntry(entry);
            var cls = 'dp-item ' + (isDir ? 'is-dir' : 'is-file') +
                (entry.path === activePath ? ' active' : '') +
                (selectedPath && entry.path === selectedPath ? ' selected' : '');
            var badgeHtml = badge ? (badge(entry, isDir) || '') : '';
            var selectHtml = (selectable && matchesSelectMode(entry, selectMode))
                ? '<button type="button" class="dp-select-btn" data-select="' + esc(entry.path) + '">' +
                    esc(selectLabel) + '</button>'
                : '';
            html += '<div class="' + cls + '" data-path="' + esc(entry.path) +
                '" data-dir="' + (isDir ? '1' : '0') + '" title="' + esc(entry.path) + '">' +
                renderIcon(icon(entry, isDir), 'dp-item-icon') +
                '<span class="dp-item-name">' + esc(entry.name) + '</span>' +
                badgeHtml + selectHtml + '</div>';
        }
        if (!entries.length) {
            html += '<div class="dp-empty">' + esc(emptyText) + '</div>';
        }
        return html;
    }

    function DirPanel(container, options) {
        this.container = typeof container === 'string' ? document.querySelector(container) : container;
        if (!this.container) { throw new Error('DirPanel container not found'); }
        this.options = Object.assign({
            title: '目录',
            list: null,
            activePath: '',
            selectedPath: '',
            actions: DEFAULT_ACTIONS,
            showPath: true,
            showPathInput: false,
            selectable: false,
            selectMode: 'both',
            selectLabel: '选定',
            badge: null,
            autoLoad: true,
            emptyText: '该目录下没有文件'
        }, options || {});
        this.dir = '';
        this.data = null;
        this.requestId = 0;
        this.events = {};
        this.renderShell();
        this.bindEvents();
        if (this.options.autoLoad && typeof this.options.list === 'function') {
            this.browse('');
        }
    }

    DirPanel.prototype.renderShell = function () {
        var actions = this.options.actions || [];
        var buttons = '';
        for (var i = 0; i < actions.length; i++) {
            var iconValue = actions[i].icon !== undefined ? actions[i].icon : actions[i].id;
            buttons += '<button type="button" class="dp-icon-btn" data-action="' + esc(actions[i].id) +
                '" title="' + esc(actions[i].title || actions[i].id) + '">' +
                renderIcon(iconValue, 'dp-icon') + '</button>';
        }
        var pathRow = '';
        if (this.options.showPath) {
            pathRow = this.options.showPathInput
                ? '<div class="dp-path-row"><input class="dp-path-input" type="text" ' +
                    'autocomplete="off" spellcheck="false" placeholder="目录路径" aria-label="目录路径">' +
                    '<button type="button" class="dp-icon-btn" data-action="go" title="进入目录">' +
                    renderIcon('go', 'dp-icon') + '</button></div>'
                : '<div class="dp-path-row"><span class="dp-path">—</span></div>';
        }
        var html = '<div class="dp-root">' +
            '<div class="dp-header"><span class="dp-title">' + esc(this.options.title) + '</span>' + buttons + '</div>' +
            pathRow +
            '<div class="dp-list"></div></div>';
        this.container.innerHTML = html;
        this.root = this.container.querySelector('.dp-root');
        this.pathEl = this.container.querySelector('.dp-path-input') ||
            this.container.querySelector('.dp-path');
        this.listEl = this.container.querySelector('.dp-list');
    };

    DirPanel.prototype.bindEvents = function () {
        var self = this;
        this.root.addEventListener('click', function (e) {
            var selectBtn = e.target.closest('.dp-select-btn');
            if (selectBtn) {
                e.stopPropagation();
                var chosenPath = selectBtn.dataset.select;
                self.setSelected(chosenPath);
                self.trigger('select', { entry: self.findEntry(chosenPath), path: chosenPath });
                return;
            }
            var btn = e.target.closest('.dp-icon-btn');
            if (btn) {
                var actionId = btn.dataset.action;
                var actions = self.options.actions || [];
                if (actionId === 'go' && self.options.showPathInput) {
                    var target = self.pathEl ? self.pathEl.value.trim() : '';
                    if (target) { self.browse(target); }
                    return;
                }
                for (var i = 0; i < actions.length; i++) {
                    if (actions[i].id === actionId) {
                        if (typeof actions[i].handler === 'function') {
                            actions[i].handler.call(self, self.dir);
                        } else if (actionId === 'up') {
                            self.up();
                        } else if (actionId === 'refresh') {
                            self.refresh();
                        } else {
                            self.trigger(actionId, { dir: self.dir });
                        }
                        break;
                    }
                }
                return;
            }
            var item = e.target.closest('.dp-item');
            if (!item) { return; }
            if (item.dataset.parent !== undefined) {
                self.browse(item.dataset.parent);
                return;
            }
            if (item.dataset.dir === '1') {
                self.browse(item.dataset.path);
                return;
            }
            var entry = self.findEntry(item.dataset.path);
            if (self.options.selectable && matchesSelectMode(entry, self.options.selectMode)) {
                self.setSelected(item.dataset.path);
                self.trigger('select', { entry: entry, path: item.dataset.path });
            }
            self.trigger('open', { entry: entry, path: item.dataset.path });
        });
        if (this.options.showPathInput && this.pathEl) {
            this.pathEl.addEventListener('keydown', function (e) {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    var target = self.pathEl.value.trim();
                    if (target) { self.browse(target); }
                }
            });
        }
    };

    DirPanel.prototype.findEntry = function (path) {
        var entries = (this.data && this.data.entries) || [];
        for (var i = 0; i < entries.length; i++) {
            if (entries[i].path === path) { return entries[i]; }
        }
        return { path: path, name: path ? String(path).split(/[\\/]/).pop() : '' };
    };

    DirPanel.prototype.render = function (data) {
        this.data = normalizeBrowse(data);
        this.dir = this.data.dir || '';
        if (this.pathEl) {
            if (this.options.showPathInput) {
                this.pathEl.value = this.dir;
            } else {
                this.pathEl.textContent = this.dir;
            }
            this.pathEl.title = this.dir;
        }
        this.listEl.innerHTML = buildItemsHtml(this.data, {
            activePath: this.options.activePath,
            selectedPath: this.options.selectedPath,
            icon: this.options.icon,
            badge: this.options.badge,
            emptyText: this.options.emptyText,
            selectable: this.options.selectable,
            selectMode: this.options.selectMode,
            selectLabel: this.options.selectLabel
        });
        this.trigger('dir', {
            dir: this.dir, parent: this.data.parent,
            entries: this.data.entries || [], data: this.data
        });
    };

    DirPanel.prototype.browse = function (dir) {
        var self = this;
        if (typeof this.options.list !== 'function') { return Promise.resolve(null); }
        var seq = ++this.requestId;
        return Promise.resolve(this.options.list(dir || '')).then(function (data) {
            if (seq !== self.requestId) { return null; }
            self.render(data);
            return self.data;
        }).catch(function (err) {
            if (seq !== self.requestId) { return null; }
            var message = err && err.message ? err.message : String(err);
            if (self.pathEl && !self.options.showPathInput) { self.pathEl.textContent = dir || '—'; }
            self.listEl.innerHTML = '<div class="dp-empty">读取目录失败: ' + esc(message) + '</div>';
            self.trigger('error', { message: message });
            return null;
        });
    };

    DirPanel.prototype.refresh = function () { return this.browse(this.dir); };
    DirPanel.prototype.up = function () { return this.browse(parentDir(this.dir)); };
    DirPanel.prototype.getDir = function () { return this.dir; };

    DirPanel.prototype.setActive = function (path) {
        this.options.activePath = path || '';
        var items = this.listEl.querySelectorAll('.dp-item[data-path]');
        for (var i = 0; i < items.length; i++) {
            items[i].classList.toggle('active', items[i].dataset.path === this.options.activePath);
        }
    };

    DirPanel.prototype.setSelected = function (path) {
        this.options.selectedPath = path || '';
        var items = this.listEl.querySelectorAll('.dp-item[data-path]');
        for (var i = 0; i < items.length; i++) {
            items[i].classList.toggle('selected', items[i].dataset.path === this.options.selectedPath);
        }
    };

    DirPanel.prototype.on = function (event, callback) {
        if (!this.events[event]) { this.events[event] = []; }
        this.events[event].push(callback);
        return this;
    };

    DirPanel.prototype.off = function (event, callback) {
        if (!this.events[event]) { return this; }
        if (!callback) { delete this.events[event]; }
        else {
            this.events[event] = this.events[event].filter(function (fn) { return fn !== callback; });
        }
        return this;
    };

    DirPanel.prototype.trigger = function (event, payload) {
        var callbacks = this.events[event] || [];
        for (var i = 0; i < callbacks.length; i++) {
            callbacks[i].call(this, Object.assign({ type: event, target: this }, payload || {}));
        }
    };

    DirPanel.prototype.destroy = function () {
        this.requestId++;
        this.events = {};
        this.container.innerHTML = '';
        this.root = this.pathEl = this.listEl = this.data = null;
    };

    DirPanel.ICONS = ICONS;
    DirPanel.icon = function (name) { return hasIcon(name) ? iconSvg(ICONS[name]) : ''; };
    DirPanel.renderIcon = renderIcon;
    DirPanel.parentDir = parentDir;
    DirPanel.joinPath = joinPath;
    DirPanel.isDirEntry = isDirEntry;
    DirPanel.defaultIcon = defaultIcon;
    DirPanel.normalizeBrowse = normalizeBrowse;
    DirPanel.adaptList = adaptList;
    DirPanel.matchesSelectMode = matchesSelectMode;
    DirPanel.buildItemsHtml = buildItemsHtml;
    DirPanel.DEFAULT_ACTIONS = DEFAULT_ACTIONS;

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = DirPanel;
    } else if (typeof global !== 'undefined') {
        global.DirPanel = DirPanel;
    }
})(typeof window !== 'undefined' ? window : globalThis);
