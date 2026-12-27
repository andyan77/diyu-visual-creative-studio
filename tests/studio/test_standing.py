"""锁定现在有没有效、这次接续答应的做到没有、机会该做哪一项，各只由一处决定。

除执行端外都是真实模块。确认、锁定、选定和判断都是替代数据。
"""

import copy
import unittest

from casting import CastingCase
from reassign import NEW, OLD, PLACE, FeedbackCase

HELD = "已由用户锁定"


def aim(*names):
    return [{"relation": "scene", "effect": name} for name in names]


class StandingCase(CastingCase):
    def told(self, run_id):
        """这次运行自己发出、执行端收下的各笔全文。"""
        mine = {row["request_id"] for row in self.mine(run_id)}
        return [text for key, text in self.texts() if key in mine]

    def locked(self):
        """父运行锁定了家里那一版的人物。"""
        self.begin()
        self.home_id = self.of("home")
        self.ok(self.now.lock("r1", self.home_id, "cast"))
        return self.home_id

    def correct(self, candidate, run_id="r1", **effects):
        """主责更正对这一版的观察。"""
        asked = self.now.harness.recorded(run_id, "question")
        for key, item in self.now.harness.recorded(run_id, "observation").items():
            if asked[key]["subject"] == candidate:
                item["effects"].update(effects)
                self.now.deliver(run_id, None, {"schema": "reviews/1", "observations": [item]})

    def lend(self, matrix=None, **limits):
        return self.another("g2", **{"calls": 30, "images": 20, **limits})


