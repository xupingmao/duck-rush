#!/usr/bin/env python3
"""CGI 脚本：/api/cgi-bin/md_save.py —— 保存 Markdown 或纯文本文件。"""

import sys
from typing import Any, Dict

from duck_utils.cgi_util import run_handler
from duck_utils.markdown_util import (
    MD_EXTENSIONS, MarkdownBaseHandler, fail, normalize_path, ok,
    write_markdown, write_text_file,
)


class MarkdownSaveHandler(MarkdownBaseHandler):
    """POST /api/md/save — 保存 Markdown 或纯文本文件（默认覆盖）。"""

    def do_POST(self, request: Any) -> Dict[str, Any]:
        denied = self._check_client()
        if denied:
            return denied
        try:
            data = self._get_json_body(request)
            raw_path = str(data.get("path", ""))
            content = str(data.get("content", ""))
            overwrite = bool(data.get("overwrite", True))
            if normalize_path(raw_path).lower().endswith(MD_EXTENSIONS):
                path = write_markdown(raw_path, content, overwrite)
            else:
                path = write_text_file(raw_path, content, str(data.get("encoding", "") or ""))
            return ok({"path": path})
        except (OSError, ValueError) as e:
            return fail(str(e))


if __name__ == "__main__":
    sys.exit(run_handler(MarkdownSaveHandler, "/api/md/save"))
