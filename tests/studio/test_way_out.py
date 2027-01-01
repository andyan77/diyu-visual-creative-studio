"""照提示做一定有进展：不会再发的、用户放弃的不叫人等，待核的先等判完，分出去之后父运行才做的照常算有。判断都是替代数据。"""

import unittest
from unittest import mock

from test_judged_again import JudgedAgainCase


class WayOutTest(JudgedAgainCase):
    def test_a_plan_that_will_not_go_points_to_what_does_help(self):
        """自己计划好的恢复也不会发了（别处正在补，或撤了权），不再叫人把它做完：写明先去哪次运行，或接续补差的，照做走得到交齐。"""
        self.start(4)
        self.more("r2", 7, 0, dispatch=False)
        self.more("r3", 10, 3)
        self.more("r4", 10, 3)
        told = next(item["next"] for item in self.deliver("r2")["lacking"] if item["kind"] == "goal")
        self.assertIn("运行 r3", told)
        self.assertNotIn("把这次运行做完", told)
        self.deliver("r3")
        self.assertTrue(self.deliver("r2")["fulfilled"])
        self.setUp()
        self.start(4)
        self.more("r2", 7, 0, dispatch=False)
        self.now.revoke("r2", "local-user", "不补了")
        self.walk("r2", 7, 3)

    def test_what_was_made_after_branching_was_never_left_out(self):
        """接续时只带了三套。没带的那一套不会自己回来；那之后原运行才做出来的，用户没有说过不要，照常算有，不多做。"""
        self.start(4)
        self.more("r2", 10, 0, dispatch=False)
        self.more("r3", 12, 3, parent="r2", keep=self.ids[1:])
        self.now.resume("r2")
        self.deliver("r2")
        new, made = self.fresh("r2", "r1"), self.got() - self.sent
        self.assertEqual((len(new), made), (3, 3))
        self.settled("r3", self.pool("r3"), 3, False, [("r2", new, ())])
        last = self.walk("r3", 12, 3)
        self.assertNotIn(self.ids[0], self.pool(last))

    def test_one_the_user_gave_up_does_not_keep_the_run_open(self):
        """回执不明的一笔，到期仍查不清、用户放弃了：这次运行再没有可做的，写明接续补差的，照做补得齐。"""
        self.start(4)
        self.now.harness.executor.faults["换搭配"] = "blind"
        self.more("r2", 6, 2)
        lost, = (place["requests"][-1]["request_id"] for place in self.now.harness.query("r2")["positions"] if place["state"] == "unknown")
        self.more("r3", 6, 0, status="CONFLICT")
        real = self.now.harness.clock
        with mock.patch.object(self.now.harness, "clock", lambda: real() + 1200):
            self.now.resume("r2")
            self.assertEqual(self.now.resume("r2", lost, {"choice": "abandon", "by": "local-user", "basis": "不等了"})["status"], "OK")
        self.walk("r2", 6, 1)

    def test_one_waiting_for_a_ruling_in_the_parent_is_not_made_again(self):
        """带来时不合格、这里没有再判过的一套，父运行后来改为待核：先等它判完，不新做。判合格就有了，判不合格才补一套。"""
        for then, made, status in (("qualified", 0, "CONFLICT"), ("rejected", 1, "OK")):
            with self.subTest(then):
                self.setUp()
                self.start(4)
                name = self.ids[0]
                self.judge("r1", name, "rejected")
                self.more("r2", 4, 1)
                self.deliver("r2")
                self.judge("r1", name, "pending")
                told = self.more("r3", 5, 0, parent="r2", status="CONFLICT")["reasons"][0]
                self.assertIn("运行 r1", told)
                self.judge("r1", name, then)
                self.assertIn("运行 r1 已经补出 1 套" if not made else "OK", str(self.more("r4", 5, made, parent="r2", status=status)))


if __name__ == "__main__":
    unittest.main()
