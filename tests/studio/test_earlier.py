"""与同一项目以前各次的成果对照：原样再做一遍新增为零，换个说法不算，真正多出来的才算。回看只在诊断时，不进创作。"""

import unittest

from casting import CastingCase

from contracts.review import Feature, Trait
from studio.earlier import added

AGAIN = {"放在家里的窗边": "人物坐在窗边的椅子上，把手提包摆在腿上", "放到街头": "人物在街头快步走过，手提包换到另一侧"}


def made(verdicts=None, parents=None, alike=True, **effects):
    """方案 → 在两项关系上的作用，写问号的是看不清。"""
    features = {name: Feature(name, "T", "full", {
        key: Trait("unknown" if effect == "?" else effect, "confirmed") for key, effect in zip(("ra", "rb"), pair, strict=True)}, "主责", True, "看过")
        for name, pair in effects.items()}
    return {"features": features, "verdicts": {name: "qualified" for name in effects} | (verdicts or {}), "parents": parents or {}, "alike": alike}


class AddedTest(unittest.TestCase):
    """四种情形各一：只换表现、深化后首次成立、同一机制有独立价值、真正新增机制。"""

    BEFORE = {"r1": made(甲=("e1", "e1"), 乙=("e2", "e1"), 半=("e1", "e3"), verdicts={"半": "rejected"})}

    def add(self, now, kinds, before=None):
        return added(now, self.BEFORE if before is None else before, kinds)

    def test_the_same_again_adds_nothing(self):
        found = self.add(made(丙=("e1", "e1"), 丁=("e2", "e1")), {"靠对比": ("甲", "丙"), "靠垂坠": ("乙", "丁")})
        self.assertEqual((found["choices"], found["mechanisms"], found["effects"]), ([], [], []))
        self.assertEqual(found["again"], [{"candidate": "丁", "like": ["乙"]}, {"candidate": "丙", "like": ["甲"]}])

    def test_a_new_use_of_an_old_mechanism_and_a_new_mechanism(self):
        found = self.add(made(丙=("e3", "e1"), 丁=("e3", "e2")), {"靠对比": ("甲", "丙"), "靠垂坠": ("乙",), "靠留白": ("丁",)})
        self.assertEqual({item["candidate"]: item["mechanism"] for item in found["choices"]}, {"丙": "known", "丁": "new"})
        self.assertEqual(found["mechanisms"], ["靠留白"])
        self.assertEqual({(item["relation"], item["effect"]) for item in found["effects"]}, {("ra", "e3"), ("rb", "e2")})

    def test_first_time_it_holds_after_being_worked_on(self):
        found = self.add(made(成=("e1", "e3"), parents={"成": "半"}), {"靠对比": ("甲", "成"), "靠垂坠": ("乙",)})
        self.assertEqual(found["matured"], [{"candidate": "成", "from": "半"}])
        self.assertEqual([item["candidate"] for item in found["choices"]], ["成"], "以前那份没有合格，不算已经有过")

    def test_the_same_version_brought_along_is_not_counted_again(self):
        found = self.add(made(甲=("e1", "e1"), 丙=("e3", "e1")), {"靠对比": ("甲", "丙"), "靠垂坠": ("乙",)})
        self.assertEqual((found["brought"], [item["candidate"] for item in found["choices"]]), (["甲"], ["丙"]))

    def test_two_alike_in_one_batch_are_one(self):
        found = self.add(made(丙=("e3", "e1"), 丁=("e3", "e1")), {"靠对比": ("甲", "丙", "丁"), "靠垂坠": ("乙",)})
        self.assertEqual((len(found["choices"]), len(found["again"])), (1, 1))

    def test_what_is_unclear_is_neither(self):
        found = self.add(made(丙=("?", "e1")), {"靠对比": ("甲", "丙"), "靠垂坠": ("乙",)})
        self.assertEqual((found["choices"], found["again"], [item["candidate"] for item in found["unclear"]]), ([], [], ["丙"]))
        self.assertIsNone(self.add(made(丙=("e3", "e1")), {})["mechanisms"], "没有归过类，不当成零")

    def test_other_relations_only_the_mechanism_can_tell(self):
        """以前那次看的关系不同，作用没法比：靠的是同一种就说不清，不是同一种才算新增。"""
        before = {"r1": made(甲=("e1", "e1"), alike=False)}
        for kinds, told in (({"靠对比": ("甲", "丙")}, ([], 1)), ({"靠对比": ("甲",), "靠留白": ("丙",)}, (["丙"], 0)), ({}, ([], 1))):
            found = self.add(made(丙=("e3", "e1")), kinds, before)
            self.assertEqual(([item["candidate"] for item in found["choices"]], len(found["unclear"])), told)


