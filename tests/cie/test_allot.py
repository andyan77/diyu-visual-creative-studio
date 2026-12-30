"""谁抵哪一项、几份算不同，只有一种数法。对照的数法逐种列出，不照实现写。规模大的用已知的解核。"""

import itertools
import random
import time
import unittest

from cie import Need, allot, largest, together
from cie.allot import _improved


def pairs(*found):
    """哪几对不能算两份，双向写。"""
    bars = {}
    for a, b in found:
        bars.setdefault(a, set()).add(b)
        bars.setdefault(b, set()).add(a)
    return bars


def fair(group, bars) -> bool:
    return all(b not in bars.get(a, ()) for a, b in itertools.combinations(group, 2))


def most(names, bars, must=()) -> int:
    return max((size for size in range(len(names) + 1) for group in itertools.combinations(names, size) if fair(group, bars) and set(must) <= set(group)), default=0)


def listed(needs, bars) -> int:
    """逐种列出每一份归谁：空着、给兼证的几项，或单独抵一项。每一项再从归它的里面取最多几份能一起算的。"""
    names = sorted({name for need in needs for name in need.options})
    ways = [[None, "兼证", *(at for at, need in enumerate(needs) if not need.shared and name in need.options)] for name in names]
    return max(sum(
        min(need.count, most([name for name, use in zip(names, way) if name in need.options and use == ("兼证" if need.shared else at)], bars))
        for at, need in enumerate(needs)) for way in itertools.product(*ways))


