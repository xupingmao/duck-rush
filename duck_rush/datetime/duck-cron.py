#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""duck-cron —— 定时任务（cronjob）统一管理工具：自定义调度 + 后台守护进程，支持 CLI 与 Web。

用法:
  duck-cron add <schedule> <command> [--name 名称] [--cwd 目录] [--timeout 秒] [--disabled]
  duck-cron list [--json]                         列出全部任务
  duck-cron show <id> [--json]                    查看任务详情
  duck-cron edit <id> [--schedule S] [--command C] [--name N] [--cwd DIR]
                      [--timeout SEC] [--enable | --disable]
  duck-cron enable <id> / disable <id>            启用 / 停用任务
  duck-cron remove <id> [<id> ...]                删除任务
  duck-cron clear                                 清空全部任务
  duck-cron run <id> [--json] [--quiet]           立即执行一次（同步等待结果）
  duck-cron runs [job_id] [-n N] [--json]         查看执行记录
  duck-cron run-show <run_id> [--json]            查看某次执行的完整输出
  duck-cron next <schedule> [-n N]                预览调度表达式的接下来 N 次执行时间
  duck-cron import-crontab [-f 文件] [--dry-run]  导入系统 crontab 或指定文件中的任务
  duck-cron start | stop | status                 后台调度守护进程 启动 / 停止 / 状态
  duck-cron daemon [--once]                       前台运行调度循环（内部命令）
  duck-cron web [--port PORT] [--no-browser]      打开 Web 交互页面（复用 duck-server）

调度表达式:
  5 段 cron:  分 时 日 月 周，支持 * , - / 与月/周英文缩写
              例: "*/5 * * * *"（每5分钟） "0 3 * * *"（每天3点） "0 9 * * 1"（每周一9点）
  宏:         @hourly @daily @weekly @monthly @yearly
  间隔:       @every 30s / @every 5m / @every 2h / @every 1d

说明:
  - 任务与状态保存在 ~/.duck-rush/data/duck-cron/jobs.json，执行记录在 runs.jsonl，
    可用环境变量 DUCK_CRON_FILE 覆盖任务文件路径。
  - 任务由 duck-cron start 拉起的后台守护进程按时调度执行，未启动守护进程时任务不会自动触发
    （仍可用 duck-cron run 手动执行）。
  - 命令通过系统 shell 执行（Windows 为 cmd.exe，Linux/macOS 为 /bin/sh），
    未指定 --cwd 时以用户主目录为工作目录；超时后进程会被终止。
  - Web 页面与 CLI / 守护进程共用同一份数据。

示例:
  duck-cron add "*/10 * * * *" "echo hello >> hello.log" --name 打招呼
  duck-cron add "@every 1h" "python backup.py" --cwd D:/work --timeout 600
  duck-cron start
  duck-cron list
  duck-cron run 1
  duck-cron runs 1 -n 5
  duck-cron import-crontab
  duck-cron web
