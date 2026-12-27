# -*- coding: utf-8 -*-
"""账号密码保险箱共享核心：供 ``duck-pass`` CLI 与 Web 界面共用。

数据整体加密后持久化到 ``~/.duck-rush/data/duck-pass/vault.enc``
（支持 ``DUCK_PASS_FILE`` 覆盖路径）。加密方案仅依赖 Python 标准库：

- 口令经 PBKDF2-HMAC-SHA256（随机盐 + 固定迭代次数）派生 32 字节主密钥；
- 主密钥按用途分为加密密钥与 MAC 密钥（HMAC-SHA256 域分离）；
- 明文 JSON 使用 HMAC-SHA256 计数器模式生成的密钥流异或加密，
  并对「魔数 + 迭代次数 + 盐 + nonce + 密文」做 encrypt-then-MAC 校验；
- 每次写入刷新 nonce，解密前用 ``hmac.compare_digest`` 恒时比较 MAC，
  口令错误或文件被篡改均拒绝解密。

访问日志（查看密码的事件）也存放在加密载荷内部，不泄露站点等元数据；
使用频率统计完全由访问日志派生。写入统一使用临时文件 + ``os.replace`` 原子替换。
"""

import base64
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from duck_utils.os_util import get_command_data_dir

COMMAND_NAME: str = "duck-pass"
DATA_FILENAME: str = "vault.enc"
PASS_FILE_ENV: str = "DUCK_PASS_FILE"
MAGIC: str = "DUCKPASS1"
KDF_NAME: str = "pbkdf2-hmac-sha256"
CIPHER_NAME: str = "hmac-sha256-ctr-etm"
VAULT_VERSION: int = 1

KDF_ITERATIONS: int = 200000
MIN_KDF_ITERATIONS: int = 10000
MAX_KDF_ITERATIONS: int = 1000000
SALT_BYTES: int = 16
NONCE_BYTES: int = 16
KEY_BYTES: int = 32
BLOCK_BYTES: int = 32

# 资源限额（字节 / 条目数），先验后读，避免外部数据导致无界内存占用
MAX_VAULT_BYTES: int = 10 * 1024 * 1024      # 加密文件 10MB
MAX_PLAINTEXT_BYTES: int = 4 * 1024 * 1024   # 解密载荷 4MB
MAX_ITEMS: int = 20000
MAX_ACCESS_LOGS: int = 20000
MAX_SITE_BYTES: int = 512
MAX_ACCOUNT_BYTES: int = 512
MAX_PASSWORD_BYTES: int = 1024
MAX_NOTE_BYTES: int = 8 * 1024
MAX_TAGS: int = 20
MAX_TAG_BYTES: int = 128
MIN_PASSPHRASE_LEN: int = 6
MAX_PASSPHRASE_BYTES: int = 1024
MIN_PASSWORD_LEN: int = 8
MAX_PASSWORD_LEN: int = 128
MIN_LIST_LIMIT: int = 1
MAX_LIST_LIMIT: int = 200
DEFAULT_LIST_LIMIT: int = 200
MAX_LOG_LIMIT: int = 500

UPDATABLE_FIELDS = ("site", "account", "password", "registered", "tags", "note")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class VaultError(Exception):
    """保险箱读写、加密或参数校验错误。"""


class AuthError(VaultError):
    """口令错误或加密数据校验失败。"""

    def __init__(self, message: str, code: str = "401") -> None:
        super().__init__(message)
        self.code = code


def get_pass_dir() -> str:
    """返回 duck-pass 专属数据目录 ``~/.duck-rush/data/duck-pass``。"""
    return get_command_data_dir(COMMAND_NAME)


def get_pass_path() -> str:
    """返回加密保险箱文件路径，支持 ``DUCK_PASS_FILE`` 覆盖。"""
    custom = os.environ.get(PASS_FILE_ENV, "").strip()
    if custom:
        return os.path.abspath(os.path.expanduser(custom))
    return os.path.join(get_pass_dir(), DATA_FILENAME)


def _b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _b64d(value: Any, name: str, max_bytes: int) -> bytes:
    if not isinstance(value, str):
        raise VaultError("%s 必须是 base64 字符串" % name)
    try:
        raw = base64.b64decode(value.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError) as exc:
        raise VaultError("%s 不是合法 base64" % name) from exc
    if len(raw) > max_bytes:
        raise VaultError("%s 超过 %d 字节上限" % (name, max_bytes))
    return raw


