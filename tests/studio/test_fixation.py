"""across：横着看一批成果，找反复出现的地方，说清两两之间的关系。只给线索，不派发、不改派、不改清单，也不把矩阵透给归纳的一方。"""

import re
import unittest
from dataclasses import replace

from reassign import LENGTH, OLD, ROLES, FeedbackCase
from visual import Reader


class FixationTest(FeedbackCase):
    """先做的两项都把分界停在腰部，留着一项没派。"""

    def model(self):
        class Model(Reader):
            names, seen, broken, facts, works = self.names, [], [], self.facts, self.effects
        self.seen = Model.seen
        return Model

    def listed(self):
        """派发、判完，停在等用户确认。之后的问题留给人交回，不由替代主责代答。"""
        listed = self.begin()
        self.now = self.studio(ask=None)
        return listed

    def calls(self):
        return len(self.texts())

    def asked_of(self, kind):
        return [(text, names) for found, text, names in self.seen if found == kind]

    def test_people_can_answer_and_nothing_else_moves(self):
        """缺归纳和来源时列出问题。派发、改派和清单都不受影响。"""
        listed = self.listed()
        before = self.now.query("r1"), self.got(), self.calls()
        found = self.now.across("r1")
        self.assertEqual((found["status"], sorted(item["kind"] for item in found["needs"])), ("NEEDS", ["clash", "habit", "origin"]))
        item, = found["repeats"]
        self.assertEqual((item["kind"], item["ruling"], len(item["candidates"])), ("single", None, 2))
        self.assertIn("分界", item["text"])
        self.assertEqual((self.now.query("r1"), self.got(), self.calls()), before)
        self.assertEqual(self.now.deliver("r1", stand_in=True)["delivery"], listed["delivery"])

        clash, habit, origin = sorted(found["needs"], key=lambda need: need["kind"])
        names = habit["subject"].split("、")
        given = {"schema": "reviews/1", "habits": [{
            "question_id": habit["question_id"], "works": dict.fromkeys(names, "靠上下分界"), "shared": [], "by": habit["answer_by"], "stand_in": True}],
            "origins": [{"question_id": origin["question_id"], "source": "commission", "needed": "yes", "limits": "no", "by": origin["answer_by"], "stand_in": True, "basis": "委托写了"}],
            "clashes": [{"question_id": clash["question_id"], "pairs": {}, "unsure": [], "by": clash["answer_by"], "stand_in": True}]}
        done = self.now.across("r1", given)
        self.assertEqual((done["status"], [item["ruling"] for item in done["repeats"]]), ("OK", ["necessary"]))
        self.assertEqual(self.now.across("r1"), done, "答过的留下，不再问")
        self.assertEqual(self.now.deliver("r1", stand_in=True)["delivery"], listed["delivery"])

    def test_the_model_viewer_sees_no_matrix(self):
        """归纳的一方看得到委托、方案和图，看不到任务、作用和分工。核来源的主责拿得到出现它的方案。"""
        self.now = self.studio(executor=self.model(), ask=None)
        self.start(self.now)
        self.now.deliver("r1", judge=True, stand_in=True)
        done = self.now.across("r1", judge=True)
        self.assertEqual(done["status"], "OK", done)
        (text, names), = self.asked_of("habit")
        self.assertIn(self.commission["text"], text)
        self.assertEqual(sorted(name for name in names if name != "product"), ["length-full", "roles-full"])
        plan = self.now.query("r1")["plan"]
        for secret in (*(row["text"] for row in plan["rows"]), *(item["id"] for item in self.matrix["relations"]), "waist_line", "本次任务", "必须做到"):
            self.assertNotIn(secret, text)
        self.assertEqual({item["kind"]: item["ruling"] for item in done["repeats"]}, {"single": "open", "premise": "noted"})
        self.assertEqual(len(self.asked_of("origin")), len(done["repeats"]))
        calls = self.calls()
        self.assertEqual((self.now.across("r1", judge=True), self.calls()), (done, calls), "再执行一次只取回")

    def test_what_may_be_tried_elsewhere_is_told_not_done(self):
        """核清可以另试的，写明怎样列成变量。留着的机会不因此派发或改派。"""
        self.now = self.studio(executor=self.model(), ask=None)
        self.start(self.now)
        self.now.deliver("r1", judge=True, stand_in=True)
        before = self.got()
        found, = [item for item in self.now.across("r1", judge=True)["repeats"] if item["ruling"] == "open"]
        self.assertIn("--adjust", found["next"])
        self.assertIn("不自动加派", found["next"])
        # 备选里几项说法相同、只是取的状态不同，说一遍并写明几项。
        _, matrix, plan, _ = self.now._saved("r1")
        same = tuple(replace(plan.tasks[0], id=f"T-{n}", text="换一处分界。") for n in range(3))
        self.assertIn("备选里还有 3 项没有派发、按现在的余量放得下：换一处分界（3 项）。要试就另开运行", self.now._elsewhere("r1", matrix, replace(plan, tasks=same)))
        self.assertEqual((self.got(), {row["text"][:len(OLD)] for row in self.now.query("r1")["plan"]["rows"]} >= {OLD}), (before, True))
        self.assertEqual({"single", "premise"}, {item["kind"] for item in self.now.across("r1")["repeats"]})
        self.assertFalse([item for item in self.matrix["shared_defaults"] if item["text"] in found["text"]], "不写成默认前提")

    def test_two_results_are_told_apart_five_ways(self):
        """可互换、互补、冲突、有差别、说不清分开写。冲突的另写进清单，没有核过的清单不变。"""
        self.effects = {**self.effects, LENGTH: ("hem_line", "even")}
        self.listed()
        a, b = sorted((self.id_of(ROLES), self.id_of(LENGTH)))
        found = self.now.across("r1")
        pair, = found["pairs"]
        self.assertEqual((pair["pair"], pair["relation"], set(pair["gives"])), ([a, b], "different", {a, b}))
        self.assertIn("还没有核", pair["why"])
        need, = [item for item in found["needs"] if item["kind"] == "clash"]
        plain = self.now.deliver("r1", stand_in=True)
        for pairs, unsure, relation in (({}, [], "complementary"), ({}, [f"{a}、{b}"], "different"), ({f"{a}、{b}": "只有一件衬衫，两份要同时各穿一件"}, [], "conflict")):
            told = {"question_id": need["question_id"], "pairs": pairs, "unsure": unsure, "by": need["answer_by"], "stand_in": True}
            pair, = self.now.across("r1", {"schema": "reviews/1", "clashes": [told]})["pairs"]
            self.assertEqual(pair["relation"], relation, pair)
            listed = self.now.deliver("r1", stand_in=True)
            said = [line for line in listed["notices"] if "不能同时采用" in line]
            self.assertEqual((len(said), listed["delivery"] == plain["delivery"]), (len(pairs), not pairs), "只有冲突改清单")
        self.assertIn("只有一件衬衫", self.now.query("r1")["clash"][0]["why"])
        wrong = {**told, "pairs": {f"{b}、{a}": "写反了"}}
        self.assertEqual(self.now.across("r1", {"schema": "reviews/1", "clashes": [wrong]})["status"], "INVALID_INPUT")

    def test_a_reason_may_carry_any_punctuation(self):
        """真实模型在原因里也用分号。按编号认对，不按标点切，后半句不会被当成另一对。"""
        model, self.effects = self.model(), {**self.effects, LENGTH: ("hem_line", "even")}
        model.works = self.effects

        def clash(_, text, fields, names):
            a, b = sorted(set(re.findall(r"候选 (C-\w+)", text)))
            return {"pairs": f"{b} & {a}=前者要占住门口；后者也要占住门口；两份须同时摆。", "unsure": "无"}
        model.clash = clash
        self.now = self.studio(executor=model, ask=None)
        self.start(self.now)
        self.now.deliver("r1", judge=True, stand_in=True)
        done = self.now.across("r1", judge=True)
        pair, = done["pairs"]
        self.assertEqual((done["status"], pair["relation"], len(self.asked_of("clash"))), ("OK", "conflict", 1), done)
        self.assertIn("前者要占住门口；后者也要占住门口；两份须同时摆", pair["why"])
        self.assertIn("各用各的", self.asked_of("clash")[0][0], "问的是都采用以后还妨不妨碍，不是同一件东西能不能同时是两种样子")

    def test_before_there_is_enough_to_compare(self):
        """一份都没有判完时说明还看不出，不问人。"""
        self.now = self.studio()
        self.start(self.now)
        found = self.now.across("r1")
        self.assertEqual((found["status"], found["repeats"]), ("OK", []))
        self.assertIn("不到两项", found["reasons"][0])

    def test_the_two_schemes_are_the_ones_named(self):
        self.listed()
        item, = self.now.across("r1")["repeats"]
        self.assertEqual(set(item["candidates"]), {self.id_of(ROLES), self.id_of(LENGTH)})
        self.assertEqual(len(item["tasks"]), 2)


if __name__ == "__main__":
    unittest.main()
