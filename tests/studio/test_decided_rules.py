"""锁定工程实施方案第 2.4 节第 4 条，并核应用入口的再执行与恢复。"""

import dataclasses
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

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

    def test_another_run_reuses_the_answer_unless_given_a_new_one(self):
        self.grant["limits"] = {"calls": 9, "fee": 9}
        self.start(self.studio(ask=self.asking("confirmed")))
        self.assertEqual(len(self.asked), 1)
        second = self.start(self.studio(ask=self.asking("rejected")), run_id="r2")
        self.assertEqual((self.asked, second["complete"]), ([], True))
        self.assertIn("Relax", {row["operator"] for row in second["plan"]["rows"]})
        changed = [{**load(self.case, "judgments")[0], "answer": "rejected"}]
        third = self.start(self.studio(ask=self.asking("confirmed")), run_id="r3", judgments=changed)
        self.assertEqual((self.asked, {row["operator"] for row in third["plan"]["rows"]}), ([], {"Vary"}))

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

    def test_two_sessions_ask_once(self):
        self.asked = []

        def slowly(question):
            self.asked.append(question.id)
            time.sleep(0.3)
            return {"question_id": question.id, "answer": "confirmed", "by": question.answer_by, "basis": "看过委托"}
        sessions = [self.studio(ask=slowly) for _ in range(4)]
        with ThreadPoolExecutor() as pool:
            answers = list(pool.map(self.start, sessions))
        self.assertEqual(len(self.asked), 1)
        self.assertEqual({(a["status"], a["complete"]) for a in answers}, {("OK", True)})
        self.assertEqual(len(self.texts()), 3)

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

    def test_misdelivered_redo_is_not_reported_complete(self):
        """重出的一份送达不符：上一版仍可调阅，但本次重出不算完成。"""
        self.start(self.studio())
        studio = self.studio(faults={"袖口露出的数量": "truncate"})
        sent = {p["request_id"]: studio.query("r1", p["request_id"])["request"]["sent_text"] for p in studio.query("r1")["positions"]}
        target = next(key for key, text in sent.items() if "袖口露出的数量" in text)
        done = studio.redo("r1", target, "user_request")
        self.assertFalse(done["complete"])
        (position,) = [p for p in done["positions"] if len(p["requests"]) == 2]
        self.assertEqual(len(position["items"]), 1)
        self.assertIn("packaging_error", position["next"])
        self.assertTrue(studio.redo("r1", position["request_id"], "packaging_error")["complete"])

    def test_two_sessions_run_the_same_plan_once(self):
        with ThreadPoolExecutor() as pool:
            answers = list(pool.map(self.start, [self.studio() for _ in range(4)]))
        self.assertEqual({(a["status"], a["complete"]) for a in answers}, {("OK", True)})
        self.assertEqual(len(self.texts()), 2)

    def test_revoking_reports_what_is_not_confirmed_stopped(self):
        """撤权的返回直接写明哪些执行没有确认停止、仍占并发。"""
        studio = self.studio(faults={"袖口": "blind"})
        self.start(studio)
        done = studio.revoke("r1", "local-user", "停止")
        self.assertEqual(len(done["revoked"]), 1)
        stuck = [p for p in done["positions"] if p["running"]]
        self.assertEqual([(p["running"], p["note"]) for p in stuck], [([stuck[0]["request_id"]], "已撤权，执行端未确认停止")])
        self.assertEqual({p["state"] for p in done["positions"] if not p["running"]}, {"received"})

    def test_query_while_another_session_seals_the_plan(self):
        """查询读完视图后计划才保存：返回保存前的完整状态，不报错。"""
        studio, other = self.studio(), self.studio()
        with mock.patch.object(studio.harness, "record", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            self.start(studio)
        recorded = studio.harness.recorded

        def sealed_meanwhile(run_id, kind):
            self.start(other, dispatch=False)
            return recorded(run_id, kind)

        with mock.patch.object(studio.harness, "recorded", sealed_meanwhile):
            self.assertEqual(studio.query("r1")["status"], "OK")
        self.assertIsNotNone(self.studio().resume("r1")["plan"])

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
