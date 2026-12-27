"""C05 判响应：主责对照实际派发的任务要求，独立观察者看不到。以前没有给出要求的回答，只重核响应。"""

import unittest
from dataclasses import replace

from support import Desk, review_rules
from test_evidence import Eyes, rules

import cie
from cie.matrix import PARAMETERS
from contracts.codec import digest


def bolder(*values, **extra):
    """同一句任务正文，只在变化幅度上有几种取值。"""
    rules = review_rules()
    rules["search_directions"][0]["operators"][0].update({"parameters": {"radicality": list(values)}} if values else {}, **extra)
    return rules


def asked(desk, *given):
    return {item.kind: item for item in desk.look(*given).needs}


def older(question):
    """给出任务要求之前，同一个问题的编号：材料里没有最后那一项。"""
    return "Q-" + digest([question.kind, question.subject, question.materials[:-1]])[:16]


class DemandTest(unittest.TestCase):
    def ask(self, *values, **extra):
        """方案原文相同，返回问主责的观察，和创作方应收到的要求。"""
        desk = Desk({"甲": {}}, bolder(*values, **extra), opportunities=1)
        return asked(desk)["observation"], cie.brief(desk.rules, desk.task("甲"))

    def test_only_the_radicality_differs(self):
        (mild, one), (bold, two) = self.ask("轻微"), self.ask("突破")
        self.assertEqual([(a, b) for a, b in zip(one, two, strict=True) if a != b], [("变化幅度：轻微", "变化幅度：突破")])
        self.assertEqual([(a, b) for a, b in zip(mild.text.split("\n"), bold.text.split("\n"), strict=True) if a != b],
                         [("变化幅度：轻微", "变化幅度：突破")])
        self.assertNotEqual(mild.id, bold.id)

    def test_every_part_of_the_task_reaches_the_lead_word_for_word(self):
        """目标关系、操作、参数、范围、沿用和打开的前提、联动、必须保持的条件都在，与创作方收到的逐字相同。"""
        rules = bolder("突破", links=["rb"])
        rules["shared_defaults"] = [
            {"id": key, "text": text, "source": "template", "directions": ["ra"]} for key, text in (("腰", "默认突出腰线"), ("肩", "默认肩线平直"))]
        rules["search_directions"][0]["operators"][1].update(op="Relax", opens="腰")
        desk = Desk({"甲": {}}, rules, opportunities=1, fixed=[{"id": "扣", "text": "六粒扣"}])
        question, wanted = asked(desk)["observation"], cie.brief(desk.rules, desk.task("甲"))
        self.assertEqual(wanted, (
            "本次任务：ra 变化", "操作：变化", "作用范围：整身", "变化幅度：突破", "沿用默认前提：默认肩线平直", "沿用默认前提：默认突出腰线",
            "同时考虑：观察 rb", "差别在这里观察：观察 ra"))
        self.assertIn("\n".join((*wanted, "必须保持：六粒扣")), question.text)
        opened = replace(desk.task("甲"), operator="Relax", opens="腰", keeps=("肩",))
        self.assertIn("本任务开放：不再要求“默认突出腰线”，可以改变它", cie.brief(desk.rules, opened))

    def test_what_was_not_asked_for_is_not_filled_in(self):
        question, wanted = self.ask()
        self.assertEqual(wanted, ("本次任务：ra 变化", "操作：变化", "作用范围：整身", "差别在这里观察：观察 ra"))
        self.assertEqual([name for name in PARAMETERS.values() if f"{name}：" in question.text], [])
        free = Desk({"甲": {"task": ("open", "unspecified")}}, discovery=1, opportunities=2)
        self.assertIn("操作：不指定，由你自己选", asked(free)["observation"].text)

    def test_a_task_that_lost_its_parameter_is_refused(self):
        """交来的任务漏了参数，就不是派发的那一版：不提问，也不采用任何回答。"""
        desk = Desk({"甲": {}}, bolder("突破"), opportunities=1)
        lost = [replace(task, parameters={}) for task in desk.plan.tasks]
        found = cie.observe(desk.spec, desk.rules, lost, desk.candidates(), [desk.answer(asked(desk)["observation"])])
        self.assertEqual((found.status, found.features), ("INVALID_INPUT", ()))
        self.assertIn("版本不在本次计划中", found.reasons[0])

    def test_an_answer_to_one_radicality_does_not_serve_the_other(self):
        """两个幅度各是一项任务，候选编号即使相同，回答也不能互用。"""
        mild, bold = (Desk({"甲": {}}, bolder(value), opportunities=1) for value in ("轻微", "突破"))
        found = bold.look([mild.answer(asked(mild)["observation"])])
        self.assertEqual((found.features, [item.kind for item in found.needs]), ((), ["observation"]))


