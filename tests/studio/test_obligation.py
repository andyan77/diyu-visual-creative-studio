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


if __name__ == "__main__":
    unittest.main()
