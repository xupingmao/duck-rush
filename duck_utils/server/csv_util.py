# -*- coding: utf-8 -*-
"""CSV 共享数据层：供 ``duck-csv`` CLI 与 Web 编辑器共用。

提供编码/分隔符自动检测、表格读写、单元格与行列编辑、目录浏览等能力，
保存采用同目录临时文件 + ``os.replace`` 原子替换，避免中途失败破坏原文件。

仅依赖 Python 标准库；编码探测顺序为 utf-8-sig -> gb18030。
"""

import csv
import io
import os
import sys
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

MAX_FILE_BYTES: int = 10 * 1024 * 1024
MAX_ROWS: int = 200000
MAX_COLS: int = 512

SUPPORTED_ENCODINGS: Tuple[str, ...] = ("utf-8", "utf-8-sig", "gb18030", "gbk", "latin-1")
SUPPORTED_DELIMITERS: Tuple[str, ...] = (",", ";", "\t", "|")
CSV_EXTENSIONS: Tuple[str, ...] = (".csv", ".tsv")

_DELIMITER_NAMES: Dict[str, str] = {
    "comma": ",",
    ",": ",",
    "semicolon": ";",
    ";": ";",
    "tab": "\t",
    "\\t": "\t",
    "pipe": "|",
    "|": "|",
}


class CsvError(Exception):
    """CSV 读写或编辑错误。"""


def normalize_encoding(value: Optional[str]) -> str:
    """规范化编码名；auto / 空值返回 auto。"""
    name = str(value or "auto").strip().lower().replace("_", "-")
    if name in ("auto", ""):
        return "auto"
    if name == "utf8":
        return "utf-8"
    if name == "utf8-bom":
        return "utf-8-sig"
    if name in SUPPORTED_ENCODINGS:
        return name
    raise CsvError("不支持的编码: %s" % value)


def normalize_delimiter(value: Optional[str]) -> str:
    """规范化分隔符；auto / 空值返回 auto。"""
    name = str(value or "auto").strip().lower()
    if name in ("auto", ""):
        return "auto"
    if name in _DELIMITER_NAMES:
        return _DELIMITER_NAMES[name]
    if len(name) == 1:
        return name
    raise CsvError("不支持的分隔符: %s" % value)


def detect_encoding(raw: bytes) -> str:
    """按 utf-8-sig -> gb18030 顺序探测文本编码。"""
    for candidate in ("utf-8-sig", "gb18030"):
        try:
            raw.decode(candidate)
            return candidate
        except UnicodeDecodeError:
            continue
    raise CsvError("无法识别文件编码，请手动指定 --encoding")


def detect_delimiter(text: str) -> str:
    """根据样例文本推断 CSV 分隔符，失败时回退到逗号。"""
    sample = "\n".join(text.splitlines()[:20])[:65536]
    if not sample.strip():
        return ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters="".join(SUPPORTED_DELIMITERS))
        delimiter = dialect.delimiter
        if delimiter in SUPPORTED_DELIMITERS:
            return delimiter
    except csv.Error:
        pass
    # Sniffer 在单列或含复杂引号的文本上容易误判，按首行候选字符数兜底。
    first_line = sample.splitlines()[0] if sample.splitlines() else ""
    counts = {d: first_line.count(d) for d in SUPPORTED_DELIMITERS}
    best = max(counts, key=lambda d: counts[d])
    return best if counts[best] > 0 else ","


def _decode(raw: bytes, encoding: str) -> str:
    if encoding == "auto":
        encoding = detect_encoding(raw)
    try:
        return raw.decode(encoding)
    except (UnicodeDecodeError, LookupError) as exc:
        raise CsvError("按编码 %s 解码失败: %s" % (encoding, exc)) from exc


def resolve_path(path: str) -> str:
    """把路径规范化为绝对路径并检查大小上限；返回文件路径本身。"""
    if not path or not str(path).strip():
        raise CsvError("缺少文件路径")
    full = os.path.abspath(os.path.expanduser(str(path)))
    if os.path.isdir(full):
        raise CsvError("路径是目录，不是 CSV 文件: %s" % full)
    if os.path.isfile(full) and os.path.getsize(full) > MAX_FILE_BYTES:
        raise CsvError("文件超过 %d 字节上限" % MAX_FILE_BYTES)
    return full


