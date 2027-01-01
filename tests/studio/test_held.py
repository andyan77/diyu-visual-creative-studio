"""别处计划好、没有派发的，占不占缺额。规则见实施方案“第四次独审退回的一处”。"""

import unittest
from unittest import mock

from test_judged_again import JudgedAgainCase
from test_goal import Maker

from harness import Harness
from studio import Studio


class HeldOnlyWhileItWouldGoTest(JudgedAgainCase):
    """别处计划好、没有派发的，现在去执行还会发才占着缺额。照系统给的下一步走，一定走得到交齐，新做的恰好是差的那几套。"""

    def test_a_smaller_plan_that_is_met_lets_go(self):
        """先只计划到 a，再从原运行提高到 b 并做出来。a 已经够了，不再占着：照提示补齐，一共新做 b 减原有。再恢复旧计划，一份也不多。"""
        for start, small, big, now in ((4, 5, 6, 1), (10, 16, 20, 4)):
            for first in (True, False):
                with self.subTest(big=big, first=first):
                    self.setUp()
                    self.start(start)
                    self.more("r2", small, 0, dispatch=False)
                    self.more("r3", big, now)
                    if first:
                        self.now.resume("r2")
                        self.deliver("r2")
                    self.walk("r3", big, big - start - (self.got() - self.sent) - now)
                    self.now.resume("r2")
                    self.assertEqual(self.got() - self.sent, big - start - now)
                    self.assertTrue(self.deliver("r2")["fulfilled"])

    def test_a_met_plan_does_not_tell_anyone_to_resume_it(self):
        """已经够了的旧计划，清单和留存都写明现在不用做，不再叫人去恢复。还会发的照旧写可以恢复。"""
        self.start(4)
        self.more("r2", 5, 0, dispatch=False)
        self.assertIn("可以在原运行执行 resume", self.now.shelf("r2")["not_sent"][0]["next"])
        self.more("r3", 6, 1)
        self.deliver("r3")
        kept, = self.now.shelf("r2")["not_sent"]
        act, = self.deliver("r2")["actions"]
        for told in (kept["next"], act["reason"]):
            self.assertIn("现在不用做", told)
            self.assertNotIn("执行 resume", told)
        self.assertEqual(act["kind"], "pause")

    def test_what_another_branch_did_or_will_do_is_not_done_again(self):
        """从同一次运行分出去的几次接续，别处派过的、还会派的那几种组合不重做，每一份都是新的组合。"""
        for dispatch in (True, False):
            with self.subTest(dispatch=dispatch):
                self.setUp()
                self.start(4)
                self.more("r2", 6, 2 * dispatch, dispatch=dispatch)
                self.more("r3", 9, 3)
                self.now.resume("r2")
                done = [row.task_id for name in ("r1", "r2", "r3") for row in self.now._saved(name)[2].rows if any(
                    key.startswith(f"{row.batch}/{row.opportunity}/") and place.sent for key, place in self.now._followed(name).state.progress.items())]
                self.assertEqual(len(done), len({*done}), done)

    def test_an_open_commission_raised_later(self):
        """起初没有说几套，后来才说：同样走得通。"""
        self.begin(4, text="充分开发单品搭配", goal=None, opportunities=4, things=[{"id": "core", "role": "core", "text": "外套"}])
        self.deliver()
        self.sent = self.got()
        self.more("r2", 5, 0, dispatch=False)
        self.more("r3", 6, 1)
        self.walk("r3", 6, 1)

    def test_several_plans_waiting_at_once(self):
        """两份都只计划、没有派发，再提高一次：谁还会发谁才占着，合计只做到最大的那个数。"""
        self.start(4)
        self.more("r2", 5, 0, dispatch=False)
        self.more("r3", 7, 0, dispatch=False)
        self.more("r4", 9, 2)
        self.walk("r4", 9, 3)
        self.sent = self.got()
        for name in ("r2", "r3"):
            self.now.resume(name)
        self.assertEqual(self.got(), self.sent)

    def test_a_session_slips_in_before_the_first_is_sent(self):
        """小的封存之后、第一次派发之前，大的插进来做完：小的只补还缺的，大的照提示补齐，合计 10 份。"""
        self.start()
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], Maker(self.home / "controlled")))
        other, real, done = Studio(self.sessions[-1]), self.now._dispatch, []

        def late(run_id, *given, **options):
            if not done:
                done.append(other.extend("r3", "r1", {**self.grant, "id": "g3"}, count=20))
            return real(run_id, *given, **options)
        with mock.patch.object(self.now, "_dispatch", late):
            self.now.extend("r2", "r1", {**self.grant, "id": "g2"}, count=16)
        self.assertEqual((done[0]["status"], self.got() - self.sent), ("OK", 6))
        self.deliver("r2")
        self.walk("r3", 20, 4)

    def test_one_that_would_still_go_keeps_holding(self):
        """还会发的照样占着：同样的套数不重复派，叫人先去恢复那一次，恢复了就有。说不清收没收下的也占着，一份不新增。"""
        self.start(4)
        self.more("r2", 6, 0, dispatch=False)
        told = self.more("r3", 6, 0, status="CONFLICT")["reasons"][0]
        self.assertIn("运行 r2", told)
        self.now.resume("r2")
        self.assertEqual(self.got() - self.sent, 2)
        self.sent = self.got()
        self.more("r4", 6, 0, status="CONFLICT")


if __name__ == "__main__":
    unittest.main()
