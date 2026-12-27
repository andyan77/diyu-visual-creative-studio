"""C07、C08：四种覆盖、按作用查看、下一步建议。"""

import unittest
from dataclasses import replace

from support import Desk, at_level, permutations, review_rules

from cie import advance

A, B = ("ra", "Vary"), ("ra", "Invert")


def advice(result, *kinds):
    return [(a.kind, a.target, a.gap) for a in result.actions if not kinds or a.kind in kinds]


class CoverageTest(unittest.TestCase):
    def test_four_counts_are_separate(self):
        """架构第 3.4 节：三项均可见，两项尝试同一关系，两种作用，一种合格，依次为 3、1、2、1。"""
        found = Desk({
            "甲": {"task": A, "effects": {"ra": "e1"}},
            "乙": {"task": B, "effects": {"ra": "e2"}, "verdict": "rejected"},
            "丙": {"task": ("rb", "Vary"), "response": "none", "verdict": "pending"},
        }, opportunities=3).follow().coverage
        self.assertEqual((found.visible, len(found.attempted), found.effects["confirmed"], found.effective["confirmed"]), (3, 1, 2, 1))
        self.assertEqual((found.planned, found.sent, found.returned), (3, 3, 3))

    def test_replay_and_order_add_nothing(self):
        works = {
            "甲": {"task": A, "effects": {"ra": "e1"}}, "乙": {"task": B, "effects": {"ra": "e1"}},
            "丙": {"task": ("rb", "Vary"), "effects": {"rb": "e2"}, "response": "partial"},
        }
        first = Desk(works).follow()
        self.assertEqual(Desk(works).follow(twice=True), first)
        for order in permutations(works):
            self.assertEqual(Desk({name: works[name] for name in order}).follow().cells, first.cells)
        self.assertEqual(first.coverage.partly, ("rb",))

    def test_cells_keep_every_candidate_and_show_what_never_appeared(self):
        found = Desk({
            "甲": {"task": A, "effects": {"ra": "e1"}}, "乙": {"task": B, "effects": {"ra": "e1"}, "verdict": "rejected", "develop": "缺一项"},
            "丙": {"task": ("rb", "Vary"), "effects": {"ra": "e1"}, "verdict": "pending"},
            "丁": {"task": ("rb", "Invert"), "effects": {"ra": "e1"}, "verdict": "rejected"},
        }).follow().cells
        cells = {(c.relation, c.effect): c for c in found}
        cell = cells["ra", "e1"]
        self.assertEqual((cell.qualified, cell.leads, cell.pending, cell.rejected), (("甲",), ("乙",), ("丙",), ("丁",)))
        self.assertEqual((cells["ra", "e2"].level, cells["ra", "e2"].qualified), (None, ()))

    def test_replaced_candidate_no_longer_counts(self):
        """重出后换了候选：旧候选的特征和评价不再计入。"""
        desk = Desk({"甲": {"effects": {"ra": "e1"}}})
        result = desk.follow()
        place = {**next(item for item in desk.places() if item["candidates"]), "candidates": ["新"]}
        after = advance(result.state, {"progress": place})
        self.assertEqual((after.coverage.effects, dict(after.state.features)), ({"confirmed": 0, "claimed": 0}, {}))

    def test_verdict_falls_when_what_was_seen_is_corrected(self):
        """更正了作用或响应，旧合格判断不再计入，等新的判断。只换依据或重放不影响。"""
        desk = Desk({"甲": {"effects": {"ra": "e1"}}}, opportunities=1)
        begun, (seen,) = desk.follow(), desk.observe().features
        for same in (seen, replace(seen, basis="换一处引文")):
            self.assertEqual(advance(begun.state, {"feature": same}).coverage.effective["confirmed"], 1)
        moved = replace(seen, traits={**seen.traits, "ra": replace(seen.traits["ra"], effect="e3", text="ra 的 e3")})
        for changed in (moved, replace(seen, response="partial"), at_level([seen], 甲="claimed")[0]):
            after = advance(begun.state, {"feature": changed})
            self.assertEqual((dict(after.state.verdicts), sum(after.coverage.effective.values())), ({}, 0))
            self.assertIn("还有候选等主责判断", next(a for a in after.actions if a.kind == "stop").reason)

    def test_mixed_evidence_in_one_cell_counts_as_a_claim(self):
        """同一类作用下有确证也有文字主张时，按文字主张计，与谁编号在前无关。"""
        desk = Desk({"甲": {"task": A, "effects": {"ra": "e1"}}, "乙": {"task": B, "effects": {"ra": "e1"}}})
        for levels, expected in (({}, "confirmed"), ({"甲": "claimed"}, "claimed"), ({"乙": "claimed"}, "claimed")):
            with self.subTest(levels):
                found = desk.follow(**levels)
                (cell,) = [c for c in found.cells if c.qualified]
                self.assertEqual((cell.level, cell.qualified, found.coverage.effective[expected]), (expected, ("乙", "甲"), 1))

    def test_events_that_do_not_belong_are_refused(self):
        desk = Desk({"甲": {}})
        begun = desk.start()
        place = desk.places()[0]
        seen = desk.observe()
        for state, event, reason in (
            (None, {"progress": place}, "第一个事件应是 start"),
            (begun.state, {"start": {"plan": desk.plan, "matrix": desk.rules}}, "只能有一次"),
            (begun.state, {}, "只能带一件事"),
            (begun.state, {"progress": {**place, "position": "b9/o9/s1"}}, "不在计划中"),
            (begun.state, {"feature": seen.features[0]}, "没有对应的返回"),
        ):
            with self.subTest(reason):
                refused = advance(state, event)
                self.assertEqual((refused.status, refused.state), ("INVALID_INPUT", None))
                self.assertIn(reason, refused.reasons[0])


