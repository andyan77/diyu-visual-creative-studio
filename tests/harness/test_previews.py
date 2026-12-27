"""预览图、看图判断、改版与增额：只在已登记的候选和问题上执行。不装 CIE，只用可控执行端。"""

import json
import signal
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor

from support import SearchCase, task

from harness.controlled import draw

IDEAS = {"标题一": [{"proposal": "衬衫在外", "key_relations": ["连续外露"], "conditions": []}],
         "标题二": [{"proposal": "毛衣在外", "key_relations": ["分界在腰"], "conditions": ["腰线可见"]}]}


# 独立的进程，登记改版写到第几条记录时强行结束自己。
KILLED = """
import json, os, signal, sys
sys.path[:0] = json.loads(sys.argv[1])
from harness import Harness
from harness.controlled import ControlledExecutor
home, revision, left = sys.argv[2], json.loads(sys.argv[3]), int(sys.argv[4])
note = Harness._note
def dying(*given, **more):
    global left
    if not left:
        os.kill(os.getpid(), signal.SIGKILL)
    left -= 1
    note(*given, **more)
Harness._note = dying
Harness(home, "me", "p", ControlledExecutor(home + "/controlled"), lambda: 1000.0).revise("s1", revision)
"""


class PreviewCase(SearchCase):
    def start(self, faults=None, images=4, **changes):
        harness = self.search(IDEAS, faults, uses=["ideation", "preview", "review"], limits={"calls": 20, "images": images}, **changes)
        self.first, self.second = (harness.candidates("s1")["placed"][f"b1/o{i}/s1"][0] for i in (1, 2))
        return harness

    def shot(self, candidate, view="full", text="出一张全身图", **changes):
        return task(candidate, text, run_id="s1", grant_id="s1", use="preview", version=candidate, slot=view,
                    returns={"items": 1, "fields": ["caption"], "images": 1}, cost={"images": 1}, **changes)

    def pictures(self, harness):
        return {(item["candidate"], item["view"]): item for item in harness.previews("s1")["previews"]}


