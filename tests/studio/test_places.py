"""图位的组合：图的来源 × 能否打开 × 有无未复验的问题，每种都走一遍恢复、错误前序、重出、相同重出、不同要求重出和看新图。

每一步都核出图数、余额、全部缺口、是否完整，以及实发里要改正的问题。
"""

import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path

from visual import ORDER, VisualCase

from harness.controlled import draw

INVERT, RHYTHM, FOLD = ORDER
FLAW, WISH, OTHER = "左袖口画短了", "不要露出袖扣", "露出袖扣"
VIEW = "cuffs"


class PlaceTest(VisualCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.ready = Path(folder.name) / "ready"

    def begin(self):
        """三案都看过图、都合格的一次运行。只跑一次，各种图位从它的副本开始。"""
        if not self.ready.exists():
            studio = self.studio()
            self.start(studio)
            self.assertTrue(studio.deliver("r1")["complete"])
            shutil.copytree(self.home, self.ready)
        shutil.copytree(self.ready, self.home, dirs_exist_ok=True)
        return self.studio()

    def setUp(self):
        super().setUp()
        self.grant["limits"] = {"calls": 90, "images": 30}
        # 重出得到的是另一张图，校验值与别的图都不同，画的内容相同。
        path = self.shelf / "again.png"
        path.write_bytes(draw("重出的袖口"))
        self.names[hashlib.sha256(path.read_bytes()).hexdigest()] = "rhythm-cuffs"
        self.pictures = {
            "左袖翻出两折 & 视图：两侧袖口 & 上一张图有问题": [str(path)], "下摆塞入 & 视图：两侧袖口": [str(path)], **self.pictures}

    # 摆出一种图位

    def child(self, parent):
        return self.now.revise("r1", {
            "parent": parent, "proposal": "左袖翻出两折，下摆塞入", "key_relations": ["两侧袖口露出不同"], "conditions": [],
            "by": "搭配主责", "stand_in": True, "basis": "下摆外露分散注意", "keeps": {VIEW: "只改下摆"}})["candidate"]["id"]

    def flag(self, name, *views, text=FLAW):
        """主责更正对这一版现在这组图的观察，记下问题。返回随后组织的结果。"""
        asked, places = self.now.harness.recorded("r1", "question"), self.now.harness.recorded("r1", "observation")
        for key, answer in places.items():
            if asked[key]["subject"] == name:
                flaws = [{"view": view, "text": text} for view in views]
                done = self.now.deliver("r1", None, {"schema": "reviews/1", "observations": [{**answer, "flaws": flaws}]})
        return done

    def picture(self, name):
        found = self.now.harness.previews("r1")["previews"]
        return next(item for item in found if (item["candidate"], item["view"]) == (name, VIEW))

    def arrange(self, source, lost, flawed):
        """返回这一版，和还有谁也在用这张图。"""
        self.now = self.begin()
        parent = target = self.id_of(RHYTHM)
        if source == "沿用":
            if flawed:
                self.flag(parent, VIEW)
            target = self.child(parent)
            self.now.resume("r1")
        if source == "沿用后重出":
            target = self.child(parent)
            self.now.resume("r1")
            self.now.redo("r1", self.picture(target)["request_id"], "user_request", "机位再低一点", target)
            self.now.deliver("r1")
            if flawed:
                self.flag(target, VIEW)
        if source == "自己出的" and flawed:
            self.flag(parent, VIEW)
        if lost:
            (self.now.harness.store.originals / self.picture(target)["ref"]).unlink()
        return target, [parent] if source == "沿用" else []

    # 核对

    def state(self):
        report = self.now.query("r1")
        gaps = {gap["candidate"]: (gap["flaw"], bool(gap.get("lost")), bool(gap.get("unseen"))) for gap in report["gaps"]}
        self.assertEqual({gap["view"] for gap in report["gaps"]} - {VIEW}, set())
        return self.drawn(), report["balance"]["images"], gaps, report["complete"]

    def sent(self, name):
        text = self.now.query("r1", self.picture(name)["request_id"])["request"]["sent_text"]
        return next((line.partition("：")[2] for line in text.splitlines() if line.startswith("上一张图有问题")), None)

    def walk(self, source, lost, flawed):
        target, others = self.arrange(source, lost, flawed)
        drawn, left, gaps, complete = self.state()
        flaw = FLAW if flawed else None
        # 沿用的图，上一版记下的问题改版也要复验，但改版自己还没有看过。
        stuck = {name: (flaw, lost, False) for name in others if lost or flawed}
        mine = {target: (flaw, lost, bool(flawed and others and not lost))} if lost or flawed else {}
        self.assertEqual((gaps, complete), ({**stuck, **mine}, not (stuck or mine)))
        before, last = (drawn, left, gaps, complete), self.picture(target)["request_id"]

        with self.subTest("resume 不重画"):
            self.now.resume("r1")
            self.assertEqual(self.state(), before)
        with self.subTest("错误前序"):
            # 别的方案的图，和上一版另一个视图的图。
            for wrong in (self.request_of(FOLD, VIEW), *([self.request_of(RHYTHM, "full")] if source != "自己出的" else [])):
                refused = self.now.redo("r1", wrong, "user_request", WISH, target)
                self.assertEqual((refused["status"], self.state()), ("INVALID_INPUT", before))
            self.assertIn(f"现在应接续 {last}", self.now.redo("r1", self.request_of(FOLD, VIEW), "user_request", WISH, target)["reasons"][0])
        with self.subTest("重出"):
            self.assertEqual(self.now.redo("r1", last, "user_request", WISH, target)["status"], "OK")
            asked = "；".join(filter(None, [flaw, WISH]))
            after = (drawn + 1, left - 1, {**stuck, target: (asked, False, True)}, False)
            self.assertEqual((self.state(), self.sent(target)), (after, asked))
        with self.subTest("相同重出"):
            self.assertEqual(self.now.redo("r1", last, "user_request", WISH, target)["status"], "OK")
            self.assertEqual(self.state(), after)
        with self.subTest("不同要求重出"):
            for issue in (OTHER, None, f"{WISH}；{OTHER}"):
                refused = self.now.redo("r1", last, "user_request", issue, target)
                self.assertEqual((refused["status"], self.state()), ("CONFLICT", after))
                self.assertIn(f"请以 {self.picture(target)['request_id']} 为前序", refused["reasons"][0])
        with self.subTest("看过新图才算复验"):
            self.now.deliver("r1")
            self.assertEqual(self.state(), (drawn + 1, left - 1, stuck, not stuck))


    # 组合之外：几版、几张图和几次请求之间的牵连

    def gaps(self):
        return {(gap["candidate"], gap["view"]): (gap["flaw"], bool(gap.get("lost")), bool(gap.get("unseen"))) for gap in self.now.query("r1")["gaps"]}

    def test_problem_found_later_reaches_every_version_that_still_uses_the_picture(self):
        """改版看过没问题之后，上一版又在同一张图上记下问题：改版要再看一次。上一版撤销或自己重出，都不替改版作结论。"""
        self.now = self.begin()
        parent = self.id_of(RHYTHM)
        child = self.child(parent)
        self.now.resume("r1")
        self.assertTrue(self.now.deliver("r1")["complete"])
        # 上一版已经判为不合格，它再有变化也不牵动别的问题，改版仍须在同一次组织里重问。
        judged, asked = self.now.harness.recorded("r1", "appraisal"), self.now.harness.recorded("r1", "question")
        self.now.deliver("r1", None, {"schema": "reviews/1", "appraisals": [
            {**item, "verdict": "rejected"} for key, item in judged.items() if asked[key]["subject"] == parent]})
        self.now = self.studio(ask=None)
        asked = self.flag(parent, VIEW)
        self.assertEqual((asked["status"], [(q["kind"], q["subject"]) for q in asked["needs"]]), ("NEEDS", [("observation", child)]))
        self.assertEqual(self.gaps(), {(parent, VIEW): (FLAW, False, False), (child, VIEW): (FLAW, False, True)})
        self.assertEqual(self.now.redo("r1", self.picture(parent)["request_id"], "user_request", None, parent)["status"], "OK")
        self.assertEqual(self.gaps(), {(parent, VIEW): (FLAW, False, True), (child, VIEW): (FLAW, False, True)})
        self.assertEqual(self.now.redo("r1", self.picture(child)["request_id"], "user_request", None, child)["status"], "OK")
        self.assertEqual((self.sent(child), self.drawn()), (FLAW, 8))

    def test_one_picture_changing_does_not_clear_the_problem_of_another(self):
        """同案两张都有问题：重出一张，另一张的问题照样在，不写要求也能带着原问题重出。独立观察更正时也一样。"""
        self.now = self.begin()
        mine, full, cuffs = self.id_of(RHYTHM), *(self.request_of(RHYTHM, view) for view in ("full", VIEW))
        self.flag(mine, "full", VIEW)
        self.now = self.studio(ask=None)
        viewing = next(v for v in self.now.harness.recorded("r1", "viewing").values() if "很长" in v["seen"].get("cuff_exposure", ""))
        waiting = self.now.deliver("r1", None, {"schema": "reviews/1", "viewings": [{**viewing, "goods": "灰毛衣，下沿露出衬衫"}]})
        self.assertEqual((waiting["status"], waiting["complete"], set(self.gaps())), ("NEEDS", False, {(mine, "full"), (mine, VIEW)}))
        self.assertEqual(self.now.redo("r1", full, "user_request")["complete"], False)
        self.assertEqual(self.gaps()[mine, VIEW], (FLAW, False, True))
        # 再问主责时，写明两处都要复验。
        (question,) = self.now.deliver("r1")["needs"]
        self.assertIn(f"full 先复验原来的问题“{FLAW}”是否已改正。cuffs 先复验原来的问题“{FLAW}”是否已改正", question["text"])
        self.assertEqual((self.now.redo("r1", cuffs, "user_request")["status"], self.sent(mine)), ("OK", FLAW))
        self.assertTrue(self.studio().deliver("r1")["complete"])

    def test_lost_and_flawed_pictures_of_one_scheme_are_both_reported(self):
        self.now = self.begin()
        mine = self.id_of(RHYTHM)
        self.flag(mine, "full")
        (self.now.harness.store.originals / self.picture(mine)["ref"]).unlink()
        done = self.now.deliver("r1")
        self.assertEqual(self.gaps(), {(mine, "full"): (FLAW, False, False), (mine, VIEW): (None, True, False)})
        advice = {item["target"]: item["reason"] for item in done["actions"]}
        self.assertIn(f"不会自动重画。先恢复原件，或以 {self.request_of(RHYTHM, VIEW)} 为前序重出", advice[f"{mine}/{VIEW}"])
        self.assertIn(f"以 {self.request_of(RHYTHM, 'full')} 为前序重出", advice[f"{mine}/full"])
        # 打不开本身就是理由，不必另写。重复提交只算一次。
        first = self.picture(mine)["request_id"]
        for _ in range(2):
            self.assertEqual(self.now.redo("r1", first, "user_request")["status"], "OK")
        self.assertEqual((self.drawn(), self.sent(mine)), (6, None))

    def test_redraw_that_brought_no_picture_keeps_every_requirement(self):
        """重出没有得到图：旧图和它的问题照旧，再出时两次的要求都带上，并且只能接续最后一笔。"""
        self.now = self.begin()
        mine = self.id_of(RHYTHM)
        self.flag(mine, VIEW)
        first = self.picture(mine)["request_id"]
        self.now = self.studio({WISH: "bad_image"})
        self.now.redo("r1", first, "user_request", WISH)
        self.assertEqual(self.gaps(), {(mine, VIEW): (FLAW, False, False)})
        last = next(item for item in self.now.query("r1")["positions"] if item["position"] == f"{mine}/{VIEW}")["request_id"]
        self.now = self.studio()
        refused = self.now.redo("r1", first, "user_request", OTHER)
        self.assertEqual(refused["status"], "CONFLICT")
        self.assertIn(f"请以 {last} 为前序", refused["reasons"][0])
        # 这期间主责在旧图上又记下一处，同样要带上。
        self.flag(mine, VIEW, text=f"{FLAW}；右袖颜色不对")
        self.assertEqual((self.now.redo("r1", last, "fill_gap")["status"], self.sent(mine)), ("OK", f"{FLAW}；右袖颜色不对；{WISH}"))

    def test_changed_mind_continues_the_latest_and_the_later_wish_wins(self):
        self.now = self.begin()
        mine = self.id_of(RHYTHM)
        for wish in (WISH, OTHER):
            self.assertEqual(self.now.redo("r1", self.picture(mine)["request_id"], "user_request", wish)["status"], "OK")
        text = self.now.query("r1", self.picture(mine)["request_id"])["request"]["sent_text"]
        self.assertIn(f"上一张图有问题：{WISH}；{OTHER}\n", text)
        self.assertIn("上面的问题必须全部改正，前后说法不一致的以后面的为准", text)

    def test_reused_picture_is_not_redrawn_under_another_reason(self):
        """沿用的图没有问题也没有写要求时，换成补缺或修正组包的理由同样不出图。"""
        self.now = self.begin()
        child = self.child(self.id_of(RHYTHM))
        self.now.resume("r1")
        for reason in ("fill_gap", "packaging_error", "user_request"):
            self.assertEqual(self.now.redo("r1", self.picture(child)["request_id"], reason, None, child)["status"], "INVALID_INPUT")
        self.assertEqual(self.drawn(), 6)


for _source in ("自己出的", "沿用", "沿用后重出"):
    for _lost in (False, True):
        for _flawed in (False, True):
            def _test(self, given=(_source, _lost, _flawed)):
                self.walk(*given)
            setattr(PlaceTest, f"test_{_source}_{'打不开' if _lost else '能打开'}_{'有问题' if _flawed else '没问题'}", _test)


if __name__ == "__main__":
    unittest.main()
