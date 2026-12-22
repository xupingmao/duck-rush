"""duck-port-scan 的单元测试（仅依赖标准库）

运行: python tests/python/test_duck_port_scan.py
"""

import importlib.util
import os
import subprocess
import sys
import unittest

PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
HERE = os.path.join(PROJECT_ROOT, "duck_rush", "network")
SCRIPT = os.path.join(HERE, "duck-port-scan.py")


def _load():
    """按文件名加载脚本（文件名带连字符，无法直接 import）"""
    spec = importlib.util.spec_from_file_location("duck_port_scan", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dp = _load()


class TestSplitAddress(unittest.TestCase):

    def test_ipv4(self):
        self.assertEqual(dp.split_address("0.0.0.0:8080"), ("0.0.0.0", 8080))

    def test_ipv6(self):
        self.assertEqual(dp.split_address("[::1]:443"), ("[::1]", 443))

    def test_wildcard(self):
        self.assertEqual(dp.split_address("*:80"), ("*", 80))

    def test_invalid(self):
        self.assertEqual(dp.split_address("0.0.0.0:*"), ("0.0.0.0:*", 0))


class TestWindowsParsers(unittest.TestCase):

    NETSTAT = """
  TCP    0.0.0.0:8080           0.0.0.0:0              LISTENING       1234
  TCP    [::1]:8080             [::]:0                 LISTENING       1234
  TCP    192.168.1.2:50000      1.2.3.4:80             ESTABLISHED     5678
  UDP    0.0.0.0:5353           *:*                                    4321
"""

    def test_parse_netstat(self):
        entries = dp.parse_windows_netstat(self.NETSTAT)
        self.assertEqual(len(entries), 4)
        self.assertEqual(entries[0].port, 8080)
        self.assertEqual(entries[0].state, "LISTENING")
        self.assertEqual(entries[0].pid, 1234)
        self.assertEqual(entries[1].address, "[::1]")
        self.assertEqual(entries[2].state, "ESTABLISHED")
        self.assertEqual(entries[3].protocol, "udp")
        self.assertEqual(entries[3].state, "-")
        self.assertEqual(entries[3].port, 5353)

    def test_parse_tasklist(self):
        text = '"nginx.exe","1234","Console","1,234 K"\r\n"python.exe","5678","Console","2,000 K"\r\n'
        self.assertEqual(dp.parse_tasklist(text), {1234: "nginx.exe", 5678: "python.exe"})


class TestLinuxParsers(unittest.TestCase):

    SS = """tcp   LISTEN 0      128          0.0.0.0:80         0.0.0.0:*    users:(("nginx",pid=1234,fd=6))
tcp   ESTAB  0      0      192.168.1.2:50000    1.2.3.4:443
udp   UNCONN 0      0        127.0.0.1:5353     0.0.0.0:*    users:(("avahi",pid=99,fd=4))
"""

    def test_parse_ss(self):
        entries = dp.parse_ss(self.SS)
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0].protocol, "tcp")
        self.assertEqual(entries[0].port, 80)
        self.assertEqual(entries[0].state, "LISTENING")
        self.assertEqual(entries[0].pid, 1234)
        self.assertEqual(entries[0].process, "nginx")
        self.assertEqual(entries[1].state, "ESTABLISHED")
        self.assertEqual((entries[1].pid, entries[1].process), (0, ""))
        self.assertEqual(entries[2].protocol, "udp")
        self.assertEqual(entries[2].state, "UNCONN")

    NETSTAT = """tcp        0      0 0.0.0.0:22              0.0.0.0:*               LISTEN      100/sshd
tcp        0      0 192.168.1.2:50000       1.2.3.4:443             ESTABLISHED 200/python3
udp        0      0 0.0.0.0:5353            0.0.0.0:*                           300/avahi
"""

    def test_parse_linux_netstat(self):
        entries = dp.parse_linux_netstat(self.NETSTAT)
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0].state, "LISTENING")
        self.assertEqual((entries[0].pid, entries[0].process), (100, "sshd"))
        self.assertEqual(entries[1].state, "ESTABLISHED")
        self.assertEqual((entries[1].pid, entries[1].process), (200, "python3"))
        self.assertEqual(entries[2].state, "-")
        self.assertEqual((entries[2].pid, entries[2].process), (300, "avahi"))


class TestMacParsers(unittest.TestCase):

    LSOF = """COMMAND   PID   USER   FD   TYPE             DEVICE SIZE/OFF NODE NAME
Python   1234  user    3u  IPv4 0x1234567890      0t0  TCP *:8080 (LISTEN)
nginx    5678  root    6u  IPv6 0xabcdef          0t0  TCP [::1]:443 (LISTEN)
avahi     99  user    4u  IPv4 0x0a0b0c           0t0  UDP 127.0.0.1:5353
"""

    def test_parse_lsof(self):
        entries = dp.parse_lsof(self.LSOF)
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0].port, 8080)
        self.assertEqual(entries[0].state, "LISTENING")
        self.assertEqual((entries[0].pid, entries[0].process), (1234, "Python"))
        self.assertEqual(entries[1].port, 443)
        self.assertEqual(entries[1].address, "[::1]")
        self.assertEqual(entries[2].protocol, "udp")
        self.assertEqual(entries[2].state, "-")


class TestPortsAndOutput(unittest.TestCase):

    def test_parse_ports(self):
        self.assertEqual(dp.parse_ports(["80", "443,8000-8002"]), {80, 443, 8000, 8001, 8002})

    def test_parse_ports_rejects_invalid(self):
        for value in ("0", "65536", "8000-7000", "abc"):
            with self.assertRaises(ValueError):
                dp.parse_ports([value])

    def test_is_listening(self):
        entry = dp.PortEntry("tcp", "0.0.0.0", 80, "LISTENING", 1, "nginx")
        established = entry._replace(state="ESTABLISHED")
        udp = entry._replace(protocol="udp", state="-")
        self.assertTrue(dp.is_listening(entry))
        self.assertFalse(dp.is_listening(established))
        self.assertTrue(dp.is_listening(udp))

    def test_format_table(self):
        entries = [dp.PortEntry("tcp", "0.0.0.0", 80, "LISTENING", 1234, "nginx")]
        table = dp.format_table(entries)
        self.assertIn("协议", table)
        self.assertIn("0.0.0.0", table)
        self.assertIn("nginx", table)
        self.assertEqual(len(table.splitlines()), 2)

    def test_help_has_no_side_effect(self):
        proc = subprocess.run([sys.executable, SCRIPT, "-h"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(proc.returncode, 0)
        out = proc.stdout.decode("utf-8", errors="replace")
        self.assertIn("查看本机端口占用情况", out)
        self.assertIn("--json", out)


if __name__ == "__main__":
    unittest.main()
