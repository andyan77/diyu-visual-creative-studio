"""并发、中断、超时、撤权与迟到结果交错时，不重复发送、不超限、不虚报。"""

import json
import subprocess
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from support import CRASH, Gate, HarnessCase, grant, task

from contracts.execution import Receipt


def until(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.01)
    return condition()


class RevokeTest(HarnessCase):
    def test_revocation_after_commit_but_before_arrival_reaches_nobody(self):
        """已登记发出、尚未到达执行端时撤权并确认取消：执行端不得再收下。"""
        harness, other = self.open(), self.attach()
        deliver = harness.executor.send

        def revoke_first(request, timeout_s):
            self.assertEqual(other.revoke("r1", "me", "停止")["positions"][0]["state"], "cancelled")
            return deliver(request, timeout_s)

        with mock.patch.object(harness.executor, "send", revoke_first):
            done = harness.submit(task())
        self.assertEqual((done["request"]["state"], self.received()), ("cancelled", 0))
        self.assertEqual(done["balance"]["calls"], 4)


class TwoRecoverersTest(HarnessCase):
    """进程在登记发出后、到达执行端前中断，两个会话同时恢复。"""

    def setUp(self):
        super().setUp()
        done = subprocess.run(
            [sys.executable, "-I", "-B", "-c", CRASH, json.dumps(sys.path), str(self.home), "between"],
            capture_output=True, text=True,
        )
        self.assertEqual(done.returncode, 9, done.stderr)
        self.gate = Gate(lookup=True)
        self.first, self.second = self.attach(executor=self.gate), self.attach(executor=self.gate)

    def race(self, target, name, result):
        """第二个恢复者在 target.name 处取得旧结论后停住，让第一个恢复者先重试并在途。"""
        with ThreadPoolExecutor() as pool:
            running = []

            def stale(*_):
                if not running:
                    running.append(pool.submit(self.first.resume, "r1"))
                    self.assertTrue(self.gate.arrived.wait(5))
                return result

            with mock.patch.object(target, name, stale):
                seen = self.second.resume("r1")
            self.assertEqual(seen["positions"][0]["state"], "sent")
            self.assertEqual(seen["balance"]["calls"], 3)
            self.gate.release.set()
            self.assertEqual(running[0].result()["positions"][0]["state"], "received")
        self.assertEqual(len(self.gate.sent), 1)

    def test_stale_rejection_does_not_touch_the_new_attempt(self):
        second = Gate(lookup=True)
        self.second.executor = second
        self.race(second, "lookup", Receipt("not_accepted"))
        self.assertEqual(second.sent, [])

    def test_stale_liveness_does_not_touch_the_new_attempt(self):
        self.race(self.second.store, "alive", False)