def check_passphrase(passphrase: Any) -> str:
    """校验保险箱口令：必须是字符串且长度满足下限与字节上限。"""
    if not isinstance(passphrase, str):
        raise VaultError("口令必须是字符串")
    if len(passphrase) < MIN_PASSPHRASE_LEN:
        raise VaultError("口令长度不能少于 %d 个字符" % MIN_PASSPHRASE_LEN)
    if len(passphrase.encode("utf-8")) > MAX_PASSPHRASE_BYTES:
        raise VaultError("口令超过 %d 字节上限" % MAX_PASSPHRASE_BYTES)
    return passphrase


def derive_key(passphrase: str, salt: bytes, iterations: int) -> bytes:
    """用 PBKDF2-HMAC-SHA256 从口令派生主密钥。"""
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations,
                               dklen=KEY_BYTES)


def _split_keys(master: bytes, nonce: bytes) -> Tuple[bytes, bytes]:
    enc_key = hmac.new(master, b"enc:" + nonce, hashlib.sha256).digest()
    mac_key = hmac.new(master, b"mac:" + nonce, hashlib.sha256).digest()
    return enc_key, mac_key


def _crypt(plaintext: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    """HMAC-SHA256 计数器模式密钥流异或（加解密同函数）。"""
    out = bytearray(len(plaintext))
    counter = 0
    for offset in range(0, len(plaintext), BLOCK_BYTES):
        block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"),
                         hashlib.sha256).digest()
        chunk = plaintext[offset:offset + BLOCK_BYTES]
        for i, byte in enumerate(chunk):
            out[offset + i] = byte ^ block[i]
        counter += 1
    return bytes(out)


def _mac_data(iterations: int, salt: bytes, nonce: bytes, ciphertext: bytes) -> bytes:
    return (MAGIC.encode("ascii") + iterations.to_bytes(4, "big")
            + salt + nonce + ciphertext)


def encrypt_payload(payload: Dict[str, Any], passphrase: str,
                    iterations: int = KDF_ITERATIONS) -> str:
    """把明文字典加密为可持久化的 JSON 信封字符串。"""
    check_passphrase(passphrase)
    if iterations < MIN_KDF_ITERATIONS or iterations > MAX_KDF_ITERATIONS:
        raise VaultError("KDF 迭代次数须在 %d~%d 之间" % (
            MIN_KDF_ITERATIONS, MAX_KDF_ITERATIONS))
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"),
                     default=str).encode("utf-8")
    if len(raw) > MAX_PLAINTEXT_BYTES:
        raise VaultError("保险箱内容超过 %d 字节上限" % MAX_PLAINTEXT_BYTES)
    salt = secrets.token_bytes(SALT_BYTES)
    nonce = secrets.token_bytes(NONCE_BYTES)
    master = derive_key(passphrase, salt, iterations)
    enc_key, mac_key = _split_keys(master, nonce)
    ciphertext = _crypt(raw, enc_key, nonce)
    tag = hmac.new(mac_key, _mac_data(iterations, salt, nonce, ciphertext),
                   hashlib.sha256).digest()
    envelope = {
        "magic": MAGIC,
        "version": VAULT_VERSION,
        "kdf": {"name": KDF_NAME, "iterations": iterations, "salt": _b64e(salt)},
        "cipher": {"name": CIPHER_NAME, "nonce": _b64e(nonce)},
        "tag": _b64e(tag),
        "data": _b64e(ciphertext),
    }
    return json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))


