"""普通任务自然带出的新关系：和已列关系按同一套规则比较、计数、分方向择优。开放发现一次没有留。"""

import hashlib
import unittest

from support import Desk, reasons, shown
from test_evidence import Eyes

from cie import deliver
from contracts.search import OPEN

NEW = {"relation": "袋口顺着手的方向", "subject": "取放东西的手", "effect": "单手就能取放", "where": "说明第三句"}
ALIAS = {"relation": "开口朝向随手", "subject": "使用者的手", "effect": "不用换手", "where": "说明末句"}
OTHER = {"relation": "重量压在背带根部", "subject": "背包的人", "effect": "走路不晃", "where": "说明第一句"}


def works(one=None, two=None, second="e1"):
    """甲、乙做到的已列作用相同，各由一种操作做出。"""
    return {"甲": {"effects": {"ra": "e1"}, "discovery": one}, "乙": {"task": ("ra", "Invert"), "effects": {"ra": second}, "discovery": two}}


def first(seed, *names):
    """架构 4.5 的同级次序：按本批记录的展示种子洗牌，与登记次序无关。独立于被测实现另算。"""
    return min(names, key=lambda name: hashlib.sha256(f"delivery:{seed}:{name}".encode()).hexdigest())


class CountTest(unittest.TestCase):
    def new(self, listed):
        return [item.direction for item in listed.delivery.directions if not item.direction.startswith("看")]

    def test_one_finding_reported_any_way_is_one_choice(self):
        """两份方案和已有作用都相同，只有观察报告不同：都没报、一方报、双方同报、同义异名、换个次序，都由主责核能否互换，确证可以就只算一个。"""
        same = {"甲": ["乙"], "乙": ["甲"]}
        for name, one, two, echo in (
                ("都没报", None, None, {}), ("一方报", NEW, None, {"甲": ["乙"]}), ("换一方报", None, NEW, {"乙": ["甲"]}),
                ("双方同报", NEW, NEW, same), ("同义异名", NEW, ALIAS, same), ("换个次序", ALIAS, NEW, same)):
            with self.subTest(name):
                desk = Desk(works(one, two), swaps={"乙甲": "confirmed"}, echo=echo)
                listed = desk.deliver()
                self.assertEqual(len(shown(listed)), 1, shown(listed))
                self.assertEqual(shown(listed)[0][1][0][2], ("乙",) if shown(listed)[0][0] == "甲" else ("甲",), "另一版留着")
                self.assertLessEqual(len(self.new(listed)), 1, "同一处不列成两个方向")

    def test_what_only_one_has_is_kept(self):
        """旧关系相同，只有乙另有对方没有的：不问能不能互换，两份都在，乙多一个归属。"""
        desk = Desk(works(None, NEW), swaps={"乙甲": "confirmed"}, echo={})
        listed = desk.deliver()
        self.assertEqual({name for name, _ in shown(listed)}, {"甲", "乙"})
        self.assertNotIn("interchange", [kind for kind, _ in desk.asked])
        self.assertEqual({name: len(places) for name, places in shown(listed)}, {"甲": 1, "乙": 2})

    def test_not_said_is_not_absent(self):
        """说不清对方有没有：不当成不同，也不合并。"""
        desk = Desk(works(None, NEW), swaps={"乙甲": "confirmed"}, unsure={"乙": ["甲"]})
        listed = desk.deliver()
        self.assertEqual({name for name, _ in shown(listed)}, {"甲", "乙"})
        self.assertNotIn("interchange", [kind for kind, _ in desk.asked])
        self.assertIn("归属待核", reasons(listed)[self.new(listed)[0]]["甲"])


class FairTest(unittest.TestCase):
    """限额只够一个时，新方向与普通方向按同一个洗牌次序，不固定排后，也不保送。"""

    def listed(self, desk, **policy):
        seen = desk.observe()
        found = desk.deliver(**policy)
        self.assertEqual(found.status, "OK", found.reasons)
        return seen, found

    def test_a_new_direction_is_not_always_last(self):
        plain = Desk({"甲": {"effects": {"ra": "e1"}}, "乙": {"task": ("rb", "Vary"), "effects": {"rb": "e1"}}})
        fresh = Desk({"甲": {"effects": {"ra": "e1"}}, "乙": {"task": ("rb", "Vary"), "effects": {}, "discovery": NEW}})
        for desk in (plain, fresh):
            took = set()
            for seed in range(64):
                listed = self.listed(desk, top=1, total=1, seed=seed)[1]
                where = {item.direction: item.shown for item in listed.delivery.directions if item.shown or item.held}
                self.assertEqual(len(where), 2)
                (name, _), = shown(listed)
                self.assertEqual(where[first(seed, *where)], (name,))
                took.add(name)
            self.assertEqual(took, {"甲", "乙"})
        backwards = Desk(dict(reversed(list(fresh.works.items()))))
        for seed in (0, 1, 2, 3):
            self.assertEqual(self.listed(fresh, top=1, total=1, seed=seed)[1], self.listed(backwards, top=1, total=1, seed=seed)[1])

    def test_two_new_directions_each_get_theirs(self):
        desk = Desk({"甲": {"effects": {}, "discovery": NEW}, "乙": {"task": ("rb", "Vary"), "effects": {}, "discovery": OTHER}})
        listed = self.listed(desk, top=1, total=2, directions=[OPEN])[1]
        self.assertEqual(sorted(name for name, _ in shown(listed)), ["乙", "甲"])
        self.assertEqual(sorted(item.shown for item in listed.delivery.directions), [("乙",), ("甲",)])
        full, one = self.listed(desk)[1], self.listed(desk, top=1, total=1)[1]
        self.assertEqual(len(shown(one)), 1)
        self.assertTrue(any("整份清单最多" in line for held in reasons(one).values() for line in held.values()))
        self.assertEqual(self.listed(desk)[1], full, "换回来还是原来那份")

    def test_the_order_the_user_gives_is_kept(self):
        desk = Desk({"甲": {"effects": {"ra": "e1"}}, "乙": {"task": ("rb", "Vary"), "effects": {}, "discovery": NEW}})
        for asked, name in (((OPEN, "看ra"), "乙"), (("看ra", OPEN), "甲")):
            for seed in range(6):
                self.assertEqual([item for item, _ in shown(self.listed(desk, top=1, total=1, seed=seed, directions=list(asked))[1])], [name])


