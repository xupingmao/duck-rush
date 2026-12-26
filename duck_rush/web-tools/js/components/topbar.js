/**
 * Topbar —— 可复用的顶部工具栏组件（以 Markdown 编辑器 md-topbar 为基础）
 *
 * 用法：
 *   var topbar = new Topbar(document.getElementById('mdTopbar'), {
 *       brand: '📝 Markdown',
 *       items: [
 *           { id: 'mdFileName', text: '未打开文件' }
 *       ],
 *       actions: [
 *           { id: 'btnEdit', text: '编辑' },
 *           { id: 'btnPreview', text: '预览', active: true },
 *           { id: 'btnSave', text: '保存', variant: 'primary' }
 *       ]
 *   });
 *   topbar.on('action', function (e) { if (e.id === 'btnSave') save(); });
 *   topbar.setText('mdFileName', 'demo.md');
 *   topbar.setVisible('csvDirty', true);
 *   topbar.setActive('btnEdit');
 *
 * items[i]: { id?, text, variant?: chip|subtitle|badge|text, tone?: warn, title?, hidden?, className? }
 * actions[i]: { id?, text, title?, variant?: default|primary|active|ghost,
 *               standalone?: boolean, disabled?: boolean, hidden?: boolean,
 *               className?, onClick? }
 * 所有 id 均直接落在生成的 DOM 上，宿主原有 byId('...') 逻辑无需改动。
 *
 * 静态页面声明式接入（加载后自动初始化所有 [data-topbar]，与 Bootstrap 5 一致采用分层合并）：
 *   优先级：默认值 < data-topbar (JSON) < data-topbar-* (单独属性) < JS options
 *   <div data-topbar
 *        data-topbar-brand="🦆 Web工具索引"
 *        data-topbar-subtitle="Duck Rush 项目的 Web 工具集合"></div>
 *   <div data-topbar='{"brand":"Duck日历","actions":[...]}' data-topbar-flush></div>
 *
 * 常用属性：data-topbar-brand / data-topbar-subtitle / data-topbar-flush /
 *           data-topbar-class-name（其余 options 字段按 kebab-case → camelCase 映射，
 *           items / actions 或 JSON 值属性以 JSON 字符串解析）。
 */
