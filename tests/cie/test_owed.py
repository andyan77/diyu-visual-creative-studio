"""还缺几份只有一种数法：各要单独一份的，一份方案不同时抵两份；委托准许兼证的，同一份可以一起作证。怎样补看哪一种补法真能多交一份。"""

import itertools
import unittest

from test_feedback import KEPT, ONE, TWO, Board, linked

from cie import state as counting
from cie.state import owing
from contracts.search import Want

BOTH = [{"relation": "ra", "effect": "e2"}, {"relation": "rb", "effect": "e2"}]


def board(first, second, wanted=BOTH):
    """甲、乙各自在 ra、rb 上做到了哪一类。"""
    works = {name: {"task": task, "effects": dict(zip(("ra", "rb"), made))} for name, task, made in (("甲", ONE, first), ("乙", TWO, second))}
    return Board(works, linked(), wanted=wanted)


def most(state, wanted):
    """独立列出：每份方案至多抵一项，逐种分法试，最多抵得上几项。"""
    slots = [(want.relation, want.effect) for want in wanted for _ in range(want.count)]
    works = [{key: trait.effect for key, trait in state.features[name].traits.items()} for name, verdict in state.verdicts.items() if verdict.verdict == "qualified"]
    works += [{}] * len(slots)
    return max(sum(work.get(relation) == effect for work, (relation, effect) in zip(taken, slots)) for taken in itertools.permutations(works, len(slots)))


def listed(state, wanted):
    """独立列出：每个空位填哪一份或空着，逐种试。同一类的两个空位不能是同一份；各要单独一份的，彼此也不能是同一份。"""
    slots = [(number, want) for number, want in enumerate(wanted) for _ in range(want.count)]
    works = {name: {key: trait.effect for key, trait in state.features[name].traits.items()} for name, verdict in state.verdicts.items() if verdict.verdict == "qualified"}

    def right(way):
        filled = [(slot, name) for slot, name in zip(slots, way) if name]
        return all(works[name].get(want.relation) == want.effect for (_, want), name in filled) and not any(
            one[1] == two[1] and (one[0][0] == two[0][0] or not (one[0][1].shared or two[0][1].shared)) for one, two in itertools.combinations(filled, 2))
    return max(sum(map(bool, way)) for way in itertools.product((None, *works), repeat=len(slots)) if right(way))


class OwedTest(unittest.TestCase):
    def test_one_scheme_does_not_pay_twice(self):
        """甲两样都行、乙都不行：缺 1 份，查询和改派说的一样，换需求次序不变。"""
        for wanted in (BOTH, BOTH[::-1]):
            found = board(("e2", "e2"), ("e1", "e1"), wanted)
            told = found.follow()
            self.assertEqual(sum(item.short for item in told.due), 1)
            self.assertNotIn("需要的作用都已有合格选择", " ".join(found.weigh()[0].reasons))

    def test_either_way_of_filling_works(self):
        """再有一份只做到其中任何一样，就都交齐了。"""
        for second in (("e2", "e1"), ("e1", "e2")):
            found = board(("e2", "e2"), second)
            self.assertEqual(sum(item.short for item in found.follow().due), 0)
            self.assertIn("需要的作用都已有合格选择", found.weigh()[0].reasons)

    def test_what_may_fill_is_judged_by_what_can_be_handed_over(self):
        """甲两样都行时，补哪一样都能多交一份，不只是这次分配空着的那一样。"""
        for wanted in (BOTH, BOTH[::-1]):
            found = board(("e2", "e2"), ("e1", "e1"), wanted)
            self.assertEqual({(want.relation, want.effect) for want in counting.fillable(found.follow().state, found.plan.wanted)}, {("ra", "e2"), ("rb", "e2")})

    def test_every_small_case_agrees_with_listing_all(self):
        for first, second in itertools.product(itertools.product(("e1", "e2"), repeat=2), repeat=2):
            for counts in ((1, 1), (2, 1), (1, 2)):
                wanted = [{**item, "count": count} for item, count in zip(BOTH, counts)]
                found = board(first, second, wanted)
                state, asked = found.follow().state, found.plan.wanted
                with self.subTest(first=first, second=second, counts=counts):
                    self.assertEqual(sum(counts) - sum(item.short for item in owing(state, asked)), most(state, asked))
                    fresh = {(want.relation, want.effect) for want in counting.fillable(state, asked)}
                    for want in asked:
                        # 假设再来一份只做到这一样的，独立再数一遍。
                        more = sorted([*(want for want in asked)], key=lambda item: item != want)
                        gain = most(self.plus(state, want), more) > most(state, more)
                        self.assertEqual((want.relation, want.effect) in fresh, gain)

    def test_one_scheme_may_prove_both_when_the_commission_allows(self):
        """只改一处：两项都写明可以兼证。甲两样都行，就交齐了；只有一项写明的，也够。换次序不变，两处入口说的一样。"""
        for marks, short in (((True, True), 0), ((True, None), 0), ((None, True), 0), ((None, None), 1), ((False, False), 1)):
            for order in (1, -1):
                wanted = [{**item, "shared": mark} for item, mark in zip(BOTH, marks)][::order]
                with self.subTest(marks=marks, order=order):
                    found = board(("e2", "e2"), ("e1", "e1"), wanted)
                    self.assertEqual(sum(item.short for item in found.follow().due), short)
                    self.assertEqual("需要的作用都已有合格选择" in found.weigh()[0].reasons, not short)

    def test_two_of_one_kind_are_still_two_schemes(self):
        """可以兼证，说的是和别的作用。同一类要两个的，还是要两份。"""
        wanted = [{**BOTH[0], "count": 2, "shared": True}, {**BOTH[1], "shared": True}]
        self.assertEqual(sum(item.short for item in board(("e2", "e2"), ("e1", "e1"), wanted).follow().due), 1)
        self.assertEqual(sum(item.short for item in board(("e2", "e2"), ("e2", "e1"), wanted).follow().due), 0)

    def test_every_small_mixed_case_agrees_with_listing_all(self):
        """可以兼证的和各要一份的混在一起，也与逐种分法列出的一样。"""
        for first, second in itertools.product(itertools.product(("e1", "e2"), repeat=2), repeat=2):
            for counts, marks in itertools.product(((1, 1), (2, 1), (1, 2)), itertools.product((True, None), repeat=2)):
                wanted = [{**item, "count": count, "shared": mark} for item, count, mark in zip(BOTH, counts, marks)]
                found = board(first, second, wanted)
                state, asked = found.follow().state, found.plan.wanted
                with self.subTest(first=first, second=second, counts=counts, marks=marks):
                    self.assertEqual(sum(counts) - sum(item.short for item in owing(state, asked)), listed(state, asked))
                    fresh = {(want.relation, want.effect) for want in counting.fillable(state, asked)}
                    self.assertEqual(fresh, {(want.relation, want.effect) for want in asked if listed(self.plus(state, want), asked) > listed(state, asked)})

    @staticmethod
    def plus(state, want: Want):
        """状态里多一份只做到 want 的方案，只供上面独立数数用。"""
        class Trait:
            effect = want.effect

        class Made:
            traits = {want.relation: Trait}

        class Good:
            verdict = "qualified"

        class More:
            features, verdicts = {**state.features, "假设": Made}, {**state.verdicts, "假设": Good}
        return More


if __name__ == "__main__":
    unittest.main()
