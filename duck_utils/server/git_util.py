# -*- coding: utf-8 -*-
"""Git 仓库查询与安全操作共享核心（供 WSGI 接口与 CLI 复用）。

所有 git 调用均使用 ``subprocess.run(list, shell=False)``，不接受任意命令行
字符串，外部可传入的分支名、引用与文件路径都会经过白名单校验，避免命令注入。
只读查询与写操作分离，写操作限定在 ``ACTIONS`` 白名单内。

数据约定：
- 仓库根目录优先取参数 ``repo``，其次环境变量 ``DUCK_GIT_REPO``，再退回当前目录；
  均非 git 仓库时抛出 :class:`GitError`。
- 最近访问仓库记录放在 ``~/.duck-rush/data/duck-git/repos.json``。
"""

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from duck_utils.os_util import get_command_data_dir

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")
COMMAND_TIMEOUT = 20.0
MAX_OUTPUT_CHARS = 200000
MAX_LOG_LIMIT = 200
MAX_DIFF_CHARS = 300000

# Web 界面允许直接启动的项目自带 git 小工具（其余仅建议在终端运行）
WEB_TOOLS: Dict[str, str] = {
    "git-count-lines": "统计各作者提交行数",
    "git-push-all": "推送到所有远端",
    "git-pull-remote": "拉取当前分支远端更新",
}

# 项目工具清单（供 Web 界面展示与终端命令复制）
TOOL_CATALOG: List[Dict[str, Any]] = [
    {"name": "duck-git-log-tui", "desc": "提交历史三栏查看器", "kind": "tui", "web": False},
    {"name": "duck-git-diff-tui", "desc": "工作区改动查看器", "kind": "tui", "web": False},
    {"name": "git-count-lines", "desc": "统计各作者提交行数", "kind": "tool", "web": True},
    {"name": "git-push-all", "desc": "推送到所有远端", "kind": "tool", "web": True},
    {"name": "git-pull-remote", "desc": "拉取当前分支远端更新", "kind": "tool", "web": True},
    {"name": "git-pull-force", "desc": "强制从 origin/master 同步", "kind": "tool", "web": False},
    {"name": "git-checkout", "desc": "checkout 指定分支", "kind": "tool", "web": False},
    {"name": "git-delete-other-branches", "desc": "删除其他本地分支", "kind": "tool", "web": False},
    {"name": "git-try-fix", "desc": "清理缓存 / 删除 lock 文件", "kind": "tool", "web": False},
]

_REF_PATTERN = re.compile(r"^[A-Za-z0-9._/@^{}~:+-]+$")
_BRANCH_PATTERN = re.compile(r"^[A-Za-z0-9._/-]+$")


class GitError(Exception):
    """git 操作失败或参数不合法。"""

    def __init__(self, message: str, code: int = 1) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class GitResult:
    """一次子进程执行的完整结果。"""
    command: List[str]
    returncode: int
    stdout: str
    stderr: str
    truncated: bool = False
    duration_ms: int = 0
    extra: Dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "command": " ".join(self.command),
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "success": self.ok,
            "truncated": self.truncated,
            "duration_ms": self.duration_ms,
            "extra": self.extra,
        }


def _git_env() -> Dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["LC_ALL"] = "C.UTF-8" if os.name != "nt" else env.get("LC_ALL", "")
    return env


