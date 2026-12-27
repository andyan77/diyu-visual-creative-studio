"""留下的机会等到什么时候：委托写的时长、授权到期，取较早的，并给它自己留出执行时间。"""

import unittest

from reassign import PLACE, FeedbackCase

OLD = "改变袖口露出的数量与节奏"


class WaitingTest(FeedbackCase):
    def until(self):
        """离截止还有几秒，从首次派发起算。"""
        view = self.now.query("r1")
        return round(view["feedback"]["until"] - self.now.harness.query("r1")["started_at"])

    def test_the_wait_ends_early_enough_to_still_run(self):
        """授权先到期：提前两次单次时长截止。差一点到时仍留着，到时由 resume 派发，构思和出图都来得及。"""
        self.commission["wait_s"], self.grant["valid_s"] = 86400, 3600
        self.begin()
        self.assertAlmostEqual(self.until(), 3600 - 20, delta=1)
        self.shift = 3570
        self.now.resume("r1")
        self.assertEqual(self.received(OLD), 0)
        self.shift = 3582
        done = self.now.resume("r1")
        self.assertEqual((self.received(OLD), done["complete"], done["refused"]), (1, True, []))

    def test_a_shorter_wait_comes_first(self):
        self.commission["wait_s"], self.grant["valid_s"] = 60, 3600
        self.begin()
        self.assertAlmostEqual(self.until(), 60, delta=1)

    def test_nothing_is_kept_back_when_there_is_no_time_to_wait(self):
        self.grant["valid_s"] = 20
        self.now = self.studio()
        done = self.start(self.now)
        self.assertEqual((self.received(OLD), done["complete"], "执行的是原计划的任务" in done["feedback"]["next"]), (1, True, True))

    def test_an_unwritten_wait_has_a_default(self):
        del self.commission["wait_s"]
        self.begin()
        self.assertAlmostEqual(self.until(), 4 * 3600, delta=1)

    def test_what_is_waiting_is_said_wherever_the_run_is_read(self):
        """等待期间查询、清单和恢复都不报完成，都写明哪一项、等什么、到什么时候、要做什么。"""
        listed = self.begin()
        for found in (listed, self.now.query("r1"), self.now.resume("r1")):
            self.assertEqual((found["complete"], found["feedback"]["opportunity"]), (False, PLACE))
            self.assertRegex(found["feedback"]["next"], r"机会 3 留着.*等用户看图确认.*最晚等到 \d{4}-\d\d-\d\d \d\d:\d\d.*须执行 resume")

    def test_a_run_with_nothing_to_spare_says_so(self):
        """三项都必保：全部照常派发，写明这次不会改派。"""
        self.commission["required"] = [{"direction": item["id"]} for item in self.matrix["search_directions"]]
        self.now = self.studio()
        done = self.start(self.now)
        self.assertEqual((self.received(OLD), done["complete"], done["feedback"]["opportunity"]), (1, True, None))
        self.assertIn("这次运行不会改派，全部任务照常派发", done["feedback"]["next"])


if __name__ == "__main__":
    unittest.main()
