"""模型判断：每个问题单独发、看不到不该看的，回答标明未经校准，不合要求的留给人。"""

import json
import unittest

from visual import EFFECTS, ORDER, SEEN, VisualCase

from contracts.execution import Receipt
from harness.controlled import ControlledExecutor

INVERT, RHYTHM, FOLD = ORDER


class Reader(ControlledExecutor):
    """收到看图判断时按图和全文作答，其余照旧。broken 是前几次要答坏的问题种类。"""

    names, broken, blind = {}, [], False

    def _answer(self, request, text, fault, pictures):
        fields = request.returns.fields
        if "字段如下" not in text or fault:
            return super()._answer(request, text, fault, pictures)
        kind = next(kind for kind, name in (("viewing", "goods"), ("observation", "response"), ("appraisal", "verdict"),
                                            ("interchange", "answer"), ("ranking", "order")) if name in fields)
        self.seen.append((kind, text, [self.names[ref] for ref in pictures]))
        answer = getattr(self, kind)(text, fields, [self.names[ref] for ref in pictures])
        if kind in self.broken:
            self.broken.remove(kind)
            answer = {name: "说不好" for name in fields}
        return Receipt("completed", json.dumps([answer], ensure_ascii=False), received_digest=super()._answer(
            request, text, None, pictures).received_digest, received_images=None if self.blind else tuple(pictures))

    def viewing(self, text, fields, names):
        facts = {f"seen_{k}" if k != "goods" else k: v for name in names for k, v in SEEN[name].items()}
        return {name: facts[name] for name in fields}

    def observation(self, text, fields, names):
        boundary, cuff = next(found for work, found in EFFECTS.items() if work in text)
        return {"response": "full", "effect_layer_boundary": boundary, "basis": ["下摆", "袖口"],
                "effect_cuff_exposure": cuff if "flaw_cuffs" in fields else "unknown", **{n: "无" for n in fields if n.startswith("flaw_")}}

    def appraisal(self, text, fields, names):
        return {"verdict": "qualified", "basis": "成立", "develop": "无"}

    def interchange(self, text, fields, names):
        return {"answer": "rejected", "basis": "折法不同"}

    def ranking(self, text, fields, names):
        listed = [line.removeprefix("候选 ") for line in text.splitlines() if line.startswith("候选 C-")]
        return {"order": ", ".join(listed), **{name: "理由" for name in fields if name.startswith("reason_")}}


class JudgeTest(VisualCase):
    def prepare(self, faults=None, broken=()):
        Reader.names, Reader.broken, Reader.seen = {**self.names}, list(broken), []
        studio = self.studio(faults, executor=Reader, ask=None)
        self.start(studio)
        return studio

    def test_model_answers_every_question_and_is_marked(self):
        studio = self.prepare()
        self.assertEqual(studio.deliver("r1")["status"], "NEEDS")
        self.assertEqual(Reader.seen, [], "没有要求时不找模型")
        done = studio.deliver("r1", judge=True)
        self.assertEqual((done["status"], done["receipt"]["delivered"]), ("OK", 3))
        self.assertIn("13 条判断中有 13 条是模型判断，未经校准，不代表专业质量", done["notices"])
        for item in done["list"]:
            marks = [item["observed"], item["verdict"], *item["placements"]]
            self.assertEqual({(mark["model"], mark["stand_in"]) for mark in marks}, {("controlled", False)})
        self.assertEqual(self.drawn(), 5)
        calls = len(self.texts())
        self.assertEqual((studio.deliver("r1", judge=True)["delivery"], len(self.texts())), (done["delivery"], calls))

    def test_viewer_gets_pictures_only(self):
        """独立观察只收到图：没有方案、任务、委托、商品原图和候选编号。"""
        studio = self.prepare()
        studio.deliver("r1", judge=True)
        viewings = [(text, names) for kind, text, names in Reader.seen if kind == "viewing"]
        self.assertEqual(sorted(names for _, names in viewings), sorted([["invert-full"], ["rhythm-full", "rhythm-cuffs"], ["fold-full", "fold-cuffs"]]))
        for text, _ in viewings:
            for secret in (*ORDER, "委托", "对调", "C-", "六粒", "分界落到", "商品:"):
                self.assertNotIn(secret, text)
        for kind, text, names in Reader.seen:
            if kind != "viewing":
                self.assertEqual(names[0], "product")
            if kind in ("observation", "appraisal"):
                self.assertEqual(sum(work in text for work in ORDER), 1)
                self.assertIn("独立观察·商品", text)

    def test_unusable_answer_is_asked_once_more_then_left_to_a_person(self):
        once = self.prepare(broken=["observation"])
        self.assertEqual(once.deliver("r1", judge=True)["status"], "OK")
        # 图片张数按项目累计，换授权也不重新起算，所以上限要含前一次用掉的 5 张。
        self.grant["id"], self.commission["version"], self.grant["limits"]["images"] = "again", "2", 20
        Reader.broken = ["appraisal"] * 9
        studio = self.studio(executor=Reader, ask=None)
        self.start(studio, "r2")
        stuck = studio.deliver("r2", judge=True)
        self.assertEqual((stuck["status"], {q["kind"] for q in stuck["needs"]}), ("NEEDS", {"appraisal"}))
        self.assertEqual(sum(kind == "appraisal" for kind, _, _ in Reader.seen[-8:]), 6)

    def test_answer_given_without_seeing_the_pictures_is_not_used(self):
        studio = self.prepare({"只看这 1 张图": "drop_image"})
        done = studio.deliver("r1", judge=True)
        self.assertEqual(done["status"], "OK")
        repeated = [p for p in studio.harness.query("r1")["positions"] if p["use"] == "review" and len(p["requests"]) == 2]
        self.assertEqual([[r["visibility"] for r in p["requests"]] for p in repeated], [["mismatch", "confirmed"]])

    def test_answer_that_cannot_prove_it_saw_the_pictures_is_left_to_a_person(self):
        """执行端说不清收没收到图：不采用，也不当作没有问题。"""
        studio = self.prepare()
        Reader.blind = True
        self.addCleanup(setattr, Reader, "blind", False)
        done = studio.deliver("r1", judge=True)
        self.assertEqual((done["status"], {q["kind"] for q in done["needs"]}), ("NEEDS", {"viewing"}))

    def test_review_without_permission_says_so(self):
        self.grant["uses"] = ["ideation", "preview"]
        refused = self.prepare().deliver("r1", judge=True)
        self.assertEqual(refused["status"], "DENIED")
        self.assertIn("看图判断没有发出", refused["reasons"][0])


if __name__ == "__main__":
    unittest.main()