class AllotTest(unittest.TestCase):
    def right(self, needs, given, bars=()):
        """照给出的分法代回去：都做得到，不超数，同一项里都能算两份，要独占的没有再抵别的。"""
        for need, mine in zip(needs, given):
            self.assertTrue(len(mine) == len(set(mine)) <= need.count and set(mine) <= set(need.options) and fair(mine, dict(bars)))
        for (one, mine), (two, theirs) in itertools.combinations(zip(needs, given), 2):
            self.assertTrue(one.shared and two.shared or not {*mine} & {*theirs}, "要独占的那一份又抵了别的")

    def cases(self, count):
        pick = random.Random(20261229)
        for _ in range(count):
            names = "甲乙丙丁戊"[:pick.randint(1, 5)]
            loose = pick.choice((0, .3, .6))
            bars = pairs(*(pair for pair in itertools.combinations(names, 2) if pick.random() < loose))
            yield pick, names, bars, [Need(pick.randint(1, 3), [name for name in names if pick.random() < .6], pick.random() < .5) for _ in range(pick.randint(1, 3))]

    def test_every_small_case_agrees_with_listing_all(self):
        for _, names, bars, needs in self.cases(500):
            with self.subTest(needs=needs, bars=bars):
                for order in (needs, needs[::-1]):
                    found = allot(order, bars)
                    self.right(order, found.given, bars)
                    self.assertEqual((found.total, found.most), (listed(needs, bars),) * 2)
                rough = _improved(needs, list(dict.fromkeys(name for need in needs for name in need.options)), bars)
                self.right(needs, rough.given, bars)
                self.assertTrue(rough.total <= listed(needs, bars) <= rough.most, "不逐一列举的，下界和上界都要站得住")

    def test_one_group_that_proves_everything_agrees_with_listing_all(self):
        for pick, names, bars, needs in self.cases(400):
            must, least = pick.sample(names, pick.randint(0, 1)), pick.randint(0, 3)
            groups = [group for size in range(len(names) + 1) for group in itertools.combinations(names, size) if size >= least and set(must) <= set(group) and fair(group, bars)]
            able = any(listed([need._replace(options=[name for name in need.options if name in group]) for need in needs], {}) == sum(need.count for need in needs) for group in groups)
            with self.subTest(needs=needs, bars=bars, must=must, least=least):
                found = together(names, needs, bars, must, least)
                self.assertEqual((found.members is not None, found.sure), (able, True))
                if able:
                    self.right(needs, found.given, bars)
                    self.assertTrue(fair(found.members, bars) and {*must} <= {*found.members} and len(found.members) >= least)
                    self.assertTrue({name for mine in found.given for name in mine} <= {*found.members})

    def test_being_alike_does_not_pass_along(self):
        """四件：AB、BC 可以互换，D 与其余都不同。只改 AC 为不同、说不清、可以互换，最多各是 3、2 到 3、2 份。换名、换序不变。B 排首位也要找得出三件。"""
        for names in ("ABCD", "DCBA", "BADC", "BCAD"):
            sure = pairs("AB", "BC")
            self.assertEqual((sorted(largest(names, sure).members), largest(names, sure).most), (["A", "C", "D"], 3))
            self.assertEqual((len(largest(names, pairs("AB", "BC", "AC")).members), largest(names, pairs("AB", "BC", "AC")).most), (2, 2))
            self.assertEqual(sorted(largest(names, pairs("AB", "BC", "BD")).members), ["A", "C", "D"], "B 与其余三件都可以互换")

    def test_keeping_one_in_the_batch_costs_what_it_blocks(self):
        """要求 B 必须占这次交付的一份：最多 B、D 两份，要三份就做不到。只是留着 B 的旧成果，不占名额，A、C、D 三份照交。"""
        bars, three = pairs("AB", "BC"), [Need(3, [*"ABCD"])]
        self.assertEqual(sorted(largest("ABCD", bars, "B").members), ["B", "D"])
        self.assertEqual(together("ABCD", three, bars, "B"), (None, None, True))
        self.assertEqual(together("ABCD", three, bars).members, ["A", "C", "D"])
        self.assertEqual(largest("ABCD", bars, "AB"), ([], 0), "两份必须在内的自己就冲突")

    def test_taking_one_away_leaves_what_can_still_be_proved(self):
        """只从可见或实交里拿掉 C：原来的一批仍是 3，少了 C 的是 2。"""
        bars = pairs("AB", "BC")
        self.assertEqual([largest(names, bars).most for names in ("ABCD", "ABD")], [3, 2])

    def test_large_batches_are_counted_in_full(self):
        """850、1,000、1,350、2,000 份都做到同一类、两两不同：要几份就列得出几份，少一份就缺一份。
        另一种：前面各项能取同号或下一号，末项只取首号，唯一的解是全部顺移。换次序也要找到，不崩溃、不截短。"""
        for count in (850, 1000, 1350, 2000):
            with self.subTest(count=count):
                began = time.perf_counter()
                self.assertEqual([allot([Need(count, list(range(have)))]).total for have in (count, count - 1)], [count, count - 1])
                self.assertEqual(allot([Need(count, list(range(count - 1)))]).most, count - 1)
                chain = [*(Need(1, [at, at + 1]) for at in range(count - 1)), Need(1, [0])]
                for needs in (chain, chain[::-1], random.Random(count).sample(chain, count)):
                    found = allot(needs)
                    self.right(needs, [mine for mine in found.given][:40])
                    named = [name for mine in found.given for name in mine]
                    self.assertEqual((len(named), len({*named})), (count, count))
                bars = pairs(*((at, at + 1) for at in range(0, count, 2)))
                self.assertEqual((len(largest(range(count), bars).members), largest(range(count), bars).most), (count // 2,) * 2)
                self.assertEqual(len(together(range(count), [Need(count, list(range(count)))], {}, least=count).members), count)
                self.assertLess(time.perf_counter() - began, 20)

    def test_large_mixed_batches_give_a_way_that_holds(self):
        """独占的一条长链，加两项可以兼证的大份额。给出的分法代得回去，已知交得齐的不报缺。少几份的，报出的缺口不超过真正缺的。"""
        for count in (850, 2000):
            pool = list(range(count, 2 * count))
            needs = [*(Need(1, [at, at + 1]) for at in range(count - 1)), Need(1, [0]), Need(count // 2, pool[:count // 2], True), Need(count // 4, pool, True)]
            found = allot(needs)
            self.assertEqual((found.total, found.most), (sum(need.count for need in needs),) * 2)
            self.right(needs[-3:], found.given[-3:])
            short = [*needs[:-2], needs[-2]._replace(options=pool[:count // 2 - 3]), needs[-1]]
            self.assertEqual((allot(short).total, allot(short).most), (sum(need.count for need in needs) - 3,) * 2)


if __name__ == "__main__":
    unittest.main()