def _validate_csv_extension(path: str) -> None:
    ext = os.path.splitext(path)[1].lower()
    if ext not in CSV_EXTENSIONS:
        raise CsvError("仅允许操作 .csv / .tsv 文件: %s" % path)


class CsvTable:
    """内存中的二维表格，表头与数据行分离。"""

    def __init__(
        self,
        path: str,
        headers: List[str],
        rows: List[List[str]],
        encoding: str = "utf-8",
        delimiter: str = ",",
        has_header: bool = True,
        size: int = 0,
        mtime: float = 0.0,
        truncated: bool = False,
    ) -> None:
        self.path = path
        self.headers = headers
        self.rows = rows
        self.encoding = encoding
        self.delimiter = delimiter
        self.has_header = has_header
        self.size = size
        self.mtime = mtime
        self.truncated = truncated

    def to_dict(self) -> Dict[str, Any]:
        """序列化为 API/JSON 友好的结构。"""
        return {
            "path": self.path,
            "name": os.path.basename(self.path),
            "encoding": self.encoding,
            "delimiter": self.delimiter,
            "has_header": self.has_header,
            "headers": self.headers,
            "rows": self.rows,
            "row_count": len(self.rows),
            "col_count": len(self.headers),
            "size": self.size,
            "mtime": self.mtime,
            "truncated": self.truncated,
        }

    def _col_index(self, col: Any) -> int:
        """把 1-based 列号或列名解析为 0-based 下标。"""
        if isinstance(col, int) and not isinstance(col, bool):
            index = col - 1
        else:
            name = str(col)
            if name in self.headers:
                index = self.headers.index(name)
            elif name.isdigit():
                index = int(name) - 1
            else:
                raise CsvError("列名不存在: %s" % col)
        if index < 0 or index >= len(self.headers):
            raise CsvError("列号越界: %s" % col)
        return index

    def _row_index(self, row: Any) -> int:
        """把 1-based 数据行号解析为 0-based 下标。"""
        try:
            index = int(row) - 1
        except (TypeError, ValueError) as exc:
            raise CsvError("行号无效: %s" % row) from exc
        if index < 0 or index >= len(self.rows):
            raise CsvError("行号越界: %s" % row)
        return index

    def _normalize_width(self) -> None:
        width = len(self.headers)
        for row in self.rows:
            if len(row) < width:
                row.extend([""] * (width - len(row)))
            elif len(row) > width:
                del row[width:]

    def set_cell(self, row: Any, col: Any, value: Any) -> str:
        """修改单元格，支持行号 1-based 与列号/列名。"""
        ri = self._row_index(row)
        ci = self._col_index(col)
        old = self.rows[ri][ci]
        self.rows[ri][ci] = "" if value is None else str(value)
        return old

    def insert_row(self, index: Optional[int] = None, values: Optional[Sequence[Any]] = None) -> None:
        """插入数据行；index 为 1-based 位置，省略则追加到末尾。"""
        if len(self.rows) >= MAX_ROWS:
            raise CsvError("行数超过上限 %d" % MAX_ROWS)
        row = ["" if v is None else str(v) for v in (values or [])]
        if index is None:
            self.rows.append(row)
        else:
            ri = int(index) - 1
            if ri < 0 or ri > len(self.rows):
                raise CsvError("插入位置越界: %s" % index)
            self.rows.insert(ri, row)
        self._normalize_width()

    def delete_row(self, index: Any) -> List[str]:
        """删除 1-based 数据行并返回被删内容。"""
        return self.rows.pop(self._row_index(index))

    def insert_col(
        self,
        name: str,
        index: Optional[int] = None,
        values: Optional[Sequence[Any]] = None,
    ) -> None:
        """插入列；index 为 1-based 位置，省略则追加到末尾。"""
        if len(self.headers) >= MAX_COLS:
            raise CsvError("列数超过上限 %d" % MAX_COLS)
        col_name = str(name or "").strip() or "列%d" % (len(self.headers) + 1)
        if col_name in self.headers:
            raise CsvError("列名已存在: %s" % col_name)
        if index is None:
            ci = len(self.headers)
        else:
            ci = int(index) - 1
            if ci < 0 or ci > len(self.headers):
                raise CsvError("插入位置越界: %s" % index)
        self.headers.insert(ci, col_name)
        extra = ["" if v is None else str(v) for v in (values or [])]
        for ri, row in enumerate(self.rows):
            value = extra[ri] if ri < len(extra) else ""
            row.insert(ci, value)
        self._normalize_width()

    def delete_col(self, col: Any) -> str:
        """删除指定列并返回列名。"""
        ci = self._col_index(col)
        name = self.headers.pop(ci)
        for row in self.rows:
            if ci < len(row):
                row.pop(ci)
        return name

    def rename_col(self, col: Any, name: str) -> str:
        """重命名指定列，返回旧列名。"""
        ci = self._col_index(col)
        new_name = str(name or "").strip()
        if not new_name:
            raise CsvError("新列名不能为空")
        if new_name != self.headers[ci] and new_name in self.headers:
            raise CsvError("列名已存在: %s" % new_name)
        old = self.headers[ci]
        self.headers[ci] = new_name
        return old


