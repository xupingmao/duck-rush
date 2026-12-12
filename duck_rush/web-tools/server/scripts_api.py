#!/usr/bin/env python3
"""运行脚本工具的后端接口（Lua 执行依赖 lupa，其余仅用标准库）。

脚本默认保存在 duck-rush 的用户级存储目录：
    ~/.duck-rush/data/scripts/{lang}/

提供：
- 脚本文件列表 / 读取 / 保存 / 删除
- JavaScript（浏览器原生执行；本模块保留 Node 兼容接口）、Python（服务端当前解释器）、
  Lua（服务端 lupa / Lua 5.4）脚本执行
- 统一的有序输出协议：print() 与 print_html() 分别以 TEXT_MARKER / HTML_MARKER
  标记的单行 JSON 写入 stdout，按先后顺序解析成 parts 列表。前端统一以 HTML
  渲染：text 片段转义后显示，html 片段原样插入，不再区分文本/HTML 两个视图。

Lua 在服务端由 lupa 内嵌执行，通过注入的 __duck_emit 回调直接收集有序输出；
前端 JavaScript 在浏览器内执行并直接构造 parts，无需 Node.js。

安全约束：脚本可执行任意代码，所有接口仅允许本机访问。
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

TEXT_MARKER: str = "[[DUCK_TEXT]]"
HTML_MARKER: str = "[[DUCK_HTML]]"
MAX_CODE_LENGTH: int = 1024 * 1024
MAX_INPUT_LENGTH: int = 256 * 1024
DEFAULT_TIMEOUT: int = 10
MAX_TIMEOUT: int = 30

LANG_ALIASES: Dict[str, str] = {
    "js": "js",
    "javascript": "js",
    "py": "python",
    "python": "python",
    "lua": "lua",
}
LANG_EXTENSIONS: Dict[str, Tuple[str, ...]] = {
    "js": (".js", ".mjs"),
    "python": (".py",),
    "lua": (".lua",),
}
LANG_DEFAULT_NAMES: Dict[str, str] = {
    "js": "script.js",
    "python": "script.py",
    "lua": "script.lua",
}
ALLOWED_CLIENT_HOSTS: Tuple[str, ...] = ("127.0.0.1", "::1", "localhost")
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应（沿用 duck-server 的 APIResponse 结构）。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


def get_storage_root() -> str:
    """返回脚本存储根目录，优先使用 duck_utils 的用户级数据目录。

    DUCK_SCRIPTS_DIR 环境变量可用于测试或自定义存储位置。
    """
    override = os.environ.get("DUCK_SCRIPTS_DIR", "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    try:
        from duck_utils.os_util import get_command_data_dir
        return get_command_data_dir("scripts")
    except Exception:
        return os.path.join(
            os.path.expanduser("~"), ".duck-rush", "data", "scripts"
        )


def normalize_lang(raw: Any) -> str:
    """把语言别名规范化为 js / python / lua。"""
    lang = str(raw or "").strip().lower()
    normalized = LANG_ALIASES.get(lang)
    if not normalized:
        raise ValueError("不支持的语言: %s" % (lang or "(空)"))
    return normalized


def get_lang_dir(lang: Any, create: bool = False) -> str:
    """返回某语言的脚本目录；create=True 时自动创建。"""
    normalized = normalize_lang(lang)
    path = os.path.join(get_storage_root(), normalized)
    if create:
        os.makedirs(path, exist_ok=True)
    return path


def normalize_filename(lang: Any, raw: Any) -> str:
    """校验脚本文件名，拒绝路径穿越与不支持的扩展名。"""
    normalized = normalize_lang(lang)
    raw_name = str(raw or "").strip()
    if "/" in raw_name or "\\" in raw_name:
        raise ValueError("脚本文件名不能包含路径分隔符")
    name = os.path.basename(raw_name)
    if not name or name in (".", "..") or name.startswith("."):
        raise ValueError("脚本文件名无效")
    if not _SAFE_NAME_RE.match(name):
        raise ValueError("脚本文件名只能包含字母、数字、点、下划线和连字符")
    ext = os.path.splitext(name)[1].lower()
    if ext not in LANG_EXTENSIONS[normalized]:
        expected = LANG_EXTENSIONS[normalized][0]
        raise ValueError("脚本扩展名必须是 %s" % expected)
    return name


def get_script_path(lang: Any, raw_name: Any, create_dir: bool = False) -> str:
    """返回脚本绝对路径；文件名经过校验，不会跳出语言目录。"""
    normalized = normalize_lang(lang)
    name = normalize_filename(normalized, raw_name)
    return os.path.join(get_lang_dir(normalized, create=create_dir), name)


def list_scripts(lang: Any) -> Dict[str, Any]:
    """列出某语言目录下的脚本文件，按修改时间倒序。"""
    normalized = normalize_lang(lang)
    directory = get_lang_dir(normalized, create=True)
    entries: List[Dict[str, Any]] = []
    with os.scandir(directory) as scanner:
        for entry in scanner:
            if entry.name.startswith(".") or not entry.is_file():
                continue
            if os.path.splitext(entry.name)[1].lower() not in LANG_EXTENSIONS[normalized]:
                continue
            stat = entry.stat()
            entries.append({
                "name": entry.name,
                "size": stat.st_size,
                "mtime": stat.st_mtime,
            })
    entries.sort(key=lambda item: float(item["mtime"]), reverse=True)
    return {"dir": directory, "lang": normalized, "files": entries}


def read_script(lang: Any, name: Any) -> Dict[str, Any]:
    """读取脚本内容，使用 UTF-8 并保留原始换行。"""
    path = get_script_path(lang, name)
    if not os.path.isfile(path):
        raise ValueError("脚本文件不存在: %s" % os.path.basename(path))
    with open(path, "r", encoding="utf-8", newline="") as fp:
        content = fp.read()
    return {"path": path, "name": os.path.basename(path), "content": content}


def save_script(lang: Any, name: Any, content: Any, overwrite: bool = True) -> str:
    """保存脚本；overwrite=False 且文件已存在时抛 FileExistsError。"""
    path = get_script_path(lang, name, create_dir=True)
    if not overwrite and os.path.exists(path):
        raise FileExistsError("文件名已存在: %s" % os.path.basename(path))
    with open(path, "w", encoding="utf-8", newline="") as fp:
        fp.write(str(content or ""))
    return path


def delete_script(lang: Any, name: Any) -> str:
    """删除脚本文件。"""
    path = get_script_path(lang, name)
    if not os.path.isfile(path):
        raise ValueError("脚本文件不存在: %s" % os.path.basename(path))
    os.remove(path)
    return path


def rename_script(lang: Any, old_name: Any, new_name: Any) -> str:
    """重命名脚本；新旧文件名都需校验，目标已存在时拒绝覆盖。"""
    normalized = normalize_lang(lang)
    source = get_script_path(normalized, old_name)
    target = get_script_path(normalized, new_name)
    if not os.path.isfile(source):
        raise ValueError("脚本文件不存在: %s" % os.path.basename(source))
    if os.path.exists(target):
        raise FileExistsError("文件名已存在: %s" % os.path.basename(target))
    os.rename(source, target)
    return target


def build_js_source(code: str, input_text: str) -> str:
    """构造 Node 执行源码：注入 input / print / print_html。"""
    prelude = """
