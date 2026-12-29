"""没找到的，不说成不可能。组合多到只能抽样时，有合法解的要么找到，要么写明这次没有找到，真冲突仍照写冲突。"""

import itertools
import unittest

from test_space import must, pick, picked, rules, solve

BESIDE = "bcdefgh"
DIGITS = [str(n) for n in range(10)]


def narrow(**extra):
    """a=1 只有一个合法解：z=0，b 至 h 全为 0。两千万种组合里直接可核。"""
    space = {"a": ["0", "1"], **{name: DIGITS for name in BESIDE}, "z": ["0", "1"]}
    return rules({"S": space}, conditions=[
        {"state": pick("a", "1"), "needs": pick("z", "0"), "reason": "a 靠 z"},
        *({"state": pick("z", "0"), "needs": pick(name, "0"), "reason": f"z 靠 {name}"} for name in BESIDE)], **extra)


def hidden():
    """能成立、但有限的步数里碰不到：前面八轴各十种都不违反写明的条件，只有最后一轴才知道不行。"""
    names = [f"n{i}" for i in range(8)]
    space = {"a": ["0", "1"], **{name: DIGITS for name in names}, "z": ["0", "1"]}
    clash = [{"states": [pick("a", "1"), pick("z", state), pick(name, digit)], "reason": "只认全为 7"}
             for state in "01" for name in names for digit in DIGITS if digit != "7"]
    return rules({"S": space}, conflicts=clash)


def status(plan, name, state):
    return next(((item.kind, item.reason) for item in plan.amounts.untried if (item.dimension, item.state) == (name, state)), None)


class SearchedTest(unittest.TestCase):
    def test_a_workable_row_is_found_or_said_not_found(self):
        """两个种子、允许和不允许分开交、调换声明次序，都不能把做得成的写成不可行。"""
        for seed, separate, turned in itertools.product((0, 1, 7), (True, False), (False, True)):
            with self.subTest(seed=seed, separate=separate, turned=turned):
                given = narrow()
                if turned:
                    given["dimensions"].reverse()
                    given["conditions"].reverse()
                found = solve(given, 1, required=[must("S", a="1")], seed=seed, separate=separate)
                self.assertEqual(found.status, "OK", found.reasons)
                self.assertEqual(picked(found), [tuple(sorted({"a": "1", "z": "0", **dict.fromkeys(BESIDE, "0")}.items()))])
                self.assertEqual(found.plan.unplanned, ())

    def test_what_was_not_found_is_not_called_impossible(self):
        """真找不到的，写这次没有找到。必保的仍算没有交齐，不自动放宽。"""
        found = solve(hidden(), 1, required=[must("S", a="1")], separate=True)
        self.assertEqual(found.status, "OK", found.reasons)
        if not found.plan.unplanned:
            self.assertIn(("a", "1"), picked(found)[0])
            return
        kind, reason = status(found.plan, "a", "1")
        self.assertNotEqual(kind, "infeasible")
        self.assertIn("没有找到", reason)
        for told in (*found.plan.unplanned, *(item.reason for item in found.plan.excluded)):
            self.assertIn("不等于做不成", told)
        stopped = solve(hidden(), 1, required=[must("S", a="1")], separate=False)
        self.assertEqual(stopped.status, "GAP")
        self.assertIn("不等于做不成", " ".join(stopped.reasons))

    def test_a_real_clash_is_still_a_clash(self):
        """逐一核过的，和规则本身就不许的，照写原因。"""
        never = [{"states": [pick("a", "1")], "reason": "本次不许"}]
        for given in (narrow(conflicts=never), rules({"S": {"a": ["0", "1"], "z": ["0", "1"]}}, conflicts=never)):
            found = solve(given, 1)
            kind, reason = status(found.plan, "a", "1")
            self.assertEqual((kind, "本次不许" in reason), ("infeasible", True))

    def test_every_small_space_agrees_with_listing_all(self):
        """小空间逐一列出作对照：写成不可行的，确实一种都没有。"""
        for seed in range(12):
            space = {"a": ["0", "1"], "b": ["0", "1", "2"], "z": ["0", "1"]}
            clash = [{"states": [pick("a", "1"), pick("b", str(seed % 3))], "reason": "一"}, {"states": [pick("b", str((seed + 1) % 3)), pick("z", str(seed % 2))], "reason": "二"}]
            needs = [{"state": pick("z", "1"), "needs": pick("a", str(seed // 6)), "reason": "三"}]
            found = solve(rules({"S": space}, conflicts=clash, conditions=needs), 2, seed=seed)
            whole = {item for made in itertools.product(*([(name, value) for value in values] for name, values in space.items()))
                     if not any({(c["dimension"], c["state"]) for c in rule["states"]} <= set(made) for rule in clash)
                     and all((rule["state"]["dimension"], rule["state"]["state"]) not in made or (rule["needs"]["dimension"], rule["needs"]["state"]) in made for rule in needs)
                     for item in made}
            for item in found.plan.amounts.untried:
                self.assertEqual(item.kind == "infeasible", (item.dimension, item.state) not in whole, item)


if __name__ == "__main__":
    unittest.main()
