"""手上几份里真要做的是哪几份，CIE 独用。预期由另写的穷举给出，不用产品自己的分法。"""

import copy
import itertools
import random
import time
import unittest

from support import spec
from test_extending import RULES, ExtendingTest, aim

import cie
from contracts.review import Feature, SearchState, Trait, Verdict
from contracts.search import Aim, Want

KINDS = [Aim("r", f"e{n}") for n in range(3)]


def most(options):
    """每一项各配一个不同的，最多配得上几项。"""
    def go(at, used):
        if at == len(options):
            return 0
        return max([go(at + 1, used), *(1 + go(at + 1, used | {name}) for name in options[at] if name not in used)])
    return go(0, frozenset())


def filled(chosen, short, wanted, theirs, done):
    """这几份都做成以后，套数、约定作用、必试各补上几样。"""
    aims = list(enumerate([*theirs, *(item.aim for item in chosen if item.aim)]))
    seats = [want for want in wanted for _ in range(want.count)]
    tasks = {**{item.task: item.serves for item in chosen}, **dict(done)}
    return (min(short or 0, sum(item.counts for item in chosen)), most([[at for at, has in aims if has == Aim(want.relation, want.effect)] for want in seats]),
            most([[task for task, serves in tasks.items() if must in serves] for must in range(3)]))


class WorthTest(unittest.TestCase):
    def case(self, dice):
        wanted = tuple(Want(item.relation, item.effect, dice.randint(1, 2), None) for item in dice.sample(KINDS, dice.randint(0, 3)))
        serves = {f"t{n}": frozenset(must for must in range(3) if dice.random() < .35) for n in range(6)}
        offers = [cie.Offer(task, dice.random() < .8, dice.choice([None, None, *(Aim(want.relation, want.effect) for want in wanted)]), serves[task], dice.random() < .15)
                  for task in dice.choices([*serves], k=dice.randint(1, 7))]
        theirs = [Aim(want.relation, want.effect) for want in wanted if dice.random() < .3]
        return wanted, sorted(offers, key=lambda item: not item.fixed), dice.choice([None, 0, 1, 2, 3, 5]), theirs, [(task, serves[task]) for task in serves if dice.random() < .15]

    def test_what_is_left_always_fills_as_much(self):
        """三种要求混在一起：留下的补得和全做一样多，已经花出去的不去掉，去掉其中任何一份都会少补一样。"""
        dice = random.Random(7)
        for at in range(1500):
            wanted, offers, short, theirs, done = self.case(dice)
            kept = cie.worth(SearchState({}, {}, {}, wanted=wanted), offers, short, theirs, done)
            mine, full = [item for item, stays in zip(offers, kept) if stays], filled(offers, short, wanted, theirs, done)
            with self.subTest(at, offers=offers, short=short):
                self.assertEqual(filled(mine, short, wanted, theirs, done), full)
                self.assertTrue(all(stays for item, stays in zip(offers, kept) if item.fixed))
                for n, item in enumerate(mine):
                    self.assertTrue(item.fixed or filled(mine[:n] + mine[n + 1:], short, wanted, theirs, done) != full)

    def test_one_that_does_both_is_chosen_wherever_it_stands(self):
        """还差一套，必试也没有做：只做必试的那一份，排在前面还是后面都一样。"""
        plain, must = cie.Offer("a", True), cie.Offer("b", True, serves=frozenset({0}))
        for offers in itertools.permutations([plain, must, plain._replace(task="c")]):
            self.assertEqual([item.task for item, stays in zip(offers, cie.worth(SearchState({}, {}, {}), offers, 1)) if stays], ["b"])

    def test_what_is_already_there_is_not_made(self):
        """已经有合格的做到这一类，就不再做，哪怕手上只剩这一份。要两个的，两份可以互换只算一个，还要做。别处先占着的一份能抵几类，也只抵一类。"""
        offer, other = (cie.Offer(task, aim=kind) for task, kind in (("a", KINDS[0]), ("b", KINDS[1])))

        def state(*counts, have=0):
            names = [f"c{n}" for n in range(have)]
            return SearchState({}, {}, {}, {name: Feature(name, "t", "full", {"r": Trait("e0", "confirmed")}, "主责", True, "看过") for name in names},
                               {name: Verdict(name, "qualified", "主责", True, "合格", "p") for name in names}, wanted=tuple(Want("r", f"e{n}", count, None) for n, count in enumerate(counts)))
        self.assertEqual(cie.worth(state(1), [offer]), [True])
        self.assertEqual(cie.worth(state(1, have=1), [offer]), [False])
        self.assertEqual(cie.worth(state(2, have=2), [offer]), [False])
        self.assertEqual(cie.worth(state(2, have=2), [offer], bars={"c0": {"c1"}, "c1": {"c0"}}), [True])
        both = frozenset({("r", "e0"), ("r", "e1")})
        self.assertEqual(sum(cie.worth(state(1, 1), [offer, other], theirs=[both])), 1)
        self.assertEqual(cie.worth(state(1, 1), [offer, other], theirs=[both, both]), [False, False])

    def test_two_overlapping_musts_take_two_tasks(self):
        """一项任务两项必试都配得上，另一项只配得上一项：两项都做。"""
        offers = [cie.Offer("both", True, serves=frozenset({0, 1})), cie.Offer("one", True, serves=frozenset({1}))]
        self.assertEqual(cie.worth(SearchState({}, {}, {}), offers, 0), [True, True])
        self.assertEqual(cie.worth(SearchState({}, {}, {}), offers, 0, done=[("one", frozenset({1}))]), [True, False])

    def test_mixed_needs_at_scale_stay_quick(self):
        """48 项任务、每项两份，套数、作用、必试都有。原来逐对全算要几秒。界限放得很宽，只拦数量级的退化。"""
        wanted = tuple(Want("r", f"e{n}", 1, None) for n in range(24))
        offers = [cie.Offer(f"t{n}", True, Aim("r", f"e{n}") if n < 24 else None, frozenset({n - 24}) if n >= 24 else frozenset()) for _ in range(2) for n in range(48)]
        began = time.perf_counter()
        kept = cie.worth(SearchState({}, {}, {}, wanted=wanted), offers, 48)
        self.assertEqual(sum(kept), 48)
        self.assertLess(time.perf_counter() - began, 1)


