# -*- coding: utf-8 -*-
"""Web 服务访问令牌（Token）校验，参考 duck-files 的 auth_service 实现。

令牌来源（优先级从高到低）：
1. 命令行 ``--token`` / 环境变量 ``DUCK_SERVER_TOKEN``（仅本次进程生效）；
2. ``~/.duck-rush/data/duck-server/auth.json`` 的 ``auth.token``（首次启动自动
   生成并原子写回持久化）；
3. ``--no-auth`` / 环境变量 ``DUCK_SERVER_NO_AUTH=1``：本次进程关闭校验。

校验通道（任一命中即视为已授权）：
- Cookie ``duck_token``（HttpOnly + SameSite=Lax，30 天）：浏览器登录一次后，
  页面、静态资源、后续所有 API 请求自动携带；
- 请求头 ``X-Duck-Token: <token>`` 或 ``Authorization: Bearer <token>``：脚本/curl；
- 查询参数 ``?token=<token>``：免登录直达链接，命中后写入/覆盖 Cookie；前端会在
  后续请求中透传该令牌，适配不保存 HttpOnly Cookie 的内嵌预览面板。

本模块只负责令牌配置、判定、限流与登录页渲染；HTTP 拦截在 ``webserver_util``。
"""

import hmac
import html
import json
import os
import secrets
import tempfile
import time
from http.cookies import SimpleCookie
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlencode, parse_qsl, urlsplit, urlunsplit

from duck_utils import os_util

COOKIE_NAME: str = "duck_token"
HEADER_NAME: str = "X-Duck-Token"
TOKEN_ENV_VAR: str = "DUCK_SERVER_TOKEN"
NO_AUTH_ENV_VAR: str = "DUCK_SERVER_NO_AUTH"
CONFIG_CMD: str = "duck-server"
CONFIG_FILE_NAME: str = "auth.json"
TOKEN_FILE_NAME: str = "token"
COOKIE_MAX_AGE: int = 30 * 24 * 3600    # 30 天
MIN_TOKEN_LEN: int = 8                  # 太短的令牌几乎等于没有保护
TOKEN_BYTES: int = 24                   # token_urlsafe(24) -> 32 字符
DEFAULT_NEXT: str = "/"

PUBLIC_EXACT_PATHS: frozenset = frozenset({"/login", "/logout", "/favicon.ico"})

LOGIN_LIMITER_WINDOW: float = 60.0
LOGIN_LIMITER_MAX_FAILURES: int = 10

DEFAULT_CONFIG: Dict[str, Any] = {"enabled": True, "token": ""}


def config_path(config_dir: Optional[str] = None) -> str:
    """返回 auth.json 的绝对路径。"""
    base = config_dir or os_util.get_command_data_dir(CONFIG_CMD)
    return os.path.join(base, CONFIG_FILE_NAME)


def load_config(config_dir: Optional[str] = None) -> Dict[str, Any]:
    """读取持久化配置；文件缺失或内容异常时回退默认值。"""
    path = config_path(config_dir)
    try:
        with open(path, "r", encoding="utf-8") as fp:
            raw = json.load(fp)
    except (OSError, ValueError):
        return dict(DEFAULT_CONFIG)
    if not isinstance(raw, dict):
        return dict(DEFAULT_CONFIG)
    enabled = bool(raw.get("enabled", True))
    token_value = raw.get("token", "")
    if not isinstance(token_value, str):
        token_value = ""
    return {"enabled": enabled, "token": token_value.strip()}


