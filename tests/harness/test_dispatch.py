"""H01～H05、H09：绑定、授权、组包、额度与防重复。"""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest import mock

from support import Gate, HarnessCase, grant, task

from contracts.codec import parse
from contracts.execution import ExecutionTask
from harness import Harness, Refused
from harness.controlled import ControlledExecutor


class BindingTest(HarnessCase):
    def test_wrong_input_is_refused_before_anything_is_registered(self):
        harness = self.open()
        source = {"plan_ref": "x", "batch": "b1", "opportunity": "o1", "task_ref": "x"}
        cases = [
            ("NOT_FOUND", task(run_id="r9")),
            ("DENIED", task(project="other")),
            ("DENIED", task(operator="someone")),
            ("DENIED", task(grant_id="g9")),
            ("DENIED", task(use="ideation")),
            ("UNSUPPORTED", task(use="preview")),
            ("UNSUPPORTED", task(use="production")),
            ("UNSUPPORTED", task(executor="codex")),
            ("INVALID_INPUT", task(source=source)),
            ("INVALID_INPUT", task(cost={"calls": 0})),
            ("INVALID_INPUT", task("a/b")),
            ("INVALID_INPUT", task(unknown=1)),
            ("INVALID_INPUT", task(segments=[{"source": "brief", "text": "把标题改短"}, {"source": "r2/answer", "text": "别的分支的答案"}])),
            ("INVALID_INPUT", task(visible=["brief", "photo"])),
            ("INVALID_INPUT", task(must_carry=["必须保留品牌名"])),
        ]
        for status, bad in cases:
            with self.subTest(status=status, bad=bad):
                self.assertEqual(harness.submit(bad)["status"], status)
        self.assertEqual(harness.query("r1")["positions"], [])
        self.assertEqual(self.received(), 0)

    def test_search_run_needs_a_saved_plan(self):
        harness = self.attach()
        harness.open_run("s1", "search", grant())
        self.assertIn("缺少计划关联", harness.submit(task(run_id="s1"))["reason"])
        source = {"plan_ref": "0" * 64, "batch": "b1", "opportunity": "o1", "task_ref": "x"}
        self.assertIn("不是本次运行已保存的计划", harness.submit(task(run_id="s1", source=source))["reason"])

    def test_projects_and_operators_do_not_see_each_other(self):
        harness = self.open()
        request = harness.submit(task())["request"]["request_id"]
        other = Harness(self.home, "me", "p2", self.executor, self.clock)
        stranger = Harness(self.home, "someone", "p", self.executor, self.clock)
        for outsider in (other, stranger):
            self.assertEqual(outsider.query("r1", request)["status"], "NOT_FOUND")
            self.assertEqual(outsider.resume("r1")["status"], "NOT_FOUND")
            self.assertEqual(outsider.revoke("r1", outsider.operator, "x")["status"], "NOT_FOUND")
            with self.assertRaises(Refused):
                outsider.recorded("r1", "input")


