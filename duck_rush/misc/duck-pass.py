# -*- coding: utf-8 -*-
"""duck-pass —— 加密账号密码保险箱 CLI（与 Web 界面共用 duck_utils.server.pass_util）。

数据以 PBKDF2-HMAC-SHA256 + HMAC-SHA256 CTR/EtM 加密保存在
``~/.duck-rush/data/duck-pass/vault.enc``，打开必须输入口令；
查看密码（get/show）会记录访问日志，stats/logs 基于日志统计使用频率。

用法:
  duck-pass init                                  初始化保险箱（设置口令）
  duck-pass status                                查看保险箱状态（无需口令）
  duck-pass add <网站> <账号> -P <密码>           录入账号密码
  duck-pass add GitHub alice --generate -t 开发    自动生成强密码并添加标签
  duck-pass list [-q 关键词] [-t 标签] [--sort usage] [--json]
  duck-pass get <id|关键词> [--no-log]            查看密码并记访问日志（默认记录）
  duck-pass edit <id> [--site ...] [--password ...] [--registered ...]
  duck-pass delete <id>                           删除账号及其访问日志
  duck-pass stats [--json]                        查看访问频率统计
  duck-pass logs [--limit 30] [--json]            查看最近访问日志
  duck-pass chpass                                修改保险箱口令
  duck-pass generate [--length 20]                生成随机强密码
  duck-pass web [--port 8000] [--no-browser]      打开 Web 界面

口令来源优先级: -p/--pass > 环境变量 DUCK_PASS_PHRASE > 交互输入（不回显）。
-h/--help 必须无副作用（不读写文件、不启动服务），在 main 最开头直接退出。
"""
import argparse
import getpass
import json
import os
import platform
import subprocess
import sys
from typing import Any, List, Optional, Sequence

PASS_ENV: str = "DUCK_PASS_PHRASE"
_server_process: Optional[subprocess.Popen[Any]] = None


def _core() -> Any:
    """按需加载共享核心（避免 -h/--help 依赖安装态）。"""
    from duck_utils.server import pass_util
    return pass_util


def _tool_dir() -> str:
    """返回 web-tools 目录（页面与 WSGI 脚本所在目录）。"""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web-tools")


def _open_browser(url: str) -> bool:
    """跨平台打开浏览器。"""
    system = platform.system()
    try:
        if system == "Windows":
            subprocess.run(["start", "", url], shell=True, check=True)
        elif system == "Darwin":
            subprocess.run(["open", url], check=True)
        elif system == "Linux":
            subprocess.run(["xdg-open", url], check=True)
        else:
            print("错误: 不支持的操作系统 %s" % system, file=sys.stderr)
            return False
    except (OSError, subprocess.CalledProcessError) as exc:
        print("无法打开浏览器: %s" % exc, file=sys.stderr)
        return False
    return True


def _read_passphrase(args: argparse.Namespace, label: str = "口令") -> str:
    given = getattr(args, "passphrase", None) or os.environ.get(PASS_ENV, "")
    if given:
        return given
    try:
        return getpass.getpass("请输入%s: " % label)
    except (EOFError, KeyboardInterrupt) as exc:
        raise RuntimeError("未输入%s" % label) from exc


