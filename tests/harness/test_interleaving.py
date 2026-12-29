"""并发、中断、超时、撤权与迟到结果交错时，不重复发送、不超限、不虚报。"""

import fcntl
import json
import subprocess
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from unittest import mock

from support import CRASH, Gate, HarnessCase, grant, task, until

from contracts.execution import Outbound, Receipt, ReturnContract
from harness.controlled import ControlledExecutor
from harness.store import Busy


@contextmanager
def until_stopped(executor, recorded=lambda: True):
    """让模拟的 slow 一直做到取消写进账本才往下走。用先后次序代替抢时间，机器再慢也不会先做完。

    recorded 是还要等到什么。要核到时处理写下的结论，就等它登记完，不然执行端可能先回报。
    """
    execute, mine = executor._execute, threading.local()

    def begin(request, *rest):
        mine.id = request.request_id
        return execute(request, *rest)

    def hold(_):
        assert until(lambda: executor.ledger()[mine.id]["cancelled"] and recorded(), 30), "一直没有收到取消，或没有登记"

    with mock.patch.object(executor, "_execute", begin), mock.patch("harness.controlled.time", mock.Mock(wraps=time, sleep=hold)):
        yield


class RevokeTest(HarnessCase):
    def send_with(self, harness, before=lambda: None, during=lambda: None):
        """发送途中插入动作：before 在受理之前，during 在执行端收下这一步之内。"""
        deliver = harness.executor.send

        def send(request, timeout_s, accepting):
            @contextmanager
            def watched():
                with accepting():
                    yield
                    during()
            before()
            return deliver(request, timeout_s, watched)

        return mock.patch.object(harness.executor, "send", send)

    def order(self, *kinds):
        """数据库里实际登记的先后。"""
        with self.sessions[0].store.read() as db:
            rows = db.execute("SELECT kind, at FROM events ORDER BY seq").fetchall()
        return [row["kind"] for row in rows if row["kind"] in kinds]

    def test_nothing_is_accepted_after_revocation_is_registered(self):
        """已登记发出、尚未到达时撤权：立即登记，不等执行端，之后不再收下。"""
        harness, other = self.open(), self.attach()
        with self.send_with(harness, before=lambda: other.revoke("r1", "me", "停止")):
            done = harness.submit(task())
        self.assertEqual((done["request"]["state"], self.received(), len(done["revoked"])), ("cancelled", 0, 1))
        self.assertEqual(self.order("accepted", "revoked"), ["revoked"])
        self.assertEqual(harness.submit(task("t2"))["status"], "DENIED")

    def test_revocation_waits_for_an_acceptance_in_progress(self):
        """执行端正在收下时撤权：排在受理之后登记，按在途取消，不倒填先后。"""
        harness, other = self.open(faults={"标题": "slow"}, request_timeout_s=2), self.attach()
        with ThreadPoolExecutor() as pool:
            revoking = []

            def during():
                revoking.append(pool.submit(other.revoke, "r1", "me", "停止"))
                time.sleep(0.4)
                self.assertFalse(revoking[0].done())

            with until_stopped(harness.executor), self.send_with(harness, during=during):
                done = harness.submit(task())
            self.assertEqual(revoking[0].result()["positions"][0]["state"], "cancelled")
        self.assertEqual(self.order("accepted", "revoked"), ["accepted", "revoked"])
        self.assertEqual((done["request"]["state"], self.received(), done["position"]["items"]), ("cancelled", 1, []))

    def test_acceptance_that_outlasts_the_limit_is_stopped_and_dated_honestly(self):
        """收下这一步自身跨过单次时长：受理时刻记收下之后的实际时间并标明已超时，随即请执行端停止，撤权仍排在其后。"""
        harness, other = self.open(faults={"标题": "slow"}, request_timeout_s=1, concurrency=1), self.attach()
        harness.clock = other.clock = time.time
        with ThreadPoolExecutor() as pool:
            revoking = []

            def during():
                time.sleep(1.2)
                revoking.append(pool.submit(other.revoke, "r1", "me", "停止"))
                time.sleep(0.3)

            began = time.time()
            with until_stopped(harness.executor), self.send_with(harness, during=during), mock.patch.object(harness, "_remaining", return_value=600):
                done = harness.submit(task())
            revoking[0].result()
        events = {item["kind"]: item for item in harness.query("r1", done["request"]["request_id"])["request"]["events"]}
        self.assertTrue(events["accepted"]["late"])
        self.assertGreaterEqual(events["accepted"]["at"] - began, 1.4)
        self.assertEqual(self.order("accepted", "revoked"), ["accepted", "revoked"])
        after = harness.query("r1")["positions"][0]
        self.assertEqual((after["items"], after["running"]), ([], []))
        self.assertIn(after["state"], ("failed", "cancelled"))

    def test_revocation_that_cannot_be_registered_says_so(self):
        """数据库一直被占：撤权没有登记就明说，不抛异常，也不报成功。"""
        harness = self.open()
        with mock.patch.object(harness.store, "write", side_effect=Busy("数据库一直被占用")):
            refused = harness.revoke("r1", "me", "停止")
        self.assertEqual((refused["status"], harness.query("r1")["revoked"]), ("CONFLICT", []))

    def test_cancelled_before_arrival_is_never_accepted(self):
        """没有收到过的请求：取消和查询都不能说已停止，但之后到达也不收下，由发送的一方带回结论。"""
        self.open(executor=(executor := ControlledExecutor(self.home / "controlled")))
        executor.send(Outbound("R-0", "标题", ReturnContract(1, ("title",))), 1, nullcontext)
        self.assertEqual((executor.cancel("R-1"), executor.lookup("R-1")), (None, None))
        receipt = executor.send(Outbound("R-1", "标题", ReturnContract(1, ("title",))), 1, lambda: self.fail("不应收下"))
        self.assertEqual((receipt.outcome, executor.lookup("R-1")), ("cancelled", None))
        self.assertEqual(self.received(), 1)


