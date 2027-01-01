"""从实际成果找反复：三类各能报出，必要的共同点不误报，说不清的只留记录。"""

import unittest
from dataclasses import replace

from support import Desk, review_rules

from cie import recur

A, B, C, D = ("ra", "Vary"), ("ra", "Invert"), ("rb", "Vary"), ("rb", "Invert")
MINE = {"source": "model", "needed": "no", "limits": "yes"}


def linked():
    """四项任务都要同时改两项关系。"""
    rules = review_rules()
    for item in rules["search_directions"]:
        for use in item["operators"]:
            use["links"] = [name for name in ("ra", "rb") if name != item["relation"]]
    return rules


def works(*effects, tasks=(A, B, C, D)):
    return {name: {"task": task, "effects": dict(zip(("ra", "rb"), pair, strict=True))} for name, task, pair in zip("甲乙丙丁", tasks, effects, strict=False)}


class RecurringTest(unittest.TestCase):
    def ask(self, made, told=None, shared=(), origin=MINE, rules=None, clash=None, **places):
        """told 是逐份的机制，不写就停在问归纳之前。clash 是哪几对不能同时采用，缺省都可以。"""
        desk = Desk(made, rules or linked())
        state = desk.follow(desk.places(**places)).state
        self.asked, habits, origins, clashes = [], [], [], []
        while True:
            found = recur(desk.spec, desk.rules, state, desk.candidates(), (), habits, origins, clashes)
            self.asked += found.needs
            if fresh := [item for item in found.needs if item.kind == "clash"]:
                clashes += [{"question_id": item.id, "pairs": clash or {}, "unsure": (), "by": item.answer_by, "stand_in": True} for item in fresh]
                continue
            habit, *_ = [item for item in found.needs if item.kind == "habit"] or [None]
            if habit and told is not None:
                names = habit.subject.split("、")
                habits.append({"question_id": habit.id, "works": {name: told.get(name, name) for name in names}, "shared": shared, "by": habit.answer_by, "stand_in": True})
                continue
            fresh = [item for item in found.needs if item.kind == "origin"]
            if not fresh:
                return found
            origins += [{"question_id": item.id, "by": item.answer_by, "stand_in": True, "basis": "看过原件", **origin} for item in fresh]

    def kinds(self, found):
        return [item.kind for item in found.repeats]

    def test_one_effect_again_and_again(self):
        found = self.ask(works(("e1", "e1"), ("e1", "e2"), ("e1", "e3"), ("e2", "e1")), {})
        item, = found.repeats
        self.assertEqual((found.status, item.kind, item.candidates, len(item.tasks)), ("OK", "single", ("丙", "乙", "甲"), 3))
        self.assertIn("ra 的 e1", item.text)

    def test_scattered_alone_but_always_paired(self):
        """两项各有两种，看单项是分散的，搭配却只有两种。换一份的搭配就不算。"""
        found = self.ask(works(("e1", "e1"), ("e1", "e1"), ("e2", "e2"), ("e2", "e2")), {})
        item, = found.repeats
        self.assertEqual((item.kind, len(item.candidates)), ("pairing", 4))
        self.assertEqual(self.ask(works(("e1", "e1"), ("e1", "e2"), ("e2", "e2"), ("e2", "e1")), {}).repeats, ())

    def test_different_effects_by_the_same_mechanism(self):
        made = works(("e1", "e2"), ("e2", "e1"), ("e3", "e3"))
        self.assertEqual(self.kinds(self.ask(made, dict.fromkeys("甲乙丙", "靠遮挡"))), ["mechanism"])
        apart = self.ask(made, {"甲": "靠遮挡", "乙": "靠光影", "丙": "靠错位"})
        self.assertEqual((apart.repeats, len(apart.mechanisms)), ((), 3), "各靠各的不算")
        same = self.ask(works(("e1", "e1"), ("e1", "e1")), dict.fromkeys("甲乙", "靠遮挡"))
        self.assertNotIn("mechanism", self.kinds(same), "作用本来就一样的，已经列在单项反复里")

    def test_a_premise_nobody_asked_for(self):
        found = self.ask(works(("e1", "e2"), ("e2", "e1")), {}, shared=("都默认站着", "都默认站着。"))
        self.assertEqual([(item.kind, item.text) for item in found.repeats], [("premise", "都默认站着")])

    def test_a_ruling_needs_source_need_and_limit(self):
        """次数一样，结论只看来源、是否必要和有没有挡住选择。"""
        made = works(("e1", "e2"), ("e2", "e1"))
        for change, ruling in (
                ({}, "open"), ({"source": "template"}, "open"), ({"source": "commission"}, "necessary"), ({"source": "fact"}, "necessary"),
                ({"source": "professional"}, "necessary"), ({"needed": "yes"}, "necessary"), ({"needed": "unknown"}, "noted"),
                ({"limits": "no"}, "noted"), ({"limits": "unknown"}, "noted"), ({"source": "unknown"}, "noted")):
            with self.subTest(change):
                item, = self.ask(made, {}, shared=("都默认站着",), origin={**MINE, **change}).repeats
                self.assertEqual(item.ruling, ruling, item.why)
                self.assertTrue(item.why)

    def test_nothing_is_concluded_before_it_is_checked(self):
        found = self.ask(works(("e1", "e1"), ("e1", "e2"), ("e1", "e3")))
        self.assertEqual((found.status, [item.kind for item in found.needs]), ("NEEDS", ["habit"]))
        self.assertEqual([item.ruling for item in found.repeats], ["open"], "单项反复不必等归纳")

    def test_the_viewer_is_not_told_the_tasks(self):
        """归纳的一方看不到任务、作用和分工，问句里也没有。"""
        self.ask(works(("e1", "e2"), ("e2", "e1")), {})
        habit, = {item for item in self.asked if item.kind == "habit"}
        for secret in ("Vary", "Invert", "ra", "rb", "e1", "反转", "变化"):
            self.assertNotIn(secret, habit.text)
        self.assertEqual(habit.answer_by, "独立观察者")

    def test_only_own_and_delivered_work_counts(self):
        """没有响应的、执行端收到的不是实发内容的、主责改出来的，都不说明任务做出了什么。"""
        made = works(("e1", "e1"), ("e1", "e2"), ("e2", "e3"))
        for name, change in (("没有核实送达", {"visible": False}), ("主责改的", {"revised": ("乙",)})):
            with self.subTest(name):
                self.assertEqual(self.ask(made, {}, 乙=change).repeats, ())
        made["乙"]["response"] = "none"
        self.assertEqual(self.ask(made, {}).repeats, ())

    def test_one_task_is_not_a_pattern(self):
        found = self.ask(works(("e1", "e1"), ("e1", "e1"), tasks=(A, A)), {})
        self.assertEqual((found.status, found.repeats, {item.kind for item in self.asked}), ("OK", (), {"clash"}))
        self.assertIn("不到两项", found.reasons[0])

    def test_claims_and_unclear_ones_are_not_evidence(self):
        desk = Desk(works(("e1", "e1"), ("e1", "e2"), ("e1", "e3")), linked())
        state = desk.follow(**dict.fromkeys("甲乙丙", "claimed")).state
        self.assertEqual(recur(desk.spec, desk.rules, state, desk.candidates()).repeats, ())

    def test_a_partial_answer_is_refused(self):
        desk = Desk(works(("e1", "e2"), ("e2", "e1")), linked())
        state = desk.follow().state
        habit, _ = recur(desk.spec, desk.rules, state, desk.candidates()).needs
        told = {"question_id": habit.id, "works": {"甲": "靠遮挡"}, "shared": (), "by": habit.answer_by, "stand_in": True}
        self.assertEqual(recur(desk.spec, desk.rules, state, desk.candidates(), (), [told]).status, "INVALID_INPUT")

    def test_whether_two_can_be_used_together_is_asked_once(self):
        """合格的几份一次问完，不逐对问。不合格的不问，不足两份的不问，写的不是这一批的退回。"""
        made = works(("e1", "e2"), ("e2", "e1"), ("e3", "e3"))
        self.assertEqual(self.ask(made, {}, clash={"乙、甲": "同一件衬衫"}).clash.pairs, {"乙、甲": "同一件衬衫"})
        self.assertEqual([item.subject for item in self.asked if item.kind == "clash"], ["丙、乙、甲"])
        for wrong in ({"甲、乙": "写反了"}, {"乙、丁": "没有这一份"}):
            self.assertEqual(self.ask(made, {}, clash=wrong).status, "INVALID_INPUT")
        made["丙"]["verdict"] = made["乙"]["verdict"] = "rejected"
        self.assertIsNone(self.ask(made, {}).clash)
        self.assertNotIn("clash", [item.kind for item in self.asked])

    def test_order_does_not_matter(self):
        desk = Desk(works(("e1", "e1"), ("e1", "e1"), ("e2", "e2"), ("e2", "e2")), linked())
        state = desk.follow().state
        turned = replace(state, features=dict(reversed(state.features.items())))
        self.assertEqual(recur(desk.spec, desk.rules, state, desk.candidates()), recur(desk.spec, desk.rules, turned, desk.candidates()[::-1]))


if __name__ == "__main__":
    unittest.main()
