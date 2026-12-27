# -*- coding: utf-8 -*-
"""二维码（QR Code）与一维条码生成共享核心，供 CLI 与 WSGI/Web 共用。

二维码基于 ``segno`` 生成矩阵，一维码基于 ``python-barcode`` 生成条带；
PNG 与 SVG 均由本模块独立渲染（PNG 仅用标准库 ``zlib``/``struct``，无需 PIL/cairosvg），
保证 CLI 与 Web 服务在不同解释器下的输出完全一致。

资源限额（集中定义，所有可配置参数均做 MIN_/MAX_ 夹逼）:
- 二维码文本 <= 1024 字符，一维码文本 <= 128 字符
- 模块/条宽 scale 1~20 像素，静区 border 0~20 个模块
- 一维码独立条高 bar_height 10~400 像素（默认 80，避免与条宽 scale 绑定过矮），上下留白固定 8 像素
- 生成图像总像素 <= 3000 万，SVG 文本 <= 5MB
"""
import html
import importlib
import re
import struct
import zlib
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

# ---------- 资源限额 ----------
MAX_TEXT_CHARS = 1024          # 二维码文本上限（字符）
MAX_BARCODE_CHARS = 128        # 一维码文本上限（字符）
MIN_SCALE = 1                  # 单个模块/条的最小像素宽度
MAX_SCALE = 20                 # 单个模块/条的最大像素宽度
MIN_BORDER = 0                 # 最小静区宽度（模块数）
MAX_BORDER = 20                # 最大静区宽度（模块数）
MAX_IMAGE_PIXELS = 30_000_000  # 输出图像最大像素数
MAX_SVG_CHARS = 5_000_000      # 输出 SVG 最大字符数
DEFAULT_QR_BORDER = 4          # QR 规范建议静区 4 个模块
DEFAULT_BARCODE_BORDER = 10    # 一维码规范建议静区 10 个模块
MIN_BAR_HEIGHT = 10            # 一维码最小条高（像素）
MAX_BAR_HEIGHT = 400           # 一维码最大条高（像素）
DEFAULT_BAR_HEIGHT = 80        # 一维码默认条高（像素）
BARCODE_PAD_Y = 8              # 一维码上下留白（像素，左右静区仍由 border 控制）
DEFAULT_DARK = "#000000"
DEFAULT_LIGHT = "#FFFFFF"

QR_ERROR_LEVELS = ("L", "M", "Q", "H")
FORMATS = ("png", "svg")
KINDS = ("qr", "barcode")

# 常用一维码制：id -> (名称, 内容提示, 示例)
BARCODE_SYMBOLS: Dict[str, Tuple[str, str, str]] = {
    "code128": ("Code 128", "全 ASCII 字符，密度高，通用首选", "DUCK-2026"),
    "code39": ("Code 39", "大写字母、数字与 - . $ / + % 空格", "DUCK123"),
    "codabar": ("Codabar", "数字与 A-D、- . $ / : +", "A12345B"),
    "itf": ("ITF (Interleaved 2 of 5)", "仅偶数位数字", "12345678"),
    "ean13": ("EAN-13", "12 或 13 位数字（自动补校验位）", "5901234123457"),
    "ean8": ("EAN-8", "7 或 8 位数字（自动补校验位）", "96385074"),
    "upca": ("UPC-A", "11 或 12 位数字（自动补校验位）", "036000291452"),
    "ean14": ("EAN-14", "13 或 14 位数字（自动补校验位）", "1234567890128"),
    "isbn13": ("ISBN-13", "978/979 开头的 13 位数字", "9783161484100"),
    "isbn10": ("ISBN-10", "9 或 10 位数字/ISBN-10", "0306406152"),
    "issn": ("ISSN", "8 位数字（自动补前缀与校验位）", "03178471"),
}

_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


class CodeError(ValueError):
    """条码生成过程中的参数或编码错误。"""