def save_config(data: Dict[str, Any], config_dir: Optional[str] = None) -> bool:
    """原子写入 auth.json；目标为符号链接时拒绝写入。"""
    path = config_path(config_dir)
    if os.path.islink(path):
        return False
    parent = os.path.dirname(path)
    try:
        os.makedirs(parent, exist_ok=True)
        content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        fd, tmp_path = tempfile.mkstemp(prefix=".auth-", suffix=".tmp", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                fp.write(content)
            os.replace(tmp_path, path)
            return True
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    except OSError:
        return False


def token_file_path(config_dir: Optional[str] = None) -> str:
    """返回纯文本 token 文件路径，便于启动器与脚本直接读取。"""
    base = config_dir or os_util.get_command_data_dir(CONFIG_CMD)
    return os.path.join(base, TOKEN_FILE_NAME)


def save_token_file(token_value: str, config_dir: Optional[str] = None) -> bool:
    """原子写入本次生效的 token；目标为符号链接时拒绝写入。"""
    path = token_file_path(config_dir)
    if os.path.islink(path):
        return False
    parent = os.path.dirname(path)
    try:
        os.makedirs(parent, exist_ok=True)
        value = str(token_value or "").strip()
        if not value:
            return False
        fd, tmp_path = tempfile.mkstemp(prefix=".token-", suffix=".tmp", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="ascii") as fp:
                fp.write(value + "\n")
            os.replace(tmp_path, path)
            return True
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
    except OSError:
        return False


def read_token_file(config_dir: Optional[str] = None) -> str:
    """读取生效 token；纯文本文件缺失时回退到 auth.json（兼容旧服务）。"""
    try:
        with open(token_file_path(config_dir), "r", encoding="utf-8") as fp:
            value = fp.read().strip()
        if value:
            return value
    except OSError:
        pass
    cfg = load_config(config_dir)
    return str(cfg["token"]) if cfg["enabled"] else ""


def _env_flag(name: str) -> bool:
    return str(os.environ.get(name, "") or "").strip().lower() in ("1", "true", "yes", "on")


def resolve_auth(
    cli_token: Optional[str] = None,
    no_auth: bool = False,
    config_dir: Optional[str] = None,
) -> Tuple[bool, str]:
    """解析本次进程生效的 ``(是否启用校验, 令牌)``。

    启用且尚无令牌时自动生成并持久化，重启后保持不变（与 duck-files 一致）。
    """
    if no_auth or _env_flag(NO_AUTH_ENV_VAR):
        return False, ""
    cfg = load_config(config_dir)
    enabled = bool(cfg["enabled"])
    override = str(cli_token if cli_token is not None else os.environ.get(TOKEN_ENV_VAR, "") or "").strip()
    token_value = override or str(cfg["token"]).strip()
    if enabled and not token_value:
        token_value = secrets.token_urlsafe(TOKEN_BYTES)
        cfg["enabled"] = True
        cfg["token"] = token_value
        save_config(cfg, config_dir)
    if enabled and token_value:
        # 把本次实际生效的令牌落盘，供 duck-web-tools 在端口占用时读取拼接免登录 URL
        save_token_file(token_value, config_dir)
    return enabled, token_value


def is_valid(candidate: str, expected: str) -> bool:
    """常量时间比较，避免通过响应耗时逐位试探令牌。"""
    if not expected or not candidate:
        return False
    return hmac.compare_digest(str(candidate), str(expected))


def is_public_path(path: str) -> bool:
    """登录与退出入口无需令牌，避免登录页自己被拦住的死循环。"""
    return path in PUBLIC_EXACT_PATHS


def _bearer(value: str) -> str:
    text = str(value or "").strip()
    return text[7:].strip() if text.lower().startswith("bearer ") else ""


def parse_cookie_value(raw: str, name: str = COOKIE_NAME) -> str:
    """从 Cookie 请求头中提取指定键的值。"""
    cookie = SimpleCookie()
    try:
        cookie.load(str(raw or ""))
    except Exception:
        return ""
    morsel = cookie.get(name)
    return morsel.value if morsel is not None else ""


def _token_candidates(
    headers: Any,
    cookie_header: str = "",
    query: Optional[Dict[str, str]] = None,
) -> Tuple[str, ...]:
    """按 请求头 → Authorization → Cookie → 查询参数 列出全部候选令牌。"""
    return (
        str(headers.get(HEADER_NAME, "") or "") if headers is not None else "",
        _bearer(str(headers.get("Authorization", "") or "")) if headers is not None else "",
        parse_cookie_value(cookie_header),
        str((query or {}).get("token", "") or ""),
    )


def extract_request_tokens(
    headers: Any,
    cookie_header: str = "",
    query: Optional[Dict[str, str]] = None,
) -> List[str]:
    """返回请求中所有非空的候选令牌（供任一匹配校验，避免旧 Cookie 遮蔽新 URL 令牌）。"""
    return [value for raw in _token_candidates(headers, cookie_header, query)
            for value in [raw.strip()] if value]


def extract_request_token(
    headers: Any,
    cookie_header: str = "",
    query: Optional[Dict[str, str]] = None,
) -> str:
    """取优先级最高的非空候选令牌。"""
    for raw in _token_candidates(headers, cookie_header, query):
        value = raw.strip()
        if value:
            return value
    return ""


def is_valid_any(candidates: List[str], expected: str) -> bool:
    """任一候选令牌与期望值一致即通过；使用常量时间比较。"""
    if not expected:
        return False
    for raw in candidates:
        if is_valid(raw, expected):
            return True
    return False


def set_cookie_header(token_value: str, secure: bool = False, clear: bool = False) -> str:
    """构造 HttpOnly Cookie 响应头（写入或清除）。"""
    parts = ["%s=%s" % (COOKIE_NAME, quote(token_value, safe=""))]
    parts.append("Max-Age=%d" % (0 if clear else COOKIE_MAX_AGE))
    parts.append("Path=/")
    parts.append("HttpOnly")
    parts.append("SameSite=Lax")
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def safe_next(raw: str, default: str = DEFAULT_NEXT) -> str:
    """只允许站内相对路径，防止登录后被带去外部站点（开放重定向）。"""
    value = str(raw or "").strip()
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return default
    if "\r" in value or "\n" in value:
        return default
    return value


def strip_token(url: str) -> str:
    """去掉 URL 中的 token 参数，保留 session 等其他查询参数。"""
    parts = urlsplit(str(url or ""))
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k != "token"]
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(pairs), parts.fragment))


def browser_url(url: str, token_value: str) -> str:
    """构造带令牌的免登录直达地址。"""
    if not token_value:
        return url
    sep = "&" if "?" in url else "?"
    return url + sep + urlencode({"token": token_value})