def decrypt_payload(envelope_text: str, passphrase: str) -> Tuple[Dict[str, Any], bytes, int]:
    """校验并解密 JSON 信封，返回 ``(明文字典, 盐, 迭代次数)``。"""
    try:
        envelope = json.loads(envelope_text)
    except (TypeError, ValueError) as exc:
        raise VaultError("保险箱文件格式损坏") from exc
    if not isinstance(envelope, dict) or envelope.get("magic") != MAGIC:
        raise VaultError("不是有效的 duck-pass 保险箱文件")
    kdf = envelope.get("kdf")
    cipher = envelope.get("cipher")
    if not isinstance(kdf, dict) or not isinstance(cipher, dict):
        raise VaultError("保险箱加密头损坏")
    if kdf.get("name") != KDF_NAME or cipher.get("name") != CIPHER_NAME:
        raise VaultError("不支持的加密算法")
    try:
        iterations = int(kdf.get("iterations", 0))
    except (TypeError, ValueError) as exc:
        raise VaultError("KDF 迭代次数无效") from exc
    if iterations < MIN_KDF_ITERATIONS or iterations > MAX_KDF_ITERATIONS:
        raise VaultError("KDF 迭代次数超出允许范围")
    salt = _b64d(kdf.get("salt"), "salt", SALT_BYTES)
    nonce = _b64d(cipher.get("nonce"), "nonce", NONCE_BYTES)
    tag = _b64d(envelope.get("tag"), "tag", BLOCK_BYTES)
    ciphertext = _b64d(envelope.get("data"), "data", MAX_PLAINTEXT_BYTES + BLOCK_BYTES)
    if len(salt) != SALT_BYTES or len(nonce) != NONCE_BYTES or len(tag) != BLOCK_BYTES:
        raise VaultError("保险箱加密参数长度无效")

    master = derive_key(passphrase, salt, iterations)
    enc_key, mac_key = _split_keys(master, nonce)
    expect = hmac.new(mac_key, _mac_data(iterations, salt, nonce, ciphertext),
                      hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expect):
        raise AuthError("口令错误或保险箱数据已被篡改")
    raw = _crypt(ciphertext, enc_key, nonce)
    if len(raw) > MAX_PLAINTEXT_BYTES:
        raise VaultError("保险箱内容超过 %d 字节上限" % MAX_PLAINTEXT_BYTES)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise VaultError("解密后的内容不是合法 JSON") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise VaultError("保险箱数据结构无效")
    return payload, salt, iterations


def generate_password(length: int = 16, use_symbols: bool = True,
                      exclude_ambiguous: bool = False) -> str:
    """生成强随机密码，长度夹逼在 8~128，保证所选字符类别至少出现一次。"""
    try:
        length = int(length)
    except (TypeError, ValueError):
        length = 16
    length = max(MIN_PASSWORD_LEN, min(MAX_PASSWORD_LEN, length))
    lower = "abcdefghijklmnopqrstuvwxyz"
    upper = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    digits = "0123456789"
    symbols = "!@#$%^&*()-_=+[]{}:,.?/"
    if exclude_ambiguous:
        for ch in "lIO0o1":
            lower = lower.replace(ch, "")
            upper = upper.replace(ch, "")
            digits = digits.replace(ch, "")
    groups = [lower, upper, digits]
    if use_symbols:
        groups.append(symbols)
    pool = "".join(groups)
    rng = secrets.SystemRandom()
    chars = [rng.choice(group) for group in groups]
    chars.extend(rng.choice(pool) for _ in range(length - len(chars)))
    rng.shuffle(chars)
    return "".join(chars)


def _check_text(value: Any, name: str, max_bytes: int,
                allow_empty: bool = True, allow_newline: bool = False) -> str:
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value
    else:
        raise VaultError("%s 必须是字符串" % name)
    if not allow_empty and not text.strip():
        raise VaultError("%s 不能为空" % name)
    if "\x00" in text or (not allow_newline and ("\n" in text or "\r" in text)):
        raise VaultError("%s 包含非法字符" % name)
    if len(text.encode("utf-8")) > max_bytes:
        raise VaultError("%s 超过 %d 字节上限" % (name, max_bytes))
    return text.strip() if name in ("网站", "账号", "注册时间") else text


def normalize_tags(value: Any) -> List[str]:
    """归一化标签：字符串数组或中英文逗号分隔字符串。"""
    if value is None:
        raw: List[Any] = []
    elif isinstance(value, str):
        raw = re.split(r"[,，]", value)
    elif isinstance(value, list):
        raw = value
    else:
        raise VaultError("tags 必须是字符串数组或逗号分隔的字符串")
    result: List[str] = []
    for item in raw:
        if item is None:
            continue
        if not isinstance(item, str):
            raise VaultError("标签必须是字符串")
        tag = item.strip()
        if not tag:
            continue
        _check_text(tag, "标签", MAX_TAG_BYTES, allow_empty=False)
        if tag not in result:
            result.append(tag)
    if len(result) > MAX_TAGS:
        raise VaultError("单条账号最多允许 %d 个标签" % MAX_TAGS)
    return result


