"""重出时附上一张图：附的是该附的那一张，只在头一次登记时选，丢了也不占着名额。"""

import hashlib
import unittest

from casting import CastingCase
from visual import ORDER, VisualCase

from harness.controlled import draw

INVERT, RHYTHM, FOLD = ORDER
WISH = "左袖再高一点"


class RedrawCase(VisualCase):
    def begin(self, faults=None):
        self.now = self.studio(faults)
        return self.start(self.now)

    def used(self, view="cuffs", name=RHYTHM):
        """这一版这个视图现在用的图。"""
        mine = self.id_of(name)
        return next(item for item in self.now.harness.previews("r1")["previews"] if (item["candidate"], item["view"]) == (mine, view))

    def redo(self, request_id, issue=WISH, reason="user_request", **more):
        return self.now.redo("r1", request_id, reason, issue, **more)

    def sent(self, request_id):
        """这一笔实际发出的图和文字。"""
        entry = self.executor.ledger()[request_id]
        return entry["images"][-1], entry["received"][-1]

    def last(self, name=RHYTHM, view="cuffs"):
        return next(item for item in self.now.query("r1")["positions"] if item["position"] == f"{self.id_of(name)}/{view}")["request_id"]

    def goods(self, more):
        """委托再多附几张商品图。"""
        for n in range(more):
            path = self.shelf / f"more-{n}.png"
            path.write_bytes(draw(f"商品 {n}"))
            source = f"商品:另一件 {n}"
            self.paths[source] = path
            self.commission["images"] = [*self.commission["images"], {
                "source": source, "version": "1", "role": "product", "media_type": "image/png", "ref": hashlib.sha256(path.read_bytes()).hexdigest()}]