def defaults() -> Dict[str, Any]:
    """返回前端/CLI 共用的默认配置、码制清单与限额。"""
    return {
        "kinds": list(KINDS),
        "formats": list(FORMATS),
        "errorLevels": list(QR_ERROR_LEVELS),
        "symbols": [
            {"id": key, "name": value[0], "hint": value[1], "example": value[2]}
            for key, value in BARCODE_SYMBOLS.items()
        ],
        "limits": {
            "maxTextChars": MAX_TEXT_CHARS,
            "maxBarcodeChars": MAX_BARCODE_CHARS,
            "minScale": MIN_SCALE,
            "maxScale": MAX_SCALE,
            "minBorder": MIN_BORDER,
            "maxBorder": MAX_BORDER,
            "minBarHeight": MIN_BAR_HEIGHT,
            "maxBarHeight": MAX_BAR_HEIGHT,
            "defaultBarHeight": DEFAULT_BAR_HEIGHT,
            "maxImagePixels": MAX_IMAGE_PIXELS,
        },
        "defaults": {
            "qr": {
                "format": "png", "error": "M", "scale": 6,
                "border": DEFAULT_QR_BORDER, "dark": DEFAULT_DARK, "light": DEFAULT_LIGHT,
            },
            "barcode": {
                "format": "png", "sym": "code128", "scale": 2,
                "border": DEFAULT_BARCODE_BORDER, "barHeight": DEFAULT_BAR_HEIGHT,
                "dark": DEFAULT_DARK, "light": DEFAULT_LIGHT,
            },
        },
    }


def resolve_kind(value: Any) -> str:
    """规范生成类型：qr / barcode（1d 作为 barcode 别名）。"""
    raw = str(value or "qr").strip().lower()
    if raw == "1d":
        return "barcode"
    if raw not in KINDS:
        raise CodeError("未知类型: %s（支持 qr / barcode）" % raw)
    return raw


def resolve_format(value: Any) -> str:
    """规范输出格式 png / svg。"""
    raw = str(value or "png").strip().lower()
    if raw not in FORMATS:
        raise CodeError("不支持的输出格式: %s（支持 png / svg）" % raw)
    return raw


def resolve_error(value: Any) -> str:
    """规范二维码纠错级别 L / M / Q / H。"""
    raw = str(value or "M").strip().upper()
    if raw not in QR_ERROR_LEVELS:
        raise CodeError("不支持的纠错级别: %s（支持 L / M / Q / H）" % raw)
    return raw


def resolve_symbol(value: Any) -> str:
    """规范一维码制。"""
    raw = str(value or "code128").strip().lower()
    if raw not in BARCODE_SYMBOLS:
        raise CodeError("不支持的一维码制: %s" % raw)
    return raw


def resolve_int(value: Any, name: str, default: int, low: int, high: int) -> int:
    """解析整数参数并按 [low, high] 夹逼；非法文本抛出 CodeError。"""
    if value is None or value == "":
        return default
    try:
        num = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise CodeError("%s 必须是整数" % name) from exc
    return max(low, min(high, num))


def resolve_scale(value: Any, default: int = 6) -> int:
    """解析并夹逼像素缩放倍数。"""
    return resolve_int(value, "scale", default, MIN_SCALE, MAX_SCALE)


def resolve_border(value: Any, default: int) -> int:
    """解析并夹逼静区宽度。"""
    return resolve_int(value, "border", default, MIN_BORDER, MAX_BORDER)


def resolve_bar_height(value: Any, default: int = DEFAULT_BAR_HEIGHT) -> int:
    """解析并夹逼一维码条高（像素）。"""
    return resolve_int(value, "bar_height", default, MIN_BAR_HEIGHT, MAX_BAR_HEIGHT)


def resolve_color(value: Any, name: str, default: str) -> str:
    """校验并规范化十六进制颜色，防止 SVG 注入。"""
    if value is None or value == "":
        return default
    raw = str(value).strip()
    if not _COLOR_RE.match(raw):
        raise CodeError("%s 颜色必须是 #RGB 或 #RRGGBB 格式" % name)
    if len(raw) == 4:
        raw = "#" + "".join(ch * 2 for ch in raw[1:])
    return raw.upper()


def validate_text(text: Any, max_chars: int) -> str:
    """校验内容非空且不超过字符上限。"""
    if text is None:
        raise CodeError("内容不能为空")
    raw = str(text)
    if not raw.strip():
        raise CodeError("内容不能为空")
    if len(raw) > max_chars:
        raise CodeError("内容过长（上限 %d 字符，当前 %d 字符）" % (max_chars, len(raw)))
    return raw


