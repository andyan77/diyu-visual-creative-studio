"""按需消融走到底：可区分、仍未知、无需执行三种处置，各核出图次数、额度和随后的派发。"""

import unittest

from reassign import LENGTH, ROLES, FeedbackCase

OLD, NEW = "改变袖口露出的数量与节奏", "借用幕布垂落的机制"
PROBE = {"view": "full", "change": "去掉门襟上的扣子", "tells": "分界仍在裤腰，就不是扣子造成的错觉"}


class AblationTest(FeedbackCase):
    """主责说现有的图分不清，提出一次对照。对照图是普通任务，占原来的额度，不进方案。"""

    def propose(self, *later, **changes):
        """第一次核对答分不清并提出对照，看过对照图后再依次作答。"""
        self.later, self.probe = list(later), {**PROBE, **changes}
        self.grant["limits"] = {**self.grant["limits"], **changes.pop("limits", {})}
        self.begin()

    def lead(self, question):
        if question.kind == "finding":
            if "对照图已出" in question.text:
                self.finding = self.later.pop(0)
            else:
                self.finding = {"answer": "unknown", "probe": {**self.probe, "candidate": self.id_of(ROLES)}}
        return super().lead(question)

    def outcome(self):
        found = self.now.deliver("r1", stand_in=True)["feedback"]
        return [item["outcome"] for item in found["ablations"]], len(found["offers"])

    def test_told_apart_then_reassigned(self):
        self.propose("confirmed")
        self.assertEqual((self.outcome(), self.drawn()), ((["run"], 0), 2), "组织清单不触发出图")
        before = self.now.query("r1")["balance"]
        done = self.now.resume("r1")
        self.assertEqual({key: before[key] - done["balance"][key] for key in before}, {"calls": 1, "images": 1})
        text = next(text for _, text in self.texts() if PROBE["change"] in text)
        self.assertNotIn(LENGTH, text)
        self.assertNotIn(PROBE["tells"], text, "不告诉出图的一方想看出什么")
        request = next(place["requests"][0] for place in done["positions"] if place["use"] == "probe")
        images = self.now.query("r1", request)["request"]["task"]["images"]
        self.assertEqual([item["source"] for item in images], ["商品:衬衫与毛衣", f"preview:{self.id_of(ROLES)}/full"])
        self.assertEqual(self.outcome(), (["told"], 1))
        self.assertEqual(len(self.now.deliver("r1", stand_in=True)["list"]), 2, "对照图不是新方案")
        again, = [item["text"] for item in self.now.harness.recorded("r1", "question").values() if "对照图已出" in item["text"]]
        self.assertIn("有没有连带改到别处", again, "几处一起变的不归给一处")
        self.assertIn("改后不成立，不说明原来那份靠的是表面", again)
        self.agree()
        self.now.resume("r1")
        self.assertEqual((self.received(NEW), self.drawn()), (1, 4))

    def test_still_unknown_follows_the_plan(self):
        self.propose("unknown")
        self.now.resume("r1")
        self.assertEqual(self.outcome(), (["unknown"], 0))
        self.now.resume("r1")
        self.assertEqual((self.received(OLD), self.received(NEW)), (1, 0))
        self.assertEqual(sum(PROBE["change"] in text for _, text in self.texts()), 1, "同一次对照只做一次")

    def test_nothing_is_asked_when_the_change_itself_is_out_of_reach(self):
        """图片已经用完：换了任务也出不了图，主责不必核对，也就没有对照。写明缺什么。"""
        self.grant["limits"] = {"calls": 40, "images": 2}
        self.propose()
        found = self.now.deliver("r1", stand_in=True)["feedback"]
        self.assertEqual((found["ablations"], found["offers"], "finding" in [kind for kind, _ in self.asked]), ([], [], False))
        self.assertIn("images 需要 1，可用 0", found["next"])
        self.now.resume("r1")
        self.assertEqual((sum(PROBE["change"] in text for _, text in self.texts()), self.received(OLD), self.now.query("r1")["complete"]), (0, 1, False))

    def test_no_room_or_permission_means_unknown_without_spending(self):
        for name, change in (
            ("只剩留给那个机会的图", {"limits": {"calls": 40, "images": 3}}),
            ("只剩留给那个机会的次数", {"limits": {"calls": 6, "images": 8}}), ("没有许可", {"uses": ["ideation", "preview", "review"]})):
            with self.subTest(name):
                self.setUp()
                self.grant.update(change)
                self.propose()
                self.assertEqual(self.outcome(), (["unknown"], 0))
                self.now.resume("r1")
                self.assertEqual((sum(PROBE["change"] in text for _, text in self.texts()), self.received(OLD)), (0, 1))
                self.assertTrue(self.now.query("r1")["complete"], "留下的机会照样有图")

    def test_needless_once_the_answer_no_longer_matters(self):
        """提出对照之后，缺口已由更正后的判断补上：不出图，按原计划继续。"""
        self.propose()
        self.assertEqual(self.outcome()[0], ["run"])
        self.correct(LENGTH, effects={"layer_boundary": "hem_line", "cuff_exposure": "even"})
        self.assertEqual(self.outcome(), (["needless"], 0))
        self.now.resume("r1")
        self.assertEqual((sum(PROBE["change"] in text for _, text in self.texts()), self.received(OLD)), (0, 1))

    def test_a_contrast_with_no_picture_or_no_answer(self):
        """没有返回图的算仍未知。结果不明的先对账，这期间不重出，也不改派。"""
        for fault, outcome in (("no_image", "unknown"), ("blind", "waiting")):
            with self.subTest(fault):
                self.setUp()
                self.propose()
                self.now = self.studio({PROBE["change"]: fault})
                self.now.resume("r1")
                self.assertEqual(self.outcome(), ([outcome], 0))
                self.now.resume("r1")
                self.assertEqual((sum(PROBE["change"] in text for _, text in self.texts()), self.received(NEW)), (1, 0))


if __name__ == "__main__":
    unittest.main()
