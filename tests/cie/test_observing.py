"""C05、C06：按原件认作用，逐项关系比较。"""

import json
import unittest
from pathlib import Path

from support import Desk, review_rules, spec

from cie import compare, observe, plan
from contracts.codec import digest


def results(found):
    return {(a.pair, a.relation): (a.result, a.level) for a in found.assessments}


class ObserveTest(unittest.TestCase):
    def test_effects_come_from_the_original_not_the_plan(self):
        """任务要改 ra，实际只改了 rb：按原件归类，任务标签不算数。"""
        desk = Desk({"甲": {"task": ("ra", "Vary"), "effects": {"rb": "e2"}, "response": "none"}})
        (feature,) = desk.observe().features
        self.assertEqual({key: trait.effect for key, trait in feature.traits.items()}, {"ra": "not_applicable", "rb": "e2"})
        self.assertEqual((feature.response, feature.stand_in), ("none", True))
        self.assertEqual([entry.candidate for entry in desk.deliver().delivery.entries], ["甲"])

    def test_missing_answers_are_asked_and_the_rest_is_returned(self):
        desk = Desk({"甲": {"effects": {"ra": "e1"}}, "乙": {"effects": {"ra": "e2"}}})
        first = observe(desk.spec, desk.rules, desk.plan.tasks, desk.candidates())
        self.assertEqual((first.status, len(first.needs), first.features), ("NEEDS", 4, ()))
        known = [desk.answer(q) for q in first.needs if q.kind == "observation" and q.subject == "甲"]
        second = observe(desk.spec, desk.rules, desk.plan.tasks, desk.candidates(), known)
        self.assertEqual((second.status, len(second.needs), [f.candidate for f in second.features]), ("NEEDS", 3, ["甲"]))
        self.assertEqual(second.used, (known[0]["question_id"],))

    def test_questions_belong_to_one_commission(self):
        """换了委托就是新问题，同一方案也要重新判断。"""
        ids = [
            {q.id for q in observe(desk.spec, desk.rules, desk.plan.tasks, desk.candidates()).needs}
            for desk in (Desk({"甲": {}}), Desk({"甲": {}}), Desk({"甲": {}}, commission_ref="d" * 64))
        ]
        self.assertEqual((ids[0] == ids[1], ids[0] & ids[2]), (True, set()))

    def test_answers_that_cannot_be_trusted_are_refused(self):
        desk = Desk({"甲": {"effects": {"ra": "e1"}}})
        ask = observe(desk.spec, desk.rules, desk.plan.tasks, desk.candidates()).needs[0]
        good = desk.answer(ask)
        cases = {
            "应恰好覆盖": {"effects": {"ra": "e1"}},
            "没有声明的作用 e9": {"effects": {"ra": "e9", "rb": "unknown"}},
            "应由主责": {"by": "创作者"},
            "stand_in 应为 true 或 false": {"stand_in": "是"},
        }
        for reason, change in cases.items():
            with self.subTest(reason):
                bad = observe(desk.spec, desk.rules, desk.plan.tasks, desk.candidates(), [{**good, **change}])
                self.assertEqual(bad.status, "INVALID_INPUT")
                self.assertIn(reason, bad.reasons[0])
        silent = {key: value for key, value in good.items() if key != "stand_in"}
        self.assertIn("缺少字段：stand_in", observe(desk.spec, desk.rules, desk.plan.tasks, desk.candidates(), [silent]).reasons[0])
        stale = [{**desk.candidates()[0], "task_ref": "旧版"}]
        self.assertIn("版本不在本次计划中", observe(desk.spec, desk.rules, desk.plan.tasks, stale).reasons[0])

    def test_effect_outside_the_matrix_can_be_seen_and_compared(self):
        """矩阵没有的作用立临时类，与已声明的作用同等参与，同名不同义则拒收。"""
        new = ({"id": "新", "text": "没有分界"},)
        works = {"甲": {"effects": {"ra": "新"}}, "乙": {"effects": {"ra": "新"}}, "丙": {"effects": {"ra": "e1"}}}
        desk = Desk(works, temporary=new)
        found = results(compare(desk.observe().features))
        self.assertEqual((found[("丙", "乙"), "ra"][0], found[("乙", "甲"), "ra"][0]), ("different", "same"))
        self.assertIn(("ra", "新", ("乙", "甲")), [(c.relation, c.effect, c.qualified) for c in desk.follow().cells])
        ask = [q for q in observe(desk.spec, desk.rules, desk.plan.tasks, desk.candidates()).needs if q.kind == "observation"]
        clash = [{**desk.answer(q), "temporary": [{"id": "新", "text": f"说法{i}"}]} for i, q in enumerate(ask)]
        self.assertIn("两种说明", observe(desk.spec, desk.rules, desk.plan.tasks, desk.candidates(), clash).reasons[0])

    def test_effects_are_declared_once_and_can_be_checked(self):
        """作用类声明有误时在规划前就拒绝。"""
        cases = {
            "标识重复": lambda r: r["relations"][0]["effects"].append({"id": "e1", "text": "x"}),
            "不能叫 unknown": lambda r: r["relations"][0]["effects"].append({"id": "unknown", "text": "x"}),
            "须声明作用类": lambda r: r["relations"][0].pop("effects"),
            "应写作 L1": lambda r: r["delivery_directions"][0].update(level="二级"),
            "应比上级": lambda r: r["delivery_directions"][0].update(parent="看rb"),
            "引用了不存在的": lambda r: r["delivery_directions"][0].update(parent="没有"),
        }
        for reason, change in cases.items():
            with self.subTest(reason):
                rules = review_rules()
                change(rules)
                self.assertIn(reason, plan(spec(rules), rules, {}, {"calls": 9}).reasons[0])