BACK = {"relation": "两根带子在背后交叉", "subject": "背后的重量", "effect": "两肩受力均匀", "where": "背后中线", "views": ["cuff"], "seen": "yes"}


class ProofTest(unittest.TestCase):
    """新关系要在 cuff 才看得清。任务自己只要 full，合格的 full 不能替它作证。"""

    def seen(self, found=BACK, pictures=("full", "cuff"), **options):
        """只派一份，返回它的新关系。"""
        self.desk = Eyes({"甲": {"effects": {"ra": "e1"}, "discovery": found}}, {"甲": {view: f"{view}图" for view in pictures}}, **options)
        done = self.desk.observe()
        self.assertEqual(done.status, "OK", done.reasons)
        self.done = done
        return done.features[0].discovery

    def test_only_the_view_that_shows_it_can_prove_it(self):
        self.assertEqual((self.seen().level, self.seen().lack), ("confirmed", None))
        for name, told, change in (
                ("只有正面", "cuff图才看得清，这一版没有出", {"pictures": ("full",)}), ("背面图有问题", "cuff图，这张图有问题", {"flaws": {("甲", "cuff"): "裁掉了一半"}}),
                ("看不清", "看不清", {"found": {**BACK, "seen": "unclear"}}), ("看清了没做到", "没有做到", {"found": {**BACK, "seen": "no"}}),
                ("没有这个视图", "没有这个视图", {"found": {**BACK, "views": ["背面"]}}), ("只写了一半", "没有写明", {"found": {**BACK, "seen": None}}),
                ("旧写法", "没有写明", {"found": NEW}), ("还要另一张", "cuff图才看得清", {"found": {**BACK, "views": ["full", "cuff"]}, "pictures": ("full",)})):
            with self.subTest(name):
                found = self.seen(**change)
                self.assertEqual((found.level, found.relation), ("claimed", BACK["relation"] if name != "旧写法" else NEW["relation"]), "原意留着")
                self.assertIn(told, found.lack)
        self.assertEqual(self.seen({**BACK, "views": ["full"]}, ("full",)).level, "confirmed", "正面看得清的，不要背面")

    def test_a_missing_picture_holds_back_only_what_rests_on_it(self):
        """缺的是新关系的图：方案照常判合格，已列的方向照常择优，新方向里待核。补上之后归位。"""
        self.seen(pictures=("full",))
        self.assertEqual(([item.verdict for item in self.done.verdicts], self.done.gaps), (["qualified"], ()), "不自动补图")
        listed = self.desk.deliver()
        self.assertEqual([(name, [place[0] for place in places]) for name, places in shown(listed)], [("甲", ["看ra"])])
        key = self.done.features[0].discovery.id
        self.assertIn("归属待核", reasons(listed)[key]["甲"])
        self.desk.pictures["甲"]["cuff"] = "cuff图"
        self.assertIn(key, [place[0] for _, places in shown(self.desk.deliver()) for place in places])

    def test_what_is_not_proven_neither_joins_nor_separates(self):
        for change in ({"seen": "no"}, {"seen": "unclear"}):
            desk = Eyes({"甲": {"effects": {"ra": "e1", "rb": "e1"}}, "乙": {"task": ("ra", "Invert"), "effects": {"ra": "e1", "rb": "e1"}, "discovery": {**BACK, **change}}},
                        swaps={"乙甲": "confirmed"})
            listed = desk.deliver()
            self.assertEqual({name for name, _ in shown(listed)}, {"甲", "乙"})
            self.assertFalse({"interchange", "echo"} & {kind for kind, _ in desk.asked})

    def test_the_wrong_picture_undoes_it_and_an_unrelated_one_asks_nothing(self):
        self.seen()
        asked = len(self.desk.asked)
        self.desk.pictures["甲"]["label"] = "无关的图"
        self.desk.look(self.desk.seen, self.desk.judged, self.desk.looked)
        self.assertEqual(self.desk.look(self.desk.seen, self.desk.judged, self.desk.looked).needs, ())
        self.assertEqual(len(self.desk.asked), asked)
        self.desk.pictures["甲"]["cuff"] = "换了一张"
        again = self.desk.look(self.desk.seen, self.desk.judged, self.desk.looked)
        self.assertEqual(({item.kind for item in again.needs}, again.features), ({"viewing"}, ()), "旧的结论不沿用")

    def test_words_alone_still_prove_what_words_can(self):
        desk = Desk({"甲": {"effects": {"ra": "e1"}, "discovery": NEW}})
        self.assertEqual(desk.observe().features[0].discovery.level, "confirmed")


if __name__ == "__main__":
    unittest.main()
