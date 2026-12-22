# -*- coding: utf-8 -*-
"""Todo 数据层：供 WSGI 接口与 ``duck-todo`` CLI 共用（仅依赖标准库）。

数据存放在 ``~/.duck-rush/data/duck-todo/todos.json``，可用环境变量
``DUCK_TODO_FILE`` 覆盖以方便测试或自定义位置。每次读写都加文件锁并重新
读取磁盘，保证 CLI 与 WSGI worker 多进程并发访问时不会互相覆盖。

存储结构为「项目 → 任务 → 评论」树（与 Web 三栏页面一致）::

    {"version": 2, "next_id": 1, "projects": [
        {"id": "p1", "name": "默认项目", "desc": "", "color": "#7c5cff",
         "status": "active", "createdAt": 1700000000000, "tasks": [
            {"id": "1", "title": "写周报", "desc": "", "status": "todo",
             "priority": "high", "due": null, "createdAt": 1700000000000,
             "comments": []}
         ]}
    ]}

旧版扁平 ``{"next_id": N, "items": [...]}`` 会在首次读取时自动迁移到默认项目。
CLI 通过 :class:`TodoStore` 的兼容方法继续按扁平待办操作同一份数据。

典型用法::

    from duck_utils.server.todo_util import TodoStore

    store = TodoStore()
    projects = store.get_projects()
    item = store.add_item("写周报", priority="high")
    store.update_item(item["id"], done=True)
"""

import datetime
import json
import os
import tempfile
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence

from duck_utils.os_util import get_command_data_dir, is_windows

TODO_COMMAND: str = "duck-todo"
TODO_FILE_ENV: str = "DUCK_TODO_FILE"
DATA_FILENAME: str = "todos.json"
DATA_VERSION: int = 2
PRIORITIES: Sequence[str] = ("low", "normal", "high")
TASK_PRIORITIES: Sequence[str] = ("low", "mid", "high")
TASK_STATUSES: Sequence[str] = ("todo", "doing", "done")
PROJECT_STATUSES: Sequence[str] = ("active", "archived")
STATUS_OPTIONS: Sequence[str] = ("all", "todo", "doing", "done")
PRIORITY_ORDER: Dict[str, int] = {"high": 0, "mid": 1, "normal": 1, "low": 2}
DEFAULT_PROJECT_NAME: str = "默认项目"
DEFAULT_COLOR: str = "#7c5cff"
MAX_TITLE_LENGTH: int = 500
MAX_TAG_LENGTH: int = 32
MAX_TAGS: int = 10
LOCK_TIMEOUT: float = 5.0


class TodoError(ValueError):
    """Todo 输入校验或存储错误。"""


def _now_ms() -> int:
    return int(time.time() * 1000)


def _utc_now() -> str:
    """返回 ISO-8601 UTC 时间字符串，便于跨时区排序。"""
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _to_ms(raw: Any, default: Optional[int] = None) -> Optional[int]:
    """把毫秒时间戳或 ISO 字符串转换为毫秒时间戳。"""
    if raw is None or raw == "":
        return default
    if isinstance(raw, (int, float)):
        return int(raw)
    text = str(raw).strip()
    if text.isdigit():
        return int(text)
    try:
        parsed = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.timezone.utc)
        return int(parsed.timestamp() * 1000)
    except ValueError:
        return default


def _to_iso(ms: Any) -> str:
    """把毫秒时间戳还原为 ISO 字符串（兼容旧 API 字段）。"""
    value = _to_ms(ms, _now_ms()) or _now_ms()
    return datetime.datetime.fromtimestamp(
        value / 1000.0, datetime.timezone.utc
    ).isoformat(timespec="seconds")


def normalize_title(raw: Any) -> str:
    """校验并规范化任务/项目标题。"""
    title = str(raw or "").strip()
    if not title:
        raise TodoError("任务内容不能为空")
    if len(title) > MAX_TITLE_LENGTH:
        raise TodoError("任务内容不能超过 %d 个字符" % MAX_TITLE_LENGTH)
    return title


