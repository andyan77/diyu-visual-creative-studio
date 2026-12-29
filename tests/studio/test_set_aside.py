"""已经隔离的关系不回流，同一条边界只说一次。只看执行端实际收到的全文，预期由这里独立写出。"""

import unittest

from reassign import FeedbackCase

ASK = "从委托里还没有被已列关系解释的"
CUFFS = "两侧袖口的露出量与节奏"
CLASH = "下摆塞进裤腰时外套扣不上"


class OpenCase(FeedbackCase):
    """三次定向之外留一次开放发现。矩阵另有一条真实互斥。"""

    def setUp(self):
        super().setUp()
        self.commission |= {"mode": "PREPLAN", "discovery": 1, "opportunities": 4}
        self.matrix["dimensions"] += [
            {"id": "hem", "type": "open", "label": "下摆", "states": [{"id": "in", "text": "塞进裤腰"}, {"id": "out", "text": "放在外面"}]},
            {"id": "coat", "type": "open", "label": "外套", "states": [{"id": "shut", "text": "扣上"}, {"id": "open", "text": "敞开"}]}]
        self.matrix["conflicts"] = [{"states": [{"dimension": "hem", "state": "in"}, {"dimension": "coat", "state": "shut"}], "reason": CLASH}]
        next(item for item in self.matrix["relations"] if item["id"] == "layer_boundary")["dimensions"] += ["hem", "coat"]

    def sent(self, *relations):
        """加上这些关系重新走一遍，返回定向请求和开放请求各自实收的全文。"""
        self.setUp()
        self.matrix["relations"] += relations
        self.assertEqual(self.start(self.studio())["status"], "OK")
        texts = [text for _, text in self.texts() if "每项写明 proposal" in text]
        opened, = [text for text in texts if ASK in text]
        directed = sorted(text for text in texts if ASK not in text)
        self.assertEqual(len(directed), 3)
        return directed, opened


class SetAsideTest(OpenCase):
    def test_what_was_set_aside_never_comes_back(self):
        """引用了不存在的维度的关系已经隔离，无论多少条都不出现在任何请求里，有效的一条不少。"""
        base = None
        for count in (0, 1, 50, 100):
            with self.subTest(count):
                directed, opened = self.sent(*({"id": f"断链{n}", "dimensions": ["没有这一列"], "observe": f"失效标记{n}号"} for n in range(count)))
                self.assertEqual([text.count("失效标记") for text in (*directed, opened)], [0, 0, 0, 0])
                self.assertEqual(opened.count(CLASH), 1, "真实互斥照样送到，一次")
                for line in (CUFFS, "全身视图中的上下分界与覆盖位置"):
                    self.assertIn(f"新关系须在它们之外：{line}", opened)
                base = base or (directed, opened)
                self.assertEqual((directed, opened), base, "加了用不了的关系，正文一个字都不变")


class SaidOnceTest(OpenCase):
    def test_a_boundary_with_other_names_is_said_once(self):
        """写明同义的别名并到原来那一条，同一句只说一次。"""
        base = None
        for count in (0, 1, 50):
            with self.subTest(count):
                directed, opened = self.sent(*({"id": f"又名{n}", "same_as": "cuff_exposure", "dimensions": ["cuff"], "observe": CUFFS} for n in range(count)))
                self.assertEqual(opened.count(f"新关系须在它们之外：{CUFFS}"), 1)
                base = base or directed
                self.assertEqual(directed, base)

    def test_different_boundaries_are_both_kept(self):
        """不是同一项关系的，说法只差几个字也都留着，不按字面合掉。"""
        _, opened = self.sent({"id": "cuff_light", "dimensions": ["cuff"], "observe": f"{CUFFS}在侧光下"})
        self.assertEqual((opened.count(f"之外：{CUFFS}\n"), opened.count(f"之外：{CUFFS}在侧光下")), (1, 1))


if __name__ == "__main__":
    unittest.main()
