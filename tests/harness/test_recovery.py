"""H04、H06～H09：回执异常、部分返回、中断恢复与再执行。"""

import json
import sqlite3
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from support import HarnessCase, task
from test_dispatch import Gate

from contracts.execution import Receipt

SCRIPT = """
import json, os, sys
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
harness.submit(task())
"""


def again(done, reason):
    return {"predecessor": done["request"]["request_id"], "reason": reason}


class ReturnTest(HarnessCase):
    def test_partial_return_keeps_complete_items(self):
        harness = self.open(faults={"标题": "partial"})
        two = {"items": 2, "fields": ["title", "why"]}
        first = harness.submit(task(returns=two))
        self.assertEqual(first["request"]["state"], "partial")
        self.assertEqual(len(first["position"]["items"]), 1)
        self.assertEqual(first["request"]["result"]["incomplete"][0]["reason"], "缺少 why")
        self.assertIn("why", first["request"]["raw"])

    def test_unreadable_return_is_kept_for_checking(self):
        done = self.open(faults={"标题": "garbled"}).submit(task())
        self.assertEqual((done["request"]["state"], done["position"]["items"]), ("partial", []))
        self.assertTrue(done["request"]["raw"].startswith("[{"))
        self.assertIn("保留原件待核", done["request"]["result"]["incomplete"][0]["reason"])

    def test_failure_is_charged_and_can_be_redone(self):
        harness = self.open(faults={"标题": "fail"})
        first = harness.submit(task())
        self.assertEqual((first["request"]["state"], first["balance"]), ("failed", {"calls": 4}))
        second = harness.submit(task(), again(first, "user_request"))
        self.assertEqual((second["request"]["state"], second["balance"]), ("received", {"calls": 3}))

    def test_r6_undelivered_content_voids_the_return(self):
        """R6：执行端只收到一半。原返保留但不采用，以它为前序再执行，成本照计。"""
        harness = self.open(faults={"标题": "truncate"})
        first = harness.submit(task())
        self.assertEqual(first["request"]["visibility"], "mismatch")
        self.assertEqual(first["position"]["items"], [])
        self.assertIsNotNone(first["request"]["raw"])
        second = harness.submit(task(text="把标题改短，保留品牌名"), again(first, "packaging_error"))
        self.assertNotEqual(second["request"]["request_id"], first["request"]["request_id"])
        self.assertEqual([item["request_id"] for item in second["position"]["items"]], [second["request"]["request_id"]])
        self.assertEqual(len(second["position"]["requests"]), 2)
        self.assertEqual(second["balance"], {"calls": 3})

    def test_failed_redo_keeps_the_earlier_result(self):
        harness = self.open()
        first = harness.submit(task())
        self.executor.faults["标题"] = "fail"
        second = harness.submit(task(), again(first, "user_request"))
        self.assertEqual(second["request"]["state"], "failed")
        self.assertEqual(second["position"]["items"][0]["request_id"], first["request"]["request_id"])


class RecoveryTest(HarnessCase):
    def crash(self, moment):
        paths = json.dumps(sys.path)
        done = subprocess.run([sys.executable, "-I", "-B", "-c", SCRIPT, paths, str(self.home), moment], capture_output=True, text=True)
        self.assertEqual(done.returncode, 9, done.stderr)
        return self.attach()

    def test_process_killed_before_sending(self):
        harness = self.crash("before")
        self.assertEqual(harness.query("r1")["positions"][0]["state"], "reserved")
        self.assertEqual(self.received(), 0)
        self.assertEqual(harness.resume("r1")["positions"][0]["state"], "received")
        self.assertEqual(harness.resume("r1")["balance"], {"calls": 4})
        self.assertEqual(self.received(), 1)

    def test_process_killed_after_acceptance(self):
        harness = self.crash("after")
        self.assertEqual(harness.query("r1")["positions"][0]["state"], "sent")
        done = harness.resume("r1")
        self.assertEqual(done["positions"][0]["state"], "received")
        self.assertEqual(len(done["positions"][0]["items"]), 1)
        self.assertEqual((self.received(), done["balance"]), (1, {"calls": 4}))

    def test_running_request_is_left_alone_by_resume(self):
        gate = Gate()
        harness = self.open(executor=gate)
        other = self.attach(executor=gate)
        with ThreadPoolExecutor() as pool:
            running = pool.submit(harness.submit, task())
            gate.arrived.wait(5)
            self.assertEqual(other.resume("r1")["positions"][0]["state"], "sent")
            gate.release.set()
            self.assertEqual(running.result()["request"]["state"], "received")
        self.assertEqual(len(gate.sent), 1)

    def test_confirmed_rejection_is_released_and_retried_with_same_identity(self):
        harness = self.open(faults={"标题": "reject"})
        first = harness.submit(task())
        self.assertEqual((first["request"]["state"], first["balance"]), ("not_accepted", {"calls": 5}))
        done = harness.resume("r1", first["request"]["request_id"])
        self.assertEqual((done["request"]["state"], done["request"]["attempts"]), ("received", 2))
        self.assertEqual((self.received(), done["balance"]), (1, {"calls": 4}))

    def test_retries_stop_at_the_limit(self):
        harness = self.open(faults={"标题": "reject"})
        harness.submit(task())
        for _ in range(4):
            self.executor.faults["标题"] = "reject"
            last = harness.resume("r1")
        self.assertEqual(last["positions"][0]["requests"][0]["attempts"], 3)
        self.assertEqual(last["refused"][0]["status"], "LIMIT")

    def test_timeout_is_unknown_and_late_result_is_kept(self):
        harness = self.open(faults={"标题": "slow"}, request_timeout_s=1)
        done = harness.submit(task())
        self.assertEqual(done["request"]["state"], "unknown")
        self.assertEqual(done["balance"], {"calls": 4})
        self.assertEqual(harness.submit(task())["request"]["state"], "unknown")
        for _ in range(50):
            if harness.query("r1")["positions"][0]["state"] == "received":
                break
            time.sleep(0.1)
        self.assertEqual(harness.query("r1")["positions"][0]["state"], "received")
        self.assertEqual(self.received(), 1)

    def test_answer_found_after_the_deadline_corrects_the_bill(self):
        harness = self.open(faults={"标题": "blind"}, usage={"fee": 1}, limits={"calls": 5, "fee": 9})
        first = harness.submit(task(cost={"fee": 4}))["request"]["request_id"]
        self.clock.now += 60
        self.assertEqual(harness.resume("r1")["positions"][0]["state"], "unresolved")
        self.assertEqual(harness.balance("r1"), {"calls": 4, "fee": 5})
        path = self.executor.folder / f"{first}.json"
        path.write_text(path.read_text(encoding="utf-8").replace('"hidden": true', '"hidden": false'), encoding="utf-8")
        done = harness.resume("r1")
        self.assertEqual((done["positions"][0]["state"], done["balance"]), ("received", {"calls": 4, "fee": 8}))

    def test_result_arriving_at_the_deadline_is_not_overwritten(self):
        harness = self.open(faults={"标题": "blind"})
        first = harness.submit(task())["request"]["request_id"]
        late = Receipt("completed", '[{"title": "短"}]', {"calls": 1})

        def deliver():
            harness.clock = self.clock
            harness._receive(harness._run("r1"), first, late)
            return self.clock.now + 60

        harness.clock = deliver
        self.assertEqual(harness.resume("r1")["positions"][0]["state"], "received")

    def test_newer_data_format_is_left_untouched(self):
        self.open().close()
        db = sqlite3.connect(self.home / "harness.sqlite3")
        self.addCleanup(db.close)
        db.execute("PRAGMA user_version = 9")
        with self.assertRaisesRegex(RuntimeError, "数据格式版本 9 不受支持"):
            self.attach()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)

    def test_damaged_original_is_reported_not_returned(self):
        harness = self.open()
        done = harness.submit(task())["request"]
        (self.home / "originals" / done["raw_ref"]).write_text("被改过", encoding="utf-8")
        with self.assertRaisesRegex(OSError, "校验值不符"):
            harness.query("r1", done["request_id"])


