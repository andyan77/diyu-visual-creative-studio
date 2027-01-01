"""接续规划，CIE 独用：只补获准的，按带来的成果现在的状态算缺口，连同出图放得下才算可行。"""

import copy
import json
import unittest
from pathlib import Path

from support import spec

import cie
from contracts.codec import dump, parse
from contracts.review import SearchState
from contracts.search import Lock, Matrix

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

    def extend(self, resources, rules=RULES, fill=(), locks=(), beside=None, explored=None, **changes):
        wanted = spec(rules, **{**self.asked, "round": 2, "fill": list(fill), "opportunities": len(fill), **changes})
        return cie.plan(wanted, rules, self.state(wanted, rules), resources, (), locks, beside, [task.id for _, task in self.done] if explored is None else explored)

    def test_every_missing_one_gets_its_own_chance(self):
        done = self.extend({"calls": 6, "images": 3}, fill=aim("studio", "stage", "field"))
        tasks = {task.id: task for task in done.plan.tasks}
        self.assertEqual({tasks[row.task_id].fills[0].effect for row in done.plan.rows}, {"studio", "stage", "field"})
        self.assertEqual(({row.batch for row in done.plan.rows}, len(done.plan.carried)), ({"b2"}, 2))

    def test_a_parted_task_is_known_to_be_done(self):
        """分别点名、只有作用不同的两项都做过了。再补其中一类作用：先用没做过的办法，没有别的办法才再做一次，哪一类都补得了。"""
        rules = copy.deepcopy(RULES)
        way = next(item for item in rules["search_directions"] if any(aim("studio")[0] in use.get("fills", []) for use in item["operators"]))
        use = {**next(use for use in way["operators"] if aim("studio")[0] in use.get("fills", [])), "text": "换个地方"}
        one, two, *others = ({**way, "id": name, "priority": 2 if name.startswith("z") else 1, "operators": [{**use, "fills": aim(effect), "scope": scope}]} for name, effect, scope in (
            ("one", "studio", use["scope"]), ("two", "stage", use["scope"]), ("z_studio", "studio", "另一处"), ("z_stage", "stage", "再一处")))
        asked = {**self.asked, "wanted": [{**want, "count": 1} for want in aim("studio", "stage")]}
        for ways, taken in (([one, two], ("two", "one")), ([one, two, *others], ("z_stage", "z_studio"))):
            rules["search_directions"] = [one, two]
            first = cie.plan(spec(rules, **asked, required=[{"direction": "one"}, {"direction": "two"}], opportunities=2), rules, {}, {"calls": 9, "images": 9}).plan
            done = [(f"b1/{row.opportunity}/s1", task) for row in first.rows for task in first.tasks if task.id == row.task_id]
            self.assertEqual({task.direction for _, task in done}, {"one", "two"})
            new = {**rules, "search_directions": ways}
            for effect, name in zip(("stage", "studio"), taken):
                wanted = spec(new, **asked, round=2, fill=aim(effect), opportunities=1)
                begun = cie.inherit(wanted, new, rules, done)
                again = cie.plan(wanted, new, cie.advance(None, {"start": {"plan": begun.plan, "matrix": new}}).state, {"calls": 9, "images": 9}, explored=[task.id for _, task in done])
                self.assertEqual(again.status, "OK", again.reasons)
                tasks = {task.id: task for task in again.plan.tasks}
                self.assertEqual([tasks[row.task_id].direction for row in again.plan.rows], [name])

    def test_which_kind_to_make_up_reaches_whoever_does_it(self):
        """一个操作能做出几类：补哪一类，任务正文就写哪一类，补两类就是两项各写各的。只能做出一类的照旧，编号和正文都不变。"""
        rules = copy.deepcopy(RULES)
        way = rules["search_directions"][0]
        wide = {**next(use for use in way["operators"] if use["op"] == "Reframe"), "text": "换一个场景", "fills": aim("studio", "stage", "field")}
        plain = self.extend({"calls": 9, "images": 9}, fill=aim("studio"))
        text = {item["id"]: item["text"] for item in next(item for item in rules["relations"] if item["id"] == "scene")["effects"]}
        way["operators"] = [*way["operators"][:2], wide]
        for asked in (("stage",), ("studio", "stage"), ("stage", "studio")):
            with self.subTest(asked):
                done = self.extend({"calls": 9, "images": 9}, rules, fill=aim(*asked))
                self.assertEqual(done.status, "OK", done.reasons)
                tasks = {task.id: task for task in done.plan.tasks}
                told = {row.fills.effect: "\n".join(cie.brief(parse(Matrix, rules), tasks[row.task_id])) for row in done.plan.rows}
                self.assertEqual(set(told), set(asked))
                for effect, brief in told.items():
                    self.assertIn(f"这一项去试的作用：{text[effect]}", brief)
                    self.assertFalse([name for name in text if name != effect and text[name] in brief])
        # 已经这样补过一次的，再补同一类先用没试过的办法。
        way["operators"].append({**wide, "scope": "另一处"})
        once, = self.extend({"calls": 9, "images": 9}, rules, fill=aim("stage")).plan.rows
        again, = self.extend({"calls": 9, "images": 9}, rules, fill=aim("stage"), explored=[*(task.id for _, task in self.done), once.task_id]).plan.rows
        self.assertNotEqual(once.task_id, again.task_id)
        row, = plain.plan.rows
        task = next(task for task in plain.plan.tasks if task.id == row.task_id)
        self.assertNotIn("这一项去试的作用", "\n".join(cie.brief(parse(Matrix, RULES), task)))

    def test_more_to_make_up_than_candidates_allow_is_told_as_such(self):
        """沿用的备选上限装不下获准补的几项：写明是上限，不说成矩阵里没有办法。照提示分几次补就行。"""
        short = self.extend({"calls": 9, "images": 9}, fill=aim("studio", "stage"), max_candidates=1)
        self.assertEqual((short.status, len(short.reasons)), ("GAP", 1))
        self.assertIn("是 1 行，获准补的有 2 项，各要一行，装不下。请分几次补，每次不超过 1 项", short.reasons[0])
        self.assertEqual(self.extend({"calls": 9, "images": 9}, fill=aim("stage"), max_candidates=1).status, "OK")

    def test_one_picture_short_is_a_gap_not_a_smaller_plan(self):
        """构思放得下、图放不下，也是缺口。写明差多少，不悄悄少做一个。"""
        done = self.extend({"calls": 6, "images": 2}, fill=aim("studio", "stage", "field"))
        self.assertEqual((done.status, done.plan, done.reasons), ("GAP", None, ("images至少需要 3，可用 2",)))

    def test_pictures_to_make_up_share_the_same_room(self):
        """带来的方案要补的图和新任务合在一起核，差一张也是缺口。没有新任务也一样。"""
        enough = self.extend({"calls": 7, "images": 2}, fill=aim("studio"), beside={"calls": 1, "images": 1})
        self.assertEqual(enough.status, "OK")
        short = self.extend({"calls": 7, "images": 1}, fill=aim("studio"), beside={"calls": 1, "images": 1})
        self.assertEqual((short.status, short.reasons[0]), ("GAP", "带来的方案获准补 1 张图，也从余量里出"))
        over = self.extend({"calls": 7, "images": 1}, fill=aim("studio"), beside={"calls": 2, "images": 2})
        self.assertEqual(over.reasons[1:], ("images至少需要 1，可用 0",))
        alone = self.extend({"calls": 7, "images": 1}, beside={"calls": 2, "images": 2})
        self.assertEqual((alone.status, alone.reasons[1:]), ("GAP", ("images 需要 2，可用 1",)))

    def test_the_plan_seals_the_locks_it_was_made_under(self):
        """锁定写进计划，每项新任务都带着它。续做的任务只带现在有效的：解除的去掉，新增的加上。待复核的不能用来规划。"""
        held = {"relation": "cast", "candidate": "C-1", "effect": "calm", "text": "人物安静看着商品"}
        done = self.extend({"calls": 9, "images": 9}, fill=aim("studio"), locks=[held])
        bound = next(task for task in done.plan.tasks if task.id == done.plan.rows[0].task_id)
        self.assertEqual([dump(item) for item in done.plan.locks], [held])
        named, moved = (Lock(**{**held, **change}).id for change in ({}, {"candidate": "C-2"}))
        self.assertIn(named, bound.constraints)
        for locks, expected in (([], False), ([{**held, "candidate": "C-2"}], True)):
            again = self.extend({"calls": 9, "images": 9}, locks=locks, opportunities=1, resumed=[{"origin": "r2/b2/o1", "task": dump(bound)}])
            task = next(task for task in again.plan.tasks if task.id == again.plan.rows[0].task_id)
            self.assertNotIn(named, task.constraints)
            self.assertEqual((moved in task.constraints, task.id != bound.id, task.text), (expected, True, bound.text))
        doubtful = self.extend({"calls": 9, "images": 9}, fill=aim("studio"), locks=[{**held, "recheck": "图打不开"}])
        self.assertEqual(doubtful.status, "INVALID_INPUT")
        self.assertIn("待复核", doubtful.reasons[0])

    def test_what_was_promised_is_counted_once_and_for_all(self):
        """获准补的写进计划：要做到几个，是当时已有的加上要补的。没有排进计划之前，不算做完。"""
        done = self.extend({"calls": 9, "images": 9}, fill=aim("studio", "stage"))
        self.assertEqual([(item.relation, item.effect, item.count) for item in done.plan.promised], [("scene", "studio", 1), ("scene", "stage", 1)])
        wanted = spec(RULES, **self.asked, round=2, fill=aim("studio"), opportunities=1)
        begun = cie.inherit(wanted, RULES, RULES, self.done)
        begun = cie.advance(None, {"start": {"plan": begun.plan, "matrix": RULES}})
        self.assertFalse(begun.complete)
        self.assertIn(("scene=studio", "unsent"), [(item.target, item.gap) for item in begun.actions])

    def test_nothing_fits_the_purpose(self):
        rules = json.loads(json.dumps(RULES))
        rules["search_directions"][0]["operators"] = [use for use in rules["search_directions"][0]["operators"] if use["op"] != "Reframe"]
        done = self.extend({"calls": 9, "images": 9}, rules, aim("studio"))
        self.assertEqual(done.status, "GAP")
        self.assertIn("没有还能用来补 scene=studio 的操作", done.reasons[0])

    def test_a_lock_that_stands_in_the_way_is_named(self):
        """能补它的都会改动锁定的那一项：说清是哪一项挡着，不说成没有办法补。不碰锁定的照补。"""
        rules = copy.deepcopy(RULES)
        next(use for use in rules["search_directions"][0]["operators"] if use["op"] == "Reframe")["links"] = ["cast"]
        held = {"relation": "cast", "candidate": "C-1", "effect": "same", "text": "人物不变"}
        done = self.extend({"calls": 9, "images": 9}, rules, aim("studio"), locks=[held])
        self.assertEqual(done.status, "GAP")
        self.assertIn("会改动已锁定的“人物不变”（cast），要先解除", done.reasons[0])
        self.assertEqual(self.extend({"calls": 9, "images": 9}, rules, aim("stage"), locks=[held]).status, "OK")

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
        self.assertFalse({"round", "fill", "resumed", "tried", "past"} & set(plain))
        self.assertFalse({"carried", "locks", "promised", "unplanned"} & set(plan) or any("origin" in row for row in plan["rows"]))


if __name__ == "__main__":
    unittest.main()
