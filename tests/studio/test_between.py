"""几份之间要一起变的，单看一份看不出来：要有同一对合格方案，在约定的几项上都确证不同。标签齐全不等于变了，看不清不等于没有变。"""

import itertools
import types
import unittest
from dataclasses import replace

from casting import CastingCase

from contracts.codec import dump, parse
from contracts.review import ABSENT, UNKNOWN, Feature, SearchState, Trait, Verdict
from contracts.search import Commission, Matrix, Prepared, Requirement, RequiredTask, Want
from studio import review
from studio.desk import Desk

KINDS = {"front": ("shut", "open"), "layers": ("little", "much"), "waist": ("low", "natural", "high")}
TOGETHER = (("front", "layers"), ("front", "waist"))


def matrix():
    """三项关系各看一种结果，各有操作能去做。"""
    return parse(Matrix, {
        "schema": "matrix/2", "matrix": "m", "revision": "1", "dimensions": [{"id": f"{name}_d", "type": "open"} for name in KINDS],
        "relations": [{"id": name, "label": f"{name}项", "dimensions": [f"{name}_d"], "observe": "看", "confirmed_by": "text",
                       "effects": [{"id": effect, "text": f"{name}是{effect}"} for effect in effects]} for name, effects in KINDS.items()],
        "search_directions": [{"id": f"to_{name}", "relation": name, "operators": [
            {"op": "Vary", "text": f"换{name}", "scope": effect, "fills": [{"relation": name, "effect": effect}]} for effect in effects]} for name, effects in KINDS.items()]})


def works(**made):
    """方案 → 三项各做到哪一类。写 ?x 的是只有文字主张，没有图证。"""
    features, verdicts = {}, {}
    for name, effects in made.items():
        features[name] = Feature(name, f"t-{name}", "full", {
            key: Trait(effect.lstrip("?"), "claimed" if effect[0] == "?" else "confirmed", effect.lstrip("?")) for key, effect in zip(KINDS, effects)}, "主责", True, "看图")
        verdicts[name] = Verdict(name, "qualified", "主责", True, "看图", "p")
    return SearchState({}, {}, {}, features=features, verdicts=verdicts)


def asked(between=TOGETHER, **changes):
    return parse(Commission, {"schema": "commission/1", "id": "c", "version": "1", "project": "p", "lead": "主责", "text": "开合一变，露层和腰线也跟着变", **changes, "prepared": {
        "commission_ref": "x", "requirements": [{"id": f"R{n}", "quote": f"第{n}句", "text": "跟着变", "between": list(keys)} for n, keys in enumerate(between)]}})


def told(state, between=TOGETHER, done=True):
    return review.between(asked(between), matrix(), state, done)


class PairTest(unittest.TestCase):
    def test_full_labels_with_an_unmoved_waist_are_not_a_change(self):
        """只差一个条件：一份系合、一份敞开，露层也变了，腰线落点没动，不算。只把落点挪开才算。再把露层改回去，又不算。"""
        right, wrong = told(works(甲=("shut", "little", "natural"), 乙=("open", "much", "natural")))
        self.assertEqual((right, len(wrong)), ([], 1))
        self.assertIn("front项、layers项 变了，waist项 没有变（都是“natural”）", wrong[0]["why"])
        self.assertIn("extend --fill waist=high 补一份", wrong[0]["next"])
        right, wrong = told(works(甲=("shut", "little", "natural"), 乙=("open", "much", "low")))
        self.assertEqual((wrong, right[0]["pair"]), ([], ["乙", "甲"]))
        right, wrong = told(works(甲=("shut", "little", "natural"), 乙=("open", "little", "low")))
        self.assertEqual(right, [])
        self.assertIn("layers项 没有变", wrong[0]["why"])

    def test_two_pairs_each_half_right_are_not_pieced_together(self):
        """甲乙腰线没变，甲丙露层没变，乙丙开合没变：没有同一对三项都变。两句没有共用的关系，才各看各的。"""
        state = works(甲=("shut", "little", "low"), 乙=("open", "much", "low"), 丙=("open", "little", "high"))
        right, wrong = told(state)
        self.assertEqual((right, len(wrong)), ([], 1))
        right, wrong = told(state, (("layers",), ("waist",)))
        self.assertEqual((wrong, len(right)), ([], 2))

    def test_what_cannot_be_seen_waits(self):
        """看不清、只有文字主张、一方不涉及：都写待核，不说变了，也不说没有变，更不叫人另补一份。"""
        for waist in (UNKNOWN, "?low", ABSENT):
            right, wrong = told(works(甲=("shut", "little", "natural"), 乙=("open", "much", waist)))
            with self.subTest(waist):
                self.assertEqual(right, [])
                self.assertIn("待核", wrong[0]["why"])
                self.assertNotIn("没有变", wrong[0]["why"])
                self.assertNotIn("--fill", wrong[0]["next"])

    def test_only_what_qualified_counts(self):
        state = works(甲=("shut", "little", "natural"), 乙=("open", "much", "low"))
        state = replace(state, verdicts={**state.verdicts, "乙": replace(state.verdicts["乙"], verdict="rejected")})
        self.assertIn("不到两份", told(state)[1][0]["why"])

    def test_every_small_case_agrees_with_listing_all_in_any_order(self):
        """三份各取两类的全部取法，与直接按定义列出的一样，换送达次序不变。"""
        choices = list(itertools.product(("shut", "open"), ("little", "much"), ("low", "high")))
        for made in itertools.combinations_with_replacement(choices, 3):
            truth = any(all(a != b for a, b in zip(one, two)) for one, two in itertools.combinations(made, 2))
            for order in ((0, 1, 2), (2, 0, 1)):
                right, wrong = told(works(**{"甲乙丙"[n]: made[n] for n in order}))
                self.assertEqual((bool(right), bool(wrong)), (truth, not truth), made)


