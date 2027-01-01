"""还缺几份，查询、改派、清单、网页和接续说的都一样，也与逐份列出的分法相符。"""

import unittest

from reassign import LENGTH, RHYTHM, ROLES, FeedbackCase

from studio.desk import Desk

HEM, UNEVEN = ("layer_boundary", "hem_line"), ("cuff_exposure", "uneven")
MET = "需要的作用都已有合格选择"


class ShortageTest(FeedbackCase):
    """先做的两项里，一份两样都做到，另一份两样都没做到。约定两样各要一份。"""

    def setUp(self):
        super().setUp()
        self.effects = {**self.effects, ROLES: ("hem_line", "uneven"), LENGTH: ("waist_line", "even")}
        for direction in self.matrix["search_directions"][:2]:
            direction["operators"][0]["links"] = ["cuff_exposure"]
        for work, shot in ((ROLES, "rhythm-cuffs"), (LENGTH, "back-cuffs")):
            self.pictures[f"{work} & 视图：两侧袖口"] = [str(self.shelf / f"{shot}.png")]
        self.want(HEM, UNEVEN)

    def want(self, *asked):
        self.commission["wanted"] = [{"relation": relation, "effect": effect} for relation, effect in asked]

    def told(self):
        """五处各说缺几份，和改派说的理由。改派在接续之前问，接续会把留着的机会派出去。"""
        listed, asked = self.begin(), self.now.query("r1")
        page = Desk(self.now, "r1", stand_in=True).state({})
        found = {"清单": listed, "查询": asked, "网页": page, "接续": self.now.resume("r1")}
        short = {name: sum(item["short"] for item in told.get("lacking") or () if item.get("kind") == "wanted") for name, told in found.items()}
        return short, " ".join(asked["feedback"]["reasons"])

    def test_every_place_says_the_same(self):
        for asked in ((HEM, UNEVEN), (UNEVEN, HEM)):
            with self.subTest(asked):
                self.setUp()
                self.want(*asked)
                short, said = self.told()
                self.assertEqual(set(short.values()), {1}, short)
                self.assertNotIn(MET, said)

    def test_nothing_is_short_once_both_can_be_handed_over(self):
        self.effects[LENGTH] = ("waist_line", "uneven")
        short, said = self.told()
        self.assertEqual((set(short.values()), MET in said), ({0}, True))

    def test_either_way_of_filling_is_accepted(self):
        """做完仍缺一份：接续时补哪一样都收，不因为清点时恰好把那一份算在哪一样名下就拒绝。补完就交齐。"""
        self.effects[RHYTHM] = ("waist_line", "even")
        cuffs = self.matrix["search_directions"][-1]
        self.matrix["search_directions"].append({**cuffs, "id": "cuff_swap", "priority": 3, "operators": [{
            "op": "Invert", "text": "对调两侧袖口的主次", "scope": "两侧袖口", "fills": [{"relation": UNEVEN[0], "effect": UNEVEN[1]}]}]})
        self.begin()
        self.now.resume("r1")
        done = self.now.deliver("r1", stand_in=True)
        lack, = [item for item in done["lacking"] if item["kind"] == "wanted"]
        self.assertEqual(lack["short"], 1)
        for number, (relation, effect) in enumerate((HEM, UNEVEN)):
            self.assertIn(f"--fill {relation}={effect}", lack["next"], "两种补法都写给人看")
            more = self.now.extend(f"e{number}", "r1", self.grant, fill=[{"relation": relation, "effect": effect}], dispatch=False)
            self.assertEqual(more["status"], "OK", more)
            # 只缺一份，前一次接续占着就轮不到后一次。撤掉再试另一样。
            self.assertEqual(self.now.revoke(f"e{number}", "local-user", "换一样补")["status"], "OK")
        both = self.now.extend("e9", "r1", self.grant, fill=[{"relation": relation, "effect": effect} for relation, effect in (HEM, UNEVEN)], dispatch=False)
        self.assertEqual(both["status"], "INVALID_INPUT", "只缺一份，不能补两份")


if __name__ == "__main__":
    unittest.main()
