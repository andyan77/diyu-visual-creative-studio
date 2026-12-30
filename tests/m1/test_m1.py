"""M1 前置验收命令自己。五种失真由命令每次真的做一遍，这里只核命令行、清单和几条比对规则。"""

import copy
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import m1  # noqa: E402

SPEC = m1.read(m1.FROZEN)


class Frozen(unittest.TestCase):
    def test_every_named_defect_is_registered(self):
        known = {item["id"] for item in m1.read(m1.INTAKE / "known.json")}
        self.assertLessEqual({item["id"] for case in SPEC["cases"] for item in case["known"]}, known)

    def test_a_shorter_or_repeated_list_does_not_pass(self):
        """删掉一个反例，或用重复的补足数目，都不能照剩下的算通过。"""
        found = {"cases": [], "errors": [], "files": SPEC["files"], "trials": []}
        for errors in (SPEC["errors"][1:], [*SPEC["errors"][1:], SPEC["errors"][1]]):
            rows, state = m1.concluded(found, {**SPEC, "errors": errors})
            self.assertIn("清单", [row["kind"] for row in rows])
            self.assertNotEqual(state, "pass")
        self.assertNotIn("清单", [row["kind"] for row in m1.concluded(found, SPEC)[0]])

    def test_nothing_is_not_a_pass(self):
        self.assertEqual((m1.worst([]), m1.worst(["pass", "lack"]), m1.worst(["lack", "fail"])), ("lack", "lack", "fail"))


class Compare(unittest.TestCase):
    def test_each_field_of_each_requirement_is_compared(self):
        want = next(case for case in SPEC["cases"] if case["id"] == "改版")["want"]["requirements"]
        self.assertEqual(m1.listed("M1 输出", "", want, want), [])
        for n, item in enumerate(want):
            for field in m1.ROW:
                if item.get(field) is None:
                    continue
                got = copy.deepcopy(want)
                got[n][field] = "别的"
                with self.subTest(id=item["id"], field=field):
                    self.assertEqual([(one["object"], one["field"], one["due"], one["got"]) for one in m1.listed("M1 输出", "", want, got)], [(item["text"], field, item[field], "别的")])


class Command(unittest.TestCase):
    def test_wrong_usage_has_its_own_code(self):
        done = subprocess.run([sys.executable, "-B", str(ROOT / "tools" / "m1.py"), "--no-such"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 64)


if __name__ == "__main__":
    unittest.main()