def normalize_registered(value: Any) -> str:
    """校验可选注册日期（YYYY-MM-DD），空表示未填写。"""
    text = _check_text(value, "注册时间", 32).strip()
    if not text:
        return ""
    if not DATE_RE.match(text):
        raise VaultError("注册时间格式须为 YYYY-MM-DD")
    try:
        datetime.date.fromisoformat(text)
    except ValueError as exc:
        raise VaultError("注册时间不是有效日期") from exc
    return text


def validate_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """校验并规范化一条账号记录。"""
    return {
        "site": _check_text(item.get("site"), "网站", MAX_SITE_BYTES, allow_empty=False),
        "account": _check_text(item.get("account"), "账号", MAX_ACCOUNT_BYTES,
                               allow_empty=False),
        "password": _check_text(item.get("password"), "密码", MAX_PASSWORD_BYTES,
                                allow_empty=False),
        "registered": normalize_registered(item.get("registered")),
        "tags": normalize_tags(item.get("tags")),
        "note": _check_text(item.get("note"), "备注", MAX_NOTE_BYTES, allow_newline=True),
    }


def _empty_state() -> Dict[str, Any]:
    now = time.time()
    return {"version": VAULT_VERSION, "created_time": now, "updated_time": now,
            "items": [], "access_log": []}


