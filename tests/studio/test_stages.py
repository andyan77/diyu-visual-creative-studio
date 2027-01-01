"""每一份现在到哪一步，只判一次；派发、占用、清单和提示都从这里取。规则见实施方案“按任务模型重做”。

缺陷反例：改之前在同样的操作下，实收数或交齐与应有的不符。防回归：改之前就对，改了也要对，写在“照旧”里。
应有的份数照用户的约定手算，实收只看受控执行端自己的账。判断都是替代数据。
"""

import copy
import itertools
import json
import unittest
from dataclasses import replace
from unittest import mock

from casting import SCHEMES, CastingCase
from test_goal import Maker
from test_judged_again import JudgedAgainCase

from contracts.review import Viewing
from harness import Harness
from harness.controlled import ControlledExecutor
from studio import Studio

MUST = {"direction": "d", "states": [{"dimension": f"v{at}", "state": f"v{at}s3"} for at in range(3)]}
THAT = "第0处第3种 第1处第3种 第2处第3种"


class Turns(Maker):
    """turns 是头几次送构思各会怎样。picture 是现在送预览图会怎样。"""

    turns, picture = [], None

    def _take_fault(self, text):
        if "选稿预览图" in text:
            return self.picture
        return (self.turns.pop(0) if self.turns else None) or super()._take_fault(text)

    def _answer(self, request, text, fault, pictures):
        return (ControlledExecutor if "选稿预览图" in text or fault == "fail" else Maker)._answer(self, request, text, fault, pictures)


class StageCase(JudgedAgainCase):
    def answer(self, question):
        if question.kind == "viewing":
            return Viewing(question_id=question.id, goods="一件", seen={"r0": "看到了"}, by=question.answer_by, stand_in=True)
        return super().answer(question)

    def open(self, goal=4, copies=1, turns=(), deny=(), calls=4, pictures=False, at_once=1, **more):
        """首次运行。turns 是头几次送构思的结果，deny 是任务写到这几处的那一次会怎样，不另写就是拒收。at_once 是同时送几份。pictures 为真时每份要一张图，先一张都出不成。"""
        self.commission = {
            "schema": "commission/1", "id": "goal", "version": "1", "project": self.commission["project"], "lead": "主责", "discovery": 0,
            "text": f"{goal} 套", "goal": {"count": goal, "rule": "exact", "quote": f"{goal} 套"}, **more}
        self.matrix, Maker.made = self.rules(copies), {}
        if pictures:
            self.matrix["search_directions"][0]["operators"][0]["links"].append("r0")
            self.matrix["views"] = [{"id": "full", "text": "看全身"}]
            self.matrix["relations"][0] |= {"confirmed_by": "preview", "views": ["full"]}
        self.maker = Turns(self.home / "controlled")
        self.maker.turns, self.maker.picture = [*turns], "reject" if pictures else None
        self.maker.faults.update(deny if isinstance(deny, dict) else dict.fromkeys(deny, "reject"))
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], self.maker))
        self.now = Studio(self.sessions[-1])
        self.grant |= {"limits": {"calls": 60, "images": 30} if pictures else {"calls": calls}, "uses": ["ideation", "preview"] if pictures else ["ideation"], "concurrency": at_once}
        self.assertEqual(self.now.run("r1", self.commission, self.matrix, self.grant)["status"], "OK")
        self.maker.faults.clear()
        self.grant |= {"limits": {"calls": 60, "images": 30} if pictures else {"calls": 40}}
        self.sent = self.got()

    def grow(self):
        self.assertEqual(self.now.raise_limits("r1", "more", {"calls": 8}, "local-user", "够用")["status"], "OK")

    def ideas(self):
        return sum(number + 1 for number in Maker.made.values())

    def resumed(self, run_id, made, *given):
        """恢复，实收应是 made 份。再恢复一次、换一个新的会话再恢复一次，都不再多收。"""
        for expected in (made, 0, 0):
            before = self.got()
            done = self.now.resume(run_id, *given)
            self.assertEqual((done["status"], self.got() - before), ("OK", expected), done.get("refused"))
            self.deliver(run_id)
            self.now = Studio(self.now.harness)
        self.sent = self.got()

    def owes(self, run_id="r1"):
        return [item["kind"] for item in self.deliver(run_id).get("lacking", [])]

    def place(self, text=THAT, use="ideation", run_id="r1"):
        """写着这几处的那一项任务，在这次运行里的位置。"""
        plan = self.now.harness.current_plan(run_id)[0]
        tasks = {task.id: " ".join(f"第{item.dimension[1:]}处第{item.state[-1]}种" for item in task.states) for task in plan.tasks}
        row, = (row for row in plan.rows if text in tasks[row.task_id])
        return f"{row.batch}/{row.opportunity}"

    def request(self, position, run_id="r1"):
        return next(item["requests"][-1]["request_id"] for item in self.now.harness.query(run_id)["positions"] if item["position"].startswith(position))

    def named(self, text=THAT, run_id="r1"):
        return next(name for name, item in self.now.harness.recorded(run_id, "candidate").items() if text in item["proposal"])


