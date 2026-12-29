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

    def opened(self, outputs, cost=None):
        """矩阵声明一种开放发现的做法。"""
        self.matrix["discovery"] = [{"op": "Transfer", "text": "换掉装东西的办法", "scope": "整只包", "observe": "方案里写明的办法", "outputs": outputs, "cost": cost or {}}]

    def test_open_discovery_counts_in_what_the_program_allows(self):
        """开放发现那一行要两份：系统自己定的份数够它用，四次都排得上。用户写明的份数照守，不够就报缺。写明不留开放发现的，不为它多算。"""
        base, _ = self.planned(opportunity_limit=4)
        self.matrix["search_directions"].append({**self.matrix["search_directions"][1], "id": "again", "operators": [{**self.matrix["search_directions"][1]["operators"][0], "scope": "只看侧袋"}]})
        musts = {"required": [{"direction": item["id"]} for item in self.matrix["search_directions"]], "opportunity_limit": 4, "discovery": 1}
        self.opened(1)
        plain, done = self.planned(**musts)
        self.assertEqual((plain, len(done["plan"]["rows"])), (base, 4), "只要一份的，数目不变")
        self.opened(2)
        numbers, done = self.planned(**musts)
        self.assertEqual((done["status"], numbers["max_outputs"], len(done["plan"]["rows"])), ("OK", 8, 4), done.get("reasons"))
        self.assertEqual(self.planned(**musts, max_outputs=4)[1]["status"], "GAP")
        self.assertEqual(self.planned(opportunity_limit=4, discovery=0)[0]["max_outputs"], 4)

    def test_the_trial_gives_open_discovery_what_it_uses(self):
        """开放发现要专用资源的，试排时也给足，不会因此少算机会。"""
        self.opened(2, {"studio_day": 1})
        needy, done = self.planned(opportunity_limit=16, discovery=1, limits={"calls": 60, "studio_day": 1})
        self.assertEqual([item for item in done["amounts"]["untried"]], [])
        self.opened(2)
        self.assertEqual(needy, self.planned(opportunity_limit=16, discovery=1)[0])

    def test_what_the_user_limits_is_kept(self):
        free, _ = self.planned(opportunity_limit=12)
        for name, asked, limits in (("份数", {"max_outputs": 5}, None), ("calls", {}, {"calls": 5})):
            with self.subTest(name):
                numbers, done = self.planned(opportunity_limit=12, limits=limits, **asked)
                self.assertEqual(numbers["opportunities"], free["opportunities"])
                self.assertEqual(len(done["plan"]["rows"]), 5)
                self.assertTrue(done["amounts"]["untried"])
                self.assertIn(name, str(done["amounts"]["untried"]))

    def test_a_candidate_limit_too_small_sends_nothing(self):
        """备选上限装不下必保任务：准许分开交也先停下，一条请求都不发，原因写的是上限。"""
        musts = [{"direction": "occasion", "states": [{"dimension": "use", "state": state}]} for state in ("meeting", "hike")]
        for separate in (None, False, True):
            with self.subTest(separate):
                asked = {**self.commission, "required": musts, "max_candidates": 1, **({} if separate is None else {"separate": separate})}
                run_id, studio = f"c{separate}", self.studio()
                done = studio.run(run_id, asked, self.matrix, {**self.grant, "id": run_id})
                self.assertEqual((done["status"], self.sessions[-1].query(run_id)["positions"]), ("GAP", []))
                self.assertIn("备选上限（max_candidates）是 1 行，做得成的必保任务有 2 项", done["reasons"][0])
                self.assertIs(done["fulfilled"], False)
        self.assertEqual(len(self.planned(required=musts, max_candidates=2, discovery=0)[1]["plan"]["rows"]), 2)

    def test_what_is_written_is_followed(self):
        numbers, done = self.planned(opportunities=5, max_outputs=3, max_candidates=9)
        self.assertEqual(numbers, {"opportunities": 5, "max_outputs": 3, "max_candidates": 9})
        self.assertEqual(len(done["plan"]["rows"]), 3)
        numbers, done = self.planned(opportunities=5, opportunity_limit=9)
        self.assertEqual(done["status"], "INVALID_INPUT")
        self.assertIn("只能写一个", done["reasons"][0])


if __name__ == "__main__":
    unittest.main()
