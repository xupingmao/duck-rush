# -*- coding: utf-8 -*-
"""通用 CGI 入口：执行 base64 编码的 shell 命令并返回统一响应结构。

接口约定::

    /api/run_shell?command=<base64(command)>

响应结构（``ApiResult``）::

    {"success": true, "code": "200", "data": <stdout 解析后的 JSON>, "message": "ok"}

命令通过 shell 执行，默认超时 30 秒；超时后杀掉整个进程树（含管道子进程），
避免后台残留。仅允许本机访问。
"""

import base64
import json
import logging
import os
import signal
import subprocess
import sys
from typing import Any, Callable, Dict, NamedTuple, Optional

from .cgi_util import ApiResult, parse_query, write_cgi_output

log: logging.Logger = logging.getLogger("duck-command-cgi")

COMMAND_PARAM: str = "command"
DEFAULT_TIMEOUT_SECONDS: int = 30
TIMEOUT_ENV_VAR: str = "DUCK_CGI_TIMEOUT"
ALLOWED_CLIENT_HOSTS = ("127.0.0.1", "::1", "localhost")


class CommandOutcome(NamedTuple):
    """一次命令执行的原始结果。"""

    stdout: bytes
    stderr: bytes
    returncode: int
    timed_out: bool


# 内联执行器：返回 None 表示不接管，继续走 shell；由复用方按需注入。
# 这样通用层不依赖任何业务模块，web-tools 的业务命令可在 CGI 进程内直接执行，
# 省掉一层 shell + Python 解释器冷启动。
InlineRunner = Callable[[str], Optional[CommandOutcome]]
INLINE_RUNNER: Optional[InlineRunner] = None


def run_inline(
    command: str, runner: Optional[InlineRunner] = None
) -> Optional[CommandOutcome]:
    """尝试在进程内执行已知命令；无 runner 或不接管时返回 None。"""
    active = runner if runner is not None else INLINE_RUNNER
    if active is None:
        return None
    outcome: Optional[CommandOutcome] = active(command)
    return outcome


def decode_command(raw: str) -> str:
    """把 URL 参数中的 base64 还原为 UTF-8 命令字符串。"""
    text = str(raw or "").strip()
    if not text:
        raise ValueError("缺少 command 参数")
    normalized = text.replace("-", "+").replace("_", "/")
    padded = normalized + "=" * (-len(normalized) % 4)
    try:
        data = base64.b64decode(padded)
    except Exception as exc:
        raise ValueError("command 不是合法的 base64 编码") from exc
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("command 解码后不是合法的 UTF-8 文本") from exc


def resolve_timeout(env: Dict[str, str]) -> float:
    """超时秒数：环境变量优先，非法值回退默认值。"""
    raw = str(env.get(TIMEOUT_ENV_VAR, "") or "").strip()
    if not raw:
        return float(DEFAULT_TIMEOUT_SECONDS)
    try:
        value = float(raw)
    except ValueError:
        log.warning("环境变量 %s=%r 非法，使用默认超时", TIMEOUT_ENV_VAR, raw)
        return float(DEFAULT_TIMEOUT_SECONDS)
    return value if value > 0 else float(DEFAULT_TIMEOUT_SECONDS)


def kill_process_tree(proc: "subprocess.Popen[Any]") -> None:
    """终止命令进程及其所有子进程（跨平台）。"""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return
    # 用 getattr 兼容 Windows 类型存根（os.killpg / SIGKILL 在 Windows 不存在）
    killpg = getattr(os, "killpg", None)
    getpgid = getattr(os, "getpgid", None)
    if killpg is None or getpgid is None:
        proc.kill()
        return
    try:
        killpg(getpgid(proc.pid), getattr(signal, "SIGKILL", signal.SIGTERM))
    except (ProcessLookupError, PermissionError):
        proc.kill()


def run_command(
    command: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    cwd: Optional[str] = None,
    inline_runner: Optional[InlineRunner] = None,
) -> CommandOutcome:
    """执行命令；命中内联执行器时在进程内跑，否则通过 shell 执行。

    shell 仍保留 ``shell=True``（管道/重定向等由 shell 解释），只有被注入的
    内联执行器明确接管的命令才绕过 shell。超时后杀死进程树并返回标记。
    """
    inline = run_inline(command, inline_runner)
    if inline is not None:
        return inline

    kwargs: Dict[str, Any] = {
        "shell": True,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "cwd": cwd or os.getcwd(),
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen(command, **kwargs)
    except OSError as exc:
        return CommandOutcome(b"", str(exc).encode("utf-8"), 127, False)

    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return CommandOutcome(stdout, stderr, proc.returncode, False)
    except subprocess.TimeoutExpired:
        kill_process_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            stdout, stderr = b"", b""
        return CommandOutcome(stdout, stderr, proc.returncode, True)


def parse_stdout(stdout: bytes) -> Any:
    """把 stdout 解析为 JSON；不是合法 JSON 时保留原始文本。"""
    text = stdout.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return text


def build_api_result(outcome: CommandOutcome) -> ApiResult:
    """把命令执行结果转换为统一的 CGI 响应结构。"""
    if outcome.timed_out:
        return ApiResult.error("命令执行超时，已终止", code="504")
    if outcome.returncode != 0:
        detail = outcome.stderr.decode("utf-8", errors="replace").strip()
        if not detail:
            detail = "命令执行失败（退出码 %d）" % outcome.returncode
        return ApiResult.error(detail, code=str(outcome.returncode))
    return ApiResult.ok(data=parse_stdout(outcome.stdout))


def execute_command_request(
    env: Dict[str, str], inline_runner: Optional[InlineRunner] = None
) -> ApiResult:
    """纯逻辑：从环境变量还原命令并执行，返回统一结果（无 IO）。

    供 CGI 入口与 WSGI app 共用，避免两处重复校验/执行逻辑。
    """
    query = parse_query(str(env.get("QUERY_STRING", "") or ""))
    host = str(env.get("REMOTE_ADDR", "") or "")

    if host not in ALLOWED_CLIENT_HOSTS:
        return ApiResult.error("仅允许本机访问", code="403")
    try:
        command = decode_command(query.get(COMMAND_PARAM, ""))
    except ValueError as exc:
        return ApiResult.error(str(exc), code="400")
    outcome = run_command(command, resolve_timeout(env), inline_runner=inline_runner)
    return build_api_result(outcome)


def run_command_cgi(
    env: Optional[Dict[str, str]] = None,
    inline_runner: Optional[InlineRunner] = None,
) -> int:
    """CGI 主流程：还原请求 -> 执行命令 -> 输出统一结构。"""
    environ: Dict[str, str] = dict(os.environ if env is None else env)
    result = execute_command_request(environ, inline_runner=inline_runner)
    body = json.dumps(result.to_dict(), ensure_ascii=False).encode("utf-8")
    write_cgi_output(200, {"Content-Type": "application/json; charset=utf-8"}, body)
    return 0


if __name__ == "__main__":
    sys.exit(run_command_cgi())
