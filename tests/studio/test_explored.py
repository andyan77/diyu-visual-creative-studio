"""做过的、现在占着的、还缺的，三件事分开核。规则见实施方案“第五次退回，按共同根因重做”。

做过哪些组合，只看受控执行端实收的正文，不看程序自己的账。判断都是替代数据。
"""

import unittest
from unittest import mock

from casting import CastingCase
from test_goal import Maker
from test_judged_again import JudgedAgainCase

from harness import Harness
from studio import Studio

EIGHT = {"places": 3, "choices": 2}


class ExploredCase(JudgedAgainCase):
    def times(self):
        """每种组合实收几次。"""
        return {key: number + 1 for key, number in Maker.made.items()}

    def each_once(self, kinds):
        self.assertEqual((len(self.times()), set(self.times().values())), (kinds, {1}), self.times())

    def planned(self, run_id):
        """这次计划里的任务，和执行端收下的正文对得上的组合。"""
        return {row.task_id for row in self.now.harness.current_plan(run_id)[0].rows}

    def cut(self, goal=True, calls=4, fault="reject"):
        """首次计划四份，一份被明确拒收，额度刚好用完：实收三份，留一份没有派出去。"""
        self.commission = {
            "schema": "commission/1", "id": "goal", "version": "1", "project": self.commission["project"], "lead": "主责", "discovery": 0, "text": "四套",
            **({"goal": {"count": 4, "rule": "exact", "quote": "四套"}} if goal else {"opportunities": 4})}
        self.matrix, Maker.made = self.rules(**EIGHT), {}
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], Maker(self.home / "controlled")))
        self.now = Studio(self.sessions[-1])
        self.grant |= {"limits": {"calls": calls}, "uses": ["ideation"], "concurrency": 1}
        self.now.harness.executor.faults["换搭配"] = fault
        self.assertEqual(self.now.run("r1", self.commission, self.matrix, self.grant)["status"], "OK")
        self.now.harness.executor.faults.clear()
        self.grant |= {"limits": {"calls": 200}}
        self.deliver()
        self.ids, self.sent = self.pool("r1"), self.got()
        self.each_once(3)


class NeverSentStaysOpenTest(ExploredCase):
    def test_what_was_only_planned_can_still_be_made(self):
        """八种组合，做四种；小计划占着第五种没有派发；另一支做到八套时先做三种。照提示接着补，第八种补得上，八种各做一次。"""
        for stop in (False, True):
            with self.subTest("撤掉小计划" if stop else "小计划留着"):
                self.setUp()
                self.start(4, space=EIGHT)
                self.more("s", 5, 0, dispatch=False)
                self.more("b", 8, 3)
                self.each_once(7)
                if stop:
                    self.now.revoke("s", "local-user", "不补了")
                self.walk("b", 8, 1)
                self.each_once(8)
                self.now.resume("s")
                self.each_once(8)

    def test_only_when_all_are_made_is_it_used_up(self):
        """还剩一种时补得上；八种都做过、又判掉一套，再要就如实说没有新的，一份不发。别处正占着的不说成用尽。"""
        self.start(4, space=EIGHT)
        self.more("a", 7, 3)
        self.deliver("a")
        self.more("b", 8, 1, parent="a")
        self.each_once(8)
        self.deliver("b")
        self.judge("b", self.ids[0], "rejected")
        step = next(item["next"] for item in self.deliver("b")["lacking"] if item["kind"] == "goal")
        self.assertIn("extend --count 8", step)
        self.assertIn("不够补时，接续会写明还剩几个，不派发", step)
        told = self.more("c", 8, 0, parent="b", status="GAP")["reasons"][0]
        self.assertIn("没有派发过的命题只剩 0 个", told)
        self.assertNotIn("别处", told)

    def test_held_elsewhere_is_not_called_used_up(self):
        """剩下的唯一一种，别处计划着、还会派发：写明在等谁，不说用尽。那边放开之后就补得上。"""
        self.start(4, space=EIGHT)
        self.more("s", 5, 0, dispatch=False)
        self.more("b", 8, 3)
        self.deliver("b")
        new = sorted(self.fresh("b", "r1"))
        for name in new:
            self.judge("b", name, "rejected")
        told = " ".join(self.more("c", 8, 0, parent="b", status="GAP")["reasons"])
        self.assertIn("别处已经排进计划、还会派发的，不重复排，不算用尽", told)
        self.now.revoke("s", "local-user", "不补了")
        self.more("d", 5, 1, parent="b")
        self.each_once(8)

    def test_refused_for_certain_was_never_made(self):
        """执行端明确没有收下的，不算做过：别处补的时候照样轮得到，做过以后原来那次恢复也不再发。"""
        for goal in (True, False):
            with self.subTest("约定了几套" if goal else "没有说几套"):
                self.setUp()
                self.cut(goal)
                self.more("a", 8, 5)
                self.each_once(8)
                self.deliver("a")
                self.assertEqual(self.now.raise_limits("r1", "more", {"calls": 4}, "local-user", "够用")["status"], "OK")
                self.assertEqual([item["status"] for item in self.now.resume("r1")["refused"]], ["CONFLICT"])
                self.each_once(8)


