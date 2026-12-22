#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/todo.py —— Todo 待办清单接口（GET/POST/PUT/DELETE）。

对外 API 路径 ``/api/todo``，通过 ``duck_utils.server.todo_util.TodoStore``
与 ``duck-todo`` CLI 共享同一份持久化数据（项目 → 任务 → 评论树）：

- ``GET`` 返回 ``{"projects": [...], "items": [...], "stats": {...}}``；
  支持 ``?status=all|todo|doing|done&q=&priority=`` 筛选 ``items``，
  ``?id=<id>`` 获取单条扁平待办。
- ``PUT`` / ``POST`` JSON ``{"projects": [...]}`` 整树保存（Web 三栏页面使用）。
- ``PUT`` / ``POST`` JSON ``{"action": "rename_project", "id": "<项目ID或旧名>", "name": "新名称"}``
  重命名项目（也接受 ``project_id`` 或查询参数 ``?id=``）。
- ``POST`` JSON ``{"title": "...", "priority": "high", "tags": [...]}`` 新增单条（CLI 兼容）。
- ``PUT`` / ``PATCH`` JSON ``{"id": "1", "title": "...", "done": true, ...}`` 更新单条。
- ``DELETE ?id=<id>`` 删除单条；``?done=1`` 清空已完成；``?all=1`` 清空全部。

仅允许本机访问，响应统一为 ``{success, code, data, message}``。
"""

import json
import sys
from typing import Any, Dict, Optional

from duck_utils.server.todo_util import TodoError, TodoStore
from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi

ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")


def ok(data: Any = None, message: str = "ok") -> Dict[str, Any]:
    """构造成功响应（沿用 web-tools 的 APIResponse 结构）。"""
    return {"code": 0, "message": message, "data": data}


def fail(message: str, code: int = 1) -> Dict[str, Any]:
    """构造失败响应。"""
    return {"code": code, "message": message, "data": None}


class TodoHandler:
    """Todo 业务处理器：协议无关，只依赖 ``Request``。"""

    _res: Any

    def __init__(self) -> None:
        self._res = None

    def _check_client(self) -> Optional[Dict[str, Any]]:
        """待办数据属于本机个人数据，仅允许本机访问。"""
        address = getattr(self._res, "client_address", None)
        host = address[0] if address else ""
        if host not in ALLOWED_CLIENT_HOSTS:
            return fail("仅允许本机访问", code=403)
        return None

    def _get_json_body(self, request: Any) -> Dict[str, Any]:
        if not request.body:
            raise TodoError("请求体为空")
        try:
            data = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise TodoError("请求体不是合法 JSON: %s" % exc)
        if not isinstance(data, dict):
            raise TodoError("请求体必须是 JSON 对象")
        return data

    def do_GET(self, request: Any) -> Dict[str, Any]:
        """返回项目树 + 扁平待办列表与统计，或按 ID 查询单条。"""
        denied = self._check_client()
        if denied:
            return denied
        store = TodoStore()
        query = request.query
        try:
            if query.get("id"):
                return ok(store.get_item(query["id"]))
            items = store.list_items(
                status=query.get("status", "all"),
                query=query.get("q", ""),
                priority=query.get("priority") or None,
            )
            return ok({
                "projects": store.get_projects(),
                "items": items,
                "stats": store.stats(),
            })
        except TodoError as exc:
            return fail(str(exc))

    def _rename_project(self, request: Any, data: Dict[str, Any]) -> Dict[str, Any]:
        """重命名项目并返回更新后的项目对象。"""
        target = (data.get("id") or data.get("project_id")
                  or request.query.get("id"))
        project = TodoStore().rename_project(target, data.get("name"))
        return ok({"project": project})

    def do_POST(self, request: Any) -> Dict[str, Any]:
        """整树保存（含 projects 键）、重命名项目或新增一条待办。"""
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            store = TodoStore()
            if "projects" in data:
                projects = store.replace_projects(data["projects"])
                return ok({"projects": projects, "stats": store.stats()})
            if data.get("action") == "rename_project":
                return self._rename_project(request, data)
            item = store.add_item(
                data.get("title"),
                priority=data.get("priority"),
                tags=data.get("tags"),
            )
            return ok(item)
        except TodoError as exc:
            return fail(str(exc))

    def do_PUT(self, request: Any) -> Dict[str, Any]:
        """整树保存或更新一条待办（PUT 与 PATCH 行为一致）。"""
        return self._save_or_update(request)

    def do_PATCH(self, request: Any) -> Dict[str, Any]:
        """整树保存或更新一条待办。"""
        return self._save_or_update(request)

    def _save_or_update(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            store = TodoStore()
            if "projects" in data:
                projects = store.replace_projects(data["projects"])
                return ok({"projects": projects, "stats": store.stats()})
            if data.get("action") == "rename_project":
                return self._rename_project(request, data)
            item_id = data.get("id") or request.query.get("id")
            if item_id is None or not str(item_id).strip():
                raise TodoError("缺少待办 id")
            item = store.update_item(
                item_id,
                title=data.get("title"),
                done=data.get("done"),
                priority=data.get("priority"),
                tags=data.get("tags"),
            )
            return ok(item)
        except TodoError as exc:
            return fail(str(exc))

    def do_DELETE(self, request: Any) -> Dict[str, Any]:
        """删除单条待办，或按参数清空已完成/全部。"""
        denied = self._check_client()
        if denied:
            return denied
        store = TodoStore()
        query = request.query
        try:
            if query.get("all") == "1" or query.get("done") == "1":
                deleted = store.clear_items(done_only=query.get("done") == "1")
                return ok({"deleted": deleted})
            item_id = query.get("id")
            if not item_id and request.body:
                item_id = self._get_json_body(request).get("id")
            if not item_id:
                raise TodoError("缺少待办 id 或清空参数")
            if not store.delete_item(item_id):
                raise TodoError("待办不存在: %s" % item_id)
            return ok({"deleted": 1, "id": item_id})
        except TodoError as exc:
            return fail(str(exc))


app = make_app(TodoHandler, "/api/todo")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    sys.exit(run_wsgi_cgi(app))