let input;
try {
    input = JSON.parse(process.env.DUCK_SCRIPT_INPUT || '');
} catch (e) {
    input = process.env.DUCK_SCRIPT_INPUT || '';
}
function __duckFormat(value) {
    if (value === null) return 'null';
    if (typeof value === 'string') return value;
    if (typeof value === 'object') {
        try { return JSON.stringify(value, null, 2); } catch (e) { return String(value); }
    }
    return String(value);
}
function print() {
    const args = Array.prototype.slice.call(arguments);
    process.stdout.write(%s + JSON.stringify(args.map(__duckFormat).join(' ')) + '\\n');
}
function print_html(html) {
    process.stdout.write(%s + JSON.stringify(String(html)) + '\\n');
}
""".strip() % (json.dumps(TEXT_MARKER), json.dumps(HTML_MARKER))
    return prelude + "\n" + code


def build_python_source(code: str) -> str:
    """构造 Python 执行源码：注入 input / print / print_html。"""
    prelude = """
import json as __duck_json
import os as __duck_os
import sys as __duck_sys

__duck_raw_input = __duck_os.environ.get('DUCK_SCRIPT_INPUT', '')
try:
    input = __duck_json.loads(__duck_raw_input) if __duck_raw_input else ''
except Exception:
    input = __duck_raw_input

