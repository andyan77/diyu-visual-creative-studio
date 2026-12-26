"""锁定工程实施方案第 2.4 节第 4 条，并核应用入口的再执行与恢复。"""

import dataclasses
import unittest

from support import StudioCase, load

from studio.express import express


class AskOnceTest(StudioCase):
    case = "four-pick-three"

    def asking(self, answer):
        """返回一个会计数的询问方式。answer 为 None 表示问了但没有得到回答。"""
        self.asked = []

        def ask(question):
            self.asked.append(question.id)
            return answer and {"question_id": question.id, "answer": answer, "by": question.answer_by, "basis": "看过委托"}
        return ask

    def test_rule_4_same_question_is_asked_once_and_unknown_is_an_answer(self):
        done = self.start(self.studio(ask=self.asking("unknown")))
        self.assertTrue(done["complete"])
        self.assertEqual({row["operator"] for row in done["plan"]["rows"]}, {"Vary"})
        self.assertIn("判断为未知", done["plan"]["excluded"][0]["reason"])
        reopened = self.studio(ask=self.asking("confirmed"))
        self.assertEqual(self.start(reopened)["plan"], done["plan"])
        reopened.resume("r1")
        self.assertEqual(self.asked, [])
        self.assertEqual(len(self.texts()), 3)

    def test_unanswered_question_is_not_asked_again(self):
        def silent(question):
            self.asked.append(question.id)
            raise TimeoutError("没有等到回答")
        self.asked = []
        with self.assertRaises(TimeoutError):
            self.start(self.studio(ask=silent))
        waiting = self.studio(ask=silent).resume("r1")
        self.assertEqual((waiting["status"], len(self.asked)), ("NEEDS", 1))
        self.assertEqual(waiting["needs"][0]["question_id"], self.asked[0])
        done = self.start(self.studio(ask=silent), judgments=load(self.case, "judgments"))
        self.assertTrue(done["complete"])
        self.assertEqual(len(self.asked), 1)

    def test_answer_from_someone_else_is_not_recorded(self):
        judgments = load(self.case, "judgments")
        wrong = self.start(self.studio(), judgments=[{**judgments[0], "by": "模型"}])
        self.assertEqual(wrong["status"], "INVALID_INPUT")
        self.assertTrue(self.start(self.studio(), judgments=judgments)["complete"])
        changed = self.start(self.studio(), judgments=[{**judgments[0], "answer": "rejected"}])
        self.assertEqual((changed["status"], len(self.texts())), ("CONFLICT", 3))


class ContinueTest(StudioCase):
    case = "two-chances"

    def test_gap_and_misdelivery_are_redone_from_the_original_request(self):
        for fault, reason in (("partial", "fill_gap"), ("truncate", "packaging_error")):
            with self.subTest(fault):
                self.grant["id"] = fault
                studio = self.studio(faults={"袖口露出的数量": fault})
                first = self.start(studio, run_id=fault)
                self.assertFalse(first["complete"])
                (broken,) = [p for p in first["positions"] if p["next"]]
                self.assertIn(reason, broken["next"])
                done = studio.redo(fault, broken["request_id"], reason)
                self.assertTrue(done["complete"])
                self.assertEqual(done["balance"], {"calls": 1, "fee": 1})

    def test_partly_dispatched_run_continues_with_the_rest(self):
        """并发只有 1 且一项结果不明时，另一项不越限发送。对账后只续发未发项，其间模板升级也不影响已发项。"""
        self.grant["concurrency"] = 1
        first = self.start(self.studio(faults={"对调衬衫": "lost"}))
        self.assertEqual([item["status"] for item in first["refused"]], ["LIMIT"])

        def upgraded(spec, matrix, task):
            return tuple(dataclasses.replace(part, text=part.text + "\n") for part in express(spec, matrix, task))
        done = self.studio(express=upgraded).resume("r1")
        self.assertEqual((done["complete"], done["refused"]), (True, []))
        self.assertEqual(len(self.texts()), 2)

    def test_changed_input_needs_a_new_run(self):
        self.start(self.studio())
        self.commission["text"] = "换一个委托"
        self.assertEqual(self.start(self.studio())["status"], "CONFLICT")
        self.assertEqual(len(self.texts()), 2)


if __name__ == "__main__":
    unittest.main()
