"""接续规划，CIE 独用：只补获准的，按带来的成果现在的状态算缺口，连同出图放得下才算可行。"""

import json
import unittest
from pathlib import Path

from support import spec

import cie
from contracts.codec import dump, parse
from contracts.review import SearchState

FOLDER = Path(__file__).resolve().parent.parent / "cases" / "casting"
RULES, ASKED = (json.loads((FOLDER / f"{name}.json").read_text(encoding="utf-8")) for name in ("matrix", "commission"))


def aim(*names):
    return [{"relation": "scene", "effect": name} for name in names]


class ExtendingTest(unittest.TestCase):
    def setUp(self):
        self.asked = {
            "lead": ASKED["lead"], "text": ASKED["text"], "facts": ASKED["facts"], "fixed": ASKED["fixed"], "wanted": ASKED["wanted"]}
        first = spec(RULES, **self.asked, required=ASKED["required"], opportunities=2)
        self.first = cie.plan(first, RULES, {}, {"calls": 40, "images": 9}).plan
        self.tasks = {task.id: task for task in self.first.tasks}
        self.done = [(f"b1/{row.opportunity}/s1", self.tasks[row.task_id]) for row in self.first.rows]

    def state(self, wanted, rules=RULES):
        begun = cie.inherit(wanted, rules, RULES, self.done)
        self.assertEqual(begun.status, "OK", begun.reasons)
        return cie.advance(None, {"start": {"plan": begun.plan, "matrix": rules}}).state

    def extend(self, resources, rules=RULES, fill=(), **changes):
        wanted = spec(rules, **{**self.asked, "round": 2, "fill": list(fill), "opportunities": len(fill), "tried": [task.id for _, task in self.done], **changes})
        return cie.plan(wanted, rules, self.state(wanted, rules), resources)

    def test_every_missing_one_gets_its_own_chance(self):
        done = self.extend({"calls": 6, "images": 3}, fill=aim("studio", "stage", "field"))
        tasks = {task.id: task for task in done.plan.tasks}
        self.assertEqual({tasks[row.task_id].fills[0].effect for row in done.plan.rows}, {"studio", "stage", "field"})
        self.assertEqual(({row.batch for row in done.plan.rows}, len(done.plan.carried)), ({"b2"}, 2))

    def test_one_picture_short_is_a_gap_not_a_smaller_plan(self):
        """构思放得下、图放不下，也是缺口。写明差多少，不悄悄少做一个。"""
        done = self.extend({"calls": 6, "images": 2}, fill=aim("studio", "stage", "field"))
        self.assertEqual((done.status, done.plan, done.reasons), ("GAP", None, ("images至少需要 3，可用 2",)))

    def test_nothing_fits_the_purpose(self):
        rules = json.loads(json.dumps(RULES))
        rules["search_directions"][0]["operators"] = [use for use in rules["search_directions"][0]["operators"] if use["op"] != "Reframe"]
        done = self.extend({"calls": 9, "images": 9}, rules, aim("studio"))
        self.assertEqual(done.status, "GAP")
        self.assertIn("没有还能用来补 scene=studio 的操作", done.reasons[0])

    def test_input_order_does_not_matter(self):
        names = ("studio", "stage", "field")
        rows = {tuple(row.task_id for row in self.extend({"calls": 9, "images": 9}, fill=aim(*order)).plan.rows) for order in (names, names[::-1])}
        self.assertEqual(len(rows), 1)

    def test_first_plan_and_continuation_do_not_mix(self):
        """没有状态不能接续，首次规划不能带状态，接续也不能夹带改派、必保任务或开放发现。"""
        wanted = spec(RULES, **self.asked, round=2, fill=aim("studio"), opportunities=1)
        self.assertEqual(cie.plan(wanted, RULES, {}, {"calls": 9}).status, "INVALID_INPUT")
        state = self.state(wanted)
        self.assertEqual(cie.plan(spec(RULES, **self.asked), RULES, state, {"calls": 9}).status, "INVALID_INPUT")
        for changes in ({"mode": "FEEDBACK_REASSIGN", "wait_s": 9}, {"required": ASKED["required"]}, {"discovery": 1}, {"opportunities": 3}):
            with self.subTest(changes=changes):
                mixed = spec(RULES, **{**self.asked, "round": 2, "fill": aim("studio"), "opportunities": 1, **changes})
                self.assertEqual(cie.inherit(mixed, RULES, RULES, self.done).status, "INVALID_INPUT")
                self.assertEqual(cie.plan(mixed, RULES, state, {"calls": 9, "images": 9}).status, "INVALID_INPUT")

    def test_the_lock_prefix_is_reserved(self):
        """委托自己写的固定项不会被当成锁定。"""
        asked = {**self.asked, "fixed": [{"id": "lock:cast:C-1:calm", "text": "人物不变"}]}
        done = cie.plan(spec(RULES, **asked), RULES, {}, {"calls": 9})
        self.assertEqual(done.status, "INVALID_INPUT")
        self.assertIn("不能以 lock: 开头", done.reasons[0])

    def test_a_state_can_travel_as_plain_data(self):
        """外部应用只按契约交换数据，状态存成文字再读回，结果相同。"""
        wanted = spec(RULES, **self.asked, round=2, fill=aim("studio"), opportunities=1)
        state = self.state(wanted)
        plain = json.loads(json.dumps(dump(state)))
        self.assertEqual(parse(SearchState, plain), state)
        self.assertEqual(cie.plan(wanted, RULES, plain, {"calls": 9, "images": 9}), cie.plan(wanted, RULES, state, {"calls": 9, "images": 9}))

    def test_a_first_plan_keeps_its_old_identity(self):
        """没有用到接续的规范和计划，存出来的内容与以前逐字相同，旧运行因此照常续跑。"""
        plain, plan = dump(spec(RULES, **self.asked)), dump(self.first)
        self.assertFalse({"round", "fill", "resumed", "locks", "tried", "retired"} & set(plain))
        self.assertFalse("carried" in plan or any("origin" in row for row in plan["rows"]))


if __name__ == "__main__":
    unittest.main()