class OneSessionTest(HarnessCase):
    """同一运行同一时刻只由一个会话推进。"""

    def crash_between(self):
        done = subprocess.run(
            [sys.executable, "-I", "-B", "-c", CRASH, json.dumps(sys.path), str(self.home), "between"],
            capture_output=True, text=True,
        )
        self.assertEqual(done.returncode, 9, done.stderr)

    def test_two_sessions_recover_once(self):
        """登记发出后、到达前中断，多个会话和线程同时恢复：只重发一次，结果照常采用。"""
        self.crash_between()
        gate = Gate(lookup=True)
        sessions = [self.attach(executor=gate) for _ in range(3)]
        with ThreadPoolExecutor() as pool:
            running = [pool.submit(session.resume, "r1") for session in sessions for _ in range(2)]
            self.assertTrue(gate.arrived.wait(5))
            time.sleep(0.2)
            self.assertFalse(any(item.done() for item in running))
            gate.release.set()
            answers = [item.result() for item in running]
        self.assertEqual({(a["status"], a["positions"][0]["complete"]) for a in answers}, {("OK", True)})
        self.assertEqual(len(gate.sent), 1)
        self.assertEqual(answers[0]["balance"]["calls"], 3)

    def test_busy_run_is_refused_but_can_be_seen_and_revoked(self):
        """执行端迟迟不返回时，另一会话不能推进，重复提交得到原记录，查询和撤权照常。"""
        gate = Gate(cancel=False)
        harness, other = self.open(executor=gate, request_timeout_s=1), self.attach(executor=gate)
        first = harness.submit(task())["request"]
        self.assertEqual(first["state"], "unknown")
        for answer in (other.resume("r1"), other.submit(task("t2"))):
            self.assertEqual(answer["status"], "CONFLICT")
            self.assertIn("另一会话", answer["reason"])
        self.assertEqual(other.submit(task())["request"]["request_id"], first["request_id"])
        self.assertEqual(other.query("r1")["positions"][0]["state"], "unknown")
        self.assertEqual(other.revoke("r1", "me", "停止")["status"], "OK")
        self.assertEqual(len(gate.sent), 1)
        gate.release.set()
        self.assertTrue(until(lambda: other.resume("r1")["status"] == "OK"))