class AuthorityTest(HarnessCase):
    def test_grant_is_checked_and_shared_by_its_runs(self):
        harness = self.open(limits={"calls": 1})
        harness.submit(task())
        harness.open_run("r2", "standalone", grant(limits={"calls": 1}))
        self.assertEqual(harness.submit(task(run_id="r2"))["status"], "LIMIT")
        for status, changed in (
            ("CONFLICT", grant(limits={"calls": 9})), ("DENIED", grant(id="g2", operator="someone")),
            ("INVALID_INPUT", grant(id="g2", limits={"fee": 1})), ("INVALID_INPUT", grant(id="g2", concurrency=0)),
        ):
            with self.subTest(status), self.assertRaises(Refused) as caught:
                harness.open_run("r3", "standalone", changed)
            self.assertEqual(caught.exception.status, status)

    def test_expired_grant_sends_nothing(self):
        harness = self.open()
        self.clock.now += 3600
        self.assertEqual(harness.submit(task())["status"], "DENIED")
        self.assertEqual(self.received(), 0)

    def test_revocation_between_reservation_and_sending(self):
        """已预留、未发出时撤权：发送前的第二次核对拦下，占用释放。"""
        harness, other = self.open(), self.attach()
        send = harness._dispatch

        def revoke_first(run, request_id):
            self.clock.now += 1
            other.revoke("r1", "me", "停止")
            send(run, request_id)

        harness._dispatch = revoke_first
        done = harness.submit(task())
        self.assertEqual(done["request"]["state"], "cancelled")
        self.assertEqual(done["balance"], {"calls": 5})
        self.assertEqual(self.received(), 0)
        self.assertEqual(harness.submit(task("t2"))["status"], "DENIED")

    def test_grant_expiring_between_reservation_and_sending(self):
        harness = self.open()
        send = harness._dispatch

        def wait_first(run, request_id):
            self.clock.now += 3600
            send(run, request_id)

        harness._dispatch = wait_first
        done = harness.submit(task())
        self.assertEqual((done["request"]["state"], done["request"]["note"]), ("cancelled", "授权已到期"))
        self.assertEqual((self.received(), done["balance"]), (0, {"calls": 5}))

    def test_grant_expiring_before_acceptance(self):
        """最后一次核权之后、执行端收下之前到期：不收下，没有可采用的结果。"""
        harness = self.open()
        deliver = harness.executor.send

        def late(*given):
            self.clock.now += 3600
            return deliver(*given)

        with mock.patch.object(harness.executor, "send", late):
            done = harness.submit(task())
        self.assertEqual((done["request"]["state"], done["request"]["note"]), ("cancelled", "授权已到期"))
        self.assertEqual((self.received(), done["position"]["items"], done["balance"]), (0, [], {"calls": 4}))

    def test_revoking_in_flight_work(self):
        for can_cancel, state in ((True, "cancelled"), (False, "received")):
            with self.subTest(can_cancel=can_cancel):
                gate = Gate(can_cancel)
                run_id = f"r-{can_cancel}"
                harness = self.attach(executor=gate)
                harness.open_run(run_id, "standalone", grant(id=run_id))
                with ThreadPoolExecutor() as pool:
                    running = pool.submit(harness.submit, task(run_id=run_id, grant_id=run_id))
                    gate.arrived.wait(5)
                    revoked = harness.revoke(run_id, "me", "停止")
                    self.assertEqual(revoked["positions"][0]["state"], "cancelled" if can_cancel else "sent")
                    if not can_cancel:
                        self.assertIn("未确认停止", revoked["positions"][0]["requests"][0]["note"])
                    self.assertEqual(harness.revoke(run_id, "me", "停止")["status"], "OK")
                    gate.release.set()
                    running.result()
                after = harness.query(run_id)
                self.assertEqual(after["positions"][0]["state"], state)
                self.assertEqual(len(gate.sent), 1)
                self.assertEqual(after["balance"]["calls"], 4)
                self.assertEqual(harness.submit(task("t2", run_id=run_id, grant_id=run_id))["status"], "DENIED")

    def test_repeated_revocation_retries_only_what_is_still_running(self):
        gate = Gate()
        harness = self.open(executor=gate)
        with ThreadPoolExecutor() as pool:
            running = pool.submit(harness.submit, task())
            gate.arrived.wait(5)
            with mock.patch.object(gate, "cancel", side_effect=ConnectionError):
                self.assertEqual(harness.revoke("r1", "me", "停止")["positions"][0]["state"], "sent")
            self.assertEqual(harness.revoke("r1", "me", "停止")["positions"][0]["state"], "cancelled")
            with mock.patch.object(gate, "cancel", side_effect=AssertionError("不应再次取消")):
                again = harness.revoke("r1", "me", "停止")
            gate.release.set()
            running.result()
        self.assertEqual(len(again["revoked"]), 1)

    def test_only_the_operator_can_revoke_and_scope_can_be_one_position(self):
        harness = self.open()
        self.assertEqual(harness.revoke("r1", "someone", "x")["status"], "DENIED")
        first = harness.submit(task())["request"]["request_id"]
        harness.revoke("r1", "me", "这份不要了", first)
        again = {"predecessor": first, "reason": "user_request"}
        self.assertEqual(harness.submit(task(), again)["status"], "DENIED")
        self.assertEqual(harness.submit(task("t2"))["request"]["state"], "received")


