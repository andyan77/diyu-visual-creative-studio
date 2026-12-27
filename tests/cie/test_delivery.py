"""C09：归属、合并、限量、切层与未展示原因。"""

import unittest
from dataclasses import replace

from support import Desk, at_level, judged_again, permutations, reasons, review_rules, shown

from cie import advance, deliver
from contracts.codec import dump

FORM, COLOR, STUFF = "看ra", "看rb", "看rc"


def alike(*names, **extra):
    return {name: {"effects": {"ra": "e1"}, **extra} for name in names}


class ArrangeTest(unittest.TestCase):
    """架构第 4.5.1 节：形体推荐甲、乙，色块推荐甲、丙，材质空缺。"""

    def setUp(self):
        self.desk = Desk({
            "甲": {"effects": {"ra": "e1", "rb": "e1"}}, "乙": {"effects": {"ra": "e2"}}, "丙": {"effects": {"rb": "e2"}},
        }, review_rules(relations=("ra", "rb", "rc")), ranks={FORM: [["甲"], ["乙"]], COLOR: [["甲"], ["丙"]]})
        self.order = {"directions": [FORM, COLOR, STUFF]}

    def names(self, **policy):
        return [name for name, _ in shown(self.desk.deliver(**{**self.order, **policy}))]

    def test_one_candidate_in_two_directions_is_listed_once(self):
        result = self.desk.deliver(**self.order)
        self.assertEqual(shown(result), [
            ("甲", [(FORM, 1, ()), (COLOR, 1, ())]), ("乙", [(FORM, 2, ())]), ("丙", [(COLOR, 2, ())]),
        ])
        self.assertEqual([d.shown for d in result.delivery.directions], [("甲", "乙"), ("甲", "丙"), ()])

    def test_limits_hide_but_never_lose(self):
        before = self.desk.deliver(**self.order)
        self.assertEqual(self.names(top=1), ["甲"])
        for narrow in ({"top": 1}, {"total": 1}):
            self.assertEqual(shown(self.desk.deliver(**self.order, **narrow)), [("甲", [(FORM, 1, ()), (COLOR, 1, ())])])
        self.assertEqual(reasons(self.desk.deliver(**self.order, top=1))[FORM], {"乙": "排在每方向最多 1 个之外：乙 的理由"})
        limited = self.desk.deliver(**self.order, total=2)
        self.assertEqual([name for name, _ in shown(limited)], ["甲", "乙"])
        self.assertEqual(reasons(limited)[COLOR]["丙"], "整份清单最多 2 个，已满")
        self.assertEqual(self.desk.deliver(**self.order), before)

    def test_changing_the_display_asks_nothing_new(self):
        for policy in ({}, {"top": 1}, {"total": 1}, {"seed": 5}, {"directions": [COLOR]}):
            self.desk.deliver(**{**self.order, **policy})
        self.assertEqual({subject for kind, subject in self.desk.asked if kind == "ranking"}, {FORM, COLOR})
        seen = self.desk.observe()
        ids = {q.id for policy in ({}, {"top": 1}, {"total": 1}) for q in deliver(
            self.desk.spec, self.desk.rules, seen.features, seen.verdicts, policy=policy).needs}
        self.assertEqual(len(ids), 2)

    def test_every_candidate_is_listed_or_explained(self):
        self.desk.works.update({
            "丁": {"effects": {"ra": "unknown"}}, "戊": {"effects": {"ra": "e3"}, "verdict": "pending"},
            "己": {"effects": {"ra": "e3"}, "verdict": "rejected"}, "庚": {}, "辛": {"effects": {"ra": "e3"}},
        })
        self.desk.ranks[FORM] = [["甲"], ["乙"]]
        result = self.desk.deliver(**self.order)
        why = {**reasons(result)[FORM], **{item.candidate: item.reason for item in result.delivery.unplaced}}
        self.assertEqual(why, {
            "丁": "归属待核：ra 看不清", "戊": "待核：看过", "己": "未达底线：看过", "辛": "主责未推荐：辛 的理由",
            "庚": "不涉及所列的任何交付方向",
        })
        self.assertEqual({name for name, _ in shown(result)} | set(why), set(self.desk.works))

    def test_nothing_good_enough_is_delivered_as_it_is(self):
        for change in ({"verdict": "rejected"}, None):
            desk = Desk({name: {"effects": {"ra": "e1"}, **(change or {})} for name in "甲乙"}, ranks={FORM: []})
            result = desk.deliver()
            self.assertEqual((result.status, shown(result), len(reasons(result)[FORM])), ("OK", [], 2))


