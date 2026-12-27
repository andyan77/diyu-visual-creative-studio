"""Harness：任务执行保障。不依赖 CIE，可单独承担任何获准的执行任务。"""

from harness.core import Harness, Refused
from harness.store import in_repository, owner_project

VERSION = "0.2.0"

__all__ = ["VERSION", "Harness", "Refused", "in_repository", "owner_project"]
