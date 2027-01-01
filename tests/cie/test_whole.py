"""整份成不成立与各处做没做到分开看：齐全不等于合格，省去不等于缺项，真缺的指得出是哪一条。新不新也不替代好不好。"""

import unittest

from support import Desk

from cie import deliver

A, B = ("ra", "Vary"), ("ra", "Invert")
DUE = [{"relation": "ra", "effect": "e1"}, {"relation": "rb", "effect": "e1"}]


class WholeTest(unittest.TestCase):
    def listed(self, desk):
        return {item.candidate for item in desk.deliver().delivery.entries}

    def test_everything_done_but_fighting_each_other_does_not_count(self):
        """各处都确证做到，合起来互相争抢：不进清单，也不拿它抵约定的作用，缺口照报。"""
        desk = Desk({"甲": {"task": A, "effects": {"ra": "e1", "rb": "e1"}, "verdict": "rejected"}}, wanted=DUE)
        found = desk.follow()
        self.assertEqual([(item.relation, item.short) for item in found.due], [("ra", 1), ("rb", 1)])
        self.assertEqual(self.listed(desk), set())

    def test_leaving_something_out_on_purpose_is_not_a_gap(self):
        """有意省去的那一项记为不适用：照样合格、照样交，不因为少写就催补。"""
        desk = Desk({"甲": {"task": A, "effects": {"ra": "e1"}}}, wanted=DUE[:1])
        found = desk.follow()
        self.assertEqual(([item.short for item in found.due], self.listed(desk)), ([0], {"甲"}))
        self.assertFalse([item for item in found.actions if item.target == "甲"], "没有要它补什么")

    def test_one_decision_carried_by_several_parts_is_one_effect(self):
        """几个成员合起来做成一个决定，只算一处作用，不按成员个数多算。"""
        desk = Desk({"甲": {"task": A, "text": "领、袖、下摆三处合起来只做一条线", "effects": {"ra": "e1"}}}, wanted=[{**DUE[0], "count": 2}])
        due, = desk.follow().due
        self.assertEqual((due.candidates, due.short), (("甲",), 1))

    def test_what_is_really_missing_is_named_and_can_be_followed_up(self):
        desk = Desk({"甲": {"task": A, "effects": {"ra": "e1"}, "verdict": "pending", "develop": "没有写里层怎样固定，走动会散开"}}, wanted=DUE[:1])
        found = desk.follow()
        action = next(item for item in found.actions if item.kind == "exploit")
        self.assertIn("没有写里层怎样固定", action.reason)
        self.assertEqual(found.due[0].short, 1)

    def test_the_question_asks_about_the_whole(self):
        """提问里写明的四件事，模型和人看到的是同一段。"""
        desk = Desk({"甲": {"task": A, "effects": {"ra": "e1"}}})
        text = next(item.text for item in desk.look([desk.answer(q) for q in desk.look().needs]).needs if item.kind == "appraisal")
        for said in ("看整份合起来成不成立", "有意省去", "指出是哪一条", "少见还是常见，都不当成", "人物、姿态、光线或风格说法衬出来的"):
            self.assertIn(said, text)


class ApartTest(unittest.TestCase):
    """新颖与常见、优秀与不合格四种，合格、名次和新不新各看各的。"""

    MADE = {
        "甲": {"task": A, "text": "新而好", "effects": {"ra": "e1"}, "discovery": {"relation": "里外倒置", "subject": "门襟", "effect": "露出里布", "where": "全文"}},
        "乙": {"task": B, "text": "常见而好", "effects": {"ra": "e2"}},
        "丙": {"task": ("rb", "Vary"), "text": "新而不合格", "effects": {"rb": "e1"}, "verdict": "rejected",
              "discovery": {"relation": "袖口反折", "subject": "袖口", "effect": "露出里色", "where": "全文"}},
        "丁": {"task": ("rb", "Invert"), "text": "常见而不合格", "effects": {"rb": "e2"}, "verdict": "rejected"}}

    def order(self, names, ranks=None):
        desk = Desk({name: self.MADE[name] for name in names}, ranks=ranks)
        return desk, desk.deliver(level="L2")

    def test_being_new_never_makes_it_good_enough(self):
        for names in ("甲乙丙丁", "丁丙乙甲"):
            _, found = self.order(names)
            self.assertEqual({item.candidate for item in found.delivery.entries}, {"甲", "乙"}, names)

    def test_the_one_who_ranks_is_not_told_which_is_new_or_who_led_before(self):
        desk, _ = self.order("甲乙丙丁")
        seen = desk.observe()
        asked = [item for item in self.pending(desk, seen) if item.kind == "ranking" and not item.subject.startswith("N-")]
        self.assertTrue(asked)
        for item in asked:
            self.assertIn("少见不加分也不减分", item.text)
            for said in ("新关系", "新发现", "名次"):
                self.assertNotIn(said, item.text)

    def pending(self, desk, seen):
        found = deliver(desk.spec, desk.rules, seen.features, seen.verdicts, (), (), {"level": "L2"}, (), [
            desk.answer(q) for q in deliver(desk.spec, desk.rules, seen.features, seen.verdicts, policy={"level": "L2"}).needs if q.kind == "echo"])
        return found.needs

    def test_same_question_whatever_order_they_came_in(self):
        """来的先后不同，问题编号相同，答过的不重问，也就没有机会按先后改口。"""
        keys = []
        for names in ("甲乙丙丁", "丁丙乙甲"):
            desk, _ = self.order(names)
            keys.append({item.id for item in self.pending(desk, desk.observe())})
        self.assertEqual(*keys)


if __name__ == "__main__":
    unittest.main()
