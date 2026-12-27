"""开放发现走到底：占原预算，出全部视图，新关系按同样规则择优，矩阵不变。"""

import json
import unittest

from reassign import BACK, DRAPE, LENGTH, ROLES, FeedbackCase
from visual import Reader

from contracts.codec import digest
from contracts.search import OPEN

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

    def test_a_reservation_survives_feedback(self):
        """反馈模式下，留下的是定向任务，开放发现照常派发，换题之后预留还在。"""
        self.commission |= {"mode": "FEEDBACK_REASSIGN", "opportunities": 4}
        self.begin()
        self.assertEqual(self.received(ASK), 1)
        self.agree()
        self.now.resume("r1", stand_in=True)
        rows = self.now.query("r1")["plan"]["rows"]
        self.assertEqual((len(rows), sum(row["direction"] == OPEN for row in rows), self.received("借用幕布垂落的机制")), (4, 1, 1))


if __name__ == "__main__":
    unittest.main()
