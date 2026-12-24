# -*- coding: utf-8 -*-
"""剪贴板图片格式转换（仅标准库）：Windows DIB <-> PNG。

Windows 剪贴板位图以 CF_DIB / CF_DIBV5 提供（BITMAPINFOHEADER + 像素，
通常为自下而上的 BGRA/BGR），而 Web 展示与落盘统一使用 PNG。
本模块提供有界、无第三方依赖的双向转换。
"""

import struct
import zlib
from typing import List, Tuple

PNG_SIGNATURE: bytes = b"\x89PNG\r\n\x1a\n"
MAX_IMAGE_PIXELS: int = 30000000
BI_RGB: int = 0
BI_BITFIELDS: int = 3


class ImageFormatError(ValueError):
    """位图或 PNG 格式不支持 / 数据损坏。"""


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))


def png_info(data: bytes) -> Tuple[int, int]:
    """读取 PNG 宽高并校验签名。"""
    if len(data) < 24 or not data.startswith(PNG_SIGNATURE):
        raise ImageFormatError("不是有效的 PNG 数据")
    if data[12:16] != b"IHDR":
        raise ImageFormatError("PNG 缺少 IHDR 块")
    width, height, bit_depth, color_type = struct.unpack_from(">IIBB", data, 16)
    if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
        raise ImageFormatError("PNG 尺寸无效或过大")
    if bit_depth != 8 or color_type not in (2, 6):
        raise ImageFormatError("仅支持 8 位 RGB / RGBA PNG")
    return width, height


