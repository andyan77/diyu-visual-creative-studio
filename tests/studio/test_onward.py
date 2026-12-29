"""系统写出的每条下一步，照做都走得通：从提示里取出命令，逐条执行，核收下了什么。

除执行端外都是真实模块。确认、锁定和判断都是替代数据。
"""

import re
import unittest

from reassign import PLACE
from test_desk import Browser
from test_standing import HELD, Chance, StandingCase, aim

from contracts.execution import Receipt

LOCKING = re.compile(r"lock --run (\S+) --candidate (\S+) --relation (\w+)( --release)?")
AGAIN = {"choice": "reexecute", "by": "local-user", "basis": "再做一次"}


def follow(case, told, run_id="r8"):
    """照提示里“另行接续”的部分做：先做的逐项做完，再执行接续命令。返回接续的结果。"""
    first, command = told[told.index("："):].split("执行 extend ")
    if "撤回对这次改派的同意" in first:
        case.withdraw()
    for parent, candidate, relation, release in LOCKING.findall(first):
        case.assertEqual(case.now.lock(parent, candidate, relation, locked=not release)["status"], "OK", told)
    parent, options = re.match(r"--run 新的运行 --from (\S+) --grant 授权文件((?: --\w+ [^\s。]+)+)", command).groups()
    given = {"resume": [], "fill": [], "candidate": [], "basis": []}
    for name, value in re.findall(r"--(\w+) ([^\s。]+)", options):
        given[name].append(value)
    grant = {**case.grant, "id": run_id, "limits": {**case.grant["limits"], **{name: amount + 40 for name, amount in case.grant["limits"].items()}}}
    done = case.now.extend(
        run_id, parent, grant, resumed=given["resume"], fill=[dict(zip(("relation", "effect"), item.split("="))) for item in given["fill"]],
        candidates=given["candidate"] or None, basis="".join(given["basis"]) or None)
    case.assertEqual((done["status"], done.get("refused")), ("OK", []), f"{told}\n{done}")
    return done


