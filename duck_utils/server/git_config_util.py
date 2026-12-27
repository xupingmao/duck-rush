# -*- coding: utf-8 -*-
"""Git 配置共享核心（供 Web 接口与后续 CLI 复用）。

封装 ``git config`` 的安全读写：所有调用均为参数化列表（``shell=False``），
不接受任意命令行；配置项 key / value、仓库路径与原始文件内容均有明确上限，
仅允许本机访问，避免命令注入与无界读取。

约定：
- 作用域为 ``global`` / ``system`` / ``local``；``system`` 只读，防止越权修改系统文件；
- ``local`` 必须指定一个已存在的 git 仓库路径；
- 原始配置文件写入前先写同目录临时文件并用 ``git config --file`` 校验语法，
  通过后再备份原文件并原子替换目标文件。
"""

import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from duck_utils.os_util import get_command_data_dir

ALLOWED_CLIENT_HOSTS: Tuple[str, ...] = ("127.0.0.1", "::1", "localhost")
COMMAND_TIMEOUT: float = 10.0
MAX_REQUEST_BYTES: int = 256 * 1024
MAX_OUTPUT_BYTES: int = 2 * 1024 * 1024
MAX_KEY_BYTES: int = 256
MAX_VALUE_BYTES: int = 4096
MAX_RAW_BYTES: int = 1024 * 1024
MAX_ENTRIES: int = 500
MAX_BACKUP_BYTES: int = 10 * 1024 * 1024
MAX_BACKUPS: int = 20

SCOPES: Tuple[str, ...] = ("global", "system", "local")
WRITABLE_SCOPES: Tuple[str, ...] = ("global", "local")
ALLOWED_CONFIG_FILENAMES: Tuple[str, ...] = (".gitconfig", "gitconfig", "config")

_SECTION_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*$")

