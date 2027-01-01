"""开放发现：占原预算，矩阵不变，新关系只在本次使用。"""

import copy
import unittest

from support import Desk, chosen, direction, matrix, reasons, review_rules, shown, spec, vary

from cie import plan
from contracts.search import OPEN, UNSPECIFIED

WAY = {"op": "Reframe", "text": "从照看孩子的人的视角重看这件衣服", "scope": "使用过程", "observe": "单手能否完成"}
NEW = {"relation": "单手开合", "subject": "抱着孩子的人", "effect": "腾出一只手", "where": "门襟与右手"}


def rules(*names, **extra):
    return {**matrix([direction(name, vary(f"{name} 任务")) for name in names]), **extra}


def solve(given, resources=None, **changes):
    return plan(spec(given, **changes), given, {}, {"calls": 99, **(resources or {})})


class ReserveTest(unittest.TestCase):
    def test_reserved_chances_come_out_of_the_same_budget(self):
        given = rules("a", "b", "c")
        before = copy.deepcopy(given)
        full, some = solve(given, opportunities=3), solve(given, opportunities=3, discovery=1)
        self.assertEqual((len(full.plan.rows), len(some.plan.rows)), (3, 3))
        last = some.plan.rows[-1]
        free = next(task for task in some.plan.tasks if task.id == last.task_id)
        self.assertEqual((free.direction, free.relation, free.operator, free.parameters, last.opportunity), (OPEN, OPEN, UNSPECIFIED, {}, "o3"))
        self.assertEqual(sum(name != OPEN for name, _ in chosen(some)), 2)
        self.assertEqual((given, some.plan.matrix_ref), (before, full.plan.matrix_ref))

    def test_no_reservation_changes_nothing(self):
        given = rules("a", "b")
        self.assertNotIn(OPEN, {name for name, _ in chosen(solve(given, opportunities=2))})
        self.assertEqual(solve(given, opportunities=2, discovery=0), solve(given, opportunities=2))

    def test_declared_ways_go_first_and_input_order_does_not_matter(self):
        other = {**WAY, "text": "借用雨具的收纳", "op": "Transfer"}
        one, two = (rules("a", "b", discovery=ways) for ways in ([WAY, other], [other, WAY]))
        picked = []
        for given in (one, two):
            found = solve(given, opportunities=3, discovery=1).plan
            task, = (task for task in found.tasks if task.direction == OPEN)
            picked.append(task)
            self.assertEqual(task.observe, WAY["observe"])
        self.assertEqual(picked[0], picked[1])
        every = [task for task in solve(one, opportunities=4, discovery=3).plan.tasks if task.direction == OPEN]
        self.assertEqual(sorted(task.operator for task in every), ["Reframe", "Transfer", UNSPECIFIED])

    def test_what_does_not_fit_is_a_gap_not_a_silent_cut(self):
        given = rules("a", "b")
        must = [{"direction": "a"}, {"direction": "b"}]
        full = solve(given, opportunities=2, required=must, discovery=1)
        self.assertEqual((full.status, full.reasons[0], full.reasons[-1]), ("GAP", "机会至少需要 2，可用 1", "其中已为开放发现预留 1 次"))
        poor = solve(rules("a", discovery=[{**WAY, "cost": {"fee": 5}}]), {"fee": 3}, discovery=1)
        self.assertEqual((poor.status, poor.reasons[0]), ("GAP", "fee不够留给开放发现：需要 5，可用 3"))
        many = solve(given, opportunities=4, discovery=2)
        self.assertEqual((many.status, "最多预留 1 次" in many.reasons[0]), ("INVALID_INPUT", True))

    def test_an_unwritten_reservation_gives_way_to_what_is_required(self):
        """没有写明次数的，按必保任务实际占用的机会、份数和资源（连同出图）判断。写明的照办，放不下就报缺口。"""
        double = {**vary("a 任务"), "outputs": 2}
        plain, two = rules("a", "b", "c"), {**matrix([direction("a", double), direction("b", vary("b 任务"))])}
        costly = {**matrix([direction("a", {**vary("a 任务"), "cost": {"fee": 2}}), direction("b", vary("b 任务"))]), "discovery": [{**WAY, "cost": {"fee": 2}}]}
        seen = {**review_rules("preview", relations=("a", "b")), "views": [{"id": "v", "text": "全身"}]}
        for item in seen["relations"]:
            item["views"] = ["v"]
        must = [{"direction": "a"}]
        for name, given, left, changes, expected in (
            ("有余量", plain, {}, {"opportunities": 3, "required": must}, 1), ("机会占满", plain, {}, {"opportunities": 1, "required": must}, 0),
            ("总共一次", plain, {}, {"opportunities": 1}, 0), ("一项就占满份数", two, {}, {"opportunities": 2, "max_outputs": 2, "required": must}, 0),
            ("份数还有余", two, {}, {"opportunities": 3, "max_outputs": 3, "required": must}, 1),
            ("资源只够必保", costly, {"fee": 3}, {"opportunities": 3, "required": must}, 0), ("资源都够", costly, {"fee": 4}, {"opportunities": 3, "required": must}, 1),
            ("图只够必保", seen, {"images": 1}, {"opportunities": 3, "required": must}, 0), ("图都够", seen, {"images": 2}, {"opportunities": 3, "required": must}, 1)):
            with self.subTest(name):
                found = solve(given, left, discovery=1, discovery_spare=True, **changes)
                self.assertEqual(found.status, "OK", found.reasons)
                self.assertEqual(sum(direction == OPEN for direction, _ in chosen(found)), expected)
        self.assertEqual(solve(two, opportunities=2, max_outputs=2, required=must, discovery=1).status, "GAP")
        self.assertEqual(solve(two, opportunities=2, max_outputs=2, required=must).status, "OK")

    def test_every_chance_may_go_to_discovery_when_asked(self):
        given = rules("a", "b", discovery=[WAY])
        found = solve(given, opportunities=2, discovery=2)
        self.assertEqual((found.status, [name for name, _ in chosen(found)]), ("OK", [OPEN, OPEN]), found.reasons)
        self.assertEqual(solve(given, opportunities=2, discovery=2, mode="FEEDBACK_REASSIGN", **{"wanted": [], "wait_s": 1}).status, "INVALID_INPUT")
        for changes in ({"opportunities": 1}, {"opportunities": 2, "required": [{"direction": "a"}]}, {"opportunities": 2, "max_outputs": 1}):
            with self.subTest(changes):
                self.assertEqual(solve(given, discovery=2, **changes).status, "GAP")
        self.assertEqual(solve(given, {"calls": 1}, opportunities=2, discovery=2).status, "GAP")

    def test_the_same_way_declared_twice_is_one_task(self):
        """含义相同的归并，不重复占机会。份数、资源、机制或观察点不同的自相矛盾，规划前就拒绝。"""
        other = {**WAY, "op": "Transfer", "text": "借用雨具的收纳"}
        found = solve(rules("a", discovery=[WAY, {**WAY, "label": "另一个名字"}, other]), opportunities=4, discovery=3)
        opened = [row.task_id for row in found.plan.rows if next(t for t in found.plan.tasks if t.id == row.task_id).direction == OPEN]
        self.assertEqual((len(opened), len(set(opened))), (3, 3))
        self.assertEqual(solve(rules("a", discovery=[WAY, WAY]), opportunities=4, discovery=3).status, "INVALID_INPUT", "只有两种不同的做法")
        for change in ({"outputs": 2}, {"cost": {"fee": 1}}, {"mechanism": "视角"}, {"observe": "看背面"}):
            with self.subTest(change):
                wrong = solve(rules("a", discovery=[WAY, {**WAY, **change}]), discovery=1)
                self.assertEqual((wrong.status, "含义相同的做法" in wrong.reasons[0]), ("INVALID_INPUT", True), wrong.reasons)
        apart = solve(rules("a", discovery=[WAY, {**WAY, "scope": "收纳", "outputs": 2}]), opportunities=4, discovery=2)
        self.assertEqual(apart.status, "OK", "用范围写明了区别")

    def test_bad_declarations_are_refused(self):
        for message, way in {
            "须在 observe 写明": {key: value for key, value in WAY.items() if key != "observe"},
            "不能用 Relax": {**WAY, "op": "Relax", "opens": "x"}, "每个参数只写一个取值": {**WAY, "parameters": {"viewpoint": ["甲", "乙"]}},
        }.items():
            with self.subTest(message):
                found = solve(rules("a", discovery=[way]))
                self.assertEqual((found.status, message in found.reasons[0]), ("INVALID_INPUT", True), found.reasons)
        named = solve(rules(OPEN, discovery=[WAY]))
        self.assertIn("留给开放发现", named.reasons[0])