def print(*args, sep=' ', end='\\n', file=None, flush=False):
    text = sep.join(str(a) for a in args) + end
    __duck_sys.stdout.write(%s + __duck_json.dumps(text, ensure_ascii=False) + '\\n')

def print_html(html):
    __duck_sys.stdout.write(%s + __duck_json.dumps(str(html), ensure_ascii=False) + '\\n')
""".strip() % (json.dumps(TEXT_MARKER), json.dumps(HTML_MARKER))
    return prelude + "\n" + code


def _load_lua_runtime() -> Any:
    """延迟导入 lupa，避免未安装时影响其他语言。"""
    try:
        import importlib
        module = importlib.import_module("lupa")
    except ImportError as e:
        raise ValueError(
            "未安装 lupa 库，无法运行 Lua 脚本（请执行 pip install lupa）"
        ) from e
    return getattr(module, "LuaRuntime")


def build_lua_source(code: str, timeout: int) -> str:
    """构造 Lua 执行源码：注入 print / print_html 与基于 os.clock 的超时钩子。"""
    prelude = """
local __duck_deadline = os.clock() + %d
debug.sethook(function()
    if os.clock() > __duck_deadline then
        error('Lua execution timeout (%d seconds)')
    end
end, '', 1000)

-- 禁用文件、进程与 Python 互操作；保留 os.time/os.date/os.clock 等只读能力
os.execute = nil
os.remove = nil
os.rename = nil
os.exit = nil
os.getenv = nil
io = nil
python = nil
debug = nil

function print(...)
    local n = select('#', ...)
    local values = {}
    for i = 1, n do
        values[i] = tostring((select(i, ...)))
    end
    __duck_emit('text', table.concat(values, '\\t'))
end

function print_html(html)
    __duck_emit('html', tostring(html))
