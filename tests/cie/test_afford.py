"""各行费用不同时，付得起的可行组合要排足。费用是离线模拟的数，只用来核算法。能排几行由用例逐一数出来，不取程序报的数。"""

import itertools
import sys
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cie  # noqa: E402
from support import direction, matrix, spec, vary  # noqa: E402


def space(*prices, states=20, name="cost"):
    """几个方向，各一项操作，变的是同一个变量。prices 是各方向一行的费用，写成数，或写明几样资源。"""
    dimensions = [{"id": "v", "type": "open", "states": [{"id": f"s{n}", "text": f"第 {n} 种"} for n in range(states)]}]
    ways = [direction(f"d{n}", vary(varies=["v"], cost=dict(price) if isinstance(price, dict) else {name: price}), relation=f"r{n}") for n, price in enumerate(prices)]
    return matrix(ways, relations=[{"id": f"r{n}", "dimensions": ["v"], "observe": "看整体"} for n in range(len(prices))], dimensions=dimensions)


def most(prices, budget, states=20, each=1, rows=10**6):
    """逐一列出各方向各排几行，守住预算的最多几行。each 是每个方向至少几行。"""
    return max((sum(count) for count in itertools.product(range(each, states + 1), repeat=len(prices))
                if sum(count) <= rows and sum(map(int.__mul__, count, prices)) <= budget), default=0)