class OnwardTest(StandingCase):
    def planned(self, run_id="r2"):
        """各个没有派发的机会现在的下一步。"""
        return {item["opportunity"]: item["next"] for item in self.now.shelf(run_id)["not_sent"] if item["kind"] == "planned"}

    def sealed(self, *names):
        self.begin()
        self.ok(self.extend(grant=self.lend(), fill=aim(*names), dispatch=False))

    def test_locks_that_the_plan_would_change(self):
        """锁定的正是没有派发的任务要改动的：写明是哪一项、先解除。照做两条路都通，撤了权也通。不解除仍拒绝。"""
        for name in ("接续", "解除后恢复", "撤权后接续"):
            with self.subTest(name):
                self.setUp()
                self.sealed("stage", "field")
                self.ok(self.now.lock("r2", self.of("home"), "scene"))
                if name == "撤权后接续":
                    self.now.revoke("r2", "local-user", "停")
                told, = set(self.planned().values())
                self.assertEqual(("不能在原运行派发" in told, "执行 resume" in told), (name == "撤权后接续", name != "撤权后接续"))
                if name == "解除后恢复":
                    self.ok(self.now.lock("r2", self.of("home"), "scene", locked=False))
                    self.assertEqual(self.ok(self.now.resume("r2"))["refused"], [])
                    self.assertTrue(self.told("r2"))
                    continue
                refused = self.extend("r3", "r2", self.another("g3", images=30), resumed=["b2/o1", "b2/o2"])
                self.assertEqual((refused["status"], self.mine("r3")), ("INVALID_INPUT", []))
                self.assertIn("要先解除", refused["reasons"][0])
                self.assertEqual(len(follow(self, told)["plan"]["rows"]), 2)

    def test_a_shortage_behind_a_lock(self):
        """缺的那一类只有会改动锁定的办法：先写解除哪一项，不碰锁定的不写。照做补得上。"""
        next(use for use in self.matrix["search_directions"][0]["operators"] if use["op"] == "Reframe")["links"] = ["cast"]
        self.locked()
        told = {item["what"].rpartition("=")[2].rstrip("）"): item["next"] for item in self.now.query("r1")["lacking"] if item["kind"] == "wanted"}
        self.assertEqual([name for name, line in told.items() if "先解除" in line], ["studio"], told)
        (parent, candidate, relation, release), = LOCKING.findall(told["studio"])
        grant = self.lend()
        self.assertIn("要先解除", self.extend("r2", "r1", grant, fill=aim("studio"))["reasons"][0])
        self.ok(self.now.lock(parent, candidate, relation, locked=not release))
        self.assertEqual(self.ok(self.extend("r3", "r1", {**grant, "id": "g3"}, fill=aim("studio")))["refused"], [])

    def test_only_some_of_them_conflict(self):
        """有的会改动锁定、有的不会：分开各给一条命令，不会的不受牵连，新任务带着锁定。"""
        self.studio({"把场景放到街头": "reject"})
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True))
        self.studio().deliver("r1")
        self.ok(self.extend(grant=self.lend(), fill=aim("stage"), resumed=["b1/o1"], dispatch=False))
        told = self.ok(self.now.lock("r2", self.of("home"), "cast"))["next"]
        waiting = self.planned()
        self.assertEqual((len(set(waiting.values())), told), (2, "。".join(waiting.values())))
        free = next(text for text in waiting.values() if "--release" not in text)
        follow(self, free, "r3")
        self.assertTrue(self.told("r3") and all(HELD in text for text in self.told("r3")))
        follow(self, next(text for text in self.planned().values() if "--release" in text), "r4")
        self.assertEqual(self.got("把场景放到街头", "idea"), 1)

    def test_a_lock_that_needs_review(self):
        """待复核：先重新锁定或解除。值得深化的草稿也一样，照做都接得上。"""
        self.develop["street"] = "换成傍晚"
        home = self.locked()
        self.ok(self.extend(grant=self.lend(), fill=aim("stage"), dispatch=False))
        self.correct(home, "r2", cast="active")
        self.assertEqual({item["status"] for item in self.now.resume("r2")["refused"]}, {"DENIED"})
        draft, = [item for item in self.now.shelf("r2")["drafts"] if item["kind"] == "to_develop"]
        told, = self.planned().values()
        self.assertTrue(all("重新锁定待复核的" in text for text in (told, draft["next"])))
        self.assertEqual(follow(self, "：" + draft["next"], "r3")["gaps"], [])
        follow(self, self.planned()["b2/o1"], "r4")
        self.assertTrue(self.told("r4"))

    def test_a_lock_on_a_version_that_was_not_brought(self):
        """锁定的那一版没有带来，依据的图又打不开了：在这里重新锁定不了，只写解除，照做就接得上。"""
        home = self.locked()
        self.ok(self.extend(grant=self.lend(), candidates=[self.of("street")], fill=aim("stage"), dispatch=False))
        for ref in self.now.harness.recorded("r2", "rehearsal-lock")["cast"]["images"].values():
            (self.now.harness.store.originals / ref).unlink()
        told, = self.planned().values()
        self.assertEqual(self.now.lock("r2", home, "cast")["status"], "NOT_FOUND")
        self.assertEqual(("--release" in told, "重新锁定待复核的" in told), (True, False))
        follow(self, told, "r4")
        self.assertTrue(self.told("r4"))

    def test_a_first_run_whose_task_would_change_the_lock(self):
        """首次运行锁定后照旧能恢复，要另行接续的仍写明先解除。"""
        for way in ("resume", "extend"):
            self.setUp()
            self.studio({"把场景放到街头": "reject"})
            self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True))
            self.studio().deliver("r1")
            self.ok(self.now.lock("r1", self.of("home"), "cast"))
            told, = self.planned("r1").values()
            self.assertIn("可以在原运行执行 resume", told)
            self.assertEqual((self.now.resume("r1") if way == "resume" else follow(self, told))["refused"], [])
            self.assertEqual(self.got("把场景放到街头", "idea"), 1)

    def test_withdrawn_one_by_one_and_handed_over(self):
        """单独撤权的另补一个同样作用的。已转交的到那次运行去看，再照那边写的做。"""
        self.begin()
        self.studio({"把场景换成舞台": "reject"})
        self.ok(self.extend(grant=self.lend(), fill=aim("stage")))
        self.now.revoke("r2", "local-user", "这个不要", self.mine("r2")[0]["request_id"])
        self.studio()
        told, = self.planned().values()
        self.assertIn("--fill scene=stage", told)
        follow(self, "：" + told.partition("时，")[2], "r3")
        self.assertTrue(self.told("r3"))
        self.setUp()
        self.sealed("stage")
        self.ok(self.extend("r3", "r2", self.another("g3", images=20), resumed=["b2/o1"], dispatch=False))
        told, = self.planned().values()
        there = self.planned(re.search(r"shelf --run (\S+)", told)[1])
        follow(self, there["b3/o1"], "r4")
        self.assertTrue(self.told("r4"))

    def test_an_idea_left_half_done_when_the_lock_changed(self):
        """缺关键内容的草稿：锁定没变就补缺，变了写明改回去再补，或另补一个。两条都通。"""
        for way in ("补缺", "改回去", "另补"):
            with self.subTest(way):
                self.setUp()
                home = self.locked()
                self.studio({"把场景换成舞台": "partial"})
                self.ok(self.extend(grant=self.lend(), fill=aim("stage")))
                self.studio()
                if way != "补缺":
                    self.ok(self.now.lock("r2", home, "cast", locked=False))
                draft, = [item for item in self.now.shelf("r2")["drafts"] if item["kind"] == "incomplete"]
                place = self.place("r2", draft["position"])
                self.assertEqual(place["next"], draft["next"])
                if way == "补缺":
                    request, reason = re.search(r"以 (\S+) 为前序再执行（(\w+)）", draft["next"]).groups()
                    self.ok(self.now.redo("r2", request, reason))
                    continue
                refused = self.now.redo("r2", place["request_id"], "fill_gap")
                self.assertEqual((refused["status"], refused["reasons"]), ("CONFLICT", [draft["next"]]))
                if way == "改回去":
                    self.ok(self.now.lock("r2", home, "cast"))
                    self.ok(self.now.redo("r2", place["request_id"], "fill_gap"))
                else:
                    follow(self, "：" + draft["next"].partition("时，")[2])
                    self.assertFalse([text for text in self.told("r8") if HELD in text])

    def test_a_picture_the_user_wants_again(self):
        """带着锁定出过图、没有出成、缺图的，解除之后都能照提示重出，内容不再带已解除的锁定。"""
        for fault in (None, "fail", "no_image"):
            with self.subTest(fault):
                self.setUp()
                home = self.locked()
                self.studio({"视图：全景": fault} if fault else None)
                self.ok(self.extend(grant=self.lend(), fill=aim("studio")))
                self.studio()
                self.ok(self.now.lock("r2", home, "cast", locked=False))
                full = self.place("r2", f"{self.of('studio', 'r2')}/full")
                given = re.search(r"以 (\S+) 为前序再执行（(\w+)）", full["next"] or "")
                self.assertEqual(bool(given), bool(fault))
                request, reason = given.groups() if given else (full["request_id"], "user_request")
                self.ok(self.now.redo("r2", request, reason, "背景颜色不对"))
                line = [row for row in self.mine("r2") if row["position"] == full["position"]]
                self.assertEqual((len(line), line[-1]["state"]), (2, "received"))
                self.assertNotIn(HELD, self.now.query("r2", line[-1]["request_id"])["request"]["sent_text"])

    def test_a_picture_made_before_it_was_locked(self):
        """先出图后锁定，改出的新版没有守住：照提示重出，内容带上锁定。锁定待复核时先不出，写明先处理锁定。"""
        self.begin()
        home = self.of("home")
        rain = self.ok(self.now.revise("r1", {
            "parent": home, "proposal": "人物坐在窗边，低头看着手提包，窗外改成雨天", "key_relations": ["雨天窗光"], "conditions": [], "by": "视觉主责",
            "stand_in": True, "basis": "换天气", "keeps": {}}))["candidate"]["id"]
        self.ok(self.now.resume("r1"))
        self.now.deliver("r1")
        self.correct(rain, cast="active")
        self.ok(self.now.lock("r1", home, "cast"))
        self.now.deliver("r1")
        gap, = [gap for gap in self.now.query("r1")["gaps"] if gap["candidate"] == rain]
        before = self.got(use="image")
        self.correct(home, cast="active")
        refused = self.now.redo("r1", gap["request_id"], "user_request", "人物改回安静看包")
        self.assertEqual((refused["status"], self.got(use="image")), ("CONFLICT", before))
        self.assertIn("请重新锁定或解除", refused["reasons"][0])
        self.correct(home, cast="calm")
        self.ok(self.now.redo("r1", gap["request_id"], "user_request"))
        self.assertEqual(self.got(use="image"), before + 1)
        self.assertIn(HELD, self.now.query("r1", self.mine("r1")[-1]["request_id"])["request"]["sent_text"])

    def test_a_picture_that_waits_for_the_user(self):
        """说不清的、一直没有被收下的：锁定变了就写明改回去才能再执行一次，拒绝也是同一句。照做只多一次。"""
        for name in ("说不清", "没有被收下"):
            with self.subTest(name):
                self.setUp()
                home = self.locked()
                self.studio({"视图：全景": "blind"} if name == "说不清" else None)
                if name != "说不清":
                    send = self.executor.send
                    self.executor.send = lambda sent, *given: Receipt("not_accepted") if "视图：全景" in str(sent) else send(sent, *given)
                self.ok(self.extend(grant=self.lend(), fill=aim("studio")))
                for _ in range(3):
                    self.now.resume("r2")
                self.shift = 120
                self.studio()
                if name == "说不清":
                    self.now.resume("r2")
                place = next(item for item in self.now.query("r2")["positions"] if item["position"].endswith("/full") and item["state"] != "received")
                self.ok(self.now.lock("r2", home, "cast", locked=False))
                told, before = self.place("r2", place["position"])["next"], self.got(use="image")
                self.assertIn("锁定改回写它时那样", told)
                done = self.now.resume("r2", place["request_id"], AGAIN)
                self.assertEqual((done["status"], done["reasons"], self.got(use="image")), ("CONFLICT", [told], before))
                self.ok(self.now.lock("r2", home, "cast"))
                self.ok(self.now.resume("r2", place["request_id"], AGAIN))
                self.assertEqual(self.got(use="image"), before + 1)