class DoneTest(ExtendingTest):
    """做过的任务怎样交给规划：只独用 CIE 的调用方也不会不知不觉重做一遍。"""

    def setUp(self):
        super().setUp()
        self.rules = copy.deepcopy(RULES)
        way = self.rules["search_directions"][0]
        use = next(item for item in way["operators"] if item["op"] == "Reframe")
        way["operators"] = [*way["operators"][:2], *({**use, "text": "换角度", "fills": aim("stage"), "scope": place} for place in ("东侧", "西侧"))]

    def ask(self, **given):
        old = {"tried": [given.pop("tried")]} if "tried" in given else {}
        wanted = spec(self.rules, **{**self.asked, "round": 2, "fill": aim("stage"), "opportunities": 1, **old})
        return cie.plan(wanted, self.rules, self.state(wanted, self.rules), {"calls": 9, "images": 9}, (), (), None, **given)

    def place(self, result):
        return next(task for task in result.plan.tasks if task.id == result.plan.rows[0].task_id)

    def test_the_old_field_is_refused_not_ignored(self):
        """旧字段里做过的和只是排着的混在一起。写了它、又没有给 explored，明说不能用，不当成没有历史。给了 explored 的照旧能读。"""
        east = self.place(self.ask(explored=[]))
        refused = self.ask(tried=east.id)
        self.assertEqual(refused.status, "INVALID_INPUT")
        self.assertIn("explored", str(refused.reasons))
        self.assertEqual(self.place(self.ask(tried=east.id, explored=[])).id, east.id)
        self.assertNotEqual(self.place(self.ask(explored=[east.id])).id, east.id)

    def test_what_was_brought_counts_as_done(self):
        """带来的成果里已经有东侧，调用方漏写了 explored：照样换成西侧。"""
        east = self.place(self.ask(explored=[]))
        self.done = [*self.done, ("b1/o9/s1", east)]
        self.assertNotEqual(self.place(self.ask()).id, east.id)


def load_tests(loader, tests, pattern):
    # 不把借来的父类里的用例再跑一遍。
    return unittest.TestSuite([loader.loadTestsFromTestCase(WorthTest), *(DoneTest(name) for name in loader.getTestCaseNames(DoneTest) if name in vars(DoneTest))])


if __name__ == "__main__":
    unittest.main()