def read_csv(
    path: str,
    *,
    encoding: Optional[str] = "auto",
    delimiter: Optional[str] = "auto",
    has_header: bool = True,
    limit: Optional[int] = None,
    offset: int = 0,
) -> CsvTable:
    """读取 CSV 文件，自动识别编码与分隔符。"""
    full = resolve_path(path)
    if not os.path.isfile(full):
        raise CsvError("文件不存在: %s" % full)
    enc = normalize_encoding(encoding)
    delim = normalize_delimiter(delimiter)

    with open(full, "rb") as fp:
        raw = fp.read()
    text = _decode(raw, enc)
    used_enc = enc if enc != "auto" else detect_encoding(raw)
    used_delim = delim if delim != "auto" else detect_delimiter(text)

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=used_delim)
    all_rows = [list(row) for row in reader]
    if has_header and all_rows:
        width = len(all_rows[0])
    else:
        width = max([len(row) for row in all_rows] or [0])
    all_rows = [row[:width] + [""] * max(0, width - len(row)) for row in all_rows]

    if has_header:
        headers = all_rows[0] if all_rows else []
        data_rows = all_rows[1:]
    else:
        headers = ["列%d" % (i + 1) for i in range(width)]
        data_rows = all_rows

    start = max(0, int(offset))
    total_rows = len(data_rows)
    truncated = False
    if limit is not None:
        end = start + max(0, int(limit))
        data_rows = data_rows[start:end]
        truncated = end < total_rows
    else:
        data_rows = data_rows[start:]

    stat = os.stat(full)
    return CsvTable(
        path=full,
        headers=headers,
        rows=data_rows,
        encoding=used_enc,
        delimiter=used_delim,
        has_header=has_header,
        size=stat.st_size,
        mtime=stat.st_mtime,
        truncated=truncated,
    )


