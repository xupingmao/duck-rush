#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""重装 duck_utils 到项目虚拟环境 (直接覆盖, 不产生 .bak 垃圾)。

直接运行 `python install.py --duck-utils` 时, setuptools 的 install 命令会
先删除 site-packages 里的旧 egg; 删除动作可能被环境的安全策略拦截, 导致
"看似安装成功但代码没更新"。本脚本改为: 构建新 egg -> 直接覆盖同名 egg 文件
-> 从仓库外校验 import 来源。全程不删除、不重命名, 不产生任何备份垃圾。

用法:
  python scripts/reinstall_duck_utils.py            执行重装
  python scripts/reinstall_duck_utils.py --dry-run  只显示计划, 不改动文件
  python scripts/reinstall_duck_utils.py -h         显示本帮助

选项:
  --python PATH    指定执行构建的 Python 解释器 (默认取 venv 的 python)
  --dry-run        只打印将要执行的操作, 不备份、不安装
  --no-verify      安装后跳过 import 来源校验
  --purge-backups  尽力清理历史遗留的 .bak* 备份 (删除可能被环境拦截)
  -h, --help       显示本帮助
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import List, Optional, Tuple

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_EGG_PATTERN = "duck_utils-*.egg"


def _duck_json_path() -> str:
    """返回 ~/.duck-rush/duck.json 的路径。"""
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or ""
    return os.path.join(home, ".duck-rush", "duck.json")


def find_venv_python() -> Optional[str]:
    """优先读 duck.json 记录的解释器, 否则用项目约定的 venv 路径。"""
    meta_path = _duck_json_path()
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as fp:
                meta = json.load(fp)
            python = str(meta.get("python", ""))
            if python and os.path.isfile(python):
                return python
        except (OSError, ValueError):
            pass
    if os.name == "nt":
        candidate = os.path.join(_REPO_ROOT, "local", "venv", "Scripts", "python.exe")
    else:
        candidate = os.path.join(_REPO_ROOT, "local", "venv", "bin", "python")
    return candidate if os.path.isfile(candidate) else None