class CountTest(StageCase):
    """一项任务要几份时，按份算，不按整行算。"""

    def test_one_done_or_unclear_and_the_rest_filled_elsewhere(self):
        """一份已收、或回执不明，同题另一份没发出去，别处补齐了：恢复一份不做。"""
        for first, options in (("收到", {"turns": ["reject"]}), ("不明", {"deny": {"第0处第3种": "blind", "第1处第1种": "reject"}, "at_once": 4})):
            with self.subTest(first):
                self.setUp()
                self.open(copies=2, **options)
                states = sorted(item["state"] for item in self.now.harness.query("r1")["positions"])
                self.assertEqual(states, sorted(["received"] * (3 if first == "收到" else 2) + ["not_accepted"] + ["unknown"] * (first == "不明")))
                self.deliver()
                self.assertEqual(self.now.extend("more", "r1", {**self.grant, "id": "g-more"}, count=5)["status"], "OK")
                self.deliver("more")
                self.grow()
                self.resumed("r1", 0)

    def test_short_of_one_makes_one(self):
        """每题两份。四套提到五套，只做一份。还差一套、剩下一项有两份没发，也只做一份；这份判了不合格，可以再补一份。"""
        self.open(copies=2)
        self.deliver()
        self.more("five", 5, 1)
        self.deliver("five")
        self.judge("five", *self.fresh("five", "r1"), "rejected")
        self.resumed("five", 1)
        self.assertTrue(self.deliver("five")["fulfilled"])
        self.setUp()
        self.open(copies=2)
        self.deliver()
        self.more("s", 6, 0, dispatch=False)
        self.more("b", 8, 2)
        self.deliver("b")
        self.judge("b", min(self.fresh("b", "r1")), "rejected")
        self.resumed("s", 1)

    def test_a_rejected_copy_does_not_stand_for_a_good_one(self):
        """同题两份，一份不合格、一份合格，另一项没发出去。别处另补两套，合格的共三套，这里要四套：还要做一份。"""
        self.open(copies=2, turns=[None, None, "reject", "reject"])
        self.deliver()
        self.judge("r1", self.pool("r1")[0], "rejected")
        self.grow()
        # 没发出去的那一项恢复就会发，先占着，别处补的是另一种做法。
        self.more("more", 5, 2)
        self.deliver("more")
        self.resumed("r1", 1)

    def test_what_was_carried_on_still_leaves_its_sister_open(self):
        """同题一份做成了、被别处带走，另一份没发出去：那不算别处做过这一项，缺一份照样做得。"""
        self.open(copies=2, turns=["reject"])
        self.deliver()
        self.more("more", 4, 0, dispatch=False)
        self.grow()
        self.resumed("r1", 1)
        self.assertTrue(self.deliver("r1")["fulfilled"])


