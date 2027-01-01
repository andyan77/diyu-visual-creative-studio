"""备选放不下时，同一级里互补的机制不被截掉。更要紧的目标仍在前面，缺分类的不拿来比。"""

import unittest

from support import chosen, direction, solve, vary

NAMES = "abcdefghijklm"
OTHER = NAMES[-1]


def plans(change=lambda name: {}, turned=False, **changes):
    """十三个同级方向各一项任务，前十二项机制相同，最后一项不同。"""
    given = [direction(name, vary(f"{name} 任务", **{"mechanism": "乙" if name == OTHER else "甲", **change(name)}), **({"priority": 2} if changes.get("low") == name else {})) for name in NAMES]
    changes.pop("low", None)
    return solve(given[::-1] if turned else given, {}, opportunities=4, **{"max_candidates": 12, **changes})


def holds(found):
    return any(name == OTHER for name, _ in chosen(found))


class KindsTest(unittest.TestCase):
    def test_the_only_different_kind_survives_the_limit(self):
        lost = [(seed, turned) for seed in range(60) for turned in (False, True) if not holds(plans(seed=seed, turned=turned))]
        self.assertEqual(lost, [])
        self.assertEqual({plans(seed=seed).plan.truncated for seed in (0, 15, 44)}, {1}, "上限照旧，只是换了留哪一行")

    def test_enough_room_changes_nothing(self):
        self.assertTrue(all(holds(plans(seed=seed, max_candidates=13)) for seed in (0, 15, 44)))

    def test_a_less_urgent_kind_may_be_left_out(self):
        self.assertFalse(any(holds(plans(seed=seed, low=OTHER)) for seed in range(20)))

    def test_a_blank_kind_is_not_a_different_kind(self):
        """没有写分类的，截断照原来的次序，不因为空着就多留一行。"""
        blank = [plans(lambda name: {"mechanism": None} if name == OTHER else {}, seed=seed) for seed in range(20)]
        plain = [plans(lambda name: {"mechanism": None}, seed=seed) for seed in range(20)]
        self.assertEqual([{task.direction for task in found.plan.tasks} for found in blank], [{task.direction for task in found.plan.tasks} for found in plain])


if __name__ == "__main__":
    unittest.main()
