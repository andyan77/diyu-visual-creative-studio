"""专业变量、分散取行、互斥与前置条件：算得对，与名字、次序、拆法无关。变量都是编造的。"""

import copy
import itertools
import random
import time
import unittest
from collections import Counter

from support import direction, matrix, spec, vary

from cie import brief, left, plan, wished
from cie.matrix import IF_USED, LOOSE, MEANS, OPEN_RULES, REST, WIDE, normalize, number
from cie.planning import FIRST
from cie.questions import Answers
from cie.tasks import propose, rebound
from contracts.codec import digest, dump, parse
from contracts.search import Matrix, RequiredTask, TaskPlan


def variables(count, states, mark=""):
    return {f"{mark}变量{i}": [f"{mark}值{i}{j}" for j in range(states)] for i in range(count)}


def rules(spaces, ranks=None, **extra):
    """spaces：方向 → {变量: [状态]}。每个方向一项 Vary，变它的全部变量。"""
    every = {name: states for space in spaces.values() for name, states in space.items()}
    return {
        **matrix([
            direction(name, vary(f"{name} 任务", **({"varies": sorted(space)} if space else {})), priority=(ranks or {}).get(name, 1)) for name, space in spaces.items()],
            relations=[{"id": f"r_{name}", "dimensions": sorted(space) or ["空"], "observe": f"观察 {name}"} for name, space in spaces.items()],
            dimensions=[{"id": "空", "type": "open"}, *(
                {"id": name, "type": "open", "states": [{"id": state, "text": f"{state} 的样子"} for state in states]} for name, states in every.items())]),
        **extra}


def solve(given, chances, **changes):
    return plan(spec(given, opportunities=chances, **changes), given, {}, {"calls": 99})


def rows(result):
    tasks = {task.id: task for task in result.plan.tasks}
    return [tasks[row.task_id] for row in result.plan.rows]


def picked(result):
    """各行取的状态，不看次序。"""
    return sorted(tuple((item.dimension, item.state) for item in task.states) for task in rows(result))


def covered(result):
    made = picked(result)
    return len({item for row in made for item in row}), len({pair for row in made for pair in itertools.combinations(row, 2)})


def pick(name, state):
    return {"dimension": name, "state": state}


def must(where, **states):
    return {"direction": where, "states": [pick(*item) for item in states.items()]}


class CoverageTest(unittest.TestCase):
    def test_three_by_three_is_covered_whatever_the_names(self):
        for turn in range(60):
            self.assertEqual(covered(solve(rules({"甲": variables(3, 3, f"n{turn}")}), 9)), (9, 27))

    def test_four_by_three_stays_near_the_best_known(self):
        """54 是已知能达到的最好值。逐行挑不保证每次都到，最低要高于随机取行的 40，不低于 51。"""
        found = Counter(covered(solve(rules({"甲": variables(4, 3, f"n{turn}")}), 9)) for turn in range(60))
        self.assertEqual({states for states, _ in found}, {12})
        self.assertGreaterEqual(min(pairs for _, pairs in found), 51)
        self.assertGreaterEqual(found[12, 54], 50, dict(found))

    def test_order_of_declaration_does_not_matter(self):
        given = rules({"甲": variables(4, 3)})
        turned = copy.deepcopy(given)
        turned["dimensions"].reverse()
        for item in turned["dimensions"]:
            item.get("states", []).reverse()
        turned["search_directions"][0]["operators"][0]["varies"].reverse()
        one, two = solve(given, 9), solve(turned, 9)
        self.assertEqual(picked(one), picked(two))
        self.assertEqual([task.id for task in rows(one)], [task.id for task in rows(two)])

    def test_equivalent_states_and_columns_add_nothing(self):
        given = rules({"甲": variables(3, 3)})
        base = solve(given, 6)
        more = copy.deepcopy(given)
        more["dimensions"][1]["states"] += [{"id": f"又叫{i}", "text": "换个说法", "same_as": "值00"} for i in range(10)]
        self.assertEqual([task.id for task in rows(solve(more, 6))], [task.id for task in rows(base)])
        # 另有一列与变量0 等义，自己又列了一遍同样的状态，操作把两列都写上。
        more["dimensions"].append({"id": "另一列", "type": "open", "same_as": "变量0", "states": [{"id": "值00", "text": "同"}, {"id": "一", "text": "同", "same_as": "值01"}]})
        more["search_directions"][0]["operators"][0]["varies"].append("另一列")
        more["relations"][0]["dimensions"].append("另一列")
        again = solve(more, 6)
        self.assertEqual([task.id for task in rows(again)], [task.id for task in rows(base)])
        self.assertEqual((again.plan.amounts.variables, again.plan.amounts.states), (3, 9))
        named = solve(more, 2, required=[must("甲", 另一列="一")])
        self.assertIn(("变量0", "值01"), [item for row in picked(named) for item in row], "用等义列点名也认得")

    def test_a_direction_with_more_variables_gets_no_more_chances(self):
        few, many = {"少": ["一", "二", "三"]}, variables(5, 4)
        for space in (many, {**variables(4, 4), "细": [f"细{i}" for i in range(8)]}):
            with self.subTest(len(space)):
                self.assertEqual(Counter(task.direction for task in rows(solve(rules({"甲": space, "乙": few}), 6))), {"甲": 3, "乙": 3})

    def test_enough_is_enough(self):
        """一个方向够把状态各做一遍了，多出来的机会给还没够的。"""
        found = Counter(task.direction for task in rows(solve(rules({"甲": {"a": ["一", "二"]}, "乙": variables(2, 4)}), 6)))
        self.assertEqual(found, {"甲": 2, "乙": 4})

    def test_the_same_input_gives_the_same_plan_word_for_word(self):
        given = rules({"甲": variables(3, 3), "乙": variables(2, 4, "b")})
        first = dump(solve(given, 5))
        changed = copy.deepcopy(given)
        changed["dimensions"][1]["states"].append({"id": "新", "text": "多一个"})
        self.assertNotEqual(dump(solve(changed, 5)), first)
        self.assertEqual(dump(solve(given, 5)), first)

    def test_sixteen_rows_are_planned_in_time(self):
        begun = time.monotonic()
        found = solve(rules({name: variables(3, 8, name) for name in "甲乙丙丁"}), 8, max_candidates=16)
        self.assertLess(time.monotonic() - begun, 5)
        self.assertEqual((len(found.plan.tasks), len(found.plan.rows)), (16, 8))

    def test_method_parameters_are_spread_too(self):
        """方法参数与专业变量分开写，同名也不会混。"""
        given = rules({"甲": {"viewpoint": ["近", "远"]}})
        given["search_directions"][0]["operators"][0]["parameters"] = {"viewpoint": ["使用者", "旁观者"]}
        made = rows(solve(given, 4))
        self.assertEqual({(task.parameters["viewpoint"], task.states[0].state) for task in made}, set(itertools.product(["使用者", "旁观者"], ["近", "远"])))