def _unlock(core: Any, args: argparse.Namespace) -> Any:
    phrase = _read_passphrase(args)
    return core.VaultStore().open(phrase)


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def cmd_init(args: argparse.Namespace) -> int:
    core = _core()
    store = core.VaultStore()
    if store.exists() and not args.force:
        print("错误: 保险箱已存在（%s），如要重建请加 --force" % store.path, file=sys.stderr)
        return 2
    if args.force and store.exists():
        phrase = _read_passphrase(args)
        vault = store.open(phrase)
        new_phrase = args.new_passphrase or os.environ.get(PASS_ENV, "")
        if not new_phrase:
            new_phrase = getpass.getpass("请确认新口令: ")
        vault.change_passphrase(new_phrase)
        print("已使用新口令重新加密现有保险箱（数据保留）")
        return 0
    phrase = _read_passphrase(args, "设置口令")
    if not getattr(args, "passphrase", None) and not os.environ.get(PASS_ENV):
        confirm = getpass.getpass("请再次输入口令: ")
        if confirm != phrase:
            print("错误: 两次输入的口令不一致", file=sys.stderr)
            return 2
    vault = store.init(phrase)
    print("已创建加密保险箱: %s（%d 条账号）" % (vault.path, len(vault.list_items())))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    core = _core()
    status = core.VaultStore().status()
    if args.json:
        _print_json(status)
    else:
        print("保险箱路径: %s" % status["path"])
        print("已初始化: %s" % ("是" if status["initialized"] else "否"))
        print("文件大小: %d 字节（上限 %d）" % (status["size"], status["max_vault_bytes"]))
        print("KDF: %s，迭代 %d 次" % (core.KDF_NAME, status["kdf_iterations"]))
        print("口令最短长度: %d" % status["min_passphrase_len"])
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    core = _core()
    vault = _unlock(core, args)
    site = args.site or args.pos_site or ""
    account = args.account or args.pos_account or ""
    if not site or not account:
        print("错误: 必须提供网站与账号", file=sys.stderr)
        return 2
    password = args.password or ""
    if args.generate:
        password = core.generate_password(
            length=args.length, use_symbols=not args.no_symbols,
            exclude_ambiguous=args.exclude_ambiguous)
        print("生成密码: %s" % password)
    elif not password:
        try:
            password = getpass.getpass("请输入该账号密码: ")
        except (EOFError, KeyboardInterrupt) as exc:
            print("错误: 未输入密码", file=sys.stderr)
            return 2
    item = vault.add_item(
        site=site, account=account, password=password,
        registered=args.registered or "", tags=args.tags, note=args.note or "")
    print("已添加账号 #%d: %s / %s" % (item["id"], item["site"], item["account"]))
    if args.json:
        _print_json(item)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    core = _core()
    vault = _unlock(core, args)
    items = vault.list_items(query=args.query or "", tag=args.tag, order=args.sort)
    if args.json:
        _print_json({"items": items, "total": len(items), "tags": vault.all_tags()})
        return 0
    if not items:
        print("暂无账号记录")
        return 0
    for it in items:
        tags = ",".join(it["tags"])
        last = core.format_time(it["last_access"]) or "从未"
        print("#%-4d %-30s %-24s tags=[%s] 访问=%d 最近=%s" % (
            it["id"], it["site"][:30], it["account"][:24], tags,
            it["access_count"], last))
    print("共 %d 条" % len(items))
    return 0


def _resolve_item_id(vault: Any, target: str) -> int:
    try:
        return int(target)
    except ValueError:
        pass
    items = vault.list_items(query=target)
    if not items:
        raise ValueError("未找到匹配「%s」的账号" % target)
    exact = [it for it in items
             if target.lower() == it["site"].lower() or target.lower() == it["account"].lower()]
    if len(exact) == 1:
        return int(exact[0]["id"])
    if len(items) == 1:
        return int(items[0]["id"])
    raise ValueError("匹配到 %d 条记录，请用 --id 或数字 ID 指定" % len(items))


def cmd_get(args: argparse.Namespace) -> int:
    core = _core()
    vault = _unlock(core, args)
    try:
        rid = _resolve_item_id(vault, args.target)
        item = vault.get_item(rid, reveal=not args.no_log)
    except ValueError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 2
    if args.json:
        _print_json(item)
    else:
        print("账号 #%d" % item["id"])
        print("  网站:     %s" % item["site"])
        print("  账号:     %s" % item["account"])
        print("  密码:     %s" % item["password"])
        print("  注册时间: %s" % (item["registered"] or "-"))
        print("  标签:     %s" % (", ".join(item["tags"]) or "-"))
        print("  备注:     %s" % (item["note"] or "-"))
        print("  累计查看: %d（最近: %s）" % (
            item["access_count"], core.format_time(item["last_access"]) or "-"))
        if not args.no_log:
            print("  已记录本次访问日志")
    return 0