def write_csv(
    path: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    *,
    encoding: str = "utf-8",
    delimiter: str = ",",
    has_header: bool = True,
    expected_mtime: Optional[float] = None,
) -> Dict[str, Any]:
    """原子写入 CSV 文件，返回写入后的元信息。"""
    full = resolve_path(path)
    _validate_csv_extension(full)
    enc = normalize_encoding(encoding)
    if enc == "auto":
        enc = "utf-8"
    delim = normalize_delimiter(delimiter)
    if delim == "auto":
        delim = ","

    if expected_mtime is not None and os.path.isfile(full):
        actual = os.stat(full).st_mtime
        if abs(actual - float(expected_mtime)) > 0.001:
            raise CsvError("文件已被其他程序修改，请刷新后重试")

    header_list = [str(h) for h in headers]
    row_list = [[str(v) for v in row] for row in rows]
    if len(header_list) > MAX_COLS:
        raise CsvError("列数超过上限 %d" % MAX_COLS)
    if len(row_list) > MAX_ROWS:
        raise CsvError("行数超过上限 %d" % MAX_ROWS)
    width = len(header_list)
    for row in row_list:
        if len(row) != width:
            raise CsvError("每行列数必须与表头一致（%d 列）" % width)

    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=delim)
    if has_header and header_list:
        writer.writerow(header_list)
    writer.writerows(row_list)
    payload = output.getvalue().encode(enc)

    parent = os.path.dirname(full)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".duck-csv-", suffix=".tmp", dir=parent or ".")
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(payload)
        os.replace(tmp_path, full)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    stat = os.stat(full)
    return {
        "path": full,
        "name": os.path.basename(full),
        "encoding": enc,
        "delimiter": delim,
        "has_header": has_header,
        "headers": header_list,
        "row_count": len(row_list),
        "col_count": width,
        "size": stat.st_size,
        "mtime": stat.st_mtime,
    }


def save_table(table: CsvTable, *, expected_mtime: Optional[float] = None) -> Dict[str, Any]:
    """把内存表格写回原文件。"""
    result = write_csv(
        table.path,
        table.headers,
        table.rows,
        encoding=table.encoding,
        delimiter=table.delimiter,
        has_header=table.has_header,
        expected_mtime=expected_mtime,
    )
    table.size = int(result["size"])
    table.mtime = float(result["mtime"])
    return result


def browse_dir(path: Optional[str] = None) -> Dict[str, Any]:
    """列出目录中的子目录与 CSV/TSV 文件，供 Web 端选择打开。"""
    raw = str(path or "").strip()
    full = os.path.abspath(os.path.expanduser(raw)) if raw else os.path.expanduser("~")
    if not os.path.isdir(full):
        raise CsvError("目录不存在: %s" % full)
    entries: List[Dict[str, Any]] = []
    try:
        names = os.listdir(full)
    except OSError as exc:
        raise CsvError("无法读取目录: %s" % exc) from exc
    for name in sorted(names, key=lambda n: n.lower()):
        if name.startswith("."):
            continue
        child = os.path.join(full, name)
        try:
            is_dir = os.path.isdir(child)
            if not is_dir and os.path.splitext(name)[1].lower() not in CSV_EXTENSIONS:
                continue
            stat = os.stat(child)
        except OSError:
            continue
        entries.append({
            "name": name,
            "path": child,
            "is_dir": is_dir,
            "size": stat.st_size if not is_dir else 0,
            "mtime": stat.st_mtime,
        })
    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    return {"dir": full, "parent": os.path.dirname(full), "entries": entries}


def make_dir(path: Optional[str], name: str) -> Dict[str, Any]:
    """在指定目录下创建子目录，返回创建后的完整路径。"""
    raw = str(path or "").strip()
    parent = os.path.abspath(os.path.expanduser(raw)) if raw else os.path.expanduser("~")
    if not os.path.isdir(parent):
        raise CsvError("目录不存在: %s" % parent)
    clean = str(name or "").strip()
    if not clean or clean in (".", "..") or "/" in clean or "\\" in clean or clean.startswith("."):
        raise CsvError("文件夹名称不合法")
    full = os.path.join(parent, clean)
    if os.path.exists(full):
        raise CsvError("已存在同名文件或文件夹: %s" % clean)
    try:
        os.mkdir(full)
    except OSError as exc:
        raise CsvError("创建文件夹失败: %s" % exc) from exc
    return {"dir": parent, "name": clean, "path": full}


__all__ = [
    "CsvError", "CsvTable", "MAX_FILE_BYTES", "MAX_ROWS", "MAX_COLS",
    "SUPPORTED_ENCODINGS", "SUPPORTED_DELIMITERS", "CSV_EXTENSIONS",
    "normalize_encoding", "normalize_delimiter", "detect_encoding",
    "detect_delimiter", "resolve_path", "read_csv", "write_csv",
    "save_table", "browse_dir", "make_dir",
]