class KindTest(CastingCase):
    """按作用补，一次交两份的，也按份算。"""

    def setUp(self):
        super().setUp()
        # 同一项任务的两份，原文不能一样，否则算同一份方案。
        serial = itertools.count(1)
        plain = ControlledExecutor._answer

        def answer(*given):
            found = plain(*given)
            items = json.loads(found.raw) if found.raw and found.raw.startswith("[") else []
            return replace(found, raw=json.dumps([{**item, "proposal": f"{item['proposal']}（第{next(serial)}稿）"} for item in items], ensure_ascii=False)) if items and "proposal" in items[0] else found
        patched = mock.patch.object(ControlledExecutor, "_answer", answer)
        patched.start()
        self.addCleanup(patched.stop)

    def scheme(self, name):
        return next(kind for text, kind in SCHEMES.items() if text in self.saved()[name]["proposal"])

    def lead(self, question):
        found = super().lead(question)
        if question.kind == "observation":
            found["effects"]["cast"] = "not_applicable"
        return found

    def test_two_of_a_kind_are_made_once(self):
        """舞台要两个，那一项一次交两份。旧计划没有派发，另一次也来补：不论哪边先做，一共只做两份、出两张图。"""
        stage = [{"relation": "scene", "effect": "stage"}]
        self.matrix = copy.deepcopy(self.matrix)
        for way in self.matrix["search_directions"]:
            way["operators"] = [
                {**use, "outputs": 2, "scope": place} if double else use for use in way["operators"] for double in ([item for item in use.get("fills", ()) if item["effect"] == "stage"],)
                for place in ((use["scope"], "再一处", "另一处") if double else (None,))]
        self.commission["wanted"] = [{**want, "count": 2 if want["effect"] == "stage" else want.get("count", 1)} for want in self.commission["wanted"]]
        for stuck in (False, True):
            with self.subTest("旧计划当时发不了" if stuck else "旧计划恢复就会发"):
                if stuck:
                    self.setUp()
                    self.matrix, self.commission = self.again
                self.again = copy.deepcopy((self.matrix, self.commission))
                self.begin()
                ideas, drawn = self.got(use="idea"), self.got(use="image")
                self.ok(self.extend("plan", "r1", self.another("g-plan", images=60, calls=60), fill=stage, dispatch=False))
                with mock.patch.object(Harness, "barred", lambda *given, **more: "额度用完") if stuck else mock.MagicMock():
                    self.extend("other", "r1", self.another("g-other", images=60, calls=60), fill=stage)
                self.now.resume("other")
                self.answer("other")
                self.assertEqual(self.got(use="idea") - ideas, 2 if stuck else 0)
                for _ in range(2):
                    self.now.resume("plan")
                    self.answer("plan")
                self.assertEqual((self.got(use="idea") - ideas, self.got(use="image") - drawn), (2, 2))


