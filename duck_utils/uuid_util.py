# -*- coding: utf-8 -*-
"""UUID 生成与解析的共享核心（CLI ``duck-uuid`` 与 WSGI ``uuid_api.py`` 共用）。

支持 RFC 4122 / RFC 9562 的 v1、v3、v4、v5、v7 版本，以及 canonical / upper /
urn / hex / braces 五种输出格式；v3/v5 支持内置命名空间或自定义 UUID 命名空间，
v1 支持自定义 MAC 节点；v7 按 RFC 9562 实现毫秒时间戳 + 同毫秒单调递增随机位。

所有外部输入（数量、文本长度、条目数、命名空间、节点）均有明确上限并夹逼/校验，
防止无界生成或超大解析。仅依赖 Python 标准库。
"""

import datetime
import os
import re
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

MIN_COUNT: int = 1
MAX_COUNT: int = 1000  # 单次最多生成的 UUID 数量（个）
MAX_INSPECT_ITEMS: int = 1000  # 单次最多解析的 UUID 条目数（条）
MAX_TEXT_CHARS: int = 128 * 1024  # 单次解析输入文本上限（字符）
MAX_NAME_CHARS: int = 4096  # v3/v5 名称上限（字符）
MAX_NODE_CHARS: int = 32  # v1 节点字符串上限（字符）
MAX_ERROR_INPUT_CHARS: int = 128  # 错误条目回显上限（字符）

VERSIONS: Tuple[int, ...] = (1, 3, 4, 5, 7)
FORMATS: Tuple[str, ...] = ("canonical", "upper", "urn", "hex", "braces")
NAMESPACES: Tuple[str, ...] = ("dns", "url", "oid", "x500")

_BUILTIN_NAMESPACES: Dict[str, uuid.UUID] = {
    "dns": uuid.NAMESPACE_DNS,
    "url": uuid.NAMESPACE_URL,
    "oid": uuid.NAMESPACE_OID,
    "x500": uuid.NAMESPACE_X500,
}