def _run_command(
    cmd: Sequence[str],
    cwd: str,
    timeout: float = COMMAND_TIMEOUT,
    max_chars: int = MAX_OUTPUT_CHARS,
) -> GitResult:
    """执行一条不含 shell 的子进程命令，并截断超长输出。"""
    started = time.monotonic()
    env = _git_env()
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=cwd,
            capture_output=True,
            timeout=timeout,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or b""
        err = exc.stderr or b""
        return GitResult(
            command=list(cmd),
            returncode=124,
            stdout=_decode(out)[:max_chars],
            stderr="命令执行超时 (%.1fs)" % timeout + "\n" + _decode(err)[:2000],
            truncated=len(out) > max_chars,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    except OSError as exc:
        raise GitError("无法执行命令 %s: %s" % (cmd[0], exc)) from exc

    raw_out = _decode(proc.stdout)
    raw_err = _decode(proc.stderr)
    return GitResult(
        command=list(cmd),
        returncode=proc.returncode,
        stdout=raw_out[:max_chars],
        stderr=raw_err[:4000],
        truncated=len(raw_out) > max_chars,
        duration_ms=int((time.monotonic() - started) * 1000),
    )


def _decode(raw: Any) -> str:
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return str(raw or "")


def run_git(
    repo: str,
    args: Sequence[str],
    *,
    timeout: float = COMMAND_TIMEOUT,
    max_chars: int = MAX_OUTPUT_CHARS,
    check: bool = False,
    optional_locks: bool = True,
) -> GitResult:
    """在指定仓库执行一条参数化的 git 命令。"""
    if not args or not isinstance(args[0], str) or args[0].startswith("-"):
        raise GitError("非法的 git 子命令")
    cmd = ["git", "-c", "core.quotepath=false", "-C", repo] + list(args)
    env = _git_env()
    if optional_locks:
        env["GIT_OPTIONAL_LOCKS"] = "0"
    started = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        out = _decode(exc.stdout)
        err = _decode(exc.stderr)
        return GitResult(
            command=cmd,
            returncode=124,
            stdout=out[:max_chars],
            stderr="git 命令执行超时 (%.1fs)" % timeout + "\n" + err[:2000],
            truncated=len(out) > max_chars,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    except OSError as exc:
        raise GitError("无法执行 git: %s" % exc) from exc

    raw_out = _decode(proc.stdout)
    result = GitResult(
        command=cmd,
        returncode=proc.returncode,
        stdout=raw_out[:max_chars],
        stderr=_decode(proc.stderr)[:4000],
        truncated=len(raw_out) > max_chars,
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    if check and not result.ok:
        raise GitError(result.stderr.strip() or ("git %s 执行失败" % args[0]))
    return result


def resolve_repo(repo: Optional[str] = None) -> str:
    """解析并校验 git 仓库根目录。"""
    candidate = repo or os.environ.get("DUCK_GIT_REPO") or os.getcwd()
    candidate = os.path.expanduser(str(candidate))
    if os.path.isfile(candidate):
        candidate = os.path.dirname(candidate)
    if not os.path.isdir(candidate):
        raise GitError("目录不存在: %s" % candidate, code=404)
    res = run_git(candidate, ["rev-parse", "--show-toplevel"], check=True)
    return os.path.normpath(res.stdout.strip())


def default_repo() -> Optional[str]:
    """返回默认仓库路径：服务器 cwd 或项目根目录（若为 git 仓库）。"""
    try:
        return resolve_repo()
    except GitError:
        pass
    project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    try:
        return resolve_repo(project_root)
    except GitError:
        return None


def validate_ref(ref: str) -> str:
    """校验分支名 / commit / tag 等引用，阻止选项注入。"""
    value = str(ref or "").strip()
    if not value or value.startswith("-") or not _REF_PATTERN.match(value) or ".." in value:
        raise GitError("非法的 git 引用: %s" % ref)
    return value


def validate_branch_name(name: str) -> str:
    """校验新建分支名。"""
    value = str(name or "").strip()
    if not value or value.startswith("-") or not _BRANCH_PATTERN.match(value) or ".." in value:
        raise GitError("非法的分支名: %s" % name)
    return value


def validate_paths(repo: str, paths: Any) -> List[str]:
    """校验并规范化工作区相对路径，确保不越出仓库根目录。"""
    if isinstance(paths, str):
        raw_paths = [paths]
    elif isinstance(paths, list):
        raw_paths = paths
    else:
        raise GitError("paths 必须是字符串或字符串数组")
    if not raw_paths:
        raise GitError("请至少选择一个文件")

    root = os.path.realpath(repo)
    result: List[str] = []
    for raw in raw_paths:
        item = str(raw or "").replace("\\", "/").strip()
        if not item or item.startswith("-") or "\x00" in item or "\n" in item:
            raise GitError("非法的文件路径: %s" % raw)
        if os.path.isabs(item):
            full = os.path.realpath(item)
        else:
            full = os.path.realpath(os.path.join(root, item))
        if full != root and not full.startswith(root + os.sep):
            raise GitError("路径超出仓库范围: %s" % raw)
        rel = os.path.relpath(full, root).replace("\\", "/")
        if rel == ".":
            raise GitError("不能对整个仓库执行单文件操作")
        if rel not in result:
            result.append(rel)
    return result


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


# ── 最近仓库记录 ────────────────────────────────

def _recent_file() -> str:
    override = os.environ.get("DUCK_GIT_RECENT_FILE")
    if override:
        return os.path.expanduser(override)
    return os.path.join(get_command_data_dir("duck-git"), "repos.json")


def _lock_file(lock_path: str) -> None:
    parent = os.path.dirname(lock_path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            try:
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        else:
            import fcntl
            flock = getattr(fcntl, "flock", None)
            if callable(flock):
                lock_ex = getattr(fcntl, "LOCK_EX", 2)
                lock_un = getattr(fcntl, "LOCK_UN", 8)
                flock(fd, lock_ex)
                flock(fd, lock_un)
    finally:
        os.close(fd)


def list_recent_repos() -> List[str]:
    """读取最近访问过的仓库路径列表（最多 12 条）。"""
    path = _recent_file()
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        if isinstance(data, list):
            return [str(x) for x in data if isinstance(x, str) and os.path.isdir(x)][:12]
    except (OSError, ValueError):
        pass
    return []


def remember_repo(repo: str) -> List[str]:
    """把仓库加入最近访问列表（去重并置顶）。"""
    items = [x for x in list_recent_repos() if os.path.normcase(x) != os.path.normcase(repo)]
    items.insert(0, repo)
    items = items[:12]
    path = _recent_file()
    _lock_file(path + ".lock")
    tmp = path + ".tmp.%d" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(items, fp, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return items


# ── 只读查询 ────────────────────────────────────

def _status_summary(entries: List[Dict[str, Any]]) -> Dict[str, int]:
    return {
        "total": len(entries),
        "staged": sum(1 for e in entries if e["staged"]),
        "unstaged": sum(1 for e in entries if e["unstaged"]),
        "untracked": sum(1 for e in entries if e["untracked"]),
        "conflicted": sum(1 for e in entries if e["conflicted"]),
    }


def get_status(repo: Optional[str] = None) -> Dict[str, Any]:
    """获取工作区文件状态（porcelain v1 -z，正确处理中文与空格路径）。"""
    root = resolve_repo(repo)
    res = run_git(root, ["status", "--porcelain=v1", "-z", "-uall"], check=True)
    entries: List[Dict[str, Any]] = []
    parts = res.stdout.split("\0")
    i = 0
    while i < len(parts):
        raw = parts[i]
        i += 1
        if len(raw) < 4:
            continue
        code = raw[:2]
        path = raw[3:]
        x, y = code[0], code[1]
        old_path: Optional[str] = None
        if x in ("R", "C") or y in ("R", "C"):
            if i < len(parts):
                old_path = parts[i]
                i += 1
        conflicted = "U" in code or code in ("AA", "DD")
        untracked = code == "??"
        staged = (not untracked) and x not in (" ", "?")
        unstaged = (not untracked) and y not in (" ", "?")
        state = ("conflicted" if conflicted else
                 "untracked" if untracked else
                 "both" if staged and unstaged else
                 "staged" if staged else "unstaged")
        entries.append({
            "status": code,
            "path": path,
            "old_path": old_path,
            "state": state,
            "staged": staged,
            "unstaged": unstaged,
            "untracked": untracked,
            "conflicted": conflicted,
        })
    return {
        "repo": root,
        "entries": entries,
        "summary": _status_summary(entries),
    }


def _ahead_behind(root: str) -> Tuple[int, int]:
    """返回 (ahead, behind)；无上游时返回 (0, 0)。"""
    up = run_git(root, ["rev-parse", "--abbrev-ref", "--verify", "@{upstream}"])
    if not up.ok:
        return 0, 0
    count = run_git(root, ["rev-list", "--left-right", "--count", "@{upstream}...HEAD"])
    if not count.ok:
        return 0, 0
    parts = count.stdout.strip().split()
    if len(parts) != 2:
        return 0, 0
    try:
        return int(parts[1]), int(parts[0])  # ahead, behind
    except ValueError:
        return 0, 0


def get_overview(repo: Optional[str] = None) -> Dict[str, Any]:
    """获取仓库概览：分支、HEAD、脏状态、远端与最近提交。"""
    root = resolve_repo(repo)
    remember_repo(root)
    branch = run_git(root, ["symbolic-ref", "--short", "-q", "HEAD"]).stdout.strip()
    detached = not branch
    if detached:
        branch = run_git(root, ["rev-parse", "--short", "HEAD"]).stdout.strip() or "(detached)"
    head = run_git(root, ["rev-parse", "HEAD"]).stdout.strip()
    subject = run_git(root, ["log", "-1", "--format=%s"]).stdout.strip()
    author = run_git(root, ["log", "-1", "--format=%aN"]).stdout.strip()
    date = run_git(root, ["log", "-1", "--format=%aI"]).stdout.strip()
    status = get_status(root)
    ahead, behind = _ahead_behind(root)
    remotes = [x.strip() for x in run_git(root, ["remote"]).stdout.splitlines() if x.strip()]
    tags = [x.strip() for x in run_git(root, ["tag"]).stdout.splitlines() if x.strip()]
    stash_list = run_git(root, ["stash", "list", "--format=%gd"]).stdout.splitlines()
    return {
        "repo": root,
        "name": os.path.basename(root),
        "branch": branch,
        "detached": detached,
        "head": head,
        "short_head": head[:8],
        "subject": subject,
        "author": author,
        "date": date,
        "dirty": status["summary"]["total"] > 0,
        "summary": status["summary"],
        "ahead": ahead,
        "behind": behind,
        "remotes": remotes,
        "tag_count": len(tags),
        "stash_count": len([x for x in stash_list if x.strip()]),
        "recent_repos": list_recent_repos(),
    }


def get_log(
    repo: Optional[str] = None,
    limit: Any = 30,
    ref: Optional[str] = None,
) -> Dict[str, Any]:
    """获取提交历史，并标注本地领先未推送的提交。"""
    root = resolve_repo(repo)
    count = _clamp_int(limit, 30, 1, MAX_LOG_LIMIT)
    args = ["log", "--format=%H%x1f%h%x1f%aN%x1f%aI%x1f%s%x1f%D", "-n", str(count)]
    if ref:
        args.append(validate_ref(ref))
    res = run_git(root, args, check=True)

    has_remotes = bool(run_git(root, ["for-each-ref", "--format=%(refname)", "refs/remotes"]).stdout.strip())
    unpushed: Set[str] = set()
    if has_remotes:
        local_only = run_git(root, ["rev-list", "HEAD", "--not", "--remotes"])
        if local_only.ok:
            unpushed = set(local_only.stdout.split())

    commits: List[Dict[str, Any]] = []
    for line in res.stdout.splitlines():
        fields = line.split("\x1f")
        if len(fields) < 5:
            continue
        sha, short, author, date, subject = fields[:5]
        decoration = fields[5] if len(fields) > 5 else ""
        commits.append({
            "sha": sha,
            "short": short,
            "author": author,
            "date": date,
            "subject": subject,
            "refs": [x.strip() for x in decoration.split(",") if x.strip()],
            "pushed": (sha not in unpushed) if has_remotes else None,
        })
    return {"repo": root, "ref": ref, "commits": commits, "sync_known": has_remotes}


def get_branches(repo: Optional[str] = None) -> Dict[str, Any]:
    """获取本地与远端分支列表及当前分支。"""
    root = resolve_repo(repo)
    fmt = "%(refname)%09%(refname:short)%09%(objectname:short)%09%(subject)%09%(upstream:short)"
    res = run_git(root, ["for-each-ref", "--format=" + fmt, "refs/heads", "refs/remotes"], check=True)
    current_res = run_git(root, ["symbolic-ref", "--short", "-q", "HEAD"])
    current = current_res.stdout.strip() if current_res.ok else ""
    local: List[Dict[str, Any]] = []
    remote: List[Dict[str, Any]] = []
    for line in res.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        refname, short, sha, subject = parts[:4]
        upstream = parts[4] if len(parts) > 4 else ""
        item = {
            "ref": refname,
            "name": short,
            "sha": sha,
            "subject": subject,
            "upstream": upstream,
            "is_current": short == current,
        }
        if refname.startswith("refs/remotes/"):
            remote.append(item)
        else:
            local.append(item)
    return {
        "repo": root,
        "current": current or run_git(root, ["rev-parse", "--short", "HEAD"]).stdout.strip(),
        "detached": not current,
        "local": local,
        "remote": remote,
    }


def get_diff(
    repo: Optional[str] = None,
    path: Optional[str] = None,
    staged: bool = False,
    ref: Optional[str] = None,
    max_chars: int = MAX_DIFF_CHARS,
) -> Dict[str, Any]:
    """获取 unified diff（工作区 / 暂存区 / 某次提交，可按文件过滤）。"""
    root = resolve_repo(repo)
    rel_path = validate_paths(root, path)[0] if path else None
    limit = _clamp_int(max_chars, MAX_DIFF_CHARS, 1000, MAX_DIFF_CHARS)

    args: List[str]
    if ref:
        validated = validate_ref(ref)
        args = ["show", "--format=", "--no-color", "--no-ext-diff", "-U3", validated]
    else:
        args = ["diff", "--no-color", "--no-ext-diff", "-U3"]
        if staged:
            args.append("--cached")
    if rel_path:
        args.extend(["--", rel_path])

    result = run_git(root, args, max_chars=limit, check=True)
    diff_text = result.stdout.lstrip("\n")
    stat_args = ["show", "--stat", "--format=", "--no-color", ref] if ref else ["diff", "--stat", "--no-color"]
    if staged and not ref:
        stat_args.append("--cached")
    if rel_path:
        stat_args.extend(["--", rel_path])
    stat_text = run_git(root, stat_args).stdout.strip()

    untracked_content: Optional[str] = None
    if not ref and not staged and rel_path:
        status = get_status(root)
        for entry in status["entries"]:
            if entry["path"] == rel_path and entry["untracked"]:
                full = os.path.join(root, rel_path)
                if os.path.isfile(full):
                    try:
                        with open(full, "r", encoding="utf-8", errors="replace") as fp:
                            untracked_content = fp.read(limit)
                    except OSError:
                        untracked_content = "(无法读取文件内容)"
                break

    return {
        "repo": root,
        "path": rel_path,
        "staged": staged,
        "ref": ref,
        "diff": diff_text,
        "stat": stat_text,
        "truncated": result.truncated,
        "empty": not diff_text and untracked_content is None,
        "untracked_content": untracked_content,
        "command": " ".join(result.command),
    }


def get_commit_files(
    repo: Optional[str] = None,
    ref: Optional[str] = None,
) -> Dict[str, Any]:
    """列出某次提交涉及的文件（含 A/M/D/R 状态与重命名旧路径）。"""
    root = resolve_repo(repo)
    validated = validate_ref(ref or "HEAD")
    res = run_git(
        root,
        ["diff-tree", "--root", "--no-commit-id", "--name-status", "-r", "-z",
         "--first-parent", validated],
        check=True,
    )
    # -z 模式以 NUL 分隔每个字段：status, path, [old_path]
    parts = res.stdout.split("\0")
    files: List[Dict[str, Any]] = []
    i = 0
    while i < len(parts):
        status = parts[i]
        i += 1
        if not status:
            continue
        if i >= len(parts):
            break
        path = parts[i]
        i += 1
        if not path:
            continue
        old_path: Optional[str] = None
        if status[:1] in ("R", "C") and i < len(parts):
            old_path = parts[i] or None
            i += 1
        files.append({
            "status": status,
            "kind": status[:1],
            "path": path,
            "old_path": old_path,
        })
    return {"repo": root, "ref": validated, "files": files}


def get_remotes(repo: Optional[str] = None) -> Dict[str, Any]:
    root = resolve_repo(repo)
    res = run_git(root, ["remote", "-v"], check=True)
    remotes: Dict[str, Dict[str, str]] = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        name, url, kind = parts[0], parts[1], parts[2]
        remotes.setdefault(name, {})["fetch" if kind == "(fetch)" else "push"] = url
    return {
        "repo": root,
        "remotes": [{"name": k, "fetch": v.get("fetch", ""), "push": v.get("push", "")}
                    for k, v in remotes.items()],
    }


def get_tags(repo: Optional[str] = None, limit: Any = 30) -> Dict[str, Any]:
    root = resolve_repo(repo)
    count = _clamp_int(limit, 30, 1, 200)
    res = run_git(root, ["tag", "--sort=-creatordate", "-n", str(count)], check=True)
    return {"repo": root, "tags": [x.strip() for x in res.stdout.splitlines() if x.strip()]}


def get_stashes(repo: Optional[str] = None) -> Dict[str, Any]:
    root = resolve_repo(repo)
    res = run_git(root, ["stash", "list", "--format=%gd%x1f%s"], check=True)
    items = []
    for line in res.stdout.splitlines():
        parts = line.split("\x1f", 1)
        if len(parts) == 2:
            items.append({"ref": parts[0], "subject": parts[1]})
    return {"repo": root, "stashes": items}


def get_contributors(repo: Optional[str] = None, limit: Any = 200) -> Dict[str, Any]:
    """按作者统计近期提交行数（忽略二进制文件与 go.sum）。"""
    root = resolve_repo(repo)
    count = _clamp_int(limit, 200, 1, 2000)
    log = run_git(root, ["log", "-n", str(count), "--format=%aN%x1f", "--numstat"], check=True)
    stats: Dict[str, Dict[str, int]] = {}
    author = ""
    for line in log.stdout.splitlines():
        if "\x1f" in line:
            author = line.replace("\x1f", "").strip()
            stats.setdefault(author, {"commits": 0, "added": 0, "deleted": 0})
            stats[author]["commits"] += 1
            continue
        parts = line.split("\t")
        if len(parts) < 3 or not author:
            continue
        if parts[0] == "-" or parts[1] == "-" or parts[2] == "go.sum":
            continue
        try:
            stats[author]["added"] += int(parts[0])
            stats[author]["deleted"] += int(parts[1])
        except ValueError:
            continue
    items: List[Dict[str, Any]] = [{"author": k, **v} for k, v in stats.items()]
    items.sort(key=lambda x: int(x["added"]) + int(x["deleted"]), reverse=True)
    return {"repo": root, "commits_scanned": count, "contributors": items}


# ── 写操作（白名单） ─────────────────────────────

def _project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def run_action(
    repo: Optional[str],
    action: str,
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """执行白名单内的 git 操作，统一返回命令结果字典。"""
    data = payload if isinstance(payload, dict) else {}
    name = str(action or "").strip().lower()
    if name == "tool":
        tool = str(data.get("tool") or "").strip()
        if tool not in WEB_TOOLS:
            raise GitError("不允许运行该工具: %s" % tool, code=403)
        root = resolve_repo(repo)
        if tool == "git-push-all" and not run_git(root, ["remote"]).stdout.strip():
            raise GitError("当前仓库没有配置远端")
        script = os.path.join(_project_root(), "duck_rush", "git", tool + ".py")
        if not os.path.isfile(script):
            raise GitError("工具脚本不存在: %s" % tool, code=404)
        result = _run_command([sys.executable, script], cwd=root, timeout=90.0)
        return result.to_dict()

    root = resolve_repo(repo)
    args: List[str]
    if name == "fetch":
        args = ["fetch", "--all"]
    elif name == "pull":
        args = ["pull"]
    elif name == "push":
        remote = data.get("remote")
        args = ["push"] + ([validate_ref(remote)] if remote else [])
    elif name == "stage":
        args = ["add", "--"] + validate_paths(root, data.get("paths"))
    elif name == "unstage":
        args = ["restore", "--staged", "--"] + validate_paths(root, data.get("paths"))
    elif name == "discard":
        args = ["restore", "--"] + validate_paths(root, data.get("paths"))
    elif name == "commit":
        message = str(data.get("message") or "").strip()
        if not message or len(message) > 2000:
            raise GitError("提交说明不能为空且不超过 2000 字符")
        args = ["commit", "-m", message]
    elif name == "checkout":
        args = ["checkout", validate_ref(data.get("branch") or data.get("ref") or "")]
    elif name == "branch":
        args = ["branch", validate_branch_name(data.get("name") or "")]
    elif name == "delete_branch":
        args = ["branch", "-d", validate_branch_name(data.get("name") or "")]
    elif name == "stash":
        message = str(data.get("message") or "").strip()
        args = ["stash", "push"] + (["-m", message] if message else [])
    elif name == "stash_pop":
        args = ["stash", "pop"]
    else:
        raise GitError("不支持的操作: %s" % action, code=400)

    result = run_git(root, args, timeout=90.0, optional_locks=False)
    return result.to_dict()


# ── 统一分发 ────────────────────────────────────

ENDPOINTS = (
    "overview", "status", "log", "branches", "diff", "commit_files", "remotes",
    "tags", "stashes", "contributors", "tools", "repos", "action",
)


def dispatch(
    endpoint: str,
    params: Optional[Dict[str, Any]] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """按 endpoint 分发查询或操作；供 WSGI handler 调用。"""
    query = params if isinstance(params, dict) else {}
    body = payload if isinstance(payload, dict) else {}
    repo = query.get("repo") or body.get("repo")
    name = str(endpoint or "overview").strip().lower()

    if name == "overview":
        return get_overview(repo)
    if name == "status":
        return get_status(repo)
    if name == "log":
        return get_log(repo, query.get("limit", body.get("limit", 30)), query.get("ref") or body.get("ref"))
    if name == "branches":
        return get_branches(repo)
    if name == "diff":
        return get_diff(
            repo,
            path=query.get("path", body.get("path")),
            staged=str(query.get("staged", body.get("staged", ""))).lower() in ("1", "true", "yes"),
            ref=query.get("ref") or body.get("ref"),
        )
    if name == "commit_files":
        return get_commit_files(repo, query.get("ref") or body.get("ref"))
    if name == "remotes":
        return get_remotes(repo)
    if name == "tags":
        return get_tags(repo, query.get("limit", 30))
    if name == "stashes":
        return get_stashes(repo)
    if name == "contributors":
        return get_contributors(repo, query.get("limit", 200))
    if name == "tools":
        return {"tools": TOOL_CATALOG, "web_tools": WEB_TOOLS}
    if name == "repos":
        return {"repos": list_recent_repos(), "default": default_repo()}
    if name == "action":
        action = str(body.get("action") or query.get("action") or "")
        return run_action(repo, action, body)
    raise GitError("不支持的接口: %s" % endpoint, code=404)