class OlderAnswerTest(unittest.TestCase):
    """主责答的时候没有看到任务要求。"""

    def setUp(self):
        self.desk = Desk({"甲": {"effects": {"ra": "e1"}}}, bolder("突破"), opportunities=1)
        question = asked(self.desk)["observation"]
        self.whole = self.desk.answer(question)
        self.old = {**self.whole, "question_id": older(question), "basis": "原文。"}
        self.judged = self.desk.answer(asked(self.desk, [self.whole])["appraisal"])

    def again(self, response="full", **more):
        (question,) = self.desk.look([self.old], [self.judged]).needs
        self.assertEqual(question.kind, "response")
        self.assertIn("变化幅度：突破", question.text)
        return {"question_id": question.id, "response": response, "effects": {}, "by": "主责", "stand_in": False, "basis": "幅度够大", **more}

    def test_only_the_response_is_unknown_until_it_is_checked_again(self):
        """完整响应不再算数，作用照用。合格先不问也不采用，等响应重核。"""
        found = self.desk.look([self.old], [self.judged])
        (feature,) = found.features
        self.assertEqual((feature.response, feature.traits["ra"].effect, found.verdicts), ("unknown", "e1", ()))
        self.assertEqual([item.kind for item in found.needs], ["response"])
        self.assertEqual(found.used, (self.old["question_id"],))

    def test_the_same_response_brings_the_old_verdict_back(self):
        found = self.desk.look([self.old, self.again()], [self.judged])
        (feature,), (verdict,) = found.features, found.verdicts
        self.assertEqual((found.status, feature.response, verdict.verdict), ("OK", "full", "qualified"))
        self.assertEqual((feature.basis, feature.stand_in), ("原文。重核响应：幅度够大", True))

    def test_another_response_asks_only_for_the_verdict(self):
        found = self.desk.look([self.old, self.again("partial")], [self.judged])
        self.assertEqual(([item.kind for item in found.needs], found.verdicts, found.features[0].response), (["appraisal"], (), "partial"))

    def test_checking_the_response_cannot_change_the_effects(self):
        found = self.desk.look([self.old, self.again(effects={"ra": "e2", "rb": "e2"})], [self.judged])
        self.assertEqual(found.status, "INVALID_INPUT")
        self.assertIn(self.old["question_id"], found.reasons[0])

    def test_effects_are_still_corrected_in_the_older_answer(self):
        found = self.desk.look([{**self.old, "effects": {"ra": "e2", "rb": "not_applicable"}}, self.again()], [self.judged])
        self.assertEqual((found.features[0].traits["ra"].effect, [item.kind for item in found.needs]), ("e2", ["appraisal"]))

    def test_a_whole_new_answer_replaces_the_older_one(self):
        found = self.desk.look([self.old, {**self.whole, "response": "none"}], [self.judged])
        self.assertEqual((found.features[0].response, found.used[0]), ("none", self.whole["question_id"]))

    def test_coverage_leads_and_advice_while_waiting(self):
        """已出现的作用照计，尝试过的关系先不计。写明在等什么，不当成没有响应。"""
        (feature,), result = self.desk.look([self.old]).features, self.desk.start()
        for event in (*({"progress": item} for item in self.desk.places()), {"feature": feature}):
            result = cie.advance(result.state, event)
        self.assertEqual((result.coverage.attempted, result.coverage.effects["confirmed"], result.coverage.effective["confirmed"]), ((), 1, 0))
        self.assertEqual([item.pending for item in result.cells if (item.relation, item.effect) == ("ra", "e1")], [("甲",)])
        (advice,) = [item for item in result.actions if item.target == "甲"]
        self.assertEqual(advice.gap, "evidence")
        self.assertIn("缺判断依据", advice.reason)


class PictureTest(unittest.TestCase):
    def desk(self, value):
        found = rules()
        found["search_directions"][0]["operators"][0]["parameters"] = {"radicality": [value]}
        return Eyes({"甲": {"effects": {"ra": "e1", "rb": "e1"}}}, matrix=found, opportunities=1, flaws={("甲", "cuff"): "袖口裁掉了"})

    def test_the_viewer_never_sees_the_task(self):
        """只有幅度不同：问独立观察者的完全相同，不含任务和幅度，问主责的不同。"""
        viewings, observations = [], []
        for value in ("轻微", "突破"):
            desk = self.desk(value)
            (viewing,) = desk.look().needs
            viewings.append(viewing)
            observations += [item.text for item in desk.look(viewings=[desk.answer(viewing)]).needs]
        self.assertEqual(viewings[0], viewings[1])
        for secret in ("轻微", "突破", "ra 变化", "甲", *PARAMETERS.values()):
            self.assertNotIn(secret, viewings[0].text)
        self.assertEqual(["变化幅度：突破" in text for text in observations], [False, True])

    def test_an_older_answer_keeps_its_pictures_and_flaws(self):
        """看过图的旧回答：图证和图上的问题照用，响应重核时照样要对照图。"""
        desk = self.desk("突破")
        looked = [desk.answer(item) for item in desk.look().needs]
        (question,) = desk.look(viewings=looked).needs
        now = desk.look([desk.answer(question)], viewings=looked)
        old = desk.look([{**desk.answer(question), "question_id": older(question)}], viewings=looked)
        self.assertEqual((replace(old.features[0], response="full"), old.gaps), (now.features[0], now.gaps))
        (again,) = old.needs
        self.assertEqual(again.kind, "response")
        self.assertIn("以图为准", again.text)


class DeliveryProofTest(unittest.TestCase):
    def test_a_full_response_without_proof_of_delivery_is_unknown(self):
        """不能证明创作方收到了这项任务，完整响应也不算尝试过。"""
        desk = Desk({"甲": {"effects": {"ra": "e1"}}}, opportunities=1)
        self.assertEqual(desk.follow().coverage.attempted, ("ra",))
        found = desk.follow(desk.places(甲={"visible": False}))
        self.assertEqual((found.coverage.attempted, found.coverage.effects["confirmed"]), ((), 1))


if __name__ == "__main__":
    unittest.main()
