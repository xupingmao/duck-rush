# encoding=utf-8
"""duck-rush 安装元数据 (~/.duck-rush/duck.json) 的读写与结构定义。

把 duck.json 的相关操作集中到 duck_utils, 便于 duck-rush 内其它命令复用,
不再各自用 dict 裸操作。结构由 InstallMeta 类描述, 加载/保存/外部目录管理
等方法都挂在该类上。
"""
import os
import json
from dataclasses import dataclass, field
from typing import List

from duck_utils.os_util import get_duck_rush_home


@dataclass
class InstallMeta:
    """~/.duck-rush/duck.json 的安装元数据。

    version:            元数据格式版本
    install_dir:        用户级安装根目录 (~/.duck-rush)
    bin_dir:            命令包装脚本目录 (~/.duck-rush/bin)
    data_dir:           命令运行时数据根目录 (~/.duck-rush/data)
    python:             虚拟环境 Python 解释器的绝对路径
    src_dir:            duck-rush 源码目录 (仓库内 duck_rush/)
    external_src_dirs:  已登记的外部工具源码目录列表
    external_tools:     已用 `duck add` 单独添加的脚本原始绝对路径列表
                        (不复制, 仅记录原路径以便生成指向它的启动器)
    """

    version: str = "1.0"
    install_dir: str = ""
    bin_dir: str = ""
    data_dir: str = ""
    python: str = ""
    src_dir: str = ""
    external_src_dirs: List[str] = field(default_factory=list)
    external_tools: List[str] = field(default_factory=list)

    @classmethod
    def meta_path(cls) -> str:
        """返回 duck.json 的绝对路径。"""
        return os.path.join(get_duck_rush_home(), "duck.json")

    @classmethod
    def load(cls) -> "InstallMeta":
        """读取 duck.json; 文件不存在或损坏时返回默认值实例。"""
        path = cls.meta_path()
        if not os.path.exists(path):
            return cls()
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            return cls()
        if not isinstance(data, dict):
            return cls()
        return cls(
            version=str(data.get("version", "1.0")),
            install_dir=str(data.get("install_dir", "")),
            bin_dir=str(data.get("bin_dir", "")),
            data_dir=str(data.get("data_dir", "")),
            python=str(data.get("python", "")),
            src_dir=str(data.get("src_dir", "")),
            external_src_dirs=[str(d) for d in (data.get("external_src_dirs") or [])],
            external_tools=[str(p) for p in (data.get("external_tools") or [])],
        )

    def to_dict(self) -> dict:
        """序列化为可写盘的 dict。"""
        return {
            "version": self.version,
            "install_dir": self.install_dir,
            "bin_dir": self.bin_dir,
            "data_dir": self.data_dir,
            "python": self.python,
            "src_dir": self.src_dir,
            "external_src_dirs": list(self.external_src_dirs),
            "external_tools": list(self.external_tools),
        }

    def save(self) -> None:
        """写回 duck.json (父目录不存在则自动创建)。"""
        path = self.meta_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    def add_external_src_dir(self, d: str) -> bool:
        """追加外部工具源码目录 (按绝对路径去重)。

        返回是否发生了新增; 已存在则返回 False。调用方应自行校验目录存在性。
        """
        d = os.path.abspath(os.path.expanduser(d))
        if d in self.external_src_dirs:
            return False
        self.external_src_dirs.append(d)
        return True

    def remove_external_src_dir(self, d: str) -> bool:
        """按绝对路径移除外部工具源码目录 (精确匹配)。

        返回是否真的发生了移除; 未登记则返回 False。调用方应自行处理移除后的
        重新安装(清理 bin 目录下的过期包装脚本)。
        """
        d = os.path.abspath(os.path.expanduser(d))
        if d not in self.external_src_dirs:
            return False
        self.external_src_dirs.remove(d)
        return True

    def get_external_src_dirs(self) -> List[str]:
        """返回已登记且仍然存在的外部工具源码目录。"""
        return [d for d in self.external_src_dirs if os.path.isdir(d)]

    def add_external_tool(self, p: str) -> bool:
        """追加用 `duck add` 单独添加的脚本原始绝对路径 (去重)。

        与 external_src_dirs(整目录)不同, 这里记录的是单个文件, 且不复制文件,
        仅记录其原始路径以便生成指向它的启动器。支持 .py/.sh/.command/.bat/.cmd,
        由 install.py 按扩展名与平台决定启动方式。返回是否新增; 已存在返回 False。
        """
        p = os.path.abspath(os.path.expanduser(p))
        if p in self.external_tools:
            return False
        self.external_tools.append(p)
        return True

    def remove_external_tool(self, p: str) -> bool:
        """按绝对路径移除用 `duck add` 单独添加的脚本原始路径 (精确匹配)。

        返回是否真的发生了移除; 未登记则返回 False。注意: 该方法只移除名单中的
        登记项, 不会删除脚本原始文件(位于仓库/用户自己的目录)。旧版本复制到
        external-tools 的脚本副本由其它的清理逻辑处理。调用方应自行处理移除后的重新安装。
        """
        p = os.path.abspath(os.path.expanduser(p))
        if p not in self.external_tools:
            return False
        self.external_tools.remove(p)
        return True

    def get_external_tools(self) -> List[str]:
        """返回已登记且仍然存在的外部工具脚本原始路径。"""
        return [p for p in self.external_tools if os.path.isfile(p)]