class StaleVerdictTest(unittest.TestCase):
    """合格判断只在它所依据的特征就是当前特征时采用。迟到和重放都属正常，不报错。"""

    def rounds(self):
        """（旧特征，旧判断，新特征，新判断）：作用由 e1 更正为 e3，合格与不合格各验一遍。"""
        found = []
        for pair in (("qualified", "rejected"), ("rejected", "qualified")):
            events = []
            for effect, verdict in zip(("e1", "e3"), pair):
                self.desk = Desk({"甲": {"effects": {"ra": effect}, "verdict": verdict}}, opportunities=1)
                seen = self.desk.observe()
                events += [{"feature": seen.features[0]}, {"verdict": seen.verdicts[0]}]
            found.append(events)
        return found

    def take(self, *events):
        result = self.desk.start()
        for event in ({"progress": self.desk.places()[0]}, *events):
            result = advance(result.state, event)
            self.assertEqual(result.status, "OK", result.reasons)
        return result

    def in_force(self, *events):
        """收下这些事件后生效的判断，状态和按作用查看须一致。"""
        found = self.take(*events)
        groups = {name: group for c in found.cells for group in ("qualified", "pending", "rejected") for name in getattr(c, group)}
        verdict = {name: item.verdict for name, item in found.state.verdicts.items()}
        self.assertEqual(groups, {"甲": verdict.get("甲", "pending")})
        return verdict.get("甲")

    def test_old_verdict_arriving_late_or_again_is_not_used(self):
        for seen, judged, seen2, judged2 in self.rounds():
            self.assertIsNone(self.in_force(seen, seen2, judged), "迟到")
            self.assertIsNone(self.in_force(seen, judged, seen2, judged), "重放")
            self.assertEqual(self.in_force(seen, judged, seen2, judged, judged2), judged2["verdict"].verdict)

    def test_replayed_old_verdict_leaves_the_new_one_in_force(self):
        for seen, judged, seen2, judged2 in self.rounds():
            settled = self.take(seen, judged, seen2, judged2)
            self.assertEqual(settled.state.verdicts, {"甲": judged2["verdict"]})
            self.assertEqual(advance(settled.state, judged), settled)

    def test_verdict_ahead_of_its_feature_waits_to_be_sent_again(self):
        """先于所依据的特征到达的判断不采用，也不影响正在生效的。特征到了再送一次即可。"""
        for seen, judged, seen2, judged2 in self.rounds():
            self.assertIsNone(self.in_force(judged, seen))
            self.assertEqual(self.in_force(judged, seen, judged), judged["verdict"].verdict)
            early = self.take(seen, judged, judged2)
            self.assertEqual(early.state.verdicts, {"甲": judged["verdict"]})
            self.assertEqual(self.in_force(seen, judged, judged2, seen2, judged2), judged2["verdict"].verdict)

    def test_rewording_the_basis_or_changing_the_verdict_itself_still_works(self):
        for seen, judged, *_ in self.rounds():
            reworded = {"feature": replace(seen["feature"], basis="换一处引文")}
            self.assertEqual(self.in_force(seen, judged, reworded), judged["verdict"].verdict)
            self.assertEqual(self.in_force(seen, reworded, judged), judged["verdict"].verdict)
            changed = {"verdict": replace(judged["verdict"], verdict="pending", basis="再看依据不足")}
            self.assertEqual(self.in_force(seen, judged, changed), "pending")