_HEX_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_CANONICAL_RE = re.compile(r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$")
_MAC_SEPARATORS_RE = re.compile(r"[\s:\-]")
_NODE_INT_RE = re.compile(r"^[0-9a-fA-F]{1,12}$")

_v7_lock = threading.Lock()
_v7_state: Dict[str, int] = {"ms": -1, "rand_a": 0, "rand_b": 0}


class UUIDError(ValueError):
    """UUID 参数校验或解析失败。"""


def resolve_count(value: Any, default: int = 1) -> int:
    """把数量夹逼到 ``[MIN_COUNT, MAX_COUNT]``；非整数输入抛出 UUIDError。"""
    if value is None or value == "":
        return default
    try:
        if isinstance(value, bool):
            raise ValueError("bool is not a count")
        count = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise UUIDError("数量必须是整数（上限 %d）" % MAX_COUNT) from exc
    return max(MIN_COUNT, min(MAX_COUNT, count))


def resolve_version(value: Any, default: int = 4) -> int:
    """解析版本号（支持 ``4`` 或 ``v4``），非法值抛出 UUIDError。"""
    if value is None or value == "":
        return default
    text = str(value).strip().lower().lstrip("v")
    try:
        version = int(text)
    except ValueError as exc:
        raise UUIDError("不支持的 UUID 版本: %s（可选 %s）" % (value, ", ".join(map(str, VERSIONS)))) from exc
    if version not in VERSIONS:
        raise UUIDError("不支持的 UUID 版本: %s（可选 %s）" % (value, ", ".join(map(str, VERSIONS))))
    return version


def resolve_format(value: Any, default: str = "canonical") -> str:
    """解析输出格式，非法值抛出 UUIDError。"""
    if value is None or value == "":
        return default
    fmt = str(value).strip().lower()
    if fmt not in FORMATS:
        raise UUIDError("不支持的输出格式: %s（可选 %s）" % (value, ", ".join(FORMATS)))
    return fmt


def resolve_namespace(value: Any) -> uuid.UUID:
    """解析 v3/v5 命名空间：内置名称（dns/url/oid/x500）或 UUID 字符串。"""
    if value is None or str(value).strip() == "":
        return _BUILTIN_NAMESPACES["dns"]
    text = str(value).strip()
    key = text.lower()
    if key in _BUILTIN_NAMESPACES:
        return _BUILTIN_NAMESPACES[key]
    try:
        return uuid.UUID(text)
    except ValueError as exc:
        raise UUIDError("命名空间必须是 dns/url/oid/x500 或合法 UUID: %s" % text) from exc


def resolve_name(value: Any) -> str:
    """校验 v3/v5 名称，非空且不超过 MAX_NAME_CHARS。"""
    text = "" if value is None else str(value)
    if not text.strip():
        raise UUIDError("v3 / v5 需要提供非空的 name 参数")
    if len(text) > MAX_NAME_CHARS:
        raise UUIDError("name 过长（上限 %d 字符）" % MAX_NAME_CHARS)
    return text


def resolve_node(value: Any) -> Optional[int]:
    """解析 v1 的 48 位节点（MAC）：冒号/连字符分隔、12 位十六进制或整数。"""
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    if len(text) > MAX_NODE_CHARS:
        raise UUIDError("node 过长（上限 %d 字符）" % MAX_NODE_CHARS)
    if _NODE_INT_RE.match(text) and not _MAC_SEPARATORS_RE.search(text):
        node = int(text, 16)
    else:
        parts = [p for p in _MAC_SEPARATORS_RE.split(text) if p]
        if len(parts) != 6 or any(not _NODE_INT_RE.match(p) or len(p) != 2 for p in parts):
            raise UUIDError("node 必须是 48 位 MAC（如 00:1a:2b:3c:4d:5e）或 12 位十六进制")
        node = int("".join(parts), 16)
    if node < 0 or node >= (1 << 48):
        raise UUIDError("node 超出 48 位范围")
    return node


def format_uuid(value: uuid.UUID, fmt: str = "canonical") -> str:
    """按指定格式输出 UUID。"""
    fmt = resolve_format(fmt)
    if fmt == "upper":
        return str(value).upper()
    if fmt == "urn":
        return value.urn
    if fmt == "hex":
        return value.hex
    if fmt == "braces":
        return "{" + str(value) + "}"
    return str(value)


def detect_format(text: str) -> str:
    """检测输入文本的 UUID 表示格式。"""
    raw = text.strip()
    if raw.lower().startswith("urn:uuid:"):
        return "urn"
    if raw.startswith("{") and raw.endswith("}"):
        return "braces"
    if _HEX_RE.match(raw):
        return "hex"
    if _CANONICAL_RE.match(raw):
        return "canonical" if raw == raw.lower() else "upper"
    return "unknown"


def uuid7() -> uuid.UUID:
    """生成 RFC 9562 UUIDv7：48 位毫秒时间戳 + 同毫秒单调递增随机位。"""
    with _v7_lock:
        ms = time.time_ns() // 1_000_000
        if ms != _v7_state["ms"]:
            _v7_state["ms"] = ms
            _v7_state["rand_a"] = int.from_bytes(os.urandom(2), "big") & 0x0FFF
            _v7_state["rand_b"] = int.from_bytes(os.urandom(8), "big") & ((1 << 62) - 1)
        else:
            _v7_state["rand_b"] += 1
            if _v7_state["rand_b"] >= (1 << 62):
                _v7_state["rand_b"] = 0
                _v7_state["rand_a"] = (_v7_state["rand_a"] + 1) & 0x0FFF
        ts = _v7_state["ms"] & ((1 << 48) - 1)
        rand_a = _v7_state["rand_a"]
        rand_b = _v7_state["rand_b"]
    value = (ts << 80) | (0x7 << 76) | (rand_a << 64) | (0x2 << 62) | rand_b
    return uuid.UUID(int=value)


def generate_uuids(
    version: Any = 4,
    count: Any = 1,
    fmt: Any = "canonical",
    namespace: Any = "dns",
    name: Any = "",
    node: Any = None,
) -> List[str]:
    """批量生成 UUID，返回按 ``fmt`` 格式化后的字符串列表。"""
    ver = resolve_version(version)
    num = resolve_count(count)
    out_fmt = resolve_format(fmt)
    ns_uuid = resolve_namespace(namespace) if ver in (3, 5) else None
    name_text = resolve_name(name) if ver in (3, 5) else ""
    node_int = resolve_node(node) if ver == 1 else None

    results: List[str] = []
    for _ in range(num):
        if ver == 1:
            value = uuid.uuid1(node=node_int) if node_int is not None else uuid.uuid1()
        elif ver == 3:
            assert ns_uuid is not None
            value = uuid.uuid3(ns_uuid, name_text)
        elif ver == 4:
            value = uuid.uuid4()
        elif ver == 5:
            assert ns_uuid is not None
            value = uuid.uuid5(ns_uuid, name_text)
        else:
            value = uuid7()
        results.append(format_uuid(value, out_fmt))
    return results


def _timestamp_info(value: uuid.UUID) -> Tuple[Optional[int], Optional[str]]:
    """返回 v1 / v7 的毫秒时间戳与 UTC ISO 文本，其余版本返回 (None, None)。"""
    if value.version == 1:
        # Gregorian epoch (1582-10-15) → Unix epoch 的偏移为 12219292800 秒
        # value.time 的单位为 100 纳秒，1 毫秒 = 10000 个刻度
        ticks = value.time - 122192928000000000
        ms = ticks // 10000
    elif value.version == 7:
        ms = (value.int >> 80) & ((1 << 48) - 1)
    else:
        return None, None
    iso = datetime.datetime.fromtimestamp(ms / 1000.0, tz=datetime.timezone.utc).isoformat()
    return ms, iso


def inspect_uuid(text: str) -> Dict[str, Any]:
    """解析单个 UUID，返回各格式与元信息；非法输入抛出 UUIDError。"""
    raw = "" if text is None else str(text)
    trimmed = raw.strip()
    if not trimmed:
        raise UUIDError("UUID 不能为空")
    if len(trimmed) > MAX_ERROR_INPUT_CHARS:
        raise UUIDError("单个 UUID 过长（上限 %d 字符）" % MAX_ERROR_INPUT_CHARS)
    try:
        value = uuid.UUID(trimmed)
    except (ValueError, AttributeError) as exc:
        raise UUIDError("无效的 UUID: %s" % trimmed) from exc
    ts_ms, ts_iso = _timestamp_info(value)
    return {
        "input": trimmed,
        "format": detect_format(trimmed),
        "canonical": str(value),
        "upper": str(value).upper(),
        "urn": value.urn,
        "hex": value.hex,
        "braces": "{" + str(value) + "}",
        "version": value.version,
        "variant": value.variant,
        "rfc4122": value.variant == uuid.RFC_4122,
        "timestamp_ms": ts_ms,
        "timestamp": ts_iso,
        "node": ("%012x" % value.node) if value.version == 1 else None,
    }


def split_inspect_lines(text: str) -> List[str]:
    """按行切分待解析文本，校验长度与条目数上限。"""
    raw = "" if text is None else str(text)
    if len(raw) > MAX_TEXT_CHARS:
        raise UUIDError("待解析文本过长（上限 %d 字符）" % MAX_TEXT_CHARS)
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if len(lines) > MAX_INSPECT_ITEMS:
        raise UUIDError("待解析条目过多（上限 %d 条）" % MAX_INSPECT_ITEMS)
    return lines


def inspect_text(text: str) -> Dict[str, Any]:
    """批量解析多行 UUID，返回 ``items`` 与 ``errors``。"""
    lines = split_inspect_lines(text)
    items: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []
    for line in lines:
        try:
            items.append(inspect_uuid(line))
        except UUIDError as exc:
            errors.append({
                "input": line[:MAX_ERROR_INPUT_CHARS],
                "message": str(exc),
            })
    return {"items": items, "errors": errors, "total": len(lines)}


def defaults() -> Dict[str, Any]:
    """返回可供前端展示的默认配置与限额。"""
    return {
        "versions": list(VERSIONS),
        "formats": list(FORMATS),
        "namespaces": list(NAMESPACES),
        "limits": {
            "min_count": MIN_COUNT,
            "max_count": MAX_COUNT,
            "max_inspect_items": MAX_INSPECT_ITEMS,
            "max_text_chars": MAX_TEXT_CHARS,
            "max_name_chars": MAX_NAME_CHARS,
            "max_node_chars": MAX_NODE_CHARS,
        },
    }
