"""开放发现走到底：占原预算，出全部视图，新关系按同样规则择优，矩阵不变。"""

import json
import unittest
from dataclasses import replace
from unittest import mock

from reassign import BACK, DRAPE, LENGTH, ROLES, FeedbackCase
from support import StudioCase
from visual import Reader

from contracts.codec import digest, parse
from contracts.search import OPEN, Commission, Matrix
from studio import app, intake

ASK = "从委托里还没有被已列关系解释的"
NEW = {"relation": "转身才看到扣子", "subject": "从背后看的人", "effect": "正面与背面有先后", "where": "后背扣子"}


class DiscoveryTest(FeedbackCase):
    def setUp(self):
        super().setUp()
        self.commission |= {"mode": "PREPLAN", "discovery": 1}

    def lead(self, question):
        given = super().lead(question)
        if question.kind == "observation" and self.works(question.subject) == BACK:
            given["discovery"] = self.new
        return given

    new = NEW

    def test_from_reservation_to_the_list(self):
        listed = self.begin()
        plan = self.now.query("r1")["plan"]
        self.assertEqual(([row["direction"] == OPEN for row in plan["rows"]], self.received(ASK)), ([False, False, True], 1))
        self.assertEqual((listed["status"], listed["balance"] if "balance" in listed else None, self.drawn()), ("OK", None, 4))
        self.assertEqual(self.now.query("r1")["balance"], {"calls": 40 - 3 - 4, "images": 4}, "三次构思，四张图")
        placed = {place["direction"]: item for item in listed["list"] for place in item["placements"]}
        self.assertIn(BACK, placed[OPEN]["proposal"])
        found = placed[OPEN]["observed"]["discovery"]
        self.assertEqual((found["source"], found["level"], found["relation"]), ("free", "confirmed", NEW["relation"]))
        self.assertEqual(digest(self.now.harness.recorded("r1", "input")["matrix"]), self.now.harness.recorded("r1", "input")["spec"]["matrix_ref"])
        self.assertNotIn(NEW["relation"], json.dumps(self.now.harness.recorded("r1", "input"), ensure_ascii=False))
        self.assertEqual(listed["receipt"]["short"], [])

    def test_the_expert_is_told_what_is_already_known_and_nothing_else(self):
        self.begin()
        text = next(text for _, text in self.texts() if ASK in text)
        for line in ("操作：不指定", "已列的关系，新关系须在它们之外：两侧袖口的露出量与节奏", "没有找到新关系也可以", "必须保持：", "全身正面", "两侧袖口近景"):
            self.assertIn(line, text)
        for leak in (ROLES, LENGTH, DRAPE, "对调衬衫与毛衣的主次", "默认突出腰线"):
            self.assertNotIn(leak, text)

    def test_finding_nothing_is_fine(self):
        self.new = None
        listed = self.begin()
        self.assertEqual((listed["status"], listed["complete"]), ("OK", True))
        self.assertNotIn(OPEN, [item["direction"] for item in listed["directions"]])
        self.assertIn("属于允许的结果", json.dumps(listed["actions"], ensure_ascii=False))

    def test_a_model_is_asked_about_new_relations_only_for_open_chances(self):
        class Model(Reader):
            names, seen, facts, works = self.names, [], self.facts, self.effects

            def observation(self, text, fields, names):
                return {**super().observation(text, fields, names), **{f"new_{key}": value for key, value in NEW.items() if f"new_{key}" in fields}}
        self.now = self.studio(ask=None, executor=Model)
        self.start(self.now)
        done = self.now.deliver("r1", judge=True, stand_in=True)
        self.assertEqual(done["status"], "OK")
        asked = ["new_relation" in text for kind, text, _ in Model.seen if kind == "observation"]
        self.assertEqual(sorted(asked), [False, False, True])
        self.assertIn(OPEN, [item["direction"] for item in done["directions"]])

    def test_nothing_with_a_full_stop_is_still_nothing(self):
        """约定没有就写无的各栏，写成“无。”也一样：不多出图的问题、深化建议、新关系，排序照样收下，都只问一次。"""
        found = []
        for word in ("无", "无。"):
            class Model(Reader):
                facts, works = self.facts, self.effects

                def observation(self, text, fields, names):
                    return {**super().observation(text, fields, names), **{name: word for name in fields if name.startswith(("flaw_", "new_"))}}

                def appraisal(self, text, fields, names):
                    return {**super().appraisal(text, fields, names), "develop": word}

                def ranking(self, text, fields, names):
                    return {**super().ranking(text, fields, names), "order": word}
            self.setUp()
            Model.names, Model.seen = self.names, []
            self.now = self.studio(ask=None, executor=Model)
            self.start(self.now)
            done = self.now.deliver("r1", judge=True, stand_in=True)
            self.assertTrue([text for _, text, _ in Model.seen if "new_relation" in text])
            self.assertEqual({len(place["requests"]) for place in self.now.harness.query("r1")["positions"] if place["use"] == "review"}, {1})
            found.append(done)
        self.assertEqual(found[0]["status"], "OK", found[0])
        self.assertEqual(found[0], found[1])

    def test_a_reservation_survives_feedback(self):
        """反馈模式下，留下的是定向任务，开放发现照常派发，换题之后预留还在。"""
        self.commission |= {"mode": "FEEDBACK_REASSIGN", "opportunities": 4}
        self.begin()
        self.assertEqual(self.received(ASK), 1)
        self.agree()
        self.now.resume("r1")
        rows = self.now.query("r1")["plan"]["rows"]
        self.assertEqual((len(rows), sum(row["direction"] == OPEN for row in rows), self.received("借用幕布垂落的机制")), (4, 1, 1))


