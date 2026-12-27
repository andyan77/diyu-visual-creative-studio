"""H04、H06～H09：回执异常、部分返回、中断恢复与再执行。"""

import json
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from support import CRASH, Gate, HarnessCase, grant, task

from contracts.execution import Capabilities, Receipt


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
        done = subprocess.run([sys.executable, "-I", "-B", "-c", CRASH, paths, str(self.home), moment], capture_output=True, text=True)
        self.assertEqual(done.returncode, 9, done.stderr)
        return self.attach()

    def test_process_killed_before_sending(self):
        harness = self.crash("before")
        self.assertEqual(harness.query("r1")["positions"][0]["state"], "reserved")
        self.assertEqual(self.received(), 0)
        self.assertEqual(harness.resume("r1")["positions"][0]["state"], "received")
        self.assertEqual(harness.resume("r1")["balance"], {"calls": 4})
        self.assertEqual(self.received(), 1)

    def test_process_killed_after_dispatch_but_before_acceptance(self):
        """已登记发出、执行端没有收下就中断：恢复一次即让出并发并沿用原身份执行，只收下一次。"""
        for moment in ("between", "arrived"):
            with self.subTest(moment):
                harness = self.crash(moment)
                self.assertEqual((harness.query("r1")["positions"][0]["state"], self.received()), ("sent", 0))
                done = harness.resume("r1")
                self.assertEqual((done["positions"][0]["complete"], self.received(), done["balance"]), (True, 1, {"calls": 3}))
            self.home = self.home / "再来一次"
            self.home.mkdir()

    def test_process_killed_while_executing(self):
        """已收下、还没有结果就中断：核实执行进程已不在，让出并发，费用按预留上界计，不重发。"""
        harness = self.crash("running")
        for _ in range(2):
            place = harness.resume("r1")["positions"][0]
        self.assertEqual((place["state"], place["running"], self.received()), ("failed", [], 1))
        self.assertIn("预留上界", place["requests"][0]["note"])

    def test_dispatch_recorded_by_an_earlier_version_is_not_called_unaccepted(self):
        """旧版的发送没有登记过是否开始送达：不能因此当成从未受理，照旧按结果不明处理。"""
        harness = self.open(faults={"标题": "blind"})
        first = harness.submit(task())["request"]["request_id"]
        with harness.store.write() as db:
            db.execute("DELETE FROM events WHERE kind IN ('delivering', 'accepted')")
            db.execute("UPDATE events SET body = json_remove(body, '$.delivery') WHERE kind = 'sent'")
        self.assertEqual(self.attach().resume("r1")["positions"][0]["running"], [first])
        self.assertEqual(self.received(), 1)

    def test_process_killed_after_acceptance(self):
        harness = self.crash("after")
        self.assertEqual(harness.query("r1")["positions"][0]["state"], "sent")
        done = harness.resume("r1")
        self.assertEqual(done["positions"][0]["state"], "received")
        self.assertEqual(len(done["positions"][0]["items"]), 1)
        self.assertEqual((self.received(), done["balance"]), (1, {"calls": 4}))

    def test_resume_in_another_session_waits_for_the_running_one(self):
        gate = Gate()
        harness, other = self.open(executor=gate), self.attach(executor=gate)
        with ThreadPoolExecutor() as pool:
            running = pool.submit(harness.submit, task())
            gate.arrived.wait(5)
            resumed = pool.submit(other.resume, "r1")
            time.sleep(0.2)
            self.assertFalse(resumed.done())
            gate.release.set()
            self.assertTrue(resumed.result()["positions"][0]["complete"])
            self.assertEqual(running.result()["request"]["state"], "received")
        self.assertEqual(len(gate.sent), 1)

    def test_confirmed_rejection_is_released_and_retried_with_same_identity(self):
        harness = self.open(faults={"标题": "reject"})
        first = harness.submit(task())
        self.assertEqual((first["request"]["state"], first["balance"]), ("not_accepted", {"calls": 4}))
        done = harness.resume("r1", first["request"]["request_id"])
        self.assertEqual((done["request"]["state"], done["request"]["attempts"]), ("received", 2))
        self.assertEqual((self.received(), done["balance"]), (1, {"calls": 3}))

    def test_recovery_needs_the_executor_named_in_the_task(self):
        """换了执行端来恢复：不向它查询、取消或发送，原请求保持原状，接回原执行端后照常恢复。"""
        for fault, state in (("blind", "unresolved"), ("lost", "unknown"), ("reject", "not_accepted")):
            with self.subTest(fault):
                mine = {"run_id": fault, "grant_id": fault, "project": fault}
                harness = self.attach(faults={"标题": fault}, project=fault)
                harness.open_run(fault, "standalone", grant(id=fault, project=fault, reconcile_s=0 if fault == "blind" else 60))
                first = harness.submit(task(**mine))["request"]["request_id"]
                if fault == "blind":
                    harness.resume(fault)
                before = harness.query(fault)
                self.assertEqual(before["positions"][0]["state"], state)

                other = mock.Mock(capabilities=Capabilities(True, True, True))
                other.name = "another"
                stranger = self.attach(executor=other, project=fault)
                refused = stranger.resume(fault)["refused"]
                self.assertEqual([(r["request_id"], r["status"]) for r in refused], [(first, "UNSUPPORTED")])
                decision = {"choice": "reexecute", "by": "me", "basis": "再来"}
                self.assertEqual(stranger.resume(fault, first, decision)["status"], "UNSUPPORTED")
                self.assertEqual(harness.query(fault), before)
                if fault == "lost":
                    self.clock.now += 60
                    self.assertEqual(stranger.resume(fault)["positions"][0]["state"], "unresolved")
                    given_up = stranger.resume(fault, first, {"choice": "abandon", "by": "me", "basis": "不要了"})
                    self.assertEqual((given_up["status"], other.method_calls), ("OK", []))
                    continue
                if fault == "blind":
                    self.assertEqual(stranger.revoke(fault, "me", "停止")["positions"][0]["running"], [first])
                else:
                    self.assertTrue(harness.resume(fault)["positions"][0]["complete"])
                self.assertEqual(other.method_calls, [])

    def test_deadline_and_decision_do_not_need_the_executor(self):
        """账本失联时：不据空账本重发，到截止照样停位、按上界结算，用户可以放弃，原执行仍占并发。"""
        ledger, aside = self.home / "controlled", self.home / "aside"
        for name, lose in (("missing", lambda: None), ("broken", lambda: ledger.write_text("不是目录", encoding="utf-8"))):
            with self.subTest(name):
                mine = {"run_id": name, "grant_id": name}
                harness = self.attach(faults={"标题": "lost"})
                harness.open_run(name, "standalone", grant(id=name))
                first = harness.submit(task(**mine))["request"]["request_id"]
                before = self.received()
                ledger.rename(aside)
                lose()
                self.assertEqual(harness.resume(name)["positions"][0]["state"], "unknown")
                self.assertEqual(ledger.is_dir(), False)
                self.clock.now += 60
                stopped = harness.resume(name)
                self.assertEqual((stopped["positions"][0]["state"], stopped["balance"]), ("unresolved", {"calls": 4}))
                done = harness.resume(name, first, {"choice": "abandon", "by": "me", "basis": "不要了"})
                self.assertEqual((done["request"]["state"], done["request"]["running"]), ("abandoned", True))
                ledger.unlink(missing_ok=True)
                aside.rename(ledger)
                self.assertEqual(harness.resume(name)["positions"][0]["running"], [])
                self.assertEqual(self.received(), before)

    def test_rebuilt_ledger_neither_resends_nor_confirms_a_stop(self):
        """账本被移走后，同一运行还有未发项：恢复一次就会自动重建账本。查无此请求只能算结果不明，
        再恢复不重发，撤权也不说已停止。到截止照常停位，账本接回后仍能核实。"""
        harness = self.open(faults={"标题": "lost"}, limits={"calls": 5, "fee": 9})
        first = harness.submit(task(cost={"fee": 4}))["request"]["request_id"]
        with mock.patch.object(harness, "_dispatch", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            harness.submit(task("t2", "把正文改短"))
        ledger, aside = self.home / "controlled", self.home / "aside"
        ledger.rename(aside)

        self.assertEqual(harness.resume("r1")["positions"][1]["state"], "received")
        again = harness.resume("r1")
        self.assertEqual((again["positions"][0]["state"], again["positions"][0]["requests"][0]["attempts"]), ("unknown", 1))
        self.assertEqual([entry["received"] for entry in self.executor.ledger().values()], [["把正文改短"]])

        revoked = harness.revoke("r1", "me", "停止")["positions"][0]
        self.assertEqual((revoked["running"], revoked["requests"][0]["note"]), ([first], "已撤权，执行端未确认停止"))
        self.assertEqual(harness.resume("r1")["positions"][0]["running"], [first])
        self.clock.now += 60
        stopped = harness.resume("r1")
        self.assertEqual((stopped["positions"][0]["state"], stopped["balance"]), ("unresolved", {"calls": 3, "fee": 5}))

        shutil.rmtree(ledger)
        aside.rename(ledger)
        found = harness.resume("r1")["positions"][0]
        self.assertEqual((found["state"], found["running"], self.received()), ("unresolved", [], 1))
        self.assertIsNotNone(found["requests"][0]["raw_ref"])

    def test_empty_return_is_kept_and_closed(self):
        """执行端确认完成但内容为空：原返照存，如实记缺项，结清费用，不再占并发。"""
        harness = self.open(faults={"标题": "garbled"})
        done = harness.submit(task(returns={"items": 1, "fields": []}))
        self.assertEqual((done["request"]["raw"], done["request"]["state"], done["request"]["running"]), ("", "partial", False))
        self.assertEqual((done["position"]["complete"], done["request"]["result"]["missing"], done["balance"]), (False, 1, {"calls": 4}))

    def test_receipt_with_blank_notes_is_not_lost(self):
        """回执的说明或收件摘要为空，不影响结果被采用。"""
        gate = Gate()
        harness = self.open(executor=gate)
        answer = Receipt("completed", '[{"title": "短"}]', reason="", received_digest="")
        with mock.patch.object(gate, "send", lambda request, timeout_s, accepting: answer):
            self.assertTrue(harness.submit(task())["position"]["complete"])

    def test_malformed_answer_does_not_break_recovery(self):
        """查询拿到不合契约的回执：按没查到处理，其他请求照常恢复。"""
        gate = Gate(cancel=False, lookup=True)
        harness = self.open(executor=gate)

        def lost(request, timeout_s, accepting):
            with accepting():
                pass
            raise ConnectionError("丢失")

        with mock.patch.object(gate, "send", lost):
            harness.submit(task())
        with mock.patch.object(gate, "lookup", lambda request_id: Receipt("completed", "[]", {"fee": 1.5})):
            after = harness.resume("r1")
        self.assertEqual((after["status"], after["positions"][0]["state"]), ("OK", "unknown"))

    def test_replaced_request_is_not_retried(self):
        """未受理后用户决定换新请求再执行：旧请求不再被恢复捡起重发。"""
        harness = self.open(faults={"标题": "reject"})
        first = harness.submit(task())["request"]["request_id"]
        done = harness.resume("r1", first, {"choice": "reexecute", "by": "me", "basis": "换一次"})
        self.assertTrue(done["position"]["complete"])
        after = harness.resume("r1")
        self.assertEqual((self.received(), after["balance"], after["refused"]), (1, {"calls": 3}, []))

    def test_retry_does_not_show_the_previous_settlement(self):
        harness = self.open(faults={"标题": "reject"})
        self.assertEqual(harness.submit(task())["request"]["settled"], {"calls": 1})
        self.executor.faults["标题"] = "blind"
        again = harness.resume("r1")["positions"][0]["requests"][0]
        self.assertEqual((again["state"], again["settled"]), ("unknown", None))

    def test_retries_stop_at_the_limit(self):
        harness = self.open(faults={"标题": "reject"})
        harness.submit(task())
        for _ in range(4):
            self.executor.faults["标题"] = "reject"
            last = harness.resume("r1")
        self.assertEqual(last["positions"][0]["requests"][0]["attempts"], 3)
        self.assertEqual(last["refused"][0]["status"], "LIMIT")
        self.assertIn("再要执行须由用户决定", last["positions"][0]["next"])
        self.executor.faults.clear()
        rejected = last["positions"][0]["requests"][0]["request_id"]
        self.assertEqual(harness.submit(task(), {"predecessor": rejected, "reason": "user_request"})["status"], "CONFLICT")
        done = harness.resume("r1", rejected, {"choice": "reexecute", "by": "me", "basis": "再试一次"})
        self.assertEqual((done["position"]["complete"], self.received()), (True, 1))

    def test_what_blocks_the_next_step_is_what_dispatch_would_refuse(self):
        """查询给出的不放行原因，与真去执行时的拒绝逐字相同；放行时照提示去做就能完成。"""
        def spend(harness, run_id):
            while harness.submit(task(f"别的{len(harness.query(run_id)['positions'])}", "别的", run_id=run_id, grant_id=run_id, project=run_id))["status"] == "OK":
                pass

        def occupy(harness, run_id):
            self.executor.faults["别的"] = "blind"
            harness.submit(task("别的", "别的", run_id=run_id, grant_id=run_id, project=run_id))

        blocks = {
            "放行": lambda harness, run_id: None, "余量": spend, "并发": occupy,
            "撤全部": lambda harness, run_id: harness.revoke(run_id, "me", "停"),
            "撤一处": lambda harness, run_id: harness.revoke(run_id, "me", "停", harness.query(run_id)["positions"][0]["requests"][0]["request_id"]),
            "到期": lambda harness, run_id: setattr(self.clock, "now", self.clock.now + 10 ** 6),
        }
        for fault, reason in (("reject", None), ("fail", "user_request"), ("partial", "fill_gap"), ("truncate", "packaging_error")):
            for name, block in blocks.items():
                with self.subTest(fault=fault, block=name):
                    run_id = f"{fault}-{name}"
                    # 各用独立项目：查不清的执行在同项目内换授权也照样占并发。
                    harness = self.open(run_id, {"标题": fault}, project=run_id, id=run_id, limits={"calls": 3}, concurrency=1)
                    mine = task(run_id=run_id, grant_id=run_id, project=run_id)
                    first = harness.submit(mine)["request"]["request_id"]
                    block(harness, run_id)
                    self.executor.faults.pop("标题", None)
                    (place,) = [p for p in harness.query(run_id)["positions"] if p["position"] == "t1/s1"]
                    if reason:
                        done = harness.submit(mine, {"predecessor": first, "reason": reason})
                        refusal = done.get("reason")
                    else:
                        done = harness.resume(run_id, first)
                        refusal = next((item["reason"] for item in done["refused"]), None)
                    self.assertEqual((place["barred"], place["barred"] is None), (refusal, name == "放行"))
                    self.assertIn(refusal or "再执行" if reason else refusal or "resume 会沿用原身份重试", place["next"])
                    after = harness.query(run_id)["positions"]
                    self.assertEqual(next(p["complete"] for p in after if p["position"] == "t1/s1"), name == "放行")

    def test_registered_but_unsent_is_not_blocked_by_its_own_hold(self):
        """已登记未发的一笔占着最后一份额度和并发，恢复时用的就是这一份。"""
        harness = self.open(limits={"calls": 1}, concurrency=1)
        with mock.patch.object(harness, "_dispatch"):
            waiting = harness.submit(task())["position"]
        self.assertEqual((waiting["state"], waiting["barred"], waiting["next"]), ("reserved", None, "尚未发出，resume 可继续"))
        self.assertTrue(harness.resume("r1")["positions"][0]["complete"])

    def test_waiting_for_the_user_says_when_only_giving_up_is_left(self):
        """结果不明已到截止：放行时可放弃或再执行，撤权后只剩放弃。已收齐的位置没有下一步，也不报不放行。"""
        harness = self.open(faults={"标题": "blind"}, limits={"calls": 2}, concurrency=1)
        harness.submit(task("t2", "别的"))
        first = harness.submit(task())["request"]["request_id"]
        self.clock.now += 61
        self.assertIn("放弃，或接受可能重复扣费后再执行一次", harness.resume("r1")["positions"][0]["next"])
        waiting, done = harness.revoke("r1", "me", "停")["positions"]
        self.assertEqual((waiting["next"], done["next"], done["barred"]), ("请用户决定是否放弃。现在不能再执行：已撤权：停", None, None))
        self.assertEqual(harness.resume("r1", first, {"choice": "reexecute", "by": "me", "basis": "x"})["reason"], "已撤权：停")
        self.assertEqual(harness.resume("r1", first, {"choice": "abandon", "by": "me", "basis": "x"})["request"]["state"], "abandoned")

    def test_result_arriving_before_the_deadline_is_adopted(self):
        gate = Gate(cancel=False)
        harness = self.open(executor=gate, request_timeout_s=1)
        done = harness.submit(task())
        self.assertEqual((done["request"]["state"], done["balance"]["calls"]), ("unknown", 4))
        self.assertEqual(harness.submit(task())["request"]["state"], "unknown")
        gate.release.set()
        for _ in range(200):
            if harness.query("r1")["positions"][0]["complete"]:
                break
            time.sleep(0.02)
        self.assertTrue(harness.query("r1")["positions"][0]["complete"])
        self.assertEqual(len(gate.sent), 1)

    def test_last_reconciliation_at_the_deadline_still_adopts(self):
        """过了截止才第一次对账，查到就采用；查不到才停位。"""
        harness = self.open(faults={"标题": "lost"})
        harness.submit(task())
        self.clock.now += 600
        self.assertTrue(harness.resume("r1")["positions"][0]["complete"])

    def test_answer_found_after_stopping_only_corrects_the_bill(self):
        harness = self.open(faults={"标题": "blind"}, usage={"fee": 1}, limits={"calls": 5, "fee": 9})
        first = harness.submit(task(cost={"fee": 4}))["request"]["request_id"]
        self.clock.now += 60
        self.assertEqual(harness.resume("r1")["positions"][0]["state"], "unresolved")
        self.assertEqual(harness.balance("r1"), {"calls": 4, "fee": 5})
        path = self.executor.folder / f"{first}.json"
        path.write_text(path.read_text(encoding="utf-8").replace('"hidden": true', '"hidden": false'), encoding="utf-8")
        for _ in range(2):
            done = harness.resume("r1")
        self.assertEqual((done["positions"][0]["state"], done["positions"][0]["items"]), ("unresolved", []))
        self.assertEqual(done["balance"], {"calls": 4, "fee": 8})
        events = [e["kind"] for e in harness.query("r1", first)["request"]["events"]]
        self.assertEqual(events, ["reserved", "sent", "delivering", "accepted", "unknown", "unresolved", "unresolved"])

    def test_result_arriving_at_the_deadline_is_not_overwritten(self):
        """对账没有查到、尚未登记停位的间隙里结果到了，不能再被停位覆盖。"""
        harness = self.open(faults={"标题": "blind"})
        first = harness.submit(task())["request"]["request_id"]
        self.clock.now += 60
        late = Receipt("completed", '[{"title": "短"}]')
        harness._lookup = lambda request_id, sending: harness._receive(first, late)
        self.assertEqual(harness.resume("r1")["positions"][0]["state"], "received")

    def test_newer_data_format_is_left_untouched(self):
        self.open()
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

    def test_unresolved_gap_filling_goes_on_filling_the_gap(self):
        """补缺自己结果不明，用户决定再执行：仍只要所缺的一项，不重出已有的完整项。"""
        two = {"items": 2, "fields": ["title", "why"]}
        harness = self.open(faults={"标题": "partial"}, reconcile_s=0)
        first = harness.submit(task(returns=two))["request"]["request_id"]
        harness.executor.faults["标题"] = "blind"
        gap = harness.submit(task(returns={**two, "items": 1}), {"predecessor": first, "reason": "fill_gap"})
        self.assertEqual(harness.resume("r1")["positions"][0]["state"], "unresolved")
        decision = {"choice": "reexecute", "by": "me", "basis": "再来"}
        done = harness.resume("r1", gap["request"]["request_id"], decision)
        self.assertEqual((done["request"]["reason"], done["request"]["task"]["returns"]["items"]), ("fill_gap", 1))
        self.assertEqual((len(done["position"]["items"]), done["position"]["complete"]), (2, True))

    def test_gap_of_an_undelivered_task_is_not_patched(self):
        harness = self.open(faults={"标题": "truncate"})
        first = harness.submit(task())
        self.assertIn("送达不符", harness.submit(task(), again(first, "fill_gap"))["reason"])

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
