#!/usr/bin/env python3
"""兼容转发层：原 Markdown 业务模块已拆分。

- 公共能力（路径校验、编码探测、响应构造、处理器基类）在 ``duck_utils.server.markdown_util``；
- 各接口处理器与业务函数在同级的 ``web-tools/wsgi/md_*.py`` 脚本中；
- 本模块只保留旧名字与 ``HANDLERS`` 映射，供既有 CLI / 测试导入方使用。
"""

import importlib.util
import os
from typing import Any, Dict, Optional, Tuple

from duck_utils.server.markdown_util import (  # noqa: F401
    ASSETS_DIR, ASSET_API_PATH, ALLOWED_CLIENT_HOSTS, FALLBACK_TEXT_ENCODINGS,
    IMAGE_EXTENSIONS, IMAGE_MIME_TYPES, MD_EXTENSIONS, SAVABLE_ENCODINGS,
    MarkdownBaseHandler, _MarkdownBase, asset_url, decode_text_bytes,
    ensure_md_path, fail, hex_preview, image_mime_type, is_allowed_client,
    looks_like_text, normalize_path, ok, read_markdown, write_markdown,
    write_text_file,
)

# WSGI 脚本在 web-tools/wsgi/；从源码布局推导，安装后可用环境变量覆盖。
# 兼容旧变量名 DUCK_WEB_TOOLS_CGI_DIR。
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_CGI_DIR = str(
    os.environ.get("DUCK_WEB_TOOLS_WSGI_DIR")
    or os.environ.get("DUCK_WEB_TOOLS_CGI_DIR")
    or os.path.join(_REPO_ROOT, "duck_rush", "web-tools", "wsgi")
)
if not os.path.isdir(_CGI_DIR):
    _CGI_DIR = os.path.join(os.getcwd(), "wsgi")

# 旧名字 -> (脚本名, 脚本内的名字)
_LAZY_EXPORTS: Dict[str, Tuple[str, str]] = {
    "list_directory": ("md_browse", "list_directory"),
    "MarkdownBrowseHandler": ("md_browse", "MarkdownBrowseHandler"),
    "describe_path": ("md_stat", "describe_path"),
    "MarkdownStatHandler": ("md_stat", "MarkdownStatHandler"),
    "MarkdownFileHandler": ("md_file", "MarkdownFileHandler"),
    "MarkdownSaveHandler": ("md_save", "MarkdownSaveHandler"),
    "create_directory": ("md_mkdir", "create_directory"),
    "MarkdownMkdirHandler": ("md_mkdir", "MarkdownMkdirHandler"),
    "read_other_file": ("md_raw", "read_other_file"),
    "MarkdownRawHandler": ("md_raw", "MarkdownRawHandler"),
    "build_attachment_path": ("md_upload", "build_attachment_path"),
    "upload_attachment": ("md_upload", "upload_attachment"),
    "MarkdownUploadHandler": ("md_upload", "MarkdownUploadHandler"),
    "MarkdownAssetHandler": ("md_asset", "MarkdownAssetHandler"),
}

_HANDLER_PATHS: Tuple[Tuple[str, str], ...] = (
    ("/api/md/browse", "MarkdownBrowseHandler"),
    ("/api/md/stat", "MarkdownStatHandler"),
    ("/api/md/file", "MarkdownFileHandler"),
    ("/api/md/raw", "MarkdownRawHandler"),
    ("/api/md/save", "MarkdownSaveHandler"),
    ("/api/md/mkdir", "MarkdownMkdirHandler"),
    ("/api/md/upload", "MarkdownUploadHandler"),
    ("/api/md/asset", "MarkdownAssetHandler"),
)

_MODULES: Dict[str, Any] = {}


def load_script(name: str) -> Any:
    """按文件名加载 wsgi 脚本（目录名带连字符，不能用常规 import）。"""
    module = _MODULES.get(name)
    if module is not None:
        return module
    path = os.path.join(_CGI_DIR, name + ".py")
    spec = importlib.util.spec_from_file_location("markdown_cgi_" + name, path)
    if spec is None or spec.loader is None:
        raise ImportError("无法加载 CGI 脚本: %s" % path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _MODULES[name] = module
    return module


def _build_handlers() -> Dict[str, Any]:
    handlers: Dict[str, Any] = {}
    for api_path, class_name in _HANDLER_PATHS:
        script_name = _LAZY_EXPORTS[class_name][0]
        handlers[api_path] = getattr(load_script(script_name), class_name)
    return handlers


def __getattr__(name: str) -> Any:
    """惰性加载脚本内的旧名字与 HANDLERS，避免导入即执行全部脚本。"""
    if name == "HANDLERS":
        value: Any = _build_handlers()
        globals()[name] = value
        return value
    target: Optional[Tuple[str, str]] = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError("module %r has no attribute %r" % (__name__, name))
    value = getattr(load_script(target[0]), target[1])
    globals()[name] = value
    return value


def __dir__() -> Any:
    return sorted(set(globals()) | set(_LAZY_EXPORTS) | {"HANDLERS"})