class LoginLimiter:
    """登录失败频次限制：同一来源 60 秒内失败超过上限则暂时拒绝。"""

    WINDOW_SECONDS: float = LOGIN_LIMITER_WINDOW
    MAX_FAILURES: int = LOGIN_LIMITER_MAX_FAILURES

    def __init__(self) -> None:
        self._failures: Dict[str, List[float]] = {}

    def _recent(self, key: str, now: float) -> List[float]:
        return [t for t in self._failures.get(key, []) if now - t < self.WINDOW_SECONDS]

    def blocked(self, key: str) -> bool:
        now = time.time()
        recent = self._recent(key, now)
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
        return len(recent) >= self.MAX_FAILURES

    def fail(self, key: str) -> None:
        now = time.time()
        self._failures[key] = self._recent(key, now) + [now]

    def success(self, key: str) -> None:
        self._failures.pop(key, None)


LIMITER = LoginLimiter()


def render_login_page(next_path: str, error: str = "", status: int = 200) -> Tuple[int, str]:
    """渲染自包含的登录页（内联样式，不依赖外部静态资源）。"""
    target = html.escape(safe_next(next_path), quote=True)
    error_html = (
        '<div class="error" role="alert">%s</div>' % html.escape(error)
        if error else ""
    )
    page = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="robots" content="noindex, nofollow">
<link rel="icon" href="data:,">
<title>登录 · Duck Web Tools</title>
<style>
:root{color-scheme:light dark}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
padding:20px;background:#f4f6fb;color:#1c2434;font:14px/1.6 -apple-system,BlinkMacSystemFont,
"Segoe UI","Microsoft YaHei",sans-serif}
@media(prefers-color-scheme:dark){body{background:#151a24;color:#e6ebf5}}
.card{width:100%;max-width:380px;padding:32px;border-radius:14px;background:#fff;
box-shadow:0 12px 40px rgba(25,40,80,.10);border:1px solid rgba(120,140,180,.15)}
@media(prefers-color-scheme:dark){.card{background:#1e2533;box-shadow:0 12px 40px rgba(0,0,0,.35)}}
.brand{display:flex;align-items:center;gap:8px;font-weight:700;font-size:15px;margin-bottom:18px}
.dot{width:10px;height:10px;border-radius:50%;background:#3b82f6;box-shadow:0 0 0 4px rgba(59,130,246,.15)}
h1{margin:0 0 8px;font-size:20px;font-weight:650}
.hint{margin:0 0 18px;color:#64748b;font-size:13px}
@media(prefers-color-scheme:dark){.hint{color:#9aa7bd}}
.error{padding:10px 12px;margin-bottom:16px;border-radius:8px;background:#fef2f2;
color:#b91c1c;border:1px solid #fecaca;font-size:13px}
@media(prefers-color-scheme:dark){.error{background:#3b1d22;color:#fca5a5;border-color:#7f3038}}
label{display:block;font-weight:600;margin-bottom:6px;font-size:13px}
input[type=password],input[type=text]{width:100%;padding:10px 12px;border-radius:8px;
border:1px solid #cbd5e1;background:#fff;color:#1c2434;font-size:14px;outline:none}
input:focus{border-color:#3b82f6;box-shadow:0 0 0 3px rgba(59,130,246,.18)}
@media(prefers-color-scheme:dark){input[type=password],input[type=text]{background:#141a26;
color:#e6ebf5;border-color:#3b475d}}
.show{margin:10px 0 18px;display:flex;align-items:center;gap:6px;font-weight:400;
color:#64748b;cursor:pointer;font-size:13px}
button{width:100%;padding:10px 16px;border:0;border-radius:8px;background:#2563eb;
color:#fff;font-size:14px;font-weight:600;cursor:pointer}
button:hover{background:#1d4ed8}
.foot{margin-top:18px;color:#64748b;font-size:12px}
code{background:rgba(100,116,139,.12);padding:1px 5px;border-radius:4px}
</style>
</head>
<body>
<main class="card">
  <div class="brand"><span class="dot"></span><span>Duck Web Tools</span></div>
  <h1>需要访问令牌</h1>
  <p class="hint">输入服务启动时生成的访问令牌后即可进入 Web 工具与终端。</p>
  __ERROR__
  <form method="post" action="/login" autocomplete="off">
    <input type="hidden" name="next" value="__NEXT__">
    <label for="inp-token">访问令牌</label>
    <input id="inp-token" type="password" name="token" placeholder="粘贴访问令牌"
           autocomplete="current-password" autofocus required>
    <label class="show"><input id="chk-show" type="checkbox"> 显示令牌</label>
    <button type="submit">进入</button>
  </form>
  <p class="foot">令牌见服务启动输出，或 <code>~/.duck-rush/data/duck-server/auth.json</code>。</p>
</main>
<script>
(function(){
  var cb=document.getElementById("chk-show");
  var input=document.getElementById("inp-token");
  if(cb&&input){cb.addEventListener("change",function(){input.type=cb.checked?"text":"password";});}
})();
</script>
</body>
</html>
""".replace("__ERROR__", error_html).replace("__NEXT__", target)
    return status, page