class MustTest(StageCase):
    """用户写明必试的，和套数各算各的。"""

    def test_the_one_that_is_both_is_made(self):
        """还差一套，普通的和必试的都没发出去，不论谁排在前面：只做必试的那份，两样都齐。"""
        for other in ("第0处第0种", "第0处第2种"):
            with self.subTest(other):
                self.setUp()
                self.open(deny=["第0处第3种", other], required=[MUST])
                self.deliver()
                self.more("more", 3, 1)
                self.deliver("more")
                self.grow()
                self.resumed("r1", 1)
                self.assertEqual(self.owes(), [])

    def test_the_count_met_elsewhere_does_not_cancel_it(self):
        """必试的没发出去，套数别处已经补齐：照样做必试的那一份。两项必试要求重叠的，两份都做。"""
        for required, made in (([MUST], 1), ([MUST, {**MUST, "states": MUST["states"][:2]}], 2)):
            with self.subTest(made):
                self.setUp()
                self.open(deny=["第0处第3种", "第1处第3种"][:made], required=required)
                self.deliver()
                self.now.extend("more", "r1", {**self.grant, "id": "g-more"}, count=5)
                self.deliver("more")
                self.sent = self.got()
                self.grow()
                self.resumed("r1", made)
                self.assertEqual(self.owes(), [])

    def test_made_elsewhere_is_made(self):
        """用户点名让别处续做必试的那一项，做成了：原来的运行不再说欠。"""
        self.open(deny=["第0处第3种"], required=[MUST])
        self.deliver()
        self.assertEqual(self.owes(), ["required", "goal"])
        done = self.now.extend("x", "r1", {**self.grant, "id": "g-x"}, resumed=[self.place()])
        self.assertEqual(done["status"], "OK", done.get("reasons"))
        self.deliver("x")
        self.assertEqual(self.owes(), [])

    def test_one_whole_answer_is_enough(self):
        """必试的那一项要两份，交回完整的一份：算试过。"""
        self.open(copies=2, turns=["reject"], calls=2, goal=1, required=[{"direction": "d"}])
        self.assertNotIn("required", self.owes())

    def test_one_that_will_not_go_says_what_does(self):
        """必试的构思还没做，就被撤了权，或试满三次没被收下：不叫人恢复，写明怎样才行。试满次数的，照做就齐。"""
        for withdrawn in (True, False):
            with self.subTest(withdrawn):
                self.setUp()
                self.open(goal=3, required=[MUST], deny=["第0处第3种"], calls=3)
                request = self.request(self.place())
                self.grow()
                if withdrawn:
                    self.now.revoke("r1", "local-user", "停这一份", request)
                for _ in range(0 if withdrawn else 2):
                    self.maker.turns = ["reject"]
                    self.now.resume("r1")
                told = next(item["next"] for item in self.deliver("r1")["lacking"] if item["kind"] == "required")
                self.assertTrue(told.startswith("恢复不会再做它"), told)
                self.maker.turns = []
                self.resumed("r1", 0)
                if not withdrawn:
                    self.assertEqual(self.now.resume("r1", request, {"choice": "reexecute", "by": "local-user", "basis": "再试一次"})["status"], "OK")
                    self.assertEqual(self.owes(), [])

    def test_tried_and_rejected_is_tried(self):
        """照旧：必试的试过、判了不合格，不再说没试，但不抵套数。"""
        self.open(required=[MUST])
        self.deliver()
        self.judge("r1", self.named(), "rejected")
        self.assertEqual(self.owes(), ["goal"])


class WhoseTest(StageCase):
    """谁的成果算数。从头另做的是另一次探索。"""

    def test_another_search_neither_fills_nor_blocks(self):
        """首次运行欠一套。从头另做、再从那边接续，做得再多，也不抵这一次的，恢复照做。必试的同样。"""
        for required in ([], [MUST]):
            with self.subTest(bool(required)):
                self.setUp()
                self.open(deny=["第0处第3种"] if required else (), turns=() if required else ["reject"], required=required)
                self.deliver()
                self.assertEqual(self.now.run("other", self.commission, self.matrix, {**self.grant, "id": "g-other"})["status"], "OK")
                self.deliver("other")
                self.assertEqual(self.now.extend("more", "other", {**self.grant, "id": "g-more"}, count=6)["status"], "OK")
                self.deliver("more")
                self.assertFalse(self.deliver("r1")["fulfilled"])
                self.grow()
                self.resumed("r1", 1)
                self.assertTrue(self.deliver("r1")["fulfilled"])

    def test_passing_it_on_does_not_change_whose_it_is(self):
        """从头另做的四套，被那边的接续带过去、又新做一套：这边的接续只抵那新做的一套，带过去的不算。"""
        self.open()
        self.deliver()
        self.assertEqual(self.now.run("other", self.commission, self.matrix, {**self.grant, "id": "g-other"})["status"], "OK")
        self.deliver("other")
        self.sent = self.got()
        self.more("x", 5, 1, parent="other")
        self.deliver("x")
        self.more("y", 6, 1)
        self.assertEqual(self.deliver("y")["amounts"]["goal"]["short"], 0)