class RequiredTest(unittest.TestCase):
    def test_required_rows_survive_the_limit(self):
        """高优先级方向有 16 种组合，低优先级方向的必保任务仍在。同一方向必保两项也一样。"""
        given = rules({"甲": variables(2, 4), "乙": {}}, {"乙": 9})
        for asked in ([{"direction": "甲"}, {"direction": "乙"}], [{"direction": "甲"}, {"direction": "甲"}],
                      [must("甲", 变量0="值03"), must("甲", 变量0="值03", 变量1="值12")]):
            for most in (2, 12):
                with self.subTest(asked=asked, most=most):
                    found = solve(given, 2, required=asked, max_candidates=most)
                    self.assertEqual((found.status, len(found.plan.rows)), ("OK", 2), found.reasons)

    def test_every_operator_gets_a_row_before_variants(self):
        given = rules({"甲": variables(2, 4), "乙": {}, "丙": {}}, {"乙": 8, "丙": 9})
        self.assertEqual({task.direction for task in solve(given, 2, max_candidates=3).plan.tasks}, {"甲", "乙", "丙"})

    def test_a_named_state_outside_the_sample_is_still_chosen(self):
        space = {"场合": [f"场合{i:03}" for i in range(700)], **variables(5, 6)}
        asked = [must("甲", 场合="场合699"), must("甲", 场合="场合698", 变量0="值05")]
        found = solve(rules({"甲": space}), 3, required=asked)
        self.assertEqual(found.status, "OK", found.reasons)
        self.assertLessEqual({"场合699", "场合698"}, {state for row in picked(found) for _, state in row})
        self.assertFalse(found.plan.amounts.counted)

    def test_two_kinds_asked_need_two_chances(self):
        given = rules({"甲": {"场合": ["会议", "徒步"], "松紧": ["松", "紧"]}})
        plain = solve(given, 1)
        self.assertEqual((plain.status, len(rows(plain))), ("OK", 1), "没有写成必保的，只排一类也不算缺")
        asked = [must("甲", 场合="会议"), must("甲", 场合="徒步")]
        self.assertEqual(solve(given, 1, required=asked).reasons[0], "机会至少需要 2，可用 1")
        self.assertEqual({dict(row)["场合"] for row in picked(solve(given, 2, required=asked))}, {"会议", "徒步"})

    def test_naming_what_does_not_exist_says_so(self):
        given = rules({"甲": variables(2, 2), "乙": variables(1, 2, "b")})
        for asked, told in ((must("甲", 变量0="没有"), "点名了不存在的状态 变量0=没有"), (must("甲", b变量0="b值00"), "必保任务 甲 b变量0=b值00 没有可用备选")):
            found = solve(given, 2, required=[asked])
            self.assertIn(told, found.reasons[0])
            self.assertIsNone(found.plan)


class StandingTest(unittest.TestCase):
    """不能同时成立的，和须先有的。"""

    space = {"甲乙": {"甲": ["甲1", "甲2"], "乙": ["乙1", "乙2"]}}
    needs = {"conditions": [{"state": pick("甲", "甲1"), "needs": pick("乙", "乙1"), "reason": "甲1 靠乙1 撑住"}]}

    def test_what_cannot_stand_together_never_appears(self):
        space = variables(3, 3)
        given = rules({"甲": space}, conflicts=[{"states": [pick("变量0", "值00"), pick("变量1", "值11")], "reason": "互相抵消"}])
        found = solve(given, 9)
        made = picked(found)
        self.assertFalse([row for row in made if {("变量0", "值00"), ("变量1", "值11")} <= set(row)])
        # 9 行时，值00 和值11 各占的三行里都得重复一种搭配，最多就是 25 种。多一行才放得下全部 26 种。
        self.assertEqual((covered(found), covered(solve(given, 10))), ((9, 25), (9, 26)), "其余做得到的搭配照常覆盖")
        (gone,) = found.plan.excluded
        self.assertIn("变量0=值00、变量1=值11 不能同时成立：互相抵消。含它的 3 种组合不进备选", gone.reason)
        self.assertEqual(found.plan.amounts.combinations, 24)

    def test_a_condition_must_be_met_in_the_same_task_or_settled(self):
        both = picked(solve(rules(self.space, **self.needs), 4))
        self.assertEqual({dict(row)["甲"] + dict(row)["乙"] for row in both}, {"甲1乙1", "甲2乙1", "甲2乙2"})
        apart = {"一": {"甲": ["甲1", "甲2"]}, "二": {"乙": ["乙1", "乙2"]}}
        alone = solve(rules(apart, **self.needs), 4)
        self.assertNotIn("甲1", {state for row in picked(alone) for _, state in row}, "没有写乙，就不放行")
        self.assertIn("缺前置条件：取 甲=甲1 须先有 乙=乙1", alone.plan.excluded[0].reason)
        self.assertIn(("甲", "甲1"), [(item.dimension, item.state) for item in alone.plan.amounts.untried])
        for state, allowed in (("乙1", True), ("乙2", False)):
            found = solve(rules({"一": apart["一"]}, **{**self.needs, "dimensions": rules(apart)["dimensions"], "settled": [pick("乙", state)]}), 4)
            self.assertEqual("甲1" in {name for row in picked(found) for _, name in row}, allowed)

    def test_the_large_space_obeys_the_same_rules(self):
        """组合太多、改用抽样时，规则一样守住，做得成的状态一个不少。"""
        space = variables(12, 5)
        chain = [{"state": pick(f"变量{i}", f"值{i}0"), "needs": pick(f"变量{i + 1}", f"值{i + 1}0"), "reason": "一环扣一环"} for i in range(11)]
        clash = [{"states": [pick("变量11", "值110"), pick("变量5", "值51")], "reason": "相克"}]
        found = solve(rules({"甲": space}, conditions=chain, conflicts=clash), 9, required=[must("甲", 变量0="值00")])
        self.assertEqual(found.status, "OK", found.reasons)
        canonical = normalize(parse(Matrix, rules({"甲": space}, conditions=chain, conflicts=clash)))
        for task in found.plan.tasks:
            self.assertIsNone(canonical.rules.broken([(item.dimension, item.state) for item in task.states]))
        self.assertEqual(found.plan.amounts.states, 60)

    def test_settled_things_do_not_vary_and_must_agree(self):
        given = rules(self.space, settled=[pick("乙", "乙2")])
        found = solve(given, 4)
        self.assertEqual({dict(row)["乙"] for row in picked(found)}, {"乙2"})
        self.assertEqual(found.plan.amounts.variables, 1)
        self.assertEqual(solve(given, 1, required=[must("甲乙", 乙="乙2")]).status, "OK", "已经定下的不用再安排")
        for wrong, told in (
            ({"settled": [pick("乙", "乙1"), pick("乙", "乙2")]}, "同时定成"), ({"settled": [pick("乙", "没有")]}, "判断不了影响到哪里"),
            ({"settled": [pick("甲", "甲1"), pick("乙", "乙2")], **self.needs}, "互相矛盾"),
            ({"settled": [pick("甲", "甲1"), pick("乙", "乙2")], "conflicts": [{"states": [pick("甲", "甲1"), pick("乙", "乙2")], "reason": "相克"}]}, "互相矛盾"),
        ):
            with self.subTest(told):
                refused = solve(rules(self.space, **wrong), 4)
                self.assertEqual(refused.status, "INVALID_INPUT")
                self.assertIn(told, refused.reasons[0])

    def test_nothing_can_stand(self):
        given = rules({"甲": {"a": ["一"]}}, conflicts=[{"states": [pick("a", "一")], "reason": "本次不许"}])
        found = solve(given, 2)
        self.assertEqual(found.status, "GAP")
        self.assertIn("本次不许", " ".join(found.reasons))


