"""锁定工程实施方案第 2.4 节第 2、3、5 条。第 4 条在集成测试中。"""

import os
import sqlite3
import unittest
from contextlib import contextmanager
from unittest import mock

from support import HarnessCase, task

TWO = {"items": 2, "fields": ["title", "why"]}


class DecidedRulesTest(HarnessCase):
    def test_rule_2_run_id_is_enough_and_gaps_are_filled_by_reexecution(self):
        """只凭运行 ID 能查询和恢复，并得到缺项该以谁为前序；补缺经 submit 再执行。"""
        self.open(faults={"标题": "partial"}).submit(task(returns=TWO))
        harness = self.attach()
        found = harness.query("r1")["positions"][0]
        resumed = harness.resume("r1")["positions"][0]
        self.assertEqual(resumed, found)
        self.assertEqual((found["state"], len(found["items"])), ("partial", 1))
        first = found["requests"][-1]["request_id"]
        self.assertIn(first, found["next"])

        done = harness.submit(harness.follow_up("r1", first, "fill_gap"), {"predecessor": first, "reason": "fill_gap"})
        self.assertEqual(done["request"]["predecessor"], first)
        self.assertEqual(done["request"]["task"]["returns"]["items"], 1)
        self.assertEqual([item["request_id"] for item in done["position"]["items"]], [first, done["request"]["request_id"]])
        self.assertEqual(self.received(), 2)

    def test_rule_3_unresolved_position_waits_for_the_user(self):
        """到截止仍查不清就停住；放弃不再发送，接受可能重复扣费只多执行一次。"""
        # 两笔都没有核实停止，一直各占一个并发，第三个留给用户决定后的再执行。
        harness = self.open(faults={"标题": "blind", "正文": "blind"}, concurrency=3)
        kept = harness.submit(task())["request"]["request_id"]
        dropped = harness.submit(task("t2", "把正文改短"))["request"]["request_id"]
        redo = {"choice": "reexecute", "by": "me", "basis": "接受可能重复扣费"}
        self.assertEqual({p["state"] for p in harness.resume("r1")["positions"]}, {"unknown"})
        self.assertEqual(harness.resume("r1", kept, redo)["status"], "CONFLICT")

        self.clock.now += 60
        stopped = harness.resume("r1")
        self.assertEqual({p["state"] for p in stopped["positions"]}, {"unresolved"})
        self.assertEqual(stopped["balance"], {"calls": 3})
        self.assertTrue(all("请用户决定" in p["next"] for p in stopped["positions"]))
        again = {"predecessor": kept, "reason": "user_request"}
        self.assertEqual(harness.submit(task(), again)["status"], "LIMIT")
        self.assertEqual(harness.resume("r1", kept, {**redo, "by": "执行端"})["status"], "DENIED")
        self.assertEqual(self.received(), 2)

        first = harness.resume("r1", kept, redo)
        repeated = harness.resume("r1", kept, redo)
        self.assertEqual(first["request"]["request_id"], repeated["request"]["request_id"])
        self.assertEqual(first["position"]["state"], "received")
        given_up = harness.resume("r1", dropped, {"choice": "abandon", "by": "me", "basis": "不要了"})
        self.assertEqual(given_up["position"]["state"], "abandoned")
        self.assertEqual(harness.resume("r1", dropped, redo)["status"], "CONFLICT")
        harness.resume("r1")
        self.assertEqual((self.received(), harness.balance("r1")), (3, {"calls": 2}))

    def test_rule_5_originals_are_saved_and_checked_before_registration(self):
        """每次提交数据库时，库里的每个引用都已能读回同一份原件；原件写不成就不登记。"""
        harness = self.open()
        write = harness.store.write

        @contextmanager
        def checked():
            with write() as db:
                yield db
                refs = [row[0] for row in db.execute("SELECT ref FROM records")]
                for row in db.execute("SELECT task_ref, sent_ref, raw_ref FROM requests"):
                    refs += [ref for ref in row if ref]
                for ref in refs:
                    harness.store.fetch(ref)

        with mock.patch.object(harness.store, "write", checked):
            harness.record("r1", "input", "brief", {"text": "原委托"})
            self.assertEqual(harness.submit(task())["request"]["state"], "received")

        replace, calls = os.replace, []

        def full_disk(source, target):
            if "originals" in str(target):
                calls.append(target)
                if len(calls) == 3:  # 任务、全文之后，轮到原返
                    raise OSError("磁盘已满")
            replace(source, target)

        with mock.patch("os.replace", full_disk):
            broken = harness.submit(task("t2", "把正文改短"))["request"]
        self.assertEqual((broken["state"], broken["raw_ref"]), ("unknown", None))
        db = sqlite3.connect(self.home / "harness.sqlite3")
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM requests WHERE raw_ref IS NULL").fetchone()[0], 1)
        self.assertEqual(harness.resume("r1")["positions"][1]["state"], "received")
        self.assertEqual(self.received(), 2)


if __name__ == "__main__":
    unittest.main()