def normalize_priority(raw: Any) -> str:
    """校验优先级；normal 与 mid 视为同一档（新页面用 mid）。"""
    priority = str(raw or "").strip().lower()
    if priority in PRIORITIES or priority in TASK_PRIORITIES:
        return priority
    raise TodoError("优先级必须是 low / normal(mid) / high 之一")


def normalize_tags(raw: Any) -> List[str]:
    """把列表或逗号分隔字符串规范化为去重后的标签列表。"""
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = [part.strip() for part in raw.replace("，", ",").split(",")]
    elif isinstance(raw, (list, tuple)):
        parts = [str(part).strip() for part in raw]
    else:
        raise TodoError("标签必须是列表或以逗号分隔的字符串")
    result: List[str] = []
    for part in parts:
        if not part:
            continue
        if len(part) > MAX_TAG_LENGTH:
            raise TodoError("单个标签不能超过 %d 个字符" % MAX_TAG_LENGTH)
        if part not in result:
            result.append(part)
        if len(result) >= MAX_TAGS:
            break
    return result


def resolve_todo_path(path: Optional[str] = None) -> str:
    """决定 todo 数据文件路径：参数 > 环境变量 > 命令专属数据目录。"""
    chosen = path or os.environ.get(TODO_FILE_ENV, "").strip()
    if chosen:
        return os.path.abspath(os.path.expanduser(chosen))
    return os.path.join(get_command_data_dir(TODO_COMMAND), DATA_FILENAME)


def _apply_lock(fd: int, unlock: bool = False) -> None:
    """对文件首字节加/解锁（Windows msvcrt / Unix fcntl）。"""
    os.lseek(fd, 0, os.SEEK_SET)
    if is_windows():
        import msvcrt
        mode = msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK
        msvcrt.locking(fd, mode, 1)
    else:
        import fcntl
        flock = getattr(fcntl, "flock", None)
        assert callable(flock)
        if unlock:
            flock(fd, getattr(fcntl, "LOCK_UN"))
        else:
            flock(fd, getattr(fcntl, "LOCK_EX") | getattr(fcntl, "LOCK_NB"))


@contextmanager
def _file_lock(lock_path: str, timeout: float = LOCK_TIMEOUT) -> Iterator[None]:
    """跨平台阻塞式文件锁，超时抛 TodoError。"""
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    locked = False
    try:
        deadline = time.monotonic() + timeout
        while not locked:
            try:
                _apply_lock(fd)
                locked = True
            except OSError:
                if time.monotonic() >= deadline:
                    raise TodoError("todo 数据文件正被其他进程占用，请稍后重试")
                time.sleep(0.02)
        try:
            yield
        finally:
            _apply_lock(fd, unlock=True)
    finally:
        os.close(fd)


def _default_project() -> Dict[str, Any]:
    return {
        "id": "p1",
        "name": DEFAULT_PROJECT_NAME,
        "desc": "",
        "color": DEFAULT_COLOR,
        "status": "active",
        "createdAt": _now_ms(),
        "tasks": [],
    }


def _empty_data() -> Dict[str, Any]:
    return {"version": DATA_VERSION, "next_id": 1, "projects": [_default_project()]}