class SharedThingsTest(unittest.TestCase):
    """实物、时间和数量，CIE 不认识。写成不能同时成立的才拦得住，没有写的照排，靠专业核对去查。"""

    def taken(self, space, **extra):
        return [dict(row) for row in picked(solve(rules({"甲": space}, **extra), 9, max_candidates=16))]

    def test_one_spare_scarf_for_two_people(self):
        space = {"左边的人": ["自己的", "备用围巾"], "右边的人": ["自己的", "备用围巾"]}
        both = {name: "备用围巾" for name in space}
        self.assertIn(both, self.taken(space), "没有写，程序推不出来")
        told = self.taken(space, conflicts=[{"states": [pick(*item) for item in both.items()], "reason": "备用围巾只有一条"}])
        self.assertNotIn(both, told)
        self.assertEqual(len(told), 3, "各自换照常排")

    def test_taking_turns_is_fine_at_the_same_time_is_not(self):
        space = {"左边的人用灯": ["上午", "下午"], "右边的人用灯": ["上午", "下午"]}
        given = [{"states": [pick(name, when) for name in space], "reason": "灯只有一盏"} for when in ("上午", "下午")]
        self.assertEqual(sorted(tuple(row.values()) for row in self.taken(space, conflicts=given)), [("上午", "下午"), ("下午", "上午")])
        self.assertEqual(len(self.taken(space)), 4)

    def test_two_chairs_for_three_people(self):
        space = {f"第{n}人": ["坐", "站"] for n in "一二三"}
        everyone = {name: "坐" for name in space}
        told = self.taken(space, conflicts=[{"states": [pick(*item) for item in everyone.items()], "reason": "椅子只有两把"}])
        self.assertNotIn(everyone, told)
        self.assertEqual(max(list(row.values()).count("坐") for row in told), 2, "两个人坐照常排")
        self.assertIn(everyone, self.taken(space))


class PremiseTest(unittest.TestCase):
    """要解除一条前提的任务，不能再取仍在保留它的状态。"""

    space = {"结": ["前", "侧前", "后", "无"], "袖": ["卷", "放"]}
    kept = [pick("结", "前"), pick("结", "侧前")]

    def given(self, *ops, states=None, space=None, **extra):
        space = space or self.space
        found = rules({"甲": space}, shared_defaults=[{
            "id": "front", "text": "须在前面打结", "source": "model", "directions": ["甲"], "priority": 1, **({} if states is None else {"states": states})}], **extra)
        base = found["search_directions"][0]["operators"][0]
        found["search_directions"][0]["operators"] = [{**base, "op": op, **({"opens": "front"} if op == "Relax" else {})} for op in ops or ("Vary", "Relax")]
        return found

    def solve(self, given, chances=8, answer="confirmed", **changes):
        asked = spec(given, opportunities=chances, max_candidates=16, **changes)
        need, = plan(asked, given, {}, {"calls": 99}).needs
        return plan(asked, given, {}, {"calls": 99}, [{"question_id": need.id, "answer": answer, "by": need.answer_by, "basis": "看过"}])

    def ties(self, found, op):
        return {item.state for task in found.plan.tasks if task.operator == op for item in task.states if item.dimension == "结"}

    def test_the_states_that_keep_it_are_not_taken(self):
        given = self.given(states=self.kept)
        found = self.solve(given)
        self.assertEqual((self.ties(found, "Relax"), self.ties(found, "Vary")), ({"后", "无"}, {"前", "侧前", "后", "无"}), "不解除它的任务照旧")
        told = [item.reason for item in found.plan.excluded if item.operator == "Relax"]
        self.assertEqual(told, [f"结={state} 不能取：它仍保留要解除的前提“须在前面打结”。含它的 2 种组合不进备选" for state in ("侧前", "前")])
        self.assertEqual(found.plan.amounts.combinations, 8 + 4)
        self.assertEqual(self.ties(self.solve(self.given()), "Relax"), {"前", "侧前", "后", "无"}, "没有写的照旧，不猜")
        self.assertEqual(self.ties(self.solve(self.given(states=[])), "Relax"), {"前", "侧前", "后", "无"})

    def sealed(self, answer):
        """没有写 states 的矩阵：摘要、整份计划和每项任务的实发要求，合成一个摘要。"""
        given = self.given()
        found = self.solve(given, 6, answer)
        # 选行办法后来换过编号，只在组合多到要抽样、或备选装不下时取法不同，这里两样都没有。
        plan = dump(found) | {"plan": dump(found)["plan"] | {"algorithm": "spread/1+even/1+exhaustive/1+sha256-rank/1"}}
        # 指定了状态的任务后来多了一句“其余由你定”，别的字都没有变。
        return digest([parse(Matrix, given), plan, [tuple(line for line in brief(given, task) if line != REST) for task in found.plan.tasks]])[:16]

    def test_a_matrix_without_it_reads_exactly_as_before(self):
        """两个摘要是加这个字段之前的代码（8ce5365）算出来的。"""
        self.assertEqual({answer: self.sealed(answer) for answer in ("confirmed", "rejected")}, {"confirmed": "f55ad5c08a1f6d53", "rejected": "274a86174aabb507"})

    def test_what_only_it_could_reach_is_told(self):
        found = self.solve(self.given("Relax", states=self.kept))
        self.assertEqual({(item.state, item.kind) for item in found.plan.amounts.untried}, {("前", "infeasible"), ("侧前", "infeasible")})
        for item in found.plan.amounts.untried:
            self.assertIn("仍保留要解除的前提“须在前面打结”", item.reason)

    def test_nothing_left_to_take_is_not_done(self):
        every = [pick("结", state) for state in self.space["结"]]
        found = self.solve(self.given(states=every))
        self.assertEqual((found.status, self.ties(found, "Relax")), ("OK", set()))
        self.assertIn("仍保留要解除的前提", str([item for item in found.plan.excluded if item.operator == "Relax"]))
        asked = self.solve(self.given(states=every), required=[{"direction": "甲", "operator": "Relax"}])
        self.assertEqual(asked.status, "GAP")
        self.assertIn("仍保留要解除的前提", " ".join(asked.reasons))
        self.assertEqual(self.ties(self.solve(self.given(states=self.kept, settled=[pick("结", "前")])), "Relax"), set(), "本次已定下的就在保留它")

    def test_large_spaces_aliases_and_missing_states(self):
        wide = {**variables(8, 4), **self.space}
        self.assertEqual(self.ties(self.solve(self.given(states=self.kept, space=wide)), "Relax"), {"后", "无"}, "抽样时一样守住")
        given = self.given(states=[pick("结", "正中")])
        tie = next(item for item in given["dimensions"] if item["id"] == "结")
        tie["states"].append({"id": "正中", "text": "前 的样子", "same_as": "前"})
        self.assertNotIn("前", self.ties(self.solve(given), "Relax"), "等义的状态也算")
        lost = self.given(states=[pick("结", "没有")])
        found = plan(spec(lost, opportunities=4), lost, {}, {"calls": 99})
        self.assertEqual((found.status, {task.operator for task in found.plan.tasks}), ("OK", {"Vary"}))
        self.assertIn("由 结=没有 保留，这个状态不存在", str(found.plan.isolated))