class RedoTest(HarnessCase):
    def test_r9_unknown_predecessor_and_used_up_attempts(self):
        """R9：前序不明先对账；首发后已再执行两次，须由用户决定才可再来一次。"""
        harness = self.open(faults={"标题": "lost"}, limits={"calls": 9})
        first = harness.submit(task())
        blocked = harness.submit(task(), again(first, "user_request"))
        self.assertEqual(blocked["status"], "CONFLICT")
        self.assertEqual(self.received(), 1)
        harness.resume("r1")
        second = harness.submit(task(), again(first, "user_request"))
        third = harness.submit(task(), again(second, "user_request"))
        self.assertEqual(self.received(), 3)
        self.assertEqual(harness.submit(task(), again(third, "user_request"))["status"], "LIMIT")
        decision = {"choice": "reexecute", "by": "me", "basis": "还想再看一版"}
        fourth = harness.resume("r1", third["request"]["request_id"], decision)
        self.assertEqual(fourth["request"]["predecessor"], third["request"]["request_id"])
        self.assertEqual(self.received(), 4)
        self.assertEqual(harness.submit(task(), again(fourth, "user_request"))["status"], "LIMIT")

    def test_only_gap_filling_asks_for_less(self):
        """两项缺一：补缺只要一项，整份重出和组包修正都要两项。"""
        two = {"items": 2, "fields": ["title", "why"]}
        harness = self.open(faults={"标题": "partial"})
        first = harness.submit(task(returns=two))["request"]["request_id"]
        wanted = {r: harness.follow_up("r1", first, r).returns.items for r in ("fill_gap", "user_request", "packaging_error")}
        self.assertEqual(wanted, {"fill_gap": 1, "user_request": 2, "packaging_error": 2})
        self.executor.faults["标题"] = "fail"
        second = harness.submit(harness.follow_up("r1", first, "fill_gap"), {"predecessor": first, "reason": "fill_gap"})
        second = second["request"]["request_id"]
        self.assertEqual(harness.follow_up("r1", second, "fill_gap").returns.items, 1)
        self.assertEqual(harness.follow_up("r1", second, "user_request").returns.items, 2)

    def test_gap_of_an_undelivered_task_is_not_patched(self):
        harness = self.open(faults={"标题": "truncate"})
        first = harness.submit(task())
        self.assertEqual(harness.submit(task(), again(first, "fill_gap"))["status"], "CONFLICT")

    def test_each_request_is_followed_once_and_in_place(self):
        harness = self.open()
        first = harness.submit(task())
        second = harness.submit(task(), again(first, "user_request"))
        self.assertEqual(harness.submit(task(), again(first, "user_request"))["request"]["request_id"],
                         second["request"]["request_id"])
        self.assertEqual(harness.submit(task(text="另一版"), again(first, "user_request"))["status"], "CONFLICT")
        self.assertEqual(harness.submit(task("t2"), again(first, "user_request"))["status"], "INVALID_INPUT")
        self.assertEqual(harness.submit(task(), again(second, "fill_gap"))["reason"], "前序没有缺项")
        self.assertEqual(self.received(), 2)


if __name__ == "__main__":
    unittest.main()
