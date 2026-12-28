"""探索几次、出几份、备选几行：没写照旧，写了上限按能做的来定，写死的照写。都从正常入口看，不派发。"""

import unittest

from packing import PackingCase


class CountingTest(PackingCase):
    def setUp(self):
        super().setUp()
        self.matrix = self.made()["files"]["matrix"]
        self.number = 0

    def planned(self, outputs=1, limits=None, **asked):
        """返回冻结的数目和计划。outputs 是每行出几份。"""
        self.number += 1
        run_id = f"p{self.number}"
        matrix = {**self.matrix, "search_directions": [
            {**item, "operators": [{**use, "outputs": outputs} for use in item["operators"]]} for item in self.matrix["search_directions"]]}
        grant = {**self.grant, "id": run_id, "limits": limits or {"calls": 60}}
        studio = self.studio()
        done = studio.run(run_id, {**self.commission, **asked}, matrix, grant, dispatch=False)
        spec = self.sessions[-1].recorded(run_id, "input")["spec"] if done["status"] != "INVALID_INPUT" else {}
        return {name: spec.get(name) for name in ("opportunities", "max_outputs", "max_candidates")}, done

    def test_nothing_written_is_as_before(self):
        numbers, done = self.planned()
        self.assertEqual(numbers, {"opportunities": 4, "max_outputs": 4, "max_candidates": 12})
        self.assertNotIn("estimate", done["plan"])

    def test_a_limit_lets_the_program_count(self):
        """两个操作各要 3 次才轮完，加 1 次开放发现。每行出两份的，份数跟着翻倍，机会都用得上。"""
        numbers, done = self.planned(opportunity_limit=12)
        self.assertEqual(numbers["opportunities"], numbers["max_outputs"])
        self.assertLessEqual(numbers["opportunities"], 12)
        self.assertEqual(len(done["plan"]["rows"]), numbers["opportunities"])
        self.assertEqual([item for item in done["amounts"]["untried"]], [])
        self.assertIn("委托的上限 12 次", done["plan"]["estimate"])
        double, done = self.planned(outputs=2, opportunity_limit=12)
        self.assertEqual(double["max_outputs"], double["opportunities"] * 2)
        self.assertEqual(len(done["plan"]["rows"]), double["opportunities"])

    def test_what_the_user_limits_is_kept(self):
        free, _ = self.planned(opportunity_limit=12)
        for name, asked, limits in (("份数", {"max_outputs": 5}, None), ("calls", {}, {"calls": 5})):
            with self.subTest(name):
                numbers, done = self.planned(opportunity_limit=12, limits=limits, **asked)
                self.assertEqual(numbers["opportunities"], free["opportunities"])
                self.assertEqual(len(done["plan"]["rows"]), 5)
                self.assertTrue(done["amounts"]["untried"])
                self.assertIn(name, str(done["amounts"]["untried"]))

    def test_what_is_written_is_followed(self):
        numbers, done = self.planned(opportunities=5, max_outputs=3, max_candidates=9)
        self.assertEqual(numbers, {"opportunities": 5, "max_outputs": 3, "max_candidates": 9})
        self.assertEqual(len(done["plan"]["rows"]), 3)
        numbers, done = self.planned(opportunities=5, opportunity_limit=9)
        self.assertEqual(done["status"], "INVALID_INPUT")
        self.assertIn("只能写一个", done["reasons"][0])


if __name__ == "__main__":
    unittest.main()
