"""局部隔离：资料或矩阵的一处坏了，只停用到它的部分，写明真实原因，其余照常。判断不了影响范围的整份不收。"""

import copy
import unittest

from support import Desk, chosen, direction, matrix, review_rules, shown, spec, vary

from cie import deliver, plan, usable


def solve(given, chances=4, **changes):
    return plan(spec(given, opportunities=chances, **changes), given, {}, {"calls": 99, "images": 99})


def told(result):
    return {item.part: item.reason for item in result.plan.isolated}


def without(given, *relations):
    """停用几项关系，引用它们的地方都留着不删。"""
    found = copy.deepcopy(given)
    found["relations"] = [item for item in found["relations"] if item["id"] not in relations]
    return found


class SearchTest(unittest.TestCase):
    def given(self):
        return matrix([direction("a", vary(), {"op": "Invert", "text": "反", "scope": "整身"}), direction("b", vary())])

    def test_only_what_uses_the_broken_part_stops(self):
        cases = {}
        for name in ("未知类型", "视图没了", "关系没了", "维度没了", "未知操作", "未知参数", "联动没了", "前提没了", "变量没了", "变量没有状态"):
            cases[name] = self.given()
        odd = {**vary("怪"), "op": "Dream"}
        cases["未知类型"]["dimensions"][1]["type"] = "hologram"
        cases["视图没了"]["relations"][1].update(views=["没有"], effects=[{"id": "e", "text": "e"}])
        cases["关系没了"]["relations"].pop()
        cases["维度没了"]["dimensions"].pop()
        cases["未知操作"]["search_directions"][1]["operators"] = [odd]
        cases["未知参数"]["search_directions"][1]["operators"] = [vary(parameters={"taste": ["浓"]})]
        cases["联动没了"]["search_directions"][1]["operators"] = [vary(links=["没有"])]
        cases["前提没了"]["search_directions"][1]["operators"] = [{**vary(), "op": "Relax", "opens": "没有"}]
        cases["变量没了"]["search_directions"][1]["operators"] = [vary(varies=["没有"])]
        cases["变量没有状态"]["search_directions"][1]["operators"] = [vary(varies=["d_r_b"])]
        for name, given in cases.items():
            with self.subTest(name):
                found = solve(given)
                self.assertEqual((found.status, chosen(found)), ("OK", {("a", "Vary"), ("a", "Invert")}), found.reasons)
                self.assertIn("搜索方向 b", told(found))
                refused = solve(given, required=[{"direction": "b"}])
                self.assertIsNone(refused.plan)
                self.assertIn(told(found)["搜索方向 b"], refused.reasons[0], "写隔离的真实原因")
                self.assertNotIn("引用了不存在的方向", refused.reasons[0])
                self.assertEqual(refused.status, "UNSUPPORTED" if name.startswith("未知") else "INVALID_INPUT")
                given["search_directions"].pop(0)
                self.assertIsNone(solve(given).plan, "一个方向也不剩")

    def test_one_bad_operation_leaves_the_others(self):
        given = self.given()
        given["search_directions"][0]["operators"].append({**vary("怪"), "op": "Dream"})
        found = solve(given)
        self.assertEqual((chosen(found), list(told(found))), ({("a", "Vary"), ("a", "Invert"), ("b", "Vary")}, ["搜索方向 a 的 Dream"]))
        refused = solve(given, required=[{"direction": "a", "operator": "Dream"}])
        self.assertIn("必保任务 a 的 Dream 做不了：搜索方向 a 的 Dream 不是本版支持的操作", refused.reasons[0])
        self.assertEqual(solve(given, required=[{"direction": "a"}]).status, "OK", "没有点名操作的，用别的也算")

    def test_a_default_shared_with_a_broken_direction_still_applies(self):
        given = self.given()
        given["shared_defaults"] = [{"id": "旧", "text": "照旧", "source": "professional", "directions": ["a", "b"]}]
        given["dimensions"][1]["type"] = "hologram"
        self.assertEqual({task.keeps for task in solve(given).plan.tasks}, {("旧",)})

    def test_whole_matrix_is_refused_when_the_reach_is_unknown(self):
        twice = self.given()
        twice["dimensions"].append(twice["dimensions"][0])
        self.assertIn("标识重复", solve(twice).reasons[0])
        self.assertEqual(plan(spec(self.given()), {**self.given(), "schema": "matrix/9"}, {}, {}).status, "INVALID_INPUT")

    def test_rules_with_broken_references_err_on_the_safe_side(self):
        def pick(name, state):
            return {"dimension": name, "state": state}
        given = matrix([direction("a", vary(varies=["甲"]))], relations=[{"id": "r_a", "dimensions": ["甲"], "observe": "看"}], dimensions=[
            {"id": name, "type": "open", "states": [{"id": f"{name}{i}", "text": f"{name}{i}"} for i in (1, 2)]} for name in "甲乙"])
        for change, left, words in (
            ({"conditions": [{"state": pick("甲", "甲1"), "needs": pick("丙", "丙1"), "reason": "靠丙"}]}, {"甲2"}, "不存在，取 甲=甲1 的组合都不采用"),
            ({"conditions": [{"state": pick("丙", "丙1"), "needs": pick("甲", "甲1"), "reason": "靠甲"}]}, {"甲1", "甲2"}, "用不到这一条"),
            ({"conflicts": [{"states": [pick("甲", "甲1"), pick("丙", "丙1")], "reason": "相克"}]}, {"甲1", "甲2"}, "这种组合不会出现"),
            ({"conflicts": [{"states": [pick("甲", "甲1"), pick("乙", "写错")], "reason": "相克"}]}, {"甲2"}, "说不清和什么互斥"),
        ):
            with self.subTest(words):
                found = solve({**given, **change})
                self.assertEqual({item.state for task in found.plan.tasks for item in task.states}, left)
                self.assertIn(words, " ".join(told(found).values()))
        unclear = copy.deepcopy(given)
        unclear["dimensions"][0]["states"].append({"id": "甲3", "text": "三", "same_as": "没有"})
        found = solve(unclear)
        self.assertEqual(({item.state for task in found.plan.tasks for item in task.states}, list(told(found))), ({"甲1", "甲2"}, ["状态 甲=甲3"]))


