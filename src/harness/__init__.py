"""Harness：任务执行保障。不依赖 CIE，可单独承担任何获准的执行任务。"""

from importlib import import_module

VERSION = "1.1.0"
# 一起验过的版本，差一点也不收。
NEEDS = {"contracts": "1.0.0"}
for _name, _version in NEEDS.items():
    if (_found := import_module(_name).VERSION) != _version:
        raise ImportError(f"harness {VERSION} 只和 {_name} {_version} 一起验过，现在装的是 {_found}。请换成同一份交付里的包")

from harness.core import Harness, Moved, Refused
from harness.store import in_repository, owner_project

__all__ = ["VERSION", "Harness", "Moved", "Refused", "in_repository", "owner_project"]