class LockTest(StandingCase):
    """锁定有没有效只有一个结论。封存计划时才写进计划，之后变了就不再照旧要求发。"""

    def test_a_lock_made_after_registering_is_followed(self):
        """登记接续时还没有锁定，差额度没有封存计划。之后才锁定的，照样带给新任务，守没守住也照样看。"""
        self.begin()
        self.assertEqual(self.extend(grant=self.lend(calls=1), fill=aim("studio"))["status"], "GAP")
        self.ok(self.now.lock("r2", self.of("home"), "cast"))
        self.now.raise_limits("r2", "加", {"calls": 20}, "local-user", "补")
        self.people["studio-face"] = "active"
        self.ok(self.now.resume("r2"))
        self.assertTrue(self.told("r2"))
        self.assertTrue(all(HELD in text for text in self.told("r2")))
        done = self.now.deliver("r2")
        self.assertFalse(done["complete"])
        self.assertIn("已锁定的“人物”", str(done["actions"]))

    def test_releasing_after_the_plan_was_sealed_sends_nothing_old(self):
        """封存之后解除：没有收下的不再发，写明命令。照命令再接续，旧要求不跟过去。"""
        home = self.locked()
        self.ok(self.extend(grant=self.lend(), fill=aim("studio"), dispatch=False))
        told = self.ok(self.now.lock("r2", home, "cast", locked=False))
        self.assertIn("extend --run 新的运行 --from r2 --grant 授权文件 --resume b2/o1", told["next"])
        done = self.ok(self.now.resume("r2"))
        self.assertEqual((self.mine("r2"), done["complete"], done["next"]), ([], False, told["next"]))
        self.assertEqual([item["reason"] for item in done["refused"]], [told["next"]])
        done = self.ok(self.extend("r3", "r2", self.another("g3", images=20), resumed=["b2/o1"]))
        self.assertEqual(done["plan"]["rows"][0]["origin"], "r2/b2/o1")
        self.assertTrue(self.told("r3"))
        self.assertFalse([text for text in self.told("r3") if HELD in text])
        self.assertTrue(self.ok(self.now.deliver("r3"))["complete"])

    def test_a_new_lock_is_added_when_the_chance_is_taken_up(self):
        """反过来：封存之后才锁定，再接续时补上新要求。"""
        self.begin()
        self.ok(self.extend(grant=self.lend(), fill=aim("studio"), dispatch=False))
        self.ok(self.now.lock("r2", self.of("home"), "cast"))
        self.assertEqual((self.ok(self.now.resume("r2"))["refused"][0]["status"], self.mine("r2")), ("DENIED", []))
        self.ok(self.extend("r3", "r2", self.another("g3", images=20), resumed=["b2/o1"]))
        self.assertTrue(self.told("r3") and all(HELD in text for text in self.told("r3")))

    def test_locking_the_same_again_lets_the_sealed_plan_go_on(self):
        home = self.locked()
        self.ok(self.extend(grant=self.lend(), fill=aim("studio"), dispatch=False))
        self.now.lock("r2", home, "cast", locked=False)
        self.assertNotIn("next", self.ok(self.now.lock("r2", home, "cast")))
        self.assertTrue(self.ok(self.now.resume("r2"))["complete"] in (True, False) and self.told("r2"))

    def test_a_change_while_planning_or_sending_is_caught(self):
        """算好计划、还没有存；登记前；执行端收下前：另一会话解除了锁定，三处都不照旧要求发。"""
        def sealing(release):
            plan = self.now._plan
            self.now._plan = lambda *given: (plan(*given), release())[0]

        def registering(release):
            submit = self.now._submit
            self.now._submit = lambda *given: (release(), submit(*given))[1]

        def taking(release):
            send = self.now.harness._dispatch
            self.now.harness._dispatch = lambda *given: (release(), send(*given))[1]
        for name, hook in {"封存前": sealing, "登记前": registering, "收下前": taking}.items():
            with self.subTest(name):
                self.setUp()
                home, other = self.locked(), self.studio()
                self.studio()
                hook(lambda: other.lock("r2", home, "cast", locked=False))
                done = self.extend(grant=self.lend(), fill=aim("studio"))
                self.assertEqual(self.told("r2"), [], done)
                self.assertIn("锁定", str([done.get("reasons"), done.get("refused"), done.get("next")]))
                sealed = self.now.harness.recorded("r2", "plan")
                self.studio().resume("r2")
                self.assertFalse([text for text in self.told("r2") if HELD in text], "之后再恢复也一样")
                # 还没有存下的计划按现在的锁定重新做，已经存下的不改。
                self.assertEqual((bool(sealed), bool(self.told("r2"))), (name != "封存前", name == "封存前"))

    def test_what_was_already_taken_stays_and_says_so(self):
        """已经收下的来不及改：不说不再发，也不催再接续。"""
        home = self.locked()
        self.ok(self.extend(grant=self.lend(), fill=aim("studio")))
        self.assertNotIn("next", self.ok(self.now.lock("r2", home, "cast", locked=False)))
        self.now.resume("r2")
        self.assertTrue(self.ok(self.now.deliver("r2"))["complete"])

    def test_one_that_needs_review_is_not_carried_on_as_valid(self):
        """父运行里已经待复核，锁定的那一版又没有带来：接续照样写待复核，新任务不派发。解除之后才照常。"""
        home = self.locked()
        self.correct(home, cast="active")
        done = self.extend(candidates=[self.of("street")], grant=self.lend(), fill=aim("studio"))
        self.assertEqual((done["status"], self.mine("r2"), done["complete"]), ("CONFLICT", [], False))
        self.assertIn("请重新锁定或解除", done["reasons"][0])
        self.assertTrue(self.now.locks("r2")[0]["recheck"])
        self.assertEqual(self.now.resume("r2")["status"], "CONFLICT")
        self.ok(self.now.lock("r2", home, "cast", locked=False))
        self.ok(self.now.resume("r2"))
        self.assertTrue(self.told("r2"))
        self.assertFalse([text for text in self.told("r2") if HELD in text])

    def test_pictures_not_bound_by_it_go_on(self):
        """待复核只停带着它的新任务：带来的方案获准补的图照常出。"""
        self.grant = {**self.grant, "limits": {"calls": 40, "images": 3}}
        self.begin()
        gap, = self.now.query("r1")["gaps"]
        whole = next(name for name in (self.of("home"), self.of("street")) if name != gap["candidate"])
        self.ok(self.now.lock("r1", whole, "cast"))
        self.correct(whole, cast="active")
        done = self.extend(grant=self.lend(), fill=aim("studio"), views=[f"{gap['candidate']}/{gap['view']}"])
        self.assertEqual((done["status"], done["gaps"]), ("CONFLICT", []))
        self.assertEqual([("选稿预览图" in text) for text in self.told("r2")], [True])

    def test_every_ground_is_checked(self):
        """图打不开、换过图、矩阵里作用的说法变了：都待复核，各写明原因。重新看过、重新锁定才继续。"""
        with self.subTest("图打不开"):
            home = self.locked()
            face = next(item["ref"] for item in self.now.harness.previews("r1")["previews"] if (item["candidate"], item["view"]) == (home, "face"))
            (self.now.harness.store.originals / face).unlink()
            self.assertIn("打不开", self.now.locks("r1")[0]["why"])
        with self.subTest("换过图"):
            self.setUp()
            home = self.locked()
            self.pictures = {"坐在窗边 & 上一张图有问题": [self.picture("fixed-home-face")], **self.pictures}
            self.studio()
            self.ok(self.now.redo("r1", self.place("r1", f"{home}/face")["request_id"], "user_request", "神态太僵"))
            self.assertIn("换过图", self.now.locks("r1")[0]["why"])
            self.now.deliver("r1")
            self.assertTrue(self.now.locks("r1")[0]["recheck"], "作用相同也是另一张图")
            self.assertFalse(self.ok(self.now.lock("r1", home, "cast"))["locks"][0]["recheck"])
        with self.subTest("作用的说法变了"):
            self.setUp()
            home, matrix = self.locked(), copy.deepcopy(self.matrix)
            matrix["revision"], matrix["relations"][0]["effects"][0]["text"] = "2", "人物静静端详商品，双手不动"
            done = self.extend(grant=self.lend(), matrix=matrix, fill=aim("stage"))
            self.assertEqual((done["status"], self.mine("r2")), ("CONFLICT", []))
            self.assertIn("说法与锁定时不同", done["reasons"][0])
            self.now.deliver("r2")
            self.ok(self.now.lock("r2", home, "cast"))
            self.ok(self.now.resume("r2"))
            self.assertTrue(all("“人物静静端详商品，双手不动”" in text for text in self.told("r2")))

    def test_a_version_held_by_a_doubtful_lock_waits(self):
        """已经做出来的新版：锁定待复核时列为待核，合格判断先不算。其他方案不受影响，重新锁定后恢复。"""
        home = self.locked()
        self.ok(self.extend(grant=self.lend(), fill=aim("studio")))
        self.assertTrue(self.now.deliver("r2")["complete"])
        self.correct(home, "r2", cast="active")
        done = self.now.deliver("r2")
        studio = self.of("studio", "r2")
        self.assertFalse(done["complete"])
        waiting = next(item for item in done["not_listed"] if item["id"] == studio)
        self.assertIsNone(waiting["verdict"])
        self.assertTrue(any(item["target"] == studio and "待复核" in item["reason"] for item in done["actions"]))
        self.assertIn(self.of("street"), {item["id"] for item in done["list"]})
        self.correct(home, "r2", cast="calm")
        self.assertTrue(self.now.deliver("r2")["complete"])

    def test_a_picture_goes_out_with_what_is_locked_now(self):
        """预览图没有被受理，之后解除了锁定：全景按现在的内容发，只为锁定才要的近景不再出。没有解除的沿用原来的身份。"""
        for release, view, count, last in ((True, "视图：全景", 2, "received"), (True, "视图：人物近景", 1, "not_accepted"), (False, "视图：全景", 1, "received")):
            with self.subTest(release=release, view=view):
                self.setUp()
                home = self.locked()
                self.studio({view: "reject"})
                self.ok(self.extend(grant=self.lend(), fill=aim("studio")))
                old, = [row for row in self.mine("r2") if row["state"] == "not_accepted"]
                self.studio()
                if release:
                    self.ok(self.now.lock("r2", home, "cast", locked=False))
                    self.assertIn("锁定刚变过", self.now.resume("r2", old["request_id"])["refused"][0]["reason"])
                done = self.ok(self.now.resume("r2"))
                self.assertEqual((done["refused"], done["gaps"]), ([], []))
                line = [row for row in self.mine("r2") if row["position"] == old["position"]]
                self.assertEqual((len(line), line[-1]["state"]), (count, last))
                if last == "received":
                    text = self.now.query("r2", line[-1]["request_id"])["request"]["sent_text"]
                    self.assertEqual(HELD in text, not release)
                self.assertTrue(self.now.deliver("r2")["complete"])

    def test_a_first_run_is_not_touched(self):
        """首次运行的计划不带锁定：锁定前后，没有发出的行照旧发出。"""
        self.studio({"把场景放到街头": "reject"})
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True))
        self.studio().deliver("r1")
        self.assertNotIn("next", self.ok(self.now.lock("r1", self.of("home"), "cast")))
        self.assertEqual(self.ok(self.now.resume("r1"))["refused"], [])
        self.assertFalse([text for text in self.told("r1") if HELD in text])
        self.assertEqual(self.got(use="idea"), 2)


