"""C04：四选三、多资源取舍、缺口与判断。"""

import unittest
from collections import Counter

from support import chosen, direction, four, permutations, solve, split_boundary, vary

from cie import plan
from cie.planning import choose

A, B, C = ("boundary_position", "Vary"), ("sleeve_contrast", "Vary"), ("hem_layers", "Vary")
A_OPEN = ("boundary_position", "Relax")
FULL = {"calls": 3, "fee": 3}


class FourPickThreeTest(unittest.TestCase):
    def test_every_input_order_keeps_the_breakthrough(self):
        spec, rules, judgments = four()
        result = plan(spec, rules, {}, FULL, judgments)
        self.assertEqual(chosen(result), {A_OPEN, B, C})
        tasks = result.plan.tasks
        self.assertEqual(len(tasks), 4)
        for order in permutations(tasks):
            rows, dropped = choose(order, spec, FULL, result.plan.direction_order)
            self.assertEqual({(t.direction, t.operator) for t in rows}, {A_OPEN, B, C})
            self.assertEqual(len(dropped), 1)

    def test_matrix_order_does_not_change_the_plan(self):
        plans = set()
        for order in permutations(range(3)):
            for flip in (1, -1):
                def shuffle(rules):
                    rules["search_directions"] = [rules["search_directions"][i] for i in order]
                    for item in rules["search_directions"]:
                        item["operators"] = item["operators"][::flip]
                spec, rules, judgments = four(shuffle)
                result = plan(spec, rules, {}, FULL, judgments)
                plans.add((result.plan.rows, result.plan.unselected))
        self.assertEqual(len(plans), 1)

    def test_loser_is_explained(self):
        spec, rules, judgments = four()
        (loser,) = plan(spec, rules, {}, FULL, judgments).plan.unselected
        self.assertEqual(loser.reason, "含此行的组合最多覆盖 2 个方向，入选组合覆盖 3 个方向")

    def test_ten_equivalent_columns_change_nothing(self):
        spec, rules, judgments = four()
        base = plan(spec, rules, {}, FULL, judgments).plan
        spec, rules, judgments = four(split_boundary)
        split = plan(spec, rules, {}, FULL, judgments).plan
        self.assertEqual(split.tasks, base.tasks)
        self.assertEqual(split.rows, base.rows)
        self.assertEqual(split.unselected, base.unselected)

    def test_unavailable_resource_falls_back_and_says_so(self):
        def costly(rules):
            rules["search_directions"][0]["operators"][1]["cost"]["reference_access"] = 1
        spec, rules, judgments = four(costly)
        result = plan(spec, rules, {}, FULL, judgments)
        self.assertEqual(chosen(result), {A, B, C})
        (limit,) = result.plan.unresolved_limits
        self.assertEqual(limit.limit, "emphasize_waist")
        self.assertIn("reference_access 需要 1，可用 0", limit.reason)

    def test_same_question_same_material_has_one_identity(self):
        spec, rules, _ = four()
        first = plan(spec, rules, {}, FULL)
        self.assertEqual((first.status, first.plan), ("NEEDS", None))
        self.assertEqual(first, plan(spec, rules, {}, FULL))

        def reworded(rules):
            rules["shared_defaults"][0]["text"] = "腰线必须清晰"
        spec, rules, _ = four(reworded)
        self.assertNotEqual(plan(spec, rules, {}, FULL).needs[0].id, first.needs[0].id)

    def test_unknown_or_rejected_limit_keeps_the_boundary(self):
        spec, rules, judgments = four()
        for answer, word in (("unknown", "未知"), ("rejected", "不构成限制")):
            with self.subTest(answer):
                result = plan(spec, rules, {}, FULL, [{**judgments[0], "answer": answer}])
                self.assertEqual(chosen(result), {A, B, C})
                self.assertIn(word, result.plan.excluded[0].reason)

    def test_only_the_lead_can_confirm(self):
        spec, rules, judgments = four()
        result = plan(spec, rules, {}, FULL, [{**judgments[0], "by": "模型"}])
        self.assertEqual(result.status, "INVALID_INPUT")

    def test_fixed_or_grounded_default_is_never_opened(self):
        spec, rules, judgments = four()
        fixed = plan(
            type(spec)(**{**vars(spec), "fixed": (type(spec.fixed[0])("waist", "必须突出腰线", ("emphasize_waist",)),)}),
            rules, {}, FULL, judgments,
        )
        self.assertEqual(chosen(fixed), {A, B, C})
        self.assertIn("用户固定的要求", fixed.plan.excluded[0].reason)
        for source in ("commission", "fact", "professional", "unknown"):
            def sourced(rules):
                rules["shared_defaults"][0]["source"] = source
            spec, rules, _ = four(sourced)
            with self.subTest(source):
                result = plan(spec, rules, {}, FULL)
                self.assertEqual((result.status, chosen(result)), ("OK", {A, B, C}))
                self.assertIn("保留原边界", result.plan.excluded[0].reason)