class AmountsTest(unittest.TestCase):
    def test_the_numbers_are_told_apart(self):
        found = solve(rules({"甲": {"a": ["一", "二", "三"], "b": ["四", "五"]}}), 2).plan
        told = found.amounts
        self.assertEqual((told.variables, told.states, told.combinations, told.counted, told.opportunities, told.arranged), (2, 5, 6, True, 2, 2))
        self.assertEqual([(item.dimension, item.reason) for item in told.untried], [("a", "机会、方案份数已经用完")])

    def test_a_shortage_is_named_with_or_without_must_haves(self):
        """缺哪一项就说哪一项，没有写必保任务的也一样，不说成“单独都够”。"""
        given = rules({"甲": {"a": ["一", "二"]}})
        given["search_directions"][0]["operators"][0]["cost"] = {"打样": 2}
        for asked in ((), [must("甲", a="一")]):
            with self.subTest(asked):
                self.assertEqual(plan(spec(given, opportunities=1, required=asked), given, {}, {"calls": 9, "打样": 1}).reasons, ("打样至少需要 2，可用 1",))

    def test_what_blocked_a_state_is_named(self):
        given = rules({"甲": {"a": ["一", "二", "三"]}}, conflicts=[{"states": [pick("a", "三")], "reason": "本次不许"}])
        self.assertIn("本次不许", solve(given, 3).plan.amounts.untried[0].reason)
        given["search_directions"][0]["operators"][0]["cost"] = {"打样": 1}
        found = plan(spec(given, opportunities=5), given, {}, {"calls": 9, "打样": 1}).plan
        self.assertEqual({item.reason for item in found.amounts.untried if item.state == "二" or item.state == "一"}, {"打样已经用完"})
        given["search_directions"][0]["operators"][0].update(cost={}, outputs=2)
        self.assertEqual({item.reason for item in solve(given, 4, max_outputs=3).plan.amounts.untried if item.state != "三"}, {"方案份数已经用完"})

    def test_estimate_follows_states_not_combinations(self):
        given = rules({"甲": variables(3, 4), "乙": {"b": ["一", "二"]}, "丙": {}})
        self.assertEqual(wished(given)[0], 4 + 2 + 1 + 1)
        self.assertEqual(wished(given, (RequiredTask("丙"),) * 12, 0)[0], 12)
        self.assertIsNone(wished({**given, "search_directions": []}))


class EnoughTest(unittest.TestCase):
    """自动定几次机会：按做得成的状态试排，不按状态个数粗估。"""

    pairs = ("AW", "AX", "AY", "BZ", "CZ", "DZ")

    def four_by_four(self):
        """两个变量各四个状态，十六种组合里只有六种做得成。"""
        return rules({"甲": {"前": list("ABCD"), "后": list("WXYZ")}}, conflicts=[
            {"states": [pick("前", a), pick("后", b)], "reason": "合不到一起"} for a in "ABCD" for b in "WXYZ" if a + b not in self.pairs])

    def test_eight_states_in_six_workable_pairs_need_six(self):
        given = self.four_by_four()
        self.assertEqual(wished(given, (), 0)[0], 6)
        for chances in (6, 5, 4):
            with self.subTest(chances):
                best = max(len(set("".join(some))) for some in itertools.combinations(self.pairs, chances))
                self.assertEqual(best, {6: 8, 5: 7, 4: 6}[chances], "独立穷举")
                found = solve(given, chances)
                self.assertEqual((len(rows(found)), covered(found)[0]), (chances, best))
                left = found.plan.amounts.untried
                self.assertEqual((len(left), {item.kind for item in left}), (8 - best, {"chances"} if best < 8 else set()))

    def test_no_more_chances_when_the_rest_cannot_be_done(self):
        given = rules({"甲": {"a": ["一", "二", "三"]}}, conflicts=[{"states": [pick("a", "三")], "reason": "本次不许"}])
        self.assertEqual(wished(given, (), 0)[0], 3)
        (left,) = solve(given, 6).plan.amounts.untried
        self.assertEqual((left.state, left.kind, "本次不许" in left.reason), ("三", "infeasible", True))

    def test_each_reason_a_state_was_missed_is_counted_apart(self):
        """四类各造一例，数目与独立清点一致。"""
        def kinds(result):
            told = result.plan.amounts.untried
            every = {(name, state["id"]) for item in result_rules["dimensions"] for name, state in ((item["id"], state) for state in item.get("states", ()))}
            self.assertEqual({(item.dimension, item.state) for item in told}, every - {pair for row in picked(result) for pair in row})
            return Counter(item.kind for item in told)
        result_rules = rules({"甲": {"a": [f"{i:02}" for i in range(20)]}}, conflicts=[{"states": [pick("a", "19")], "reason": "本次不许"}])
        self.assertEqual(kinds(solve(result_rules, 4)), {"infeasible": 1, "unsampled": 19 - 12, "chances": 12 - 4})
        result_rules = rules({"甲": {"a": ["一", "二", "三"]}})
        result_rules["search_directions"][0]["operators"][0]["cost"] = {"打样": 1}
        self.assertEqual(kinds(plan(spec(result_rules, opportunities=3), result_rules, {}, {"calls": 9, "打样": 2})), {"resources": 1})

    def test_three_things_that_must_meet_are_asked_for_by_name(self):
        """两两搭配满分也会漏掉点名的三项组合。写成必保后每组都排到，两两搭配不下降。"""
        missed = 0
        for turn in range(20):
            space = variables(3, 3, f"组{turn}")
            asked = {name: states[1] for name, states in space.items()}
            wanted = tuple(sorted(asked.items()))
            plain, named = solve(rules({"甲": space}), 9), solve(rules({"甲": space}), 9, required=[must("甲", **asked)])
            missed += wanted not in picked(plain)
            self.assertIn(wanted, picked(named))
            self.assertEqual((covered(plain), covered(named)), ((9, 27), (9, 27)))
        self.assertGreater(missed, 0)

    def test_pairs_left_out_are_told(self):
        told = solve(rules({"甲": variables(2, 3)}), 4).plan.amounts
        self.assertEqual((told.pairs, told.paired, len(told.unpaired)), (9, 4, 5))


