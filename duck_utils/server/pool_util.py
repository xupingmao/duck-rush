# -*- coding: utf-8 -*-
"""WSGI worker 池的查看与管理业务层（CLI 与 Web 共用）。

池对象驻留在 HTTP 服务主进程中，因此管理请求不能直接交给 worker 池执行，
而是由 :mod:`duck_utils.server.webserver_util` 的进程内路由在主线程处理：

- ``GET  /api/pool``：返回池配置、请求指标与各 worker 槽的详细信息；
- ``POST /api/pool``：JSON ``{"action": "...", ...}`` 执行管理操作：
  - ``restart``（可选 ``slot``，不传则全部重启）；
  - ``reap_idle``（可选 ``force: true`` 忽略空闲时长强制回收非忙碌 worker）；
  - ``clear_cache``（可选 ``slot``、``path``）；
  - ``resize``（``workers``，1..16）；
  - ``configure``（可选 ``idle_seconds``、``max_entries``、``timeout``、``auto_scale``）。

仅允许本机访问；响应结构统一为 ``{success, code, data, message}``。
"""

import json
import logging
import os
from typing import Any, Dict, Optional, Tuple

from .cgi_util import ApiResult
from .webserver_util import (
    POOL_DISABLED_ENV_VAR,
    SCRIPT_IDLE_ENV_VAR,
    SCRIPT_MAX_ENV_VAR,
    get_worker_pool,
)

log: logging.Logger = logging.getLogger("duck-pool")

ALLOWED_CLIENT_HOSTS: Tuple[str, ...] = (
    "127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1",
)
API_PATH: str = "/api/pool"
MAX_BODY_BYTES: int = 1024 * 1024


class PoolError(ValueError):
    """池管理请求参数或状态错误。"""


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def pool_disabled() -> bool:
    """环境变量是否禁用了 worker 池。"""
    return os.environ.get(POOL_DISABLED_ENV_VAR, "").strip() in ("0", "false", "no")


def status_payload(pool: Optional[Any] = None) -> Dict[str, Any]:
    """构造状态快照；池未启用时返回带说明的降级数据。"""
    target = get_worker_pool() if pool is None else pool
    env_config = {
        "pool_disabled": pool_disabled(),
        "idle_seconds": _env_float(SCRIPT_IDLE_ENV_VAR, 300.0),
        "max_entries": _env_int(SCRIPT_MAX_ENV_VAR, 32),
    }
    if target is None:
        return {
            "available": False,
            "message": "worker 池未启用（DUCK_CGI_POOL=0）或尚未初始化",
            "config": env_config,
            "stats": None,
        }
    return {
        "available": True,
        "message": "ok",
        "config": env_config,
        "stats": target.stats(),
    }


def _optional_int(value: Any, name: str, minimum: int = 0) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise PoolError("%s 必须是整数" % name) from exc
    if result < minimum:
        raise PoolError("%s 不能小于 %d" % (name, minimum))
    return result


def _optional_float(value: Any, name: str) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise PoolError("%s 必须是数字" % name) from exc


def _to_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return default


def manage(action: str, params: Optional[Dict[str, Any]] = None,
           pool: Optional[Any] = None) -> Dict[str, Any]:
    """执行一项管理操作，返回结果字典。"""
    target = get_worker_pool() if pool is None else pool
    if target is None:
        raise PoolError("worker 池未启用或尚未初始化")
    data: Dict[str, Any] = dict(params or {})
    action = str(action or "").strip().lower()

    if action == "status":
        return status_payload(target)

    if action == "restart":
        raw_slot = data.get("slot")
        index = None if raw_slot in (None, "", "all") else _optional_int(raw_slot, "slot", 0)
        try:
            restarted = target.restart_worker(index)
        except IndexError as exc:
            raise PoolError(str(exc)) from exc
        return {"restarted": restarted}

    if action == "reap_idle":
        reaped = target.reap_idle(force=_to_bool(data.get("force")))
        return {"reaped": reaped}

    if action == "clear_cache":
        raw_slot = data.get("slot")
        index = None if raw_slot in (None, "", "all") else _optional_int(raw_slot, "slot", 0)
        path = data.get("path") or None
        try:
            return target.clear_cache(index=index, path=path)
        except IndexError as exc:
            raise PoolError(str(exc)) from exc

    if action == "resize":
        workers = _optional_int(data.get("workers"), "workers", 1)
        if workers is None:
            raise PoolError("缺少 workers 参数")
        return {"workers": target.resize(workers)}

    if action == "configure":
        idle = _optional_float(data.get("idle_seconds"), "idle_seconds")
        entries = _optional_int(data.get("max_entries"), "max_entries", 1)
        timeout = _optional_float(data.get("timeout"), "timeout")
        raw_auto_scale = data.get("auto_scale")
        auto_scale = None if raw_auto_scale is None else _to_bool(raw_auto_scale)
        if idle is None and entries is None and timeout is None and auto_scale is None:
            raise PoolError("至少需要指定 idle_seconds / max_entries / timeout / auto_scale 之一")
        try:
            return target.configure(
                idle_seconds=idle, max_entries=entries, timeout=timeout,
                auto_scale=auto_scale,
            )
        except ValueError as exc:
            raise PoolError(str(exc)) from exc

    raise PoolError("未知操作: %s" % action)


def _envelope(data: Any = None, success: bool = True,
              code: str = "200", message: str = "ok") -> Dict[str, Any]:
    return ApiResult(success=success, code=code, data=data, message=message).to_dict()


def handle_request(
    handler: Any,
    method: str,
    query: Dict[str, str],
    body: bytes,
) -> Tuple[int, Dict[str, Any]]:
    """进程内 HTTP 路由回调：返回 ``(HTTP 状态码, 响应体 dict)``。"""
    address = getattr(handler, "client_address", None)
    host = str(address[0]) if address else ""
    if host not in ALLOWED_CLIENT_HOSTS:
        return 403, _envelope(success=False, code="403", message="仅允许本机访问")

    method = str(method or "GET").upper()
    if method == "GET":
        try:
            return 200, _envelope(status_payload())
        except Exception as exc:
            log.exception("读取 worker 池状态失败")
            return 500, _envelope(success=False, code="500", message=str(exc))

    if method != "POST":
        return 405, _envelope(success=False, code="405", message="不支持的方法: %s" % method)

    if len(body) > MAX_BODY_BYTES:
        return 413, _envelope(success=False, code="413", message="请求体过大")
    try:
        payload = json.loads(body.decode("utf-8")) if body else {}
    except (UnicodeDecodeError, ValueError) as exc:
        return 400, _envelope(success=False, code="400", message="请求体不是合法 JSON: %s" % exc)
    if not isinstance(payload, dict):
        return 400, _envelope(success=False, code="400", message="请求体必须是 JSON 对象")

    try:
        result = manage(
            str(payload.get("action") or query.get("action") or ""),
            {key: value for key, value in payload.items() if key != "action"},
        )
    except PoolError as exc:
        return 400, _envelope(success=False, code="400", message=str(exc))
    except Exception as exc:
        log.exception("管理 worker 池失败")
        return 500, _envelope(success=False, code="500", message=str(exc))
    return 200, _envelope(result)