class FoundTest(unittest.TestCase):
    """丙出自开放发现，甲、乙是普通任务。"""

    def desk(self, new=NEW, **changes):
        works = {
            "甲": {"task": ("ra", "Vary"), "effects": {"ra": "e1"}}, "乙": {"task": ("rb", "Vary"), "effects": {"rb": "e1"}},
            "丙": {"task": (OPEN, UNSPECIFIED), "effects": {}, "discovery": new, **changes}}
        return Desk(works, opportunities=3, discovery=1, required=[{"direction": "ra", "operator": "Vary"}, {"direction": "rb", "operator": "Vary"}])

    def test_a_confirmed_discovery_competes_without_touching_the_matrix(self):
        desk = self.desk()
        listed = desk.deliver()
        found = next(item.discovery for item in desk.observe().features if item.candidate == "丙")
        self.assertIn(("丙", [(found.id, 1, ())]), shown(listed))
        self.assertEqual({item.direction for item in listed.delivery.directions}, {"看ra", "看rb", found.id})
        self.assertIn(NEW["relation"], next(item.label for item in listed.delivery.directions if item.direction == found.id))
        self.assertEqual((found.source, found.level, found.id[:2]), ("free", "confirmed", "N-"))
        self.assertNotIn("discovery", desk.rules)

    def test_no_discovery_is_a_valid_result(self):
        desk = self.desk(new=None)
        self.assertEqual({item.direction for item in desk.deliver().delivery.directions}, {"看ra", "看rb"})
        self.assertIn("开放发现这次没有得到新关系，属于允许的结果，不因此加跑", [item.reason for item in desk.follow().actions])

    def test_open_chances_are_not_counted_as_a_direction(self):
        found = self.desk().follow().coverage
        self.assertEqual((found.planned, found.attempted), (3, ("ra", "rb")))

    def test_quality_still_decides(self):
        listed = self.desk(verdict="rejected").deliver()
        self.assertNotIn("丙", [name for name, _ in shown(listed)])
        self.assertIn("未达底线", next(held["丙"] for held in reasons(listed).values() if "丙" in held))

    def test_any_task_may_find_something_and_it_is_not_merged_away(self):
        """两案的已列作用完全相同，其中一案另有对方没有做到的新关系，就不再问能否互换。"""
        works = {"甲": {"effects": {"ra": "e1"}}, "乙": {"task": ("ra", "Invert"), "effects": {"ra": "e1"}}}
        plain, found = Desk(works), Desk({**works, "乙": {**works["乙"], "discovery": NEW}})
        plain.deliver(), found.deliver()
        self.assertIn("interchange", [kind for kind, _ in plain.asked])
        self.assertNotIn("interchange", [kind for kind, _ in found.asked])
        self.assertEqual(next(item.discovery.source for item in found.observe().features if item.discovery), "natural")

    def test_claims_without_pictures_stay_claims(self):
        desk = Desk({"甲": {"effects": {"ra": "e1"}, "discovery": NEW}}, rules=review_rules("preview"))
        self.assertEqual(desk.observe().features[0].discovery.level, "claimed")
        self.assertIn("只有文字主张", " ".join(item.reason for item in desk.follow().actions))

    def test_changing_the_discovery_asks_for_a_new_appraisal(self):
        one, two = self.desk(), self.desk(new={**NEW, "effect": "两只手都空出来"})
        ids = [{v.candidate: v.premise for v in desk.observe().verdicts} for desk in (one, two)]
        self.assertNotEqual(ids[0]["丙"], ids[1]["丙"])
        self.assertEqual(ids[0]["甲"], ids[1]["甲"])

    def test_promised_effects_decide_what_the_end_says(self):
        """写明需要什么，处理完就按它说够不够。没有写的照旧不报充分。"""
        for wanted, words in (([], "没有预先约定所需作用"), ([{"relation": "ra", "effect": "e1"}], "都已有合格选择"),
                              ([{"relation": "ra", "effect": "e2"}], "还缺：ra=e2")):
            desk = Desk({"甲": {"effects": {"ra": "e1"}}}, wanted=wanted, opportunities=1)
            self.assertIn(words, desk.follow().actions[0].reason)


if __name__ == "__main__":
    unittest.main()
