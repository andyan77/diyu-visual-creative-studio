"""约定全池几个不同，和交出的这几份彼此不同，是两件事。说得清的给出同一组证明，说不清的写明缺哪一对。"""

import unittest

from test_distinct import DistinctCase

HOME, ACTIVE = {"relation": "scene", "effect": "home"}, {"relation": "cast", "effect": "active"}


class SameGroupTest(DistinctCase):
    """甲（家里的场景）有两份做得到，乙（正在使用商品）只有第三份做得到。"""

    def setUp(self):
        super().setUp()
        self.third(fills=[ACTIVE])
        self.matrix["search_directions"][0]["operators"] = self.matrix["search_directions"][0]["operators"][:3]
        # 另有一项光线，只用来证实谁与谁不同。
        self.matrix["relations"].append({
            "id": "light", "label": "光线", "dimensions": ["place"], "observe": "全景里的光线", "views": ["full"],
            "effects": [{"id": "day", "text": "白天的光"}, {"id": "night", "text": "夜里的灯"}]})
        real, seen, self.light = self.lead, {"home": ("home", "unknown"), "street": ("home", "unknown"), "studio": ("unknown", "active")}, {}

        def lead(question):
            given = real(question)
            if question.kind == "viewing" and "scene" in given["seen"]:
                given["seen"]["light"] = "看得见"
            if question.kind == "observation":
                name = self.scheme(question.subject)
                given["effects"].update(scene=seen[name][0], cast=seen[name][1], light=self.light.get(name, "unknown"))
            return given
        self.lead = lead

    def listed(self, wanted, **light):
        """light 是各份的光线，白天和夜里就是证实不同，没写的看不清。"""
        self.setUp()
        self.agree(wanted, distinct=2, opportunities=3)
        self.light = light
        return self.begin()

    def of_group(self, group):
        return sorted(map(self.scheme, group["candidates"]))

    def test_the_pool_is_enough_but_this_group_is_not_proven(self):
        """只证实了两份甲不同：全池够两个不同的，约定照旧算交齐，但交出的一甲一乙是否不同写明没有核实，缺哪一对也写明。换需求次序不变。"""
        for wanted in ([HOME, ACTIVE], [ACTIVE, HOME]):
            with self.subTest(wanted):
                done = self.listed(wanted, home="day", street="night")
                self.assertEqual((done["fulfilled"], done["group"]["apart"]), (True, False), done.get("lacking"))
                self.assertIn("studio", self.of_group(done["group"]))
                self.assertEqual([sorted(map(self.scheme, pair)) for pair in done["group"]["unclear"]], [self.of_group(done["group"])])
                self.assertIn("交出的这几份之间是不是实质不同，还没有核实", " ".join(done["notices"]))

    def test_one_proven_group_is_named(self):
        """第二份甲与乙证实不同：交这两份，作用、数量和差异由同一组证明。"""
        for wanted in ([HOME, ACTIVE], [ACTIVE, HOME]):
            with self.subTest(wanted):
                done = self.listed(wanted, street="night", studio="day")
                self.assertEqual((done["fulfilled"], done["group"]["apart"], self.of_group(done["group"])), (True, True, ["street", "studio"]))
                self.assertNotIn("还没有核实", " ".join(done["notices"]))

    def test_the_group_is_counted_again_when_one_drops_out(self):
        """那一份后来被判不合格：同组证明随之失效，不留着旧的那一组。"""
        done = self.listed([HOME, ACTIVE], home="day", street="night", studio="day")
        self.assertTrue(done["group"]["apart"])
        asked, saved = self.now.harness.recorded("r1", "question"), self.now.harness.recorded("r1", "appraisal")
        key = next(key for key in saved if self.scheme(asked[key]["subject"]) == "street")
        after = self.now.deliver("r1", None, {"schema": "reviews/1", "appraisals": [{**saved[key], "verdict": "rejected"}]})
        self.assertFalse(after["fulfilled"])
        self.assertNotIn("street", self.of_group(after["group"]) if after.get("group") else [])

    def test_nothing_is_said_when_nothing_was_asked(self):
        """没有约定几个不同的，不多说一句。"""
        self.setUp()
        self.agree([HOME, ACTIVE], opportunities=3)
        done = self.begin()
        self.assertNotIn("group", done)


if __name__ == "__main__":
    unittest.main()