class MadeIsNotMadeAgainTest(ExploredCase):
    def test_an_old_plan_does_not_repeat_what_another_run_made(self):
        """小计划没有派发，同一种组合后来由别的接续做了又判掉：小计划确实又缺一套，恢复也不再发同一种；照提示另补一种新的。"""
        for space in (EIGHT, {}):
            with self.subTest(space or "125 种"):
                self.setUp()
                self.start(4, space=space)
                self.more("s", 5, 0, dispatch=False)
                self.more("b", 6, 1)
                self.deliver("b")
                self.more("g", 6, 1)
                self.deliver("g")
                self.assertEqual(self.planned("s"), self.planned("g"))
                for run in ("b", "g"):
                    for name in self.fresh(run, "r1"):
                        self.judge(run, name, "rejected")
                self.settled("s", self.pool("s"), 1, False)
                refused, = self.now.resume("s")["refused"]
                self.assertIn("运行 g 已经做过", refused["reason"])
                self.each_once(6)
                self.walk("s", 5, 1)
                self.each_once(7)

    def test_asking_for_that_very_one_again_still_works(self):
        """同样的情形，用户点名续做那个机会：那是他要再做一次，照做。"""
        self.start(4, space=EIGHT)
        self.more("s", 5, 0, dispatch=False)
        self.more("b", 6, 1)
        self.deliver("b")
        self.more("g", 6, 1)
        self.deliver("g")
        for run in ("b", "g"):
            for name in self.fresh(run, "r1"):
                self.judge(run, name, "rejected")
        place = self.now.harness.current_plan("s")[0].rows[0]
        told = self.now.shelf("s")["not_sent"][0]["next"]
        self.assertIn(f"--resume {place.batch}/{place.opportunity}", told)
        done = self.now.extend("again", "s", {**self.grant, "id": "g-again"}, resumed=[f"{place.batch}/{place.opportunity}"])
        self.assertEqual(done["status"], "OK", done.get("reasons"))
        self.assertEqual(sorted(self.times().values()), [1] * 5 + [2])

    def test_the_first_run_stops_once_its_number_is_met(self):
        """首次运行还欠一套时额度用完，别处做了另外的几种，套数已经够：增额再恢复，也不多做。"""
        self.cut()
        self.more("a", 5, 2)
        self.deliver("a")
        self.assertEqual(self.now.raise_limits("r1", "more", {"calls": 4}, "local-user", "够用")["status"], "OK")
        self.now.resume("r1")
        self.each_once(5)

    def test_another_run_opens_between_two_reads(self):
        """看一次运行要读好几遍“现在有哪些运行”。别的会话在任何两遍之间新登记一次接续，都照常答得出，不中断。"""
        self.start(4, space=EIGHT)
        self.more("s", 5, 0, dispatch=False)
        harness, other = self.now.harness, Harness(self.home, "local-user", self.grant["project"], Maker(self.home / "controlled"))
        self.sessions.append(other)
        read, calls = harness.runs, []

        def opening(at):
            def runs():
                found = read()
                calls.append(at)
                if len(calls) == at:
                    name = f"n{at}"
                    Studio(other).extend(name, "r1", {**self.grant, "id": name}, count=99, dispatch=False)
                return found
            return runs
        harness.runs = opening(0)
        self.assertEqual(self.now.query("s")["status"], "OK")
        times = len(calls)
        self.assertGreater(times, 1)
        for at in range(1, times + 1):
            with self.subTest(第几遍=at):
                calls.clear()
                harness.runs = opening(at)
                self.assertEqual(self.now.query("s")["status"], "OK")
                self.assertIn(f"n{at}", read())

    def test_starting_over_is_another_search(self):
        """从头另做是另一次探索，做过的组合照样可以再做。"""
        self.start(4, space=EIGHT)
        self.more("a", 6, 2)
        self.assertEqual(self.now.run("n1", self.commission, self.matrix, {**self.grant, "id": "gn"})["status"], "OK")
        self.assertEqual(self.got(), 10)


class KindsMadeOnceTest(CastingCase):
    def cut(self):
        """首次计划三类，一份被明确拒收，调用用完：那一类没有派出去。"""
        self.commission |= {"opportunities": 3}
        self.studio({"把场景放到街头": "reject"})
        self.grant |= {"limits": {"calls": 40, "images": 60}}
        done = self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True, dispatch=False))
        self.assertEqual(len(done["plan"]["rows"]), 3)

    def test_the_first_run_does_not_make_a_kind_filled_elsewhere(self):
        """首次运行有一类没有派出去、当时派不了，接续补到了。后来派得了再恢复，不重复补那一类；别的照做。"""
        self.cut()
        self.now.resume("r1")
        self.answer("r1")
        street = lambda: self.got("放到街头", use="idea")
        before = street()
        with mock.patch.object(Harness, "barred", lambda *given, **more: "额度用完"):
            done = self.extend("r2", "r1", self.another("g2", images=60), fill=[{"relation": "scene", "effect": "street"}])
        self.assertEqual((done["status"], street() - before), ("OK", 1), done)
        self.answer("r2")
        self.now.resume("r1")
        self.assertEqual(street() - before, 1)


if __name__ == "__main__":
    unittest.main()