class Vault:
    """已解锁的保险箱实例：内存中持有派生密钥与明文状态。"""

    def __init__(self, path: str, master: bytes, salt: bytes,
                 iterations: int, state: Dict[str, Any]) -> None:
        self.path = path
        self._master = master
        self._salt = salt
        self._iterations = iterations
        self._state = state

    def _save(self) -> None:
        self._state["updated_time"] = time.time()
        self._atomic_write(self._encrypt_with_master())

    def _encrypt_with_master(self) -> str:
        """用已缓存主密钥加密当前状态（不重复执行 PBKDF2）。"""
        raw = json.dumps(self._state, ensure_ascii=False, separators=(",", ":"),
                         default=str).encode("utf-8")
        if len(raw) > MAX_PLAINTEXT_BYTES:
            raise VaultError("保险箱内容超过 %d 字节上限" % MAX_PLAINTEXT_BYTES)
        nonce = secrets.token_bytes(NONCE_BYTES)
        enc_key, mac_key = _split_keys(self._master, nonce)
        ciphertext = _crypt(raw, enc_key, nonce)
        tag = hmac.new(mac_key, _mac_data(self._iterations, self._salt, nonce, ciphertext),
                       hashlib.sha256).digest()
        envelope = {
            "magic": MAGIC,
            "version": VAULT_VERSION,
            "kdf": {"name": KDF_NAME, "iterations": self._iterations,
                    "salt": _b64e(self._salt)},
            "cipher": {"name": CIPHER_NAME, "nonce": _b64e(nonce)},
            "tag": _b64e(tag),
            "data": _b64e(ciphertext),
        }
        return json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))

    def _atomic_write(self, text: str) -> None:
        if len(text.encode("utf-8")) > MAX_VAULT_BYTES:
            raise VaultError("加密文件超过 %d 字节上限" % MAX_VAULT_BYTES)
        if os.path.islink(self.path):
            raise VaultError("拒绝写入符号链接指向的文件")
        directory = os.path.dirname(self.path)
        if directory and not os.path.isdir(directory):
            os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".vault-", suffix=".tmp", dir=directory or ".")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                fp.write(text)
            if os.name != "nt":
                os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def change_passphrase(self, new_passphrase: str) -> None:
        """用新口令重新派生密钥并加密保存。"""
        check_passphrase(new_passphrase)
        self._salt = secrets.token_bytes(SALT_BYTES)
        self._master = derive_key(new_passphrase, self._salt, self._iterations)
        self._save()

    def _items(self) -> List[Dict[str, Any]]:
        return self._state.setdefault("items", [])

    def _logs(self) -> List[Dict[str, Any]]:
        return self._state.setdefault("access_log", [])

    def _next_id(self) -> int:
        return max([int(it.get("id", 0) or 0) for it in self._items()], default=0) + 1

    def _find(self, item_id: int) -> Optional[Dict[str, Any]]:
        for item in self._items():
            if int(item.get("id", 0) or 0) == item_id:
                return item
        return None

    def _counts(self) -> Dict[int, int]:
        counts: Dict[int, int] = {}
        for log in self._logs():
            rid = int(log.get("item_id", 0) or 0)
            counts[rid] = counts.get(rid, 0) + 1
        return counts

    def _last_access(self) -> Dict[int, float]:
        last: Dict[int, float] = {}
        for log in self._logs():
            rid = int(log.get("item_id", 0) or 0)
            ts = float(log.get("time", 0) or 0)
            if rid not in last or ts > last[rid]:
                last[rid] = ts
        return last

    def _public(self, item: Dict[str, Any], counts: Dict[int, int],
                last: Dict[int, float]) -> Dict[str, Any]:
        rid = int(item.get("id", 0) or 0)
        return {
            "id": rid,
            "site": item.get("site", ""),
            "account": item.get("account", ""),
            "registered": item.get("registered", ""),
            "tags": list(item.get("tags") or []),
            "note": item.get("note", ""),
            "created_time": float(item.get("created_time", 0) or 0),
            "updated_time": float(item.get("updated_time", 0) or 0),
            "access_count": counts.get(rid, 0),
            "last_access": last.get(rid, 0),
        }

    def add_item(self, site: str, account: str, password: str,
                 registered: str = "", tags: Optional[Sequence[Any]] = None,
                 note: str = "") -> Dict[str, Any]:
        fields = validate_item({"site": site, "account": account, "password": password,
                                "registered": registered, "tags": tags, "note": note})
        if len(self._items()) >= MAX_ITEMS:
            raise VaultError("账号条数超过 %d 上限" % MAX_ITEMS)
        now = time.time()
        item = dict(fields)
        item.update({"id": self._next_id(), "created_time": now, "updated_time": now})
        self._items().append(item)
        self._save()
        return self._public(item, {}, {})

    def list_items(self, query: str = "", tag: Optional[str] = None,
                   order: str = "site") -> List[Dict[str, Any]]:
        """列出账号（不含密码），支持关键词、标签过滤与排序。"""
        counts = self._counts()
        last = self._last_access()
        items = [self._public(it, counts, last) for it in self._items()]
        if tag:
            items = [it for it in items if tag in it["tags"]]
        if query:
            q = str(query).lower()
            def _match(it: Dict[str, Any]) -> bool:
                blob = " ".join([it["site"], it["account"], it["note"]] + it["tags"]).lower()
                return q in blob
            items = [it for it in items if _match(it)]
        orders = {
            "site": lambda it: (it["site"].lower(), it["id"]),
            "id": lambda it: it["id"],
            "usage": lambda it: (-it["access_count"], -it["last_access"], it["id"]),
            "recent": lambda it: (-it["created_time"], it["id"]),
            "last_access": lambda it: (-it["last_access"], it["id"]),
        }
        items.sort(key=orders.get(order, orders["site"]))
        return items

    def get_item(self, item_id: int, reveal: bool = False) -> Dict[str, Any]:
        """读取单条账号完整信息（含密码）；``reveal=True`` 时记录访问日志。"""
        item = self._find(item_id)
        if item is None:
            raise VaultError("未找到账号 #%d" % item_id)
        if reveal:
            self.record_access(item_id)
        counts = self._counts()
        last = self._last_access()
        result = self._public(item, counts, last)
        result["password"] = item.get("password", "")
        return result

    def update_item(self, item_id: int, **fields: Any) -> Dict[str, Any]:
        """按 ID 更新给定字段（仅修改传入键），返回不含密码的公开信息。"""
        unknown = set(fields.keys()) - set(UPDATABLE_FIELDS)
        if unknown:
            raise VaultError("不支持的字段: %s" % ", ".join(sorted(unknown)))
        item = self._find(item_id)
        if item is None:
            raise VaultError("未找到账号 #%d" % item_id)
        merged: Dict[str, Any] = {}
        for key in UPDATABLE_FIELDS:
            merged[key] = fields[key] if key in fields and fields[key] is not None else item.get(key, "")
        validated = validate_item(merged)
        item.update(validated)
        item["updated_time"] = time.time()
        self._save()
        return self._public(item, self._counts(), self._last_access())

    def delete_item(self, item_id: int) -> bool:
        items = self._items()
        remain = [it for it in items if int(it.get("id", 0) or 0) != item_id]
        if len(remain) == len(items):
            return False
        self._state["items"] = remain
        self._state["access_log"] = [log for log in self._logs()
                                     if int(log.get("item_id", 0) or 0) != item_id]
        self._save()
        return True

    def record_access(self, item_id: int, action: str = "reveal") -> Dict[str, Any]:
        """记录一次密码查看事件（写入加密载荷内）。"""
        item = self._find(item_id)
        if item is None:
            raise VaultError("未找到账号 #%d" % item_id)
        logs = self._logs()
        now = time.time()
        if logs:
            now = max(now, float(logs[-1].get("time", 0) or 0) + 1e-6)
        log = {"item_id": item_id, "time": now, "action": action}
        logs.append(log)
        if len(logs) > MAX_ACCESS_LOGS:
            self._state["access_log"] = logs[-MAX_ACCESS_LOGS:]
        self._save()
        return log

    def _enriched_logs(self) -> List[Dict[str, Any]]:
        titles = {int(it.get("id", 0) or 0): str(it.get("site", "")) for it in self._items()}
        accounts = {int(it.get("id", 0) or 0): str(it.get("account", "")) for it in self._items()}
        result: List[Dict[str, Any]] = []
        for log in self._logs():
            rid = int(log.get("item_id", 0) or 0)
            result.append({
                "item_id": rid,
                "site": titles.get(rid, "(已删除)"),
                "account": accounts.get(rid, ""),
                "time": float(log.get("time", 0) or 0),
                "action": str(log.get("action", "reveal")),
            })
        result.sort(key=lambda x: -x["time"])
        return result

    def get_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        limit = max(MIN_LIST_LIMIT, min(MAX_LOG_LIMIT, int(limit)))
        return self._enriched_logs()[:limit]

    def all_tags(self) -> List[Dict[str, Any]]:
        counts: Dict[str, int] = {}
        for item in self._items():
            for tag in (item.get("tags") or []):
                counts[str(tag)] = counts.get(str(tag), 0) + 1
        return [{"tag": name, "count": counts[name]}
                for name in sorted(counts, key=lambda k: (-counts[k], k))]

    def get_stats(self) -> Dict[str, Any]:
        """根据访问日志统计使用频率：总次数、近 7/30 天、排行与每日趋势。"""
        counts = self._counts()
        now = time.time()
        logs = self._enriched_logs()
        week_cut = now - 7 * 86400
        month_cut = now - 30 * 86400
        week = sum(1 for log in logs if log["time"] >= week_cut)
        month = sum(1 for log in logs if log["time"] >= month_cut)
        total = len(logs)
        frequency: List[Dict[str, Any]] = []
        for item in self._items():
            rid = int(item.get("id", 0) or 0)
            count = counts.get(rid, 0)
            frequency.append({
                "item_id": rid,
                "site": item.get("site", ""),
                "account": item.get("account", ""),
                "tags": list(item.get("tags") or []),
                "access_count": count,
                "share": round(count * 100.0 / total, 1) if total else 0.0,
                "last_access": max([log["time"] for log in logs
                                    if log["item_id"] == rid], default=0),
            })
        frequency.sort(key=lambda x: (-x["access_count"], -x["last_access"], x["item_id"]))
        daily: Dict[str, int] = {}
        for day in range(13, -1, -1):
            key = datetime.date.fromtimestamp(now - day * 86400).isoformat()
            daily[key] = 0
        for log in logs:
            key = datetime.date.fromtimestamp(log["time"]).isoformat()
            if key in daily:
                daily[key] += 1
        return {
            "total_items": len(self._items()),
            "total_access": total,
            "last_7_days": week,
            "last_30_days": month,
            "never_accessed": sum(1 for f in frequency if f["access_count"] == 0),
            "most_used": frequency[:20],
            "frequency": frequency,
            "daily": [{"date": k, "count": daily[k]} for k in sorted(daily)],
            "recent_logs": logs[:10],
        }

    def summary(self) -> Dict[str, Any]:
        """解锁后返回保险箱概览。"""
        return {
            "path": self.path,
            "total_items": len(self._items()),
            "total_access": len(self._logs()),
            "created_time": float(self._state.get("created_time", 0) or 0),
            "updated_time": float(self._state.get("updated_time", 0) or 0),
            "tags": self.all_tags(),
        }