class CompareTest(unittest.TestCase):
    def test_wording_does_not_decide(self):
        """同文异机制判异，异文同作用判同。"""
        found = results(compare(Desk({
            "甲": {"text": "同一句话", "effects": {"ra": "e1"}},
            "乙": {"text": "同一句话", "effects": {"ra": "e2"}, "task": ("ra", "Invert")},
            "丙": {"text": "换了说法", "effects": {"ra": "e1"}},
        }).observe().features))
        self.assertEqual({pair: found[pair, "ra"][0] for pair, relation in found if relation == "ra"},
                         {("丙", "乙"): "different", ("丙", "甲"): "same", ("乙", "甲"): "different"})

    def test_effect_present_on_one_side_only_is_a_difference(self):
        found = results(compare(Desk({"甲": {"effects": {"ra": "e1"}}, "乙": {}}).observe().features))
        self.assertEqual({relation: result for (_, relation), (result, _) in found.items()}, {"ra": "different", "rb": "not_applicable"})

    def test_unknown_is_never_the_same(self):
        found = results(compare(Desk({
            "甲": {"effects": {"ra": "unknown", "rb": "e1"}}, "乙": {"effects": {"ra": "unknown", "rb": "e1"}},
        }).observe().features))
        self.assertEqual(found, {(("乙", "甲"), "ra"): ("unknown", "confirmed"), (("乙", "甲"), "rb"): ("same", "confirmed")})

    def test_visual_effects_stay_claims_when_there_is_only_text(self):
        desk = Desk({"甲": {"effects": {"ra": "e1"}}, "乙": {"effects": {"ra": "e1"}}}, review_rules("preview"))
        self.assertEqual(results(compare(desk.observe().features))[("乙", "甲"), "ra"], ("same", "claimed"))

    def test_splitting_a_column_changes_nothing_downstream(self):
        """一列等义拆成十列，再加一项等义关系：问题、特征、比较和清单逐项一致。"""
        works = {"甲": {"effects": {"ra": "e1"}}, "乙": {"effects": {"ra": "e1", "rb": "e2"}}}
        plain, split = review_rules(), review_rules()
        split["dimensions"] += [{"id": f"x{i}", "type": "open", "same_as": "d_ra"} for i in range(10)]
        split["relations"][0]["dimensions"] = [f"x{i}" for i in range(10)]
        split["relations"].append({"id": "alias", "dimensions": ["x3"], "observe": "另一种叫法", "same_as": "ra"})
        split["delivery_directions"][0]["relations"] = ["alias"]
        one, two = Desk(works, plain), Desk(works, split)
        self.assertEqual(one.observe(), two.observe())
        self.assertEqual(one.deliver(), two.deliver())
        self.assertEqual(one.asked, two.asked)


class OldRecordTest(unittest.TestCase):
    def test_fields_added_later_do_not_change_earlier_digests(self):
        """I1 已保存的矩阵按原摘要绑定，新增的可选字段不改变它。"""
        from contracts.codec import parse
        from contracts.search import Matrix
        folder = Path(__file__).resolve().parent.parent / "cases" / "two-chances"
        rules = parse(Matrix, json.loads((folder / "matrix.json").read_text(encoding="utf-8")))
        self.assertEqual(digest(rules), "7b9bc5d904888d1ad24631042f200bed4ad209fa057158a2f7f62abe62e9a1c3")


if __name__ == "__main__":
    unittest.main()