# 常用配置项清单（前端按 group 分组渲染，点击即可编辑）
COMMON_KEYS: List[Dict[str, str]] = [
    {
        "key": "user.name", "group": "identity", "label": "提交用户名", "placeholder": "如 Zhang San",
        "example": "Zhang San", "description": "提交时记录的作者姓名，会显示在 git log 与 git blame 中。",
    },
    {
        "key": "user.email", "group": "identity", "label": "提交邮箱", "placeholder": "如 name@example.com",
        "example": "zhangsan@example.com", "description": "提交时记录的作者邮箱，需与代码托管平台账号邮箱一致才能关联贡献。",
    },
    {
        "key": "init.defaultBranch", "group": "identity", "label": "默认分支名", "placeholder": "如 main",
        "example": "main", "description": "执行 git init 初始化新仓库时创建的默认分支名称。",
    },
    {
        "key": "core.editor", "group": "editor", "label": "默认编辑器", "placeholder": "如 vim / code --wait",
        "example": "code --wait", "description": "git commit、git rebase 等需要编辑文本时调用的命令；带参数的命令需等待编辑器关闭。",
    },
    {
        "key": "core.autocrlf", "group": "editor", "label": "换行符转换", "placeholder": "true / false / input",
        "example": "true", "description": "自动转换 CRLF/LF：Windows 常用 true，Linux/macOS 常用 input，关闭转换填 false。",
    },
    {
        "key": "core.ignorecase", "group": "editor", "label": "忽略文件名大小写", "placeholder": "true / false",
        "example": "true", "description": "是否忽略文件名大小写差异；Windows/macOS 默认 true，Linux 默认 false。",
    },
    {
        "key": "core.longpaths", "group": "editor", "label": "Windows 长路径", "placeholder": "true / false",
        "example": "true", "description": "Windows 上允许超过 260 字符的长路径，检出层级较深的仓库时建议开启。",
    },
    {
        "key": "pull.rebase", "group": "sync", "label": "拉取使用 rebase", "placeholder": "false / true / merges",
        "example": "true", "description": "git pull 的默认合并策略：false 用 merge，true 用 rebase，merges 仅重放本地分叉提交。",
    },
    {
        "key": "push.default", "group": "sync", "label": "推送默认行为", "placeholder": "simple / current / upstream",
        "example": "simple", "description": "未显式指定远端分支时 git push 的默认行为，推荐 simple（只推送同名上游分支）。",
    },
    {
        "key": "push.autoSetupRemote", "group": "sync", "label": "推送时自动建立上游", "placeholder": "true / false",
        "example": "true", "description": "首次推送新分支时自动建立远端跟踪分支，无需再执行 git push -u。",
    },
    {
        "key": "http.proxy", "group": "network", "label": "HTTP 代理", "placeholder": "http://127.0.0.1:7890",
        "example": "http://127.0.0.1:7890", "description": "通过 HTTP 协议访问远端仓库时使用的代理地址，删除该项即可取消代理。",
    },
    {
        "key": "https.proxy", "group": "network", "label": "HTTPS 代理", "placeholder": "http://127.0.0.1:7890",
        "example": "http://127.0.0.1:7890", "description": "通过 HTTPS 协议访问远端仓库时使用的代理地址，通常指向本机代理端口。",
    },
    {
        "key": "http.sslVerify", "group": "network", "label": "校验 SSL 证书", "placeholder": "true / false",
        "example": "false", "description": "是否校验 HTTPS 证书；仅在内网自签名证书等特殊场景才临时设为 false。",
    },
    {
        "key": "credential.helper", "group": "network", "label": "凭据管理器", "placeholder": "如 manager / store / cache",
        "example": "manager", "description": "账号密码的保存方式：manager 用系统凭据管理器，store 明文存储，cache 临时缓存。",
    },
    {
        "key": "alias.st", "group": "alias", "label": "别名 st", "placeholder": "status -sb",
        "example": "status -sb", "description": "把 git status -sb 缩短为 git st，快速查看简洁的工作区状态。",
    },
    {
        "key": "alias.lg", "group": "alias", "label": "别名 lg", "placeholder": "log --oneline --graph --decorate",
        "example": "log --oneline --graph --decorate --all", "description": "把图形化提交日志缩短为 git lg，直观查看分支与提交拓扑。",
    },
    {
        "key": "alias.co", "group": "alias", "label": "别名 co", "placeholder": "checkout",
        "example": "checkout", "description": "把 git checkout 缩短为 git co，例如 git co main 切换分支。",
    },
    {
        "key": "alias.cm", "group": "alias", "label": "别名 cm", "placeholder": "commit -m",
        "example": "commit -m", "description": "为带提交说明的提交定义别名，例如 git cm \"fix bug\"。",
    },
    {
        "key": "diff.tool", "group": "tool", "label": "差异对比工具", "placeholder": "如 vscode / meld",
        "example": "vscode", "description": "git difftool 调用外部工具查看文件差异，需先安装对应工具。",
    },
    {
        "key": "merge.tool", "group": "tool", "label": "冲突合并工具", "placeholder": "如 vscode / meld",
        "example": "vscode", "description": "git mergetool 调用外部工具解决合并冲突，需先安装对应工具。",
    },
]


class GitConfigError(Exception):
    """git 配置读写或参数校验失败。"""

    def __init__(self, message: str, code: int = 400) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class ConfigEntry:
    """一条 git 配置项及其来源信息。"""

    key: str
    value: str
    scope: str
    origin: str = ""
    file: str = ""
    implicit: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "value": self.value,
            "scope": self.scope,
            "origin": self.origin,
            "file": self.file,
            "implicit": self.implicit,
        }


def _check_bytes(text: str, limit: int, label: str) -> None:
    if len(text.encode("utf-8")) > limit:
        raise GitConfigError("%s超过上限 %d 字节" % (label, limit))


def validate_scope(scope: str) -> str:
    """校验并返回作用域名称。"""
    value = str(scope or "global").strip().lower()
    if value not in SCOPES:
        raise GitConfigError("不支持的配置作用域: %s（仅支持 %s）" % (value, ", ".join(SCOPES)))
    return value


def validate_writable_scope(scope: str) -> str:
    """校验可写作用域（system 只读）。"""
    value = validate_scope(scope)
    if value not in WRITABLE_SCOPES:
        raise GitConfigError("系统级配置只读，请在终端以管理员权限修改", code=403)
    return value


