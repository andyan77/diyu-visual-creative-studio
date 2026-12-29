"""普通任务自然带出的新关系，从正常入口走到清单、网页和同版 CEA。开放发现一次没有留，提问里也不提示答案。"""

import copy
import unittest
from dataclasses import replace

from test_older import older
from visual import ORDER, Reader, VisualCase

from contracts.search import OPEN

INVERT, RHYTHM, FOLD = ORDER
POCKET = "翻折处同时是一个随手能放票卡的浅袋"
NEW = {"relation": POCKET, "subject": "出门要随手放的小东西", "effect": "袖口从只供看变成能装", "where": "右侧袖口翻折的开口", "views": "袖口", "seen": "yes"}


class NaturalTest(VisualCase):
    """改变袖口的两案，已列的作用相同。"""

    def setUp(self):
        super().setUp()
        self.commission["discovery"] = 0

    def given(self, written, told):
        """written 是方案里真的写了这一处的几案，told 是看图时各报成什么。"""
        self.told, self.replies = told, copy.deepcopy(self.replies)
        for items in self.replies.values():
            for item in items:
                if any(name in item["proposal"] for name in written):
                    item["key_relations"].append(POCKET)

    def model(self):
        case = self

        class Model(Reader):
            names, seen, broken, facts, works = self.names, [], [], self.facts, self.effects

            def observation(self, text, fields, names):
                """只看交到手里的方案和图。方案没写、图里没有的，不报。"""
                found = next((new for name, new in case.told.items() if name in text and POCKET in text), None)
                return {**super().observation(text, fields, names), **({f"new_{key}": value for key, value in found.items() if f"new_{key}" in fields} if found else {})}

            def interchange(self, text, fields, names):
                return {"answer": "confirmed", "basis": "用在这份委托里一样"}

            def echo(self, text, fields, names):
                """逐份看方案里写没写这一处。"""
                schemes = {part.splitlines()[0]: part for part in text.split("候选 ")[1:] if part.startswith("C-") and "做法：" in part}
                able = [name for name, part in schemes.items() if POCKET in part]
                return {name: "看方案和袖口图" if name == "basis" else "、".join(other for other in able if f"{other} 的这一处" not in text.split(f"{name}：")[1].splitlines()[0]) or "无"
                        if name.startswith("also_") else "无" for name in fields}
        self.seen = Model.seen
        return Model

    def begin(self, written=(FOLD,), told=None):
        self.given(written, {FOLD: NEW} if told is None else told)
        self.now = self.studio(executor=self.model(), ask=None)
        started = self.start(self.now)
        self.assertEqual((started["status"], [row["direction"] == OPEN for row in started["plan"]["rows"]]), ("OK", [False] * 3), started.get("reasons"))
        done = self.now.deliver("r1", judge=True)
        self.assertEqual(done["status"], "OK", done.get("reasons") or done.get("needs"))
        return done

    def fresh(self, done):
        return [item for item in done["directions"] if item.get("label")]

    def kinds(self, kind):
        return [text for found, text, _ in self.seen if found == kind]

    def test_it_reaches_the_list_the_picture_and_the_dossier(self):
        done = self.begin()
        way, = self.fresh(done)
        self.assertIn(POCKET, way["label"])
        self.assertEqual({item["id"] for item in done["list"]}, {self.id_of(name) for name in ORDER}, "旧关系相同也没有被并掉")
        item, = [item for item in done["list"] if way["direction"] in [place["direction"] for place in item["placements"]]]
        self.assertEqual(item["id"], self.id_of(FOLD))
        found = item["observed"]["discovery"]
        self.assertEqual({key: found[key] for key in ("source", "level", "relation", "subject", "effect", "where", "id")}, {
            "source": "natural", "level": "confirmed", "id": way["direction"], **{key: NEW[key] for key in ("relation", "subject", "effect", "where")}})
        # 从图找得到同版 CEA，从 CEA 也找得到那张图和这一处关系。
        cea = self.now.query("r1", record=f"cea/{item['cea']}")["content"]
        self.assertEqual((cea["candidate"]["id"], cea["observed"]["discovery"], {image["view"]: image["ref"] for image in cea["images"]}), (item["id"], found, item["images"]))
        self.assertEqual(self.names[item["images"]["cuffs"]], "fold-cuffs")
        self.assertIn(POCKET, cea["candidate"]["key_relations"])
        self.assertEqual(self.now.choose("r1", done["delivery"], item["id"])["status"], "OK")
        self.assertNotIn(POCKET, str(self.now.harness.recorded("r1", "input")), "不写回矩阵")
        self.assertEqual(len(self.kinds("echo")), 1)
        self.assertEqual(self.kinds("interchange"), [], "只有一方做到的，不问能不能互换")
        for text in self.kinds("viewing"):
            self.assertNotIn(POCKET, text)
        pair, = [item for item in self.now.across("r1")["pairs"] if set(item["pair"]) == {self.id_of(RHYTHM), self.id_of(FOLD)}]
        self.assertEqual((pair["relation"], pair["gives"]), ("different", {self.id_of(FOLD): [f"新关系：{NEW['effect']}"]}), "单向有损，不报互补")

    def test_the_order_asks_nothing_again(self):
        done, sent = self.begin(), len(self.texts())
        small = self.now.deliver("r1", {"top": 1, "total": 1})
        self.assertEqual((small["status"], len(small["list"])), ("OK", 1))
        way, = self.fresh(done)
        for wanted in (OPEN, way["direction"]):
            only = self.now.deliver("r1", {"directions": [wanted]})
            self.assertEqual((only["status"], [item["id"] for item in only["list"]]), ("OK", [self.id_of(FOLD)]), only.get("reasons"))
        self.assertEqual(self.now.deliver("r1", {"directions": ["N-没有"]})["status"], "INVALID_INPUT")
        self.assertEqual((self.now.deliver("r1")["delivery"], len(self.texts())), (done["delivery"], sent))

    def test_common_ground_is_read_from_every_picture(self):
        """归纳共同点和核来源的，拿到每份的全部图，不只头一张。放不下时每份一张，写明哪几张没有附上。"""
        self.begin()
        self.assertEqual(self.now.across("r1", judge=True)["status"], "OK")
        every = sorted(["product", "invert-full", "rhythm-full", "rhythm-cuffs", "fold-full", "fold-cuffs"])
        (text, names), = [(text, names) for kind, text, names in self.seen if kind == "habit"]
        self.assertEqual((sorted(names), "没有附上" in text), (every, False))
        self.assertTrue(all("fold-cuffs" in names for kind, text, names in self.seen if kind == "origin" and self.id_of(FOLD) in text))
        self.setUp()
        self.given((FOLD,), {FOLD: NEW})
        model = self.model()
        self.now = self.studio(executor=model, ask=None)
        self.start(self.now)
        self.now.deliver("r1", judge=True)
        model.capabilities = replace(model.capabilities, images=replace(model.capabilities.images, inputs=5))
        self.assertEqual(self.now.across("r1", judge=True)["status"], "OK")
        (text, names), = [(text, names) for kind, text, names in self.seen if kind == "habit"]
        self.assertEqual(sorted(names), ["fold-full", "invert-full", "product", "rhythm-full"])
        self.assertIn(f"没有附上的：{'、'.join(f'{name} 的袖口图' for name in sorted(map(self.id_of, (RHYTHM, FOLD))))}", text)

    def test_an_older_run_goes_on_with_what_it_was_asked(self):
        """以前登记过的看图提问没有问这一处：照登记的正文做完，不重发，也不编出结论。"""
        self.given((FOLD,), {FOLD: NEW})
        with older():
            self.now = self.studio(executor=self.model(), ask=None)
            self.start(self.now)
            before = self.now.deliver("r1", judge=True)
        sent = len(self.texts())
        self.assertFalse([text for text in self.kinds("observation") if "new_relation" in text])
        self.now = self.studio(executor=self.model(), ask=None)
        self.assertEqual((self.now.deliver("r1", judge=True)["delivery"], len(self.texts()), self.fresh(before)), (before["delivery"], sent, []))

    def test_finding_nothing_changes_nothing(self):
        done = self.begin((), {})
        self.assertEqual((self.fresh(done), self.kinds("echo")), ([], []))
        self.assertTrue(self.kinds("interchange"))
        self.assertTrue(done["offers"], "可以互换的，请用户看图确认才并")
        self.assertEqual(self.now.deliver("r1", {"directions": [OPEN]})["status"], "INVALID_INPUT")

    def test_the_same_finding_is_one_choice_however_it_was_reported(self):
        """两案都写了这一处，看图时只有一案报出来、都报了，或换了说法各报一处。"""
        other = {**NEW, "relation": "袖口多了一个能放东西的口", "effect": "手不进包也能取票"}
        for name, told in (("一案报", {FOLD: NEW}), ("都报", {RHYTHM: NEW, FOLD: NEW}), ("换了说法", {RHYTHM: other, FOLD: NEW})):
            with self.subTest(name):
                self.setUp()
                done = self.begin((RHYTHM, FOLD), told)
                way, = self.fresh(done)
                self.assertEqual({item["id"] for item in done["list"]}, {self.id_of(name) for name in ORDER}, "用户没有看图确认，先分开展示")
                self.assertEqual((done["amounts"]["distinct"], done["amounts"]["shown"] if "shown" in done["amounts"] else 3), (2, 3), "展示几份不等于有几种")
                self.assertIn(way["direction"], [offer["direction"] for offer in done["offers"]])
                for offer in done["offers"]:
                    self.assertEqual(self.now.confirm("r1", offer["question_id"], "confirmed")["status"], "OK")
                after = self.now.deliver("r1", judge=True)
                self.assertEqual((len(after["list"]), after["amounts"]["distinct"]), (2, 2))
                pair, = [item for item in self.now.across("r1", judge=True)["pairs"] if set(item["pair"]) == {self.id_of(RHYTHM), self.id_of(FOLD)}]
                self.assertEqual((pair["relation"], pair.get("gives")), ("interchangeable", None), "可以同时采用，也不是互补")

    def test_a_picture_that_does_not_show_it_proves_nothing(self):
        done = self.begin(told={FOLD: {**NEW, "seen": "no"}})
        way, = self.fresh(done)
        self.assertEqual((way["shown"], [item["candidate"] for item in way["held"]]), ([], [self.id_of(FOLD)]))
        self.assertIn("没有做到", way["held"][0]["reason"])
        self.assertIn(self.id_of(FOLD), {item["id"] for item in done["list"]}, "本来的任务照常算数")
        self.assertEqual(self.kinds("echo") + self.kinds("interchange"), [])

    def test_one_more_picture_settles_only_that_scheme(self):
        """只出全身的一案，新关系要看袖口：先待核，用户另要这一张之后只重看它。"""
        self.pictures = {**self.pictures, "衬衫作为外露主层 & 视图：两侧袖口": [str(self.shelf / "fold-cuffs.png")]}
        done = self.begin((INVERT,), {INVERT: NEW})
        way, = self.fresh(done)
        step, = [item["reason"] for item in way["held"]]
        name = self.id_of(INVERT)
        self.assertIn(f"resume --picture {name}/cuffs", step)
        self.assertEqual(self.drawn(), 5, "不自动补")
        self.assertEqual(self.now.resume("r1", pictures=[f"{name}/cuffs"])["status"], "OK")
        self.assertEqual(self.drawn(), 6)
        asked = {kind: len(self.kinds(kind)) for kind in ("viewing", "observation", "appraisal")}
        after = self.now.deliver("r1", judge=True)
        self.assertEqual({kind: len(self.kinds(kind)) - count for kind, count in asked.items()}, {"viewing": 1, "observation": 1, "appraisal": 1})
        self.assertEqual([item["shown"] for item in self.fresh(after)], [[name]])
        for wrong, status in ((f"{name}/cuffs", "CONFLICT"), (f"{name}/collar", "NOT_FOUND"), ("C-没有/full", "NOT_FOUND")):
            self.assertEqual(self.now.resume("r1", pictures=[wrong])["status"], status)
        self.assertEqual(self.drawn(), 6)


if __name__ == "__main__":
    unittest.main()
