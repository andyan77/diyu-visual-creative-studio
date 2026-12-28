"""专业变量、分散取行、互斥与前置条件：算得对，与名字、次序、拆法无关。变量都是编造的。"""

import copy
import itertools
import time
import unittest
from collections import Counter

from support import direction, matrix, spec, vary

from cie import brief, plan, wished
from cie.matrix import normalize
from cie.planning import FIRST
from cie.questions import Answers
from cie.tasks import propose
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


class AmountsTest(unittest.TestCase):
    def test_the_numbers_are_told_apart(self):
        found = solve(rules({"甲": {"a": ["一", "二", "三"], "b": ["四", "五"]}}), 2).plan
        told = found.amounts
        self.assertEqual((told.variables, told.states, told.combinations, told.counted, told.opportunities, told.arranged), (2, 5, 6, True, 2, 2))
        self.assertEqual([(item.dimension, item.reason) for item in told.untried], [("a", "机会、方案份数已经用完")])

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

    def test_inverting_reads_differently_from_varying(self):
        vary_, invert = self.given(), self.given(op="Invert")
        one, two = brief(vary_, self.task(vary_)), brief(invert, self.task(invert))
        self.assertEqual([(a, b) for a, b in zip(one, two) if a != b], [
            ("操作：变化", "操作：反转"),
            ("这种操作要做到：改变取值、程度或配置，主次和因果的方向不变", "这种操作要做到：把原来的主次、因果假设或方向对调过来，只换程度不算")])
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