def cmd_edit(args: argparse.Namespace) -> int:
    core = _core()
    vault = _unlock(core, args)
    fields: dict = {}
    for key in ("site", "account", "password", "registered", "tags", "note"):
        value = getattr(args, key, None)
        if value is not None:
            fields[key] = value
    if args.generate:
        fields["password"] = core.generate_password(
            length=args.length, use_symbols=not args.no_symbols,
            exclude_ambiguous=args.exclude_ambiguous)
    if not fields:
        print("错误: 请至少提供一个要修改的字段", file=sys.stderr)
        return 2
    try:
        item = vault.update_item(int(args.id), **fields)
    except (ValueError, core.VaultError) as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 2
    print("已更新账号 #%d: %s / %s" % (item["id"], item["site"], item["account"]))
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    core = _core()
    vault = _unlock(core, args)
    try:
        rid = int(args.id)
    except ValueError:
        print("错误: id 必须是整数", file=sys.stderr)
        return 2
    if not vault.delete_item(rid):
        print("错误: 未找到账号 #%d" % rid, file=sys.stderr)
        return 2
    print("已删除账号 #%d 及其访问日志" % rid)
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    core = _core()
    vault = _unlock(core, args)
    stats = vault.get_stats()
    if args.json:
        _print_json(stats)
        return 0
    print("账号总数: %d | 累计查看: %d | 近7天: %d | 近30天: %d | 从未查看: %d" % (
        stats["total_items"], stats["total_access"], stats["last_7_days"],
        stats["last_30_days"], stats["never_accessed"]))
    print("\n使用频率排行:")
    for row in stats["frequency"][:args.top]:
        print("  #%-4d %-30s %-6d 次 (%4.1f%%) 最近=%s" % (
            row["item_id"], row["site"][:30], row["access_count"],
            row["share"], core.format_time(row["last_access"]) or "-"))
    if stats["recent_logs"]:
        print("\n最近访问:")
        for log in stats["recent_logs"][:10]:
            print("  %s  #%d %s / %s" % (
                core.format_time(log["time"]), log["item_id"],
                log["site"], log["account"]))
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    core = _core()
    vault = _unlock(core, args)
    logs = vault.get_logs(limit=args.limit)
    if args.json:
        _print_json({"logs": logs, "total": len(logs)})
        return 0
    if not logs:
        print("暂无访问日志")
        return 0
    for log in logs:
        print("%s  #%-4d %-30s %-20s %s" % (
            core.format_time(log["time"]), log["item_id"],
            log["site"][:30], log["account"][:20], log["action"]))
    print("共 %d 条日志" % len(logs))
    return 0


def cmd_chpass(args: argparse.Namespace) -> int:
    core = _core()
    vault = _unlock(core, args)
    new_phrase = args.new_passphrase or ""
    if not new_phrase:
        try:
            new_phrase = getpass.getpass("请输入新口令: ")
            confirm = getpass.getpass("请再次输入新口令: ")
        except (EOFError, KeyboardInterrupt) as exc:
            print("错误: 未输入新口令", file=sys.stderr)
            return 2
        if new_phrase != confirm:
            print("错误: 两次输入的新口令不一致", file=sys.stderr)
            return 2
    try:
        vault.change_passphrase(new_phrase)
    except core.VaultError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 2
    print("已用新口令重新加密保险箱")
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    core = _core()
    for _ in range(max(1, min(20, args.count))):
        print(core.generate_password(
            length=args.length, use_symbols=not args.no_symbols,
            exclude_ambiguous=args.exclude_ambiguous))
    return 0


def cmd_web(args: argparse.Namespace) -> int:
    global _server_process

    from duck_utils.server import server_launcher
    from duck_utils.server.duck_server import resolve_port

    port = resolve_port(args.port)
    url = "http://localhost:%d/pages/pass.html" % port
    tool_dir = _tool_dir()
    server_script = os.path.join(tool_dir, "duck-server.py")

    if server_launcher.is_port_in_use(port):
        print("复用已运行的 duck-server (端口 %d)，直接打开浏览器: %s" % (port, url))
        return 0 if (args.no_browser or _open_browser(url)) else 1

    _server_process = server_launcher.start_server(port, server_script, cwd=tool_dir)
    if _server_process is None:
        if server_launcher.is_port_in_use(port):
            print("复用已运行的 duck-server (端口 %d)，直接打开浏览器: %s" % (port, url))
            return 0 if (args.no_browser or _open_browser(url)) else 1
        return 1
    if not args.no_browser and not _open_browser(url):
        server_launcher.stop_server(_server_process)
        _server_process = None
        return 1
    print("账号密码保险箱已打开: %s" % url)
    return 0


def _add_pass_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-p", "--pass", dest="passphrase", default=None,
                        help="保险箱口令（默认从 DUCK_PASS_PHRASE 或交互输入读取）")


def _add_password_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-P", "--password", default=None, help="账号密码（不传则交互输入或自动生成）")
    parser.add_argument("--generate", action="store_true", help="自动生成随机强密码")
    parser.add_argument("--length", type=int, default=16, help="生成密码长度 8~128（默认 16）")
    parser.add_argument("--no-symbols", action="store_true", help="生成密码不含特殊字符")
    parser.add_argument("--exclude-ambiguous", action="store_true", help="生成密码排除易混淆字符")