class ResourceTest(unittest.TestCase):
    """架构第 4.2.1 节的可复算案例。"""

    def test_linkage_enters_only_when_it_costs_no_direction(self):
        link = {"op": "Recombine", "text": "甲联动", "scope": "整身", "links": ["r_b"], "cost": {"fee": 2}}
        directions = [direction("a", vary(cost={"fee": 1}), link), direction("b", vary(cost={"fee": 1}))]
        self.assertEqual(chosen(solve(directions, {"fee": 2})), {("a", "Vary"), ("b", "Vary")})
        self.assertEqual(chosen(solve(directions, {"fee": 3})), {("a", "Recombine"), ("b", "Vary")})

    def test_each_resource_is_its_own_limit(self):
        link = {"op": "Recombine", "text": "甲联动", "scope": "整身", "links": ["r_b"], "cost": {"fee": 1, "people": 2}}
        single = {"fee": 2, "people": 1}
        directions = [direction("a", vary(cost=single), link), direction("b", vary(cost=single))]
        for order in permutations(directions):
            self.assertEqual(chosen(solve(order, {"fee": 4, "people": 2})), {("a", "Vary"), ("b", "Vary")})
            self.assertEqual(chosen(solve(order, {"fee": 4, "people": 3})), {("a", "Recombine"), ("b", "Vary")})

    def tally(self, costs, resources):
        """按全部方向次序各规划一次，统计入选组合。"""
        result = solve([direction(name, vary(cost=cost)) for name, cost in costs.items()], resources)
        counted = Counter()
        for order in permutations(costs):
            rows, _ = choose(result.plan.tasks, SPEC, {"calls": 99, **resources}, order)
            counted["".join(sorted(task.direction for task in rows))] += 1
        return counted

    def test_equal_directions_share_the_chance(self):
        costs = {"a": {"fee": 1}, "b": {"fee": 1}, "c": {"fee": 2}}
        self.assertEqual(self.tally(costs, {"fee": 3}), {"ab": 2, "ac": 2, "bc": 2})
        self.assertEqual(self.tally(costs, {"fee": 2}), {"ab": 6})

    def test_whole_combinations_are_compared(self):
        costs = {
            "a": {"fee": 1, "people": 2, "tool": 2}, "b": {"fee": 1, "people": 2, "tool": 2},
            "c": {"fee": 2, "people": 3, "tool": 1}, "d": {"fee": 2, "people": 1, "tool": 3},
        }
        self.assertEqual(self.tally(costs, {"fee": 4, "people": 4, "tool": 4}), {"ab": 12, "cd": 12})

    def test_priority_comes_before_equal_ranking(self):
        directions = [direction("a", vary(), priority=2), direction("b", vary(), priority=1), direction("c", vary(), priority=2)]
        for seed in range(6):
            result = solve(directions, {}, opportunities=1, seed=seed)
            self.assertEqual(chosen(result), {("b", "Vary")})

    def test_higher_limit_beats_more_limits(self):
        """一个高优先级限制与两个低优先级限制只能取其一时，先保高优先级。未分级时取数量多的。"""
        def option(name, limit, cost):
            return direction(name, {"op": "Relax", "text": name, "scope": "整身", "opens": limit, "cost": {"fee": cost}})
        directions = [option("a", "high", 2), option("b", "low1", 1), option("c", "low2", 1)]
        for ranks, winner in (((1, 2, 2), {"a"}), ((1, 1, 1), {"b", "c"})):
            defaults = [
                {"id": limit, "text": limit, "source": "template", "directions": [name], "priority": rank}
                for (limit, name), rank in zip((("high", "a"), ("low1", "b"), ("low2", "c")), ranks)
            ]
            asked = solve(directions, {"fee": 2}, defaults=defaults).needs
            answers = [{"question_id": q.id, "answer": "confirmed", "by": "主责", "basis": "已核"} for q in asked]
            result = solve(directions, {"fee": 2}, answers, defaults)
            self.assertEqual({name for name, _ in chosen(result)}, winner)

    def test_more_mechanisms_win_only_when_all_are_declared(self):
        def options(last):
            return [direction(n, vary(mechanism=m) if m else vary()) for n, m in (("a", "覆盖"), ("b", "覆盖"), ("c", last))]
        for seed in range(6):
            self.assertIn(("c", "Vary"), chosen(solve(options("节奏"), {}, seed=seed)))
        picks = {frozenset(chosen(solve(options(None), {}, seed=seed))) for seed in range(20)}
        self.assertGreater(len(picks), 1)

    def test_r2_outputs_default_to_opportunities(self):
        """R2 的份数部分：两行共 3 份，未另行给出上限时报缺口，明确 3 份后可行。"""
        directions = [direction("a", vary()), direction("b", vary(outputs=2))]
        required = [{"direction": "a"}, {"direction": "b"}]
        gap = solve(directions, {}, required=required)
        self.assertEqual((gap.status, gap.reasons), ("GAP", ("方案份数至少需要 3，可用 2",)))
        self.assertEqual(len(solve(directions, {}, required=required, max_outputs=3).plan.rows), 2)

    def test_required_rows_beat_wider_coverage(self):
        directions = [direction("a", vary(), {"op": "Invert", "text": "反转", "scope": "整身"}), direction("b", vary())]
        required = [{"direction": "a", "operator": "Vary"}, {"direction": "a", "operator": "Invert"}]
        self.assertEqual(chosen(solve(directions, {}, required=required)), {("a", "Vary"), ("a", "Invert")})
        twice = solve(directions[1:], {}, required=[{"direction": "b"}, {"direction": "b"}])
        self.assertEqual(twice.status, "GAP")


SPEC = four()[0]
SPEC = type(SPEC)(**{**vars(SPEC), "opportunities": 2, "max_outputs": 2})


if __name__ == "__main__":
    unittest.main()
