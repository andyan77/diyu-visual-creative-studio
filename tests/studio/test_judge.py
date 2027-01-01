"""模型判断：每个问题单独发、看不到不该看的，回答标明未经校准，不合要求的留给人。"""

import json
import unittest

from visual import ORDER, Reader, VisualCase

INVERT, RHYTHM, FOLD = ORDER


class JudgeTest(VisualCase):
    def prepare(self, faults=None, broken=()):
        Reader.names, Reader.broken, Reader.seen = {**self.names}, list(broken), []
        studio = self.studio(faults, executor=Reader, ask=None)
        self.start(studio)
        return studio

    def test_after_a_continuation_only_what_is_new_is_judged(self):
        """接续带来的判断不再花次数。新运行里只多问没有判过的。"""
        studio = self.prepare()
        first = studio.deliver("r1", judge=True)
        self.assertEqual(first["status"], "OK")
        seen = len(Reader.seen)
        done = studio.extend("r2", "r1", {**self.grant, "id": "visual-2"})
        self.assertEqual((done["status"], done["complete"]), ("OK", True), done)
        listed = studio.deliver("r2", judge=True)
        self.assertEqual((listed["status"], len(Reader.seen), [item["id"] for item in listed["list"]]), ("OK", seen, [item["id"] for item in first["list"]]))
        kept, = [item["id"] for item in first["list"] if INVERT in item["proposal"]]
        studio.extend("r3", "r1", {**self.grant, "id": "visual-3"}, candidates=[item["id"] for item in first["list"] if item["id"] != kept])
        listed = studio.deliver("r3", judge=True)
        self.assertEqual((listed["status"], {kind for kind, *_ in Reader.seen[seen:]}), ("OK", {"ranking"}), "少了一版，只有排序要重作")
        self.assertFalse([text for _, text, _ in Reader.seen[seen:] if kept in text or INVERT in text])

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

    def test_the_brief_goes_with_every_judgment_even_without_product_pictures(self):
        """委托没有附图时，除独立观察外，每个判断照样收到委托、商品事实和必须保持的条件。"""
        self.commission = {key: value for key, value in self.commission.items() if key not in ("images", "shown")}
        studio = self.prepare()
        self.assertEqual(studio.deliver("r1", judge=True)["status"], "OK")
        for kind, text, _ in Reader.seen:
            told = [self.commission["text"] in text, "六粒深色扣子" in text, "必须保持：" in text]
            self.assertEqual(told, [kind != "viewing"] * 3, kind)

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

    def test_each_one_gets_what_the_product_is_but_the_viewer(self):
        """委托写明的一件东西：已定的状态和只属于它的事实，构思、出图和各项判断都收到同一份。独立观察一个字也没有。"""
        told = ["shirt：蓝衬衫（核心商品，已经定下", "shirt 已经定下：hem=square", "shirt 的事实：衣长正好七十二厘米"]
        self.commission["things"] = [{
            "id": "shirt", "text": "蓝衬衫", "role": "core", "states": [{"dimension": "hem", "state": "square"}], "facts": [{"id": "long", "text": "衣长正好七十二厘米"}]}]
        studio = self.prepare()
        self.assertEqual(studio.deliver("r1", judge=True)["status"], "OK")
        places = studio.harness.query("r1")["positions"]
        for use in ("ideation", "preview"):
            sent = [studio.query("r1", item["requests"][-1]["request_id"])["request"]["sent_text"] for item in places if item["use"] == use]
            self.assertTrue(sent)
            self.assertTrue(all(line in text for text in sent for line in told), use)
        self.assertEqual({kind for kind, *_ in Reader.seen} & {"viewing", "observation", "appraisal", "ranking"}, {"viewing", "observation", "appraisal", "ranking"})
        for kind, text, _ in Reader.seen:
            self.assertEqual([line in text for line in told], [kind != "viewing"] * 3, kind)
            self.assertEqual("七十二" in text, kind != "viewing", kind)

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