class PromiseTest(StandingCase):
    """这次接续答应了什么、做到没有、还要多少，只有一份。"""

    def lacking(self, images):
        self.grant = {**self.grant, "limits": {"calls": 40, "images": images}}
        self.begin()
        return self.now.query("r1")["gaps"]

    def test_pictures_alone_are_counted_before_anything_is_drawn(self):
        """只补图也先算够不够：差一张就一张不出，写明差多少。加了额度照原样出齐。"""
        self.assertEqual(len(self.lacking(2)), 2)
        for dispatch in (False, True):
            done = self.extend(grant=self.lend(images=3), views=None, dispatch=dispatch)
            self.assertEqual((done["status"], done["complete"], self.mine("r2")), ("GAP", False, []))
            self.assertIn("images 需要 2，可用 1", done["reasons"])
        self.now.raise_limits("r2", "加", {"images": 1}, "local-user", "补图")
        self.assertEqual((self.ok(self.now.resume("r2"))["gaps"], len(self.mine("r2"))), ([], 2))
        self.assertTrue(self.now.deliver("r2")["complete"])

    def test_pictures_and_new_work_are_counted_together(self):
        self.lacking(3)
        done = self.extend(grant=self.lend(images=4), fill=aim("studio"), views=None)
        self.assertEqual((done["status"], self.mine("r2")), ("GAP", []))
        self.assertIn("获准补 1 张图", done["reasons"][0])

    def test_two_runs_share_the_last_picture(self):
        """项目只剩一张：两次接续补同一张，后来的取回，不误报缺额。两边都有图，只出一次。"""
        gap, = self.lacking(3)
        name = f"{gap['candidate']}/{gap['view']}"
        self.studio({"选稿预览图": "lost"})
        for run_id in ("r2", "r3"):
            self.ok(self.extend(run_id, grant=self.another(run_id, images=4), views=[name]))
            self.studio()
        self.assertEqual((len(self.mine("r2")), self.mine("r3")), (1, []))
        for run_id in ("r2", "r3"):
            self.assertEqual(self.ok(self.now.resume(run_id))["gaps"], [])
            self.assertTrue(self.now.deliver(run_id)["complete"])
        self.assertEqual(self.got(use="image"), 4)

    def test_what_was_not_agreed_at_first_counts_too(self):
        """补的是约定之外的一类：没有合格就没有做完，写明还缺。合格了才算。"""
        self.commission["wanted"] = self.commission["wanted"][:2]
        self.begin()
        self.verdicts["studio"] = "rejected"
        self.ok(self.extend(grant=self.lend(), fill=aim("studio")))
        done = self.now.deliver("r2")
        self.assertEqual((done["complete"], [item["short"] for item in done["due"]]), (False, [0, 0]))
        self.assertEqual([(item["effect"], item["count"], item["short"]) for item in done["promised"]], [("studio", 1, 1)])
        self.assertTrue(any("这次接续答应要 1 个" in line for line in done["notices"]))
        self.assertFalse(self.now.query("r2")["complete"])
        asked = self.now.harness.recorded("r2", "question")
        key, item = next((k, v) for k, v in self.now.harness.recorded("r2", "appraisal").items() if asked[k]["subject"] == self.of("studio", "r2"))
        self.now.deliver("r2", None, {"schema": "reviews/1", "appraisals": [{**item, "question_id": key, "verdict": "qualified"}]})
        self.assertTrue(self.now.deliver("r2")["complete"] and self.now.query("r2")["complete"])

    def test_one_more_of_what_there_already_is(self):
        """约定之外已经有一个，再补一个：要做到两个，原有的那个不能拿来顶。"""
        self.commission["wanted"] = self.commission["wanted"][:1]
        self.begin()
        self.verdicts["street"] = "qualified"
        done = self.ok(self.extend(grant=self.lend(), fill=aim("street"), dispatch=False))
        self.assertEqual([(item["count"], len(item["have"]), item["short"]) for item in done["promised"]], [(2, 1, 1)])

    def test_nothing_is_complete_before_it_is_planned(self):
        """规划没有成，答应的一项没做：每个入口都不说完成。补缺和续做一样。"""
        self.begin()
        self.ok(self.now.run("r9", self.commission, self.matrix, self.another("g9"), paths=self.paths, rehearse=True, dispatch=False))
        for run_id, given in {"r2": {"fill": aim("studio")}, "r3": {"parent": "r9", "candidates": [], "resumed": ["b1/o1"]}}.items():
            with self.subTest(run_id):
                first = self.extend(run_id, grant=self.another(run_id, calls=1), **given)
                self.assertEqual((first["status"], first["complete"]), ("GAP", False))
                self.assertEqual({call(run_id)["complete"] for call in (self.now.query, self.now.deliver)}, {False})