"""

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

from duck_utils.os_util import is_windows
from duck_utils.server import server_launcher
from duck_utils.server.cron_util import (
    CronError,
    CronStore,
    daemon_loop,
    daemon_pid,
    daemon_running,
    describe_schedule,
    format_timestamp,
    import_crontab_entries,
    next_run_at,
    parse_crontab_text,
    run_job_now,
    start_daemon,
    stop_daemon,
)
from duck_utils.server.duck_server import resolve_port

_TOOL_DIR = os.path.dirname(os.path.abspath(__file__))
_WEB_TOOLS_DIR = os.path.join(os.path.dirname(_TOOL_DIR), "web-tools")
_SERVER_SCRIPT = os.path.join(_WEB_TOOLS_DIR, "duck-server.py")


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _error(message: str) -> int:
    print("错误: " + message, file=sys.stderr)
    return 1


def _short(text: str, limit: int) -> str:
    single = " ".join(str(text or "").split())
    if len(single) <= limit:
        return single
    return single[: limit - 1] + "…"


def _format_duration(seconds: float) -> str:
    value = float(seconds or 0)
    if value < 60:
        return "%.2fs" % value
    minutes = int(value // 60)
    rest = value - minutes * 60
    if minutes < 60:
        return "%dm%.1fs" % (minutes, rest)
    hours = minutes // 60
    return "%dh%dm" % (hours, minutes % 60)


def _status_label(status: str) -> str:
    mapping = {
        "never": "未运行",
        "success": "成功",
        "failed": "失败",
        "timeout": "超时",
        "error": "错误",
    }
    return mapping.get(status, status or "-")


def _print_job_detail(job: Any) -> None:
    print("#%d %s" % (job.id, job.name))
    print("  调度: %s（%s）" % (job.schedule, describe_schedule(job.schedule)))
    print("  命令: %s" % job.command)
    print("  工作目录: %s" % (job.cwd or "（用户主目录）"))
    print("  超时: %gs" % job.timeout)
    print("  状态: %s%s" % ("启用" if job.enabled else "停用", "（运行中）" if job.running else ""))
    print("  下次执行: %s" % format_timestamp(job.next_run_at))
    print("  上次执行: %s  %s%s  耗时 %s" % (
        format_timestamp(job.last_run_at),
        _status_label(job.last_status),
        (" 退出码=%s" % job.last_exit_code) if job.last_exit_code is not None else "",
        _format_duration(job.last_duration) if job.last_run_at else "-",
    ))
    print("  累计执行: %d 次，失败 %d 次" % (job.run_count, job.fail_count))


# ---------------------------------------------------------------------------
# 子命令实现
# ---------------------------------------------------------------------------
def cmd_add(args: argparse.Namespace) -> int:
    store = CronStore()
    job = store.add_job(
        schedule=args.schedule,
        command=args.command,
        name=args.name or "",
        cwd=args.cwd or "",
        timeout=args.timeout,
        enabled=not args.disabled,
    )
    if args.json:
        _print_json(job.to_dict())
    else:
        print("已添加任务 #%d: %s" % (job.id, job.name))
        print("  调度: %s（%s）" % (job.schedule, describe_schedule(job.schedule)))
        print("  命令: %s" % job.command)
        if job.enabled:
            print("  下次执行: %s" % format_timestamp(job.next_run_at))
        else:
            print("  当前为停用状态")
        if not daemon_running():
            print("提示: 调度守护进程未运行，执行 `duck-cron start` 后任务才会自动触发")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    store = CronStore()
    jobs = store.list_jobs()
    running = daemon_running()
    if args.json:
        _print_json({
            "jobs": [job.to_dict() for job in jobs],
            "stats": store.stats(),
            "daemon_running": running,
            "daemon_pid": daemon_pid(),
        })
        return 0
    if not jobs:
        print("（暂无定时任务，使用 duck-cron add 添加）")
    else:
        print("%-4s %-16s %-18s %-3s %-19s %-8s %s" % (
            "ID", "名称", "调度", "启用", "下次执行", "上次", "命令"))
        print("-" * 108)
        for job in jobs:
            print("%-4s %-16s %-18s %-3s %-19s %-8s %s" % (
                "#%d" % job.id,
                _short(job.name, 14),
                _short(job.schedule, 16),
                "是" if job.enabled else "否",
                format_timestamp(job.next_run_at) if job.enabled else "-",
                _status_label(job.last_status),
                _short(job.command, 28),
            ))
        print("-" * 108)
    stats = store.stats()
    print("共 %d 个任务（启用 %d，停用 %d，运行中 %d）" % (
        stats["total"], stats["enabled"], stats["disabled"], stats["running"]))
    print("调度守护进程: %s" % (("运行中 (pid=%s)" % daemon_pid()) if running else "未运行"))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    job = CronStore().get_job(args.id)
    if args.json:
        _print_json(job.to_dict())
    else:
        _print_job_detail(job)
    return 0


def cmd_edit(args: argparse.Namespace) -> int:
    if args.enable and args.disable:
        return _error("--enable 与 --disable 不能同时使用")
    enabled: Optional[bool] = None
    if args.enable:
        enabled = True
    elif args.disable:
        enabled = False
    store = CronStore()
    job = store.update_job(
        args.id,
        name=args.name,
        schedule=args.schedule,
        command=args.command,
        cwd=args.cwd,
        timeout=args.timeout,
        enabled=enabled,
    )
    if args.json:
        _print_json(job.to_dict())
    else:
        print("已更新任务 #%d" % job.id)
        _print_job_detail(job)
    return 0


def _cmd_set_enabled(args: argparse.Namespace, enabled: bool) -> int:
    job = CronStore().update_job(args.id, enabled=enabled)
    if args.json:
        _print_json(job.to_dict())
    else:
        print("%s任务 #%d" % ("已启用" if enabled else "已停用", job.id))
        if enabled:
            print("下次执行: %s" % format_timestamp(job.next_run_at))
    return 0


def cmd_enable(args: argparse.Namespace) -> int:
    return _cmd_set_enabled(args, True)


def cmd_disable(args: argparse.Namespace) -> int:
    return _cmd_set_enabled(args, False)


def cmd_remove(args: argparse.Namespace) -> int:
    store = CronStore()
    deleted = sum(1 for job_id in args.ids if store.remove_job(job_id))
    if args.json:
        _print_json({"deleted": deleted})
    else:
        print("已删除 %d 个任务" % deleted)
    return 0


def cmd_clear(args: argparse.Namespace) -> int:
    deleted = CronStore().clear_jobs()
    if args.json:
        _print_json({"deleted": deleted})
    else:
        print("已清空 %d 个任务" % deleted)
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    store = CronStore()
    record = run_job_now(store, args.id)
    if args.json:
        _print_json(record)
    else:
        if not args.quiet:
            print("任务 #%d %s 执行%s" % (
                int(record["job_id"]), record["job_name"],
                _status_label(str(record["status"]))))
            print("状态: %s%s  耗时: %s  触发: %s" % (
                record["status"],
                ("  退出码: %s" % record["exit_code"]) if record["exit_code"] is not None else "",
                _format_duration(float(record["duration"])),
                record["trigger"],
            ))
            stdout = str(record.get("stdout") or "")
            stderr = str(record.get("stderr") or "")
            if stdout:
                print("--- stdout ---")
                sys.stdout.write(stdout)
                if not stdout.endswith("\n"):
                    sys.stdout.write("\n")
            if stderr:
                print("--- stderr ---")
                sys.stdout.write(stderr)
                if not stderr.endswith("\n"):
                    sys.stdout.write("\n")
        else:
            print("%s" % record["status"])
    return 0 if record["status"] == "success" else 1


def cmd_runs(args: argparse.Namespace) -> int:
    records = CronStore().list_runs(limit=args.limit, job_id=args.job_id)
    if args.json:
        _print_json({"runs": records})
        return 0
    if not records:
        print("（暂无执行记录）")
        return 0
    print("%-5s %-19s %-16s %-6s %-8s %-5s %-8s %s" % (
        "RUN", "开始时间", "任务", "触发", "状态", "退出", "耗时", "命令"))
    print("-" * 112)
    for record in records:
        exit_code = record.get("exit_code")
        print("%-5s %-19s %-16s %-6s %-8s %-5s %-8s %s" % (
            "#%s" % record.get("id"),
            format_timestamp(float(record.get("started_at", 0) or 0)),
            _short(str(record.get("job_name", "")), 14),
            str(record.get("trigger", "")),
            _status_label(str(record.get("status", ""))),
            "-" if exit_code is None else str(exit_code),
            _format_duration(float(record.get("duration", 0) or 0)),
            _short(str(record.get("command", "")), 30),
        ))
    print("-" * 112)
    print("共 %d 条记录" % len(records))
    return 0


def cmd_run_show(args: argparse.Namespace) -> int:
    record = CronStore().get_run(args.run_id)
    if record is None:
        return _error("执行记录不存在: #%s" % args.run_id)
    if args.json:
        _print_json(record)
        return 0
    print("执行 #%s  任务 #%s %s" % (record.get("id"), record.get("job_id"), record.get("job_name")))
    print("命令: %s" % record.get("command"))
    print("触发: %s  状态: %s  退出码: %s  耗时: %s" % (
        record.get("trigger"),
        record.get("status"),
        record.get("exit_code"),
        _format_duration(float(record.get("duration", 0) or 0)),
    ))
    print("开始: %s  结束: %s" % (
        format_timestamp(float(record.get("started_at", 0) or 0)),
        format_timestamp(float(record.get("finished_at", 0) or 0)),
    ))
    stdout = str(record.get("stdout") or "")
    stderr = str(record.get("stderr") or "")
    print("--- stdout ---")
    sys.stdout.write(stdout + ("" if stdout.endswith("\n") or not stdout else "\n"))
    print("--- stderr ---")
    sys.stdout.write(stderr + ("" if stderr.endswith("\n") or not stderr else "\n"))
    return 0


def cmd_next(args: argparse.Namespace) -> int:
    schedule = " ".join(args.schedule) if isinstance(args.schedule, list) else str(args.schedule)
    times: List[float] = []
    cursor = time.time()
    for _ in range(args.count):
        cursor = next_run_at(schedule, cursor)
        times.append(cursor)
    if args.json:
        _print_json({
            "schedule": schedule,
            "text": describe_schedule(schedule),
            "times": times,
        })
    else:
        print("调度: %s（%s）" % (schedule, describe_schedule(schedule)))
        for ts in times:
            print("  " + format_timestamp(ts))
    return 0


def _read_crontab_text(path: Optional[str]) -> str:
    if path:
        with open(os.path.expanduser(path), "r", encoding="utf-8", errors="replace") as fp:
            return fp.read()
    if is_windows():
        raise CronError("Windows 不支持 crontab 命令，请用 -f 指定 crontab 文本文件")
    try:
        proc = subprocess.run(
            ["crontab", "-l"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=10, check=False,
        )
    except OSError as exc:
        raise CronError("无法执行 crontab -l: %s" % exc)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        if "no crontab" in err.lower():
            return ""
        raise CronError("读取 crontab 失败: %s" % (err or "未知错误"))
    return proc.stdout.decode("utf-8", errors="replace")


def cmd_import_crontab(args: argparse.Namespace) -> int:
    text = _read_crontab_text(args.file)
    entries = parse_crontab_text(text)
    if args.dry_run:
        if args.json:
            _print_json({"entries": [{"schedule": s, "command": c} for s, c in entries]})
        elif not entries:
            print("（没有可导入的 crontab 条目）")
        else:
            for idx, (schedule, command) in enumerate(entries, start=1):
                print("%d. [%s] %s" % (idx, schedule, command))
        return 0
    store = CronStore()
    added, skipped = import_crontab_entries(store, entries, default_cwd=args.cwd or "", timeout=args.timeout)
    if args.json:
        _print_json({"parsed": len(entries), "added": added, "skipped": skipped})
    else:
        print("解析 crontab 条目 %d 条：新增 %d 个任务，跳过重复 %d 条" % (len(entries), added, skipped))
        if added and not daemon_running():
            print("提示: 调度守护进程未运行，执行 `duck-cron start` 后新任务才会自动触发")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    store = CronStore()
    running = daemon_running()
    pid = daemon_pid()
    payload: Dict[str, Any] = {
        "daemon_running": running,
        "daemon_pid": pid,
        "stats": store.stats(),
        "store_path": store.path,
        "runs_path": store.runs_path,
    }
    if args.json:
        _print_json(payload)
        return 0
    stats = payload["stats"]
    print("调度守护进程: %s" % (("运行中 (pid=%s)" % pid) if running else "未运行"))
    print("任务统计: 共 %d 个（启用 %d，停用 %d，运行中 %d，上次失败 %d）" % (
        stats["total"], stats["enabled"], stats["disabled"], stats["running"], stats["failed"]))
    print("任务文件: %s" % store.path)
    print("执行记录: %s" % store.runs_path)
    return 0


def cmd_daemon(args: argparse.Namespace) -> int:
    return daemon_loop(once=args.once, poll_interval=args.poll)


def cmd_start(args: argparse.Namespace) -> int:
    try:
        started = start_daemon()
    except CronError as exc:
        return _error(str(exc))
    time.sleep(0.15)
    running = daemon_running()
    pid = daemon_pid()
    if args.json:
        _print_json({"started": started, "daemon_running": running, "daemon_pid": pid})
        return 0 if running else 1
    if not started:
        print("调度守护进程已在运行 (pid=%s)" % pid)
        return 0
    if running:
        print("已启动调度守护进程 (pid=%s)" % pid)
        return 0
    print("守护进程未能启动，请查看日志: %s" % CronStore().log_path, file=sys.stderr)
    return 1


def cmd_stop(args: argparse.Namespace) -> int:
    stopped = stop_daemon(verbose=not args.json)
    if args.json:
        _print_json({"stopped": stopped, "daemon_running": daemon_running()})
    elif not stopped:
        print("调度守护进程未运行")
    return 0


def _open_browser(url: str) -> bool:
    """跨平台打开浏览器。"""
    system = sys.platform
    try:
        if system == "win32":
            os.startfile(url)  # type: ignore[attr-defined]
        elif system == "darwin":
            subprocess.run(["open", url], check=True)
        else:
            subprocess.run(["xdg-open", url], check=True)
        print("已打开浏览器: " + url)
        return True
    except (subprocess.CalledProcessError, OSError) as exc:
        print("打开浏览器失败: %s，请手动访问 %s" % (exc, url), file=sys.stderr)
        return False


def cmd_web(args: argparse.Namespace) -> int:
    """复用 duck-server 打开定时任务页面。"""
    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/cron.html" % port
    process: Optional[Any] = None
    if not server_launcher.is_port_in_use(port):
        process = server_launcher.start_server(port, _SERVER_SCRIPT, cwd=_WEB_TOOLS_DIR)
        if process is None and not server_launcher.is_port_in_use(port):
            return 1
    else:
        print("复用已运行的服务 (端口 %d)" % port)
    if not args.no_browser:
        if not _open_browser(url):
            if process is not None:
                server_launcher.stop_server(process)
            return 1
    print("Web 交互页面: " + url)
    if process is None:
        return 0
    print("按 Ctrl+C 停止服务")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n正在停止服务...")
        server_launcher.stop_server(process)
        print("服务已停止")
    return 0


# ---------------------------------------------------------------------------
# 参数解析
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="duck-cron",
        description="定时任务（cronjob）统一管理工具，支持 CLI 与 Web",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    # 注意: dest 不能叫 command，否则会被子命令里的 positional/--command 覆盖
    sub = parser.add_subparsers(dest="subcommand")

    p_add = sub.add_parser("add", help="新增定时任务")
    p_add.add_argument("schedule", help="调度表达式，如 '*/5 * * * *' 或 '@every 10m'")
    p_add.add_argument("command", help="要执行的命令（shell 语法，含空格请加引号）")
    p_add.add_argument("-n", "--name", default="", help="任务名称（默认取命令前 40 字）")
    p_add.add_argument("--cwd", default="", help="工作目录（默认用户主目录）")
    p_add.add_argument("--timeout", type=float, default=None, help="超时秒数（默认 300）")
    p_add.add_argument("--disabled", action="store_true", help="创建后先停用")
    p_add.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_add.set_defaults(func=cmd_add)

    p_list = sub.add_parser("list", aliases=["ls"], help="列出全部任务")
    p_list.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_list.set_defaults(func=cmd_list)

    p_show = sub.add_parser("show", help="查看任务详情")
    p_show.add_argument("id", type=int, help="任务 ID")
    p_show.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_show.set_defaults(func=cmd_show)

    p_edit = sub.add_parser("edit", help="修改任务")
    p_edit.add_argument("id", type=int, help="任务 ID")
    p_edit.add_argument("--schedule", default=None, help="新的调度表达式")
    p_edit.add_argument("--command", default=None, help="新的命令")
    p_edit.add_argument("-n", "--name", default=None, help="新的任务名称")
    p_edit.add_argument("--cwd", default=None, help="新的工作目录（传空串清空）")
    p_edit.add_argument("--timeout", type=float, default=None, help="新的超时秒数")
    p_edit.add_argument("--enable", action="store_true", help="同时启用任务")
    p_edit.add_argument("--disable", action="store_true", help="同时停用任务")
    p_edit.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_edit.set_defaults(func=cmd_edit)

    p_enable = sub.add_parser("enable", help="启用任务")
    p_enable.add_argument("id", type=int, help="任务 ID")
    p_enable.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_enable.set_defaults(func=cmd_enable)

    p_disable = sub.add_parser("disable", help="停用任务")
    p_disable.add_argument("id", type=int, help="任务 ID")
    p_disable.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_disable.set_defaults(func=cmd_disable)

    p_rm = sub.add_parser("remove", aliases=["rm"], help="删除任务")
    p_rm.add_argument("ids", type=int, nargs="+", help="任务 ID，可多个")
    p_rm.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_rm.set_defaults(func=cmd_remove)

    p_clear = sub.add_parser("clear", help="清空全部任务")
    p_clear.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_clear.set_defaults(func=cmd_clear)

    p_run = sub.add_parser("run", help="立即执行一次任务（同步等待结果）")
    p_run.add_argument("id", type=int, help="任务 ID")
    p_run.add_argument("--quiet", action="store_true", help="只输出最终状态")
    p_run.add_argument("--json", action="store_true", help="以 JSON 输出执行记录")
    p_run.set_defaults(func=cmd_run)

    p_runs = sub.add_parser("runs", help="查看执行记录")
    p_runs.add_argument("job_id", type=int, nargs="?", default=None, help="只看某个任务")
    p_runs.add_argument("-n", "--limit", type=int, default=20, help="显示条数（默认 20）")
    p_runs.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_runs.set_defaults(func=cmd_runs)

    p_run_show = sub.add_parser("run-show", help="查看某次执行的完整输出")
    p_run_show.add_argument("run_id", type=int, help="执行记录 ID（见 runs 输出）")
    p_run_show.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_run_show.set_defaults(func=cmd_run_show)

    p_next = sub.add_parser("next", help="预览调度表达式接下来几次执行时间")
    p_next.add_argument("schedule", nargs="+", help="调度表达式，如 '*/5 * * * *'")
    p_next.add_argument("-n", "--count", type=int, default=5, help="预览次数（默认 5）")
    p_next.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_next.set_defaults(func=cmd_next)

    p_import = sub.add_parser("import-crontab", help="导入系统 crontab 或文件中的任务")
    p_import.add_argument("-f", "--file", default=None, help="crontab 文件路径（默认执行 crontab -l）")
    p_import.add_argument("--cwd", default="", help="导入任务的工作目录")
    p_import.add_argument("--timeout", type=float, default=None, help="导入任务的超时秒数")
    p_import.add_argument("--dry-run", action="store_true", help="只解析打印，不写入")
    p_import.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_import.set_defaults(func=cmd_import_crontab)

    p_status = sub.add_parser("status", help="查看守护进程与任务统计")
    p_status.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_status.set_defaults(func=cmd_status)

    p_daemon = sub.add_parser("daemon", help="前台运行调度循环（内部命令）")
    p_daemon.add_argument("--once", action="store_true", help="只检查并执行一次到期任务后退出")
    p_daemon.add_argument("--poll", type=float, default=0.5, help="轮询间隔秒数（默认 0.5）")
    p_daemon.set_defaults(func=cmd_daemon)

    p_start = sub.add_parser("start", help="后台启动调度守护进程")
    p_start.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_start.set_defaults(func=cmd_start)

    p_stop = sub.add_parser("stop", help="停止调度守护进程")
    p_stop.add_argument("--json", action="store_true", help="以 JSON 输出")
    p_stop.set_defaults(func=cmd_stop)

    p_web = sub.add_parser("web", help="打开 Web 交互页面（复用 duck-server）")
    p_web.add_argument("--port", type=int, default=None, help="服务端口（默认 8000 或 DUCK_SERVER_PORT）")
    p_web.add_argument("--no-browser", action="store_true", help="只启动服务，不打开浏览器")
    p_web.set_defaults(func=cmd_web)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "subcommand", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args))
    except CronError as exc:
        return _error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