class VaultStore:
    """加密保险箱文件访问层。"""

    def __init__(self, path: Optional[str] = None) -> None:
        self.path = path or get_pass_path()

    def exists(self) -> bool:
        return os.path.isfile(self.path)

    def status(self) -> Dict[str, Any]:
        size = 0
        if os.path.isfile(self.path) and not os.path.islink(self.path):
            try:
                size = os.path.getsize(self.path)
            except OSError:
                size = 0
        return {
            "initialized": self.exists(),
            "path": self.path,
            "size": size,
            "max_vault_bytes": MAX_VAULT_BYTES,
            "max_items": MAX_ITEMS,
            "min_passphrase_len": MIN_PASSPHRASE_LEN,
            "kdf_iterations": KDF_ITERATIONS,
        }

    def _read_envelope(self) -> str:
        if os.path.islink(self.path):
            raise VaultError("拒绝读取符号链接指向的文件")
        try:
            size = os.path.getsize(self.path)
        except OSError as exc:
            raise VaultError("无法读取保险箱文件") from exc
        if size > MAX_VAULT_BYTES:
            raise VaultError("保险箱文件超过 %d 字节上限" % MAX_VAULT_BYTES)
        with open(self.path, "r", encoding="utf-8") as fp:
            text = fp.read(MAX_VAULT_BYTES + 1)
        if len(text.encode("utf-8")) > MAX_VAULT_BYTES:
            raise VaultError("保险箱文件超过 %d 字节上限" % MAX_VAULT_BYTES)
        return text

    def init(self, passphrase: str) -> Vault:
        """创建新保险箱；已存在时拒绝覆盖。"""
        if self.exists():
            raise VaultError("保险箱已存在，请使用 chpass 修改口令或直接打开")
        check_passphrase(passphrase)
        salt = secrets.token_bytes(SALT_BYTES)
        master = derive_key(passphrase, salt, KDF_ITERATIONS)
        vault = Vault(self.path, master, salt, KDF_ITERATIONS, _empty_state())
        vault._save()
        return vault

    def open(self, passphrase: str) -> Vault:
        """校验口令并打开保险箱，返回已解锁实例。"""
        if not self.exists():
            raise VaultError("保险箱尚未初始化，请先执行 init 创建")
        try:
            check_passphrase(passphrase)
        except VaultError as exc:
            raise AuthError("口令错误或保险箱数据已被篡改") from exc
        state, salt, iterations = decrypt_payload(self._read_envelope(), passphrase)
        master = derive_key(passphrase, salt, iterations)
        return Vault(self.path, master, salt, iterations, state)


