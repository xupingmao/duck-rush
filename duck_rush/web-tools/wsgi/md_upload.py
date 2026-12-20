#!/usr/bin/env python3
"""WSGI 脚本：/api/wsgi/md_upload.py?path=<md>&name=<文件名> —— 上传附件。

附件保存在 Markdown 文件同级的 assets 目录下；
文件名 = yyyyMMdd_HHmmss + 原扩展名；目标已存在时直接报错，不覆盖。
"""

import datetime
import os
import re
import sys
from typing import Any, Dict, Optional

from duck_utils.server.wsgi_util import make_app, run_wsgi_cgi
from duck_utils.server.markdown_util import (
    ASSETS_DIR, MarkdownBaseHandler, ensure_md_path, fail, ok,
)


def build_attachment_path(
    md_path: str,
    original_name: str,
    now: Optional[datetime.datetime] = None,
) -> str:
    """按 yyyyMMdd_HHmmss + 原扩展名生成附件绝对路径。"""
    md_file = ensure_md_path(md_path)
    base = os.path.basename(str(original_name).replace("\\", "/").strip())
    if not base or base in (".", ".."):
        raise ValueError("上传文件名无效")

    _, ext = os.path.splitext(base)
    if ext and not re.match(r"^\.[A-Za-z0-9]{1,10}$", ext):
        ext = ""

    moment = now or datetime.datetime.now()
    dir_path = os.path.join(os.path.dirname(md_file), ASSETS_DIR)
    return os.path.join(dir_path, moment.strftime("%Y%m%d_%H%M%S") + ext)


def upload_attachment(
    md_path: str,
    original_name: str,
    data: bytes,
    now: Optional[datetime.datetime] = None,
) -> Dict[str, Any]:
    """写入附件；若同名文件已存在则报错（不覆盖、不自动改名）。"""
    target = build_attachment_path(md_path, original_name, now)
    if os.path.exists(target):
        raise FileExistsError("文件名冲突: %s 已存在，请稍后重试" % os.path.basename(target))

    os.makedirs(os.path.dirname(target), exist_ok=True)
    # 独占创建，防止并发请求在同一秒内互相覆盖
    with open(target, "xb") as fp:
        fp.write(data)

    name = os.path.basename(target)
    return {
        "name": name,
        "path": target,
        "url": ASSETS_DIR + "/" + name,
        "originalName": os.path.basename(str(original_name).replace("\\", "/")),
        "size": len(data),
    }


class MarkdownUploadHandler(MarkdownBaseHandler):
    """POST /api/md/upload?path=<md>&name=<原文件名> — 上传附件（body 为原始字节）。"""

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            md_path = ensure_md_path(request.query.get("path", ""))
            original_name = request.query.get("name", "")
            if not original_name:
                return fail("缺少上传文件名")
            result = upload_attachment(md_path, original_name, request.body)
            return ok(result)
        except FileExistsError as e:
            return fail(str(e), code=2)
        except (OSError, ValueError) as e:
            return fail(str(e))



app = make_app(MarkdownUploadHandler, "/api/md/upload")

if __name__ == "__main__":
    sys.exit(run_wsgi_cgi(app))