class ListedTest(StandingCase):
    """清单 actions 里补稿、补图的下一步，与查询同一个位置说的是同一句，照做走得通。"""

    def same(self, target, done=None):
        """清单对这个位置写的建议。查询的位置和缺口说了怎样做的，清单里须原样有。"""
        done, seen = done or self.now.deliver("r2"), self.now.query("r2")
        action, = [item for item in done["actions"] if item["target"] == target]
        told = [place["next"] for place in seen["positions"] if place["position"] == target]
        told += [gap.get("next") for gap in seen["gaps"] if f"{gap['candidate']}/{gap['view']}" == target]
        self.assertTrue(any(told))
        for text in filter(None, told):
            self.assertIn(text, action["reason"])
        return action

    def again(self, action):
        request, reason = re.search(r"以 (\S+) 为前序再执行（(\w+)）", action["reason"]).groups()
        return self.now.redo("r2", request, reason)

    def test_an_idea_left_half_done(self):
        for name in ("锁定没变", "锁定变了"):
            with self.subTest(name):
                self.setUp()
                self.begin()
                self.studio({"把场景换成舞台": "partial"})
                self.ok(self.extend(grant=self.lend(), fill=aim("stage")))
                self.studio()
                if name == "锁定没变":
                    self.ok(self.again(self.same("b2/o1/s1")))
                    continue
                self.ok(self.now.lock("r2", self.of("home"), "scene"))
                action = self.same("b2/o1/s1")
                self.assertEqual((action["kind"], "为前序" in action["reason"]), ("pause", False))
                follow(self, "：" + action["reason"].partition("时，")[2])
                self.assertTrue(self.told("r8"))

    def test_an_idea_never_taken_when_the_lock_changed(self):
        """不再照旧发出的，清单不同时说按原计划派发。"""
        self.begin()
        self.studio({"把场景换成舞台": "reject"})
        self.ok(self.extend(grant=self.lend(), fill=aim("stage")))
        self.studio()
        self.ok(self.now.lock("r2", self.of("home"), "cast"))
        action = self.same("b2/o1/s1")
        self.assertEqual((action["kind"], "按原计划派发" in action["reason"]), ("pause", False))
        follow(self, action["reason"][action["reason"].index("要另行接续"):])
        self.assertTrue(all(HELD in text for text in self.told("r8")))

    def test_a_picture_whose_lock_needs_review(self):
        """缺图的、图有问题要重出的，要守的锁定待复核：先处理锁定，之后照清单重出。同一次交付里才更正的也算。"""
        for name in ("缺图", "图有问题"):
            with self.subTest(name):
                self.setUp()
                home = self.locked()
                self.studio({"视图：全景": "no_image"} if name == "缺图" else None)
                if name == "图有问题":
                    self.wrong = {"studio-full": "方扣画成了圆扣"}
                self.ok(self.extend(grant=self.lend(), fill=aim("studio")))
                self.studio()
                self.now.deliver("r2")
                target = f"{self.of('studio', 'r2')}/full"
                asked = self.now.harness.recorded("r2", "question")
                item = next(item for key, item in self.now.harness.recorded("r2", "observation").items() if asked[key]["subject"] == home)
                changed = {"schema": "reviews/1", "observations": [{**item, "effects": {**item["effects"], "cast": "active"}}]}
                action, before = self.same(target, self.now.deliver("r2", None, changed)), self.got(use="image")
                self.assertIn("请重新锁定或解除", action["reason"])
                self.assertNotIn("为前序", action["reason"])
                self.ok(self.now.lock("r2", home, "cast", locked=False))
                action, = [item for item in self.now.deliver("r2")["actions"] if item["target"] == target]
                request = re.search(r"以 (\S+) 为前序", action["reason"])[1]
                self.ok(self.now.redo("r2", request, "fill_gap" if "fill_gap" in action["reason"] else "user_request"))
                self.assertEqual(self.got(use="image"), before + 1)

    def test_a_picture_never_taken(self):
        """图没有被受理，有没有锁定都一样：写明用 resume，不叫人重出。照做只出一张。"""
        for held in (False, True):
            with self.subTest(held=held):
                self.setUp()
                self.locked() if held else self.begin()
                self.studio({"视图：全景": "reject"})
                self.ok(self.extend(grant=self.lend(), fill=aim("studio")))
                self.studio()
                action, before = self.same(f"{self.of('studio', 'r2')}/full"), self.got(use="image")
                self.assertEqual(("resume 会沿用原身份重试" in action["reason"], "为前序" in action["reason"]), (True, False))
                self.assertEqual((self.ok(self.now.resume("r2"))["gaps"], self.got(use="image")), ([], before + 1))

    def test_a_picture_that_was_not_allowed(self):
        """接续没有获准补的图：清单写明要另开接续并用 --view 写明，照做就补上。"""
        self.grant = {**self.grant, "limits": {"calls": 40, "images": 3}}
        self.begin()
        gap, = self.now.query("r1")["gaps"]
        self.ok(self.extend(grant=self.lend(), dispatch=False))
        target = f"{gap['candidate']}/{gap['view']}"
        self.assertIn("用 --view 写明它", self.same(target)["reason"])
        self.assertEqual(self.ok(self.extend("r3", "r2", self.another("g3", images=20), views=[target]))["gaps"], [])