def qr_matrix(text: str, error: str = "M") -> Tuple[List[List[bool]], Dict[str, Any]]:
    """生成二维码布尔矩阵及元信息（version / error / modules）。"""
    try:
        import segno
    except ImportError as exc:
        raise CodeError("二维码依赖 segno 未安装，请执行 python install.py") from exc
    level = resolve_error(error)
    try:
        qr = segno.make(text, error=level, boost_error=False)
        matrix = [[bool(cell) for cell in row] for row in qr.matrix]
    except Exception as exc:
        raise CodeError("二维码生成失败: %s" % exc) from exc
    meta = {
        "version": qr.version,
        "error": qr.error,
        "modules": len(matrix),
        "symbolSize": "%dx%d" % (qr.symbol_size(scale=1, border=0)),
    }
    return matrix, meta


def barcode_bars(text: str, sym: str = "code128") -> Tuple[str, Dict[str, Any]]:
    """生成一维码条带（'1' 表示黑条，'0' 表示白空）及元信息。"""
    try:
        barcode = importlib.import_module("barcode")
        svg_writer = importlib.import_module("barcode.writer").SVGWriter
        barcode_error = importlib.import_module("barcode.errors").BarcodeError
    except ImportError as exc:
        raise CodeError("一维码依赖 python-barcode 未安装，请执行 python install.py") from exc
    symbol = resolve_symbol(sym)
    try:
        obj = barcode.get(symbol, text, writer=svg_writer())
        parts = obj.build()
        bars = "".join(parts)
        fullcode = obj.get_fullcode()
    except barcode_error as exc:
        raise CodeError("一维码编码失败（%s）: %s" % (BARCODE_SYMBOLS[symbol][0], exc)) from exc
    except Exception as exc:
        raise CodeError("一维码生成失败: %s" % exc) from exc
    if not bars or set(bars) - {"0", "1"}:
        raise CodeError("一维码编码结果异常")
    meta = {
        "sym": symbol,
        "symName": BARCODE_SYMBOLS[symbol][0],
        "fullcode": fullcode,
        "bars": len(bars),
    }
    return bars, meta


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    """构造带 CRC32 的 PNG 数据块。"""
    body = chunk_type + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def _rgb(color: str) -> bytes:
    """#RRGGBB -> 3 字节 RGB。"""
    return bytes((int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)))


def render_png(
    rows: Sequence[Sequence[bool]], scale: int, border: int, dark: str, light: str,
    *, bar_height: Optional[int] = None, pad_y: Optional[int] = None
) -> Tuple[bytes, int, int]:
    """把布尔矩阵渲染为 RGB PNG（纯标准库，无 PIL 依赖）。

    ``bar_height`` / ``pad_y`` 为一维码的独立行高与上下留白（像素）；
    省略时沿用二维码的 ``scale`` 行高与 ``border * scale`` 静区。
    """
    if not rows or not rows[0]:
        raise CodeError("无法渲染空的码图")
    cols = len(rows[0])
    row_h = scale if bar_height is None else bar_height
    quiet_y = border * scale if pad_y is None else pad_y
    width = (cols + 2 * border) * scale
    height = len(rows) * row_h + 2 * quiet_y
    if width * height > MAX_IMAGE_PIXELS:
        raise CodeError("图像尺寸过大（%dx%d，上限 %d 像素）" % (
            width, height, MAX_IMAGE_PIXELS))
    dark_rgb = _rgb(dark)
    light_rgb = _rgb(light)
    blank_line = light_rgb * width
    raw = bytearray()
    for _ in range(quiet_y):
        raw.append(0)  # PNG filter type 0
        raw.extend(blank_line)
    for row in rows:
        line = bytearray(blank_line)
        # 合并连续暗格，减少切片赋值次数
        x = 0
        while x < cols:
            if row[x]:
                start = x
                while x < cols and row[x]:
                    x += 1
                left = (start + border) * scale
                right = (x + border) * scale
                line[left * 3:right * 3] = dark_rgb * (right - left)
            else:
                x += 1
        scaled = bytes(line)
        for _ in range(row_h):
            raw.append(0)
            raw.extend(scaled)
    for _ in range(quiet_y):
        raw.append(0)
        raw.extend(blank_line)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n"
           + _png_chunk(b"IHDR", ihdr)
           + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6))
           + _png_chunk(b"IEND", b""))
    return png, width, height


