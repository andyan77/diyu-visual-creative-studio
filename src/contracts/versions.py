"""实际装载的各个包是哪一版：声明的版本号，加上全部源文件的内容摘要。从目录还是从压缩包导入，结果都一样。"""

from __future__ import annotations

import functools
import hashlib
import importlib
from importlib import resources


@functools.cache
def loaded(package: str) -> dict[str, str]:
    """内容改了而忘了改版本号，摘要也会不同。"""
    found = hashlib.sha256()
    for item in sorted(resources.files(package).iterdir(), key=lambda item: item.name):
        if item.name.endswith((".py", ".html")):
            found.update(f"{item.name}\n".encode() + item.read_bytes() + b"\0")
    return {"version": importlib.import_module(package).VERSION, "digest": found.hexdigest()}