class EarlierTest(CastingCase):
    def test_another_batch_of_the_same_adds_nothing(self):
        """同样的任务再做一批，换了说法、换了图：这一批自己看是两份不同，和以前比新增为零，花掉的照样列出。"""
        self.begin()
        for key, text in AGAIN.items():
            self.replies[key][0]["proposal"] = text
        first = {item["candidate"] for item in self.ok(self.now.across("r1"))["standing"]}
        self.studio()
        self.ok(self.now.run("r2", self.commission, self.matrix, self.another(), paths=self.paths, rehearse=True))
        self.now.deliver("r2")
        found = self.ok(self.now.across("r2", earlier=True))
        self.assertEqual((found["status"], [item["relation"] for item in found["pairs"]]), ("OK", ["complementary"]))
        added = found["earlier"]
        self.assertEqual((added["with"], added["choices"], added["mechanisms"], added["effects"], added["each"]), (["r1"], [], [], [], None))
        self.assertEqual({name for item in added["again"] for name in item["like"]}, first)
        self.assertEqual(added["spent"], {"calls": 6, "images": 4})

    def test_what_is_new_is_counted_and_nothing_is_told_to_the_maker(self):
        self.begin()
        self.ok(self.extend("r2", fill=[{"relation": "scene", "effect": "stage"}], grant=self.another()))
        self.now.deliver("r2")
        sent = len(self.texts())
        found = self.ok(self.now.across("r2", earlier=True))["earlier"]
        self.assertEqual([(self.scheme(item["candidate"]), item["mechanism"]) for item in found["choices"]], [("stage", "new")])
        self.assertEqual((found["mechanisms"], len(found["brought"])), (["靠光线先照亮包"], 2))
        self.assertEqual(found["each"], {"calls": 2.0, "images": 1.0}, "舞台那项只看场景，构思一次、全景一张")
        self.assertEqual(len(self.texts()), sent, "对照不派发")
        self.studio()
        self.ok(self.extend("r3", "r2", fill=[{"relation": "scene", "effect": "field"}], grant=self.another("casting-3")))
        told = "".join(text for key, text in self.texts() if key in {row["request_id"] for row in self.mine("r3")})
        for said in ("靠光线先照亮包", "靠环境衬出包", "追光", "快步走过"):
            self.assertNotIn(said, told, "归类和以前的方案不进创作")

    def test_what_could_not_be_compared_is_said(self):
        self.begin()
        for run_id, change in (("r2", {"text": "只为手提包做一组海报。"}), ("r3", {})):
            self.studio()
            self.ok(self.now.run(run_id, {**self.commission, **change}, self.matrix, self.another(run_id), paths=self.paths, rehearse=True))
        self.now.deliver("r3")
        found = self.ok(self.now.across("r3", earlier=True))["earlier"]
        self.assertEqual((found["with"], [item["run"] for item in found["partial"]]), (["r1"], ["r2"]))
        self.assertIn("委托不同", found["partial"][0]["why"])

    def test_the_four_grounds_stand_apart(self):
        self.verdicts = {"street": "rejected"}
        self.begin()
        found = {self.scheme(item["candidate"]): item for item in self.ok(self.now.across("r1"))["standing"]}
        self.assertEqual({name: item["quality"]["verdict"] for name, item in found.items()}, {"home": "qualified", "street": "rejected"})
        self.assertEqual((found["home"]["use"], found["home"]["only"]), (["scene=home"], ["人物安静看着商品", "场景在家里的窗边"]))
        for item in found.values():
            self.assertEqual(set(item), {"candidate", "quality", "novelty", "use", "only"}, "分开列，没有总分")
            self.assertIn("以前有没有做过未知", item["novelty"]["compared"])


if __name__ == "__main__":
    unittest.main()
