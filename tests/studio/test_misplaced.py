"""成立条件放错栏，看得出来。送拍全文相同不等于条件还在：CEA、锁定和接续都只认条件栏。"""

import json
import unittest

from reassign import LENGTH, ROLES, FeedbackCase
from visual import Reader

RULE = "下摆须塞平"
AGAINST = "下摆不可塞入"
EMPTY = "条件栏是空的"


class MisplacedCase(FeedbackCase):
    """第一案的做法写下摆塞进裤腰，关键关系写裤腰成为整身分界。只改条件写在哪里。"""

    def setUp(self):
        super().setUp()
        self.commission |= {"mode": "PREPLAN"}
        self.replies = json.loads(json.dumps(self.replies, ensure_ascii=False))
        self.said, = next(items for items in self.replies.values() if ROLES in items[0]["proposal"])

    def wrong(self, how):
        """五种写法里的一种。"""
        self.said.update({
            "正确": {"conditions": [RULE]},
            "并进关键关系": {"conditions": [], "key_relations": [f"裤腰成为整身分界\n成立条件：{RULE}"]},
            "只写在说明里": {"conditions": [], "note": f"{RULE}，否则分界不成立"},
            "完全没有写": {"conditions": []},
            "与做法相反": {"conditions": [AGAINST]}}[how])

    def judged(self, how, **agreed):
        """走到清单，返回结果，和主责判第一案时收到的各段全文。"""
        self.setUp()
        self.commission |= agreed
        self.wrong(how)
        outer = self

        class Model(Reader):
            names, seen, facts, works = self.names, [], self.facts, self.effects
        self.now = self.studio(ask=None, executor=Model)
        self.start(self.now)
        done = self.now.deliver("r1", judge=True, stand_in=True)
        self.assertEqual(done["status"], "OK", done)
        mine = outer.id_of(ROLES)
        return done, mine, [(kind, text) for kind, text, _ in Model.seen if kind in ("observation", "appraisal") and f"候选 {mine}" in text]

    def shown(self, done, mine):
        return next(item for item in [*done["list"], *done["not_listed"]] if item["id"] == mine)


class MisplacedTest(MisplacedCase):
    def test_a_condition_in_its_place_adds_nothing(self):
        done, mine, asked = self.judged("正确")
        self.assertEqual(self.shown(done, mine)["conditions"], [RULE])
        self.assertEqual({kind for kind, _ in asked}, {"observation", "appraisal"})
        for _, text in asked:
            self.assertEqual((text.count(RULE), EMPTY in text), (1, False))
        self.assertNotIn("check", self.shown(done, mine))

    def test_a_condition_hidden_in_the_relations_is_not_passed_on(self):
        """全文与写对时一样，条件栏却是空的。先停下，不出图、不判合格，也不替作者搬。"""
        done, mine, asked = self.judged("并进关键关系")
        self.assertNotIn("appraisal", [kind for kind, _ in asked])
        self.assertIn(mine, [item["id"] for item in done["not_listed"]])
        self.assertFalse(done["complete"])
        told = " ".join(self.shown(done, mine)["reasons"])
        self.assertIn(RULE, told)
        self.assertIn("revise", told)
        self.assertFalse([text for _, text in self.texts() if "选稿预览图" in text and ROLES in text], "条件还没有放回去，先不出它的图")
        # 照写出的办法，由主责改一版，条件回到自己的栏，随后照常出图、照常判，CEA 里也恢复了。
        new = self.now.revise("r1", {
            "parent": mine, "proposal": self.said["proposal"], "key_relations": ["裤腰成为整身分界"], "conditions": [RULE],
            "by": "搭配主责", "stand_in": True, "basis": "原返写了，放错了栏", "keeps": {}})
        self.assertEqual(new["status"], "OK", new)
        self.now.resume("r1")
        after = self.now.deliver("r1", judge=True, stand_in=True)
        fresh = self.shown(after, new["candidate"]["id"])
        self.assertEqual((after["complete"], fresh["conditions"], fresh["verdict"]["verdict"]), (True, [RULE], "qualified"), after)
        self.assertIn(f"\"conditions\": [\"{RULE}\"]", json.dumps(self.now.harness.recorded("r1", "cea")[fresh["cea"]], ensure_ascii=False))

    def test_a_must_waiting_for_its_condition_is_still_owed(self):
        """必保的那一份成立条件放错了栏、等主责改：方案和图都有，仍算欠着，写明等什么。放对了就不欠。"""
        for how, owed in (("并进关键关系", ["required"]), ("正确", [])):
            with self.subTest(how):
                done, *_ = self.judged(how, required=[{"direction": "layer_roles"}], wanted=[])
                self.assertEqual((done["fulfilled"], [item["kind"] for item in done.get("lacking", ())]), (not owed, owed), done.get("lacking"))
                for item in done.get("lacking", ()):
                    self.assertIn("待复核：成立条件", item["why"])
                self.assertEqual(self.now.query("r1").get("lacking"), done.get("lacking"))

    def test_an_empty_condition_is_told_before_judging(self):
        """只写在说明里的，和完全没有写的，送拍全文一样。主责判断前都知道条件栏是空的，另写了说明的也知道有这回事，说明原文不外传。"""
        for how, noted in (("只写在说明里", True), ("完全没有写", False)):
            with self.subTest(how):
                done, mine, asked = self.judged(how)
                self.assertEqual({kind for kind, _ in asked}, {"observation", "appraisal"})
                for kind, text in asked:
                    self.assertEqual((text.count(EMPTY), "说明" in text.split(EMPTY)[1].split("\n")[0], RULE in text), (1, noted, False), kind)
                self.assertIn(EMPTY, " ".join(self.shown(done, mine)["check"]))
                sent = [text for _, text in self.texts() if "选稿预览图" in text and ROLES in text]
                self.assertTrue(sent and not any(EMPTY in text or RULE in text for text in sent), "只告诉判断的一方，不写进送拍")

    def test_both_sides_of_a_contradiction_reach_the_lead(self):
        """做法要塞进去，条件写不可塞入：两句一起、各带自己的栏名交到主责面前，不由程序猜哪句对。"""
        _, _, asked = self.judged("与做法相反")
        self.assertEqual({kind for kind, _ in asked}, {"observation", "appraisal"})
        for _, text in asked:
            self.assertIn(f"做法：{self.said['proposal']}", text)
            self.assertIn(f"成立条件：{AGAINST}", text)

    def test_other_schemes_are_left_alone(self):
        done, _, _ = self.judged("并进关键关系")
        self.assertIn(self.id_of(LENGTH), [item["id"] for item in done["list"]])


if __name__ == "__main__":
    unittest.main()