class WordsTest(unittest.TestCase):
    """任务要求里写什么。"""

    def given(self, **use):
        found = rules({"甲": {"松紧": ["松", "紧"]}, "乙": {"明暗": ["明", "暗"]}}, conflicts=[{"states": [pick("松紧", "松"), pick("明暗", "暗")], "reason": "会显得脏"}])
        found["relations"][0]["label"] = "轮廓关系"
        found["dimensions"][1].update(label="松紧程度", basis=[{"id": "K7", "text": "原文：松紧看外沿"}])
        found["search_directions"][0]["operators"][0].update(start="贴着走", **use)
        return found

    def task(self, given, state="松"):
        return next(task for task in solve(given, 4).plan.tasks if task.states[0].state == state)

    def test_a_task_carries_its_own_row_only(self):
        given = self.given()
        lines = brief(given, self.task(given))
        for line in ("改的关系：轮廓关系", "原来是：贴着走", "要变成：松紧程度——松 的样子", "专业依据（K7）：原文：松紧看外沿", "差别在这里观察：观察 甲",
                     "成立条件：“明暗——暗 的样子”、“松紧程度——松 的样子”不能同时成立，会显得脏"):
            self.assertIn(line, lines)
        self.assertNotIn("——紧 的样子", "\n".join(lines))
        self.assertNotIn("明 的样子", "\n".join(lines))

    def test_rules_that_touch_none_of_its_states_are_not_sent(self):
        """互斥和前置条件里，本行一个状态都没取到的不送。取到了一头、另一头本行已经取了别的状态的互斥，不会再犯，也不送。规划照样都守。"""
        given = self.given()
        given["dimensions"][1]["states"].append({"id": "半", "text": "半 的样子"})
        given["conflicts"].append({"states": [pick("松紧", "紧"), pick("明暗", "暗")], "reason": "紧的才怕暗"})
        given["conditions"] = [{"state": pick("松紧", "紧"), "needs": pick("明暗", "明"), "reason": "紧要靠明"}]
        given["search_directions"][0]["operators"][0]["varies"] = ["松紧", "明暗"]
        given["relations"][0]["dimensions"] = ["松紧", "明暗"]
        told = {}
        for task in solve(given, 6).plan.tasks:
            if task.direction == "甲":
                row = {item.dimension: item.state for item in task.states}
                told[row["松紧"], row["明暗"]] = sorted(line.rpartition("，")[2] for line in brief(given, task) if line.startswith("成立条件："))
        self.assertEqual(told, {("松", "明"): [], ("紧", "明"): ["紧要靠明"], ("半", "明"): [], ("半", "暗"): []})

    def test_a_clash_is_sent_only_while_it_can_still_happen(self):
        """另一头没有指定的照送。本次已经定成别的状态的不送。"""
        self.assertIn("会显得脏", str(brief(self.given(), self.task(self.given()))))
        given = {**self.given(), "settled": [pick("明暗", "明")]}
        given["search_directions"] = given["search_directions"][:1]
        self.assertNotIn("会显得脏", str(brief(given, self.task(given))))

    def test_what_the_creator_settles_alone_comes_with_its_rules(self):
        """没有指定的变量由创作者定，规划没有替他核过：他手里的变量之间还可能犯的互斥和前置条件都送到，各送一次。看不到的和不会犯的不送。"""
        def var(name, *states):
            return {"id": name, "type": "open", "states": [{"id": item, "text": item} for item in states]}

        def clash(*items, reason):
            return {"states": [pick(*item) for item in items], "reason": reason}

        def need(state, needs, reason):
            return {"state": pick(*state), "needs": pick(*needs), "reason": reason}
        given = rules({"甲": {"主": ["一", "二"]}, "乙": {"外": ["里", "表"]}})
        given["dimensions"] += [var("摆", "散", "齐"), var("袋", "两只", "一只"), var("定", "是", "否")]
        given["relations"][0]["dimensions"] = ["主", "摆", "袋", "定"]
        given["settled"] = [pick("定", "是")]
        given["conflicts"] = [
            clash(("摆", "齐"), ("袋", "两只"), reason="都由他定"), clash(("摆", "齐"), ("定", "是"), reason="另一头已定"), clash(("袋", "一只"), reason="本次不许"),
            clash(("摆", "齐"), ("定", "否"), reason="不会犯"), clash(("摆", "齐"), ("外", "表"), reason="看不到另一头"), clash(("主", "一"), ("摆", "齐"), reason="牵涉指定的")]
        given["conditions"] = [
            need(("摆", "散"), ("袋", "两只"), "要两只袋"), need(("摆", "散"), ("主", "二"), "另一头指定了"), need(("袋", "两只"), ("定", "是"), "已经满足"),
            need(("袋", "两只"), ("定", "否"), "已定成别的"), need(("袋", "两只"), ("外", "里"), "看不到要先有的")]

        def told(task):
            lines = brief(given, task)
            self.assertEqual(len(lines), len(set(lines)))
            return sorted(line for line in lines if line.startswith("- ")), sorted(line for line in lines if line.startswith("成立条件：")), lines.count(OPEN_RULES)
        both = [
            "- “摆——齐”、“袋——两只”不能同时成立，都由他定", "- “摆——齐”这次不能取，它与已定的“定——是”不能同时成立，另一头已定", "- “袋——一只”这次不能取，本次不许",
            "- “摆——散”要先有“袋——两只”，要两只袋", "- “袋——两只”这次不能取，它要先有“定——否”，而这一项已经定成别的，已定成别的"]
        one, two = (next(task for task in solve(given, 4).plan.tasks if pick("主", name) in dump(task).get("states", [])) for name in ("一", "二"))
        blocked = "- “摆——散”这次不能取，它要先有“主——二 的样子”，而这一项已经定成别的，另一头指定了"
        self.assertEqual(told(one), (sorted([*both, blocked]), ["成立条件：“主——一 的样子”、“摆——齐”不能同时成立，牵涉指定的"], 1))
        self.assertEqual(told(two), (sorted(both), [], 1))
        self.assertIn("差别在这里观察", brief(given, one)[-1])
        given["conflicts"], given["conditions"] = [], []
        self.assertEqual(told(one), ([], [], 0), "没有条件的一个字不多")

    def test_a_task_that_drops_a_premise_says_what_would_keep_it(self):
        """解除前提的任务：还在保留这条前提的状态，规划不取。变量留给创作者定时，要写明取不得。没有指定任何状态的任务也一样。"""
        given = rules({"甲": {"主": ["一", "二"], "搭": ["惯常", "别样"]}})
        given["shared_defaults"] = [{"id": "habit", "text": "照惯常搭", "source": "model", "directions": ["甲"], "states": [pick("搭", "惯常")]}]
        use = given["search_directions"][0]["operators"][0]
        use.update(op="Relax", opens="habit")
        for varies in (["主"], []):
            use["varies"] = varies
            asked = spec(given, opportunities=2)
            need, = plan(asked, given, {}, {"calls": 9}).needs
            made = plan(asked, given, {}, {"calls": 9}, [{"question_id": need.id, "answer": "confirmed", "by": need.answer_by, "basis": "不必要"}])
            for task in made.plan.tasks:
                self.assertIn("- “搭——惯常 的样子”这次不能取，它仍保留要解除的前提“照惯常搭”", brief(given, task))

    def parted(self, texts=("同一段话", "同一段话")):
        """两个方向的关系、操作、状态、范围都相同，只有想要的作用不同。"""
        given = rules({"甲": {"主": ["一"]}})
        given["relations"][0]["effects"] = [{"id": name, "text": f"{name} 的作用"} for name in ("省", "快", "稳")]
        first = given["search_directions"][0]
        first["operators"][0].update(text=texts[0], fills=[{"relation": "r_甲", "effect": "省"}])
        second = copy.deepcopy(first)
        second["id"] = "乙"
        second["operators"][0].update(text=texts[1], fills=[{"relation": "r_甲", "effect": "快"}])
        given["search_directions"].append(second)
        return given

    def test_two_named_for_different_effects_each_get_their_own(self):
        """用户分别点名、想要的作用又不同：各有一行，正文写明各自去试什么，声明次序不影响。没有都点名的、作用相同的，照旧归成一项。"""
        given, asked = self.parted(), [{"direction": "甲"}, {"direction": "乙"}]
        plain, = rows(solve(given, 4))
        self.assertEqual((plain.direction, plain.id), ("乙", number(plain)), "没有点名，只算一项")
        self.assertNotIn("去试的作用", str(brief(given, plain)))
        made = solve(given, 4, required=asked)
        found = {task.direction: task for task in rows(made)}
        self.assertEqual((set(found), len(made.plan.tasks), made.plan.excluded), ({"甲", "乙"}, 2, ()))
        self.assertEqual(len({task.id for task in found.values()}), 2)
        for name, effect in (("甲", "省"), ("乙", "快")):
            self.assertIn(f"这一项去试的作用：{effect} 的作用", brief(given, found[name]))
        turned = copy.deepcopy(given)
        turned["search_directions"].reverse()
        self.assertEqual({task.direction: task for task in rows(solve(turned, 4, required=asked[::-1]))}, found)
        # 只点名一个，也不会因为归并而排不上，仍只算一项。
        for name in ("甲", "乙"):
            self.assertEqual([task.direction for task in rows(solve(given, 4, required=[{"direction": name}]))], [name])
        # 作用相同，只是换个说法：照旧归并，两项都必保就排不全，写明怎么改。
        same = self.parted(("一种说法", "另一种说法"))
        same["search_directions"][1]["operators"][0]["fills"] = same["search_directions"][0]["operators"][0]["fills"]
        self.assertEqual(len(rows(solve(same, 4))), 1)
        stopped = solve(same, 4, required=asked)
        self.assertIsNone(stopped.plan)
        self.assertIn("若含义确有区别，请用参数或范围写明", str(stopped.reasons))

    def test_the_way_that_fits_the_limits_is_kept(self):
        """甲能改用要两份的做法配齐，也不把两项单份的先归并掉：哪种用得起，按真实限额去比。归并在先、不看限额，会把做得成的误报成缺。"""
        asked = [{"direction": "甲"}, {"direction": "乙"}]
        for turned in (False, True):
            given = self.parted()
            use = given["search_directions"][0]["operators"][0]
            given["search_directions"][0]["operators"].append({**copy.deepcopy(use), "op": "Invert", "outputs": 2})
            if turned:
                given["search_directions"].reverse()
            for limits in ({"opportunities": 2, "max_outputs": 2}, {"opportunities": 2, "max_outputs": 9}):
                asking = spec(given, required=asked, discovery=0, **limits)
                made = plan(asking, given, {}, {"calls": 2})
                self.assertEqual((made.status, {(task.direction, task.operator) for task in rows(made)}), ("OK", {("甲", "Vary"), ("乙", "Vary")}), made.reasons)
                short = plan(asking, given, {}, {"calls": 1})
                self.assertEqual(short.status, "GAP")
                self.assertIn("calls至少需要 2，可用 1", str(short.reasons))
            # 作用相同的拆写仍只算一项，要排全就得用两份的那种，限额不够照报。
            for item in given["search_directions"]:
                for use in item["operators"]:
                    use["fills"] = [{"relation": "r_甲", "effect": "省"}]
            self.assertEqual(len([task for task in solve(given, 4).plan.tasks if task.operator == "Vary" and task.direction != "open"]), 1)

    def test_too_few_candidates_for_the_musts_stops_everything(self):
        """备选上限装不下必保任务，不是资料坏了：不论能不能分开交都先停，写明上限、要几行、怎样改。照着改就排得上。"""
        given = rules({"甲": {"主": ["一", "二"]}, "乙": {"外": ["里", "表"]}})
        for asked in ([{"direction": "甲"}, {"direction": "乙"}], [{"direction": "甲", "states": [pick("主", name)]} for name in "一二"], [{"direction": "甲"}] * 2):
            for separate in (None, False, True):
                stopped = solve(given, 4, required=asked, max_candidates=1, separate=separate)
                self.assertEqual((stopped.status, stopped.plan, len(stopped.reasons)), ("GAP", None, 1))
                self.assertIn("是 1 行，做得成的必保任务有 2 项，各要一行，装不下。请在委托把它改到至少 2", stopped.reasons[0])
                made = solve(given, 4, required=asked, max_candidates=2, separate=separate)
                self.assertEqual((made.status, len(rows(made)), made.plan.unplanned), ("OK", 2, ()))
        # 真做不成的不占行：其余的照做，这一项记为缺口。
        given["conflicts"] = [{"states": [pick("主", "二")], "reason": "没有这种料"}]
        made = solve(given, 4, required=[{"direction": "甲", "states": [pick("主", "二")]}, {"direction": "乙"}], max_candidates=1, separate=True)
        self.assertEqual((made.status, [task.direction for task in rows(made)], len(made.plan.unplanned)), ("OK", ["乙"], 1))
        self.assertIn("没有这种料", made.plan.unplanned[0])

    def test_a_parted_task_stays_itself_under_a_lock(self):
        """分开的两项带上锁定仍是两项，解除之后编号换回来。普通任务的算法不变。"""
        given = self.parted()
        tasks = rows(solve(given, 4, required=[{"direction": "甲"}, {"direction": "乙"}]))
        held = [rebound(task, ("lock:r_甲:省",)) for task in tasks]
        self.assertEqual(len({task.id for task in (*tasks, *held)}), 4)
        self.assertEqual([rebound(task, ()) for task in held], tasks)
        plain, = rows(solve(given, 4))
        self.assertEqual(rebound(rebound(plain, ("lock:r_甲:省",)), ()), plain)

    def test_rules_reach_as_far_as_the_task_does(self):
        """随机穷举：范围是主关系加联动关系，连同已指定和已定下的，开放发现是全部变量。范围里还犯得着的条件恰好送一次，范围外的不送。应送的由逐一试遍专家的取法得出。"""
        dice, sent, linked, free_ones = random.Random(7), 0, 0, 0
        for _ in range(150):
            spaces = {f"方向{k}": {f"变量{k}{n}": [f"{k}{n}{state}" for state in "ab"] for n in range(2)} for k in range(3)}
            given = rules(spaces)
            table = {name: states for space in spaces.values() for name, states in space.items()}
            for item in given["search_directions"]:
                use = item["operators"][0]
                use["varies"] = use["varies"][:1]
                use["links"] = dice.sample([f"r_{name}" for name in spaces if name != item["id"]], dice.choice((0, 1)))
            fixed = {name: dice.choice(table[name]) for name in dice.sample(sorted(table), dice.choice((0, 1)))}
            given["settled"] = [pick(*item) for item in fixed.items()]
            every = [(one, other) for one, other in itertools.permutations(((name, state) for name in sorted(table) for state in table[name]), 2) if one[0] != other[0]]
            clashes, needs = dice.sample([pair for pair in every if pair[0] < pair[1]], 4), dice.sample(every, 3)
            given["conflicts"] = [{"states": [pick(*one), pick(*other)], "reason": f"互斥{n}号"} for n, (one, other) in enumerate(clashes)]
            given["conditions"] = [{"state": pick(*one), "needs": pick(*other), "reason": f"前置{n}号"} for n, (one, other) in enumerate(needs)]
            made = solve(given, 4, discovery=1)
            for task in rows(made) if made.plan else ():
                loose = task.direction == "open"
                held = {**fixed, **{item.dimension: item.state for item in task.states}}
                scope = set(table) if loose else {name for key in (task.relation, *task.links) for name in spaces[key.removeprefix("r_")]} | set(held)
                free = sorted(scope - set(held))
                tries = [{**held, **dict(zip(free, taken))} for taken in itertools.product(*(table[name] for name in free))]
                mine = {(item.dimension, item.state) for item in task.states}
                due = {f"互斥{n}号" for n, pair in enumerate(clashes) if {name for name, _ in pair} <= scope and not mine & set(pair)
                       and any(all(row[name] == state for name, state in pair) for row in tries)}
                due |= {f"前置{n}号" for n, (one, other) in enumerate(needs) if {one[0], other[0]} <= scope and one not in mine
                        and any(row[one[0]] == one[1] and row[other[0]] != other[1] for row in tries)}
                told = Counter(line.rpartition("，")[2] for line in brief(given, task) if line.startswith("- "))
                self.assertEqual(told, Counter(due))
                self.assertEqual([brief(given, task).count(words) for words in (OPEN_RULES, IF_USED)], [int(bool(due) and not loose), int(bool(due) and loose)])
                sent, linked, free_ones = sent + len(due), linked + bool(due and task.links), free_ones + bool(due and loose)
        self.assertGreater(min(sent, linked, free_ones), 50, "样本里要真有该送的")

    def test_open_discovery_is_told_what_cannot_go_together(self):
        """开放发现也可能用到已列的做法：限制都送到，写明只在用到时才须守住。不附专业资料，不列各变量的状态。没有限制的一字不多。"""
        given = self.given()
        task = next(task for task in rows(solve(given, 4, discovery=1)) if task.direction == "open")
        lines = brief(given, task)
        self.assertEqual([line for line in lines if line.startswith("- ")], ["- “明暗——暗 的样子”、“松紧程度——松 的样子”不能同时成立，会显得脏"])
        self.assertEqual((lines.count(IF_USED), OPEN_RULES in lines, "原文：" in str(lines), "——紧 的样子" in str(lines)), (1, False, False, False))
        plain = {name: value for name, value in given.items() if name != "conflicts"}
        self.assertEqual(brief(plain, task), tuple(line for line in lines if line != IF_USED and not line.startswith("- ")))

    def test_what_is_not_named_is_left_to_the_creator_with_its_material(self):
        """只指定关键变量：其余写明由创作者定，专业原文照样附上，标明没有指定状态。一个都没有指定的，整项关系的原文都附上。"""
        given = self.given()
        given["relations"][0]["dimensions"] = ["松紧", "明暗", "层次", "远近"]
        given["dimensions"][2]["basis"] = [{"id": "K8", "text": "原文：明暗看交界"}, {"id": "K7", "text": "原文：松紧看外沿"}]
        given["dimensions"] += [{"id": "层次", "type": "open", "label": "层次多少", "found": "委托提到", "states": [{"id": name, "text": name} for name in ("单", "叠")]},
                                {"id": "远近", "type": "open", "basis": [{"id": "K9", "text": "原文：远近"}], "states": [{"id": name, "text": name} for name in ("远", "近")]}]
        given["settled"] = [pick("远近", "近")]
        task = self.task(given)
        self.assertEqual(left(given, task), ("层次", "明暗"), "已经定下的不算")
        lines = brief(given, task)
        self.assertEqual([line for line in lines if line.startswith(LOOSE)], [f"{LOOSE}：“层次多少”是本次新发现的，依据：委托提到", f"{LOOSE}（K8）：原文：明暗看交界"])
        self.assertEqual((lines.count(REST), str(lines).count("原文：松紧看外沿")), (1, 1), "同一条原文只附一次")
        self.assertLess(lines.index("要变成：松紧程度——松 的样子"), lines.index(REST))
        self.assertNotIn("要变成：明暗", str(lines))
        given["search_directions"][0]["operators"][0]["varies"] = []
        bare = next(task for task in solve(given, 4).plan.tasks if task.direction == "甲")
        self.assertEqual((bare.states, set(left(given, bare))), ((), {"松紧", "明暗", "层次"}))
        told = brief(given, bare)
        self.assertEqual((told.count(WIDE), told.count(REST), [line for line in told if line.startswith("要变成")]), (1, 0, []))
        for words in ("原文：松紧看外沿", "原文：明暗看交界", "“层次多少”是本次新发现的"):
            self.assertEqual(str(told).count(words), 1)
        self.assertNotIn("原文：远近", str(told), "已经定下的，不当成留给创作者定的")

    def test_a_source_shared_by_several_variables_is_sent_once(self):
        """三个变量共用一条原文，其中一个没有指定：只附一次，分开写明哪两个是指定的、哪一个没有指定。两个编号引的是同一段的也只附一次，两个编号都写。不同的原文一条不少，同号不同文的也算不同。"""
        given = self.given(varies=["松紧", "明暗"])
        shared = {"id": "K7", "text": "原文：松紧看外沿"}
        given["relations"][0]["dimensions"] = ["松紧", "明暗", "层次"]
        given["dimensions"][2]["basis"] = [shared, {"id": "K8", "text": "原文：明暗看交界"}, {"id": "K7", "text": "原文：同号的另一段"}]
        given["dimensions"].append({"id": "层次", "type": "open", "label": "层次多少", "basis": [{"id": "K9", "text": "原文：层次看重叠"}, {"id": "K10", "text": "原文：层次看重叠"}, shared],
                                    "states": [{"id": name, "text": name} for name in ("单", "叠")]})
        lines = [line for line in brief(given, next(task for task in solve(given, 4).plan.tasks if task.direction == "甲")) if "原文：" in line]
        self.assertEqual(sorted(lines), sorted([
            "专业依据（K7，用于指定的“明暗”、“松紧程度”；“层次多少”没有指定状态，只作参考资料）：原文：松紧看外沿", "专业依据（K8）：原文：明暗看交界", "专业依据（K7）：原文：同号的另一段",
            f"{LOOSE}（K9、K10）：原文：层次看重叠"]))
        # 都指定了，或都没有指定的，不必分开写。
        for varies, told in ((["松紧", "明暗", "层次"], "专业依据（K7，用于“层次多少”、“明暗”、“松紧程度”）"), (["另一项"], f"{LOOSE}（K7，用于“明暗”、“层次多少”、“松紧程度”）")):
            again = copy.deepcopy(given)
            again["dimensions"].append({"id": "另一项", "type": "open", "states": [{"id": name, "text": name} for name in "甲乙"]})
            again["relations"][0]["dimensions"].append("另一项")
            again["search_directions"][0]["operators"][0]["varies"] = varies
            found, = [line for line in brief(again, next(task for task in solve(again, 4).plan.tasks if task.direction == "甲")) if line.endswith("原文：松紧看外沿")]
            self.assertEqual((found.partition("，用于")[0], sorted(found.partition("，用于")[2].partition("）")[0].split("、"))),
                             (told.partition("，用于")[0], sorted(told.partition("，用于")[2].rstrip("）").split("、"))))

    def test_inverting_reads_differently_from_varying(self):
        vary_, invert = self.given(), self.given(op="Invert")
        one, two = brief(vary_, self.task(vary_)), brief(invert, self.task(invert))
        self.assertEqual([(a, b) for a, b in zip(one, two) if a != b], [
            ("操作：变化", "操作：反转"),
            (f"这种操作要做到：{MEANS['Vary']}", f"这种操作要做到：{MEANS['Invert']}")])
        self.assertNotEqual(self.task(vary_).id, self.task(invert).id)
        moved = self.given()
        moved["search_directions"][0]["operators"][0]["start"] = "完全放开"
        self.assertNotEqual(self.task(moved).id, self.task(vary_).id, "原来的样子不同，就不是同一项任务")

    def test_old_tasks_keep_their_words_and_numbers(self):
        given = matrix([direction("a", vary(parameters={"viewpoint": ["远"]}))])
        (task,) = solve(given, 1).plan.tasks
        self.assertEqual(brief(given, task), ("本次任务：任务", "操作：变化", "作用范围：整身", "视角：远", "差别在这里观察：观察 r_a"))
        self.assertFalse({"states", "start"} & set(dump(task)))
        self.assertFalse({"states"} & set(dump(spec(given, required=[{"direction": "a"}]))["required"][0]))