class HardLimitTest(HarnessCase):
    def test_overtime_is_stopped_at_the_limit(self):
        """时长是硬限：到时先请执行端停止，确认停止后才释放并发。"""
        harness = self.open(faults={"标题": "slow"}, request_timeout_s=1, concurrency=1)
        done = harness.submit(task())["request"]
        self.assertEqual(done["state"], "failed")
        self.assertIn("已确认停止", done["note"])
        self.assertEqual(harness.submit(task("t2", "把正文改短"))["request"]["state"], "received")

    def test_unconfirmed_execution_keeps_its_slot_and_late_result_is_not_adopted(self):
        gate = Gate(cancel=False)
        harness = self.open(executor=gate, request_timeout_s=1, reconcile_s=0, concurrency=1, limits={"calls": 5, "fee": 9})
        first = harness.submit(task(cost={"fee": 4}))["request"]
        self.assertEqual(first["state"], "unknown")
        self.assertEqual(harness.resume("r1")["positions"][0]["state"], "unresolved")
        self.assertIn("并发上限 1", harness.submit(task("t2"))["reason"])

        gate.release.set()
        self.assertTrue(until(lambda: harness.balance("r1")["fee"] == 9))
        late = harness.query("r1", first["request_id"])
        self.assertEqual((late["request"]["state"], late["position"]["items"]), ("unresolved", []))
        self.assertIsNotNone(late["request"]["raw"])
        self.assertIn("请用户决定", late["position"]["next"])
        self.assertEqual(harness.submit(task("t2"))["request"]["state"], "received")

    def test_user_decision_frees_the_slot(self):
        gate = Gate(cancel=False)
        harness = self.open(executor=gate, request_timeout_s=1, reconcile_s=0, concurrency=1)
        first = harness.submit(task())["request"]["request_id"]
        harness.resume("r1")
        gate.release.set()
        decision = {"choice": "reexecute", "by": "me", "basis": "接受可能重复扣费"}
        self.assertEqual(harness.resume("r1", first, decision)["request"]["state"], "received")

    def test_decision_first_stops_what_may_still_be_running(self):
        """结果不明时用户决定放弃：先请执行端停止，确认后不再计费。"""
        gate = Gate(cancel=False)
        harness = self.open(executor=gate, request_timeout_s=1, reconcile_s=0, limits={"calls": 5, "fee": 9})
        first = harness.submit(task(cost={"fee": 4}))["request"]["request_id"]
        harness.resume("r1")
        gate.capabilities = Gate(cancel=True).capabilities
        done = harness.resume("r1", first, {"choice": "abandon", "by": "me", "basis": "不要了"})
        self.assertEqual((done["request"]["state"], done["request"]["running"]), ("abandoned", False))
        self.assertEqual(done["balance"], {"calls": 4, "fee": 9})
        gate.release.set()

    def test_every_send_counts_even_if_rejected(self):
        """次数是硬限：未受理也算一次执行，其他资源照常释放。"""
        harness = self.open(faults={"标题": "reject"}, limits={"calls": 1, "fee": 3})
        done = harness.submit(task(cost={"fee": 3}))
        self.assertEqual(done["balance"], {"calls": 0, "fee": 3})
        after = harness.resume("r1")
        self.assertEqual(after["refused"][0]["status"], "LIMIT")
        self.assertEqual((after["positions"][0]["requests"][0]["attempts"], self.received()), (1, 0))


class EntryTest(HarnessCase):
    def test_gap_filling_cannot_ask_for_more_than_the_gap(self):
        two = {"items": 2, "fields": ["title", "why"]}
        harness = self.open(faults={"标题": "partial"})
        first = harness.submit(task(returns=two))["request"]["request_id"]
        again = {"predecessor": first, "reason": "fill_gap"}
        refused = harness.submit(task(returns=two), again)
        self.assertEqual((refused["status"], self.received()), ("INVALID_INPUT", 1))
        done = harness.submit(task(returns={**two, "items": 1}), again)
        self.assertEqual((len(done["position"]["items"]), done["position"]["complete"]), (2, True))

    def test_repeated_submit_waits_for_the_same_result(self):
        gate = Gate()
        harness, other = self.open(executor=gate), self.attach(executor=gate)
        with ThreadPoolExecutor() as pool:
            first = pool.submit(harness.submit, task())
            gate.arrived.wait(5)
            repeats = [pool.submit(h.submit, task()) for h in (harness, other)]
            time.sleep(0.2)
            self.assertFalse(any(r.done() for r in repeats))
            gate.release.set()
            answers = [r.result() for r in (first, *repeats)]
        self.assertEqual({a["request"]["state"] for a in answers}, {"received"})
        self.assertEqual(len(gate.sent), 1)

    def test_unknown_request_is_not_found(self):
        harness = self.open()
        harness.open_run("r2", "standalone", grant())
        elsewhere = harness.submit(task(run_id="r2"))["request"]["request_id"]
        for request in ("R-typo", elsewhere):
            self.assertEqual(harness.query("r1", request)["status"], "NOT_FOUND")
            self.assertEqual(harness.resume("r1", request)["status"], "NOT_FOUND")
            self.assertEqual(harness.revoke("r1", "me", "x", request)["status"], "NOT_FOUND")

    def test_run_appears_only_with_all_its_inputs(self):
        harness, keep, calls = self.attach(), self.attach().store.keep, []

        def interrupted(text):
            calls.append(text)
            if len(calls) == 2:
                raise OSError("中断")
            return keep(text)

        inputs = {"commission": {"a": 1}, "spec": {"b": 2}}
        with mock.patch.object(harness.store, "keep", interrupted), self.assertRaises(OSError):
            harness.open_run("r1", "standalone", grant(), inputs)
        self.assertEqual(harness.query("r1")["status"], "NOT_FOUND")
        harness.open_run("r1", "standalone", grant(), inputs)
        self.assertEqual(harness.recorded("r1", "input"), inputs)


if __name__ == "__main__":
    unittest.main()