class DeliveryTest(unittest.TestCase):
    """交付方向自己断链，或它的上级、下级断链。ra 好用，rb 被停用。"""

    works = {"甲": {"effects": {"ra": "e1"}}}

    def given(self, *directions):
        return without(review_rules(delivery=[
            {"id": name, "level": level, "relations": list(relations), **({"parent": parent} if parent else {})} for name, level, relations, parent in directions]), "rb")

    def listed(self, given, **policy):
        """（清单上的方向 → 展示的候选，计划）。"""
        desk = Desk(self.works, given, required=[{"direction": "ra", "operator": "Vary"}])
        found = desk.deliver(**policy)
        self.assertEqual(found.status, "OK", found.reasons)
        return {item.direction: item.shown for item in found.delivery.directions}, desk.plan

    def test_a_broken_direction_does_not_stop_another(self):
        given = self.given(("整", "L2", ["ra"], None), ("袖", "L2", ["rb"], None))
        seen, planned = self.listed(given)
        self.assertEqual(seen, {"整": ("甲",)})
        self.assertEqual({item.part for item in planned.isolated}, {"搜索方向 rb", "交付方向 袖"})
        self.assertEqual({task.direction for task in planned.tasks}, {"ra"})
        asked = Desk(self.works, given, required=[{"direction": "ra", "operator": "Vary"}]).deliver(directions=["袖"])
        self.assertEqual(asked.status, "INVALID_INPUT")
        self.assertIn("交付方向 袖 这次用不了：交付方向 袖 引用了不存在的 rb", asked.reasons[0])

    def test_a_direction_that_lost_part_of_its_relations_keeps_the_rest(self):
        """整份只有一个交付方向，其中一项关系断了。另一项的任务是好的，不该因此整份失败。"""
        seen, planned = self.listed(self.given(("全部", "L2", ["ra", "rb"], None)))
        self.assertEqual(seen, {"全部": ("甲",)})
        reason = next(item.reason for item in planned.isolated if item.part == "交付方向 全部 里的 rb")
        self.assertIn("只按其余关系组织", reason)

    def test_children_go_with_their_broken_parent(self):
        """上级用不了的，下级一起隔离，写明真实原因。不挂在它下面的照常。"""
        given = self.given(("总", "L1", ["ra"], None), ("袖", "L2", ["rb"], "总"), ("腰", "L3", ["ra"], "袖"), ("领", "L2", ["ra"], None), ("口", "L3", ["ra"], "领"))
        seen, planned = self.listed(given, level="L3")
        self.assertEqual(set(seen), {"总", "口"})
        parts = {item.part: item.reason for item in planned.isolated}
        self.assertEqual(parts["交付方向 腰"], "上级 袖 用不了：交付方向 袖 引用了不存在的 rb")

    def test_a_level_whose_directions_are_all_broken_falls_back_to_the_one_above(self):
        """缺省按 L2 看。这一层的方向都断了，就看没有更细划分的上级，不报没有这一层。"""
        seen, _ = self.listed(self.given(("总", "L1", ["ra"], None), ("袖", "L2", ["rb"], "总")))
        self.assertEqual(seen, {"总": ("甲",)})

    def test_nothing_left_to_deliver_is_refused(self):
        given = self.given(("袖", "L2", ["rb"], None))
        found = solve(given)
        self.assertEqual((found.status, found.plan), ("INVALID_INPUT", None))
        self.assertIn("交付方向 袖 引用了不存在的 rb", found.reasons[0])

    def test_a_missing_parent_takes_only_its_own_branch(self):
        """上级不存在，它和它的下级隔离，独立的方向照常。一个也不剩才整份不收。"""
        given = self.given(("整", "L2", ["ra"], None), ("腰", "L2", ["ra"], "没有"), ("口", "L3", ["ra"], "腰"))
        seen, planned = self.listed(given)
        self.assertEqual(seen, {"整": ("甲",)})
        self.assertLessEqual({"交付方向 腰", "交付方向 口"}, {item.part for item in planned.isolated})
        found = solve(self.given(("腰", "L2", ["ra"], "没有"), ("口", "L3", ["ra"], "腰")))
        self.assertEqual((found.status, "交付方向 腰 引用了不存在的 没有" in found.reasons[0]), ("INVALID_INPUT", True))

    def test_asking_for_a_broken_direction_still_opens_the_others(self):
        given = self.given(("整", "L2", ["ra"], None), ("袖", "L2", ["rb"], None))
        self.assertEqual(self.listed(given, directions=["整", "袖"])[0], {"整": ("甲",)})

    def test_required_work_on_the_broken_side_stops(self):
        given = self.given(("整", "L2", ["ra"], None), ("袖", "L2", ["rb"], None))
        found = solve(given, required=[{"direction": "ra"}, {"direction": "rb"}])
        self.assertEqual((found.status, found.plan), ("INVALID_INPUT", None))
        self.assertIn("必保任务 rb 做不了：搜索方向 rb 引用了不存在的 rb", found.reasons[0])
        self.assertIn("没有写明各项能不能分开交", found.reasons[0])
        together = solve(given, required=[{"direction": "ra"}, {"direction": "rb"}], separate=False)
        self.assertEqual((together.status, "须一起成立" in together.reasons[0]), ("INVALID_INPUT", True))

    def test_what_can_be_delivered_apart_goes_on(self):
        """委托写明可以分开交：其余照常，缺的仍是必保缺口，不会变成可选。"""
        given = self.given(("整", "L2", ["ra"], None), ("袖", "L2", ["rb"], None))
        found = solve(given, required=[{"direction": "ra"}, {"direction": "rb"}], separate=True)
        self.assertEqual(found.status, "OK", found.reasons)
        self.assertEqual({task.direction for task in found.plan.tasks}, {"ra"})
        self.assertEqual(found.plan.unplanned, ("必保任务 rb 做不了：搜索方向 rb 引用了不存在的 rb",))
        self.assertEqual(solve(given, required=[{"direction": "ra"}, {"direction": "没有"}], separate=True).status, "INVALID_INPUT")

    def test_a_promised_effect_on_the_broken_side_stays_owed(self):
        """受损的是约定作用：其余照常，这一项一直记为还缺。"""
        given = self.given(("整", "L2", ["ra"], None), ("袖", "L2", ["rb"], None))
        desk = Desk(self.works, given, required=[{"direction": "ra", "operator": "Vary"}], wanted=[{"relation": "ra", "effect": "e1"}, {"relation": "rb", "effect": "e1"}])
        self.assertEqual([(item.relation, item.short) for item in desk.follow().due], [("ra", 0), ("rb", 1)])

    def test_unsupported_types_reach_delivery_the_same_way(self):
        given = review_rules()
        given["dimensions"][1]["type"] = "hologram"
        desk = Desk(self.works, given, required=[{"direction": "ra", "operator": "Vary"}])
        desk.relations = lambda: ["ra"]
        self.assertEqual({item.direction for item in desk.deliver().delivery.directions}, {"看ra"})
        self.assertIn("hologram", " ".join(item.reason for item in desk.plan.isolated))
        self.assertEqual([item.id for item in usable(given).relations], ["ra"])

    def test_restoring_the_matrix_restores_the_plan(self):
        whole = review_rules()
        first = solve(whole)
        self.assertNotEqual(solve(without(whole, "rb")).plan.rows, first.plan.rows)
        self.assertEqual(solve(copy.deepcopy(whole)), first)
        self.assertEqual(first.plan.isolated, ())


if __name__ == "__main__":
    unittest.main()
