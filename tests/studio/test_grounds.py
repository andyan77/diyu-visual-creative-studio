"""作依据的图要真能打开，请用户确认时要有图可看。"""

import unittest

from reassign import ROLES, FeedbackCase

PROBE = {"view": "full", "change": "去掉门襟上的扣子", "tells": "看分界"}


class PictureTest(FeedbackCase):
    """作依据的图要真能打开，请用户确认时要真有图可看。"""

    def lead(self, question):
        if question.kind == "finding" and self.view and "对照图已出" not in question.text:
            self.finding = {"answer": "unknown", "probe": {**PROBE, "view": self.view, "candidate": self.id_of(ROLES)}}
        elif question.kind == "finding":
            self.finding = "confirmed"
        return super().lead(question)

    view = None

    def test_a_contrast_of_a_view_that_was_never_drawn_is_unknown(self):
        """矩阵声明了袖口图，这一版却没有：按未知处理，运行照常走完。"""
        self.view = "cuffs"
        found = self.begin()["feedback"]
        self.assertEqual(([item["outcome"] for item in found["ablations"]], "没有可用的图" in found["ablations"][0]["reason"]), (["unknown"], True))
        self.assertEqual((self.now.resume("r1")["complete"], self.got()), (True, (1, 0)))

    def test_a_lost_contrast_is_no_longer_a_ground(self):
        """对照图的原件丢了：确认前丢的不再请用户确认，确认后派发前丢的不改派，派发后丢的标明依据失效。"""
        for moment in ("确认前", "派发前", "派发后"):
            with self.subTest(moment):
                self.setUp()
                self.view = "full"
                self.begin()
                self.now.resume("r1")
                offer, = self.now.deliver("r1")["feedback"]["offers"]
                place = next(item for item in self.now.harness.query("r1")["positions"] if item["use"] == "probe")
                if moment != "确认前":
                    self.now.confirm("r1", offer["question_id"], "confirmed")
                if moment == "派发后":
                    self.now.resume("r1")
                self.lose(place["items"][0]["images"][0])
                found = self.now.deliver("r1")["feedback"]
                self.assertEqual((found["offers"], [item["outcome"] for item in found["ablations"]][-1:]), ([], ["unknown"]))
                self.now.resume("r1")
                self.assertEqual(self.got(), (0, 1) if moment == "派发后" else (1, 0))
                if moment == "派发后":
                    self.assertTrue(self.now.query("r1")["feedback"]["assigned"]["stale"])

    def test_a_relation_with_no_picture_is_never_put_to_the_user(self):
        """趋同的关系靠文字确证，两版都没有图：主责和用户都不问，按原计划执行。"""
        relation = self.matrix["relations"][0]
        del relation["views"]
        relation["confirmed_by"] = "text"
        found = self.begin()["feedback"]
        self.assertEqual((found["offers"], found["needs"], found["waiting"]), ([], [], []))
        self.assertIn("没有对应的图可看", found["next"])
        self.now.resume("r1")
        self.assertEqual(self.got(), (1, 0))


if __name__ == "__main__":
    unittest.main()
