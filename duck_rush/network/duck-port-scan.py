#!/usr/bin/env python3
"""查看本机端口占用情况，支持 Windows / macOS / Linux。

用法:
    duck-port-scan                       列出所有监听端口及占用进程
    duck-port-scan 8080                  只查看 8080 端口
    duck-port-scan -p 8000-8010,9000     查看端口范围或多个端口
    duck-port-scan --all                 列出所有 TCP 连接（含 ESTABLISHED 等）
    duck-port-scan --udp                 查看 UDP 端口
    duck-port-scan --json                JSON 格式输出
"""

import argparse
import csv
import json
import locale
import platform
import re
import shutil
import subprocess
import sys
import unicodedata
from typing import Dict, List, NamedTuple, Optional, Sequence, Set, Tuple

STATE_ALIASES = {
    "LISTEN": "LISTENING",
    "ESTAB": "ESTABLISHED",
    "SYN-SENT": "SYN_SENT",
    "SYN-RECV": "SYN_RECV",
    "FIN-WAIT-1": "FIN_WAIT_1",
    "FIN-WAIT-2": "FIN_WAIT_2",
    "TIME-WAIT": "TIME_WAIT",
    "CLOSE-WAIT": "CLOSE_WAIT",
    "LAST-ACK": "LAST_ACK",
}

KNOWN_STATES = frozenset(
    ["LISTENING", "ESTABLISHED", "SYN_SENT", "SYN_RECV", "FIN_WAIT_1",
     "FIN_WAIT_2", "TIME_WAIT", "CLOSE_WAIT", "LAST_ACK", "CLOSING", "CLOSED"]
)


class PortEntry(NamedTuple):
    """一条端口占用记录。pid 为 0 表示无法获取，process 为空表示未知。"""
    protocol: str
    address: str
    port: int
    state: str
    pid: int
    process: str


def normalize_state(state: str) -> str:
    """统一各平台的状态名称。"""
    upper = state.upper().strip("()")
    return STATE_ALIASES.get(upper, upper)


def split_address(text: str) -> Tuple[str, int]:
    """把 '0.0.0.0:8080' / '[::1]:80' / '*:443' 拆成地址与端口。"""
    address, sep, port_text = text.rpartition(":")
    if not sep or not port_text.isdigit():
        return text, 0
    return address, int(port_text)


def parse_pid_proc(text: str) -> Tuple[int, str]:
    """解析 Linux netstat 的 '1234/nginx' 形式的进程字段。"""
    pid_text, sep, process = text.partition("/")
    if not sep or not pid_text.isdigit():
        return 0, ""
    return int(pid_text), process


def parse_windows_netstat(text: str) -> List[PortEntry]:
    """解析 Windows `netstat -ano -p TCP|UDP` 的输出。"""
    entries: List[PortEntry] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[0].lower() not in ("tcp", "udp"):
            continue
        protocol = parts[0].lower()
        address, port = split_address(parts[1])
        if protocol == "tcp":
            if len(parts) < 5:
                continue
            state = normalize_state(parts[3])
            pid_text = parts[4]
        else:
            state = "-"
            pid_text = parts[3]
        pid = int(pid_text) if pid_text.isdigit() else 0
        entries.append(PortEntry(protocol, address, port, state, pid, ""))
    return entries


def parse_tasklist(text: str) -> Dict[int, str]:
    """解析 Windows `tasklist /FO CSV /NH` 输出，返回 PID 到进程名的映射。"""
    processes: Dict[int, str] = {}
    for line in text.splitlines():
        try:
            fields = next(csv.reader([line]))
        except (StopIteration, csv.Error):
            continue
        if len(fields) < 2:
            continue
        pid_text = fields[1].strip()
        if pid_text.isdigit():
            processes[int(pid_text)] = fields[0].strip()
    return processes


def parse_ss_process(parts: Sequence[str]) -> Tuple[int, str]:
    """解析 ss 的 users:(("nginx",pid=123,fd=3)) 字段。"""
    joined = " ".join(parts)
    pid_match = re.search(r"pid=(\d+)", joined)
    name_match = re.search(r'users:\(\("([^"]+)"', joined)
    pid = int(pid_match.group(1)) if pid_match else 0
    process = name_match.group(1) if name_match else ""
    return pid, process


def parse_ss(text: str) -> List[PortEntry]:
    """解析 Linux `ss -H -n -p -t|-u [-l]` 的输出。"""
    entries: List[PortEntry] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        protocol = parts[0].lower().rstrip("6")
        if protocol not in ("tcp", "udp"):
            continue
        address, port = split_address(parts[4])
        pid, process = parse_ss_process(parts[6:])
        entries.append(PortEntry(protocol, address, port, normalize_state(parts[1]), pid, process))
    return entries


def parse_linux_netstat(text: str) -> List[PortEntry]:
    """解析 Linux `netstat -anp` 的输出（ss 不可用时的回退方案）。"""
    entries: List[PortEntry] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        protocol = parts[0].lower().rstrip("6")
        if protocol not in ("tcp", "udp"):
            continue
        address, port = split_address(parts[3])
        pid, process = 0, ""
        tail = normalize_state(parts[-1])
        if tail in KNOWN_STATES:
            state = tail
        else:
            state = normalize_state(parts[-2]) if len(parts) >= 6 else "-"
            if state not in KNOWN_STATES:
                state = "-"
            pid, process = parse_pid_proc(parts[-1])
        entries.append(PortEntry(protocol, address, port, state, pid, process))
    return entries