def format_time(ts: float) -> str:
    """把 epoch 时间格式化为本地可读字符串，0 返回空串。"""
    if not ts:
        return ""
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def limits_dict() -> Dict[str, int]:
    """返回供 CLI / Web 展示与夹逼的限额集合。"""
    return {
        "max_vault_bytes": MAX_VAULT_BYTES,
        "max_plaintext_bytes": MAX_PLAINTEXT_BYTES,
        "max_items": MAX_ITEMS,
        "max_access_logs": MAX_ACCESS_LOGS,
        "max_site_bytes": MAX_SITE_BYTES,
        "max_account_bytes": MAX_ACCOUNT_BYTES,
        "max_password_bytes": MAX_PASSWORD_BYTES,
        "max_note_bytes": MAX_NOTE_BYTES,
        "max_tags": MAX_TAGS,
        "max_tag_bytes": MAX_TAG_BYTES,
        "min_passphrase_len": MIN_PASSPHRASE_LEN,
        "max_passphrase_bytes": MAX_PASSPHRASE_BYTES,
        "min_password_len": MIN_PASSWORD_LEN,
        "max_password_len": MAX_PASSWORD_LEN,
        "min_list_limit": MIN_LIST_LIMIT,
        "max_list_limit": MAX_LIST_LIMIT,
        "kdf_iterations": KDF_ITERATIONS,
    }