class AgreedTest(Browser, Chance):
    def withdraw(self):
        """像用户一样重新打开网页，找到自己同意过的那一问，改选跳过。"""
        self.open()
        agreed, = [item for item in self.state()["feedback"]["offers"] if item["answer"] == "confirmed"]
        self.assertEqual(self.get("confirm", {"question": agreed["question_id"], "answer": "skipped"})[0], 200)
        self.now = self.studio()

    def test_a_chance_the_user_agreed_to_change(self):
        """已同意改派还没有派发：在原运行恢复，或先撤回同意再接续。撤了权的只写后一种。照做都只做一次。"""
        for revoked, way in ((False, "resume"), (False, "extend"), (True, "extend")):
            with self.subTest(revoked=revoked, way=way):
                self.setUp()
                self.replaced()
                if revoked:
                    self.now.revoke("r1", "local-user", "停")
                told = next(item["next"] for item in self.now.shelf("r1")["not_sent"] if item.get("opportunity") == PLACE and item["kind"] == "planned")
                self.assertEqual("执行 resume" in told, not revoked)
                refused = self.now.extend("r2", "r1", {**self.grant, "id": "r2"}, resumed=[PLACE])
                self.assertEqual((refused["status"], self.got()), ("CONFLICT", (0, 0)))
                self.assertIn(told, refused["reasons"][0])
                if way == "resume":
                    self.now.resume("r1")
                else:
                    follow(self, told)
                self.assertEqual(self.got(), (0, 1) if way == "resume" else (1, 0))


if __name__ == "__main__":
    unittest.main()
