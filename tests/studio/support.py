"""集成测试用真实的 CIE、Harness 和应用入口，只有执行端是模拟的。"""

import json
import tempfile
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
        self.home = Path(folder.name)
        self.commission, self.matrix, self.grant = (load(self.case, n) for n in ("commission", "matrix", "grant"))

    def studio(self, faults=None, usage=None, **options):
        self.executor = ControlledExecutor(self.home / "controlled", faults, usage)
        harness = Harness(self.home, "local-user", "demo", self.executor)
        self.addCleanup(harness.close)
        return Studio(harness, **options)

    def start(self, studio, run_id="r1", **options):
        return studio.run(run_id, self.commission, self.matrix, self.grant, **options)

    def texts(self):
        """请求号 → 执行端实际收到的全文，每次收到各算一条。"""
        return [(key, text) for key, entry in self.executor.ledger().items() for text in entry["received"]]
