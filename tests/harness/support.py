"""Harness 独用时的最小输入。导入路径里只有 contracts 和 harness。"""

import tempfile
import threading
import time
import unittest
from pathlib import Path

from contracts.execution import Capabilities, Receipt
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


class Gate:
    """受理后停住，直到放行。用来观察在途状态。"""

    name = "controlled"

    def __init__(self, cancel=True, lookup=False):
        self.capabilities = Capabilities(idempotent=False, lookup=lookup, cancel=cancel)
        self.arrived, self.release, self.sent = threading.Event(), threading.Event(), []

    def send(self, request, timeout_s, accepting):
        with accepting():
            self.sent.append(request.request_id)
        self.arrived.set()
        self.release.wait(5)
        return Receipt("completed", '[{"title": "短", "why": "短"}]', {"fee": 0})

    def lookup(self, request_id):
        return None if self.sent else Receipt("not_accepted")

    def cancel(self, request_id):
        return Receipt("cancelled")


# 在独立进程中执行到指定时刻后立即退出：before 登记后未发，between 已登记发出但未到达，
# arrived 已到达但未收下，running 已收下还没有结果，after 已受理完成。
CRASH = """
import json, os, sys, threading
sys.path[:0] = json.loads(sys.argv[1])
from support import task, grant
from harness import Harness
from harness.controlled import ControlledExecutor
home, moment = sys.argv[2], sys.argv[3]
executor = ControlledExecutor(home + "/controlled", {"标题": "crash"} if moment == "after" else None)
harness = Harness(home, "me", "p", executor, lambda: 1000.0)
harness.open_run("r1", "standalone", grant())
if moment == "before":
    harness._dispatch = lambda run, request_id: os._exit(9)
if moment == "between":
    threading.Thread.start = lambda self: os._exit(9)
if moment == "arrived":
    save, saved = executor._save, []
    executor._save = lambda *given: os._exit(9) if saved else saved.append(save(*given))
if moment == "running":
    executor._answer = lambda *given: os._exit(9)
harness.submit(task())
"""


def until(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.01)
    return condition()


class HarnessCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home, self.clock, self.sessions = Path(folder.name), Clock(), []
        self.addCleanup(self.settle)

    def settle(self):
        """放行还停着的执行，等后台线程都写完，再清理目录。"""
        for harness in self.sessions:
            if isinstance(harness.executor, Gate):
                harness.executor.release.set()
        self.assertTrue(until(lambda: not any(harness._sending for harness in self.sessions)))

    def open(self, run_id="r1", faults=None, usage=None, executor=None, project="p", **changes):
        """登记一个独用运行，返回绑定可控端的 Harness。"""
        harness = self.attach(faults, usage, executor, project)
        harness.open_run(run_id, "standalone", grant(project=project, **changes))
        return harness

    def attach(self, faults=None, usage=None, executor=None, project="p"):
        """像重启后一样重新接上同一数据目录。"""
        self.executor = executor or ControlledExecutor(self.home / "controlled", faults, usage)
        self.sessions.append(Harness(self.home, "me", project, self.executor, self.clock))
        return self.sessions[-1]

    def received(self):
        """执行端实际收到的次数。"""
        return sum(len(entry["received"]) for entry in self.executor.ledger().values())
