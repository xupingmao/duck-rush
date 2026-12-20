#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""更新 duck_utils 的已安装包：把当前源码构建成 egg 并覆盖到目标 Python 环境。

背景：
    `python install.py --duck-utils` 使用 setuptools 的 install 命令，它会先
    删除 site-packages 里的旧 egg；本机的安全策略可能拦截删除动作，导致
    "看似安装成功但代码没更新"。本脚本改为构建 egg 后直接覆盖同名文件，
    全程不删除旧文件，并额外校验 egg 内容与当前源码一致、import 来源正确。

用法：
    python scripts/update_duck_utils.py                     更新项目 venv（默认）
    python scripts/update_duck_utils.py --system            同时更新 PATH 中的系统 Python
    python scripts/update_duck_utils.py --python PATH       更新指定解释器（可重复）
    python scripts/update_duck_utils.py --check             只检查已安装 egg 是否为最新源码
    python scripts/update_duck_utils.py --dry-run           只打印计划，不改动文件
    python scripts/update_duck_utils.py -h                  显示本帮助

选项：
    --python PATH      目标 Python 解释器，可重复指定；指定后不再默认更新 venv
    --system           追加更新 PATH 中的系统 Python（与默认/指定的目标合并）
    --check            只检查，不更新：对比已安装 egg 与源码的一致性
    --dry-run          只打印将执行的操作，不构建、不写入
    --no-verify        更新后跳过 import 来源与内容一致性校验
    --purge-backups    清理历史遗留的 .bak* 备份（删除可能被环境拦截）
    -h, --help         显示本帮助
