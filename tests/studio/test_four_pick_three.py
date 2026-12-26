"""I1 有取舍的规划：三次机会选 A′、B、C，并核 A′ 的差别完整到达执行端。"""

import dataclasses
import unittest

from support import StudioCase, load

from studio.express import express

OPENED = "本任务开放：不再要求“突出腰线”，可以改变它"
KEPT = "沿用默认前提：突出腰线"


class FourPickThreeTest(StudioCase):
    case = "four-pick-three"

    def setUp(self):
        super().setUp()
        self.judgments = load(self.case, "judgments")

    def test_breakthrough_reaches_the_executor(self):
        done = self.start(self.studio(), judgments=self.judgments)
        self.assertTrue(done["complete"])
        self.assertEqual([row["operator"] for row in done["plan"]["rows"]].count("Relax"), 1)
        self.assertEqual(done["plan"]["unselected"][0]["text"], "调整上下分界的高低与清晰程度")
        texts = [text for _, text in self.texts()]
        self.assertEqual(len(texts), 3)
        opened = [text for text in texts if OPENED in text]
        self.assertEqual(len(opened), 1)
        self.assertIn("重新决定上下分界落在哪里、由什么形成", opened[0])
        self.assertIn("变化幅度：突破", opened[0])
        self.assertNotIn(KEPT, opened[0])
        self.assertEqual(sum(KEPT in text for text in texts), 2)

    def test_template_that_swallows_the_difference_is_stopped(self):
        """模板把开放写回默认，发送前就被拦下，修好模板后凭运行 ID 继续。"""
        def swallow(spec, matrix, task):
            return tuple(
                dataclasses.replace(part, text=part.text.replace(OPENED, KEPT)) for part in express(spec, matrix, task)
            )
        done = self.start(self.studio(express=swallow), judgments=self.judgments)
        self.assertEqual([item["status"] for item in done["refused"]], ["INVALID_INPUT"])
        self.assertIn("必须送达的内容", done["refused"][0]["reason"])
        self.assertEqual(len(self.texts()), 2)
        self.assertTrue(self.studio().resume("r1")["complete"])
        self.assertEqual(len(self.texts()), 3)

    def test_ten_equivalent_columns_send_the_same_content(self):
        self.start(self.studio(), judgments=self.judgments)
        first = sorted(text for _, text in self.texts())
        self.matrix["dimensions"] = [
            {"id": f"b{i}", "type": "open", "same_as": "boundary"} for i in range(10)
        ] + self.matrix["dimensions"][1:]
        self.matrix["relations"][0]["dimensions"] = [f"b{i}" for i in range(10)]
        self.grant["id"] = "second"
        self.start(self.studio(), run_id="r2", judgments=self.judgments)
        everything = sorted(text for _, text in self.texts())
        self.assertEqual(everything, sorted(first * 2))

    def test_unavailable_breakthrough_is_replaced_and_reported(self):
        self.matrix["search_directions"][0]["operators"][1]["cost"]["reference_access"] = 1
        done = self.start(self.studio(), judgments=self.judgments)
        self.assertEqual({row["operator"] for row in done["plan"]["rows"]}, {"Vary"})
        self.assertEqual(len(done["plan"]["rows"]), 3)
        self.assertEqual(done["plan"]["unresolved_limits"][0]["limit"], "emphasize_waist")
        self.assertTrue(done["complete"])
        self.assertFalse(any(OPENED in text for _, text in self.texts()))


if __name__ == "__main__":
    unittest.main()