class AffordTest(unittest.TestCase):
    def solve(self, given, count, resources, rule=None, **changes):
        goal = {"goal": {"count": count, "rule": rule, "quote": None}} if rule else {}
        return cie.plan(spec(given, opportunities=count, max_candidates=max(12, min(count, 16)), **goal, **changes), given, {}, {"calls": 999, "images": 999, **resources})

    def rows(self, found):
        tasks = {task.id: task for task in found.plan.tasks}
        return [tasks[row.task_id] for row in found.plan.rows]

    def assert_full(self, found, count, budget, prices, both=True):
        self.assertEqual(found.status, "OK", found.reasons)
        made = self.rows(found)
        self.assertEqual((len(made), len({task.id for task in made})), (count, count))
        self.assertLessEqual(sum(task.cost["cost"] for task in made), budget)
        self.assertEqual({task.direction for task in made}, {f"d{n}" for n in range(len(prices))} if both else {task.direction for task in made})
        return made

    def test_eighteen_are_found_whenever_they_can_be_paid(self):
        """20 种状态，两个方向，一行 1 或 2。25、26、27 都够 18 份：11 加 7、10 加 8、9 加 9。恰好、至少、准不准分开交都一样。"""
        for prices in ((1, 2), (2, 1)):
            for budget, rule, separate in itertools.product((25, 26, 27, 40), ("exact", "least"), (True, False)):
                with self.subTest(prices=prices, budget=budget, rule=rule, separate=separate):
                    self.assertGreaterEqual(most(prices, budget), 18)
                    made = self.assert_full(self.solve(space(*prices), 18, {"cost": budget}, rule, separate=separate), 18, budget, prices)
                    self.assertEqual(len({item.state for task in made for item in task.states}), 18, "18 个不同状态")

    def test_what_was_affordable_all_along_is_laid_out_as_before(self):
        """不缺资源的，换不换费用排法一样，仍是各方向一半。"""
        plain, priced = (self.solve(space(*prices), 18, {"cost": 99}, "exact") for prices in ((1, 1), (1, 2)))
        self.assertEqual([task.direction for task in self.rows(plain)], [task.direction for task in self.rows(priced)])
        self.assertEqual(Counter(task.direction for task in self.rows(priced)), {"d0": 9, "d1": 9})

    def test_really_short_is_told_as_short(self):
        """17 只够 17 份，全用便宜的也差 1 份。准许分开交的，先做能做的，两个方向都有。没有约定套数的同样至少排得下 12 行。"""
        self.assertEqual((most((1, 2), 17, each=0), most((1, 2), 17)), (17, 16))
        found = self.solve(space(1, 2), 18, {"cost": 17}, "exact")
        self.assertEqual((found.status, found.plan), ("GAP", None))
        self.assertIn("这次最多凑得出 17 套，差 1 套", found.reasons[0])
        part = self.solve(space(1, 2), 18, {"cost": 17}, "exact", separate=True)
        self.assert_full(part, 16, 17, (1, 2))
        self.assertIn("差 2 套", str(part.plan.unplanned))
        self.assert_full(self.solve(space(1, 2), 18, {"cost": 17}), 16, 17, (1, 2))

    def test_the_agreed_count_comes_before_one_of_each(self):
        """正好只付得起全用便宜的，就全用便宜的，不为了每个方向都有而报缺。"""
        self.assertEqual(most((1, 2), 18), 17)
        self.assert_full(self.solve(space(1, 2), 18, {"cost": 18}, "exact"), 18, 18, (1, 2), both=False)

    def test_a_small_batch_is_filled_too(self):
        """一批以内的同样排足。逐个预算和独立数出来的比：做得到的都做到，做不到的才报缺。"""
        for count in (6, 8, 12, 16):
            for budget in range(count - 1, 2 * count):
                with self.subTest(count=count, budget=budget):
                    found, able = self.solve(space(1, 2), count, {"cost": budget}, "exact"), most((1, 2), budget, each=0) >= count
                    self.assertEqual(found.status, "OK" if able else "GAP", found.reasons)
                    if able:
                        self.assert_full(found, count, budget, (1, 2), both=most((1, 2), budget) >= count)

    def test_other_prices_are_not_a_special_case(self):
        """换价钱、换方向数、换状态数，都和逐一列出的一样。"""
        for prices, states, count in (((1, 3), 20, 18), ((2, 5), 12, 18), ((1, 2, 4), 9, 20), ((3, 1, 2), 8, 21), ((2, 2, 5), 10, 24)):
            low = next(budget for budget in range(1, 200) if most(prices, budget, states, 0) >= count)
            for budget in (low - 1, low, low + 1, low + 4):
                with self.subTest(prices=prices, count=count, budget=budget):
                    found = self.solve(space(*prices, states=states), count, {"cost": budget}, "exact")
                    self.assertEqual(found.status, "GAP" if budget < low else "OK", found.reasons)

    def test_two_scarce_things_at_once(self):
        """一种省钱费时，一种省时费钱，两样都紧。独立数出来排得下的，就要排得下。"""
        prices, given = ({"cost": 1, "hours": 3}, {"cost": 3, "hours": 1}), None
        for money, hours in itertools.product((36, 38, 40), repeat=2):
            able = any(a + b >= 20 and a + 3 * b <= money and 3 * a + b <= hours for a in range(21) for b in range(21))
            with self.subTest(money=money, hours=hours):
                given = given or space(*prices)
                self.assertEqual(self.solve(given, 20, {"cost": money, "hours": hours}, "exact").status, "OK" if able else "GAP")

    def test_topping_up_uses_the_same_way(self):
        """接续补足套数也走同一处：做过的不再排，还差的 18 份 25 就够，17 报缺。"""
        given, done = space(1, 2), []
        first = self.solve(given, 2, {"cost": 9})
        done = [(f"b1/{row.opportunity}/s1", task) for row in first.plan.rows for task in first.plan.tasks if task.id == row.task_id]
        self.assertEqual(len(done), 2)
        for budget, status in ((25, "OK"), (17, "GAP")):
            with self.subTest(budget=budget):
                asked = spec(given, opportunities=18, round=2, goal={"count": 18, "rule": "exact", "quote": None})
                begun = cie.inherit(asked, given, given, done)
                self.assertEqual(begun.status, "OK", begun.reasons)
                state = cie.advance(None, {"start": {"plan": begun.plan, "matrix": given}}).state
                found = cie.plan(asked, given, state, {"calls": 999, "images": 999, "cost": budget}, explored=[task.id for _, task in done])
                self.assertEqual(found.status, status, found.reasons)
                if status == "OK":
                    made = [task for row in found.plan.rows for task in found.plan.tasks if task.id == row.task_id]
                    self.assertEqual((len({task.id for task in made} - {task.id for _, task in done}), {task.direction for task in made}), (18, {"d0", "d1"}))
                    self.assertLessEqual(sum(task.cost["cost"] for task in made), budget)

    def test_a_shortage_names_what_ran_out(self):
        """17 排不满：说的是哪样资源不够，不说做法都排上了。整程和接续一样。做法真的只有这些时，才说没有别的。"""
        given = space(1, 2)
        for rule in (None, "exact", "least"):
            found = self.solve(given, 18, {"cost": 17}, rule, **({"separate": True} if rule else {}))
            told = " ".join([*found.reasons, *(found.plan.unplanned if found.plan else ())])
            self.assertIn("cost 需要 18，可用 17", told)
            self.assertNotIn("都排上", told)
        first = self.solve(given, 2, {"cost": 9})
        done = [(f"b1/{row.opportunity}/s1", task) for row in first.plan.rows for task in first.plan.tasks if task.id == row.task_id]
        asked = spec(given, opportunities=18, round=2, goal={"count": 18, "rule": "exact", "quote": None})
        state = cie.advance(None, {"start": {"plan": cie.inherit(asked, given, given, done).plan, "matrix": given}}).state
        told = " ".join(cie.plan(asked, given, state, {"calls": 999, "images": 999, "cost": 17}, explored=[task.id for _, task in done]).reasons)
        self.assertIn("cost 需要 18，可用 17", told)
        self.assertNotIn("只剩", told)
        most = self.solve(given, 99, {"cost": 9999}, "exact")
        self.assertIn("可行的不同命题一共", " ".join(most.reasons))

    def test_filling_one_kind_takes_the_cheap_ones(self):
        """按作用补缺也一样：两个方向都做得出这一类，补 12 份，12 就够，11 报缺。"""
        given = space(1, 2)
        given["relations"].append({"id": "whole", "dimensions": ["v"], "observe": "看结果", "effects": [{"id": "light", "text": "显轻"}]})
        for way in given["search_directions"]:
            way["operators"][0]["fills"] = [{"relation": "whole", "effect": "light"}]
        wanted = [{"relation": "whole", "effect": "light", "count": 12}]
        first = self.solve(given, 2, {"cost": 9})
        done = [(f"b1/{row.opportunity}/s1", task) for row in first.plan.rows for task in first.plan.tasks if task.id == row.task_id]
        for budget, status in ((24, "OK"), (15, "OK"), (12, "OK"), (11, "GAP")):
            with self.subTest(budget=budget):
                asked = spec(given, opportunities=12, round=2, wanted=wanted, fill=[{"relation": "whole", "effect": "light"}] * 12)
                state = cie.advance(None, {"start": {"plan": cie.inherit(asked, given, given, done).plan, "matrix": given}}).state
                found = cie.plan(asked, given, state, {"calls": 999, "images": 999, "cost": budget}, explored=[task.id for _, task in done])
                self.assertEqual(found.status, status, found.reasons)
                if status == "OK":
                    made = [task for row in found.plan.rows for task in found.plan.tasks if task.id == row.task_id]
                    self.assertEqual(len({task.id for task in made} - {task.id for _, task in done}), 12)
                    self.assertLessEqual(sum(task.cost["cost"] for task in made), budget)

    def test_thousands_are_still_quick(self):
        import time
        given = space(1, 2, 3, states=450)
        begun = time.perf_counter()
        found = self.solve(given, 1000, {"cost": 1700, "calls": 9999}, "exact")
        self.assertEqual((found.status, len(found.plan.rows)), ("OK", 1000))
        self.assertLess(time.perf_counter() - begun, 20)


if __name__ == "__main__":
    unittest.main()