"""
import argparse
import functools
import glob
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from typing import Dict, List, Optional, Set, Tuple

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC_DIR = os.path.join(_REPO_ROOT, "duck_utils")
_EGG_PATTERN = "duck_utils-*.egg"
_IGNORE_DIRS = {"__pycache__", "build", "dist", ".eggs"}


def _duck_json_path() -> str:
    """返回 ~/.duck-rush/duck.json 的路径。"""
    home = os.environ.get("USERPROFILE") or os.environ.get("HOME") or ""
    return os.path.join(home, ".duck-rush", "duck.json")


def find_venv_python() -> Optional[str]:
    """优先读 duck.json 记录的解释器，否则用项目约定的 venv 路径。"""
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


def find_system_python() -> Optional[str]:
    """在 PATH 中寻找一个不在项目 venv 内的 Python 解释器。"""
    found: List[str] = []
    for name in ("python", "python3"):
        path = shutil.which(name)
        if path:
            found.append(os.path.realpath(path))
    repo = os.path.realpath(_REPO_ROOT)
    for path in found:
        if not path.lower().startswith(repo.lower() + os.sep):
            return path
    return None


def get_site_packages(python: str) -> Optional[str]:
    """询问目标解释器自身，拿到 site-packages 的绝对路径。"""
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


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@functools.lru_cache(maxsize=1)
def source_hashes() -> Dict[str, str]:
    """源码中 duck_utils/**/*.py 的相对路径 -> sha256。"""
    result: Dict[str, str] = {}
    for root, dirs, files in os.walk(_SRC_DIR):
        dirs[:] = [d for d in dirs
                   if d not in _IGNORE_DIRS and not d.endswith(".egg-info")]
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            rel = os.path.relpath(path, _REPO_ROOT).replace(os.sep, "/")
            try:
                with open(path, "rb") as fp:
                    result[rel] = _hash_bytes(fp.read())
            except OSError:
                continue
    return result


def egg_hashes(egg_path: str) -> Dict[str, str]:
    """egg（zip 文件或展开目录）中 duck_utils/**/*.py 的相对路径 -> sha256。"""
    result: Dict[str, str] = {}
    if os.path.isdir(egg_path):
        for root, dirs, files in os.walk(egg_path):
            dirs[:] = [d for d in dirs if d not in _IGNORE_DIRS]
            for name in files:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(root, name)
                rel = os.path.relpath(path, egg_path).replace(os.sep, "/")
                with open(path, "rb") as fp:
                    result[rel] = _hash_bytes(fp.read())
        return result
    try:
        with zipfile.ZipFile(egg_path) as zf:
            for name in zf.namelist():
                if not name.endswith(".py") or not name.startswith("duck_utils/"):
                    continue
                result[name] = _hash_bytes(zf.read(name))
    except (OSError, zipfile.BadZipFile):
        pass
    return result


def diff_egg_with_source(egg_path: str) -> List[str]:
    """返回 egg 中缺失或与源码内容不一致的 .py 相对路径。"""
    source = source_hashes()
    installed = egg_hashes(egg_path)
    return [rel for rel, digest in source.items() if installed.get(rel) != digest]


def build_egg(python: str, dist_dir: str) -> Optional[str]:
    """用目标解释器构建 egg（不执行 install，因此不会删除旧 egg）。"""
    setup_py = os.path.join(_SRC_DIR, "setup.py")
    cmd = [python, setup_py, "egg_info", "--egg-base", "duck_utils",
           "bdist_egg", "--dist-dir", dist_dir]
    print("  构建: %s" % " ".join(cmd))
    if subprocess.run(cmd, cwd=_REPO_ROOT).returncode != 0:
        return None
    eggs = glob.glob(os.path.join(dist_dir, _EGG_PATTERN))
    return eggs[0] if eggs else None


def clean_build_dirs() -> None:
    """清理 bdist_egg 在 duck_utils/ 下留下的构建产物。"""
    for name in ("build", "dist", "duck_utils.egg-info"):
        shutil.rmtree(os.path.join(_SRC_DIR, name), ignore_errors=True)


def find_installed_egg(site_packages: str) -> Optional[str]:
    """找到 site-packages 中已安装的 duck_utils egg（文件或目录）。"""
    eggs = glob.glob(os.path.join(site_packages, _EGG_PATTERN))
    return eggs[0] if eggs else None


def overwrite_egg(src: str, site_packages: str) -> str:
    """把新 egg 复制到 site-packages 覆盖同名文件；这是写入，不是删除。"""
    dst = os.path.join(site_packages, os.path.basename(src))
    shutil.copyfile(src, dst)
    return dst


def ensure_pth_entry(site_packages: str, egg_name: str) -> bool:
    """确保 easy-install.pth 含该 egg 条目，返回是否做了修改。"""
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


def purge_backups(site_packages: str) -> int:
    """尽力清理历史 .bak* 备份；删除可能被环境策略拦截，失败则跳过。"""
    count = 0
    for path in glob.glob(os.path.join(site_packages, "duck_utils-*.egg.bak*")):
        try:
            os.remove(path)
            count += 1
        except OSError:
            pass
    return count


def verify_import(python: str, site_packages: str) -> Tuple[bool, str]:
    """从仓库外 import duck_utils，确认加载的是 egg 而不是仓库源码。"""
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
    # site-packages 可能位于仓库内的 local/venv 下，必须先认它，
    # 否则 egg 会被外层仓库路径前缀误判成"源码"。
    site = os.path.abspath(site_packages)
    if loaded.lower().startswith(site.lower() + os.sep):
        return True, output
    repo = os.path.abspath(_REPO_ROOT)
    if loaded.lower().startswith(repo.lower() + os.sep):
        return False, "加载的是仓库源码而非已安装 egg: " + output
    return False, "模块来自未知位置: " + output


def update_target(python: str, args: argparse.Namespace) -> bool:
    """对一个目标解释器执行更新；返回是否成功。"""
    print("\n=== 目标: %s ===" % python)
    site_packages = get_site_packages(python)
    if not site_packages:
        sys.stderr.write("  无法获取 site-packages，跳过\n")
        return False
    print("  site-packages: %s" % site_packages)
    if args.dry_run:
        print("  [dry-run] 构建 egg 并覆盖到 site-packages")
        return True

    dist_dir = tempfile.mkdtemp(prefix="duck-utils-egg-")
    try:
        src = build_egg(python, dist_dir)
        if not src:
            sys.stderr.write("  构建 egg 失败\n")
            return False
        dst = overwrite_egg(src, site_packages)
        print("  已覆盖: %s" % dst)
        if ensure_pth_entry(site_packages, os.path.basename(src)):
            print("  已更新 easy-install.pth")
    finally:
        shutil.rmtree(dist_dir, ignore_errors=True)
        clean_build_dirs()

    if args.purge_backups:
        print("  已清理 %d 个历史备份" % purge_backups(site_packages))
    if args.no_verify:
        print("  已跳过校验")
        return True

    ok, detail = verify_import(python, site_packages)
    if not ok:
        sys.stderr.write("  import 校验失败: %s\n" % detail)
        return False
    print("  import 来源: %s" % detail)
    diffs = diff_egg_with_source(dst)
    if diffs:
        sys.stderr.write("  内容校验失败，%d 个文件与源码不一致: %s\n"
                         % (len(diffs), ", ".join(diffs[:8])))
        return False
    print("  内容校验通过（%d 个 .py 文件一致）" % len(source_hashes()))
    return True


def check_target(python: str) -> bool:
    """只检查一个目标的已安装 egg 是否为最新源码；返回是否最新。"""
    print("\n=== 目标: %s ===" % python)
    site_packages = get_site_packages(python)
    if not site_packages:
        sys.stderr.write("  无法获取 site-packages\n")
        return False
    egg = find_installed_egg(site_packages)
    if not egg:
        sys.stderr.write("  未安装 duck_utils egg: %s\n" % site_packages)
        return False
    print("  已安装: %s" % egg)
    diffs = diff_egg_with_source(egg)
    if diffs:
        sys.stderr.write("  已过期，%d 个文件与源码不一致: %s\n"
                         % (len(diffs), ", ".join(diffs[:8])))
        return False
    print("  已是最新（%d 个 .py 文件一致）" % len(source_hashes()))
    return True


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """解析命令行参数；-h 由 argparse 无副作用地直接退出。"""
    parser = argparse.ArgumentParser(
        description="更新 duck_utils 已安装包（构建 egg 覆盖，校验源码一致）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--python", action="append", default=None,
                        help="目标 Python 解释器（可重复；默认取项目 venv）")
    parser.add_argument("--system", action="store_true",
                        help="同时更新 PATH 中的系统 Python")
    parser.add_argument("--check", action="store_true",
                        help="只检查已安装 egg 是否为最新源码，不更新")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不改动文件")
    parser.add_argument("--no-verify", action="store_true", help="更新后跳过校验")
    parser.add_argument("--purge-backups", action="store_true", help="清理历史 .bak 备份")
    return parser.parse_args(argv)


def resolve_targets(args: argparse.Namespace) -> List[str]:
    """按参数解析出目标解释器列表并去重。"""
    targets: List[str] = list(args.python or [])
    if not targets:
        venv = find_venv_python()
        if not venv:
            sys.stderr.write("找不到项目虚拟环境 Python，请先运行 python install.py\n")
            return []
        targets.append(venv)
    if args.system:
        system = find_system_python()
        if system:
            targets.append(system)
        else:
            print("未在 PATH 中找到可用的系统 Python，跳过 --system", file=sys.stderr)

    unique: List[str] = []
    seen: Set[str] = set()
    for path in targets:
        key = os.path.realpath(path).lower()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    targets = resolve_targets(args)
    if not targets:
        return 1
    print("仓库: %s" % _REPO_ROOT)
    if args.check:
        failed = [path for path in targets if not check_target(path)]
        action = "检查"
    else:
        failed = [path for path in targets if not update_target(path, args)]
        action = "更新"
    if failed:
        sys.stderr.write("\n%s失败的目标: %s\n" % (action, ", ".join(failed)))
        return 1
    print("\n全部%s完成" % action)
    return 0


if __name__ == "__main__":
    sys.exit(main())