class PreviewTest(PreviewCase):
    def test_preview_belongs_to_a_registered_candidate_and_view(self):
        harness = self.start()
        done = harness.submit(self.shot(self.first))
        self.assertEqual(done["position"]["position"], f"{self.first}/full")
        (found,) = harness.previews("s1")["previews"]
        self.assertEqual((found["candidate"], found["view"], found["visibility"], found["width"], found["height"]),
                         (self.first, "full", "confirmed", 96, 128))
        self.assertEqual(harness.open_image("s1", found["ref"])["status"], "OK")
        self.assertEqual(harness.submit(self.shot(self.first))["request"]["request_id"], found["request_id"])
        self.assertEqual((harness.balance("s1")["images"], self.received()), (3, 3))
        # 预览不混进候选的位置，也不成为候选。
        self.assertEqual(sorted(harness.candidates("s1")["placed"]), ["b1/o1/s1", "b1/o2/s1"])

    def test_wrong_subject_is_refused_before_sending(self):
        harness = self.start()
        source = {"plan_ref": self.ref, "batch": "b1", "opportunity": "o1", "task_ref": self.refs[0]}
        two = {"items": 2, "fields": ["caption"], "images": 1}
        for bad in (self.shot("C-没有"), self.shot(self.first, source=source), {**self.shot(self.first), "returns": two, "cost": {"images": 2}},
                    {**self.shot("Q-没有"), "use": "review", "returns": {"items": 1, "fields": ["basis"]}}):
            self.assertEqual(harness.submit(bad)["status"], "INVALID_INPUT")
        self.assertEqual(self.received(), 2)
        # 任务 ID 是一版，版本写成另一版，图就说不清是谁的。
        self.assertEqual(harness.submit({**self.shot(self.first), "version": self.second})["status"], "INVALID_INPUT")
        self.assertEqual(self.received(), 2)
        alone = self.open("r1", id="g1", uses=["preview"], limits={"calls": 2, "images": 2})
        self.assertEqual(alone.submit({**self.shot(self.first), "run_id": "r1", "grant_id": "g1"})["status"], "INVALID_INPUT")

    def test_review_sees_pictures_and_never_draws(self):
        """看图判断收到的就是采用的那张图。它自己不能要求出图。"""
        harness = self.start()
        harness.submit(self.shot(self.first))
        picture = self.pictures(harness)[self.first, "full"]
        harness.record("s1", "question", "Q-1", {"id": "Q-1"})
        look = task("Q-1", "写下看到的", run_id="s1", grant_id="s1", use="review", slot="a1", returns={"items": 1, "fields": ["goods"]},
                    visible=["brief", picture["source"]],
                    images=[{**{k: picture[k] for k in ("source", "version", "media_type", "ref")}, "role": "reference"}])
        done = harness.submit(look)
        self.assertEqual((done["status"], done["request"]["visibility"]), ("OK", "confirmed"))
        self.assertEqual(self.executor.ledger()[done["request"]["request_id"]]["images"], [[picture["ref"]]])
        drawing = {**look, "returns": {"items": 1, "fields": ["goods"], "images": 1}, "cost": {"images": 1}}
        self.assertEqual(harness.submit(drawing)["status"], "INVALID_INPUT")

    def test_bad_or_misdelivered_picture_is_not_adopted(self):
        harness = self.start({"坏图": "bad_image", "漏字": "truncate"})
        harness.submit(self.shot(self.first, text="坏图"))
        harness.submit(self.shot(self.second, text="漏字漏字漏字"))
        self.assertEqual(harness.previews("s1")["previews"], [])
        self.assertEqual(harness.balance("s1")["images"], 2)

    def test_redrawn_picture_replaces_the_old_and_both_are_kept(self):
        harness = self.start(images=1)
        first = harness.submit(self.shot(self.first))["request"]["request_id"]
        old = self.pictures(harness)[self.first, "full"]["ref"]
        again = self.shot(self.first, text="改正扣子")
        redo = {"predecessor": first, "reason": "user_request"}
        # R3：四张上限用完，要求重出先报差额，不自动加限。
        short = harness.submit(again, redo)
        self.assertEqual((short["status"], short["reason"]), ("LIMIT", "余量不足：images 需要 1，可用 0"))
        for _ in range(2):
            self.assertEqual(harness.raise_limits("s1", "多一张", {"images": 1}, "me", "扣子画错了")["balance"]["images"], 1)
        self.assertEqual(harness.raise_limits("s1", "多一张", {"images": 2}, "me", "扣子画错了")["status"], "CONFLICT")
        self.assertEqual(harness.raise_limits("s1", "别人", {"images": 2}, "别人", "想多要")["status"], "DENIED")
        done = [harness.submit(again, redo)["request"]["request_id"] for _ in range(2)]
        self.assertEqual((len(set(done)), harness.balance("s1")["images"], self.received()), (1, 0, 4))
        new = self.pictures(self.attach())[self.first, "full"]
        self.assertEqual((new["request_id"], new["ref"] != old), (done[0], True))
        self.assertEqual(harness.open_image("s1", old)["status"], "OK")

    def test_raise_reaches_every_run_of_the_grant_and_no_other(self):
        harness = self.start(images=1)
        harness.open_run("other", "standalone", self.given)
        harness.raise_limits("s1", "a", {"images": 3}, "me", "再要三张")
        self.assertEqual(harness.balance("other")["images"], 4)
        self.open("r9", id="g9", limits={"calls": 1, "images": 1})
        self.assertEqual(harness.balance("r9")["images"], 1)

    def test_same_raise_counts_once_from_any_run(self):
        """同一授权、同一标识，换运行提交、几处同时提交都只算一次。换授权是另一次。"""
        harness = self.start(images=8)
        harness.open_run("other", "standalone", self.given)
        with ThreadPoolExecutor(8) as pool:
            answers = list(pool.map(lambda run: harness.raise_limits(run, "K1", {"images": 1}, "me", "加一张"), ["s1", "other"] * 4))
        self.assertEqual({(a["status"], a["balance"]["images"]) for a in answers}, {("OK", 9)})
        self.assertEqual(harness.raise_limits("other", "K1", {"images": 2}, "me", "加一张")["status"], "CONFLICT")
        self.open("r9", id="g9", limits={"calls": 1, "images": 1})
        self.assertEqual(harness.raise_limits("r9", "K1", {"images": 1}, "me", "加一张")["balance"]["images"], 2)

    def test_pictures_add_up_across_grants_and_calls_do_not(self):
        """图片张数按项目累计，换授权不重新起算，要继续须明确增额。次数仍按各授权计，别的项目不受影响。"""
        harness = self.start(images=2)
        for name in (self.first, self.second):
            harness.submit(self.shot(name))
        self.open("r2", id="g2", uses=["image_task"], limits={"calls": 5, "images": 2})
        self.assertEqual(harness.balance("r2"), {"calls": 5, "images": 0})
        draw_one = task("t1", "画一张", run_id="r2", grant_id="g2", use="image_task",
                        returns={"items": 1, "fields": ["caption"], "images": 1}, cost={"images": 1})
        self.assertEqual(harness.submit(draw_one)["reason"], "余量不足：images 需要 1，可用 0")
        harness.raise_limits("r2", "一张", {"images": 1}, "me", "再要一张")
        self.assertEqual((harness.submit(draw_one)["status"], harness.balance("r2")["images"]), ("OK", 0))
        self.open("r3", id="g3", limits={"calls": 5})
        self.assertEqual(harness.balance("r3"), {"calls": 5})
        self.assertEqual(self.open("r1", id="g1", project="q", limits={"calls": 5, "images": 2}).balance("r1")["images"], 2)

    def test_stray_picture_is_counted_but_is_no_preview(self):
        """R4：创作调用意外带回图片。原件保留、计入消耗，不当作已核预览。"""
        harness = self.start({"标题一": "stray_image"})
        result = harness.query("s1", self.requests[0])["request"]
        self.assertEqual((result["state"], len(result["result"]["images"]), result["settled"]["images"]), ("received", 1, 1))
        self.assertEqual((harness.balance("s1")["images"], harness.previews("s1")["previews"]), (3, []))
        self.assertEqual(harness.open_image("s1", result["result"]["images"][0]["ref"])["status"], "OK")


