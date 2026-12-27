"""留下的机会换任务：登记替换和登记请求由数据库排定先后，原任务和替代任务最多派发一个。"""

import threading
import unittest

from support import FIELDS, SearchCase, grant, row, task

from contracts.codec import ContractError, digest, parse
from contracts.search import TaskSpec
from harness import Refused

PLACE = "b1/o2"


def ref(item):
    return digest(parse(TaskSpec, item))


class AssignTest(SearchCase):
    def begin(self, run_id="s1", held=(PLACE,), outputs=1, **changes):
        """两行计划，第二个机会准许调整，什么都还没有派发。outputs 是它原来的任务要几份。"""
        self.first, self.kept, self.other = row("T-1", "标题一"), {**row("T-2", "标题二"), "outputs": outputs}, row("T-3", "标题三")
        plan = {
            "schema": "task-plan/1", "spec_ref": "s", "matrix_ref": "m", "algorithm": "a", "direction_order": ["d"],
            "rows": [{"batch": "b1", "opportunity": f"o{i}", "task_id": item["id"], "task_ref": ref(item)}
                     for i, item in enumerate((self.first, self.kept), 1)],
            "tasks": [self.first, self.kept], "unselected": [], "excluded": [], "unresolved_limits": [], "truncated": 0, "resources": {},
            "mode": "FEEDBACK_REASSIGN", "held": list(held)}
        harness = self.attach()
        harness.open_run(run_id, "search", {**grant(id="s", uses=["ideation", "probe"], limits={"calls": 9, "images": 1}), **changes})
        harness.record(run_id, "plan", "plan", plan)
        self.ref = harness.query(run_id)["records"]["plan/plan"]
        return harness

    def job(self, item, opportunity="o2", run_id="s1", **changes):
        return task(
            item["id"], item["text"], run_id=run_id, grant_id="s", use="ideation", returns={"items": 1, "fields": FIELDS},
            source={"plan_ref": self.ref, "batch": "b1", "opportunity": opportunity, "task_ref": ref(item)}, **changes)

    def now(self, harness, run_id="s1"):
        plan, _ = harness.current_plan(run_id)
        return [(item.opportunity, item.task_id, item.replaces) for item in plan.rows]

    def holding(self, harness, run_id="s1"):
        """提出的一方给的再核办法：那份回答还是 yes 才放行。"""
        def still():
            if harness.recorded(run_id, "finding")["Q"] != {"answer": "yes"}:
                raise Refused("CONFLICT", "回答刚改过")
        return still

    def test_only_the_current_task_can_be_sent(self):
        harness = self.begin()
        before = harness.query("s1")["balance"]
        self.assertEqual(harness.submit(self.job(self.other))["status"], "INVALID_INPUT", "没有登记替换，不能自行换题")
        self.assertEqual(harness.assign("s1", PLACE, self.other, {"why": "x"}), {"status": "OK", "changed": True})
        self.assertEqual((self.now(harness), harness.query("s1")["balance"]), ([("o1", "T-1", None), ("o2", "T-3", "T-2")], before))
        self.assertEqual(harness.submit(self.job(self.kept))["status"], "INVALID_INPUT")
        done = harness.submit(self.job(self.other))
        self.assertEqual((done["status"], self.received()), ("OK", 1))
        self.assertEqual(harness.query("s1", done["request"]["request_id"])["request"]["task"]["task_id"], "T-3")
        self.assertEqual(harness.recorded("s1", "plan")["plan"]["rows"][1]["task_id"], "T-2", "封存的计划不变")
        self.assertEqual(harness.recorded("s1", "assignment")[PLACE]["basis"], {"why": "x"})

    def test_nothing_changes_after_dispatch(self):
        for name, sent in (("原任务", None), ("替代任务", 1)):
            with self.subTest(name):
                run_id = f"s{name}"
                harness = self.begin(run_id)
                if sent:
                    harness.assign(run_id, PLACE, self.other, {})
                item = self.other if sent else self.kept
                self.assertEqual(harness.submit(self.job(item, run_id=run_id))["status"], "OK")
                for wanted in (row("T-4", "标题四"), *([None] if sent else [])):
                    answer = harness.assign(run_id, PLACE, wanted, {})
                    self.assertEqual((answer["status"], "已经派发" in answer["reason"]), ("CONFLICT", True))
                self.assertEqual(self.now(harness, run_id)[1][1], item["id"])
                same = harness.assign(run_id, PLACE, self.other if sent else None, {})
                self.assertEqual(same, {"status": "OK", "changed": False}, "重复登记同一项不算更改")

    def test_withdrawing_restores_the_original(self):
        harness = self.begin()
        harness.assign("s1", PLACE, self.other, {"why": "x"})
        self.assertTrue(harness.assign("s1", PLACE, None)["changed"])
        self.assertFalse(harness.assign("s1", PLACE, None)["changed"])
        again = self.attach()
        self.assertEqual(self.now(again)[1], ("o2", "T-2", None))
        self.assertEqual((again.submit(self.job(self.other))["status"], again.submit(self.job(self.kept))["status"]), ("INVALID_INPUT", "OK"))

    def test_a_different_replacement_needs_a_withdrawal_first(self):
        harness = self.begin()
        for given, answer in (
            ((self.other, {"why": "x"}), "OK"), ((self.other, {"why": "x"}), "OK"), ((self.other, {"why": "y"}), "CONFLICT"),
            ((row("T-4", "标题四"), {"why": "x"}), "CONFLICT"), ((None,), "OK"), ((self.other, {"why": "y"}), "OK")):
            self.assertEqual(harness.assign("s1", PLACE, *given)["status"], answer)
        self.assertEqual((self.now(harness)[1], harness.recorded("s1", "assignment")[PLACE]["basis"]), (("o2", "T-3", "T-2"), {"why": "y"}))

    def test_what_no_longer_holds_is_not_registered(self):
        """登记请求时再核不成立：不登记，也不占额度。撤回替换之前原任务也不能发，撤回后照常。"""
        harness = self.begin()
        harness.record("s1", "finding", "Q", {"answer": "yes"})
        harness.assign("s1", PLACE, self.other, {})
        harness.record("s1", "finding", "Q", {"answer": "no"}, revise=True)
        before = harness.query("s1")["balance"]
        late = harness.submit(self.job(self.other), still=self.holding(harness))
        self.assertEqual((late["status"], late["reason"]), ("CONFLICT", "回答刚改过"))
        self.assertEqual((harness.query("s1")["positions"], harness.query("s1")["balance"]), ([], before))
        self.assertEqual(harness.submit(self.job(self.kept))["status"], "INVALID_INPUT", "撤回之前原任务也不能发")
        harness.assign("s1", PLACE, None)
        self.assertEqual(harness.submit(self.job(self.kept))["status"], "OK")

    def test_a_record_is_kept_only_while_it_holds(self):
        """保存记录时再核不成立就不存，旧的不动。内容与已存的相同时不必再核。"""
        harness = self.begin()
        harness.record("s1", "finding", "Q", {"answer": "no"})
        with self.assertRaises(Refused):
            harness.record("s1", "consent", "Q", {"answer": "yes"}, revise=True, still=self.holding(harness))
        self.assertEqual(harness.recorded("s1", "consent"), {})
        harness.record("s1", "finding", "Q", {"answer": "yes"}, revise=True)
        harness.record("s1", "consent", "Q", {"answer": "yes"}, revise=True, still=self.holding(harness))
        harness.record("s1", "finding", "Q", {"answer": "no"}, revise=True)
        harness.record("s1", "consent", "Q", {"answer": "yes"}, revise=True, still=self.holding(harness))
        with self.assertRaises(Refused):
            harness.record("s1", "consent", "Q", {"answer": "maybe"}, revise=True, still=self.holding(harness))
        self.assertEqual(harness.recorded("s1", "consent"), {"Q": {"answer": "yes"}})

    def turned_away(self, harness, item, run_id="s1", **changes):
        """交出去一次，执行端没有收下。返回请求号。"""
        harness.executor.faults[item["text"]] = "reject"
        done = harness.submit(self.job(item, run_id=run_id, **changes))["request"]
        self.assertEqual((done["state"], done["taken"]), ("not_accepted", False))
        return done["request_id"]

    def test_one_never_taken_can_still_be_changed(self):
        """执行端没有收下过的，两个方向都能换：以它为前序接着发，只收一次。收下之后就不能再换。"""
        for name, first, then in (("撤回", "other", "kept"), ("换上", "kept", "other")):
            with self.subTest(name):
                run_id = f"s{name}"
                harness, before = self.begin(run_id), self.received()
                calls = harness.balance(run_id)["calls"]
                first, then = getattr(self, first), getattr(self, then)
                if name == "撤回":
                    harness.assign(run_id, PLACE, self.other, {})
                request = self.turned_away(harness, first, run_id)
                self.assertEqual((harness.resume(run_id)["refused"], self.received() - before), ([], 0), "该发哪一项还没有定，不自行重发")
                self.assertIn("不算派发", harness.query(run_id)["positions"][0]["next"])
                follow = {"predecessor": request, "reason": "user_request"}
                self.assertEqual(harness.submit(self.job(first, run_id=run_id), follow)["status"], "CONFLICT", "任务没换，只能沿用原来的身份")
                self.assertEqual(harness.assign(run_id, PLACE, None if name == "撤回" else self.other, {})["changed"], True)
                self.assertEqual((harness.resume(run_id, request)["refused"], self.received() - before), ([], 0), "已经换掉的，指明了也不发")
                self.assertEqual(harness.submit(self.job(first, run_id=run_id), resend=True)["status"], "INVALID_INPUT")
                self.assertEqual(harness.submit(self.job(then, run_id=run_id), follow)["status"], "OK")
                self.assertEqual((harness.resume(run_id)["refused"], self.received() - before), ([], 1))
                self.assertEqual(harness.balance(run_id)["calls"], calls - 2, "没被收下的那次和收下的这次")
                self.assertEqual(harness.assign(run_id, PLACE, self.other if name == "撤回" else None, {})["status"], "CONFLICT")

    def test_a_resend_checks_the_grounds_again(self):
        """替换登记过、没有被收下，依据随后改了：再发时在写事务里拦下。改回来就能发。指明请求恢复或重复提交，都不再发。"""
        harness = self.begin()
        harness.record("s1", "finding", "Q", {"answer": "yes"})
        harness.assign("s1", PLACE, self.other, {})
        request = self.turned_away(harness, self.other)
        for answer, status, count in (("no", "CONFLICT", 0), ("yes", "OK", 1)):
            harness.record("s1", "finding", "Q", {"answer": answer}, revise=True)
            self.assertEqual((harness.resume("s1", request)["refused"], harness.submit(self.job(self.other))["status"], self.received()), ([], "OK", 0))
            before = harness.balance("s1")["calls"]
            done = harness.submit(self.job(self.other), still=self.holding(harness), resend=True)
            self.assertEqual((done["status"], self.received(), before - harness.balance("s1")["calls"]), (status, count, count), "登记时就拦下，不白花次数")

    def test_a_change_between_registering_and_taking_stops_it(self):
        """请求已经登记，执行端收下之前依据改了、或任务换掉了：在收下的那个事务里拦住，留作没有被收下。"""
        for name in ("依据改了", "任务换掉了"):
            with self.subTest(name):
                run_id = f"s{name}"
                harness, before = self.begin(run_id), self.received()
                harness.record(run_id, "finding", "Q", {"answer": "yes"})
                harness.assign(run_id, PLACE, self.other, {})
                dispatch = harness._dispatch

                def late(*given):
                    if name == "依据改了":
                        harness.record(run_id, "finding", "Q", {"answer": "no"}, revise=True)
                    else:
                        self.assertEqual(harness.assign(run_id, PLACE, None)["status"], "OK")
                    return dispatch(*given)
                harness._dispatch = late
                self.assertEqual(harness.submit(self.job(self.other, run_id=run_id), still=self.holding(harness, run_id))["status"], "CONFLICT")
                place, = harness.query(run_id)["positions"]
                self.assertEqual((place["state"], place["requests"][0]["taken"], self.received() - before), ("not_accepted", False, 0))

    def test_a_check_that_breaks_counts_as_not_taken(self):
        """再核时出了任何错：登记时就不登记，收下时就算没有收下。不变成说不清，不占并发，之后照样能发。"""
        for error in (OSError("原件不在"), KeyError("记录不全"), ContractError("对不上"), RuntimeError("别的错")):
            for at in ("登记", "收下"):
                with self.subTest(type(error).__name__, at=at):
                    run_id = f"s{type(error).__name__}{at}"
                    harness, before, calls = self.begin(run_id, concurrency=1, limits={"calls": 99}), self.received(), []

                    def broken():
                        calls.append(1)
                        if len(calls) == (1 if at == "登记" else 2):
                            raise error
                    try:
                        status = harness.submit(self.job(self.kept, run_id=run_id), still=broken)["status"]
                    except (OSError, KeyError, RuntimeError) as raised:
                        status = raised
                    self.assertNotEqual(status, "OK")
                    places = harness.query(run_id)["positions"]
                    self.assertEqual([(item["state"], item["requests"][0]["taken"], item["running"]) for item in places],
                                     [] if at == "登记" else [("not_accepted", False, [])])
                    self.assertEqual(self.received(), before)
                    done = harness.submit(self.job(self.kept, run_id=run_id), still=lambda: None, resend=True)
                    self.assertEqual((done["status"], self.received() - before), ("OK", 1))

    def test_an_inner_write_never_leaves_half(self):
        """并入外层事务的写入：自己失败就撤回自己那部分，外层失败就一起撤回，都成了才一起生效。"""
        harness = self.begin()
        store = harness.store

        def inner(key, fail):
            with store.write() as db:
                db.execute("INSERT INTO records VALUES ('s1', 'finding', ?, 'x')", (key,))
                if fail:
                    raise ValueError(key)

        def kept():
            with store.read() as db:
                return [row["key"] for row in db.execute("SELECT key FROM records WHERE kind = 'finding' ORDER BY key")]
        with store.write():
            inner("成了", False)
            with self.assertRaises(ValueError):
                inner("自己失败", True)
        self.assertEqual(kept(), ["成了"])
        with self.assertRaises(ValueError), store.write():
            inner("外层失败", False)
            raise ValueError("外层")
        self.assertEqual(kept(), ["成了"])

    def test_what_cannot_be_told_is_not_changed(self):
        harness = self.begin()
        harness.assign("s1", PLACE, self.other, {})
        harness.executor.faults["标题三"] = "blind"
        done = harness.submit(self.job(self.other))["request"]
        self.assertEqual((done["state"], done["taken"], harness.assign("s1", PLACE, None)["status"]), ("unknown", True, "CONFLICT"))
        self.assertEqual(harness.query("s1", done["request_id"])["position"]["state"], "unknown")

    def test_one_past_its_reconciling_deadline_stays_unclear(self):
        """到截止仍查不清的已交给用户决定，之后才查明没有收下，也不自行换任务。"""
        harness, release = self.begin(request_timeout_s=1), threading.Event()
        harness.assign("s1", PLACE, self.other, {})
        executor, send = harness.executor, harness.executor.send
        executor.send = lambda *given: release.wait(9) and send(*given)
        executor.cancel = executor.lookup = lambda key: None
        request = harness.submit(self.job(self.other))["request"]["request_id"]
        self.clock.now += 61
        for moment in ("还没查明", "查明之后"):
            if moment == "查明之后":
                release.set()
                self.settle()
            harness.resume("s1")
            found = harness.query("s1", request)["request"]
            self.assertEqual((found["state"], found["taken"], self.received()), ("unresolved", None, 0), moment)
            self.assertEqual(harness.assign("s1", PLACE, None)["status"], "CONFLICT")
        self.assertIn("untaken", [item["kind"] for item in found["events"]])

    def test_parts_left_over_from_the_other_task(self):
        """原任务要两份、都没有被收下，换成只要一份的：多出来的那份不再发。换成也要两份的，余下那份在第一份收下之后仍能接着发。"""
        for outputs, want in ((1, 1), (2, 2)):
            with self.subTest(outputs):
                run_id = f"s{outputs}"
                harness, before = self.begin(run_id, outputs=2), self.received()
                left = [self.turned_away(harness, self.kept, run_id, slot=slot) for slot in ("s1", "s2")]
                other = {**self.other, "outputs": outputs}
                harness.assign(run_id, PLACE, other, {})
                for slot, request in list(zip(("s1", "s2"), left))[:outputs]:
                    done = harness.submit(self.job(other, run_id=run_id, slot=slot), {"predecessor": request, "reason": "user_request"})
                    self.assertEqual(done["status"], "OK")
                    self.assertEqual(harness.resume(run_id)["refused"], [])
                self.assertEqual(self.received() - before, want)

    def test_racing_a_change_with_a_resend_sends_exactly_one(self):
        """没有被收下的那一笔正要重发，同时又撤回替换、发原任务：只收下一次，收下的就是现行的那一项。"""
        for number in range(16):
            run_id = f"r{number}"
            harness, before = self.begin(run_id, limits={"calls": 99}), self.received()
            harness.assign(run_id, PLACE, self.other, {})
            request, start = self.turned_away(harness, self.other, run_id), threading.Barrier(3)

            def act(work):
                start.wait()
                work()
            threads = [threading.Thread(target=act, args=(work,)) for work in (
                lambda: harness.assign(run_id, PLACE, None), lambda: harness.submit(self.job(self.other, run_id=run_id), resend=True),
                lambda: harness.submit(self.job(self.kept, run_id=run_id), {"predecessor": request, "reason": "user_request"}))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertLessEqual(self.received() - before, 1)
            for place in harness.query(run_id)["positions"]:
                for item in place["requests"]:
                    if item["taken"]:
                        self.assertEqual(harness.query(run_id, item["request_id"])["request"]["task"]["task_id"], self.now(harness, run_id)[1][1])

    def test_what_was_on_record_at_a_moment(self):
        harness = self.begin()
        for answer in ("一", "二"):
            harness.record("s1", "finding", "Q", {"answer": answer}, revise=True)
            self.clock.now += 10
        seen = [harness.recorded("s1", "finding", before=self.clock.now - ago) for ago in (20, 15, 10, 0)]
        self.assertEqual(seen, [{}, {"Q": {"answer": "一"}}, {"Q": {"answer": "一"}}, {"Q": {"answer": "二"}}])
        self.assertEqual(harness.recorded("s1", "finding"), {"Q": {"answer": "二"}})

    def test_only_what_the_plan_allows(self):
        harness = self.begin()
        for place in ("b1/o1", "b1/o9", "b1"):
            self.assertEqual(harness.assign("s1", place, self.other, {})["status"], "INVALID_INPUT")
        fixed = self.begin("s2", held=())
        self.assertEqual(fixed.assign("s2", PLACE, self.other, {})["status"], "INVALID_INPUT")

    def test_a_revoked_or_expired_run_takes_no_replacement(self):
        harness = self.begin()
        harness.revoke("s1", "me", "停")
        self.assertEqual(harness.assign("s1", PLACE, self.other, {})["status"], "DENIED")
        late = self.begin("s2")
        self.clock.now += 3600
        self.assertEqual(late.assign("s2", PLACE, self.other, {})["status"], "DENIED")
        self.assertEqual(self.now(late, "s2")[1][1], "T-2")

    def test_another_session_cannot_change_a_led_run(self):
        harness, other = self.begin(request_timeout_s=1), self.attach()
        with harness.lead("s1"):
            self.assertEqual(other.assign("s1", PLACE, self.other, {})["status"], "CONFLICT")
        self.assertEqual(self.now(harness)[1][1], "T-2")

    def test_racing_a_dispatch_sends_exactly_one(self):
        """同时登记替换和派发：无论谁先，执行端最多收下一次，收下的就是现行任务。"""
        self.race(withdraw=False)

    def test_racing_a_withdrawal_sends_exactly_one(self):
        """同时撤回替换和派发，结果相同。"""
        self.race(withdraw=True)

    def race(self, withdraw):
        won = set()
        for number in range(24):
            run_id = f"r{number}"
            harness = self.begin(run_id, limits={"calls": 99})
            if withdraw:
                harness.assign(run_id, PLACE, self.other, {})
            wanted, before = None if withdraw else self.other, self.received()
            start, answers = threading.Barrier(3), {}

            def act(name, work):
                start.wait()
                answers[name] = work()["status"]
            works = {"换": lambda: harness.assign(run_id, PLACE, wanted, {}), "原": lambda: harness.submit(self.job(self.kept, run_id=run_id)),
                     "替": lambda: harness.submit(self.job(self.other, run_id=run_id))}
            threads = [threading.Thread(target=act, args=item) for item in works.items()]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            # 登记之后、收下之前换了任务的，那一笔留着记录，但执行端没有收下，不算发出。
            requests = [item for place in harness.query(run_id)["positions"] for item in place["requests"]]
            sent = [harness.query(run_id, item["request_id"])["request"]["task"]["task_id"] for item in requests if item["taken"] is not False]
            self.assertEqual(len(sent), self.received() - before, answers)
            self.assertIn(sent, ([], [self.now(harness, run_id)[1][1]]), answers)
            self.assertNotEqual((answers["原"], answers["替"]), ("OK", "OK"))
            won.add((answers["换"], answers["原"], answers["替"]))
        self.assertTrue(won)

    def test_the_check_is_repeated_when_the_request_is_registered(self):
        """核过任务之后、登记请求之前换了任务：原任务发不出去，也不占额度。"""
        harness = self.begin()
        keep, before = harness.store.keep, harness.query("s1")["balance"]

        def swap(content):
            harness.store.keep = keep
            harness.assign("s1", PLACE, self.other, {})
            return keep(content)
        harness.store.keep = swap
        self.assertEqual(harness.submit(self.job(self.kept))["status"], "INVALID_INPUT")
        self.assertEqual((harness.query("s1")["positions"], harness.query("s1")["balance"], self.received()), ([], before, 0))

    def test_extra_work_is_not_retried_on_its_own(self):
        """对照图没有被受理：resume 只对账，指明请求也一样。提出的一方说要再发才发，发出之后要给别的任务留够。"""
        harness = self.begin(limits={"calls": 3, "images": 2})
        harness.record("s1", "probe", "P-1", {"question_id": "Q-1"})
        harness.executor.faults["对照"] = "reject"
        job = {**self.job({**self.kept, "text": "对照"}), "use": "probe", "task_id": "P-1", "slot": "full", "source": None,
               "returns": {"items": 1, "fields": ["caption"], "images": 1}, "cost": {"images": 1}}
        tight = harness.submit(job, None, {"calls": 3})
        self.assertEqual((tight["status"], "另须留下 3" in tight["reason"], harness.query("s1")["positions"]), ("LIMIT", True, []))
        self.assertEqual(harness.submit(job, None, {"calls": 2, "fee": 9})["request"]["state"], "not_accepted", "用不到的资源不必留")
        request, = [item["requests"][0]["request_id"] for item in harness.query("s1")["positions"]]
        for named in (None, request):
            self.assertEqual((harness.resume("s1", named)["refused"], self.received()), ([], 0))
        self.assertIn("由提出的一方按现在的依据决定", harness.query("s1")["positions"][0]["next"])
        for leave, state, status in (({"images": 2}, "not_accepted", "LIMIT"), ({"calls": 1, "images": 1}, "received", "OK")):
            self.assertEqual(harness.submit(job, None, leave, resend=True)["status"], status)
            self.assertEqual(harness.query("s1", request)["request"]["state"], state)

    def test_a_contrast_picture_needs_its_own_permission(self):
        """对照图是单独的用途，须对应已登记的一次对照，和预览图共用图片额度。"""
        harness = self.begin()
        harness.record("s1", "probe", "P-1", {"question_id": "Q-1"})
        job = {**self.job(self.kept), "use": "probe", "task_id": "P-1", "slot": "full", "source": None,
               "returns": {"items": 1, "fields": ["caption"], "images": 1}, "cost": {"images": 1}}
        self.assertEqual(harness.submit({**job, "task_id": "P-2"})["status"], "INVALID_INPUT")
        self.assertEqual((harness.submit(job)["status"], harness.query("s1")["balance"]["images"]), ("OK", 0))
        self.assertEqual((harness.candidates("s1")["positions"], harness.previews("s1")["previews"]), ([], []), "不是方案，也不是预览图")
        strict = self.begin("s2", id="t", uses=["ideation"])
        strict.record("s2", "probe", "P-1", {"question_id": "Q-1"})
        self.assertEqual(strict.submit({**job, "run_id": "s2", "grant_id": "t"})["status"], "DENIED")


if __name__ == "__main__":
    unittest.main()