class BaseTest(RedrawCase):
    def test_each_redraw_starts_from_the_picture_it_follows(self):
        """连着重出两次，各附自己接续的那一张，排在商品图之后。首次出图不附。"""
        self.begin()
        product = self.commission["images"][0]["ref"]
        before = self.used()
        self.assertEqual(self.sent(before["request_id"])[0], [product])
        for wish in (WISH, "两侧袖口都露一样多"):
            before = self.used()
            done = self.redo(before["request_id"], wish)
            self.assertEqual((done["status"], done["base"]), ("OK", f"附了 {before['request_id']} 的图，照它改"))
            pictures, text = self.sent(self.last())
            self.assertEqual(pictures, [product, before["ref"]])
            self.assertIn("随附第 2 张图就是上一张图，照它改画", text)
            self.assertIn(wish, text)
            self.assertNotIn("改版之前", text)
            self.assertNotEqual(self.last(), before["request_id"])

    def test_a_redraw_that_got_nothing_still_starts_from_the_last_picture(self):
        self.begin()
        first = self.used()
        self.now = self.studio({WISH: "fail"})
        self.redo(first["request_id"])
        failed = self.last()
        self.assertEqual(self.redo(failed, None)["base"], f"附了 {first['request_id']} 的图，照它改")
        self.assertEqual(self.sent(self.last())[0][1:], [first["ref"]])

    def test_nothing_to_start_from(self):
        """从来没有得到过图、那张图打不开：照旧按方案重出，并写明这次没有附。"""
        self.begin({"这一张的视图：两侧袖口近景": "fail"})
        name = next(name for name in (RHYTHM, FOLD) if self.last(name) in {
            item["request_id"] for item in self.now.query("r1")["positions"] if item["state"] == "failed"})
        done = self.redo(self.last(name))
        self.assertEqual(done["status"], "OK")
        self.assertIn("没有附上一张图：前面没有得到过图", done["base"])
        shown = self.used(name=name)
        (self.now.harness.store.originals / shown["ref"]).unlink()
        done = self.redo(shown["request_id"], "再改一次")
        self.assertIn(f"没有附上一张图：{shown['request_id']} 的图打不开", done["base"])
        pictures, text = self.sent(self.last(name))
        self.assertEqual(len(pictures), 1)
        self.assertIn("这一张必须改正上面的问题，前后说法不一致的以后面的为准，其余照方案不变。", text)

    def test_five_products_leave_room_for_it_and_six_do_not(self):
        for more, attached in ((4, True), (5, False)):
            with self.subTest(goods=more + 1):
                self.setUp()
                self.goods(more)
                self.assertEqual(self.begin()["complete"], True)
                before = self.used()
                done = self.redo(before["request_id"])
                self.assertEqual(done["status"], "OK", done)
                pictures, _ = self.sent(self.last())
                self.assertEqual((len(pictures), pictures[-1] == before["ref"]), (6, attached))
                self.assertEqual("最多 6 张图" in done["base"], not attached)

    def test_the_same_command_twice_takes_back_the_same_one(self):
        """重复提交取回原来那一笔，那张底图后来丢了也一样。要求不同的照旧拒绝。"""
        self.begin()
        first = self.used()
        self.redo(first["request_id"])
        drawn, mine = self.drawn(), self.last()
        for lost in (False, True):
            if lost:
                (self.now.harness.store.originals / first["ref"]).unlink()
            self.now = self.studio()
            done = self.redo(first["request_id"])
            self.assertEqual((done["status"], self.last(), self.drawn()), ("OK", mine, drawn))
            self.assertIn(f"{mine} 已按同样的要求登记过", done["base"])
            self.assertEqual(self.redo(first["request_id"], "别的要求")["status"], "CONFLICT")

    def test_a_revision_starts_from_the_picture_it_kept(self):
        """改版沿用的图要重出：图只作底，不一致的以新方案为准。"""
        self.begin()
        self.now.deliver("r1")
        shared = self.used()
        new = self.now.revise("r1", {
            "parent": self.id_of(RHYTHM), "proposal": "毛衣照常穿在外，左袖翻出两折，右袖平放，下摆塞入", "key_relations": ["两侧袖口露出不同"], "conditions": [],
            "by": "搭配主责", "stand_in": True, "basis": "下摆外露分散注意", "keeps": {"cuffs": "只改下摆"}})["candidate"]["id"]
        done = self.redo(shared["request_id"], candidate=new)
        self.assertEqual(done["status"], "OK")
        mine = next(item for item in self.now.harness.previews("r1")["previews"] if (item["candidate"], item["view"]) == (new, "cuffs"))
        pictures, text = self.sent(mine["request_id"])
        self.assertEqual(pictures[1:], [shared["ref"]])
        self.assertIn("它是按改版之前的方案出的，与现在的方案不一致的地方以现在的方案为准", text)
        self.assertIn("下摆塞入", text)


class LostTest(RedrawCase):
    def test_a_lost_picture_gives_the_slot_back(self):
        """没有锁定、并发为 1。重出没有被受理，之后底图或商品原图丢了：resume 零新发，余量复原，别的能做，放回原件后再 resume 就发出。"""
        for which in ("底图", "商品原图"):
            with self.subTest(which):
                self.setUp()
                self.grant["concurrency"] = 1
                self.begin()
                first, other = self.used(), self.used("full", INVERT)
                self.now = self.studio({WISH: "reject"})
                before = self.redo(first["request_id"])["balance"]
                mine = self.last()
                lost = self.now.harness.store.originals / (first["ref"] if which == "底图" else self.commission["images"][0]["ref"])
                kept, drawn = lost.read_bytes(), self.drawn()
                lost.unlink()
                done = self.now.resume("r1")
                self.assertEqual((self.drawn(), done["balance"]), (drawn, before))
                self.assertIn("放回", done["refused"][0]["reason"])
                self.assertEqual(self.now.query("r1", mine)["request"]["state"], "not_accepted")
                if which == "底图":
                    self.assertEqual(self.redo(other["request_id"], "扣子再清楚些")["status"], "OK")
                    self.assertEqual(self.drawn(), drawn + 1)
                lost.write_bytes(kept)
                self.now.resume("r1")
                self.assertEqual((self.last(), self.now.query("r1", mine)["request"]["state"]), (mine, "received"))
                self.assertEqual(self.sent(mine)[0][1:], [first["ref"]])