class MergeTest(unittest.TestCase):
    def swaps(self, **answers):
        return {(FORM, pair): answer for pair, answer in answers.items()}

    def test_r5_interchange_is_not_passed_along(self):
        """R5：甲乙、乙丙可互换，甲丙不可。三项都不合并，换输入次序仍一致。"""
        for last in ("rejected", "unknown"):
            swaps = self.swaps(乙甲="confirmed", 丙乙="confirmed", 丙甲=last)
            expected = [("甲", [(FORM, 1, ())]), ("乙", [(FORM, 2, ())]), ("丙", [(FORM, 3, ())])]
            for order in permutations("甲乙丙"):
                desk = Desk(alike(*order), swaps=swaps, ranks={FORM: [["甲"], ["乙"], ["丙"]]})
                self.assertEqual(shown(desk.deliver()), expected)

    def test_fully_interchangeable_group_shares_one_place(self):
        """两两确认可互换才合并，由主责排在最前的一个代表，成员都保留。"""
        swaps = self.swaps(乙甲="confirmed", 丙乙="confirmed", 丙甲="confirmed")
        result = Desk(alike(*"甲乙丙"), swaps=swaps, ranks={FORM: [["乙"], ["甲"], ["丙"]]}).deliver(top=1)
        self.assertEqual(shown(result), [("乙", [(FORM, 1, ("丙", "甲"))])])
        self.assertEqual(reasons(result)[FORM], {"甲": "与 乙 可互换，由它代表", "丙": "与 乙 可互换，由它代表"})

    def test_only_confirmed_lookalikes_are_asked_about(self):
        """有差异、有未知、或只有文字主张的一对，不问能否互换，也不合并。"""
        cases = {
            "另一项关系不同": (alike("甲") | {"乙": {"effects": {"ra": "e1", "rb": "e2"}}}, "text"),
            "另一项看不清": ({name: {"effects": {"ra": "e1", "rb": "unknown"}} for name in "甲乙"}, "text"),
            "只有文字主张": (alike(*"甲乙"), "preview"),
        }
        for name, (works, level) in cases.items():
            with self.subTest(name):
                desk = Desk(works, review_rules(level), swaps=self.swaps(乙甲="confirmed"))
                self.assertEqual([entry for entry, _ in shown(desk.deliver(directions=[FORM]))], ["乙", "甲"])
                self.assertNotIn("interchange", {kind for kind, _ in desk.asked})

    def test_a_claim_on_either_side_is_not_enough_to_merge(self):
        """只要一方是文字主张，就不问能否互换，与谁编号在前无关。"""
        desk = Desk(alike(*"甲乙"))
        seen = desk.observe()
        for levels, asked in (({}, 1), ({"甲": "claimed"}, 0), ({"乙": "claimed"}, 0)):
            with self.subTest(levels):
                features = at_level(seen.features, **levels)
                found = deliver(desk.spec, desk.rules, features, judged_again(features, seen.verdicts), policy={"directions": [FORM]})
                self.assertEqual((found.status, [q.kind for q in found.needs].count("interchange")), ("NEEDS", asked))

    def test_interchange_holds_only_where_it_was_confirmed(self):
        both = {name: {"effects": {"ra": "e1", "rb": "e1"}} for name in "甲乙"}
        result = Desk(both, swaps={(FORM, "乙甲"): "confirmed", (COLOR, "乙甲"): "rejected"}).deliver(directions=[FORM, COLOR])
        self.assertEqual(shown(result), [("乙", [(FORM, 1, ("甲",)), (COLOR, 1, ())]), ("甲", [(COLOR, 2, ())])])


class RankingPremiseTest(unittest.TestCase):
    """排序以全部参评候选的全部实际作用为前提，不只看该方向自己的作用。"""

    def ranking(self, **changes):
        """改动某个候选后，形体方向的排序是哪个问题。"""
        works = {"甲": {"effects": {"ra": "e1", "rb": "e1"}}, "乙": {"effects": {"ra": "e2"}}, "丙": {"effects": {"ra": "e3"}, "verdict": "rejected"}}
        for name, change in changes.items():
            works[name] = {**works[name], **change}
        desk = Desk(works)
        seen = desk.observe()
        return next(q.id for q in deliver(desk.spec, desk.rules, seen.features, seen.verdicts).needs if (q.kind, q.subject) == ("ranking", FORM))

    def test_correcting_any_effect_of_any_ranked_candidate_asks_again(self):
        first = self.ranking()
        self.assertEqual(self.ranking(), first)
        for change in (
            {"甲": {"effects": {"ra": "e1", "rb": "e2"}}}, {"甲": {"effects": {"ra": "e1"}}},
            {"乙": {"effects": {"ra": "e2", "rb": "e1"}}}, {"乙": {"effects": {"ra": "e3"}}},
        ):
            with self.subTest(change):
                self.assertNotEqual(self.ranking(**change), first)
        self.assertEqual(self.ranking(丙={"effects": {"ra": "e2"}}), first, "不参评的候选不影响排序")
        self.assertEqual(self.ranking(甲={"develop": "再收一收"}), first, "作用没变")