class HardLimitTest(HarnessCase):
    def test_overtime_is_stopped_at_the_limit(self):
        """时长是硬限：到时先请执行端停止，确认停止后才释放并发。"""
        harness = self.open(faults={"标题": "slow"}, request_timeout_s=1, concurrency=1)
        with until_stopped(harness.executor, lambda: harness.query("r1")["positions"][0]["state"] != "sent"):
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

    def test_proof_of_stopping_frees_the_slot_but_not_the_bill(self):
        """回执丢失占满并发：重启后核实已停止就让出并发，费用仍按预留上界计，之后可再执行。"""
        limits = {"concurrency": 1, "limits": {"calls": 5, "fee": 9}}
        first = self.open(faults={"标题": "dead"}, **limits).submit(task(cost={"fee": 4}))["request"]
        self.assertEqual((first["state"], first["running"]), ("unknown", True))
        harness = self.attach()
        blocked = harness.submit(task("t2"))
        self.assertEqual(blocked["status"], "LIMIT")
        self.assertIn(first["request_id"], blocked["reason"])
        self.assertIn("resume", blocked["reason"])
        after = harness.resume("r1")
        self.assertEqual((after["positions"][0]["state"], after["positions"][0]["running"]), ("failed", []))
        self.assertIn("预留上界", after["positions"][0]["requests"][0]["note"])
        self.assertEqual(after["balance"], {"calls": 4, "fee": 5})
        self.assertTrue(harness.submit(task("t2"))["position"]["complete"])
        again = {"predecessor": first["request_id"], "reason": "user_request"}
        self.assertTrue(harness.submit(task(cost={"fee": 4}), again)["position"]["complete"])

    def test_proof_after_the_decision_only_frees_the_slot(self):
        """停位或放弃之后才核实停止：决定不变，只让出并发，费用不退。"""
        for choice in (None, "abandon"):
            with self.subTest(choice):
                name = f"p-{choice}"
                harness = self.open(name, {"标题": "blind"}, project=name, id=name, reconcile_s=0, concurrency=1, limits={"calls": 5, "fee": 9})
                mine = {"run_id": name, "grant_id": name, "project": name}
                first = harness.submit(task(cost={"fee": 4}, **mine))["request"]["request_id"]
                harness.resume(name)
                if choice:
                    harness.resume(name, first, {"choice": choice, "by": "me", "basis": "不要了"})
                with mock.patch.object(harness.executor, "lookup", return_value=Receipt("stopped")):
                    after = harness.resume(name)["positions"][0]
                self.assertEqual((after["state"], after["running"]), ("abandoned" if choice else "unresolved", []))
                self.assertEqual(harness.balance(name), {"calls": 4, "fee": 5})
                self.assertTrue(harness.submit(task("t2", **mine))["position"]["complete"])

    def test_a_new_grant_does_not_get_around_a_stuck_execution(self):
        """查不清的执行不因换授权或换运行而不算；正常在途的只占自己的授权；其他项目不受影响。"""
        first = self.open(faults={"标题": "blind"}, concurrency=1).submit(task())["request"]
        harness = self.open("r2", id="g2", concurrency=1)
        refused = harness.submit(task(run_id="r2", grant_id="g2"))
        self.assertEqual((refused["status"], self.received()), ("LIMIT", 1))
        self.assertIn(f"{first['request_id']}（运行 r1）", refused["reason"])
        other = self.open("r3", project="q", id="g3", concurrency=1)
        self.assertTrue(other.submit(task(run_id="r3", grant_id="g3", project="q"))["position"]["complete"])

        gate = Gate()
        busy = self.open("r4", executor=gate, project="s", id="g4", concurrency=1)
        with ThreadPoolExecutor() as pool:
            running = pool.submit(busy.submit, task(run_id="r4", grant_id="g4", project="s"))
            gate.arrived.wait(5)
            beside = self.open("r5", project="s", id="g5", concurrency=1)
            self.assertTrue(beside.submit(task(run_id="r5", grant_id="g5", project="s"))["position"]["complete"])
            gate.release.set()
            running.result()

    def test_a_new_grant_does_not_get_around_an_unconfirmed_stop(self):
        """撤权后没有确认停止的执行，换授权也照样占并发，拒绝时写明是哪一笔。执行端能不能取消、是不是原来那个都一样。"""
        for name, cancel, answer in (("不支持取消", False, None), ("没有确认", True, None), ("换了执行端", True, None)):
            for scope in ("run", "position"):
                with self.subTest(name, scope=scope), ThreadPoolExecutor() as pool:
                    key, gate = f"{name}-{scope}", Gate(cancel=cancel)
                    gate.cancel = lambda request_id: answer
                    harness = self.open(key, executor=gate, project=key, id=key, concurrency=1)
                    running = pool.submit(harness.submit, task(run_id=key, grant_id=key, project=key))
                    self.assertTrue(gate.arrived.wait(5))
                    other = Gate(cancel=cancel)
                    other.cancel = gate.cancel
                    if name == "换了执行端":
                        other.name = "another"
                    revoker = self.attach(executor=other, project=key)
                    (first,) = gate.sent
                    place = revoker.revoke(key, "me", "停止", first if scope == "position" else None)["positions"][0]
                    self.assertEqual((place["state"], place["running"]), ("sent", [first]))

                    beside = self.open(f"{key}-2", project=key, id=f"{key}-2", concurrency=1)
                    given = task(run_id=f"{key}-2", grant_id=f"{key}-2", project=key)
                    refused = beside.submit(given)
                    self.assertEqual((refused["status"], self.received()), ("LIMIT", 0))
                    self.assertIn(f"{first}（运行 {key}）", refused["reason"])
                    gate.release.set()
                    running.result()
                    self.assertTrue(beside.submit(given)["position"]["complete"])
                self.executor.folder.rename(self.home / f"ledger-{key}")

    def test_last_look_counts_even_if_the_sender_has_not_returned(self):
        """执行端还没返回：查无此请求不算未受理；截止前最后一次查到结果就采用。"""
        gate = Gate(cancel=False, lookup=True)
        harness = self.open(executor=gate, request_timeout_s=1)
        harness.submit(task())
        gate.lookup = lambda request_id: Receipt("not_accepted")
        self.assertEqual(harness.resume("r1")["positions"][0]["state"], "unknown")
        self.clock.now += 60
        gate.lookup = lambda request_id: Receipt("completed", '[{"title": "短"}]')
        self.assertTrue(harness.resume("r1")["positions"][0]["complete"])
        self.assertEqual(len(gate.sent), 1)
        gate.release.set()
        self.assertTrue(until(lambda: not harness._sending))

    def test_nothing_is_accepted_while_stopping_at_the_limit(self):
        """执行端正占着账本、尚未收下时到时：取消还在排队，这笔也不准收下。"""
        harness = self.open(request_timeout_s=1)
        look, cancel, stopping = harness.executor._load, harness.executor.cancel, threading.Event()

        def look_late(request_id):
            if not stopping.is_set():
                stopping.wait(5)
                time.sleep(0.1)
            return look(request_id)

        def noted(request_id):
            stopping.set()
            return cancel(request_id)

        with mock.patch.multiple(harness.executor, _load=look_late, cancel=noted):
            done = harness.submit(task())
        self.assertEqual((self.received(), done["position"]["items"]), (0, []))
        self.assertEqual((done["request"]["state"], done["request"]["running"], done["balance"]), ("failed", False, {"calls": 4}))

    def test_busy_ledger_holds_neither_the_timeout_nor_the_revocation(self):
        """账本一直被别的进程占着：到时照样返回，撤权照样登记，放开后也不再收下，未核实停止前仍占并发。"""
        harness = self.open(request_timeout_s=1, concurrency=1)
        self.assertTrue(harness.submit(task("t0", "先建好账本"))["position"]["complete"])
        other = self.attach()
        with ThreadPoolExecutor() as pool, open(self.home / "controlled" / ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            began = time.monotonic()
            sending = pool.submit(harness.submit, task())
            time.sleep(0.3)
            revoked = pool.submit(other.revoke, "r1", "me", "停止").result(timeout=5)
            waited = sending.result(timeout=5)["request"]
            self.assertLess(time.monotonic() - began, 3)
            self.assertEqual((waited["state"], waited["running"], len(revoked["revoked"])), ("unknown", True, 1))
        self.assertTrue(until(lambda: not harness.query("r1")["positions"][1]["running"]))
        self.assertEqual((harness.query("r1")["positions"][1]["state"], self.received()), ("cancelled", 1))

    def test_nothing_is_accepted_after_the_wait_is_over(self):
        """执行端不能取消，到时仍没有收下：之后也不准收下，如实结束，不占并发。"""
        gate, ready = Gate(cancel=False), threading.Event()
        harness = self.open(executor=gate, request_timeout_s=1)
        deliver = gate.send
        with mock.patch.object(gate, "send", lambda *given: ready.wait(5) and deliver(*given)):
            first = harness.submit(task())["request"]
        self.assertEqual((first["state"], first["running"]), ("unknown", True))
        self.assertEqual(harness.revoke("r1", "me", "停止")["status"], "OK")
        ready.set()
        self.assertTrue(until(lambda: not harness.query("r1")["positions"][0]["running"]))
        self.assertEqual((gate.sent, harness.query("r1")["positions"][0]["state"]), ([], "cancelled"))

    def test_decision_does_not_free_a_running_slot(self):
        """并发是硬限：原执行没有核实停止，用户决定放弃或再执行都不让出并发。"""
        for choice in ("abandon", "reexecute"):
            with self.subTest(choice):
                gate = Gate(cancel=False)
                harness = self.attach(executor=gate)
                limits = {"request_timeout_s": 1, "reconcile_s": 0, "concurrency": 1}
                harness.open_run(choice, "standalone", grant(id=choice, **limits))
                mine = {"run_id": choice, "grant_id": choice}
                first = harness.submit(task(**mine))["request"]["request_id"]
                harness.resume(choice)
                decision = {"choice": choice, "by": "me", "basis": "定"}
                decided = harness.resume(choice, first, decision)
                self.assertEqual(decided["status"], "OK" if choice == "abandon" else "LIMIT")
                self.assertEqual(harness.submit(task("t2", **mine))["status"], "LIMIT")
                self.assertEqual(len(gate.sent), 1)
                gate.release.set()
                self.assertTrue(until(lambda: not harness.query(choice, first)["request"]["running"]))
                self.assertEqual(harness.submit(task("t2", **mine))["request"]["state"], "received")
                if choice == "reexecute":
                    self.assertTrue(harness.resume(choice, first, decision)["position"]["complete"])

    def test_stop_means_the_same_whoever_reports_it(self):
        """超时后已取消：执行端先回报或超时处理先写库，结论都是失败，不会拿已取消的身份重试。"""
        for worker_first in (True, False):
            with self.subTest(worker_first=worker_first):
                name = f"r-{worker_first}"
                harness = self.attach(faults={"标题": "slow"})
                harness.open_run(name, "standalone", grant(id=name, request_timeout_s=1, limits={"calls": 2}))
                cancel = harness.executor.cancel

                def cancel_then_wait(request_id):
                    stopped = cancel(request_id)
                    if worker_first:
                        self.assertTrue(until(lambda: harness.query(name)["positions"][0]["state"] != "sent"))
                    return stopped

                with until_stopped(harness.executor, lambda: worker_first or harness.query(name)["positions"][0]["state"] != "sent"), mock.patch.object(harness.executor, "cancel", cancel_then_wait):
                    first = harness.submit(task(run_id=name, grant_id=name))
                self.assertEqual((first["request"]["state"], first["balance"]), ("failed", {"calls": 1}))
                after = harness.resume(name)
                self.assertEqual((after["positions"][0]["state"], after["balance"]), ("failed", {"calls": 1}))
                again = {"predecessor": first["request"]["request_id"], "reason": "user_request"}
                self.assertTrue(harness.submit(task(run_id=name, grant_id=name), again)["position"]["complete"])

    def test_identity_asked_to_stop_is_never_retried(self):
        """未受理的回执与超时取消交错：请求过停止的身份不再重试，不白耗次数。取消结论没能落库也一样。"""
        for recorded in (True, False):
            with self.subTest(recorded=recorded):
                name = f"r-{recorded}"
                harness = self.attach(faults={"标题": "reject"})
                harness.open_run(name, "standalone", grant(id=name, request_timeout_s=1, limits={"calls": 2}))
                deliver, cancel, stopped = harness.executor.send, harness.executor.cancel, threading.Event()

                def answer_late(*given):
                    receipt = deliver(*given)
                    stopped.wait(5)
                    return receipt

                def cancel_then_wait(request_id):
                    confirmed = cancel(request_id)
                    stopped.set()
                    self.assertTrue(until(lambda: harness.query(name)["positions"][0]["state"] != "sent"))
                    if not recorded:
                        raise ConnectionError("取消已生效，确认没有传回")
                    return confirmed

                with mock.patch.multiple(harness.executor, send=answer_late, cancel=cancel_then_wait):
                    first = harness.submit(task(run_id=name, grant_id=name))
                after = harness.resume(name)
                self.assertEqual((after["positions"][0]["state"], after["balance"]), ("failed", {"calls": 1}))
                again = {"predecessor": first["request"]["request_id"], "reason": "user_request"}
                self.assertTrue(harness.submit(task(run_id=name, grant_id=name), again)["position"]["complete"])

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
    def test_reexecution_keeps_the_agreed_return(self):
        """补缺只能要所缺项数，字段不能少；整份重出也不能改小原约定。"""
        two = {"items": 2, "fields": ["title", "why"]}
        harness = self.open(faults={"标题": "partial"})
        first = harness.submit(task(returns=two))["request"]["request_id"]
        for reason, returns in (
            ("fill_gap", two), ("fill_gap", {"items": 1, "fields": ["title"]}),
            ("user_request", {"items": 1, "fields": ["title", "why"]}), ("packaging_error", {"items": 2, "fields": ["title"]}),
        ):
            refused = harness.submit(task(returns=returns), {"predecessor": first, "reason": reason})
            self.assertEqual((refused["status"], self.received()), ("INVALID_INPUT", 1))
        done = harness.submit(task(returns={**two, "items": 1}), {"predecessor": first, "reason": "fill_gap"})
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
