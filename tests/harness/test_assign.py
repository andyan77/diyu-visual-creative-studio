"""留下的机会换任务：登记替换和登记请求由数据库排定先后，原任务和替代任务最多派发一个。"""

import threading
import unittest

from support import FIELDS, SearchCase, grant, row, task

from contracts.codec import digest, parse
from contracts.search import TaskSpec

PLACE = "b1/o2"


def ref(item):
    return digest(parse(TaskSpec, item))


class AssignTest(SearchCase):
    def begin(self, run_id="s1", held=(PLACE,), **changes):
        """两行计划，第二个机会准许调整，什么都还没有派发。"""
        self.first, self.kept, self.other = row("T-1", "标题一"), row("T-2", "标题二"), row("T-3", "标题三")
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

    def test_a_replacement_lapses_when_what_it_relies_on_changes(self):
        """依据改过，替换就不能派发，也不能登记。撤回后原任务照常。已经派发的不受影响，同一机会余下的份数照发。"""
        yes = {"answer": "yes"}
        for moment in ("登记前", "派发前", "派发后"):
            with self.subTest(moment):
                run_id = f"s{moment}"
                harness = self.begin(run_id)
                double = {**self.other, "outputs": 2}
                harness.record(run_id, "finding", "Q", yes)
                if moment == "登记前":
                    harness.record(run_id, "finding", "Q", {"answer": "no"}, revise=True)
                done = harness.assign(run_id, PLACE, double, {}, {"finding": {"Q": yes}})
                self.assertEqual(done["status"], "CONFLICT" if moment == "登记前" else "OK")
                if moment == "登记前":
                    self.assertEqual(self.now(harness, run_id)[1][1], "T-2")
                    continue
                if moment == "派发后":
                    self.assertEqual(harness.submit(self.job(double, run_id=run_id))["status"], "OK")
                harness.record(run_id, "finding", "Q", {"answer": "no"}, revise=True)
                late = harness.submit(self.job(double, run_id=run_id, slot="s2"))
                if moment == "派发后":
                    self.assertEqual(late["status"], "OK")
                    continue
                self.assertEqual((late["status"], "finding/Q 刚改过" in late["reason"], harness.query(run_id)["positions"]), ("CONFLICT", True, []))
                self.assertEqual(harness.submit(self.job(self.kept, run_id=run_id))["status"], "INVALID_INPUT", "撤回之前原任务也不能发")
                harness.assign(run_id, PLACE, None)
                self.assertEqual(harness.submit(self.job(self.kept, run_id=run_id))["status"], "OK")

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
        """同时登记替换和派发：无论谁先，都只发一次，发出的就是现行任务。"""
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
            wanted = None if withdraw else self.other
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
            sent = [place for place in harness.query(run_id)["positions"]]
            task_id = self.now(harness, run_id)[1][1]
            self.assertLessEqual(len(sent), 1)
            if sent:
                request = sent[0]["requests"][-1]["request_id"]
                self.assertEqual(harness.query(run_id, request)["request"]["task"]["task_id"], task_id, answers)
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
        """对照图没有被受理：resume 只对账。指明请求才重发，发出之后要给别的任务留够。"""
        harness = self.begin(limits={"calls": 3, "images": 2})
        harness.record("s1", "probe", "P-1", {"question_id": "Q-1"})
        harness.executor.faults["对照"] = "reject"
        job = {**self.job({**self.kept, "text": "对照"}), "use": "probe", "task_id": "P-1", "slot": "full", "source": None,
               "returns": {"items": 1, "fields": ["caption"], "images": 1}, "cost": {"images": 1}}
        tight = harness.submit(job, None, {"calls": 3})
        self.assertEqual((tight["status"], "另须留下 3" in tight["reason"], harness.query("s1")["positions"]), ("LIMIT", True, []))
        self.assertEqual(harness.submit(job, None, {"calls": 2, "fee": 9})["request"]["state"], "not_accepted", "用不到的资源不必留")
        request, = [item["requests"][0]["request_id"] for item in harness.query("s1")["positions"]]
        self.assertEqual((harness.resume("s1")["refused"], self.received()), ([], 0))
        self.assertIn("仍需要时", harness.query("s1")["positions"][0]["next"])
        for leave, state, refused in (({"images": 2}, "not_accepted", 1), ({"calls": 1, "images": 1}, "received", 0)):
            done = harness.resume("s1", request, leave=leave)
            self.assertEqual((done["request"]["state"], len(done["refused"])), (state, refused))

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
