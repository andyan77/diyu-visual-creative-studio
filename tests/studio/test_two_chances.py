"""I1 最小实例：两次机会、两项必保任务，走到可控端并取回结果。"""

import unittest

from support import StudioCase


class TwoChancesTest(StudioCase):
    case = "two-chances"

    def test_two_isolated_requests_and_their_returns(self):
        studio = self.studio(usage={"fee": 1})
        done = self.start(studio)
        self.assertEqual((done["status"], done["complete"]), ("OK", True))
        self.assertEqual({row["direction"] for row in done["plan"]["rows"]}, {"layer_roles", "cuff_rhythm"})
        self.assertEqual(done["balance"], {"calls": 2, "fee": 2})

        tasks = {row["opportunity"]: row for row in done["plan"]["rows"]}
        received = dict(self.texts())
        self.assertEqual(len(received), 2)
        for position in done["positions"]:
            mine = tasks[position["position"].split("/")[1]]["text"]
            others = [row["text"] for row in tasks.values() if row["text"] != mine]
            sent = received[position["request_id"]]
            self.assertIn(mine, sent)
            for other in others:
                self.assertNotIn(other, sent)
            # 原返能对回本请求收到的那份全文。
            detail = studio.query("r1", position["request_id"])["request"]
            self.assertEqual(detail["sent_text"], sent)
            self.assertIn(detail["sent_ref"][:12], detail["raw"])
            self.assertEqual(detail["task"]["source"]["task_ref"], detail["task"]["version"])

    def test_revoked_after_planning_sends_nothing(self):
        studio = self.studio()
        planned = self.start(studio, dispatch=False)
        studio.revoke("r1", "local-user", "暂不执行")
        after = studio.resume("r1")
        self.assertEqual(self.texts(), [])
        self.assertEqual([item["status"] for item in after["refused"]], ["DENIED", "DENIED"])
        self.assertEqual(after["plan"], planned["plan"])
        self.assertEqual(after["positions"], [])
        self.assertEqual(after["balance"], {"calls": 4, "fee": 4})

    def test_short_balance_reports_gap_and_sends_nothing(self):
        self.grant["limits"] = {"calls": 4, "fee": 1}
        done = self.start(self.studio())
        self.assertEqual(done["status"], "GAP")
        self.assertIn("fee至少需要 2，可用 1", done["reasons"])
        self.assertEqual(self.texts(), [])

    def test_reopen_shows_the_same_record(self):
        first = self.start(self.studio())
        reopened = self.studio()
        self.assertEqual(reopened.query("r1"), first)
        self.assertEqual(self.start(reopened), first)
        self.assertEqual(len(self.texts()), 2)


if __name__ == "__main__":
    unittest.main()