def parse_lsof(text: str) -> List[PortEntry]:
    """解析 macOS `lsof -nP -iTCP|-iUDP` 的输出。"""
    entries: List[PortEntry] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 9 or parts[7].lower() not in ("tcp", "udp"):
            continue
        protocol = parts[7].lower()
        address, port = split_address(parts[8])
        pid_text = parts[1]
        state = normalize_state(parts[9]) if len(parts) > 9 else "-"
        if protocol == "udp":
            state = "-"
        entries.append(PortEntry(protocol, address, port, state,
                                 int(pid_text) if pid_text.isdigit() else 0, parts[0]))
    return entries


def run_command(cmd: Sequence[str]) -> str:
    """执行命令并返回标准输出；失败时把原因写到标准错误。"""
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:
        print("无法执行 %s: %s" % (" ".join(cmd), e), file=sys.stderr)
        return ""
    if proc.returncode != 0 and not proc.stdout:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        if err:
            print(err, file=sys.stderr)
    encoding = locale.getpreferredencoding(False)
    return proc.stdout.decode(encoding, errors="replace")


def is_listening(entry: PortEntry) -> bool:
    """判断是否为监听端口；UDP 本身没有连接状态，默认全部视为监听。"""
    return entry.state in ("LISTENING", "UNCONN", "-")


def collect_entries(show_all: bool = False, udp: bool = False) -> List[PortEntry]:
    """采集本机端口占用记录。"""
    system = platform.system()
    if system == "Windows":
        cmd = ["netstat", "-ano", "-p", "UDP" if udp else "TCP"]
        entries = parse_windows_netstat(run_command(cmd))
        pids = {entry.pid for entry in entries if entry.pid}
        if pids:
            processes = parse_tasklist(run_command(["tasklist", "/FO", "CSV", "/NH"]))
            entries = [entry._replace(process=processes.get(entry.pid, "")) for entry in entries]
        if not show_all:
            entries = [entry for entry in entries if is_listening(entry)]
        return entries

    if system == "Darwin":
        cmd = ["lsof", "-nP", "-iUDP" if udp else "-iTCP"]
        if not show_all and not udp:
            cmd.append("-sTCP:LISTEN")
        return parse_lsof(run_command(cmd))

    if shutil.which("ss"):
        cmd = ["ss", "-H", "-n", "-p"]
        if not show_all:
            cmd.append("-l")
        cmd.append("-u" if udp else "-t")
        return parse_ss(run_command(cmd))

    cmd = ["netstat", "-anp"]
    entries = parse_linux_netstat(run_command(cmd))
    if not show_all:
        entries = [entry for entry in entries if is_listening(entry)]
    return [entry for entry in entries if (entry.protocol == "udp") == udp]


def parse_ports(values: Sequence[str]) -> Set[int]:
    """解析端口列表，支持 '80'、'80,443'、'8000-8010'。"""
    ports: Set[int] = set()
    for value in values:
        for part in value.split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                lo_text, hi_text = part.split("-", 1)
                lo, hi = int(lo_text), int(hi_text)
                if lo > hi:
                    raise ValueError("端口范围起点不能大于终点: %s" % part)
                ports.update(range(lo, hi + 1))
            else:
                ports.add(int(part))
    for port in ports:
        if port < 1 or port > 65535:
            raise ValueError("端口必须在 1-65535 之间: %d" % port)
    return ports


def display_width(text: str) -> int:
    """计算终端显示宽度（中文等全角字符占两列）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def pad(text: str, width: int) -> str:
    return text + " " * max(0, width - display_width(text))


def format_table(entries: Sequence[PortEntry]) -> str:
    """格式化为对齐的表格。"""
    headers = ("协议", "本地地址", "端口", "状态", "PID", "进程")
    rows = [[entry.protocol, entry.address, str(entry.port), entry.state,
             str(entry.pid) if entry.pid else "-", entry.process or "-"] for entry in entries]
    widths = [max(display_width(headers[i]), *(display_width(row[i]) for row in rows))
              for i in range(len(headers))]
    lines = ["  ".join(pad(headers[i], widths[i]) for i in range(len(headers)))]
    lines.extend("  ".join(pad(row[i], widths[i]) for i in range(len(headers))) for row in rows)
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="查看本机端口占用情况（Windows/macOS/Linux）",
        epilog="示例: duck-port-scan 8080 | duck-port-scan -p 8000-8010,9000 | duck-port-scan --all --json",
    )
    parser.add_argument("ports", nargs="*", metavar="PORT",
                        help="要过滤的端口，支持 80、80,443、8000-8010")
    parser.add_argument("-p", "--port", action="append", default=[], metavar="PORT",
                        help="要过滤的端口（可重复，也可与位置参数混用）")
    parser.add_argument("--all", action="store_true", dest="show_all",
                        help="列出全部 TCP 连接，而不只是监听端口")
    parser.add_argument("--udp", action="store_true", help="查看 UDP 端口")
    parser.add_argument("--json", action="store_true", dest="as_json", help="以 JSON 格式输出")
    args = parser.parse_args(argv)

    try:
        wanted = parse_ports(list(args.ports) + list(args.port))
    except ValueError as e:
        parser.error(str(e))
        return 2

    entries = collect_entries(show_all=args.show_all, udp=args.udp)
    if wanted:
        entries = [entry for entry in entries if entry.port in wanted]
    entries = sorted(entries, key=lambda entry: (entry.protocol, entry.port, entry.address))

    if args.as_json:
        print(json.dumps([entry._asdict() for entry in entries], ensure_ascii=False, indent=2))
    elif not entries:
        print("没有找到匹配的端口占用")
    else:
        print(format_table(entries))
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print("查看本机端口占用情况，支持 Windows/macOS/Linux，可按端口过滤并输出 JSON")
    sys.exit(main())