(function (global) {
    'use strict';

    function esc(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    var ITEM_CLASSES = {
        chip: 'tb-chip',
        subtitle: 'tb-subtitle',
        badge: 'tb-badge',
        text: 'tb-text'
    };

    var ACTION_VARIANTS = {
        default: '',
        primary: 'primary',
        active: 'active',
        ghost: 'ghost'
    };

    /** 渲染品牌右侧的信息项（纯函数，便于 Node 单测）。 */
    function buildItemHtml(item) {
        var cfg = item || {};
        var variant = Object.prototype.hasOwnProperty.call(ITEM_CLASSES, cfg.variant) ? cfg.variant : 'chip';
        var cls = ITEM_CLASSES[variant];
        if (cfg.tone) { cls += ' ' + cfg.tone; }
        if (cfg.className) { cls += ' ' + cfg.className; }
        var attrs = ' class="' + esc(cls) + '"';
        if (cfg.id) { attrs = ' id="' + esc(cfg.id) + '"' + attrs; }
        if (cfg.title) { attrs += ' title="' + esc(cfg.title) + '"'; }
        if (cfg.hidden) { attrs += ' hidden'; }
        return '<span' + attrs + '>' + esc(cfg.text) + '</span>';
    }

    /** 渲染操作按钮（纯函数，便于 Node 单测）。 */
    function buildActionHtml(action) {
        var cfg = action || {};
        var variant = Object.prototype.hasOwnProperty.call(ACTION_VARIANTS, cfg.variant) ? cfg.variant : 'default';
        var cls = 'tb-btn';
        if (ACTION_VARIANTS[variant]) { cls += ' ' + ACTION_VARIANTS[variant]; }
        if (cfg.standalone) { cls += ' standalone-only'; }
        if (cfg.className) { cls += ' ' + cfg.className; }
        var attrs = ' type="button" class="' + esc(cls) + '"';
        if (cfg.id) { attrs = ' id="' + esc(cfg.id) + '"' + attrs; }
        if (cfg.title) { attrs += ' title="' + esc(cfg.title) + '"'; }
        if (cfg.disabled) { attrs += ' disabled'; }
        if (cfg.hidden) { attrs += ' hidden'; }
        return '<button' + attrs + '>' + esc(cfg.text) + '</button>';
    }

    /** 渲染整个 topbar 结构（纯函数，便于 Node 单测）。 */
    function buildTopbarHtml(options) {
        var opts = options || {};
        var cls = 'tb-root' + (opts.className ? ' ' + opts.className : '');
        var items = (opts.items || []).map(buildItemHtml).join('');
        var actions = (opts.actions || []).map(buildActionHtml).join('');
        return '<header class="' + esc(cls) + '" role="banner">' +
            '<div class="tb-lead"><span class="tb-brand">' + esc(opts.brand) + '</span>' + items + '</div>' +
            '<span class="tb-spacer"></span>' +
            '<div class="tb-actions">' + actions + '</div>' +
            '</header>';
    }

    function findById(root, id) {
        if (!id || !root) { return null; }
        var escaped = String(id).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
        return root.querySelector('[id="' + escaped + '"]');
    }

    function Topbar(container, options) {
        this.container = typeof container === 'string' ? document.querySelector(container) : container;
        if (!this.container) { throw new Error('Topbar container not found'); }
        this.options = options || {};
        this.events = {};
        this.container.innerHTML = buildTopbarHtml(this.options);
        this.root = this.container.querySelector('.tb-root');
        this.items = {};
        this.buttons = {};
        var self = this;

        (this.options.items || []).forEach(function (item) {
            if (item && item.id) { self.items[item.id] = findById(self.root, item.id); }
        });
        (this.options.actions || []).forEach(function (action) {
            if (action && action.id) { self.buttons[action.id] = findById(self.root, action.id); }
        });

        this._onClick = function (e) {
            var btn = e.target && e.target.closest ? e.target.closest('.tb-btn') : null;
            if (!btn || !self.root.contains(btn)) { return; }
            var id = btn.id;
            var actions = self.options.actions || [];
            for (var i = 0; i < actions.length; i++) {
                if (actions[i] && (actions[i].id === id || actions[i].text === btn.textContent)) {
                    if (typeof actions[i].onClick === 'function') {
                        actions[i].onClick.call(self, { id: id, button: btn });
                    }
                    break;
                }
            }
            self.trigger('action', { id: id, button: btn });
        };
        this.root.addEventListener('click', this._onClick);
    }

    Topbar.prototype.getItem = function (id) { return this.items[id] || null; };
    Topbar.prototype.getButton = function (id) { return this.buttons[id] || null; };

    Topbar.prototype.setText = function (id, text) {
        var el = this.getItem(id) || this.getButton(id);
        if (el) { el.textContent = text === null || text === undefined ? '' : String(text); }
        return this;
    };

    Topbar.prototype.setVisible = function (id, visible) {
        var el = this.getItem(id) || this.getButton(id);
        if (el) { el.hidden = !visible; }
        return this;
    };

    Topbar.prototype.setDisabled = function (id, disabled) {
        var el = this.getButton(id);
        if (el) { el.disabled = !!disabled; }
        return this;
    };

    Topbar.prototype.setActive = function (id) {
        var btns = this.root.querySelectorAll('.tb-btn');
        for (var i = 0; i < btns.length; i++) { btns[i].classList.remove('active'); }
        var target = this.getButton(id);
        if (target) { target.classList.add('active'); }
        return this;
    };

    Topbar.prototype.on = function (event, callback) {
        if (!this.events[event]) { this.events[event] = []; }
        this.events[event].push(callback);
        return this;
    };

    Topbar.prototype.off = function (event, callback) {
        if (!this.events[event]) { return this; }
        if (!callback) { delete this.events[event]; }
        else {
            this.events[event] = this.events[event].filter(function (fn) { return fn !== callback; });
        }
        return this;
    };

    Topbar.prototype.trigger = function (event, payload) {
        var callbacks = this.events[event] || [];
        for (var i = 0; i < callbacks.length; i++) {
            callbacks[i].call(this, Object.assign({ type: event, target: this }, payload || {}));
        }
        return this;
    };

    Topbar.prototype.destroy = function () {
        this.root.removeEventListener('click', this._onClick);
        this.events = {};
        this.items = {};
        this.buttons = {};
        this.container.innerHTML = '';
        this.root = this.container = null;
    };

    Topbar.create = function (container, options) { return new Topbar(container, options); };

    function warn(message, err) {
        if (typeof console !== 'undefined' && console.warn) {
            console.warn('[Topbar] ' + message, err || '');
        }
    }

    function parseJsonOption(name, raw, fallback) {
        try {
            var parsed = JSON.parse(raw);
            return parsed === null ? fallback : parsed;
        } catch (e) {
            warn('invalid JSON in ' + name + ': ' + raw, e);
            return fallback;
        }
    }

    function toCamel(key) {
        return key.replace(/-([a-z])/g, function (_, c) { return c.toUpperCase(); });
    }

    function setFlushClass(options, enabled) {
        var tokens = String(options.className || '').split(/\s+/).filter(Boolean)
            .filter(function (v) { return v !== 'tb-flush'; });
        if (enabled) { tokens.push('tb-flush'); }
        if (tokens.length) { options.className = tokens.join(' '); }
        else { delete options.className; }
    }

    /**
     * 从挂载点属性组装 options（纯函数，便于 Node 单测）。
     * 分层合并：data-topbar JSON < data-topbar-* 单独属性；JS 构造参数优先级最高。
     */
    function optionsFromAttributes(node) {
        if (!node || typeof node.getAttribute !== 'function') { return {}; }
        var raw = node.getAttribute('data-topbar');
        var options = {};
        if (raw) {
            var parsed = parseJsonOption('data-topbar', raw, {});
            if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) { options = parsed; }
            else { warn('data-topbar expects a JSON object'); }
        }

        var attrs = node.attributes || [];
        var subtitle = null;
        var flush = null;
        for (var i = 0; i < attrs.length; i++) {
            var name = attrs[i].name;
            if (name.indexOf('data-topbar-') !== 0) { continue; }
            var key = name.slice('data-topbar-'.length);
            var value = attrs[i].value;
            if (key === 'flush') {
                flush = value !== 'false' && value !== '0';
                continue;
            }
            var camel = toCamel(key);
            if (camel === 'class') { camel = 'className'; }
            if (camel === 'subtitle') { subtitle = value; continue; }
            if (camel === 'items' || camel === 'actions') {
                var arr = parseJsonOption(name, value, []);
                options[camel] = Array.isArray(arr) ? arr : [];
            } else if (/^[{[]/.test(String(value).trim())) {
                options[camel] = parseJsonOption(name, value, value);
            } else {
                options[camel] = value;
            }
        }

        if (subtitle !== null && subtitle !== undefined) {
            var items = Array.isArray(options.items) ? options.items.slice() : [];
            var found = -1;
            for (var j = 0; j < items.length; j++) {
                if (items[j] && items[j].variant === 'subtitle') { found = j; break; }
            }
            var sub = { text: subtitle, variant: 'subtitle' };
            if (found >= 0) { items[found] = Object.assign({}, items[found], sub); }
            else { items.unshift(sub); }
            options.items = items;
        }
        if (flush !== null) { setFlushClass(options, flush); }
        return options;
    }

    /** 声明式初始化所有带 data-topbar 的挂载点（与 Tabs.initAll 风格一致）。 */
    Topbar.initAll = function () {
        if (typeof document === 'undefined') { return []; }
        var nodes = document.querySelectorAll('[data-topbar]');
        var instances = [];
        for (var i = 0; i < nodes.length; i++) {
            var node = nodes[i];
            var instance = new Topbar(node, optionsFromAttributes(node));
            node._topbarInstance = instance;
            instances.push(instance);
        }
        return instances;
    };

    Topbar.escapeHtml = esc;
    Topbar.buildItemHtml = buildItemHtml;
    Topbar.buildActionHtml = buildActionHtml;
    Topbar.buildTopbarHtml = buildTopbarHtml;
    Topbar.optionsFromAttributes = optionsFromAttributes;

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = Topbar;
    } else if (typeof global !== 'undefined') {
        global.Topbar = Topbar;
    }

    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', Topbar.initAll);
        } else {
            Topbar.initAll();
        }
    }
})(typeof window !== 'undefined' ? window : globalThis);
