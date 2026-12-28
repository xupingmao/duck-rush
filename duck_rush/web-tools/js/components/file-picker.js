/**
 * FilePicker —— 基于 DirPanel 的弹窗式文件/目录选择器
 *
 * 用法：
 *   var picker = new FilePicker({
 *       title: '选择 LevelDB 目录',
 *       mode: 'dir',                  // 'dir' | 'file' | 'both'，默认 'dir'
 *       list: function (dir) {        // 返回后端 browse 数据，自动归一化
 *           return DuckCgi.call({ script: 'leveldb_api.py', method: 'GET',
 *                                 query: { action: 'browse', path: dir } });
 *       },
 *       confirmText: '选择当前目录',
 *       extra: {
 *           html: '<input id="newName">...',
 *           onMount: function (root, picker) { ... }
 *       }
 *   });
 *   picker.open(initialPath).then(function (path) { if (path) { ... } });
 *
 * 依赖：先引入 components/dir-panel.js、css/dir-panel.css、css/file-picker.css。
 */
(function (global) {
    'use strict';

    var DirPanel = (typeof module !== 'undefined' && module.exports)
        ? require('./dir-panel.js')
        : global.DirPanel;

    function esc(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    /** 生成弹窗骨架 HTML（纯函数，便于单元测试）。 */
    function buildDialogHtml(options) {
        var opts = options || {};
        var title = opts.title || '选择路径';
        var confirmText = opts.confirmText || '确定';
        var extraHtml = (opts.extra && opts.extra.html) ? opts.extra.html : '';
        return '<div class="fp-overlay" hidden>' +
            '<div class="fp-dialog" role="dialog" aria-modal="true" aria-labelledby="fpTitle">' +
            '<div class="fp-head">' +
            '<h2 class="fp-title" id="fpTitle">' + esc(title) + '</h2>' +
            '<button type="button" class="fp-close" data-action="close" aria-label="关闭">✕</button>' +
            '</div>' +
            '<div class="fp-body">' +
            '<div class="fp-dir-panel"></div>' +
            (extraHtml ? '<div class="fp-extra">' + extraHtml + '</div>' : '') +
            '</div>' +
            '<div class="fp-foot">' +
            '<span class="fp-selection"></span>' +
            '<div class="fp-actions">' +
            '<button type="button" class="fp-btn" data-action="cancel">取消</button>' +
            '<button type="button" class="fp-btn primary" data-action="confirm">' + esc(confirmText) + '</button>' +
            '</div></div>' +
            '</div></div>';
    }

    function FilePicker(options) {
        this.options = Object.assign({
            title: '选择路径',
            mode: 'dir',
            list: null,
            listOptions: null,
            confirmText: '确定',
            selectLabel: '选定',
            confirmOnSelect: true,
            badge: null,
            icon: null,
            emptyText: '该目录下没有可选条目',
            extra: null,
            onSelect: null
        }, options || {});
        this.resolvePending = null;
        this.currentDir = '';
        this.selectedPath = '';
        this.isOpen = false;

        var host = typeof this.options.container === 'string'
            ? document.querySelector(this.options.container)
            : this.options.container;
        this.host = host || document.body;
        this.host.insertAdjacentHTML('beforeend', buildDialogHtml(this.options));
        this.overlay = this.host.lastElementChild;
        this.dialog = this.overlay.querySelector('.fp-dialog');
        this.extraEl = this.overlay.querySelector('.fp-extra');
        this.selectionEl = this.overlay.querySelector('.fp-selection');
        this.confirmBtn = this.overlay.querySelector('[data-action="confirm"]');

        var self = this;
        this.panel = new DirPanel(this.overlay.querySelector('.fp-dir-panel'), {
            title: '',
            actions: [
                { id: 'up', icon: 'up', title: '上一级', builtin: true },
                { id: 'refresh', icon: 'refresh', title: '刷新', builtin: true }
            ],
            showPathInput: true,
            selectable: true,
            selectMode: this.options.mode,
            selectLabel: this.options.selectLabel,
            badge: this.options.badge,
            icon: this.options.icon,
            emptyText: this.options.emptyText,
            autoLoad: false,
            list: typeof this.options.list === 'function'
                ? DirPanel.adaptList(this.options.list, this.options.listOptions)
                : null
        });

        this.panel.on('dir', function (e) {
            self.currentDir = e.dir || '';
            if (!self.selectedPath) { self.updateSelection(); }
        });
        this.panel.on('select', function (e) {
            self.selectedPath = e.path || '';
            self.updateSelection();
            if (typeof self.options.onSelect === 'function') {
                self.options.onSelect(self.selectedPath, e.entry);
            }
            if (self.options.confirmOnSelect) { self.close(self.selectedPath); }
        });
        this.panel.on('error', function (e) {
            self.selectionEl.textContent = e.message || '读取目录失败';
        });

        this.overlay.addEventListener('click', function (e) {
            if (e.target === self.overlay) { self.close(null); return; }
            var action = e.target.closest('[data-action]');
            if (!action) { return; }
            var id = action.dataset.action;
            if (id === 'close' || id === 'cancel') { self.close(null); }
            else if (id === 'confirm') { self.close(self.getConfirmPath()); }
        });
        this.onKeyDown = function (e) {
            if (e.key === 'Escape' && self.isOpen) { self.close(null); }
        };
        document.addEventListener('keydown', this.onKeyDown);

        if (this.options.extra && typeof this.options.extra.onMount === 'function') {
            this.options.extra.onMount(this.extraEl, this);
        }
        this.updateSelection();
    }

    /** 当前所在目录。 */
    FilePicker.prototype.getCurrentDir = function () { return this.currentDir; };

    /** 当前选中的文件或目录（仅高亮，尚未提交）。 */
    FilePicker.prototype.getSelectedPath = function () { return this.selectedPath; };

    /** 「确定」按钮应提交的路径。 */
    FilePicker.prototype.getConfirmPath = function () {
        var mode = this.options.mode;
        if (mode === 'dir') { return this.currentDir || null; }
        if (mode === 'file') { return this.selectedPath || null; }
        return this.selectedPath || this.currentDir || null;
    };

    FilePicker.prototype.updateSelection = function () {
        var path = this.getConfirmPath();
        this.selectionEl.textContent = path ? ('当前选择: ' + path) : '';
        this.selectionEl.title = path || '';
        this.confirmBtn.disabled = !path;
    };

    /** 打开选择器，返回 Promise<string|null>；取消或关闭时 resolve(null)。 */
    FilePicker.prototype.open = function (initialPath) {
        var self = this;
        if (this.isOpen) { this.close(null); }
        this.isOpen = true;
        this.selectedPath = '';
        this.currentDir = '';
        this.overlay.hidden = false;
        this.updateSelection();
        return new Promise(function (resolve) {
            self.resolvePending = resolve;
            self.panel.browse(initialPath || '').then(function () {
                if (!self.isOpen) { return; }
                self.currentDir = self.panel.getDir();
                self.updateSelection();
            });
        });
    };

    /** 关闭选择器并提交路径；未打开时静默返回。 */
    FilePicker.prototype.close = function (path) {
        if (!this.isOpen) { return; }
        this.isOpen = false;
        this.overlay.hidden = true;
        var resolve = this.resolvePending;
        this.resolvePending = null;
        this.selectedPath = '';
        if (resolve) { resolve(path || null); }
    };

    /** 刷新当前目录列表。 */
    FilePicker.prototype.refresh = function () { return this.panel.refresh(); };

    /** 销毁弹窗与事件监听。 */
    FilePicker.prototype.destroy = function () {
        this.close(null);
        document.removeEventListener('keydown', this.onKeyDown);
        this.panel.destroy();
        if (this.overlay.parentNode) { this.overlay.parentNode.removeChild(this.overlay); }
        this.overlay = this.dialog = this.extraEl = this.selectionEl = this.confirmBtn = null;
    };

    FilePicker.buildDialogHtml = buildDialogHtml;
    FilePicker.normalizeBrowse = DirPanel.normalizeBrowse;
    FilePicker.adaptList = DirPanel.adaptList;
    FilePicker.joinPath = DirPanel.joinPath;
    FilePicker.parentDir = DirPanel.parentDir;
    FilePicker.matchesSelectMode = DirPanel.matchesSelectMode;
    FilePicker.DirPanel = DirPanel;

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = FilePicker;
    } else if (typeof global !== 'undefined') {
        global.FilePicker = FilePicker;
    }
})(typeof window !== 'undefined' ? window : globalThis);