def validate_key(key: str) -> str:
    """校验 git config 的 key，禁止选项注入与畸形 section。"""
    value = str(key or "").strip()
    if not value:
        raise GitConfigError("配置项 key 不能为空")
    _check_bytes(value, MAX_KEY_BYTES, "配置项 key")
    if value.startswith("-") or any(ch.isspace() or ch in "\x00\n\r" for ch in value):
        raise GitConfigError("配置项 key 含非法字符: %s" % value)
    if ".." in value:
        raise GitConfigError("配置项 key 不能包含 '..': %s" % value)
    parts = value.split(".")
    if len(parts) < 2:
        raise GitConfigError("配置项 key 必须包含 section 与变量名，如 user.name")
    if not _SECTION_RE.match(parts[0]) or not _SECTION_RE.match(parts[-1]):
        raise GitConfigError("配置项 key 的 section / 变量名不合法: %s" % value)
    for part in parts[1:-1]:
        if not part or part.startswith("-") or part.endswith("\\"):
            raise GitConfigError("配置项 key 的 subsection 不合法: %s" % value)
    return value


def validate_value(value: str) -> str:
    """校验配置值长度与非法字符。"""
    text = "" if value is None else str(value)
    if "\x00" in text:
        raise GitConfigError("配置值不能包含 NUL 字符")
    _check_bytes(text, MAX_VALUE_BYTES, "配置值")
    return text


def _git_env() -> Dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    return env