class LockedTest(CastingCase):
    def picked(self, name="home", view="full", run_id="r1"):
        mine = self.of(name)
        return next(item for item in self.now.harness.previews(run_id)["previews"] if (item["candidate"], item["view"]) == (mine, view))

    def test_locked_and_carried_on(self):
        """锁定之后重出，和接续之后在新运行里重出带来的图：都附上一张。"""
        self.begin()
        self.ok(self.now.lock("r1", self.of("street"), "cast"))
        for run_id in ("r1", "r2"):
            with self.subTest(run_id):
                if run_id == "r2":
                    self.ok(self.extend(grant=self.another()))
                before = self.picked(run_id=run_id)
                done = self.ok(self.now.redo(run_id, before["request_id"], "user_request", f"窗帘换成白色，{run_id}"))
                self.assertIn(before["request_id"], done["base"])
                after = self.picked(run_id=run_id)
                self.assertNotEqual(after["request_id"], before["request_id"])
                self.assertEqual(self.executor.ledger()[after["request_id"]]["images"][-1][1:], [before["ref"]])

    def test_a_declined_redraw_keeps_its_picture_when_the_lock_changes(self):
        """带锁定的重出没有被受理。锁定没变，沿用原身份再发。锁定变了，文字按现在的写，底图还是那一张，只收下一次。"""
        for changed in (False, True):
            with self.subTest(changed=changed):
                self.setUp()
                self.begin()
                home, text = self.of("home"), "窗帘换成白色"
                self.ok(self.now.lock("r1", home, "cast"))
                mine = self.now.revise("r1", {
                    "parent": home, "proposal": "人物坐在窗边，低头看着手提包，窗外改成雨天", "key_relations": ["雨天窗光"], "conditions": [], "by": "视觉主责",
                    "stand_in": True, "basis": "换个天气", "keeps": {"full": "只改窗外", "face": "人物不变"}})["candidate"]["id"]
                before = self.picked()
                self.studio({text: "reject"})
                told = self.now.redo("r1", before["request_id"], "user_request", text, mine)
                self.assertEqual(told["status"], "OK", told)
                place, = [item for item in told["positions"] if item["position"] == f"{mine}/full"]
                self.assertEqual(place["state"], "not_accepted")
                held = "必须保持：" + self.now.harness.query("r1", place["request_id"])["request"]["sent_text"].split("必须保持：")[-1].split("\n")[0]
                if changed:
                    self.ok(self.now.lock("r1", home, "cast", locked=False))
                calls = self.now.query("r1")["balance"]["calls"]
                done = self.ok(self.now.resume("r1"))
                after, = [item for item in done["positions"] if item["position"] == f"{mine}/full"]
                self.assertEqual((after["state"], len(after["requests"]), after["requests"][0]), ("received", 1 + changed, place["request_id"]))
                entry = self.executor.ledger()[after["request_id"]]
                self.assertEqual((len(entry["received"]), entry["images"][-1][1:]), (1, [before["ref"]]))
                self.assertEqual((held in entry["received"][0], text in entry["received"][0]), (not changed, True))
                self.assertEqual(calls - done["balance"]["calls"], 1)
                # 重复原来的命令，取回实际发出的那一笔，不再出图。要求不同的照旧拒绝。
                count = lambda: sum(len(item["received"]) for item in self.executor.ledger().values())
                sent, left = count(), self.now.query("r1")["balance"]
                same = self.ok(self.now.redo("r1", before["request_id"], "user_request", text, mine))
                self.assertIn(f"{after['request_id']} 已按同样的要求登记过", same["base"])
                other = self.now.redo("r1", before["request_id"], "user_request", "窗帘换成红色", mine)
                self.assertEqual((other["status"], after["request_id"] in other["reasons"][0]), ("CONFLICT", True), other)
                self.assertEqual((count(), self.now.query("r1")["balance"]), (sent, left))


if __name__ == "__main__":
    unittest.main()