def build_parser() -> argparse.ArgumentParser:
    """构造命令行解析器。"""
    parser = argparse.ArgumentParser(
        prog="duck-pass",
        description="加密账号密码保险箱（CLI 与 Web 共享加密数据，查看密码记访问日志）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="初始化保险箱 / 用 --force 重设口令（保留数据）")
    _add_pass_option(p_init)
    p_init.add_argument("--new-pass", dest="new_passphrase", default=None,
                        help="--force 时的新口令")
    p_init.add_argument("--force", action="store_true", help="已存在时改用新口令重新加密（数据保留）")

    p_status = sub.add_parser("status", help="查看保险箱状态（无需口令）")
    p_status.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_add = sub.add_parser("add", help="新增账号密码")
    _add_pass_option(p_add)
    p_add.add_argument("pos_site", nargs="?", default="", help="网站名称")
    p_add.add_argument("pos_account", nargs="?", default="", help="账号名")
    p_add.add_argument("--site", default=None, help="网站名称")
    p_add.add_argument("--account", default=None, help="账号名")
    _add_password_options(p_add)
    p_add.add_argument("--registered", default="", help="注册时间 YYYY-MM-DD（可选）")
    p_add.add_argument("-t", "--tags", default=None, help="标签，逗号分隔")
    p_add.add_argument("--note", default=None, help="备注")
    p_add.add_argument("--json", action="store_true", help="以 JSON 输出新条目")

    p_list = sub.add_parser("list", aliases=["ls"], help="列出账号（不显示密码）")
    _add_pass_option(p_list)
    p_list.add_argument("-q", "--query", default="", help="按网站/账号/标签/备注搜索")
    p_list.add_argument("-t", "--tag", default=None, help="按标签精确过滤")
    p_list.add_argument("--sort", choices=("site", "id", "usage", "recent", "last_access"),
                        default="site", help="排序方式（默认 site）")
    p_list.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_get = sub.add_parser("get", aliases=["show"], help="查看账号密码（默认记录访问日志）")
    _add_pass_option(p_get)
    p_get.add_argument("target", help="账号 ID 或网站/账号关键词")
    p_get.add_argument("--no-log", action="store_true", help="本次查看不写入访问日志")
    p_get.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_edit = sub.add_parser("edit", help="修改账号字段")
    _add_pass_option(p_edit)
    p_edit.add_argument("id", help="账号 ID")
    p_edit.add_argument("--site", default=None, help="新网站")
    p_edit.add_argument("--account", default=None, help="新账号")
    _add_password_options(p_edit)
    p_edit.add_argument("--registered", default=None, help="新注册时间 YYYY-MM-DD")
    p_edit.add_argument("-t", "--tags", default=None, help="新标签，逗号分隔")
    p_edit.add_argument("--note", default=None, help="新备注")

    p_del = sub.add_parser("delete", aliases=["rm"], help="删除账号及其访问日志")
    _add_pass_option(p_del)
    p_del.add_argument("id", help="账号 ID")

    p_stats = sub.add_parser("stats", help="根据访问日志统计使用频率")
    _add_pass_option(p_stats)
    p_stats.add_argument("--top", type=int, default=20, help="排行显示条数（默认 20）")
    p_stats.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_logs = sub.add_parser("logs", help="查看最近访问日志")
    _add_pass_option(p_logs)
    p_logs.add_argument("--limit", type=int, default=50, help="日志条数 1~500（默认 50）")
    p_logs.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_chpass = sub.add_parser("chpass", help="修改保险箱口令")
    _add_pass_option(p_chpass)
    p_chpass.add_argument("--new-pass", dest="new_passphrase", default=None,
                          help="新口令（不传则交互输入）")

    p_gen = sub.add_parser("generate", help="生成随机强密码")
    p_gen.add_argument("--length", type=int, default=16, help="密码长度 8~128（默认 16）")
    p_gen.add_argument("-n", "--count", type=int, default=1, help="生成个数 1~20（默认 1）")
    p_gen.add_argument("--no-symbols", action="store_true", help="不含特殊字符")
    p_gen.add_argument("--exclude-ambiguous", action="store_true", help="排除易混淆字符")

    p_web = sub.add_parser("web", help="打开账号密码管理 Web 界面")
    p_web.add_argument("--port", type=int, default=8000, help="HTTP 服务端口（默认 8000）")
    p_web.add_argument("--no-browser", action="store_true", help="只启动服务，不打开浏览器")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI 入口；-h/--help 在最开头处理，保证零副作用。"""
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] in ("-h", "--help"):
        print(__doc__)
        return 0

    parser = build_parser()
    args = parser.parse_args(args_list)
    handlers = {
        "init": cmd_init, "status": cmd_status, "add": cmd_add, "list": cmd_list,
        "ls": cmd_list, "get": cmd_get, "show": cmd_get, "edit": cmd_edit,
        "delete": cmd_delete, "rm": cmd_delete, "stats": cmd_stats,
        "logs": cmd_logs, "chpass": cmd_chpass, "generate": cmd_generate,
        "web": cmd_web,
    }
    handler = handlers.get(args.command or "")
    if handler is None:
        parser.print_help()
        return 1
    core = _core()
    try:
        return handler(args)
    except core.VaultError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 2
    except RuntimeError as exc:
        print("错误: %s" % exc, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n已取消", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
