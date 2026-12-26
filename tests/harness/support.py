"""Harness 独用时的最小输入。导入路径里只有 contracts 和 harness。"""

import tempfile
import unittest
from pathlib import Path

from harness import Harness
from harness.controlled import ControlledExecutor


def grant(**changes):
    return {
        "schema": "grant/1", "id": "g1", "operator": "me", "project": "p", "uses": ["text_task"],
        "limits": {"calls": 5}, "concurrency": 2, "request_timeout_s": 5, "reconcile_s": 60, "valid_s": 3600,
        **changes,
    }


def task(name="t1", text="把标题改短", **changes):
    return {
        "schema": "execution-task/1", "run_id": "r1", "project": "p", "operator": "me", "grant_id": "g1",
        "use": "text_task", "executor": "controlled", "task_id": name, "version": "1", "slot": "s1",
        "segments": [{"source": "brief", "text": text}], "visible": ["brief"], "must_carry": [text],
        "returns": {"items": 1, "fields": ["title"]}, **changes,
    }


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class HarnessCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home, self.clock = Path(folder.name), Clock()

    def open(self, run_id="r1", faults=None, usage=None, executor=None, project="p", **changes):
        """登记一个独用运行，返回绑定可控端的 Harness。"""
        harness = self.attach(faults, usage, executor, project)
        harness.open_run(run_id, "standalone", grant(project=project, **changes))
        return harness

    def attach(self, faults=None, usage=None, executor=None, project="p"):
        """像重启后一样重新接上同一数据目录。"""
        self.executor = executor or ControlledExecutor(self.home / "controlled", faults, usage)
        harness = Harness(self.home, "me", project, self.executor, self.clock)
        self.addCleanup(harness.close)
        return harness

    def received(self):
        """执行端实际收到的次数。"""
        return sum(len(entry["received"]) for entry in self.executor.ledger().values())