class AccountTest(CastingCase):
    """从派发走到清单和网页：场景和神态要一起变。"""

    def agreed(self, **moods):
        """moods 是哪个场景的人物神态不是安静。"""
        self.commission = {**{name: value for name, value in self.commission.items() if name not in ("wanted", "required")}, "prepared": {
            "commission_ref": "x", "requirements": [{"id": "R1", "quote": "场景换了，神态也跟着变", "text": "跟着变", "between": ["scene", "cast"]}]}}
        for use in self.matrix["search_directions"][0]["operators"]:
            use["links"] = ["cast"]
        real = self.lead

        def lead(question):
            given = real(question)
            if question.kind == "observation":
                given["effects"]["cast"] = moods.get(self.scheme(question.subject), "calm")
            return given
        self.lead = lead

    def test_every_entry_says_the_same(self):
        """场景不同、神态相同，不报交齐，各处说的一样。"""
        self.agreed()
        done = self.begin()
        self.assertEqual((done["complete"], done["fulfilled"], [item["kind"] for item in done["lacking"]]), (True, False, ["between"]))
        for found in (self.now.query("r1"), self.now.resume("r1"), Desk(self.now, "r1", stand_in=True).state({})):
            self.assertEqual((found["fulfilled"], found["lacking"]), (False, done["lacking"]))

    def test_one_pair_that_changed_in_both_is_enough_and_named(self):
        """只把一份的神态换掉，就交齐，并写明是哪一对、各变成什么。"""
        self.agreed(street="active")
        done = self.begin()
        self.assertTrue(done["fulfilled"], done.get("lacking"))
        self.assertEqual(len(done["compared"][0]["pair"]), 2)
        self.assertEqual(Desk(self.now, "r1", stand_in=True).state({})["compared"], done["compared"])

    def test_a_short_list_says_who_is_missing_from_the_proof(self):
        """名额收紧，清单只剩一份：结论照旧按全部合格方案算，另写明作证的哪一份不在清单里。放宽就不写，图和方案都还在。"""
        self.agreed(street="active")
        done = self.begin()
        (one, two), full = done["compared"][0]["pair"], {item["id"] for item in done["list"]}
        self.assertEqual({one, two} & full, {one, two})
        self.assertFalse([line for line in done["notices"] if "不在这份清单里" in line])
        short = self.now.deliver("r1", policy={"total": 1})
        gone, = {one, two} - {item["id"] for item in short["list"]}
        self.assertEqual((short["fulfilled"], short["compared"], short.get("lacking")), (done["fulfilled"], done["compared"], done.get("lacking")))
        told = [line for line in short["notices"] if "不在这份清单里" in line]
        self.assertTrue(told and all(gone in line for line in told), short["notices"])
        self.assertEqual(self.now.deliver("r1")["notices"], done["notices"])

    def test_before_anything_is_made_it_is_not_called_agreed_to_nothing(self):
        self.agreed()
        self.studio()
        planned = self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True, dispatch=False)
        self.assertFalse(planned["fulfilled"])
        self.assertIn("between", [item["kind"] for item in planned["lacking"]])
        self.assertEqual(self.got(), 0)


class PinnedTest(unittest.TestCase):
    def test_what_the_program_pinned_is_not_what_the_user_named(self):
        """程序写成必保的那一项没有做成，约定作用却由别的方案交出来了：不算欠。用户点名的那一项没有做成，照样算欠。"""
        pin = RequiredTask("to_waist", "Vary")
        commission = replace(asked(()), required=(pin,), wanted=(Want("waist", "low"),), prepared=Prepared("x", (), pinned=(pin,)))
        state = works(甲=("shut", "little", "low"))
        found = types.SimpleNamespace(state=state, due=())
        account = {"complete": True, "due": [{"relation": "waist", "effect": "low", "text": "低", "count": 1, "have": ["甲"], "short": 0}]}
        plan = types.SimpleNamespace(unplanned=(), isolated=())
        self.assertTrue(review.fulfilled(commission, matrix(), plan, found, account)["fulfilled"])
        named = replace(commission, prepared=replace(commission.prepared, pinned=()))
        lack = review.fulfilled(named, matrix(), plan, found, account)
        self.assertEqual((lack["fulfilled"], [item["kind"] for item in lack["lacking"]]), (False, ["required"]))

    def test_old_records_read_the_same(self):
        """没有写新栏的旧委托，存下来的样子一字不变。"""
        old = dump(asked(()))
        self.assertNotIn("pinned", old["prepared"])
        self.assertNotIn("between", dump(Requirement("R1", "a", "b")))


if __name__ == "__main__":
    unittest.main()