class SealedBeforeTest(unittest.TestCase):
    def test_a_plan_sealed_by_the_old_way_is_read_the_old_way(self):
        """旧版封存的计划要改派时，备选按旧版的办法取，用户同意的那一项不会变成别的。"""
        given = matrix([direction("a", vary(parameters={"viewpoint": list("一二三四"), "radicality": list("五六七八")}))])
        asked = spec(given, max_candidates=5)
        old = propose(asked, normalize(parse(Matrix, given)), Answers("主责", ()), ("a",), first=True).tasks
        values = sorted("一二三四"), sorted("五六七八")
        self.assertEqual({(t.parameters["radicality"], t.parameters["viewpoint"]) for t in old}, set(itertools.islice(itertools.product(values[1], values[0]), 5)))
        self.assertNotEqual({task.id for task in old}, {task.id for task in solve(given, 2, max_candidates=5).plan.tasks})
        self.assertNotEqual(solve(given, 2).plan.algorithm, FIRST)

    def test_a_sealed_plan_without_the_new_parts_reads_back_unchanged(self):
        given = matrix([direction("a", vary())])
        plain = {name: item for name, item in dump(solve(given, 1).plan).items() if name not in ("amounts", "isolated")}
        self.assertEqual(digest(parse(TaskPlan, plain)), digest(plain))


if __name__ == "__main__":
    unittest.main()
