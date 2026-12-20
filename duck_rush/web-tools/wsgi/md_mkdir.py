#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/md_mkdir.py —— 在指定目录下创建文件夹。"""

import os
import sys
from typing import Any, Dict

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.markdown_util import (
    MarkdownBaseHandler, fail, normalize_path, ok,
)


def create_directory(parent_path: str, name: str) -> str:
    """在已有目录下创建文件夹；拒绝非法名称与已存在项。

    隐藏目录（点开头）会被目录列表跳过，创建后看不见，因此直接拒绝。
    """
    # 与 md_browse 的默认目录保持一致：未指定父目录时使用当前工作目录。
    parent = normalize_path(parent_path) if parent_path else os.getcwd()
    if not os.path.isdir(parent):
        raise ValueError("目录不存在: %s" % parent)
    folder = str(name or "").strip()
    if not folder or folder in (".", ".."):
        raise ValueError("文件夹名称无效")
    if "/" in folder or "\\" in folder or "\x00" in folder:
        raise ValueError("文件夹名称不能包含路径分隔符")
    if folder.startswith("."):
        raise ValueError("文件夹名称不能以点开头（这类目录不会显示在列表中）")
    target = os.path.join(parent, folder)
    if os.path.exists(target):
        raise FileExistsError("名称已存在: %s" % folder)
    os.mkdir(target)
    return target


class MarkdownMkdirHandler(MarkdownBaseHandler):
    """POST /api/md/mkdir — 在当前目录下创建文件夹（JSON: path=父目录, name=名称）。"""

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            path = create_directory(str(data.get("path", "")), str(data.get("name", "")))
            return ok({"path": path})
        except FileExistsError as e:
            return fail(str(e), code=2)
        except (OSError, ValueError) as e:
            return fail(str(e))



app = make_app(MarkdownMkdirHandler, "/api/md/mkdir")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
