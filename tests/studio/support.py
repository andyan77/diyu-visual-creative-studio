"""集成测试用真实的 CIE、Harness 和应用入口，只有执行端是模拟的。"""

import json
import tempfile
import time
import unittest
from pathlib import Path

from harness import Harness
from harness.controlled import ControlledExecutor
from studio import Studio

CASES = Path(__file__).resolve().parent.parent / "cases"


def load(case, name):
    return json.loads((CASES / case / f"{name}.json").read_text(encoding="utf-8"))


class StudioCase(unittest.TestCase):
    case = ""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home, self.sessions = Path(folder.name), []
        self.addCleanup(self.settle)
        self.commission, self.grant = (load(self.case, n) for n in ("commission", "grant"))
        # 由 prepare 写矩阵的样例没有现成的矩阵。
        self.matrix, self.replies = (load(self.case, n) if (CASES / self.case / f"{n}.json").exists() else {} for n in ("matrix", "replies"))

    def settle(self):
        """等后台线程都写完，再清理目录。"""
        end = time.monotonic() + 5
        while any(harness._sending for harness in self.sessions):
            self.assertLess(time.monotonic(), end, "后台执行没有结束")
            time.sleep(0.01)

    def studio(self, faults=None, usage=None, **options):
        self.executor = ControlledExecutor(self.home / "controlled", faults, usage, self.replies)
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], self.executor))
        return Studio(self.sessions[-1], **options)

    def start(self, studio, run_id="r1", **options):
        return studio.run(run_id, self.commission, self.matrix, self.grant, **options)

    def texts(self):
        """请求号 → 执行端实际收到的全文，每次收到各算一条。"""
        return [(key, text) for key, entry in self.executor.ledger().items() for text in entry["received"]]