class ActionTest(unittest.TestCase):
    def test_gaps_coexist_and_each_has_somewhere_to_go(self):
        """未发、未响应、证据不足、质量不足同时存在，各有去向。"""
        found = Desk({
            "甲": {"task": A, "response": "none", "effects": {"ra": "unknown"}, "verdict": "rejected", "develop": "补上收口办法"},
            "乙": {"task": B, "effects": {"ra": "e1"}, "verdict": "pending"},
            "丙": {"task": ("rb", "Vary"), "effects": {"rb": "e1"}, "verdict": "rejected"},
        }).follow()
        unsent = next(p.position for p in found.state.progress.values() if p.state == "unsent")
        self.assertEqual(advice(found)[:2], [("exploit", "甲", "quality"), ("explore", unsent, "unsent")])
        self.assertCountEqual(advice(found, "keep"), [
            ("keep", "丙", "quality"), ("keep", "乙", "evidence"), ("keep", "甲", "unresponsive"), ("keep", "甲", "evidence"),
        ])

    def test_what_the_lead_wants_developed_is_suggested_even_if_qualified(self):
        found = Desk({"甲": {"effects": {"ra": "e1"}, "develop": "再收一收下摆"}}, opportunities=1).follow()
        (action,) = [a for a in found.actions if a.kind == "exploit"]
        self.assertEqual((action.target, action.gap), ("甲", None))
        self.assertIn("再收一收下摆", action.reason)

    def test_undelivered_task_is_repaired_first_and_never_blamed(self):
        """漏发：先修复送达，不报未响应，也不报已处理完。"""
        desk = Desk({"甲": {"task": A, "effects": {"ra": "e1"}}, "乙": {"task": B}}, opportunities=2)
        broken = {"state": "misdelivered", "visible": False, "candidates": (), "request_id": "R-9"}
        found = desk.follow(desk.places(乙=broken))
        first = found.actions[0]
        self.assertEqual((first.kind, first.gap, first.evidence), ("repair", "undelivered", ("R-9",)))
        self.assertEqual(advice(found, "stop"), [])
        self.assertEqual((found.coverage.sent, found.coverage.visible, found.coverage.returned), (2, 1, 1))

    def test_no_response_is_not_blamed_without_proof_of_delivery(self):
        """执行端没有证明收到了什么：没响应只能记未知，不归因创作。"""
        desk = Desk({"甲": {"response": "none", "effects": {"ra": "e1"}}}, opportunities=1)
        self.assertIn(("keep", "甲", "unresponsive"), advice(desk.follow()))
        found = desk.follow(desk.places(甲={"visible": False}))
        self.assertEqual(advice(found, "keep"), [("keep", "甲", "evidence")])
        self.assertIn("没有核实送达", next(a for a in found.actions if a.kind == "keep").reason)

    def test_what_is_unclear_or_stopped_pauses(self):
        for state, gap in (("unclear", "unclear"), ("stopped", "unsent")):
            desk = Desk({"甲": {}}, opportunities=1)
            found = desk.follow(desk.places(甲={"state": state, "candidates": ()}))
            self.assertEqual([(a.kind, a.gap) for a in found.actions], [("pause", gap)])

    def test_finished_plan_stops_without_claiming_enough(self):
        (stop,) = [a for a in Desk({"甲": {"effects": {"ra": "e1"}}}, opportunities=1).follow().actions if a.kind == "stop"]
        self.assertIn("ra=e2", stop.reason)
        self.assertIn("不据此报充分", stop.reason)


