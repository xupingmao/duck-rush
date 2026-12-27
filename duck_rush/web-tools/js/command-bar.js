/**
 * CommandBar —— 工具中心底部命令栏
 *
 * 支持通过命令/页面名/ID/路径快速切换 iframe 页面：
 *   :help          查看命令帮助
 *   :list          列出所有页面
 *   :home          回到首页
 *   :back          返回上一页
 *   :open <路径>   直接打开指定页面路径或 URL
 *   :clear         清空输入与提示
 *   markdown       直接匹配并打开页面（也支持模糊搜索后 ↑↓ + Enter 选择）
 *
 * 快捷键：/ 或 Ctrl+K（Mac 为 Cmd+K）聚焦命令栏，↑↓ 选择建议，Esc 关闭。
 * 纯逻辑函数与 CommandBar 同时通过 module.exports / window.CommandBar 导出，便于 Node 单测。
 */
(function (global) {
    'use strict';

    var COMMAND_ALIASES = {
        '?': 'help',
        'h': 'help',
        'ls': 'list',
        'o': 'open',
        'q': 'clear'
    };

    var BUILTIN_COMMANDS = [
        { command: 'help', name: ':help', description: '显示命令帮助与用法示例', icon: '❓', aliases: ['?', 'h'] },
        { command: 'list', name: ':list', description: '列出所有可快速切换的页面', icon: '📋', aliases: ['ls'] },
        { command: 'home', name: ':home', description: '回到首页（工具索引）', icon: '🏠', aliases: [] },
        { command: 'back', name: ':back', description: '返回上一个页面', icon: '↩️', aliases: [] },
        { command: 'open', name: ':open <路径>', description: '直接打开指定页面路径或 URL', icon: '🔗', aliases: ['o'] },
        { command: 'clear', name: ':clear', description: '清空命令输入与提示', icon: '🧹', aliases: ['q'] }
    ];

    var HELP_EXAMPLES = [
        { kind: 'text', icon: '💡', name: 'markdown', group: '示例', description: '按页面名 / ID / 路径切换页面' },
        { kind: 'text', icon: '💡', name: 'json', group: '示例', description: '多个匹配时用 ↑↓ 选择，回车打开' },
        { kind: 'text', icon: '💡', name: ':open pages/timestamp.html', group: '示例', description: '直接打开配置外的页面路径' }
    ];

    function esc(value) {
        return String(value === null || value === undefined ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    }

    /** 渲染菜单图标：内联 SVG 原样输出，其余按纯文本转义。 */
    function renderIcon(value) {
        var text = String(value === null || value === undefined ? '' : value);
        if (/^\s*<svg[\s>]/i.test(text)) { return text; }
        return esc(text);
    }

    /** 解析命令：允许可选的 : 或 > 前缀，拆出命令词与参数 */
    function parseCommand(raw) {
        var text = String(raw === null || raw === undefined ? '' : raw).trim();
        var hasPrefix = /^[:>]\s*/.test(text);
        var body = text.replace(/^[:>]\s*/, '').trim();
        var space = body.search(/\s/);
        var command = (space === -1 ? body : body.slice(0, space)).toLowerCase();
        var args = space === -1 ? '' : body.slice(space).trim();
        return { raw: text, body: body, hasPrefix: hasPrefix, command: command, args: args };
    }

    /** 从 URL 提取文件名与去扩展名后的名字 */
    function baseName(url) {
        var clean = String(url || '').split(/[?#]/)[0];
        var parts = clean.split(/[\\/]/);
        var file = parts[parts.length - 1] || '';
        return { file: file, stem: file.replace(/\.[^.]+$/, '') };
    }

    function isSubsequence(query, text) {
        var qi = 0;
        for (var ti = 0; ti < text.length && qi < query.length; ti++) {
            if (text.charAt(ti) === query.charAt(qi)) { qi++; }
        }
        return qi === query.length;
    }

    /** 单个字段的匹配评分：完全匹配 > 前缀 > 子串 > 子序列 */
    function scoreText(query, text) {
        if (!query || !text) { return 0; }
        var q = String(query).toLowerCase().trim();
        var t = String(text).toLowerCase().trim();
        if (!q || !t) { return 0; }
        if (t === q) { return 120; }
        if (t.indexOf(q) === 0) { return 85; }
        if (t.indexOf(q) !== -1) { return 60; }
        if (isSubsequence(q, t)) { return 35; }
        return 0;
    }

    /** 把 menuConfig 扁平化为可检索的页面索引（含 tab / children 及导航选择器） */
    function buildPageIndex(menuConfig) {
        var entries = [];

        function pushEntry(entry) {
            var base = baseName(entry.url);
            var aliases = (entry.aliases || []).slice();
            [entry.id, base.stem].forEach(function (alias) {
                if (alias && aliases.indexOf(alias) === -1) { aliases.push(alias); }
            });
            entry.aliases = aliases;
            entry.keywords = [entry.name, entry.id, entry.url, base.file, base.stem, entry.group, entry.description]
                .concat(aliases)
                .filter(Boolean)
                .map(function (s) { return String(s).toLowerCase(); });
            entries.push(entry);
        }

        function addItem(item, parent, navSelector) {
            if (item.children && item.children.length) {
                item.children.forEach(function (child) {
                    addItem(child, item, '#' + child.id + ' a');
                });
            }
            if (item.tabs && item.tabs.length) {
                item.tabs.forEach(function (tab, index) {
                    var tabInfo = Object.assign({}, tab, { index: index });
                    pushEntry({
                        id: tab.id || (item.id + '-tab-' + index),
                        name: tab.name,
                        url: tab.url,
                        group: parent ? parent.name : item.name,
                        description: tab.description || '',
                        icon: tab.icon || item.icon || '⚙️',
                        aliases: tab.aliases || [],
                        menuItem: item,
                        tabInfo: tabInfo,
                        navSelector: navSelector || ('#nav-' + item.id),
                        target: tab.target || item.target
                    });
                });
            } else if (!item.children && item.url) {
                pushEntry({
                    id: item.id,
                    name: item.name,
                    url: item.url,
                    group: parent ? parent.name : '',
                    description: item.description || '',
                    icon: item.icon || '⚙️',
                    aliases: item.aliases || [],
                    menuItem: item,
                    tabInfo: null,
                    navSelector: navSelector || ('#nav-' + item.id),
                    target: item.target
                });
            }
        }

        (menuConfig || []).forEach(function (item) { addItem(item, null, null); });
        return entries;
    }

    function findEntryByUrl(entries, url) {
        var target = String(url || '').trim();
        if (!target) { return null; }
        var decoded = target;
        try { decoded = decodeURIComponent(target); } catch (e) {}
        for (var i = 0; i < entries.length; i++) {
            if (entries[i].url === target || entries[i].url === decoded) { return entries[i]; }
        }
        return null;
    }

    /** 把 iframe 内绝对地址规范化为工具中心统一的相对页面路径（pages/...），跨域或非工具页返回 null */
    function normalizeFrameUrl(frameHref, shellHref) {
        if (!frameHref || !shellHref) { return null; }
        try {
            var base = new URL(shellHref);
            var resolved = new URL(frameHref, base);
            if (resolved.origin !== base.origin) { return null; }
            var shellDir = base.pathname.slice(0, base.pathname.lastIndexOf('/') + 1);
            if (resolved.pathname.indexOf(shellDir) !== 0) { return null; }
            // 剥离免登录 token，避免 iframe 子页 URL 与外壳历史状态不一致
            var search = resolved.search;
            if (/[?&]token=/.test(search)) {
                var params = new URLSearchParams(search);
                params.delete('token');
                var left = params.toString();
                search = left ? '?' + left : '';
            }
            var rel = decodeURI(resolved.pathname.slice(shellDir.length) + search + resolved.hash);
            return rel.indexOf('pages/') === 0 ? rel : null;
        } catch (e) {
            return null;
        }
    }

    function scoreEntry(entry, query) {
        var q = String(query || '').toLowerCase().trim();
        if (!q) { return 1; }
        var base = baseName(entry.url);
        var fields = [entry.name, entry.id, entry.url, base.file, base.stem].concat(entry.aliases || []);
        var best = 0;
        for (var i = 0; i < fields.length; i++) {
            best = Math.max(best, scoreText(q, fields[i]));
        }
        var groupScore = scoreText(q, entry.group);
        if (groupScore) { best = Math.max(best, Math.min(groupScore, 55)); }
        if (scoreText(q, entry.description)) { best = Math.max(best, 15); }
        return best;
    }

    function pageSuggestion(entry, score) {
        var item = {
            kind: 'page',
            icon: entry.icon || '⚙️',
            name: entry.name,
            group: entry.group || '',
            description: entry.description || '',
            url: entry.url,
            raw: entry.name,
            entry: entry
        };
        if (score !== undefined) { item.score = score; }
        return item;
    }

    function commandSuggestion(cmd) {
        return {
            kind: 'command',
            icon: cmd.icon,
            name: cmd.name,
            group: '命令',
            description: cmd.description,
            url: '',
            raw: ':' + cmd.command,
            insert: cmd.command === 'open' ? ':open ' : ':' + cmd.command,
            command: cmd.command
        };
    }

    /** 返回按相关度排序的页面建议 */
    function matchPages(entries, query, limit) {
        var max = limit || 8;
        var q = String(query || '').toLowerCase().trim();
        var scored = [];
        (entries || []).forEach(function (entry, index) {
            var score = scoreEntry(entry, q);
            if (score > 0) { scored.push({ entry: entry, score: score, index: index }); }
        });
        scored.sort(function (a, b) { return b.score - a.score || a.index - b.index; });
        return scored.slice(0, max).map(function (s) { return pageSuggestion(s.entry, s.score); });
    }

    function matchCommands(query) {
        var q = String(query || '').toLowerCase().trim().replace(/^[:>]\s*/, '');
        var scored = [];
        BUILTIN_COMMANDS.forEach(function (cmd, index) {
            var best = q ? scoreText(q, cmd.command) : 1;
            (cmd.aliases || []).forEach(function (alias) { best = Math.max(best, q ? scoreText(q, alias) : 1); });
            if (q) { best = Math.max(best, scoreText(q, cmd.name)); }
            if (best > 0) { scored.push({ cmd: cmd, score: best, index: index }); }
        });
        scored.sort(function (a, b) { return b.score - a.score || a.index - b.index; });
        return scored.map(function (s) { return commandSuggestion(s.cmd); });
    }

    /** 根据输入与模式生成建议列表 */
    function getSuggestions(entries, raw, options) {
        var opts = options || {};
        if (opts.mode === 'help') {
            return BUILTIN_COMMANDS.map(commandSuggestion).concat(HELP_EXAMPLES);
        }
        if (opts.mode === 'list') {
            return (entries || []).slice(0, opts.limit || 100).map(function (e) { return pageSuggestion(e); });
        }
        if (opts.mode === 'history') {
            return (opts.history || []).map(function (rawCmd) {
                return {
                    kind: 'history', icon: '🕘', name: rawCmd, group: '最近命令',
                    description: '回车再次执行', url: '', raw: rawCmd
                };
            });
        }

        var parsed = parseCommand(raw);
        var q = parsed.body.toLowerCase();
        var items = [];

        if (!q) {
            var history = (opts.history || []).slice(0, 5);
            items = items.concat(history.map(function (rawCmd) {
                return {
                    kind: 'history', icon: '🕘', name: rawCmd, group: '最近命令',
                    description: '回车再次执行', url: '', raw: rawCmd
                };
            }));
            return items.concat(matchCommands('')).concat(matchPages(entries, '', 4));
        }
        if (parsed.hasPrefix) {
            items = items.concat(matchCommands(q));
        } else {
            // 无前缀时只把完整命令名/别名视作命令，避免普通关键词误触发
            BUILTIN_COMMANDS.forEach(function (cmd) {
                var names = [cmd.command].concat(cmd.aliases || []);
                if (names.some(function (n) { return n === q; })) { items.push(commandSuggestion(cmd)); }
            });
        }
        return items.concat(matchPages(entries, q, opts.limit || 8));
    }

    /** 精确解析命令；无法唯一确定时返回 suggest 交由用户选择 */
    function resolveCommand(raw, entries) {
        var parsed = parseCommand(raw);
        if (!parsed.body) { return { type: 'empty' }; }

        var cmd = parsed.command;
        var canonical = COMMAND_ALIASES[cmd] || cmd;
        var isKnownCommand = BUILTIN_COMMANDS.some(function (c) { return c.command === canonical; });
        if (parsed.hasPrefix || isKnownCommand) {
            if (canonical === 'help') { return { type: 'help' }; }
            if (canonical === 'list') { return { type: 'list' }; }
            if (canonical === 'home') { return { type: 'home' }; }
            if (canonical === 'back') { return { type: 'back' }; }
            if (canonical === 'clear') { return { type: 'clear' }; }
            if (canonical === 'open') {
                if (!parsed.args) { return { type: 'error', message: '用法：:open <页面路径或 URL>' }; }
                return { type: 'open', url: parsed.args };
            }
        }

        // 优先按配置中的精确标识匹配（保证 tab 激活态与历史记录正确）
        var q = parsed.body.toLowerCase();
        var exact = (entries || []).filter(function (entry) {
            return [entry.name, entry.id, entry.url, baseName(entry.url).file, baseName(entry.url).stem]
                .concat(entry.aliases || [])
                .some(function (field) { return String(field || '').toLowerCase() === q; });
        });
        if (exact.length > 0) { return { type: 'page', entry: exact[0] }; }

        if (/^(https?:\/\/|pages\/|\/api\/|\/)/i.test(parsed.body)) {
            return { type: 'open', url: parsed.body };
        }

        var matches = matchPages(entries, parsed.body, 10);
        if (matches.length === 1 && matches[0].score >= 60) {
            return { type: 'page', entry: matches[0].entry };
        }
        if (matches.length > 0) { return { type: 'suggest', items: matches }; }
        return { type: 'error', message: '未找到匹配页面：' + parsed.body + '（输入 :help 查看用法）' };
    }

    /** 命令栏组件：负责输入、建议列表、键盘交互与状态提示 */
    function CommandBar(options) {
        this.root = options.root;
        this.input = options.input;
        this.list = options.list;
        this.status = options.status;
        this.helpBtn = options.helpBtn || null;
        this.menuConfig = options.menuConfig || [];
        this.entries = buildPageIndex(this.menuConfig);
        this.onNavigate = options.onNavigate || function () {};
        this.onOpenUrl = options.onOpenUrl || function () {};
        this.onBack = options.onBack || function () { window.history.back(); };
        this.items = [];
        this.mode = 'normal';
        this.activeIndex = 0;
        this.history = [];
        this.statusTimer = null;
        this.historyIndex = -1;
        this.bind();
    }

    CommandBar.prototype.bind = function () {
        var self = this;
        this.input.addEventListener('input', function () {
            self.historyIndex = -1;
            self.renderSuggestions(getSuggestions(self.entries, self.input.value, { history: self.history }));
        });
        this.input.addEventListener('keydown', function (e) { self.handleKeydown(e); });
        this.input.addEventListener('focus', function () {
            if (!self.input.value) {
                self.renderSuggestions(getSuggestions(self.entries, '', { history: self.history }));
            }
        });
        this.list.addEventListener('mousedown', function (e) { e.preventDefault(); });
        this.list.addEventListener('click', function (e) {
            var el = e.target.closest ? e.target.closest('.command-suggestion') : null;
            if (!el || !el.dataset || el.dataset.index === undefined) { return; }
            self.selectItem(parseInt(el.dataset.index, 10));
        });
        if (this.helpBtn) {
            this.helpBtn.addEventListener('click', function () {
                self.input.focus();
                self.showHelp();
            });
        }
        document.addEventListener('click', function (e) {
            if (!self.root.contains(e.target)) { self.closeSuggestions(); }
        });
        document.addEventListener('keydown', function (e) { self.handleGlobalKeydown(e); });
    };

    CommandBar.prototype.handleGlobalKeydown = function (e) {
        var target = e.target;
        var typing = target && (
            target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' ||
            target.tagName === 'SELECT' || target.isContentEditable
        );
        if ((e.ctrlKey || e.metaKey) && e.key && e.key.toLowerCase() === 'k') {
            e.preventDefault();
            this.focus();
            return;
        }
        if (e.key === '/' && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) {
            e.preventDefault();
            this.focus();
        }
    };

    CommandBar.prototype.focus = function () {
        this.input.focus();
        this.input.select();
    };

    CommandBar.prototype.handleKeydown = function (e) {
        if (e.key === 'Escape') {
            e.preventDefault();
            if (!this.list.classList.contains('hide')) { this.closeSuggestions(); }
            else { this.input.blur(); }
            this.clearStatus();
            return;
        }
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault();
            if (this.items.length) {
                var delta = e.key === 'ArrowDown' ? 1 : -1;
                this.activeIndex = (this.activeIndex + delta + this.items.length) % this.items.length;
                this.updateActive();
            } else if (this.history.length) {
                this.historyIndex = e.key === 'ArrowDown'
                    ? Math.min(this.historyIndex + 1, this.history.length - 1)
                    : Math.max(this.historyIndex - 1, 0);
                this.input.value = this.history[this.historyIndex] || '';
                this.renderSuggestions(getSuggestions(this.entries, this.input.value, { history: this.history }));
            }
            return;
        }
        if (e.key === 'Enter' || (e.key === 'Tab' && !this.list.classList.contains('hide'))) {
            e.preventDefault();
            if (this.items.length && (e.key === 'Tab' || !this.isExactCommand())) {
                this.selectItem(this.activeIndex);
            } else {
                this.execute(this.input.value);
            }
        }
    };

    CommandBar.prototype.isExactCommand = function () {
        var parsed = parseCommand(this.input.value);
        var canonical = COMMAND_ALIASES[parsed.command] || parsed.command;
        return BUILTIN_COMMANDS.some(function (c) { return c.command === canonical; });
    };

    CommandBar.prototype.renderSuggestions = function (items, mode) {
        this.items = items || [];
        this.mode = mode || 'normal';
        this.activeIndex = 0;
        if (!this.items.length) {
            this.list.innerHTML = '<div class="command-suggestion-empty">没有匹配的页面或命令</div>';
            this.list.classList.remove('hide');
            return;
        }
        var html = this.items.map(function (item, index) {
            var group = item.group ? '<span class="command-suggestion-group">' + esc(item.group) + '</span>' : '';
            var desc = item.description ? '<div class="command-suggestion-desc">' + esc(item.description) + '</div>' : '';
            var url = item.url ? '<span class="command-suggestion-url">' + esc(item.url) + '</span>' : '';
            return '<div class="command-suggestion' + (index === 0 ? ' active' : '') + '"' +
                ' role="option" aria-selected="' + (index === 0 ? 'true' : 'false') + '"' +
                ' data-index="' + index + '">' +
                '<span class="command-suggestion-icon" aria-hidden="true">' + renderIcon(item.icon) + '</span>' +
                '<div class="command-suggestion-main">' +
                '<div class="command-suggestion-title"><span class="command-suggestion-name">' + esc(item.name) + '</span>' + group + '</div>' +
                desc + '</div>' + url + '</div>';
        }).join('');
        this.list.innerHTML = html;
        this.list.classList.remove('hide');
    };

    CommandBar.prototype.updateActive = function () {
        var nodes = this.list.querySelectorAll('.command-suggestion');
        for (var i = 0; i < nodes.length; i++) {
            var active = i === this.activeIndex;
            nodes[i].classList.toggle('active', active);
            nodes[i].setAttribute('aria-selected', active ? 'true' : 'false');
            if (active && nodes[i].scrollIntoView) {
                nodes[i].scrollIntoView({ block: 'nearest' });
            }
        }
    };

    CommandBar.prototype.closeSuggestions = function () {
        this.list.classList.add('hide');
        this.list.innerHTML = '';
        this.items = [];
        this.mode = 'normal';
    };

    CommandBar.prototype.setStatus = function (text, kind) {
        if (!this.status) { return; }
        if (this.statusTimer) { clearTimeout(this.statusTimer); this.statusTimer = null; }
        this.status.textContent = text || '';
        this.status.className = 'command-status' + (kind ? ' is-' + kind : '');
        if (text && kind !== 'error') {
            var self = this;
            this.statusTimer = setTimeout(function () { self.clearStatus(); }, 3000);
        }
    };

    CommandBar.prototype.clearStatus = function () {
        if (this.statusTimer) { clearTimeout(this.statusTimer); this.statusTimer = null; }
        if (this.status) { this.status.textContent = ''; this.status.className = 'command-status'; }
    };

    CommandBar.prototype.recordHistory = function (raw) {
        var text = String(raw || '').trim();
        if (!text) { return; }
        this.history = [text].concat(this.history.filter(function (h) { return h !== text; })).slice(0, 20);
    };

    CommandBar.prototype.showHelp = function () {
        this.renderSuggestions(getSuggestions(this.entries, '', { mode: 'help' }), 'help');
        this.setStatus('输入页面名/ID/路径，或用 :命令 快速切换（↑↓ 选择，Enter 执行）');
    };

    CommandBar.prototype.showAll = function () {
        this.renderSuggestions(getSuggestions(this.entries, '', { mode: 'list' }), 'list');
        this.setStatus('共 ' + this.entries.length + ' 个可切换页面');
    };

    CommandBar.prototype.selectItem = function (index) {
        var item = this.items[index];
        if (!item) { return; }
        if (item.kind === 'page') {
            this.input.value = '';
            this.closeSuggestions();
            this.recordHistory(item.entry.name);
            this.onNavigate(item.entry);
            this.setStatus('已切换到：' + item.entry.name, 'success');
        } else if (item.kind === 'command') {
            this.execute(item.insert || item.raw);
        } else {
            this.input.value = item.raw;
            this.renderSuggestions(getSuggestions(this.entries, item.raw, { history: this.history }));
            this.focus();
        }
    };

    CommandBar.prototype.execute = function (raw) {
        var result = resolveCommand(raw, this.entries);
        switch (result.type) {
            case 'empty':
                this.closeSuggestions();
                this.clearStatus();
                return;
            case 'help':
                this.showHelp();
                return;
            case 'list':
                this.showAll();
                return;
            case 'home':
                this.input.value = '';
                this.closeSuggestions();
                this.recordHistory(':home');
                this.onNavigate(this.entries[0] || { menuItem: this.menuConfig[0], tabInfo: null });
                this.setStatus('已回到首页', 'success');
                return;
            case 'back':
                this.input.value = '';
                this.closeSuggestions();
                this.recordHistory(':back');
                this.onBack();
                return;
            case 'clear':
                this.input.value = '';
                this.closeSuggestions();
                this.clearStatus();
                return;
            case 'open':
                this.input.value = '';
                this.closeSuggestions();
                this.recordHistory(':open ' + result.url);
                this.onOpenUrl(result.url);
                this.setStatus('已打开：' + result.url, 'success');
                return;
            case 'page':
                this.input.value = '';
                this.closeSuggestions();
                this.recordHistory(raw);
                this.onNavigate(result.entry);
                this.setStatus('已切换到：' + result.entry.name, 'success');
                return;
            case 'suggest':
                this.renderSuggestions(result.items);
                this.setStatus('多个匹配，请用 ↑↓ 选择后回车');
                return;
            default:
                this.setStatus(result.message, 'error');
        }
    };

    var api = {
        BUILTIN_COMMANDS: BUILTIN_COMMANDS,
        parseCommand: parseCommand,
        baseName: baseName,
        scoreText: scoreText,
        buildPageIndex: buildPageIndex,
        findEntryByUrl: findEntryByUrl,
        normalizeFrameUrl: normalizeFrameUrl,
        scoreEntry: scoreEntry,
        matchPages: matchPages,
        matchCommands: matchCommands,
        getSuggestions: getSuggestions,
        resolveCommand: resolveCommand,
        CommandBar: CommandBar
    };

    if (typeof module !== 'undefined' && module.exports) {
        module.exports = api;
    } else if (typeof global !== 'undefined') {
        global.CommandBar = api;
    }
})(typeof window !== 'undefined' ? window : globalThis);
