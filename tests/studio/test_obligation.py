"""同一份缺额只承接一次：两次接续从同一次运行分出去，抢着补同一项约定，只有一次派得出去。放开之后才轮得到另一次。

除执行端外都是真实模块。确认和判断都是替代数据。
"""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from casting import CastingCase
from harness import Harness
from studio import Studio


def aim(*names):
    return [{"relation": "scene", "effect": name} for name in names]


class ObligationTest(CastingCase):
    """约定五个场景各一版，父运行做出家里和街头，还缺影棚、舞台、田野。"""

    def setUp(self):
        super().setUp()
        self.begin()
        self.before = self.got(use="idea")

    def made(self):
        """父运行之后，执行端另收下几次构思。"""
        return self.got(use="idea") - self.before

    def side(self):
        """另开一个会话，与别的会话共用同一份数据。"""
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], self.executor))
        return Studio(self.sessions[-1], ask=self.lead)

    def both(self, first, second):
        """两个会话拿着同一份旧情况，同时去补。"""
        start, sides = threading.Barrier(2), (self.side(), self.side())

        def go(at):
            start.wait()
            return sides[at].extend(f"r{at + 2}", "r1", self.another(f"g{at + 2}"), fill=(first, second)[at])
        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(go, (0, 1)))

    def test_two_sessions_cannot_fill_the_same_gap_twice(self):
        """授权不同、运行不同，补的是同一项：只收下一次，另一次写明由谁在补，一项也不派。"""
        for turn in range(2):
            with self.subTest(turn):
                if turn:
                    self.setUp()
                done = self.both(aim("studio"), aim("studio"))
                self.assertEqual((sorted(item["status"] for item in done), self.made()), (["CONFLICT", "OK"], 1))
                lost = next(item for item in done if item["status"] == "CONFLICT")
                won = next(item for item in done if item["status"] == "OK")
                self.assertIn(f"已经由运行 {won['run_id']} 在补", lost["reasons"][0])
                self.assertEqual(self.mine(lost["run_id"]), [])

    def test_different_gaps_are_both_filled(self):
        """补的是两项不同的约定，互不相碍，各收一次。"""
        done = self.both(aim("studio"), aim("stage"))
        self.assertEqual(([item["status"] for item in done], self.made()), (["OK", "OK"], 2))

    def test_an_overlap_stops_only_what_overlaps(self):
        """各补两项、重合一项：后来的先被拦下，去掉重合的那一项再补，一共三次。"""
        self.ok(self.extend("r2", fill=aim("studio", "stage"), grant=self.another("g2")))
        self.assertEqual(self.extend("r3", fill=aim("stage", "field"), grant=self.another("g3"))["status"], "CONFLICT")
        self.ok(self.extend("r4", fill=aim("field"), grant=self.another("g4")))
        self.assertEqual(self.made(), 3)

    def test_it_is_open_again_once_the_other_let_go(self):
        """别处计划了还没有派发的，也算承接着。撤掉之后，被拦下的那次照原样重做就能补，一共只收一次。"""
        self.ok(self.extend("r2", fill=aim("studio"), grant=self.another("g2"), dispatch=False))
        self.assertEqual((self.extend("r3", fill=aim("studio"), grant=self.another("g3"))["status"], self.made()), ("CONFLICT", 0))
        self.ok(self.now.revoke("r2", "local-user", "不补了"))
        self.ok(self.now.resume("r3"))
        self.assertEqual(self.made(), 1)

    def test_what_failed_elsewhere_does_not_hold_the_gap(self):
        """别处做出来了、判了不合格，缺口还在：可以再补。判合格的不再补，写明从那次接续。"""
        self.ok(self.extend("r2", fill=aim("studio"), grant=self.another("g2")))
        self.now.deliver("r2")
        self.assertIn("运行 r2", self.extend("r3", fill=aim("studio"), grant=self.another("g3"))["reasons"][0])
        self.setUp()
        self.verdicts["studio"] = "rejected"
        self.ok(self.extend("r2", fill=aim("studio"), grant=self.another("g2")))
        self.now.deliver("r2")
        self.ok(self.extend("r3", fill=aim("studio"), grant=self.another("g3")))
        self.assertEqual(self.made(), 2)

    # ---- 各自从头做的两次搜索，之后去补同一份委托的缺 ----

    def second(self, name="rX", **options):
        """同一份委托、同一份矩阵，另从头做一次。这是另一次探索，照做。"""
        self.ok(self.now.run(name, self.commission, self.matrix, self.another(name), paths=self.paths, rehearse=self.rehearse, **options))
        self.now.deliver(name)
        self.before, self.drawn = self.got(use="idea"), self.got(use="image")

    def paid(self, *grants):
        """这几份授权下，补做的各次实际结算和还预留着的构思次数。"""
        return sum(len([row for row in self.mine(run) if row["state"] == "received" and row["position"].startswith("b")]) for run in grants)

    def test_two_roots_fill_the_same_gap_once(self):
        """先后去补，和两边同时去补，都只收一份构思、一套必要的图。"""
        for together in (False, True):
            with self.subTest(together=together):
                if together:
                    self.setUp()
                self.second()
                start, sides = threading.Barrier(2), (self.side(), self.side())

                def go(at):
                    if together:
                        start.wait()
                    return sides[at].extend(f"r{at + 2}", ("r1", "rX")[at], self.another(f"g{at + 2}"), fill=aim("studio"))
                with ThreadPoolExecutor(2) as pool:
                    done = list(pool.map(go, (0, 1))) if together else [go(0), go(1)]
                self.assertEqual((sorted(item["status"] for item in done), self.made()), (["CONFLICT", "OK"], 1))
                won, lost = sorted(done, key=lambda item: item["status"] != "OK")
                self.assertIn(f"已经由运行 {won['run_id']} 在补", lost["reasons"][0])
                self.assertEqual((self.got(use="image") - self.drawn, self.mine(lost["run_id"]), self.paid("r2", "r3")), (1, [], 1), "一份构思配一张必要的全景")

    def test_two_roots_with_different_or_overlapping_gaps(self):
        """各补各的收两份。各补两项、重合一项，一共三份。"""
        self.second()
        self.ok(self.extend("r2", fill=aim("studio"), grant=self.another("g2")))
        self.ok(self.extend("r3", "rX", fill=aim("stage"), grant=self.another("g3")))
        self.assertEqual(self.made(), 2)
        self.setUp()
        self.second()
        self.ok(self.extend("r2", fill=aim("studio", "stage"), grant=self.another("g2")))
        self.assertEqual(self.extend("r3", "rX", fill=aim("stage", "field"), grant=self.another("g3"))["status"], "CONFLICT")
        self.ok(self.extend("r4", "rX", fill=aim("field"), grant=self.another("g4")))
        self.assertEqual(self.made(), 3)

    def test_an_unclear_one_holds_the_gap_for_every_root(self):
        """说不清执行端收没收下的，也占着：另一路一份也不新增。"""
        self.second()
        self.executor.faults["影棚"] = "blind"
        self.ok(self.extend("r2", fill=aim("studio"), grant=self.another("g2")))
        self.assertEqual((self.place("r2", "b2/o1/s1")["state"], self.made()), ("unknown", 1))
        self.assertEqual(self.extend("r3", "rX", fill=aim("studio"), grant=self.another("g3"))["status"], "CONFLICT")
        # 换一个会话重新打开，再试也一样。
        self.now = self.side()
        self.now.resume("r3")
        self.assertEqual((self.extend("r3", "rX", fill=aim("studio"), grant=self.another("g3"))["status"], self.made()), ("CONFLICT", 1))

    def test_another_commission_or_a_fresh_search_is_not_held_back(self):
        """委托改过一个字就是另一份委托。同一份委托再从头做一次，也不当成重复。"""
        self.ok(self.extend("r2", fill=aim("studio"), grant=self.another("g2")))
        kept, self.commission = self.commission, {**self.commission, "version": "另一版"}
        self.second("rY")
        self.ok(self.extend("r3", "rY", fill=aim("studio"), grant=self.another("g3")))
        self.assertEqual(self.made(), 1)
        self.commission = kept
        before = self.got(use="idea")
        self.second("rZ")
        self.assertGreater(self.got(use="idea"), before)

    # ---- 封存之后、交出去之前，别处变了 ----

    def test_rejected_further_on_opens_the_gap_again(self):
        """r2 补的那一份，从 r2 接出去的 r4 判了不合格：从 r1 再补同一项，照补一份，不拿 r2 的旧认可拦。"""
        self.ok(self.extend("r2", fill=aim("studio"), grant=self.another("g2")))
        self.now.deliver("r2")
        new, = {item["id"] for item in self.now.harness.candidates("r2")["candidates"]} - {item["id"] for item in self.now.harness.candidates("r1")["candidates"]}
        self.ok(self.now.extend("r4", "r2", self.another("g4")))
        asked, = (key for key, item in self.now.harness.recorded("r4", "question").items() if item["kind"] == "appraisal" and item["subject"] == new)
        self.assertEqual(self.extend("r3", fill=aim("studio"), grant=self.another("g3"))["status"], "CONFLICT")
        self.now.harness.record("r4", "appraisal", asked, {**self.now.harness.recorded("r4", "appraisal")[asked], "verdict": "rejected"}, revise=True)
        self.ok(self.extend("r5", fill=aim("studio"), grant=self.another("g5")))
        self.assertEqual(self.made(), 2)

    def test_what_turned_good_elsewhere_is_not_paid_again(self):
        """封存时别处那一份不合格，缺口还在；派发之前改判合格了，就不再发。两项里只少发重合的那一项。"""
        for parent in ("r1", "rX"):
            with self.subTest(parent):
                self.setUp()
                self.second()
                self.verdicts["studio"] = "rejected"
                self.ok(self.extend("r2", fill=aim("studio"), grant=self.another("g2")))
                self.now.deliver("r2")
                self.ok(self.extend("r3", parent, fill=aim("studio", "stage"), grant=self.another("g3"), dispatch=False))
                (asked,) = [key for key, item in self.now.harness.recorded("r2", "question").items() if item["kind"] == "appraisal" and item["subject"] == self.of("studio", "r2")]
                self.now.harness.record("r2", "appraisal", asked, {**self.now.harness.recorded("r2", "appraisal")[asked], "verdict": "qualified"}, revise=True)
                self.assertEqual(self.made(), 1)
                done = self.now.resume("r3")
                self.assertEqual((self.made(), [self.scheme(item["id"]) for item in self.now.harness.candidates("r3")["candidates"] if not item["request_id"] in self.old("r3")]), (2, ["stage"]))
                self.assertTrue(any("已经由运行 r2 在补或补到了" in item["reason"] for item in done["refused"]), done["refused"])

    def test_a_partly_filled_request_names_the_filled_one_and_the_rest_goes_on(self):
        """一次要补两项，其中一项别处已经在补：整单不发，写明是哪一项。照提示去掉它再提，只补剩下的一项，委托不用重填。"""
        self.ok(self.extend("r2", fill=aim("studio"), grant=self.another("g2")))
        self.assertEqual(self.made(), 1)
        lost = self.extend("r3", fill=aim("studio", "stage"), grant=self.another("g3"))
        self.assertEqual((lost["status"], self.made()), ("CONFLICT", 1))
        self.assertIn("scene=studio", lost["reasons"][0])
        self.assertNotIn("scene=stage", lost["reasons"][0])
        self.assertIn("r2", lost["reasons"][0])
        self.assertIn("去掉它，换一个运行 ID 再接续", lost["reasons"][0])
        self.ok(self.extend("r4", fill=aim("stage"), grant=self.another("g4")))
        self.assertEqual((self.made(), {self.scheme(item["id"]) for item in self.now.harness.candidates("r4")["candidates"]} & {"studio", "stage"}), (2, {"stage"}))

    def waiting(self, busy):
        """r3 补的那一份因限流在等，r2 的同一份先不合格。返回 r2 改判合格的做法。busy 是哪一段没有被收下。"""
        self.second()
        self.verdicts["studio"] = "rejected"
        self.ok(self.extend("r2", fill=aim("studio"), grant=self.another("g2")))
        self.ok(self.now.deliver("r2"))
        self.executor.faults[busy] = "busy"
        self.extend("r3", "rX", fill=aim("studio"), grant=self.another("g3"))

        def good():
            (asked,) = [key for key, item in self.now.harness.recorded("r2", "question").items() if item["kind"] == "appraisal" and item["subject"] == self.of("studio", "r2")]
            saved = self.now.harness.recorded("r2", "appraisal")[asked]
            self.verdicts["studio"] = "qualified"
            self.now.deliver("r2", None, {"schema": "reviews/1", "appraisals": [{**saved, "verdict": "qualified", "basis": "依据复核"}]})
        return good

    def test_what_waited_is_checked_again_before_it_goes(self):
        """限流等到时候再恢复，整次恢复和按号恢复都先看还缺不缺：别处已补上的不再受理，仍缺的照补。"""
        for turned, named in ((True, False), (True, True), (False, False), (False, True)):
            with self.subTest(turned=turned, named=named):
                self.setUp()
                good = self.waiting("影棚")
                (mine,) = self.mine("r3")
                if turned:
                    good()
                self.assertEqual((mine["state"], self.made()), ("not_accepted", 1))
                self.shift += 6
                self.executor.faults.clear()
                done = self.now.resume("r3", mine["request_id"] if named else None)
                self.assertEqual((self.made(), self.mine("r3")[0]["attempts"]), (1, 1) if turned else (2, 2))
                if turned:
                    self.assertIn("r2", str(done["refused"]))

    def test_a_picture_no_longer_needed_is_not_drawn(self):
        """方案收下了、图还没画时，别处已经补上：先不画，点名要看的照画。别处仍不合格的照画。"""
        for turned, named, drawn in ((True, False, 0), (False, False, 1), (True, True, 1)):
            with self.subTest(turned=turned, named=named):
                self.setUp()
                good = self.waiting("选稿预览图")
                if turned:
                    good()
                self.shift += 30
                self.executor.faults.clear()
                before = self.got(use="image")
                done = self.now.resume("r3")
                if turned:
                    self.assertIn("--view", str(done["refused"]))
                if named:
                    self.ok(self.extend("r5", "r3", candidates=[self.of("studio", "r3")], views=[f"{self.of('studio', 'r3')}/full"], grant=self.another("g5")))
                self.assertEqual(self.got(use="image") - before, drawn)

    def old(self, run_id):
        """带来的方案各出自哪一笔。"""
        return {item["request_id"] for item in self.now.harness.recorded(run_id, "input")["continuation"]["candidates"]}

    def test_an_ancestor_that_planned_it_still_holds_it(self):
        """从一次计划了还没有派发的接续再接续，补同一项：先撤掉或接过来，不能两边都发。"""
        self.ok(self.extend("r2", fill=aim("studio"), grant=self.another("g2"), dispatch=False))
        self.assertEqual(self.extend("r3", "r2", fill=aim("studio"), grant=self.another("g3"))["status"], "CONFLICT")
        self.ok(self.extend("r4", "r2", resumed=["b2/o1"], grant=self.another("g4")))
        self.now.resume("r2")
        self.assertEqual(self.made(), 1)


if __name__ == "__main__":
    unittest.main()