def _run_git(args: Sequence[str], cwd: str) -> str:
    """执行一条参数化的 git 命令，按字节上限截断输出。"""
    cmd = ["git", "-c", "core.quotepath=false"] + list(args)
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            timeout=COMMAND_TIMEOUT,
            env=_git_env(),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise GitConfigError("git 命令执行超时 (%.0fs)" % COMMAND_TIMEOUT, code=504) from exc
    except OSError as exc:
        raise GitConfigError("无法执行 git: %s" % exc, code=500) from exc

    out = proc.stdout[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace")
    err = proc.stderr[:4000].decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise GitConfigError(err.strip() or ("git 命令失败 (exit %d)" % proc.returncode), code=400)
    return out


def resolve_repo(repo: Optional[str] = None) -> Optional[str]:
    """把仓库路径解析为 git 仓库根；非仓库路径抛出 GitConfigError。"""
    if not repo or not str(repo).strip():
        return None
    raw = os.path.realpath(str(repo).strip())
    if not os.path.isdir(raw):
        raise GitConfigError("仓库路径不存在: %s" % raw)
    try:
        top = _run_git(["-C", raw, "rev-parse", "--show-toplevel"], raw).strip()
    except GitConfigError as exc:
        raise GitConfigError("不是有效的 git 仓库: %s" % raw) from exc
    return os.path.realpath(top) if top else raw


def _cwd_for(repo: Optional[str], scope: str) -> str:
    resolved = resolve_repo(repo)
    if scope == "local" and resolved is None:
        raise GitConfigError("仓库级配置需要指定有效的 git 仓库路径")
    return resolved or os.getcwd()


def parse_config_null(raw: str, default_scope: str = "") -> List[ConfigEntry]:
    """解析 ``git config --list --show-origin [--show-scope] --null`` 的输出。

    每条记录由 NUL 分隔为 ``[scope,] origin, key[\\nvalue]``；无 ``\\n`` 表示
    无显式值的布尔型键（如 ``[alias]\\n\\tfoo``）。
    """
    fields = raw.split("\x00")
    if fields and fields[-1] == "":
        fields.pop()
    entries: List[ConfigEntry] = []
    index = 0
    while index < len(fields):
        if index + 1 >= len(fields):
            break
        scope = default_scope
        origin = fields[index]
        if origin in SCOPES and index + 3 <= len(fields):
            # --show-scope 启用时首字段是作用域，第二字段才是 origin
            scope = origin
            origin = fields[index + 1]
            index += 1
        kv = fields[index + 1]
        if "\n" in kv:
            key, value = kv.split("\n", 1)
            implicit = False
        else:
            key, value = kv, ""
            implicit = True
        if key:
            entries.append(
                ConfigEntry(
                    key=key,
                    value=value,
                    scope=scope,
                    origin=origin,
                    file=origin[5:] if origin.startswith("file:") else "",
                    implicit=implicit,
                )
            )
        index += 2
    if len(entries) > MAX_ENTRIES:
        raise GitConfigError("配置项数量超过上限 %d 条" % MAX_ENTRIES)
    return entries


def _origin_path(entry: ConfigEntry) -> str:
    return entry.file


def get_overview(scope: str = "global", repo: Optional[str] = None) -> Dict[str, Any]:
    """读取配置总览：生效链、当前作用域条目、来源文件与常用项。"""
    selected = validate_scope(scope)
    cwd = _cwd_for(repo, selected)
    raw = _run_git(["config", "--list", "--show-origin", "--show-scope", "--null"], cwd)
    effective = [e.to_dict() for e in parse_config_null(raw)]
    entries = [e for e in effective if e["scope"] == selected]
    sources: List[str] = []
    for item in effective:
        path = item.get("file") or ""
        if path and path not in sources:
            sources.append(path)
    effective_map: Dict[str, Dict[str, Any]] = {}
    for item in effective:
        effective_map[item["key"]] = item
    common: List[Dict[str, Any]] = []
    for meta in COMMON_KEYS:
        current = effective_map.get(meta["key"])
        common.append(
            dict(
                meta,
                value=current["value"] if current else "",
                scope=current["scope"] if current else "",
                origin=current["origin"] if current else "",
                configured=current is not None,
            )
        )
    version = _run_git(["--version"], cwd).strip()
    return {
        "scope": selected,
        "repo": resolve_repo(repo),
        "entries": entries,
        "effective": effective,
        "sources": sources,
        "common": common,
        "git_version": version,
        "limits": {
            "max_key_bytes": MAX_KEY_BYTES,
            "max_value_bytes": MAX_VALUE_BYTES,
            "max_raw_bytes": MAX_RAW_BYTES,
            "max_entries": MAX_ENTRIES,
            "writable_scopes": list(WRITABLE_SCOPES),
        },
    }


def set_entry(
    scope: str,
    key: str,
    value: str,
    repo: Optional[str] = None,
    replace_all: bool = True,
) -> Dict[str, Any]:
    """写入一条配置项，默认替换同名全部旧值。"""
    selected = validate_writable_scope(scope)
    safe_key = validate_key(key)
    safe_value = validate_value(value)
    cwd = _cwd_for(repo, selected)
    args = ["config", "--%s" % selected]
    if replace_all:
        args.append("--replace-all")
    args.extend([safe_key, safe_value])
    _run_git(args, cwd)
    return {"scope": selected, "key": safe_key, "value": safe_value, "repo": resolve_repo(repo)}


def unset_entry(
    scope: str,
    key: str,
    repo: Optional[str] = None,
    all_values: bool = True,
) -> Dict[str, Any]:
    """删除指定作用域下的配置项。"""
    selected = validate_writable_scope(scope)
    safe_key = validate_key(key)
    cwd = _cwd_for(repo, selected)
    args = ["config", "--%s" % selected, "--unset-all" if all_values else "--unset", safe_key]
    _run_git(args, cwd)
    return {"scope": selected, "key": safe_key, "repo": resolve_repo(repo)}


def _default_config_path(scope: str, cwd: str) -> str:
    """当配置文件尚无条目时，计算作用域对应的默认文件路径。"""
    if scope == "local":
        raw = _run_git(["rev-parse", "--git-path", "config"], cwd).strip()
        return os.path.realpath(os.path.join(cwd, raw)) if raw else ""
    if scope == "global":
        xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
        if xdg:
            return os.path.realpath(os.path.join(xdg, "git", "config"))
        home = os.environ.get("HOME") or os.environ.get("USERPROFILE") or ""
        return os.path.realpath(os.path.join(home, ".gitconfig")) if home else ""
    return ""


def resolve_config_file(scope: str, repo: Optional[str] = None) -> str:
    """定位指定作用域的配置文件路径，并做文件名与真实路径校验。"""
    selected = validate_scope(scope)
    cwd = _cwd_for(repo, selected)
    raw = _run_git(["config", "--%s" % selected, "--list", "--show-origin", "--null"], cwd)
    entries = parse_config_null(raw, default_scope=selected)
    for entry in entries:
        path = _origin_path(entry)
        if path:
            return _validate_config_path(path)
    return _validate_config_path(_default_config_path(selected, cwd))


def _validate_config_path(path: str) -> str:
    """仅允许真实存在的普通 git 配置文件（拒绝符号链接与非法文件名）。"""
    if not path:
        raise GitConfigError("无法定位该作用域的配置文件")
    real = os.path.realpath(path)
    if os.path.basename(real).lower() not in ALLOWED_CONFIG_FILENAMES:
        raise GitConfigError("不允许访问非 git 配置文件: %s" % os.path.basename(real))
    if os.path.islink(path):
        raise GitConfigError("拒绝访问符号链接指向的配置文件")
    if os.path.exists(real) and not os.path.isfile(real):
        raise GitConfigError("配置文件路径不是普通文件")
    return real


def get_raw_config(scope: str = "global", repo: Optional[str] = None) -> Dict[str, Any]:
    """读取指定作用域的原始配置文件内容（含字节上限）。"""
    selected = validate_scope(scope)
    path = resolve_config_file(selected, repo)
    if not os.path.isfile(path):
        return {"scope": selected, "path": path, "content": "", "exists": False}
    size = os.path.getsize(path)
    if size > MAX_RAW_BYTES:
        raise GitConfigError("配置文件超过上限 %d 字节" % MAX_RAW_BYTES)
    with open(path, "rb") as fp:
        data = fp.read(MAX_RAW_BYTES + 1)
    if len(data) > MAX_RAW_BYTES:
        raise GitConfigError("配置文件超过上限 %d 字节" % MAX_RAW_BYTES)
    return {
        "scope": selected,
        "path": path,
        "content": data.decode("utf-8", errors="replace"),
        "exists": True,
    }


def _backup_dir() -> str:
    return os.path.join(get_command_data_dir("duck-git-config"), "backups")


def _backup_file(path: str) -> str:
    """写入前备份原文件，限制备份目录总体积与份数。"""
    directory = _backup_dir()
    os.makedirs(directory, exist_ok=True)
    backups = sorted(
        os.path.join(directory, name)
        for name in os.listdir(directory)
        if name.endswith(".bak")
    )
    total = sum(os.path.getsize(p) for p in backups if os.path.isfile(p))
    while len(backups) > MAX_BACKUPS or total > MAX_BACKUP_BYTES:
        oldest = backups.pop(0)
        try:
            size = os.path.getsize(oldest)
            os.remove(oldest)
            total -= size
        except OSError:
            pass
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-%d" % (int(time.time() * 1000) % 1000)
    target = os.path.join(directory, "%s-%s.bak" % (stamp, os.path.basename(path)))
    with open(path, "rb") as src, open(target, "wb") as dst:
        dst.write(src.read(MAX_RAW_BYTES + 1))
    return target


def save_raw_config(scope: str, content: str, repo: Optional[str] = None) -> Dict[str, Any]:
    """校验语法后原子替换原始配置文件，并保留一份备份。"""
    selected = validate_writable_scope(scope)
    text = "" if content is None else str(content)
    _check_bytes(text, MAX_RAW_BYTES, "配置文件内容")
    data = text.encode("utf-8")
    path = resolve_config_file(selected, repo)
    parent = os.path.dirname(path)
    if not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".duck-git-config-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(data)
        # 先用 git 校验语法，避免把损坏的 INI 写进真实配置
        try:
            _run_git(["config", "--file", tmp, "--list", "--null"], parent)
        except GitConfigError as exc:
            raise GitConfigError("配置语法校验失败：%s" % exc) from exc
        backup = _backup_file(path) if os.path.isfile(path) else ""
        os.replace(tmp, path)
        return {"scope": selected, "path": path, "bytes": len(data), "backup": backup}
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