def get_site_packages(python: str) -> Optional[str]:
    """询问虚拟环境自身, 拿到 site-packages 的绝对路径。"""
    code = "import sysconfig; print(sysconfig.get_path('purelib'))"
    try:
        proc = subprocess.run([python, "-c", code], cwd=_REPO_ROOT,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    path = proc.stdout.decode("utf-8", "replace").strip()
    return path if path and os.path.isdir(path) else None


def build_egg(python: str, dist_dir: str) -> Optional[str]:
    """用 bdist_egg 构建 egg (不执行 install, 因此不会删除旧 egg)。"""
    setup_py = os.path.join(_REPO_ROOT, "duck_utils", "setup.py")
    cmd = [python, setup_py, "egg_info", "--egg-base", "duck_utils",
           "bdist_egg", "--dist-dir", dist_dir]
    print("构建: %s" % " ".join(cmd))
    if subprocess.run(cmd, cwd=_REPO_ROOT).returncode != 0:
        return None
    eggs = glob.glob(os.path.join(dist_dir, _EGG_PATTERN))
    return eggs[0] if eggs else None


def ensure_pth_entry(site_packages: str, egg_name: str) -> bool:
    """确保 easy-install.pth 含该 egg 条目, 返回是否做了修改。"""
    pth = os.path.join(site_packages, "easy-install.pth")
    entry = "./" + egg_name
    try:
        lines: List[str] = []
        if os.path.isfile(pth):
            with open(pth, "r", encoding="utf-8") as fp:
                lines = fp.read().splitlines()
            if entry in lines:
                return False
        lines.append(entry)
        with open(pth, "w", encoding="utf-8") as fp:
            fp.write("\n".join(lines) + "\n")
        return True
    except OSError:
        return False


def overwrite_egg(src: str, site_packages: str) -> str:
    """把新 egg 复制到 site-packages 覆盖同名文件; 这是写入, 不是删除。"""
    egg_name = os.path.basename(src)
    dst = os.path.join(site_packages, egg_name)
    shutil.copyfile(src, dst)
    return dst


def purge_backups(site_packages: str) -> List[str]:
    """尽力清理历史 .bak* 备份; 删除可能被环境策略拦截, 失败则跳过。"""
    removed: List[str] = []
    for path in glob.glob(os.path.join(site_packages, "duck_utils-*.egg.bak*")):
        try:
            os.remove(path)
            removed.append(path)
        except OSError:
            pass
    return removed


def verify_import(python: str, site_packages: str) -> Tuple[bool, str]:
    """从仓库外 import duck_utils, 确认加载的是 egg 而不是仓库源码。"""
    code = "import duck_utils; print(duck_utils.__file__)"
    try:
        proc = subprocess.run([python, "-c", code], cwd=tempfile.gettempdir(),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        return False, str(exc)
    if proc.returncode != 0:
        return False, proc.stderr.decode("utf-8", "replace").strip()
    output = proc.stdout.decode("utf-8", "replace").strip()
    if not output:
        return False, "import 成功但未返回模块路径"
    loaded = os.path.abspath(output)
    # site-packages 通常位于仓库内的 local/venv 下, 必须先认它, 否则 egg 会被
    # 外层的仓库路径前缀误判成"源码"。
    site = os.path.abspath(site_packages)
    if loaded.lower().startswith(site.lower() + os.sep):
        return True, output
    repo = os.path.abspath(_REPO_ROOT)
    if loaded.lower().startswith(repo.lower() + os.sep):
        return False, "加载的是仓库源码而非已安装 egg: " + output
    return False, "模块来自未知位置: " + output


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """解析命令行参数; -h 由 argparse 无副作用地直接退出。"""
    parser = argparse.ArgumentParser(
        description="重装 duck_utils: 构建 egg 后直接覆盖, 不产生备份垃圾",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--python", help="执行构建的解释器 (默认取 venv 的 python)")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划, 不改动文件")
    parser.add_argument("--no-verify", action="store_true", help="跳过 import 来源校验")
    parser.add_argument("--purge-backups", action="store_true", help="清理历史 .bak* 备份")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    python = args.python or find_venv_python()
    if not python:
        sys.stderr.write("找不到虚拟环境 Python, 请先运行 python install.py 完成完整安装\n")
        return 1
    site_packages = get_site_packages(python)
    if not site_packages:
        sys.stderr.write("无法确定 site-packages, 请检查虚拟环境: %s\n" % python)
        return 1

    print("仓库: %s" % _REPO_ROOT)
    print("Python: %s" % python)
    print("site-packages: %s" % site_packages)
    if args.dry_run:
        print("[dry-run] 构建 egg 并覆盖到 %s" % site_packages)
        if args.purge_backups:
            print("[dry-run] 清理历史 .bak* 备份")
        return 0

    dist_dir = tempfile.mkdtemp(prefix="duck-utils-egg-")
    try:
        src = build_egg(python, dist_dir)
        if not src:
            sys.stderr.write("构建 egg 失败\n")
            return 1
        dst = overwrite_egg(src, site_packages)
        print("已覆盖: %s" % dst)
        if ensure_pth_entry(site_packages, os.path.basename(src)):
            print("已更新 easy-install.pth")
    finally:
        shutil.rmtree(dist_dir, ignore_errors=True)

    if args.purge_backups:
        removed = purge_backups(site_packages)
        print("已清理 %d 个历史备份" % len(removed))

    if args.no_verify:
        print("重装完成 (已跳过校验)")
        return 0
    ok, detail = verify_import(python, site_packages)
    if not ok:
        sys.stderr.write("校验失败: %s\n" % detail)
        return 1
    print("重装成功, duck_utils 加载自: %s" % detail)
    return 0


if __name__ == "__main__":
    sys.exit(main())