class StaleVerdictTest(unittest.TestCase):
    def test_verdict_given_on_other_effects_is_refused_by_name(self):
        """新特征配旧判断：不产出清单，说明是哪个候选、要重新 observe。合格与不合格都一样。"""
        for verdict in ("qualified", "rejected"):
            with self.subTest(verdict):
                works = {"甲": {"effects": {"ra": "e1"}, "verdict": verdict}, "乙": {"effects": {"ra": "e2"}}}
                desk = Desk(works)
                old, works["甲"] = desk.observe(), {**works["甲"], "effects": {"ra": "e3"}}
                new = desk.observe()
                refused = deliver(desk.spec, desk.rules, new.features, old.verdicts)
                self.assertEqual((refused.status, refused.delivery, refused.needs), ("INVALID_INPUT", None, ()))
                self.assertIn("甲", refused.reasons[0])
                self.assertIn("重新 observe", refused.reasons[0])
                self.assertNotIn("乙", refused.reasons[0])
                self.assertEqual(deliver(desk.spec, desk.rules, new.features, new.verdicts).status, "NEEDS")

    def test_verdict_must_say_what_it_rests_on(self):
        desk = Desk(alike("甲"))
        seen = desk.observe()
        silent = {key: value for key, value in dump(seen.verdicts[0]).items() if key != "premise"}
        self.assertIn("缺少字段：premise", deliver(desk.spec, desk.rules, seen.features, [silent]).reasons[0])
        self.assertIn("缺少字段：premise", advance(desk.follow().state, {"verdict": silent}).reasons[0])

    def test_rewording_the_basis_keeps_the_verdict_usable(self):
        desk = Desk(alike(*"甲乙"))
        seen = desk.observe()
        reworded = [replace(item, basis="换一处引文") for item in seen.features]
        self.assertEqual(deliver(desk.spec, desk.rules, reworded, seen.verdicts), deliver(desk.spec, desk.rules, seen.features, seen.verdicts))


class PolicyTest(unittest.TestCase):
    layers = [
        {"id": "形", "level": "L2", "relations": ["ra"]}, {"id": "色", "level": "L2", "relations": ["rb"]},
        {"id": "形一", "level": "L3", "parent": "形", "relations": ["ra"]},
        {"id": "形二", "level": "L3", "parent": "形", "relations": ["ra", "rb"]},
    ]

    def desk(self):
        return Desk({"甲": {"effects": {"ra": "e1"}}, "乙": {"effects": {"rb": "e1"}}}, review_rules(delivery=self.layers))

    def test_levels_are_rebuilt_from_all_candidates(self):
        """切层从全部候选重新组织。没有更细划分的方向原样保留，并标明实际层级。"""
        wide, deep = self.desk().deliver(), self.desk().deliver(level="L3")
        self.assertEqual({d.direction: d.shown for d in wide.delivery.directions}, {"形": ("甲",), "色": ("乙",)})
        self.assertEqual({d.direction: (d.level, d.shown) for d in deep.delivery.directions},
                         {"形一": ("L3", ("甲",)), "形二": ("L3", ("乙", "甲")), "色": ("L2", ("乙",))})
        inside = self.desk().deliver(level="L3", directions=["形"])
        self.assertEqual({d.direction for d in inside.delivery.directions}, {"形一", "形二"})

    def test_wrong_requests_name_what_is_available(self):
        for policy, reason in (
            ({"level": "L4"}, "可用 L2、L3"), ({"directions": ["形一"]}, "可用 形、色"), ({"top": 0}, "至少为 1"), ({"total": 0}, "至少为 1"),
        ):
            with self.subTest(policy):
                refused = self.desk().deliver(**policy)
                self.assertEqual(refused.status, "INVALID_INPUT")
                self.assertIn(reason, refused.reasons[0])
        bare = review_rules()
        del bare["delivery_directions"]
        self.assertIn("没有声明交付方向", Desk({"甲": {}}, bare).deliver().reasons[0])

    def test_ranking_must_cover_exactly_the_qualified(self):
        for order in ([["甲"], ["甲"]], [["甲"], ["丙"]]):
            desk = Desk({**alike(*"甲乙"), "丙": {"effects": {"ra": "e1"}, "verdict": "rejected"}}, ranks={FORM: order})
            self.assertEqual(desk.deliver().status, "INVALID_INPUT")
        desk = Desk(alike(*"甲乙"))
        answer = desk.answer
        desk.answer = lambda q: {**answer(q), **({"reasons": {"甲": "好"}} if q.kind == "ranking" else {})}
        self.assertIn("须为每个合格候选写明理由，多出或漏掉：乙", desk.deliver().reasons[0])

    def test_ties_follow_the_recorded_seed(self):
        """并列且超出上限时按展示种子截取：同一种子不变，不同种子都有机会，不看 ID 大小。"""
        desk = Desk(alike(*"甲乙"), swaps={}, ranks={FORM: [["甲", "乙"]]})
        firsts = [shown(desk.deliver(top=1, seed=seed))[0][0] for seed in range(12)]
        self.assertEqual(set(firsts), {"甲", "乙"})
        self.assertEqual(firsts, [shown(desk.deliver(top=1, seed=seed))[0][0] for seed in range(12)])


if __name__ == "__main__":
    unittest.main()