class RevisionTest(PreviewCase):
    def revision(self, **changes):
        return {"parent": self.first, "proposal": "衬衫在外，下摆改直", "key_relations": ["连续外露"], "conditions": [], "by": "主责",
                "stand_in": True, "basis": "弧形下摆画不清", "keeps": {"cuffs": "只改下摆，袖口不受影响"}, **changes}

    def test_new_version_keeps_the_named_picture_and_its_source(self):
        harness = self.start()
        for view in ("full", "cuffs"):
            harness.submit(self.shot(self.first, view))
        before = self.received()
        new = harness.revise("s1", self.revision())["candidate"]
        self.assertEqual((new["parent"], new["request_id"], new["id"] != self.first), (self.first, self.requests[0], True))
        found = self.pictures(harness)
        self.assertEqual(found[new["id"], "cuffs"]["ref"], found[self.first, "cuffs"]["ref"])
        self.assertIn("只改下摆，袖口不受影响", found[new["id"], "cuffs"]["reused"])
        self.assertNotIn((new["id"], "full"), found)
        self.assertEqual(harness.candidates("s1")["placed"]["b1/o1/s1"], [self.first, new["id"]])
        self.assertEqual((harness.revise("s1", self.revision())["candidate"]["id"], self.received()), (new["id"], before))

    def test_killed_while_revising_leaves_nothing_half_done(self):
        """登记改版的进程在任何一条记录之前被 SIGKILL：什么都没有留下，照常查询，重来一次即可。"""
        harness = self.start()
        harness.submit(self.shot(self.first, "cuffs"))
        for reached in (0, 1):
            done = subprocess.run([sys.executable, "-B", "-c", KILLED, json.dumps(sys.path), str(self.home), json.dumps(self.revision()), str(reached)])
            self.assertEqual(done.returncode, -signal.SIGKILL)
            again = self.attach()
            self.assertEqual([again.recorded("s1", kind) for kind in ("revision",)] + [len(again.recorded("s1", "candidate"))], [{}, 2])
            self.assertEqual({again.candidates("s1")["status"], again.previews("s1")["status"], again.resume("s1")["status"]}, {"OK"})
        new = harness.revise("s1", self.revision())["candidate"]["id"]
        self.assertEqual(self.attach().candidates("s1")["placed"]["b1/o1/s1"], [self.first, new])

    def test_lost_original_is_told_apart_from_never_drawn(self):
        """原件打不开的照列并写明，沿用它的改版也一样。打不开的不能再沿用。"""
        harness = self.start()
        harness.submit(self.shot(self.first, "cuffs"))
        new = harness.revise("s1", self.revision())["candidate"]["id"]
        (harness.store.originals / self.pictures(harness)[new, "cuffs"]["ref"]).unlink()
        self.assertEqual({key: item.get("lost") for key, item in self.pictures(harness).items()}, {(self.first, "cuffs"): True, (new, "cuffs"): True})
        self.assertEqual(harness.revise("s1", self.revision(proposal="另一版"))["status"], "INVALID_INPUT")

    def test_picture_that_does_not_exist_cannot_be_kept(self):
        harness = self.start()
        self.assertEqual(harness.revise("s1", self.revision())["status"], "INVALID_INPUT")
        self.assertEqual(harness.revise("s1", self.revision(parent="C-没有"))["status"], "NOT_FOUND")
        self.assertEqual(harness.revise("s1", self.revision(keeps={}, proposal=" "))["status"], "INVALID_INPUT")
        self.assertEqual(len(harness.recorded("s1", "candidate")), 2)


if __name__ == "__main__":
    unittest.main()