def render_svg(
    rows: Sequence[Sequence[bool]], scale: int, border: int,
    dark: str, light: str, label: Optional[str] = None,
    *, bar_height: Optional[int] = None, pad_y: Optional[int] = None
) -> Tuple[str, int, int]:
    """把布尔矩阵渲染为紧凑 SVG（合并同一行连续暗格为单个 rect）。

    ``bar_height`` / ``pad_y`` 为一维码的独立行高与上下留白（像素）；
    省略时沿用二维码的 ``scale`` 行高与 ``border * scale`` 静区。
    """
    if not rows or not rows[0]:
        raise CodeError("无法渲染空的码图")
    cols = len(rows[0])
    row_h = scale if bar_height is None else bar_height
    quiet_y = border * scale if pad_y is None else pad_y
    width = (cols + 2 * border) * scale
    body_height = len(rows) * row_h + 2 * quiet_y
    label_height = 0
    if label:
        font_size = max(10, min(20, scale * 6))
        label_height = font_size + 8
    height = body_height + label_height
    if width * height > MAX_IMAGE_PIXELS:
        raise CodeError("图像尺寸过大（%dx%d，上限 %d 像素）" % (
            width, height, MAX_IMAGE_PIXELS))

    parts = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d" shape-rendering="crispEdges">' % (width, height, width, height),
        '<rect width="%d" height="%d" fill="%s"/>' % (width, height, light),
    ]
    for y, row in enumerate(rows):
        y0 = quiet_y + y * row_h
        x = 0
        while x < cols:
            if row[x]:
                start = x
                while x < cols and row[x]:
                    x += 1
                parts.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s"/>' % (
                    (start + border) * scale, y0,
                    (x - start) * scale, row_h, dark))
            else:
                x += 1
    if label:
        font_size = max(10, min(20, scale * 6))
        parts.append(
            '<text x="%d" y="%d" text-anchor="middle" font-family="monospace" '
            'font-size="%d" fill="%s">%s</text>' % (
                width // 2, body_height + font_size, font_size, dark, html.escape(label))
        )
    parts.append("</svg>")
    svg = "\n".join(parts)
    if len(svg) > MAX_SVG_CHARS:
        raise CodeError("SVG 内容过大（上限 %d 字符）" % MAX_SVG_CHARS)
    return svg, width, height


def generate(
    text: Any,
    *,
    kind: str = "qr",
    fmt: str = "png",
    error: str = "M",
    sym: str = "code128",
    scale: Optional[int] = None,
    border: Optional[int] = None,
    dark: Optional[str] = None,
    light: Optional[str] = None,
    show_text: bool = False,
    bar_height: Optional[int] = None,
) -> Dict[str, Any]:
    """统一生成入口，返回含 data / mime / width / height / meta 的字典。

    ``data`` 在 PNG 时为 ``bytes``，在 SVG 时为 ``str``。
    """
    code_kind = resolve_kind(kind)
    out_format = resolve_format(fmt)
    dark_color = resolve_color(dark, "dark", DEFAULT_DARK)
    light_color = resolve_color(light, "light", DEFAULT_LIGHT)
    if dark_color == light_color:
        raise CodeError("前景色与背景色不能相同")

    render_extra: Dict[str, int] = {}
    if code_kind == "qr":
        content = validate_text(text, MAX_TEXT_CHARS)
        level = resolve_error(error)
        pix = resolve_scale(scale, 6)
        quiet = resolve_border(border, DEFAULT_QR_BORDER)
        rows, meta = qr_matrix(content, level)
        label = None
    else:
        content = validate_text(text, MAX_BARCODE_CHARS)
        symbol = resolve_symbol(sym)
        pix = resolve_scale(scale, 2)
        quiet = resolve_border(border, DEFAULT_BARCODE_BORDER)
        bars, meta = barcode_bars(content, symbol)
        rows = [[ch == "1" for ch in bars]]
        label = meta["fullcode"] if (show_text and out_format == "svg") else None
        render_extra = {
            "bar_height": resolve_bar_height(bar_height),
            "pad_y": BARCODE_PAD_Y,
        }
        meta["barHeight"] = render_extra["bar_height"]

    if out_format == "png":
        data: Union[bytes, str]
        data, width, height = render_png(
            rows, pix, quiet, dark_color, light_color, **render_extra)
        mime = "image/png"
        extension = "png"
    else:
        data, width, height = render_svg(
            rows, pix, quiet, dark_color, light_color, label, **render_extra)
        mime = "image/svg+xml"
        extension = "svg"

    return {
        "kind": code_kind,
        "format": out_format,
        "mime": mime,
        "extension": extension,
        "width": width,
        "height": height,
        "data": data,
        "content": content,
        "meta": meta,
    }