class ChanceTest(FeedbackCase):
    """续做一个机会，该做哪一项与父运行自己恢复时用同一个决定。"""

    def replaced(self):
        """改派已经登记，执行端没有收下。"""
        question = self.offered()
        self.now = self.studio({NEW: "reject"})
        self.now.confirm("r1", question, "confirmed")
        self.now.resume("r1")
        self.assertEqual(self.got(), (0, 0))
        self.now = self.studio()
        return question

    def take(self, run_id="r2"):
        return self.now.extend(run_id, "r1", {**self.grant, "id": run_id}, resumed=[PLACE])

    def test_a_replacement_the_user_took_back_does_not_return(self):
        question = self.replaced()
        self.now.confirm("r1", question, "skipped")
        done = self.take()
        self.assertEqual((done["status"], self.got()), ("OK", (1, 0)), done)
        self.assertNotIn("replaces", self.now.query("r1")["plan"]["rows"][-1], "过时的替换一并撤回")

    def test_a_replacement_still_agreed_is_the_one_taken(self):
        self.replaced()
        done = self.take()
        self.assertEqual((done["status"], self.got()), ("OK", (0, 1)), done)

    def test_a_change_of_mind_before_the_plan_is_kept_changes_neither(self):
        """带来的是替代任务，封存之前用户改了口：两边都不变，父运行照原计划做。"""
        question, plan = self.replaced(), self.now._plan
        self.now._plan = lambda *given: (plan(*given), self.studio().confirm("r1", question, "skipped"))[0]
        done = self.take()
        self.assertEqual((done["status"], self.got()), ("CONFLICT", (0, 0)), done)
        self.assertEqual((self.now.harness.recorded("r2", "plan"), self.now.query("r1").get("continued", [])), ({}, []))
        self.now = self.studio()
        self.now.resume("r1")
        self.assertEqual(self.got(), (1, 0))
        self.assertIn(OLD, self.tasks()[PLACE.partition("/")[2]])


