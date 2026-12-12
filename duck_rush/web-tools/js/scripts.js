/* 运行脚本工具：三栏工作台（文件 / 编辑器 / 输出）
 * lang 由菜单 tab 的 URL 参数传入：js / python / lua
 */
(function () {
    "use strict";

    var LANGS = {
        js: {
            name: "JavaScript",
            mode: "javascript",
            ext: ".js",
            defaultName: "script.js",
            template: [
                "// print(...) 输出文本，print_html(...) 输出 HTML",
                "// input 变量来自右侧「输入」区域",
                "print('Hello from JavaScript');",
                "print_html('<h3>Hello HTML</h3>');"
            ].join("\n")
        },
        python: {
            name: "Python",
            mode: "python",
            ext: ".py",
            defaultName: "script.py",
            template: [
                "# print(...) 输出文本，print_html(...) 输出 HTML",
                "# input 变量来自右侧「输入」区域",
                "print('Hello from Python')",
                "print_html('<h3>Hello HTML</h3>')"
            ].join("\n")
        },
        lua: {
            name: "Lua",
            mode: "lua",
            ext: ".lua",
            defaultName: "script.lua",
            template: [
                "-- print(...) 输出文本，print_html(...) 输出 HTML",
                "-- input 变量来自右侧「输入」区域",
                "print('Hello from Lua')",
                "print_html('<h3>Hello HTML</h3>')"
            ].join("\n")
        }
    };

    var FENGARI_URL = "../../lib/fengari-web/0.1.4/fengari-web.js";
    var LUA_PRELUDE = [
        "__duck_parts = {};",
        "local function json_escape(s)",
        "  s = tostring(s)",
        "  s = string.gsub(s, '\\\\', '\\\\\\\\')",
        "  s = string.gsub(s, '\\\"', '\\\\\\\"')",
        "  s = string.gsub(s, '\\n', '\\\\n')",
        "  s = string.gsub(s, '\\r', '\\\\r')",
        "  s = string.gsub(s, '\\t', '\\\\t')",
        "  return '\\\"' .. s .. '\\\"'",
        "end",
        "function print(...)",
        "  local n = select('#', ...)",
        "  local vals = {}",
        "  for i = 1, n do vals[i] = tostring((select(i, ...))) end",
        "  table.insert(__duck_parts, '{\\\"type\\\":\\\"text\\\",\\\"content\\\":' .. json_escape(table.concat(vals, '\\t')) .. '}')",
        "end",
        "function print_html(html)",
        "  table.insert(__duck_parts, '{\\\"type\\\":\\\"html\\\",\\\"content\\\":' .. json_escape(tostring(html)) .. '}')",
        "end"
    ].join("\n");

    var params = new URLSearchParams(window.location.search);
    var lang = String(params.get("lang") || "js").toLowerCase();
    if (!LANGS[lang]) {
        lang = "js";
    }
    var cfg = LANGS[lang];
    var isHttp = window.location.protocol === "http:" || window.location.protocol === "https:";

    var dom = {
        langBadge: document.getElementById("rsLangBadge"),
        fileName: document.getElementById("rsFileName"),
        notice: document.getElementById("rsNotice"),
        fileList: document.getElementById("rsFileList"),
        fileCount: document.getElementById("rsFileCount"),
        storagePath: document.getElementById("rsStoragePath"),
        code: document.getElementById("rsCode"),
        input: document.getElementById("rsInput"),
        status: document.getElementById("rsStatus"),
        cursor: document.getElementById("rsCursor"),
        output: document.getElementById("rsOutput"),
        btnRun: document.getElementById("btnRun"),
        btnSave: document.getElementById("btnSave"),
        btnNew: document.getElementById("btnNew"),
        btnRefresh: document.getElementById("btnRefresh"),
        btnClearEditor: document.getElementById("btnClearEditor"),
        btnClearOutput: document.getElementById("btnClearOutput"),
        nameModal: document.getElementById("rsNameModal"),
        modalTitle: document.getElementById("rsModalTitle"),
        nameInput: document.getElementById("rsNameInput"),
        nameOk: document.getElementById("rsNameOk"),
        nameCancel: document.getElementById("rsNameCancel")
    };

    var editor = null;
    var currentFile = null;
    var fengariPromise = null;
    var nameModalCallback = null;
    var draftTimer = null;
    var files = [];
    var suppressDraft = false;

    function localKey(suffix) {
        return "duck-scripts:" + suffix + ":" + lang;
    }

    function getLocal(key, fallback) {
        try {
            var value = localStorage.getItem(localKey(key));
            return value === null ? fallback : value;
        } catch (e) {
            return fallback;
        }
    }

    function setLocal(key, value) {
        try {
            localStorage.setItem(localKey(key), value);
        } catch (e) {}
    }

    function removeLocal(key) {
        try {
            localStorage.removeItem(localKey(key));
        } catch (e) {}
    }

    function setStatus(message) {
        dom.status.textContent = message;
    }

    function showNotice(message) {
        if (!message) {
            dom.notice.hidden = true;
            dom.notice.textContent = "";
            return;
        }
        dom.notice.hidden = false;
        dom.notice.textContent = message;
    }

    function apiUrl(path, query) {
        var url = path;
        if (query) {
            url += "?" + new URLSearchParams(query).toString();
        }
        return url;
    }

    function apiFetch(url, options) {
        return fetch(url, options).then(function (response) {
            return response.json().then(function (payload) {
                if (!response.ok || payload.code !== 0) {
                    throw new Error(payload.message || ("HTTP " + response.status));
                }
                return payload.data;
            });
        });
    }

    function postJson(path, body) {
        return apiFetch(path, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body)
        });
    }

    function currentTheme() {
        return document.documentElement.getAttribute("data-theme") === "dark" ? "duck-dark" : "default";
    }

    function applyTheme(theme) {
        document.documentElement.setAttribute("data-theme", theme);
        if (editor) {
            editor.setOption("theme", theme === "dark" ? "duck-dark" : "default");
        }
    }

    function updateCursor() {
        if (!editor) {
            return;
        }
        var pos = editor.getCursor();
        dom.cursor.textContent = "Ln " + (pos.line + 1) + ", Col " + (pos.ch + 1);
    }

    function scheduleDraftSave() {
        if (draftTimer) {
            clearTimeout(draftTimer);
        }
        draftTimer = setTimeout(function () {
            var key = currentFile ? "draft:" + currentFile : "draft:__scratch__";
            setLocal(key, editor.getValue());
            setStatus("草稿已自动保存到浏览器");
        }, 400);
    }

    function setEditorValue(value, message) {
        suppressDraft = true;
        editor.setValue(value || "");
        editor.clearHistory();
        editor.setCursor({ line: 0, ch: 0 });
        suppressDraft = false;
        updateCursor();
        if (message) {
            setStatus(message);
        }
    }

    function formatTime(timestamp) {
        var date = new Date(Number(timestamp) * 1000);
        if (isNaN(date.getTime())) {
            return "";
        }
        return date.toLocaleString("zh-CN", {
            month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit"
        });
    }

    function renderFiles() {
        dom.fileList.innerHTML = "";
        dom.fileCount.textContent = files.length + " 个";
        if (files.length === 0) {
            var empty = document.createElement("div");
            empty.className = "rs-file-empty";
            empty.textContent = "暂无脚本文件，点击上方「新建」创建";
            dom.fileList.appendChild(empty);
            return;
        }
        files.forEach(function (item) {
            var row = document.createElement("div");
            row.className = "rs-file-item" + (item.name === currentFile ? " active" : "");
            row.title = item.name;

            var title = document.createElement("span");
            title.className = "rs-file-title";
            title.textContent = item.name;

            var time = document.createElement("span");
            time.className = "rs-file-time";
            time.textContent = formatTime(item.mtime);

            var remove = document.createElement("button");
            remove.className = "rs-delete-btn";
            remove.type = "button";
            remove.title = "删除脚本";
            remove.textContent = "×";
            remove.addEventListener("click", function (event) {
                event.stopPropagation();
                deleteFile(item.name);
            });

            row.appendChild(title);
            row.appendChild(time);
            row.appendChild(remove);

            var clickTimer = null;
            row.addEventListener("click", function () {
                if (clickTimer) {
                    clearTimeout(clickTimer);
                }
                clickTimer = setTimeout(function () {
                    clickTimer = null;
                    openFile(item.name).catch(function (error) {
                        setStatus("加载失败: " + error.message);
                    });
                }, 220);
            });
            row.addEventListener("dblclick", function (event) {
                event.preventDefault();
                if (clickTimer) {
                    clearTimeout(clickTimer);
                    clickTimer = null;
                }
                openRenameModal(item.name);
            });

            dom.fileList.appendChild(row);
        });
    }

    function openRenameModal(name) {
        openNameModal("重命名脚本", name, function (newName) {
            renameFile(name, newName);
        });
    }

    function renameFile(oldName, newName) {
        if (!isHttp) {
            setStatus("需要以 --http 模式启动工具中心才能重命名文件");
            return Promise.resolve();
        }
        if (newName === oldName) {
            setStatus("文件名未改变");
            return Promise.resolve();
        }
        return postJson("/api/scripts/rename", {
            lang: lang,
            old_name: oldName,
            new_name: newName
        }).then(function () {
            var wasCurrent = currentFile === oldName;
            var draft = getLocal("draft:" + oldName, null);
            removeLocal("draft:" + oldName);
            if (draft !== null) {
                setLocal("draft:" + newName, draft);
            }
            if (wasCurrent) {
                currentFile = newName;
                setLocal("file", newName);
                dom.fileName.textContent = newName;
            }
            setStatus("已重命名为 " + newName);
            return loadFiles().then(function () {
                setStatus("已重命名为 " + newName);
            });
        }).catch(function (error) {
            setStatus("重命名失败: " + error.message);
        });
    }

    function loadFiles() {
        if (!isHttp) {
            return Promise.resolve();
        }
        return apiFetch(apiUrl("/api/scripts/files", { lang: lang })).then(function (data) {
            files = data.files || [];
            dom.storagePath.textContent = "存储目录：" + data.dir;
            if (data.runtime && data.runtime.available === false) {
                showNotice("运行环境不可用：" + (data.runtime.detail || data.runtime.engine));
            }
            renderFiles();

            var remembered = getLocal("file", "");
            var target = null;
            files.forEach(function (item) {
                if (item.name === remembered) {
                    target = item.name;
                }
            });
            if (!target && files.length > 0) {
                target = files[0].name;
            }
            if (target) {
                return openFile(target);
            }
            var scratch = getLocal("draft:__scratch__", null);
            setEditorValue(scratch === null ? cfg.template : scratch, "就绪");
            return null;
        }).catch(function (error) {
            showNotice("加载文件列表失败：" + error.message);
            setStatus("加载失败");
            return null;
        });
    }

    function openFile(name) {
        return apiFetch(apiUrl("/api/scripts/file", { lang: lang, name: name })).then(function (data) {
            var draftKey = "draft:" + data.name;
            var draft = getLocal(draftKey, null);
            currentFile = data.name;
            setLocal("file", data.name);
            dom.fileName.textContent = data.name;
            setEditorValue(draft === null ? data.content : draft,
                draft === null ? "已打开 " + data.name : "已恢复 " + data.name + " 的未保存草稿");
            renderFiles();
        });
    }

    function uniqueName(base) {
        var dot = base.lastIndexOf(".");
        var stem = dot > 0 ? base.slice(0, dot) : base;
        var ext = dot > 0 ? base.slice(dot) : "";
        var candidate = base;
        var index = 2;
        while (files.some(function (item) { return item.name === candidate; })) {
            candidate = stem + "-" + index + ext;
            index += 1;
        }
        return candidate;
    }

    function openNameModal(title, initial, callback) {
        dom.modalTitle.textContent = title;
        dom.nameInput.value = initial || "";
        nameModalCallback = callback;
        dom.nameModal.hidden = false;
        setTimeout(function () {
            dom.nameInput.focus();
            dom.nameInput.select();
        }, 0);
    }

    function closeNameModal() {
        dom.nameModal.hidden = true;
        nameModalCallback = null;
    }

    function confirmName() {
        var name = dom.nameInput.value.trim();
        if (!name) {
            setStatus("文件名不能为空");
            return;
        }
        var callback = nameModalCallback;
        closeNameModal();
        if (callback) {
            callback(name);
        }
    }

    function createFile(name) {
        if (!isHttp) {
            setStatus("需要以 --http 模式启动工具中心才能新建文件");
            return Promise.resolve();
        }
        return postJson("/api/scripts/save", {
            lang: lang,
            name: name,
            content: cfg.template,
            overwrite: false
        }).then(function () {
            currentFile = name;
            setLocal("file", name);
            removeLocal("draft:" + name);
            dom.fileName.textContent = name;
            setEditorValue(cfg.template, "已新建 " + name);
            return loadFiles().then(function () {
                setStatus("已新建并保存 " + name);
            });
        }).catch(function (error) {
            setStatus("新建失败: " + error.message);
        });
    }

    function saveCurrent() {
        if (!isHttp) {
            setStatus("需要以 --http 模式启动工具中心才能保存文件");
            return Promise.resolve();
        }
        if (!currentFile) {
            openNameModal("保存脚本", uniqueName(cfg.defaultName), function (name) {
                currentFile = name;
                saveCurrent().catch(function (error) {
                    setStatus("保存失败: " + error.message);
                });
            });
            return Promise.resolve();
        }
        return postJson("/api/scripts/save", {
            lang: lang,
            name: currentFile,
            content: editor.getValue(),
            overwrite: true
        }).then(function () {
            removeLocal("draft:" + currentFile);
            setStatus("已保存 " + currentFile);
            dom.fileName.textContent = currentFile;
            return loadFiles();
        }).catch(function (error) {
            setStatus("保存失败: " + error.message);
        });
    }

    function deleteFile(name) {
        if (!isHttp) {
            setStatus("需要以 --http 模式启动工具中心才能删除文件");
            return;
        }
        if (!window.confirm("确定删除脚本 " + name + " 吗？")) {
            return;
        }
        apiFetch(apiUrl("/api/scripts/file", { lang: lang, name: name }), {
            method: "DELETE"
        }).then(function () {
            removeLocal("draft:" + name);
            if (currentFile === name) {
                currentFile = null;
                removeLocal("file");
                dom.fileName.textContent = "未打开文件";
                setEditorValue(cfg.template, "已删除 " + name);
            }
            setStatus("已删除 " + name);
            return loadFiles();
        }).catch(function (error) {
            setStatus("删除失败: " + error.message);
        });
    }

    function escapeHtml(text) {
        return String(text)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function buildOutputDocument(parts) {
        var body = "";
        parts.forEach(function (part) {
            if (part.type === "html") {
                body += part.content;
            } else {
                body += "<pre class=\"rs-text-part\">" + escapeHtml(part.content) + "</pre>";
            }
        });
        return "<!doctype html><html><head><meta charset=\"utf-8\">" +
            "<style>body{margin:0;padding:12px;font-family:system-ui,sans-serif;color:#222;background:#fff;}" +
            ".rs-text-part{margin:0;white-space:pre-wrap;word-break:break-word;" +
            "font-family:Consolas,Monaco,'Courier New',monospace;font-size:12px;}" +
            "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 8px}</style>" +
            "</head><body>" + body + "</body></html>";
    }

    function showEmptyOutput() {
        dom.output.srcdoc = buildOutputDocument([
            { type: "text", content: "运行结果将显示在这里…" }
        ]);
    }

    function renderResult(result, isError) {
        var parts;
        if (isError) {
            parts = [{ type: "text", content: "错误: " + (result && result.message ? result.message : String(result)) }];
        } else {
            parts = result && Array.isArray(result.parts) ? result.parts : [];
        }
        dom.output.srcdoc = buildOutputDocument(parts);
    }

    function ensureFengari() {
        if (window.fengari && window.fengari.load) {
            return Promise.resolve(window.fengari);
        }
        if (!fengariPromise) {
            fengariPromise = new Promise(function (resolve, reject) {
                var script = document.createElement("script");
                script.src = FENGARI_URL;
                script.onload = function () {
                    if (window.fengari && window.fengari.load) {
                        resolve(window.fengari);
                    } else {
                        reject(new Error("Fengari 加载失败"));
                    }
                };
                script.onerror = function () {
                    reject(new Error("无法加载 " + FENGARI_URL));
                };
                document.head.appendChild(script);
            });
        }
        return fengariPromise;
    }

    function runLua(code, inputText) {
        var fengari = window.fengari;
        var started = Date.now();
        fengari.load(LUA_PRELUDE)();
        fengari.lua.lua_pushliteral(fengari.L, String(inputText || ""));
        fengari.lua.lua_setglobal(fengari.L, fengari.to_luastring("input"));
        fengari.load(code)();
        var raw = String(fengari.load("return table.concat(__duck_parts, '\\n')")() || "");
        var parts = [];
        raw.split(/\r?\n/).forEach(function (line) {
            if (!line) {
                return;
            }
            try {
                var part = JSON.parse(line);
                if (part && (part.type === "text" || part.type === "html")) {
                    parts.push(part);
                }
            } catch (e) {}
        });
        return {
            parts: parts,
            returncode: 0,
            lang: "lua",
            duration_ms: Date.now() - started
        };
    }

    function runScript() {
        var code = editor.getValue();
        if (!code.trim()) {
            setStatus("请输入代码");
            return;
        }
        dom.btnRun.disabled = true;
        setStatus("运行中...");
        var inputText = dom.input.value;
        var started = Date.now();

        var task;
        if (lang === "lua") {
            task = ensureFengari().then(function () {
                return runLua(code, inputText);
            });
        } else {
            if (!isHttp) {
                task = Promise.reject(new Error("JavaScript / Python 运行需要以 --http 模式启动工具中心"));
            } else {
                task = postJson("/api/scripts/run", {
                    lang: lang,
                    code: code,
                    input: inputText
                });
            }
        }

        task.then(function (result) {
            renderResult(result, false);
            var elapsed = result && result.duration_ms ? result.duration_ms : (Date.now() - started);
            setStatus("执行完成 · " + elapsed + " ms");
        }).catch(function (error) {
            renderResult({ message: error.message }, true);
            setStatus("执行出错");
        }).then(function () {
            dom.btnRun.disabled = false;
        });
    }

    function bindEvents() {
        dom.btnRun.addEventListener("click", runScript);
        dom.btnSave.addEventListener("click", function () {
            saveCurrent().catch(function (error) {
                setStatus("保存失败: " + error.message);
            });
        });
        dom.btnNew.addEventListener("click", function () {
            openNameModal("新建脚本", uniqueName(cfg.defaultName), createFile);
        });
        dom.btnRefresh.addEventListener("click", function () {
            loadFiles().then(function () {
                setStatus("文件列表已刷新");
            });
        });
        dom.btnClearEditor.addEventListener("click", function () {
            setEditorValue("", "已清空编辑器");
            scheduleDraftSave();
        });
        dom.btnClearOutput.addEventListener("click", function () {
            showEmptyOutput();
            setStatus("输出已清空");
        });
        dom.nameOk.addEventListener("click", confirmName);
        dom.nameCancel.addEventListener("click", closeNameModal);
        dom.nameInput.addEventListener("keydown", function (event) {
            if (event.key === "Enter") {
                event.preventDefault();
                confirmName();
            } else if (event.key === "Escape") {
                closeNameModal();
            }
        });

        document.addEventListener("keydown", function (event) {
            var modifier = event.ctrlKey || event.metaKey;
            if (!modifier) {
                return;
            }
            if (event.key === "Enter") {
                event.preventDefault();
                runScript();
            } else if (event.key.toLowerCase() === "s") {
                event.preventDefault();
                saveCurrent().catch(function (error) {
                    setStatus("保存失败: " + error.message);
                });
            }
        });

        window.addEventListener("message", function (event) {
            var data = event.data;
            if (data && data.source === "workbench" && data.type === "theme" && data.theme) {
                applyTheme(data.theme);
            }
        });
    }

    function init() {
        dom.langBadge.textContent = cfg.name;
        document.title = "运行 " + cfg.name + " 脚本 | Duck Rush";
        dom.btnSave.disabled = !isHttp;
        dom.btnNew.disabled = !isHttp;
        dom.btnRefresh.disabled = !isHttp;
        if (!isHttp) {
            showNotice("当前为 file:// 模式：文件列表与 JS/Python 运行需要以 --http 模式启动工具中心；Lua 仍可在浏览器内运行。");
            dom.storagePath.textContent = "存储目录：需要 HTTP 模式";
        }

        if (!window.CodeMirror) {
            showNotice("CodeMirror 加载失败，请检查 lib/codemirror/5.65.16 目录");
            return;
        }

        editor = window.CodeMirror.fromTextArea(dom.code, {
            mode: cfg.mode,
            theme: currentTheme(),
            lineNumbers: true,
            indentUnit: 4,
            tabSize: 4,
            matchBrackets: true,
            styleActiveLine: false
        });
        editor.on("change", function () {
            updateCursor();
            if (!suppressDraft) {
                scheduleDraftSave();
            }
        });
        editor.on("cursorActivity", updateCursor);

        var scratch = getLocal("draft:__scratch__", null);
        setEditorValue(scratch === null ? cfg.template : scratch);
        dom.input.value = getLocal("input", "");
        dom.input.addEventListener("input", function () {
            setLocal("input", dom.input.value);
        });

        bindEvents();
        showEmptyOutput();
        loadFiles();
        setStatus("就绪 · 使用 print() / print_html() 输出");
    }

    init();
})();