class ClosedTest(StageCase):
    """撤了权、转交了的，不占名额，也不抹掉做过的。"""

    def two_left(self, copies, must):
        """还差一套，两份没有发出去。"""
        self.open(copies=copies, turns=() if must else ["reject", "reject"], deny=["第0处第3种", "第0处第0种"] if must else (), required=[MUST] if must else [])
        self.deliver()
        self.more("more", 3, 1)
        self.deliver("more")
        self.grow()
        waiting = [item["position"] for item in self.now.harness.query("r1")["positions"] if item["state"] == "not_accepted"]
        self.assertEqual(len(waiting), 2)
        return waiting

    def test_what_was_withdrawn_makes_room(self):
        """撤掉两份里的哪一份，另一份都补得上，只补一份。撤的是必试那份，必试照样写欠着。"""
        for copies, must, at in ((1, False, 0), (1, False, 1), (2, False, 0), (2, False, 1), (1, True, None)):
            with self.subTest(copies=copies, must=must, at=at):
                self.setUp()
                waiting = self.two_left(copies, must)
                gone = next(item for item in waiting if item.startswith(self.place())) if must else waiting[at]
                made = self.got()
                self.assertEqual(self.now.revoke("r1", "local-user", "停这一份", self.request(gone))["status"], "OK")
                self.assertEqual(self.got(), made)
                self.resumed("r1", 1)
                self.assertEqual(self.owes(), ["required"] if must else [])

    def test_what_was_handed_over_makes_room(self):
        """两份里的一份转给别的接续，还没有做：另一份补得上。转过去的是用户点名要做的，恢复那边照做。"""
        for at in (0, 1):
            with self.subTest(at):
                self.setUp()
                gone = self.two_left(1, False)[at]
                done = self.now.extend("moved", "r1", {**self.grant, "id": "g-moved"}, resumed=[gone.rpartition("/")[0]], dispatch=False)
                self.assertEqual(done["status"], "OK", done.get("reasons"))
                self.resumed("r1", 1)
                self.assertEqual(self.owes(), [])
                self.resumed("moved", 1)


