"""回答在真正派发的那一刻仍要算数：改口、截止和更正，各在登记前、登记后派发前、派发后三个时点。"""

import unittest

from reassign import NEW, OLD, FeedbackCase


class AnswerTest(FeedbackCase):
    """用户和主责的回答：派发前改了就照改的办，派发后改了就明说来不及。"""

    def between(self, act):
        """替换已经登记、请求还没有登记时，另一会话插进来做一件事，只做一次。"""
        dispatch, pending = self.now._dispatch, [act]

        def step(*given):
            if pending:
                pending.pop()()
            return dispatch(*given)
        self.now._dispatch = step

    def test_a_change_of_mind_before_dispatch_takes_effect(self):
        """替换登记前后改口都算数，同一次 resume 就按原计划派发。"""
        for name in ("登记前", "登记后派发前"):
            with self.subTest(name):
                self.setUp()
                question = self.offered()
                self.now.confirm("r1", question, "confirmed")
                other = self.now
                self.now = self.studio()

                def refuse():
                    said = other.confirm("r1", question, "rejected")
                    self.assertEqual(said["status"], "OK")
                    self.assertNotIn("已经派发", said["next"])
                if name == "登记前":
                    refuse()
                else:
                    self.between(refuse)
                done = self.now.resume("r1")
                self.assertEqual((self.got(), done["complete"], done["refused"]), ((1, 0), True, []))
                self.assertTrue(self.tasks()["o3"].startswith(OLD))

    def test_a_change_of_mind_while_deciding_takes_effect(self):
        """算完要换、还没有登记替换时改口：同一次 resume 就按改口后的办。"""
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        other, self.now = self.now, self.studio()
        assign, pending = self.now.harness.assign, [1]

        def step(*given):
            if pending:
                pending.pop()
                other.confirm("r1", question, "rejected")
            return assign(*given)
        self.now.harness.assign = step
        done = self.now.resume("r1")
        self.assertEqual((self.got(), done["complete"], self.now.harness.recorded("r1", "assignment")), ((1, 0), True, {}))

    def test_a_change_of_mind_after_dispatch_is_told_so(self):
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        self.now.resume("r1")
        said = self.now.confirm("r1", question, "rejected")
        self.assertEqual((said["status"], "已经派发" in said["next"], "照常保留" in said["next"]), ("OK", True, True))
        self.now.resume("r1")
        view = self.now.query("r1")
        self.assertEqual((self.got(), view["feedback"]["assigned"]["stale"], view["complete"]), ((0, 1), True, True))

    def test_agreeing_after_the_original_went_out_is_refused(self):
        question = self.offered()
        self.now.confirm("r1", question, "rejected")
        self.now.resume("r1")
        said = self.now.confirm("r1", question, "confirmed")
        self.assertEqual((said["status"], "已经派发" in said["reasons"][0]), ("CONFLICT", True))
        self.assertEqual(self.got(), (1, 0))

    def test_only_what_was_settled_by_the_deadline_counts(self):
        """截止时还没有确认的不再问、不再收，按原计划。截止前确认过的，截止后恢复照样改派，反悔仍然算数。"""
        question = self.offered()
        self.shift = 3601
        found = self.now.deliver("r1")["feedback"]
        self.assertEqual((found["offers"], found["needs"], found["waiting"], "等到时限" in found["next"]), ([], [], [], True))
        said = self.now.confirm("r1", question, "confirmed")
        self.assertEqual((said["status"], "时限" in said["reasons"][0]), ("DENIED", True))
        self.now.resume("r1")
        self.assertEqual(self.got(), (1, 0))
        for answer, expected in ((None, (0, 1)), ("rejected", (1, 0))):
            with self.subTest(answer):
                self.setUp()
                question = self.offered()
                self.now.confirm("r1", question, "confirmed")
                self.shift = 3601
                if answer:
                    self.assertEqual(self.now.confirm("r1", question, answer)["status"], "OK")
                self.now.resume("r1")
                self.assertEqual(self.got(), expected)

    def test_a_ground_completed_after_the_deadline_does_not_count(self):
        """截止那一刻主责的核对是不成立，之后又改成成立：不改派，也不算数。"""
        self.offered()
        self.agree()
        self.amend("rejected")
        self.shift = 3601
        self.assertIn("等到时限", self.amend("confirmed")["feedback"]["next"])
        self.now.resume("r1")
        self.assertEqual(self.got(), (1, 0))

    def test_a_lead_who_answers_after_the_deadline_is_too_late(self):
        self.now = self.studio()
        self.start(self.now)
        self.shift = 3601
        self.assertEqual(self.now.deliver("r1")["feedback"]["offers"], [])
        self.assertNotIn("finding", [kind for kind, _ in self.asked], "过了时限不再问主责")

    def test_the_lead_can_correct_the_ground_at_any_time(self):
        """派发前更正，按原计划。派发后更正，存下来并标明依据失效，成果保留。"""
        self.offered()
        self.agree()
        self.amend("rejected")
        self.now.resume("r1")
        self.assertEqual(self.got(), (1, 0))
        self.setUp()
        self.offered()
        self.agree()
        self.now.resume("r1")
        done = self.amend("rejected")
        self.assertEqual((done["unused_answers"], done["reassigned"][0]["stale"], len(done["list"])), ([], True, 3))
        self.assertEqual([item["answer"] for item in self.now.harness.recorded("r1", "finding").values()], ["rejected"])
        self.assertEqual(self.got(), (0, 1))

    def test_a_request_once_registered_counts_as_dispatched(self):
        """替代任务的请求没有被受理：照样算派发过，之后改口明说来不及，重试的还是它，不会两项都发。"""
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        self.now = self.studio({NEW: "reject"})
        self.now.resume("r1")
        self.assertEqual(self.got(), (0, 0))
        self.assertIn("已经派发", self.now.confirm("r1", question, "rejected")["next"])
        self.now.resume("r1")
        self.assertEqual((self.got(), self.now.query("r1")["complete"]), ((0, 1), True))


if __name__ == "__main__":
    unittest.main()
