"""应用入口：指挥 CIE 规划、表达任务、提交 Harness 执行并汇总结果。"""

from importlib import import_module

VERSION = "1.3.0"
# 一起验过的版本，差一点也不收。
NEEDS = {"contracts": "1.3.0", "cie": "1.3.0", "harness": "1.3.0"}
for _name, _version in NEEDS.items():
    if (_found := import_module(_name).VERSION) != _version:
        raise ImportError(f"studio {VERSION} 只和 {_name} {_version} 一起验过，现在装的是 {_found}。请换成同一份交付里的包")

from studio.app import Studio

__all__ = ["VERSION", "Studio"]