class DefaultTest(StudioCase):
    case = "four-pick-three"

    def reserved(self, **changes):
        """不写 discovery 时，计划里实际留了几次。"""
        self.setUp()
        self.matrix["discovery"] = [{"op": "Transfer", "text": "从使用过程切入", "scope": "整个委托", "observe": "写明在哪里看"}]
        self.commission = {**{key: value for key, value in self.commission.items() if key != "discovery"}, **changes}
        done = self.start(self.studio(ask=self.lead), dispatch=False)
        self.assertEqual(done["status"], "OK", done)
        return sum(row["direction"] == OPEN for row in done["plan"]["rows"])

    def test_one_chance_is_reserved_when_there_is_room(self):
        must = [{"direction": item["id"]} for item in self.matrix["search_directions"]]
        for expected, changes in (
            (1, {}), (1, {"opportunities": None}), (1, {"required": must[:2]}), (0, {"required": must[:2], "opportunities": 2}),
            (0, {"opportunities": 1}), (0, {"max_outputs": 1}), (0, {"discovery": 0}), (2, {"discovery": 2})):
            with self.subTest(changes=changes):
                self.assertEqual(self.reserved(**changes), expected)

    def test_the_reserved_chance_comes_out_of_the_same_total(self):
        del self.commission["discovery"]
        rows = self.start(self.studio(ask=self.lead))["plan"]["rows"]
        self.assertEqual((len(rows), [row["direction"] == OPEN for row in rows].count(True)), (3, 1))

    def lead(self, question):
        return {"question_id": question.id, "by": question.answer_by, "answer": "rejected", "basis": "不是限制"}

    def test_a_run_frozen_under_older_defaults_goes_on_with_the_same_input(self):
        """缺省值改变之前登记、派发前就中断的运行：用原来的输入重新执行 run，照当时冻结的规范续跑。换了输入照旧拒绝。"""
        del self.commission["discovery"]
        with mock.patch.object(app, "freeze", lambda *given: replace(intake.freeze(*given), discovery=0, discovery_spare=False)):
            planned = self.start(self.studio(ask=self.lead), dispatch=False)
        done = self.start(self.studio())
        self.assertEqual((done["status"], done["complete"], done["plan"]), ("OK", True, planned["plan"]))
        self.assertNotIn(OPEN, [row["direction"] for row in done["plan"]["rows"]])
        self.commission["text"] += "另外要快。"
        self.assertEqual(self.start(self.studio())["status"], "CONFLICT")


if __name__ == "__main__":
    unittest.main()