class PictureTest(StageCase):
    """构思有了、缺必要的图：只补图，不重做构思。图不会再有的，不叫人先判完。"""

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, Turns, "picture", None)

    def opened(self, goal=4, **more):
        self.open(goal, pictures=True, **more)
        self.assertEqual((self.ideas(), self.got()), (goal, goal))

    def test_a_must_keeps_its_right_to_a_picture(self):
        """必试的只差图，别处的套数已经排够：图照样送得出去。送成以后不再欠，构思没有重做，再恢复不多花。"""
        for count in (4, 5):
            with self.subTest(count):
                self.setUp()
                self.opened(required=[MUST])
                first = next(name for name in self.pool("r1") if name != self.named())
                self.now.extend("more", "r1", {**self.grant, "id": "g-more"}, count=count, candidates=[first], basis="另选新的")
                ideas = self.ideas()
                self.assertIn("required", self.owes())
                self.maker.picture = None
                self.now.resume("r1")
                self.assertNotIn("required", self.owes())
                self.assertEqual(self.ideas(), ideas)
                self.resumed("r1", 0)

    def test_two_runs_waiting_for_pictures_do_not_wait_for_each_other(self):
        """两次运行的方案都缺图：照提示恢复，两边都交得齐。"""
        self.opened()
        self.now.extend("more", "r1", {**self.grant, "id": "g-more"}, count=5, candidates=self.pool("r1")[:1], basis="另选新的")
        self.maker.picture = None
        for _ in range(4):
            for run in ("r1", "more"):
                self.now.resume(run)
                self.deliver(run)
        self.assertEqual([self.deliver(run)["fulfilled"] for run in ("r1", "more")], [True, True])

    def walk_out(self, run_id, count, made):
        """清单说接续就接续，走得到交齐。"""
        told = next(item["next"] for item in self.deliver(run_id)["lacking"] if item["kind"] == "goal")
        self.assertIn(f"extend --count {count}", told)
        ideas = self.ideas()
        done = self.now.extend("last", run_id, {**self.grant, "id": "g-last"}, count=count)
        self.assertEqual((done["status"], self.ideas() - ideas), ("OK", made), done.get("reasons"))
        self.assertTrue(self.deliver("last")["fulfilled"])
        self.assertTrue(self.deliver(run_id)["fulfilled"])

    def test_a_withdrawn_picture_is_not_waited_for(self):
        """三份里撤掉一张图：另两份照出，缺的一套另做一份。那张没有越权去出。"""
        self.opened(3)
        self.maker.picture = None
        gone = self.request(self.pool("r1")[0])
        self.now.revoke("r1", "local-user", "不要这张", gone)
        self.resumed("r1", 2)
        self.walk_out("r1", 3, 1)
        self.assertEqual(self.ideas() * 2 - 1, self.got())

    def test_a_picture_not_allowed_this_time_is_not_waited_for(self):
        """带来的一份缺图，这次又写明不出它的：照提示另做一份，交得齐。"""
        self.opened()
        self.now.extend("more", "r1", {**self.grant, "id": "g-more"}, count=5, candidates=self.pool("r1")[:1], basis="另选新的", views=[])
        self.maker.picture = None
        self.now.resume("more")
        self.walk_out("more", 5, 1)

    def test_one_refused_three_times_waits_for_the_user(self):
        """同一张图三次没被收下：别的补得上。必试的写明用户怎样决定，照做就齐。"""
        self.opened(3, required=[MUST])
        for _ in range(3):
            self.now.resume("r1")
        self.maker.picture = None
        self.resumed("r1", 0)
        more = self.now.extend("more", "r1", {**self.grant, "id": "g-more"}, count=3)
        self.assertEqual(more["status"], "OK", more.get("reasons"))
        self.deliver("more")
        done = self.deliver("r1")
        self.assertEqual([item["kind"] for item in done["lacking"]], ["required"])
        self.assertIn("--decide reexecute", done["lacking"][0]["next"])
        told = self.now.resume("r1", self.request(self.named()), {"choice": "reexecute", "by": "local-user", "basis": "再试一次"})
        self.assertEqual(told["status"], "OK", told.get("reasons"))
        self.assertEqual(self.owes(), [])

    def test_a_must_whose_picture_was_withdrawn_can_be_asked_for_again(self):
        """必试的图是用户自己撤的：如实写欠着。又要它了，照提示点名补这一张，不重做构思。"""
        self.opened(3, required=[MUST])
        self.maker.picture, name, ideas = None, self.named(), self.ideas()
        self.now.revoke("r1", "local-user", "不要这张", self.request(name))
        self.resumed("r1", 2)
        told = next(item["next"] for item in self.deliver("r1")["lacking"] if item["kind"] == "required")
        self.assertIn("--candidate", told)
        done = self.now.extend("a", "r1", {**self.grant, "id": "g-a"}, candidates=[name], views=[f"{name}/full"], basis="又要了")
        self.assertEqual(done["status"], "OK", done.get("reasons"))
        self.deliver("a")
        self.assertEqual((self.owes(), self.ideas()), ([], ideas))

    def test_an_unclear_picture_is_checked_first(self):
        """照旧：图的结果不明，先对账，不重发。"""
        self.opened(2)
        self.maker.picture = "blind"
        for _ in range(2):
            self.now.resume("r1")
        tries = [item["requests"] for item in self.now.harness.query("r1")["positions"] if item["use"] == "preview" and item["state"] == "unknown"]
        self.assertTrue(tries)
        self.assertEqual({len(item) for item in tries}, {1})


if __name__ == "__main__":
    unittest.main()
