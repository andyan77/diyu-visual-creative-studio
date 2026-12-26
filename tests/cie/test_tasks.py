"""C01～C03：矩阵归一、有界变量和任务备选。"""

import unittest

from support import direction, matrix, solve, spec, vary

from cie import plan


class MatrixTest(unittest.TestCase):
    def test_bad_matrix_is_refused_with_location(self):
        cases = {
            "搜索方向标识重复：a": matrix([direction("a", vary()), direction("a", vary())]),
            "引用了不存在的 d_x": matrix(
                [direction("a", vary())], relations=[{"id": "r_a", "dimensions": ["d_x"], "observe": "看"}]
            ),
            "没有允许的操作": matrix([direction("a")]),
            "Relax 必须写明 opens": matrix([direction("a", {"op": "Relax", "text": "t", "scope": "s"})]),
            "calls 由份数算出": matrix([direction("a", vary(cost={"calls": 1}))]),
        }
        for message, rules in cases.items():
            with self.subTest(message):
                result = plan(spec(rules), rules, {}, {"calls": 9})
                self.assertEqual(result.status, "INVALID_INPUT")
                self.assertIn(message, result.reasons[0])
                self.assertIsNone(result.plan)

    def test_unsupported_needs_are_refused(self):
        typed = matrix([direction("a", vary())], dimensions=[{"id": "d_r_a", "type": "hologram"}])
        cases = {
            "hologram": (typed, {}),
            "Dream": (matrix([direction("a", {"op": "Dream", "text": "t", "scope": "s"})]), {}),
            "taste": (matrix([direction("a", vary(parameters={"taste": ["浓"]}))]), {}),
            "开放发现": (matrix([direction("a", vary())]), {"discovery": 1}),
        }
        for message, (rules, changes) in cases.items():
            with self.subTest(message):
                result = plan(spec(rules, **changes), rules, {}, {"calls": 9})
                self.assertEqual(result.status, "UNSUPPORTED")
                self.assertIn(message, result.reasons[0])

    def test_plan_is_bound_to_the_matrix_version(self):
        rules, other = matrix([direction("a", vary())]), matrix([direction("a", vary("另一版"))])
        result = plan(spec(rules), other, {}, {"calls": 9})
        self.assertEqual(result.status, "INVALID_INPUT")
        self.assertIn("版本不一致", result.reasons[0])


class TaskTest(unittest.TestCase):
    def test_same_meaning_under_another_relation_name_adds_no_chance(self):
        """等义关系换个名字再列一个方向，只得到一个备选。"""
        directions = [direction("a", vary()), direction("b", vary())]
        relations = [
            {"id": "r_a", "dimensions": ["d"], "observe": "看"},
            {"id": "r_b", "dimensions": ["d"], "observe": "看", "same_as": "r_a"},
        ]
        rules = matrix(directions, relations=relations, dimensions=[{"id": "d", "type": "open"}])
        result = plan(spec(rules), rules, {}, {"calls": 9})
        self.assertEqual(len(result.plan.tasks), 1)
        self.assertEqual(len(result.plan.rows), 1)
        self.assertIn("已归并", result.plan.excluded[0].reason)

    def test_candidates_are_bounded_and_every_direction_gets_in(self):
        many = {"radicality": [f"程度{i}" for i in range(9)], "viewpoint": [f"视角{i}" for i in range(9)]}
        result = solve([direction("a", vary(parameters=many)), direction("b", vary())], {}, max_candidates=5)
        self.assertEqual(len(result.plan.tasks), 5)
        self.assertEqual(result.plan.truncated, 81 + 1 - 5)
        self.assertEqual({task.direction for task in result.plan.tasks}, {"a", "b"})