class ConvergenceTest(unittest.TestCase):
    default = ({"id": "旧前提", "text": "都先讲场景", "source": "template", "directions": ["ra", "rb"]},)

    def test_two_different_tasks_on_the_same_target(self):
        """两项不同任务确证同向：指出共同前提，保留原计划，不改派。"""
        same = {"甲": {"task": A, "effects": {"ra": "e1"}}, "乙": {"task": B, "effects": {"ra": "e1"}}}
        found = Desk(same, review_rules(defaults=self.default), opportunities=2).follow()
        (item,) = found.convergence
        self.assertEqual((item.relation, item.effect, len(item.tasks), item.shared_defaults), ("ra", "e1", 2, ("旧前提",)))
        (action,) = [a for a in found.actions if a.target == "ra=e1"]
        self.assertEqual((action.kind, action.evidence), ("keep", ("乙", "甲")))
        self.assertIn("预先规划模式不改派", action.reason)

    def test_what_does_not_count_as_two_paths(self):
        cases = {
            "同一任务的两份": {"甲": {"task": A, "effects": {"ra": "e1"}}, "乙": {"task": A, "effects": {"ra": "e1"}}},
            "其中一项没有响应": {"甲": {"task": A, "effects": {"ra": "e1"}}, "乙": {"task": B, "effects": {"ra": "e1"}, "response": "none"}},
            "另一项本来不改这项关系": {"甲": {"task": A, "effects": {"ra": "e1"}}, "乙": {"task": ("rb", "Vary"), "effects": {"ra": "e1"}}},
            "其中一项看不清": {"甲": {"task": A, "effects": {"ra": "e1"}}, "乙": {"task": B, "effects": {"ra": "unknown"}}},
            "都不涉及": {"甲": {"task": A}, "乙": {"task": B}},
        }
        for name, works in cases.items():
            with self.subTest(name):
                self.assertEqual(Desk(works).follow().convergence, ())

    def test_claims_are_reported_but_not_acted_on(self):
        same = {"甲": {"task": A, "effects": {"ra": "e1"}}, "乙": {"task": B, "effects": {"ra": "e1"}}}
        found = Desk(same, review_rules("preview"), opportunities=2).follow()
        self.assertEqual(found.convergence, ())
        (hint,) = [a for a in found.actions if a.target == "ra=e1"]
        self.assertEqual((hint.kind, hint.gap, hint.evidence), ("keep", "evidence", ("乙", "甲")))
        self.assertIn("不算跨任务趋同", hint.reason)
        self.assertIn("只有文字主张", next(a for a in found.actions if a.kind == "stop").reason)

    def test_convergence_needs_two_confirmed_tasks(self):
        """双方都确证才算趋同，与谁编号在前无关。第三项只是文字主张时，不抹掉已确证的两项，也不混入。"""
        works = {"甲": {"task": A, "effects": {"ra": "e1"}}, "乙": {"task": B, "effects": {"ra": "e1"}}}
        desk = Desk(works, opportunities=2)
        for claimed in "甲乙":
            with self.subTest(claimed):
                found = desk.follow(**{claimed: "claimed"})
                self.assertEqual(found.convergence, ())
                (hint,) = [a for a in found.actions if a.target == "ra=e1"]
                self.assertEqual((hint.kind, hint.gap, hint.evidence), ("keep", "evidence", ("乙", "甲")))
        for extra in ("丙", "A"):
            with self.subTest(extra):
                desk = Desk({**works, extra: {"task": B, "effects": {"ra": "e1"}}}, opportunities=2)
                (item,) = desk.follow(**{extra: "claimed"}).convergence
                self.assertEqual((item.candidates, len(item.tasks)), (("乙", "甲"), 2))


if __name__ == "__main__":
    unittest.main()