def encode_png(width: int, height: int, rgb_rows: bytes) -> bytes:
    """把自上而下的 RGB24 像素编码为 PNG。"""
    stride = width * 3
    if len(rgb_rows) != stride * height:
        raise ImageFormatError("RGB 像素尺寸不匹配")
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter type 0 (None)
        raw.extend(rgb_rows[y * stride:(y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (PNG_SIGNATURE + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6))
            + _png_chunk(b"IEND", b""))


def _row_to_rgb(row: bytes, width: int, bit_count: int,
                palette: bytes, compression: int) -> bytes:
    out = bytearray(width * 3)
    if bit_count == 24:
        out[0::3] = row[2:width * 3:3]
        out[1::3] = row[1:width * 3:3]
        out[2::3] = row[0:width * 3:3]
    elif bit_count == 32:
        out[0::3] = row[2:width * 4:4]
        out[1::3] = row[1:width * 4:4]
        out[2::3] = row[0:width * 4:4]
    elif bit_count == 8:
        for i in range(width):
            idx = row[i] * 3
            out[3 * i:3 * i + 3] = palette[idx:idx + 3]
    else:
        raise ImageFormatError("暂不支持 %d 位色深" % bit_count)
    if compression == BI_BITFIELDS:
        raise ImageFormatError("暂不支持自定义位掩码")
    return bytes(out)


def dib_to_png(data: bytes, max_pixels: int = MAX_IMAGE_PIXELS) -> Tuple[bytes, int, int]:
    """Windows DIB / DIBV5 -> (PNG 字节, 宽, 高)。支持 BI_RGB 的 8/24/32 位。"""
    if len(data) < 40:
        raise ImageFormatError("位图数据不完整")
    header_size = struct.unpack_from("<I", data, 0)[0]
    if header_size < 40 or len(data) < header_size:
        raise ImageFormatError("不支持的位图头")
    width, height_signed = struct.unpack_from("<ii", data, 4)
    planes, bit_count = struct.unpack_from("<HH", data, 12)
    compression = struct.unpack_from("<I", data, 16)[0]
    clr_used = struct.unpack_from("<I", data, 32)[0]
    if width <= 0 or height_signed == 0 or planes != 1:
        raise ImageFormatError("位图尺寸或平面数无效")
    height = abs(height_signed)
    if width * height > max_pixels:
        raise ImageFormatError("位图尺寸过大（%d×%d）" % (width, height))
    if compression not in (BI_RGB, BI_BITFIELDS) or bit_count not in (8, 24, 32):
        raise ImageFormatError("暂不支持该位图压缩或色深（compression=%d, bpp=%d）"
                               % (compression, bit_count))
    if bit_count == 8 and compression != BI_RGB:
        raise ImageFormatError("暂不支持压缩的 8 位位图")
    mask_size = 12 if compression == BI_BITFIELDS else 0
    palette_count = clr_used if clr_used else (1 << bit_count if bit_count <= 8 else 0)
    palette_start = header_size + mask_size
    palette_size = palette_count * 4
    offset = palette_start + palette_size
    stride = ((width * bit_count + 31) // 32) * 4
    if len(data) < offset + stride * height:
        raise ImageFormatError("位图像素数据不完整")
    palette = b""
    if bit_count == 8:
        raw_palette = data[palette_start:palette_start + palette_size]
        # 调色板为 BGRA，转成 RGB 供查表
        palette = bytes(raw_palette[i] for i in range(len(raw_palette)) if i % 4 != 3)
    rows: List[bytes] = []
    top_down = height_signed < 0
    for y in range(height):
        src_y = y if top_down else height - 1 - y
        start = offset + src_y * stride
        rows.append(_row_to_rgb(data[start:start + stride], width, bit_count,
                                palette, compression))
    return encode_png(width, height, b"".join(rows)), width, height


def _unfilter_png(raw: bytes, width: int, height: int, bpp: int) -> bytes:
    stride = width * bpp
    if len(raw) != height * (stride + 1):
        raise ImageFormatError("PNG 解压后的像素大小不匹配")
    out = bytearray()
    prev = bytearray(stride)
    pos = 0
    for _ in range(height):
        filter_type = raw[pos]
        pos += 1
        line = bytearray(raw[pos:pos + stride])
        pos += stride
        if filter_type == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif filter_type == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif filter_type == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif filter_type == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        elif filter_type != 0:
            raise ImageFormatError("不支持的 PNG 行过滤器: %d" % filter_type)
        out.extend(line)
        prev = line
    return bytes(out)


def png_to_dib(data: bytes) -> bytes:
    """PNG -> 32 位自下而上 BGRA DIB（可直接放入 CF_DIB）。"""
    width, height = png_info(data)
    pos = 8
    idat: List[bytes] = []
    color_type = 2
    while pos + 12 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        kind = data[pos + 4:pos + 8]
        payload_start = pos + 8
        if payload_start + length + 4 > len(data):
            raise ImageFormatError("PNG 块长度越界")
        payload = data[payload_start:payload_start + length]
        if kind == b"IHDR":
            color_type = payload[9]
        elif kind == b"IDAT":
            idat.append(payload)
        elif kind == b"IEND":
            break
        pos = payload_start + length + 4
    if not idat:
        raise ImageFormatError("PNG 缺少 IDAT 数据")
    bpp = 3 if color_type == 2 else 4
    max_raw = height * (1 + width * bpp) + 1
    decompressor = zlib.decompressobj()
    raw = decompressor.decompress(b"".join(idat), max_raw)
    if decompressor.unconsumed_tail or len(raw) > max_raw - 1:
        raise ImageFormatError("PNG 解压数据过大")
    pixels = _unfilter_png(raw, width, height, bpp)
    stride = width * 4
    image_size = stride * height
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 32, BI_RGB,
                         image_size, 0, 0, 0, 0)
    body = bytearray(image_size)
    for y in range(height):
        src = y * width * bpp
        dst = (height - 1 - y) * stride
        for x in range(width):
            s = src + x * bpp
            d = dst + x * 4
            body[d] = pixels[s + 2]
            body[d + 1] = pixels[s + 1]
            body[d + 2] = pixels[s]
            body[d + 3] = 0
    return header + bytes(body)