end
""".strip() % (timeout, timeout)
    return prelude + "\n" + code


def run_lua_script(code: str, input_text: str, timeout: int) -> Dict[str, Any]:
    """用 lupa 在服务端执行 Lua，返回与其他语言一致的有序输出片段。"""
    if len(code) > MAX_CODE_LENGTH:
        raise ValueError("代码过长（上限 %d 字节）" % MAX_CODE_LENGTH)
    if len(input_text) > MAX_INPUT_LENGTH:
        raise ValueError("输入过长（上限 %d 字节）" % MAX_INPUT_LENGTH)

    lua_runtime_cls = _load_lua_runtime()
    parts: List[Dict[str, str]] = []

    def emit(kind: Any, content: Any) -> None:
        parts.append({"type": str(kind), "content": str(content)})

    lua = lua_runtime_cls()
    lua.globals()["__duck_emit"] = emit
    lua.globals()["input"] = input_text
    returncode = 0
    try:
        lua.execute(build_lua_source(code, timeout))
    except Exception as e:
        returncode = 1
        parts.append({"type": "text", "content": "[error] " + str(e)})
    return {"parts": parts, "returncode": returncode}


def parse_process_output(stdout: bytes, stderr: bytes, returncode: int) -> Dict[str, Any]:
    """把 stdout/stderr 按输出顺序解析成有序片段列表。

    print() 以 TEXT_MARKER 标记、print_html() 以 HTML_MARKER 标记，两者
    都以单行 JSON 承载内容。解析时按行顺序产出 parts，保留两类输出的
    先后顺序；未标记的裸行（如解释器异常）按文本片段兜底。
    """
    parts: List[Dict[str, str]] = []
    stdout_text = stdout.decode("utf-8", errors="replace")
    for line in stdout_text.splitlines():
        if line.startswith(TEXT_MARKER):
            parts.append({"type": "text", "content": _decode_marked_value(line, TEXT_MARKER, line)})
        elif line.startswith(HTML_MARKER):
            parts.append({"type": "html", "content": _decode_marked_value(line, HTML_MARKER, line)})
        else:
            parts.append({"type": "text", "content": line})
    stderr_text = stderr.decode("utf-8", errors="replace").strip()
    if stderr_text:
        parts.append({"type": "text", "content": "[stderr] " + stderr_text})
    return {
        "parts": parts,
        "returncode": returncode,
    }


def _decode_marked_value(line: str, marker: str, fallback: str) -> str:
    """解码标记行的 JSON 负载；解析失败时回退为整行文本。"""
    try:
        return str(json.loads(line[len(marker):]))
    except (TypeError, ValueError):
        return fallback


def _run_command(
    command: List[str],
    code: str,
    input_text: str,
    timeout: int,
) -> Dict[str, Any]:
    """在临时目录中执行脚本，避免脚本文件污染存储目录。"""
    if len(code) > MAX_CODE_LENGTH:
        raise ValueError("代码过长（上限 %d 字节）" % MAX_CODE_LENGTH)
    if len(input_text) > MAX_INPUT_LENGTH:
        raise ValueError("输入过长（上限 %d 字节）" % MAX_INPUT_LENGTH)

    env = dict(os.environ)
    env["DUCK_SCRIPT_INPUT"] = input_text
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"

    with tempfile.TemporaryDirectory(prefix="duck-script-") as temp_dir:
        script_path = os.path.join(temp_dir, "main")
        with open(script_path, "w", encoding="utf-8", newline="") as fp:
            fp.write(code)
        try:
            proc = subprocess.Popen(
                command + [script_path],
                cwd=temp_dir,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate()
            result = parse_process_output(stdout, stderr, -1)
            result["parts"].append({
                "type": "text",
                "content": "执行超时，已终止（%d 秒）" % timeout,
            })
            return result
    return parse_process_output(stdout, stderr, proc.returncode)


def _resolve_node() -> Optional[str]:
    """定位 Node.js 可执行文件。"""
    configured = os.environ.get("DUCK_NODE_BIN", "").strip()
    if configured and os.path.isfile(configured):
        return configured
    return shutil.which("node")


def run_script(lang: Any, code: Any, input_text: Any = "", timeout: Any = None) -> Dict[str, Any]:
    """执行脚本并返回有序输出片段 parts。"""
    normalized = normalize_lang(lang)
    source = str(code or "")
    text_input = str(input_text or "")

    seconds = DEFAULT_TIMEOUT if timeout is None else int(timeout)
    seconds = max(1, min(seconds, MAX_TIMEOUT))

    if not source.strip():
        raise ValueError("代码不能为空")

    started = time.time()
    if normalized == "lua":
        result = run_lua_script(source, text_input, seconds)
    elif normalized == "js":
        node = _resolve_node()
        if not node:
            raise ValueError("未找到 Node.js，无法运行 JavaScript 脚本")
        result = _run_command(
            [node], build_js_source(source, text_input), text_input, seconds
        )
    else:
        import sys
        python = sys.executable
        result = _run_command(
            [python], build_python_source(source), text_input, seconds
        )

    result["lang"] = normalized
    result["duration_ms"] = int((time.time() - started) * 1000)
    return result


def get_runtime(lang: Any) -> Dict[str, Any]:
    """返回语言运行环境的可用状态。"""
    normalized = normalize_lang(lang)
    if normalized == "lua":
        try:
            import importlib
            module = importlib.import_module("lupa")
            version = getattr(module, "__version__", "unknown")
            detail = "lupa %s / Lua 5.4（服务端执行）" % version
            available = True
        except ImportError:
            detail = "未安装 lupa，请执行 pip install lupa"
            available = False
        return {
            "lang": normalized,
            "engine": "lupa",
            "available": available,
            "detail": detail,
        }
    if normalized == "js":
        return {
            "lang": normalized,
            "engine": "browser",
            "available": True,
            "detail": "使用浏览器内置 JavaScript 引擎执行",
        }
    return {
        "lang": normalized,
        "engine": "python",
        "available": True,
        "detail": "使用 Web 服务器当前使用的 Python 解释器",
    }


class _ScriptsBase:
    """处理器公共能力：本地访问限制与请求体解析。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """脚本接口可执行任意代码，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise ValueError("请求体为空")
        data = json.loads(request.body.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def _query_lang(self, request: Any) -> str:
        return normalize_lang(request.query.get("lang", ""))


class ScriptsFilesHandler(_ScriptsBase):
    """GET /api/scripts/files?lang=js — 列出脚本文件与运行环境。"""

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = list_scripts(request.query.get("lang", ""))
            data["runtime"] = get_runtime(data["lang"])
            return ok(data)
        except (OSError, ValueError) as e:
            return fail(str(e))


class ScriptsFileHandler(_ScriptsBase):
    """GET/DELETE /api/scripts/file — 读取或删除脚本。"""

    def do_GET(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = read_script(
                request.query.get("lang", ""), request.query.get("name", "")
            )
            return ok(data)
        except (OSError, ValueError) as e:
            return fail(str(e))

    def do_DELETE(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            path = delete_script(
                request.query.get("lang", ""), request.query.get("name", "")
            )
            return ok({"path": path, "name": os.path.basename(path)})
        except (OSError, ValueError) as e:
            return fail(str(e))


class ScriptsSaveHandler(_ScriptsBase):
    """POST /api/scripts/file — 保存脚本。"""

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            path = save_script(
                data.get("lang", ""),
                data.get("name", ""),
                data.get("content", ""),
                bool(data.get("overwrite", True)),
            )
            return ok({"path": path, "name": os.path.basename(path)})
        except FileExistsError as e:
            return fail(str(e), code=2)
        except (OSError, ValueError) as e:
            return fail(str(e))


class ScriptsRunHandler(_ScriptsBase):
    """POST /api/scripts/run — 执行 Python 或 Lua 脚本（JS 兼容接口）。"""

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            result = run_script(
                data.get("lang", ""),
                data.get("code", ""),
                data.get("input", ""),
                data.get("timeout"),
            )
            return ok(result)
        except (OSError, ValueError, TypeError) as e:
            return fail(str(e))


class ScriptsRenameHandler(_ScriptsBase):
    """POST /api/scripts/rename — 重命名脚本。"""

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            path = rename_script(
                data.get("lang", ""),
                data.get("old_name", ""),
                data.get("new_name", ""),
            )
            return ok({"path": path, "name": os.path.basename(path)})
        except FileExistsError as e:
            return fail(str(e), code=2)
        except (OSError, ValueError) as e:
            return fail(str(e))


HANDLERS: Dict[str, Any] = {
    "/api/scripts/files": ScriptsFilesHandler,
    "/api/scripts/file": ScriptsFileHandler,
    "/api/scripts/save": ScriptsSaveHandler,
    "/api/scripts/run": ScriptsRunHandler,
    "/api/scripts/rename": ScriptsRenameHandler,
}
