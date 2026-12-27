/**
 * duck-vocab Web 界面逻辑：通过 /api/wsgi/vocab_api.py 与 CLI 共享 JSONL 数据。
 *
 * 资源定位统一由 URL 查询参数表达：?id=<id>&q=<keyword>&tag=<tag>&unmastered=1
 * 纯逻辑函数同时导出到 window.VocabApp 与 module.exports，便于 Node 单元测试。
 */
(function (global) {
    'use strict';

    var MAX_TAGS = 20;
    var MAX_LIST_LIMIT = 200;
    var QUIZ_LIMIT = 20;

    /** 解析 URL 查询参数中的资源定位状态。 */
    function parseState(search) {
        var params = new URLSearchParams(String(search || '').replace(/^\?/, ''));
        var id = parseInt(params.get('id') || '0', 10);
        var unmasteredRaw = String(params.get('unmastered') || '').toLowerCase();
        return {
            id: isNaN(id) || id < 0 ? 0 : id,
            q: params.get('q') || '',
            tag: params.get('tag') || '',
            unmastered: unmasteredRaw === '1' || unmasteredRaw === 'true'
        };
    }

    /** 由状态构造稳定的查询串（不含前置 ?），省略默认值。 */
    function buildQuery(state) {
        var params = new URLSearchParams();
        if (state && state.id) { params.set('id', String(state.id)); }
        if (state && state.q) { params.set('q', state.q); }
        if (state && state.tag) { params.set('tag', state.tag); }
        if (state && state.unmastered) { params.set('unmastered', '1'); }
        return params.toString();
    }

    /** 把逗号/换行分隔的输入解析为去重后的标签列表。 */
    function parseTags(text) {
        var seen = {};
        return String(text || '').split(/[,，\n]+/)
            .map(function (s) { return s.trim(); })
            .filter(function (s) {
                if (!s || seen[s]) { return false; }
                seen[s] = true;
                return true;
            })
            .slice(0, MAX_TAGS);
    }

    /** 与后端一致的生词过滤逻辑。 */
    function filterItems(items, q, tag, unmastered) {
        var list = Array.isArray(items) ? items : [];
        if (unmastered) {
            list = list.filter(function (e) { return !e.mastered; });
        }
        if (tag) {
            list = list.filter(function (e) {
                return Array.isArray(e.tags) && e.tags.indexOf(tag) >= 0;
            });
        }
        var text = String(q || '').toLowerCase();
        if (text) {
            list = list.filter(function (e) {
                var blob = [e.word, e.meaning, e.example, e.note,
                    Array.isArray(e.tags) ? e.tags.join(',') : ''].join('').toLowerCase();
                return blob.indexOf(text) >= 0;
            });
        }
        return list.slice().sort(function (a, b) { return (a.id || 0) - (b.id || 0); });
    }

    /** 转义 HTML 文本，避免单词/释义中的特殊字符破坏 DOM。 */
    function escapeHtml(text) {
        return String(text === null || text === undefined ? '' : text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    /** Fisher-Yates 洗牌，不修改原数组；rand 可注入以便测试。 */
    function shuffleItems(items, rand) {
        var arr = (Array.isArray(items) ? items : []).slice();
        var random = typeof rand === 'function' ? rand : Math.random;
        for (var i = arr.length - 1; i > 0; i--) {
            var j = Math.floor(random() * (i + 1));
            var tmp = arr[i];
            arr[i] = arr[j];
            arr[j] = tmp;
        }
        return arr;
    }

    var Api = {
        call: function (method, query, body) {
            if (!global.DuckCgi) {
                return Promise.reject(new Error('DuckCgi 未加载'));
            }
            var spec = { script: 'vocab_api.py', method: method };
            if (query) { spec.query = query; }
            if (body !== undefined) { spec.body = body; }
            return global.DuckCgi.call(spec);
        }
    };

    var pure = {
        MAX_TAGS: MAX_TAGS,
        MAX_LIST_LIMIT: MAX_LIST_LIMIT,
        QUIZ_LIMIT: QUIZ_LIMIT,
        parseState: parseState,
        buildQuery: buildQuery,
        parseTags: parseTags,
        filterItems: filterItems,
        escapeHtml: escapeHtml,
        shuffleItems: shuffleItems
    };

    global.VocabApp = pure;
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = pure;
    }

    if (typeof document === 'undefined') { return; }

    // -----------------------------------------------------------------------
    // 页面交互
    // -----------------------------------------------------------------------
    var byId = function (id) { return document.getElementById(id); };
    var initial = parseState(global.location ? global.location.search : '');
    var state = {
        items: [],
        tags: [],
        stats: { total: 0, mastered: 0, unmastered: 0, tags: 0 },
        total: 0,
        id: initial.id,
        q: initial.q,
        tag: initial.tag,
        unmastered: initial.unmastered,
        creating: false,
        loading: false,
        quiz: null
    };
    var els = {};
    var toastTimer = null;
    var searchTimer = null;
    var modalResolve = null;
    var detailSeq = 0;

    function showToast(message) {
        els.toast.textContent = message;
        els.toast.hidden = false;
        if (toastTimer) { clearTimeout(toastTimer); }
        toastTimer = setTimeout(function () { els.toast.hidden = true; }, 2600);
    }

    function showError(message) {
        els.error.textContent = message;
        els.error.hidden = false;
    }

    function clearError() {
        els.error.hidden = true;
        els.error.textContent = '';
    }

    function syncUrl() {
        if (!global.history || !global.history.replaceState) { return; }
        var params = new URLSearchParams(buildQuery(state));
        var current = new URLSearchParams(global.location.search || '');
        var token = current.get('token');
        if (token) { params.set('token', token); }
        var qs = params.toString();
        var url = global.location.pathname + (qs ? '?' + qs : '');
        try { global.history.replaceState(null, '', url); } catch (e) {}
    }

    function closeConfirm(result) {
        if (modalResolve) {
            var resolve = modalResolve;
            modalResolve = null;
            resolve(result);
        }
        els.confirmModal.hidden = true;
    }

    function openConfirm(title, message, okText) {
        return new Promise(function (resolve) {
            modalResolve = resolve;
            els.confirmTitle.textContent = title || '确认';
            els.confirmMessage.textContent = message || '';
            els.btnConfirmOk.textContent = okText || '确定';
            els.confirmModal.hidden = false;
            setTimeout(function () { els.btnConfirmOk.focus(); }, 0);
        });
    }

    function findEntry(id) {
        for (var i = 0; i < state.items.length; i++) {
            if (state.items[i].id === id) { return state.items[i]; }
        }
        return null;
    }

    function renderStats() {
        var s = state.stats || {};
        els.vocabStats.textContent = (s.total || 0) + ' 条 · 未掌握 ' +
            (s.unmastered || 0) + ' · 已掌握 ' + (s.mastered || 0) +
            ' · ' + (s.tags || 0) + ' 个标签';
    }

    function renderTags() {
        var current = state.tag;
        var opts = ['<option value="">全部标签</option>'];
        (state.tags || []).forEach(function (item) {
            var tag = item.tag;
            var selected = tag === current ? ' selected' : '';
            opts.push('<option value="' + escapeHtml(tag) + '"' + selected + '>' +
                escapeHtml(tag) + ' (' + item.count + ')</option>');
        });
        els.selTag.innerHTML = opts.join('');
        els.selTag.value = current;
    }

    function renderList() {
        els.listMeta.textContent = state.total > state.items.length
            ? '显示 ' + state.items.length + ' / ' + state.total + ' 条'
            : state.total + ' 条';
        if (!state.items.length) {
            els.entryList.innerHTML = '<div class="vocab-list-empty">' +
                (state.total ? '没有匹配的生词' :
                    (state.q || state.tag || state.unmastered
                        ? '没有匹配的生词' : '生词本为空，点击「＋ 新建生词」开始')) +
                '</div>';
            return;
        }
        els.entryList.innerHTML = state.items.map(function (e) {
            var active = e.id === state.id && !state.creating ? ' active' : '';
            var tags = (Array.isArray(e.tags) ? e.tags : []).map(function (t) {
                return '<span class="vocab-tag">#' + escapeHtml(t) + '</span>';
            }).join('');
            var badges = '<span class="vocab-badge' + (e.mastered ? ' mastered' : '') + '">' +
                (e.mastered ? '✓ 已掌握' : '学习中') + '</span>';
            return '<button type="button" class="vocab-entry-item' + active +
                '" data-id="' + e.id + '">' +
                '<div class="vocab-entry-top">' +
                '<span class="vocab-entry-word">' + escapeHtml(e.word) + '</span>' + badges +
                '</div>' +
                (e.meaning ? '<div class="vocab-entry-meaning">' + escapeHtml(e.meaning) + '</div>' : '') +
                (tags ? '<div class="vocab-entry-bottom">' + tags + '</div>' : '') +
                '</button>';
        }).join('');
    }

    function renderDetail(entry) {
        if (state.creating) {
            els.emptyState.hidden = true;
            els.detailView.hidden = false;
            els.detailWord.textContent = '新建生词';
            els.detailStatus.textContent = '新词条';
            els.detailStatus.className = 'vocab-badge';
            els.detailMeta.textContent = '';
            els.btnMaster.hidden = true;
            els.btnDelete.hidden = true;
            els.inpWord.value = '';
            els.inpMeaning.value = '';
            els.inpExample.value = '';
            els.inpNote.value = '';
            els.inpTags.value = state.tag || '';
            return;
        }
        if (!entry) {
            els.emptyState.hidden = false;
            els.detailView.hidden = true;
            return;
        }
        els.emptyState.hidden = true;
        els.detailView.hidden = false;
        els.detailWord.textContent = entry.word;
        els.detailStatus.textContent = entry.mastered ? '✓ 已掌握' : '学习中';
        els.detailStatus.className = 'vocab-badge' + (entry.mastered ? ' mastered' : '');
        els.detailMeta.textContent = '#' + entry.id +
            (entry.review_count ? ' · 复习 ' + entry.review_count + ' 次' : '');
        els.btnMaster.hidden = false;
        els.btnDelete.hidden = false;
        els.btnMaster.textContent = entry.mastered ? '取消掌握' : '标记掌握';
        els.inpWord.value = entry.word || '';
        els.inpMeaning.value = entry.meaning || '';
        els.inpExample.value = entry.example || '';
        els.inpNote.value = entry.note || '';
        els.inpTags.value = (Array.isArray(entry.tags) ? entry.tags : []).join(', ');
    }

    function render() {
        var seq = ++detailSeq;
        renderStats();
        renderTags();
        renderList();
        if (state.creating) {
            renderDetail(null);
            return;
        }
        if (state.id) {
            var found = findEntry(state.id);
            if (found) {
                renderDetail(found);
            } else if (!state.loading) {
                // URL 中带 id 但被筛选条件隐藏时仍精确加载
                Api.call('GET', { action: 'get', id: state.id }).then(function (data) {
                    if (seq !== detailSeq || state.id !== data.entry.id) { return; }
                    renderDetail(data.entry);
                }).catch(function (err) {
                    if (seq !== detailSeq) { return; }
                    state.id = 0;
                    syncUrl();
                    renderDetail(null);
                    showError(err.message);
                });
            }
        } else {
            renderDetail(null);
        }
    }

    function loadEntries() {
        clearError();
        state.loading = true;
        detailSeq++;
        var query = { action: 'list', limit: MAX_LIST_LIMIT };
        if (state.q) { query.q = state.q; }
        if (state.tag) { query.tag = state.tag; }
        if (state.unmastered) { query.unmastered = 1; }
        return Api.call('GET', query).then(function (data) {
            state.items = Array.isArray(data.items) ? data.items : [];
            state.total = data.total || 0;
            state.tags = Array.isArray(data.tags) ? data.tags : [];
            state.stats = data.stats || state.stats;
            state.loading = false;
            render();
        }).catch(function (err) {
            state.loading = false;
            showError(err.message || '加载失败');
        });
    }

    function selectEntry(id) {
        state.creating = false;
        state.id = id || 0;
        syncUrl();
        if (!state.loading) { render(); }
    }

    function runAction(body, message) {
        clearError();
        return Api.call('POST', null, body).then(function (data) {
            if (message) { showToast(message); }
            return loadEntries().then(function () { return data; });
        }).catch(function (err) {
            showError(err.message || '操作失败');
            return null;
        });
    }

    function updateThemeLabel() {
        var current = document.documentElement.getAttribute('data-theme') || 'light';
        els.btnTheme.textContent = current === 'dark' ? '☀️ 浅色' : '🌙 深色';
    }

    function renderQuiz() {
        var quiz = state.quiz;
        if (!quiz) { return; }
        var item = quiz.items[quiz.index];
        if (!item) { return; }
        els.quizProgress.textContent = '第 ' + (quiz.index + 1) + ' / ' + quiz.items.length +
            ' 个 · 已记住 ' + quiz.remembered;
        els.quizWord.textContent = item.word || '';
        els.quizMeaning.textContent = item.meaning || '(无释义)';
        var extra = [];
        if (item.example) { extra.push('例句：' + item.example); }
        if (item.note) { extra.push('笔记：' + item.note); }
        els.quizExtra.textContent = extra.join('\n');
        els.quizExtra.hidden = extra.length === 0;
        els.quizAnswer.hidden = !quiz.revealed;
        els.quizRevealActions.hidden = quiz.revealed;
        els.quizJudgeActions.hidden = !quiz.revealed;
    }

    function closeQuiz() {
        state.quiz = null;
        els.quizModal.hidden = true;
    }

    function nextQuiz(remembered) {
        var quiz = state.quiz;
        if (!quiz) { return; }
        var item = quiz.items[quiz.index];
        var req = remembered
            ? { action: 'master', id: item.id, mastered: true }
            : { action: 'review', id: item.id };
        Api.call('POST', null, req).catch(function (err) { showError(err.message); })
            .then(function () {
                quiz = state.quiz;
                if (!quiz) { return; }
                quiz.remembered += remembered ? 1 : 0;
                quiz.index += 1;
                if (quiz.index >= quiz.items.length) {
                    var msg = '复习完成：共 ' + quiz.items.length + ' 个，记住 ' + quiz.remembered + ' 个';
                    closeQuiz();
                    showToast(msg);
                    loadEntries();
                } else {
                    quiz.revealed = false;
                    renderQuiz();
                }
            });
    }

    function startQuiz() {
        var query = { action: 'list', unmastered: 1, limit: MAX_LIST_LIMIT };
        if (state.tag) { query.tag = state.tag; }
        if (state.q) { query.q = state.q; }
        Api.call('GET', query).then(function (data) {
            var items = shuffleItems(data.items || []).slice(0, QUIZ_LIMIT);
            if (!items.length) {
                showToast('没有待复习的生词');
                return;
            }
            state.quiz = {
                items: items, index: 0, revealed: false, remembered: 0
            };
            els.quizModal.hidden = false;
            renderQuiz();
        }).catch(function (err) {
            showError(err.message || '加载复习词条失败');
        });
    }

    function bindEvents() {
        els.inpSearch.addEventListener('input', function () {
            state.q = els.inpSearch.value;
            syncUrl();
            if (searchTimer) { clearTimeout(searchTimer); }
            searchTimer = setTimeout(function () { loadEntries(); }, 180);
        });
        els.selTag.addEventListener('change', function () {
            state.tag = els.selTag.value;
            syncUrl();
            loadEntries();
        });
        els.chkUnmastered.addEventListener('change', function () {
            state.unmastered = els.chkUnmastered.checked;
            syncUrl();
            loadEntries();
        });
        els.btnRefresh.addEventListener('click', function () { loadEntries(); });
        els.btnQuiz.addEventListener('click', startQuiz);

        els.btnTheme.addEventListener('click', function () {
            var current = document.documentElement.getAttribute('data-theme') || 'light';
            var next = current === 'dark' ? 'light' : 'dark';
            document.documentElement.setAttribute('data-theme', next);
            try { localStorage.setItem('shell_theme', next); } catch (e) {}
            updateThemeLabel();
            if (global.parent && global.parent !== global) {
                global.parent.postMessage({ source: 'module', type: 'theme', theme: next }, '*');
            }
        });

        els.entryList.addEventListener('click', function (e) {
            var row = e.target.closest ? e.target.closest('.vocab-entry-item') : null;
            if (row) { selectEntry(parseInt(row.getAttribute('data-id'), 10)); }
        });

        els.btnNew.addEventListener('click', function () {
            state.creating = true;
            state.id = 0;
            syncUrl();
            render();
            setTimeout(function () { els.inpWord.focus(); }, 0);
        });

        els.btnCancel.addEventListener('click', function () {
            state.creating = false;
            syncUrl();
            render();
        });

        els.editForm.addEventListener('submit', function (e) {
            e.preventDefault();
            var word = els.inpWord.value.trim();
            if (!word) { showToast('单词不能为空'); return; }
            var body = {
                action: state.creating ? 'add' : 'update',
                word: word,
                meaning: els.inpMeaning.value,
                example: els.inpExample.value,
                note: els.inpNote.value,
                tags: parseTags(els.inpTags.value)
            };
            if (!state.creating) { body.id = state.id; }
            runAction(body, state.creating ? '已添加生词' : '已保存')
                .then(function (data) {
                    if (!data || !data.entry) { return; }
                    state.creating = false;
                    state.id = data.entry.id;
                    syncUrl();
                    render();
                });
        });

        els.btnMaster.addEventListener('click', function () {
            var entry = findEntry(state.id);
            if (!entry) { return; }
            var mastered = !entry.mastered;
            runAction({ action: 'master', id: entry.id, mastered: mastered },
                mastered ? '已标记为掌握' : '已取消掌握');
        });

        els.btnDelete.addEventListener('click', function () {
            var entry = findEntry(state.id);
            if (!entry) { return; }
            openConfirm('删除生词', '确定删除「' + entry.word + '」吗？此操作不可撤销。', '删除')
                .then(function (confirmed) {
                    if (!confirmed) { return; }
                    return runAction({ action: 'remove', id: entry.id }, '已删除 ' + entry.word)
                        .then(function (data) {
                            if (data) { selectEntry(0); }
                        });
                });
        });

        els.btnConfirmCancel.addEventListener('click', function () { closeConfirm(false); });
        els.btnConfirmClose.addEventListener('click', function () { closeConfirm(false); });
        els.btnConfirmOk.addEventListener('click', function () { closeConfirm(true); });
        els.confirmModal.addEventListener('click', function (e) {
            if (e.target === els.confirmModal) { closeConfirm(false); }
        });
        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') {
                if (modalResolve) { closeConfirm(false); }
                else if (state.quiz) { closeQuiz(); }
            }
        });

        els.btnQuizClose.addEventListener('click', closeQuiz);
        els.quizModal.addEventListener('click', function (e) {
            if (e.target === els.quizModal) { closeQuiz(); }
        });
        els.btnReveal.addEventListener('click', function () {
            if (!state.quiz) { return; }
            state.quiz.revealed = true;
            renderQuiz();
        });
        els.btnRemember.addEventListener('click', function () { nextQuiz(true); });
        els.btnForget.addEventListener('click', function () { nextQuiz(false); });
    }

    function init() {
        if (global.top === global.self) { document.body.classList.add('standalone'); }
        new global.Topbar(byId('vocabTopbar'), {
            brand: '📚 生词本',
            items: [
                { id: 'vocabStats', text: '加载中…', variant: 'subtitle' }
            ],
            actions: [
                { id: 'btnTheme', text: '🌙 深色', title: '切换明暗主题', variant: 'ghost', standalone: true },
                { id: 'btnQuiz', text: '🎯 自测复习', title: '复习未掌握词条', variant: 'ghost' },
                { id: 'btnRefresh', text: '↻ 刷新', title: '刷新数据', variant: 'ghost' }
            ]
        });
        els = {
            vocabStats: byId('vocabStats'), error: byId('vocabError'), toast: byId('vocabToast'),
            btnTheme: byId('btnTheme'), btnRefresh: byId('btnRefresh'), btnQuiz: byId('btnQuiz'),
            inpSearch: byId('inpSearch'), selTag: byId('selTag'), chkUnmastered: byId('chkUnmastered'),
            listMeta: byId('listMeta'), btnNew: byId('btnNew'), entryList: byId('entryList'),
            emptyState: byId('emptyState'), detailView: byId('detailView'),
            detailWord: byId('detailWord'), detailStatus: byId('detailStatus'),
            detailMeta: byId('detailMeta'), btnMaster: byId('btnMaster'), btnDelete: byId('btnDelete'),
            editForm: byId('editForm'), inpWord: byId('inpWord'), inpMeaning: byId('inpMeaning'),
            inpExample: byId('inpExample'), inpNote: byId('inpNote'), inpTags: byId('inpTags'),
            btnSave: byId('btnSave'), btnCancel: byId('btnCancel'),
            confirmModal: byId('confirmModal'), confirmTitle: byId('confirmTitle'),
            confirmMessage: byId('confirmMessage'), btnConfirmOk: byId('btnConfirmOk'),
            btnConfirmCancel: byId('btnConfirmCancel'), btnConfirmClose: byId('btnConfirmClose'),
            quizModal: byId('quizModal'), quizProgress: byId('quizProgress'),
            quizWord: byId('quizWord'), quizAnswer: byId('quizAnswer'),
            quizMeaning: byId('quizMeaning'), quizExtra: byId('quizExtra'),
            quizRevealActions: byId('quizRevealActions'), quizJudgeActions: byId('quizJudgeActions'),
            btnQuizClose: byId('btnQuizClose'), btnReveal: byId('btnReveal'),
            btnRemember: byId('btnRemember'), btnForget: byId('btnForget')
        };
        els.inpSearch.value = state.q;
        els.chkUnmastered.checked = state.unmastered;
        updateThemeLabel();
        bindEvents();
        loadEntries();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})(typeof window !== 'undefined' ? window : globalThis);
