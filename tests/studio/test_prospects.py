"""值得深化的几份怎样取舍：看得到各自的依据和代价，选了谁、暂缓了谁、为什么都查得到，换谁先做都走得通。程序不替主责预定谁赢。"""

import unittest

from casting import CastingCase

RIPE, RAW = "home", "street"
# 陌生的那一份：眼下没有过关，只缺一项可以补证的条件。
SHORT = {"street": "包的方扣被手臂挡住，挪开手臂再看"}
NEW = "人物在街头快步走过，手提包贴在身侧，手臂抬高露出方扣"


class ProspectTest(CastingCase):
    def begin(self, **options):
        self.verdicts, self.develop = {RAW: "pending"}, {RIPE: "窗光可以再柔一点", **SHORT}
        super().begin(**options)
        self.ripe, self.raw = self.of(RIPE), self.of(RAW)

    def drafts(self, run_id="r1"):
        return {item["id"]: item for item in self.ok(self.now.shelf(run_id))["drafts"] if item["kind"] == "to_develop"}

    def deepen(self, run_id, chosen, why):
        """只剩一次深化：带走一份，由主责改一版，补图，重判。"""
        self.ok(self.extend(run_id, candidates=[chosen], grant=self.another(f"{run_id}-grant"), basis=why))
        made = self.ok(self.now.revise(run_id, {
            "parent": chosen, "proposal": NEW, "key_relations": ["手臂抬高，方扣露出来"], "conditions": ["手臂不能挡包"],
            "by": "视觉主责", "stand_in": True, "basis": why, "keeps": {}}))["candidate"]["id"]
        self.verdicts, self.develop = {}, {}
        self.ok(self.now.resume(run_id))
        self.ok(self.now.deliver(run_id))
        return made

    def test_both_kinds_show_what_there_is_to_weigh(self):
        self.begin()
        found = self.drafts()
        self.assertEqual({key: (item["verdict"], item["develop"]) for key, item in found.items()}, {
            self.ripe: ("qualified", "窗光可以再柔一点"), self.raw: ("pending", SHORT[RAW])})
        for item in found.values():
            self.assertEqual((item["cost"], "short" in item, "taken" in item, "passed" in item), ({"calls": 6, "images": 2}, False, False, False))
        self.assertIn("场景在街头", found[self.raw]["only"], "放弃它，就没有别的合格方案做到这一类")
        self.assertFalse({"score", "rank"} & set(found[self.raw]), "不合成分数，也不替主责排先后")

    def test_the_unripe_one_can_go_first_and_what_was_put_off_is_on_record(self):
        self.begin()
        made = self.deepen("r2", self.raw, "窗边那份已经能用，街头这份补一处就多一类场景")
        after = self.drafts()
        self.assertEqual(after[self.raw]["taken"], [{"run": "r2", "basis": "窗边那份已经能用，街头这份补一处就多一类场景"}])
        self.assertIn("shelf --run r2", after[self.raw]["next"])
        self.assertEqual(after[self.ripe]["passed"], [{"run": "r2", "instead": [self.raw], "basis": "窗边那份已经能用，街头这份补一处就多一类场景"}])
        self.assertIn(f"--candidate {self.ripe}", after[self.ripe]["next"], "暂缓的照样接得上")
        verdicts = {item.candidate: item.verdict for item in self.now._look("r2")[0].verdicts}
        self.assertEqual(verdicts[made], "qualified")
        found = self.ok(self.now.across("r2", earlier=True))
        self.assertEqual(found["earlier"]["matured"], [{"candidate": made, "from": self.raw}])

    def test_the_ripe_one_can_go_first_just_as_well(self):
        self.begin()
        self.ok(self.extend("r2", candidates=[self.ripe], grant=self.another(), basis="交期近，先把能用的调好"))
        after = self.drafts()
        self.assertEqual((after[self.ripe]["taken"][0]["basis"], after[self.raw]["passed"][0]["instead"]), ("交期近，先把能用的调好", [self.ripe]))
        # 之后又补做暂缓的那一份，两次都查得到。
        self.ok(self.extend("r3", candidates=[self.raw], grant=self.another("casting-3"), basis="交期过了，回头补街头"))
        self.assertEqual([item["run"] for item in self.drafts()[self.raw]["taken"]], ["r3"])
        self.assertEqual([item["run"] for item in self.drafts()[self.raw]["passed"]], ["r2"])

    def test_no_room_says_how_much_is_short_and_spends_nothing(self):
        """额度用完：写差多少，照旧授权接不了，换一份够的就接得上。"""
        self.grant["limits"] = {"calls": 6, "images": 4}
        self.begin()
        item = self.drafts()[self.raw]
        self.assertEqual(item["short"], {"calls": 6, "images": 2})
        self.assertIn("图还差 2", item["next"])
        sent = len(self.texts())
        self.assertEqual(self.drafts()[self.raw], item)
        self.assertEqual(len(self.texts()), sent)
        self.deepen("r2", self.raw, "补额度后先做这一份")
        self.assertEqual(self.drafts()[self.raw]["taken"][0]["run"], "r2")

    def test_nothing_is_deepened_without_leave(self):
        """授权不含这个项目或已到期的，接不了，两边都不变。"""
        self.begin()
        before = self.drafts()
        done = self.extend("r2", candidates=[self.raw], grant={**self.another(), "project": "别的项目"}, basis="先做这一份")
        self.assertNotEqual(done["status"], "OK")
        self.assertEqual(self.drafts(), before)

    def test_not_shown_and_restarted_it_is_still_there(self):
        """因名额没有展示的、重开程序之后，都还找得回，依据照旧。"""
        self.begin()
        self.now.deliver("r1", {"top": 1})
        before = self.drafts()
        self.studio(ask=None)
        self.assertEqual(self.drafts(), before)


if __name__ == "__main__":
    unittest.main()
