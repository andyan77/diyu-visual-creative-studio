"""Harness 不装 CIE 单独执行一项无需探索的任务。"""

import importlib.util
import unittest

from support import HarnessCase, task


class StandaloneTest(HarnessCase):
    def test_cie_is_not_installed_here(self):
        self.assertIsNone(importlib.util.find_spec("cie"))
        self.assertIsNone(importlib.util.find_spec("studio"))

    def test_send_return_save_and_reopen(self):
        harness = self.open(usage={"calls": 1})
        done = harness.submit(task())
        self.assertEqual((done["status"], done["request"]["state"]), ("OK", "received"))
        self.assertEqual(done["request"]["sent_text"], "把标题改短")
        self.assertEqual(done["request"]["visibility"], "confirmed")
        self.assertEqual(done["balance"], {"calls": 4})
        self.assertGreater(done["request"]["metered"]["tokens"], 0)
        harness.close()

        again = self.attach()
        seen = again.query("r1")
        self.assertEqual(seen["positions"][0]["items"], done["position"]["items"])
        self.assertEqual(again.submit(task())["request"]["request_id"], done["request"]["request_id"])
        self.assertEqual(self.received(), 1)


if __name__ == "__main__":
    unittest.main()