class AllowedTest(StandingCase):
    """接的一方没有资格做，父运行的机会不动。"""

    def planned(self):
        self.studio()
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True, dispatch=False))

    def test_without_the_use_nothing_is_registered(self):
        self.planned()
        for uses, word in ((["review"], "ideation、preview"), (["ideation"], "preview"), (["preview"], "ideation")):
            with self.subTest(uses=uses):
                done = self.extend(grant={**self.lend(), "uses": uses}, candidates=[], resumed=["b1/o2"], dispatch=False)
                self.assertEqual((done["status"], self.now.query("r2")["status"]), ("DENIED", "NOT_FOUND"))
                self.assertIn(word, done["reasons"][0])
        self.ok(self.now.resume("r1"))
        self.assertEqual(self.got(use="idea"), 2)

    def test_pictures_alone_need_no_leave_to_think(self):
        self.grant = {**self.grant, "limits": {"calls": 40, "images": 3}}
        self.begin()
        done = self.ok(self.extend(grant={**self.lend(), "uses": ["preview"]}, views=None))
        self.assertEqual(done["gaps"], [])

    def test_an_expired_or_withdrawn_grant_takes_nothing(self):
        """授权已经到期的登记之前就拒绝。登记之后、封存之前撤了权的，计划不存，机会留在父运行。"""
        self.planned()
        self.ok(self.now.run("r9", self.commission, self.matrix, {**self.lend(), "valid_s": 60}, paths=self.paths, rehearse=True, dispatch=False))
        self.shift = 120
        done = self.extend(grant={**self.lend(), "valid_s": 60}, candidates=[], resumed=["b1/o2"])
        self.assertEqual((done["status"], self.now.query("r2")["status"]), ("DENIED", "NOT_FOUND"))
        self.assertIn("已到期", done["reasons"][0])
        plan = self.now._plan
        self.now._plan = lambda *given: (plan(*given), self.studio().revoke("r3", "local-user", "不做了"))[0]
        done = self.now.extend("r3", "r1", self.another("g3"), candidates=[], resumed=["b1/o2"])
        self.assertEqual((done["status"], self.now.harness.recorded("r3", "plan")), ("DENIED", {}), done)
        self.assertEqual(self.studio().query("r1").get("continued", []), [])


if __name__ == "__main__":
    unittest.main()