def _normalize_comment(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise TodoError("评论格式不合法")
    return {
        "id": str(raw.get("id") or "c" + str(_now_ms())),
        "author": str(raw.get("author") or "我")[:40],
        "text": str(raw.get("text") or "").strip()[:2000],
        "createdAt": _to_ms(raw.get("createdAt"), _now_ms()) or _now_ms(),
    }


def _normalize_task(raw: Any, fallback_id: str) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise TodoError("任务格式不合法")
    status = str(raw.get("status") or "todo").strip().lower()
    if status not in TASK_STATUSES:
        raise TodoError("任务状态必须是 todo / doing / done 之一")
    priority = str(raw.get("priority") or "mid").strip().lower()
    if priority == "normal":
        priority = "mid"
    if priority not in TASK_PRIORITIES:
        raise TodoError("优先级必须是 low / mid / high 之一")
    due = _to_ms(raw.get("due"))
    comments = raw.get("comments")
    if not isinstance(comments, list):
        comments = []
    return {
        "id": str(raw.get("id") or fallback_id),
        "title": normalize_title(raw.get("title")),
        "desc": str(raw.get("desc") or "")[:5000],
        "status": status,
        "priority": priority,
        "due": due,
        "createdAt": _to_ms(raw.get("createdAt"), _now_ms()) or _now_ms(),
        "comments": [_normalize_comment(c) for c in comments],
    }


def _normalize_project(raw: Any, fallback_id: str) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise TodoError("项目格式不合法")
    status = str(raw.get("status") or "active").strip().lower()
    if status not in PROJECT_STATUSES:
        raise TodoError("项目状态必须是 active / archived 之一")
    color = str(raw.get("color") or DEFAULT_COLOR).strip()
    if not color.startswith("#") or len(color) > 16:
        color = DEFAULT_COLOR
    tasks = raw.get("tasks")
    if not isinstance(tasks, list):
        tasks = []
    return {
        "id": str(raw.get("id") or fallback_id),
        "name": normalize_title(raw.get("name")),
        "desc": str(raw.get("desc") or "")[:2000],
        "color": color,
        "status": status,
        "createdAt": _to_ms(raw.get("createdAt"), _now_ms()) or _now_ms(),
        "tasks": [_normalize_task(t, "t%d" % (idx + 1)) for idx, t in enumerate(tasks)],
    }


def _migrate_legacy(data: Dict[str, Any]) -> Dict[str, Any]:
    """把旧版扁平 items 迁移为 version 2 项目树。"""
    now = _now_ms()
    project = _default_project()
    project["createdAt"] = now - 86400000
    for raw in data.get("items", []):
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        priority = str(raw.get("priority") or "mid").strip().lower()
        if priority == "normal":
            priority = "mid"
        if priority not in TASK_PRIORITIES:
            priority = "mid"
        tags = normalize_tags(raw.get("tags"))
        project["tasks"].append({
            "id": str(raw["id"]),
            "title": normalize_title(raw.get("title")),
            "desc": ("标签: " + ", ".join(tags)) if tags else "",
            "status": "done" if raw.get("done") else "todo",
            "priority": priority,
            "due": None,
            "createdAt": _to_ms(raw.get("created_at"), now) or now,
            "comments": [],
        })
    try:
        next_id = int(data.get("next_id", 1))
    except (TypeError, ValueError):
        next_id = 1
    return {"version": DATA_VERSION, "next_id": max(1, next_id), "projects": [project]}


def _read_data(path: str) -> Dict[str, Any]:
    """读取 JSON 数据；兼容旧格式迁移，损坏时返回带默认项目的空数据。"""
    if not os.path.isfile(path):
        return _empty_data()
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
    except (OSError, ValueError):
        return _empty_data()
    if not isinstance(data, dict):
        return _empty_data()
    if data.get("version") == DATA_VERSION and isinstance(data.get("projects"), list):
        projects = [_normalize_project(p, "p%d" % (idx + 1))
                    for idx, p in enumerate(data["projects"])]
        try:
            next_id = int(data.get("next_id", 1))
        except (TypeError, ValueError):
            next_id = 1
        max_id = max((int(t["id"]) for p in projects for t in p["tasks"]
                      if str(t["id"]).isdigit()), default=0)
        return {"version": DATA_VERSION, "next_id": max(1, next_id, max_id + 1),
                "projects": projects}
    if isinstance(data.get("items"), list):
        return _migrate_legacy(data)
    return _empty_data()


def _write_data(path: str, data: Dict[str, Any]) -> None:
    """原子写入 JSON 数据（同目录临时文件 + os.replace）。"""
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".todos-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
            fp.write("\n")
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _flat_task(project: Dict[str, Any], task: Dict[str, Any]) -> Dict[str, Any]:
    """把树中的任务投影为 CLI / 旧接口兼容的扁平条目。"""
    status = task.get("status", "todo")
    priority = task.get("priority", "mid")
    desc = str(task.get("desc", ""))
    tags = ([part.strip() for part in desc[len("标签: "):].split(",") if part.strip()]
            if desc.startswith("标签: ") else [])
    return {
        "id": task["id"],
        "title": task["title"],
        "done": status == "done",
        "status": status,
        "priority": "normal" if priority == "mid" else priority,
        "tags": tags,
        "desc": task.get("desc", ""),
        "due": task.get("due"),
        "created_at": _to_iso(task.get("createdAt")),
        "updated_at": _to_iso(task.get("createdAt")),
        "project_id": project["id"],
        "project_name": project["name"],
    }


def _all_tasks(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [_flat_task(project, task)
            for project in data["projects"] for task in project["tasks"]]


class TodoStore:
    """Todo 持久化仓库；所有操作自带文件锁，可直接被多进程共享。"""

    path: str
    lock_path: str

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = resolve_todo_path(path)
        self.lock_path = self.path + ".lock"

    def _run(self, action: Any) -> Any:
        """在文件锁保护下读取最新数据、执行动作并写回。"""
        with _file_lock(self.lock_path):
            data = _read_data(self.path)
            result = action(data)
            _write_data(self.path, data)
            return result

    # ── 项目树接口（供 Web 三栏页面使用） ───────────

    def get_projects(self) -> List[Dict[str, Any]]:
        """返回完整项目 → 任务 → 评论树。"""
        return self._run(lambda data: data["projects"])

    def replace_projects(self, projects: Any) -> List[Dict[str, Any]]:
        """整树保存（Web 页面 save 调用）；返回规范化后的项目树。"""
        if not isinstance(projects, list):
            raise TodoError("projects 必须是数组")
        normalized = [_normalize_project(p, "p%d" % (idx + 1))
                      for idx, p in enumerate(projects)]
        if not normalized:
            normalized = [_default_project()]

        def action(data: Dict[str, Any]) -> List[Dict[str, Any]]:
            data["projects"] = normalized
            max_id = max((int(t["id"]) for p in normalized for t in p["tasks"]
                          if str(t["id"]).isdigit()), default=0)
            data["next_id"] = max(int(data.get("next_id", 1)), max_id + 1)
            return data["projects"]

        return self._run(action)

    def rename_project(self, target: Any, name: Any) -> Dict[str, Any]:
        """重命名项目；target 可为项目 ID 或当前项目名称。"""
        new_name = str(name or "").strip()
        if not new_name:
            raise TodoError("项目名称不能为空")
        if len(new_name) > MAX_TITLE_LENGTH:
            raise TodoError("项目名称不能超过 %d 个字符" % MAX_TITLE_LENGTH)
        key = str(target or "").strip()
        if not key:
            raise TodoError("缺少项目名称或 ID")

        def action(data: Dict[str, Any]) -> Dict[str, Any]:
            for project in data["projects"]:
                if str(project["id"]) == key or str(project["name"]) == key:
                    project["name"] = new_name
                    return project
            raise TodoError("项目不存在: %s" % key)

        return self._run(action)

    # ── 扁平兼容接口（供 CLI 与旧 WSGI 调用方使用） ──

    def list_items(
        self,
        status: str = "all",
        query: str = "",
        priority: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """列出待办；默认未完成优先、高优先级优先、新任务在前。"""
        if status not in STATUS_OPTIONS:
            raise TodoError("状态必须是 all / todo / doing / done 之一")
        if priority is not None:
            priority = normalize_priority(priority)
        keyword = str(query or "").strip().lower()

        def action(data: Dict[str, Any]) -> List[Dict[str, Any]]:
            items = _all_tasks(data)
            if status == "todo":
                items = [item for item in items if item["status"] in ("todo", "doing")]
            elif status == "done":
                items = [item for item in items if item["status"] == "done"]
            elif status == "doing":
                items = [item for item in items if item["status"] == "doing"]
            if priority is not None:
                target = priority
                items = [item for item in items if item["priority"] == target]
            if keyword:
                items = [item for item in items
                         if keyword in str(item.get("title", "")).lower()
                         or keyword in str(item.get("desc", "")).lower()
                         or keyword in str(item.get("project_name", "")).lower()
                         or any(keyword in str(tag).lower()
                                for tag in item.get("tags", []))]
            items.sort(key=lambda item: str(item.get("created_at", "")), reverse=True)
            items.sort(key=lambda item: (
                bool(item.get("done")),
                PRIORITY_ORDER.get(str(item.get("priority", "normal")), 1),
            ))
            return items

        return self._run(action)

    def get_item(self, item_id: Any) -> Dict[str, Any]:
        """按 ID 获取单条待办；不存在时抛出 TodoError。"""
        target = str(item_id).strip()
        items = self._run(_all_tasks)
        for item in items:
            if str(item.get("id")) == target:
                return item
        raise TodoError("待办不存在: %s" % target)

    def add_item(
        self,
        title: Any,
        priority: Optional[str] = None,
        tags: Any = None,
    ) -> Dict[str, Any]:
        """新增待办到第一个项目（默认项目）并返回兼容条目。"""
        clean_title = normalize_title(title)
        raw_priority = normalize_priority(priority) if priority is not None else "normal"
        clean_priority = "mid" if raw_priority == "normal" else raw_priority
        clean_tags = normalize_tags(tags)

        def action(data: Dict[str, Any]) -> Dict[str, Any]:
            project = data["projects"][0]
            task: Dict[str, Any] = {
                "id": str(data["next_id"]),
                "title": clean_title,
                "desc": ("标签: " + ", ".join(clean_tags)) if clean_tags else "",
                "status": "todo",
                "priority": clean_priority,
                "due": None,
                "createdAt": _now_ms(),
                "comments": [],
            }
            project["tasks"].append(task)
            data["next_id"] = int(data["next_id"]) + 1
            return _flat_task(project, task)

        return self._run(action)

    def update_item(
        self,
        item_id: Any,
        title: Any = None,
        done: Any = None,
        priority: Any = None,
        tags: Any = None,
    ) -> Dict[str, Any]:
        """按 ID 更新待办；None 表示不修改该字段。"""
        target = str(item_id).strip()
        clean_title = normalize_title(title) if title is not None else None
        raw_priority = normalize_priority(priority) if priority is not None else None
        clean_priority = ("mid" if raw_priority == "normal" else raw_priority) \
            if raw_priority is not None else None
        clean_tags = normalize_tags(tags) if tags is not None else None

        def action(data: Dict[str, Any]) -> Dict[str, Any]:
            for project in data["projects"]:
                for task in project["tasks"]:
                    if str(task["id"]) != target:
                        continue
                    if clean_title is not None:
                        task["title"] = clean_title
                    if done is not None:
                        task["status"] = "done" if bool(done) else "todo"
                    if clean_priority is not None:
                        task["priority"] = clean_priority
                    if clean_tags is not None:
                        task["desc"] = ("标签: " + ", ".join(clean_tags)) if clean_tags else ""
                    return _flat_task(project, task)
            raise TodoError("待办不存在: %s" % target)

        return self._run(action)

    def delete_item(self, item_id: Any) -> bool:
        """删除指定待办；不存在返回 False。"""
        target = str(item_id).strip()

        def action(data: Dict[str, Any]) -> bool:
            before = len(_all_tasks(data))
            for project in data["projects"]:
                project["tasks"] = [task for task in project["tasks"]
                                    if str(task["id"]) != target]
            return len(_all_tasks(data)) < before

        return self._run(action)

    def clear_items(self, done_only: bool = False) -> int:
        """清空待办，done_only=True 时只删除已完成项；返回删除条数。"""
        def action(data: Dict[str, Any]) -> int:
            before = len(_all_tasks(data))
            for project in data["projects"]:
                if done_only:
                    project["tasks"] = [task for task in project["tasks"]
                                        if task.get("status") != "done"]
                else:
                    project["tasks"] = []
            return before - len(_all_tasks(data))

        return self._run(action)

    def stats(self) -> Dict[str, int]:
        """返回总数、待办数与已完成数。"""
        items = self._run(_all_tasks)
        done = sum(1 for item in items if item.get("done"))
        return {"total": len(items), "todo": len(items) - done, "done": done}