class OnceTest(HarnessCase):
    def test_r8_same_request_is_sent_once(self):
        """R8：并发、迟到、重启后重放都命中同一请求，另一位置照常执行。"""
        harness, second = self.open(), self.attach()
        with ThreadPoolExecutor(8) as pool:
            answers = list(pool.map(lambda i: (harness, second)[i % 2].submit(task()), range(16)))
        self.assertEqual({a["status"] for a in answers}, {"OK"})
        self.assertEqual(len({a["request"]["request_id"] for a in answers}), 1)
        self.assertEqual(self.received(), 1)
        reopened = self.attach()
        late = reopened.submit(task())
        self.assertEqual(late["request"]["request_id"], answers[0]["request"]["request_id"])
        self.assertEqual([e["kind"] for e in late["request"]["events"]], ["reserved", "sent", "received"])
        self.assertEqual(late["balance"], {"calls": 4})
        reopened.submit(task(slot="s2"))
        self.assertEqual(self.received(), 2)

    def test_same_identity_with_other_content_conflicts(self):
        harness = self.open()
        harness.submit(task())
        self.assertEqual(harness.submit(task(text="改成别的"))["status"], "CONFLICT")
        self.assertEqual(harness.submit(task(version="2"))["status"], "CONFLICT")
        self.assertEqual(self.received(), 1)

    def test_last_chance_goes_to_one_request(self):
        harness = self.open(limits={"calls": 1}, concurrency=8)
        with ThreadPoolExecutor(8) as pool:
            answers = list(pool.map(lambda i: harness.submit(task(f"t{i}")), range(8)))
        self.assertEqual(sorted(a["status"] for a in answers), ["LIMIT"] * 7 + ["OK"])
        self.assertEqual(self.received(), 1)
        self.assertEqual(harness.balance("r1"), {"calls": 0})

    def test_unlisted_resource_counts_as_zero(self):
        harness = self.open()
        done = harness.submit(task(cost={"image": 1}))
        self.assertEqual((done["status"], done["reason"]), ("LIMIT", "余量不足：image 需要 1，可用 0"))

    def test_unavailable_executor_takes_nothing_and_blocks_nothing(self):
        """执行端读不到身份：新任务不登记、不占额度；已有记录、查询和撤权照常。"""
        harness = self.open(faults={"标题": "blind"})
        first = harness.submit(task())["request"]["request_id"]
        (self.home / "file").write_text("不是目录", encoding="utf-8")
        cut_off = self.attach(executor=ControlledExecutor(self.home / "file"))
        before = cut_off.query("r1")
        refused = cut_off.submit(task("t2"))
        self.assertEqual((refused["status"], "执行端" in refused["reason"]), ("UNSUPPORTED", True))
        self.assertEqual([r["status"] for r in cut_off.resume("r1")["refused"]], ["UNSUPPORTED"])
        self.assertEqual(cut_off.query("r1"), before)
        self.assertEqual(cut_off.submit(task())["request"]["request_id"], first)
        self.assertEqual(cut_off.revoke("r1", "me", "停止")["positions"][0]["running"], [first])
        self.assertEqual(harness.submit(task("t2"))["status"], "DENIED")

    def test_objects_cannot_bypass_the_limits(self):
        """直接传任务对象：负费用在记账之前就被拒，不会多出额度。"""
        harness = self.open(limits={"calls": 5, "fee": 0})
        credit = replace(parse(ExecutionTask, task()), cost={"fee": -10})
        self.assertEqual(harness.submit(credit)["status"], "INVALID_INPUT")
        self.assertEqual((harness.balance("r1"), harness.query("r1")["positions"]), ({"calls": 5, "fee": 0}, []))
        self.assertEqual(harness.submit(task("t2", cost={"fee": 10}))["status"], "LIMIT")
        self.assertEqual(self.received(), 0)

    def test_concurrency_is_a_hard_limit(self):
        gate = Gate()
        harness = self.open(executor=gate, concurrency=1)
        with ThreadPoolExecutor() as pool:
            running = pool.submit(harness.submit, task())
            gate.arrived.wait(5)
            blocked = harness.submit(task("t2"))
            gate.release.set()
            running.result()
        self.assertEqual(blocked["status"], "LIMIT")
        self.assertIn("并发上限 1", blocked["reason"])
        done = harness.submit(task("t2"))["request"]
        # 回执没有说明收到了什么，只能记未知，不能把实发当可见。
        self.assertEqual((done["state"], done["visibility"]), ("received", "unknown"))

    def test_settlement_follows_the_receipt(self):
        """按实际结算并释放差额；没有报告的资源按上界；超出预留如实记录。"""
        for usage, left in (({"fee": 1}, 9), (None, 7), ({"fee": 5}, 5)):
            with self.subTest(usage=usage):
                name = f"r{usage}"
                harness = self.attach(usage=usage)
                harness.open_run(name, "standalone", grant(id=name, limits={"calls": 5, "fee": 10}))
                done = harness.submit(task(run_id=name, grant_id=name, cost={"fee": 3}))
                self.assertEqual(done["balance"], {"calls": 4, "fee": left})
                over = done["request"]["events"][-1]["over"]
                self.assertEqual(over, {"fee": 5} if usage == {"fee": 5} else {})


if __name__ == "__main__":
    unittest.main()
