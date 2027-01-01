"""锁定现在有没有效、这次接续答应的做到没有、机会该做哪一项，各只由一处决定。

除执行端外都是真实模块。确认、锁定、选定和判断都是替代数据。
"""

import copy
import threading
import time
import unittest

import studio.app
from casting import CastingCase
from reassign import NEW, PLACE, FeedbackCase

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

    def during(self, owner, name, act, after=False):
        """第一次走到 owner 的 name 时做一次 act，缺省在它之前，after 是在它之后。返回 act 的结果，没有走到就是空的。"""
        real, done = getattr(owner, name), []

        def first(*given, **options):
            mine = not done
            if mine:
                done.append(None)
            if mine and not after:
                done[0] = act()
            found = real(*given, **options)
            if mine and after:
                done[0] = act()
            return found
        setattr(owner, name, first)
        return done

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

    def test_a_plan_stopped_by_a_changed_lock_holds_nothing(self):
        """封存之后锁定变了，恢复也发不出去：不再占着缺额，按作用补和按套数补都照补。锁定回到原样再恢复旧计划，也不多做。"""
        for by in ("fill", "count"):
            with self.subTest(by):
                self.setUp()
                home = self.locked()
                self.now.deliver("r1")
                before, have = self.got(use="idea"), len(self.now.harness.candidates("r1")["candidates"])
                want = {"fill": aim("studio")} if by == "fill" else {"count": have + 1}
                self.ok(self.extend(grant=self.lend(), dispatch=False, **want))
                self.assertEqual(self.extend("r3", grant=self.another("g3", images=30), **want)["status"], "CONFLICT", "还会发的照样占着")
                self.now.lock("r2", home, "cast", locked=False)
                self.now.resume("r2")
                self.assertEqual(self.got(use="idea") - before, 0)
                self.ok(self.extend("r4", grant=self.another("g4", images=30), **want))
                self.assertEqual(self.got(use="idea") - before, 1)
                self.ok(self.now.lock("r2", home, "cast"))
                self.now.resume("r2")
                self.assertEqual(self.got(use="idea") - before, 1)

    def test_a_lock_waits_until_sending_is_over(self):
        """正在规划和派发时，另一会话或同一个对象的另一个线程来锁定、解除：等派发结束才存下。已发出的全按原来的锁定。"""
        moments = {"规划": lambda: (self.now, "_plan"), "登记": lambda: (self.now, "_submit"), "收下": lambda: (self.now.harness.executor, "send")}
        for (name, moment), locked, same in zip((*moments.items(), *moments.items()), (True, False, True, False, True, False), (False, False, False, True, True, True)):
            with self.subTest(name, locked=locked, same=same):
                self.setUp()
                home = self.locked() if locked else (self.begin(), self.of("home"))[1]
                other = self.studio()
                other, done = (self.now if same else other), []
                self.now = self.now if same else self.studio()

                def change():
                    thread.start()
                    time.sleep(0.2)
                    self.assertEqual(done, [], "派发还没有结束")
                thread = threading.Thread(target=lambda: done.append(other.lock("r2", home, "cast", locked=not locked)))
                self.during(*moment(), change)
                self.ok(self.extend(grant=self.lend(), fill=aim("studio")))
                thread.join()
                self.ok(done[0])
                sent = self.told("r2")
                self.assertEqual({HELD in text for text in sent}, {locked})
                self.now.resume("r2")
                self.assertEqual(self.told("r2"), sent, "没有再发")

    def test_a_lock_is_refused_when_the_wait_runs_out(self):
        self.grant = {**self.grant, "request_timeout_s": 1}
        self.begin()
        other = self.now.harness
        self.studio()
        with other.lead("r1"):
            self.assertEqual(self.now.lock("r1", self.of("home"), "cast")["status"], "CONFLICT")
        self.assertFalse(self.now.locks("r1"))

    def test_one_that_becomes_doubtful_after_sealing_sends_nothing(self):
        """封存时没有锁定，之后锁定了又待复核：没有一项有效，也与封存时不同，恢复不照旧发，也不说完成。"""
        self.begin()
        home = self.of("home")
        self.ok(self.extend(grant=self.lend(), fill=aim("stage"), dispatch=False))
        self.ok(self.now.lock("r2", home, "cast"))
        self.correct(home, "r2", cast="active")
        self.studio()
        self.assertEqual([item["status"] for item in self.now.resume("r2")["refused"]], ["DENIED"])
        self.assertEqual((self.mine("r2"), self.now.deliver("r2")["complete"]), ([], False))

    def test_the_same_name_with_another_meaning_is_not_the_same(self):
        """临时作用按文字比：编号都叫 custom，说法相反的新版没有守住锁定。更正成相反的说法，锁定就待复核。"""
        words, lead = {"home": "人物安静端详商品", "stage": "人物跑动中挥舞商品"}, self.lead

        def told(question):
            answer = lead(question)
            if question.kind == "observation" and (name := self.scheme(question.subject)) in words and answer["effects"]["cast"] != "unknown":
                answer |= {"effects": {**answer["effects"], "cast": "custom"}, "temporary": [{"id": "custom", "text": words[name]}]}
            return answer
        self.lead = told
        home = self.locked()
        self.ok(self.extend(candidates=[self.of("street")], grant=self.lend(), fill=aim("stage")))
        done = self.now.deliver("r2")
        stage, = [item for item in done["not_listed"] if item["id"] == self.of("stage", "r2")]
        self.assertEqual((stage["verdict"], done["complete"], [item["recheck"] for item in done["locks"]]), (None, False, [False]))
        asked = self.now.harness.recorded("r1", "question")
        item = next(item for key, item in self.now.harness.recorded("r1", "observation").items() if asked[key]["subject"] == home)
        self.now.deliver("r1", None, {"schema": "reviews/1", "observations": [{**item, "temporary": [{"id": "custom", "text": words["stage"]}]}]})
        self.assertTrue(self.now.locks("r1")[0]["recheck"])

    def test_pictures_alone_are_counted_again_once_it_is_released(self):
        """只补图也一样：锁定待复核时不封存，要花的全算进去。放不下就一张不出，解除之后还是同一次核算。"""
        home = self.locked()
        rain = self.ok(self.now.revise("r1", {
            "parent": home, "proposal": "人物坐在窗边，低头看着手提包，窗外改成雨天", "key_relations": ["雨天窗光"], "conditions": [], "by": "视觉主责",
            "stand_in": True, "basis": "换天气", "keeps": {}}))["candidate"]["id"]
        self.correct(home, cast="active")
        used, before = self.now.query("r1")["project_images"]["used"], self.got(use="image")
        done = self.extend(candidates=[rain], grant=self.lend(images=used + 1), views=None)
        self.assertEqual((done["status"], len(done["gaps"]), self.mine("r2"), self.now.harness.recorded("r2", "plan")), ("CONFLICT", 2, [], {}))
        self.ok(self.now.lock("r2", home, "cast", locked=False))
        self.assertEqual((self.now.resume("r2")["status"], self.got(use="image")), ("GAP", before))
        self.now.raise_limits("r2", "加", {"images": 1}, "local-user", "补图")
        self.assertEqual((self.ok(self.now.resume("r2"))["gaps"], self.got(use="image")), ([], before + 2))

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
            self.answer("r2")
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
                named = self.ok(self.now.resume("r2", old["request_id"]))
                # 指名重试也按现在的锁定：用得到的就发，用不到的写明不发。
                self.assertEqual([item["reason"][:12] for item in named["refused"]], ["按现在的锁定用不到这张图"] if last == "not_accepted" else [])
                done = self.ok(self.now.resume("r2"))
                self.assertEqual((done["refused"], done["gaps"]), ([], []))
                line = [row for row in self.mine("r2") if row["position"] == old["position"]]
                self.assertEqual((len(line), line[-1]["state"]), (count, last))
                if last == "received":
                    text = self.now.query("r2", line[-1]["request_id"])["request"]["sent_text"]
                    self.assertEqual(HELD in text, not release)
                self.assertTrue(self.now.deliver("r2")["complete"])

    def test_doing_it_again_is_held_to_what_is_locked_now(self):
        """结果查不清的图，用户决定再执行一次：锁定已经变了，存着的内容不照旧发。锁回去才发，只多一次。"""
        home = self.locked()
        self.studio({"视图：全景": "blind"})
        self.ok(self.extend(grant=self.lend(), fill=aim("studio")))
        self.shift = 120
        self.studio()
        self.now.resume("r2")
        row, = [row for row in self.mine("r2") if row["state"] == "unresolved"]
        again, before = {"choice": "reexecute", "by": "local-user", "basis": "再试一次"}, self.got(use="image")
        self.ok(self.now.lock("r2", home, "cast", locked=False))
        self.assertEqual((self.now.resume("r2", row["request_id"], again)["status"], self.got(use="image")), ("CONFLICT", before))
        self.ok(self.now.lock("r2", home, "cast"))
        self.ok(self.now.resume("r2", row["request_id"], again))
        self.assertEqual(self.got(use="image"), before + 1)

    def test_a_picture_wanted_by_a_doubtful_lock_is_counted_but_waits(self):
        """只为守锁定才要看的近景：锁定待复核时算进要花的，但先不出。重新锁定之后才出，只出一张。"""
        home = self.locked()
        self.studio({"视图：人物近景": "reject"})
        self.ok(self.extend(grant=self.lend(), fill=aim("studio")))
        self.studio()
        self.correct(home, "r2", cast="active")
        used, brought = self.now.query("r2")["project_images"]["used"], [self.of("studio", "r2")]
        for run_id, more in {"r3": 0, "r4": 1}.items():
            done = self.extend(run_id, "r2", self.another(run_id, images=used + more), candidates=brought, views=None)
            self.assertEqual((done["status"], [gap["view"] for gap in done["gaps"]], self.mine(run_id)), ("CONFLICT", ["face"], []))
            self.assertEqual("images 需要 1，可用 0" in done["reasons"], not more)
        self.ok(self.now.lock("r4", home, "cast", locked=False))
        self.assertEqual((self.ok(self.now.resume("r4"))["gaps"], self.mine("r4")), ([], []), "解除之后就不需要了")
        self.correct(home, "r2", cast="calm")
        self.assertEqual((self.ok(self.extend("r5", "r2", self.another("g5", images=used + 1), candidates=brought, views=None))["gaps"], len(self.mine("r5"))), ([], 1))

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

    def test_a_promise_goes_with_its_chance(self):
        """为补缺排的机会，照提示再接续两次仍带着它要补的那一项：不合格就没有做完。普通续做不多出承诺。"""
        self.commission["wanted"] = self.commission["wanted"][:2]
        home = self.locked()
        self.verdicts["stage"] = "rejected"
        self.ok(self.extend(grant=self.lend(), fill=aim("stage"), dispatch=False))
        told = self.ok(self.now.lock("r2", home, "cast", locked=False))["next"]
        self.assertEqual({item["next"] for item in self.now.shelf("r2")["not_sent"] if item["kind"] == "planned"}, {told})
        self.assertEqual((self.ok(self.now.resume("r2"))["next"], self.mine("r2")), (told, []))
        self.assertIn(told, self.now.deliver("r2")["notices"])
        self.ok(self.extend("r3", "r2", self.another("g3", images=20), resumed=["b2/o1"], dispatch=False))
        self.ok(self.extend("r4", "r3", self.another("g4", images=20), resumed=["b3/o1"]))
        done = self.now.deliver("r4")
        self.assertEqual(([(item["effect"], item["short"]) for item in done["promised"]], done["complete"]), ([("stage", 1)], False))
        self.ok(self.now.run("r9", self.commission, self.matrix, self.another("g9", images=30), paths=self.paths, rehearse=True, dispatch=False))
        self.assertFalse(self.ok(self.extend("r5", "r9", self.another("g5", images=30), candidates=[], resumed=["b1/o1"], dispatch=False)).get("promised"))

    def test_used_pictures_do_not_depend_on_the_limit(self):
        """授权没有写图片上限，也照样写明项目已经用了几张。"""
        self.begin()
        used = self.now.query("r1")["project_images"]["used"]
        self.assertGreater(used, 0)
        for name, limits, left in (("g2", {}, None), ("g3", {"images": 0}, 0)):
            self.ok(self.extend(name, grant={**self.another(name), "uses": ["review"], "limits": {"calls": 9, **limits}}))
            self.assertEqual(self.now.query(name)["project_images"], {"used": used, "received": used, "limit": left, "left": left}, "没有写明与写了 0 分开")

    def test_nothing_is_complete_before_it_is_planned(self):
        """规划没有成，答应的一项没做：每个入口都不说完成。补缺和续做一样。"""
        self.begin()
        self.ok(self.now.run("r9", self.commission, self.matrix, self.another("g9"), paths=self.paths, rehearse=True, dispatch=False))
        for run_id, given in {"r2": {"fill": aim("studio")}, "r3": {"parent": "r9", "candidates": [], "resumed": ["b1/o1"]}}.items():
            with self.subTest(run_id):
                first = self.extend(run_id, grant=self.another(run_id, calls=1), **given)
                self.assertEqual((first["status"], first["complete"]), ("GAP", False))
                self.assertEqual({call(run_id)["complete"] for call in (self.now.query, self.now.deliver)}, {False})


class Chance(FeedbackCase):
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


class ChanceTest(Chance):
    """续做一个机会，接的是原计划的任务。改派还算不算数，与父运行自己恢复时用同一个决定。"""

    def test_a_replacement_the_user_took_back_does_not_return(self):
        question = self.replaced()
        self.now.confirm("r1", question, "skipped")
        done = self.take()
        self.assertEqual((done["status"], self.got()), ("OK", (1, 0)), done)
        self.assertNotIn("replaces", self.now.query("r1")["plan"]["rows"][-1], "过时的替换一并撤回")

    def test_one_agreed_to_change_is_not_handed_over(self):
        """已同意改派、还没有派发的不能转交：没有登记，写明怎么办。在原运行恢复就照改派做。"""
        self.replaced()
        done = self.take()
        self.assertEqual((done["status"], self.got(), self.now.query("r2")["status"]), ("CONFLICT", (0, 0), "NOT_FOUND"))
        self.assertIn("先在选稿网页上撤回对这次改派的同意，再执行 extend", done["reasons"][0])
        self.now.resume("r1")
        self.assertEqual(self.got(), (0, 1))

    def test_agreeing_after_it_was_handed_over_is_denied(self):
        """转交之后再同意改派不收，撤回也不影响已经接过去的原任务。"""
        question = self.replaced()
        self.now.confirm("r1", question, "skipped")
        self.assertEqual(self.now.extend("r2", "r1", {**self.grant, "id": "r2"}, resumed=[PLACE], dispatch=False)["status"], "OK")
        self.assertEqual(self.now.confirm("r1", question, "confirmed")["status"], "DENIED")
        self.now.confirm("r1", question, "rejected")
        self.now.resume("r1")
        self.assertEqual(self.got(), (0, 0))
        self.now.resume("r2")
        self.assertEqual(self.got(), (1, 0))


# 接续的四处：开始准备、登记之前、算好计划还没有存、派发之前。
MOMENTS = {
    "准备": lambda now: (studio.app, "prepare"), "登记": lambda now: (now.harness, "open_run"),
    "封存": lambda now: (now, "_plan"), "派发": lambda now: (now, "_dispatch")}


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


class TwoSessionsTest(StandingCase):
    """接续的准备、登记、封存、派发之间，另一会话在父运行里改了主意：每处都核实收了几次、花了几张、说没说完成。"""

    def at(self, moment, act):
        self.setUp()
        act = act()
        self.studio()
        return self.during(*MOMENTS[moment](self.now), act, moment == "封存")

    def test_the_lock_is_released(self):
        """登记之前改的，整份重新准备。登记之后各归各。"""
        def ready():
            home, other = self.locked(), self.studio()
            return lambda: other.lock("r1", home, "cast", locked=False)["status"]
        for moment in MOMENTS:
            with self.subTest(moment):
                done = self.at(moment, ready)
                self.ok(self.extend(grant=self.lend(), fill=aim("studio")))
                self.assertEqual(done, ["OK"])
                self.assertEqual({HELD in text for text in self.told("r2")}, {moment in ("封存", "派发")})
                self.assertTrue(self.now.deliver("r2")["complete"])
                self.assertEqual(self.now.query("r2")["project_images"]["used"], self.got(use="image"))

    def test_the_observation_is_corrected(self):
        """锁定的作用被更正：登记之前改的，接续照样待复核，一件不发。登记之后改的不影响已经带来的。"""
        def ready():
            home, other = self.locked(), self.studio()

            def act():
                mine, self.now = self.now, other
                self.correct(home, cast="active")
                self.now = mine
            return act
        for moment in MOMENTS:
            with self.subTest(moment):
                self.at(moment, ready)
                done = self.extend(candidates=[self.of("street")], grant=self.lend(), fill=aim("studio"))
                self.assertTrue(self.now.locks("r1")[0]["recheck"])
                if moment in ("封存", "派发"):
                    self.ok(done)
                    self.assertEqual({HELD in text for text in self.told("r2")}, {True})
                else:
                    self.assertEqual((done["status"], done["complete"], self.mine("r2")), ("CONFLICT", False, []))

    def test_a_parent_that_keeps_changing_is_not_continued(self):
        home = self.locked()
        other = self.studio()
        self.studio()
        real, turns = self.now.harness.open_run, []

        def changing(*given, **options):
            turns.append(other.lock("r1", home, "cast", locked=bool(len(turns) % 2))["status"])
            return real(*given, **options)
        self.now.harness.open_run = changing
        done = self.extend(grant=self.lend(), fill=aim("studio"))
        self.assertEqual((done["status"], self.now.query("r2")["status"], set(turns)), ("CONFLICT", "NOT_FOUND", {"OK"}))
        self.assertIn("一直在变", done["reasons"][0])

    def test_the_parent_sends_it_itself(self):
        """父运行自己恢复：封存之前归父运行，封存之后归接续的一方。都只做一次。"""
        def ready():
            self.studio()
            self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True, dispatch=False))
            other = self.studio()
            return lambda: other.resume("r1")["status"]
        for moment in MOMENTS:
            with self.subTest(moment):
                acted = self.at(moment, ready)
                done = self.extend(candidates=[], grant=self.lend(), resumed=["b1/o2"])
                self.assertEqual((acted, done["status"]), (["OK"], "OK" if moment == "派发" else "CONFLICT"), done)
                self.assertEqual(self.got("把场景放在家里的窗边", "idea"), 1)
                self.assertEqual(any("把场景放在家里的窗边" in text for text in self.told("r2")), moment == "派发")
                self.now.resume("r2")
                self.now.resume("r1")
                self.assertEqual((self.got("把场景放在家里的窗边", "idea"), self.got(use="idea")), (1, 2))


class TwoMindsTest(Chance):
    """同样四处，另一会话对改派改了主意。"""

    def test_agreed_in_between(self):
        """封存之前同意的归父运行照改派做，封存之后不收。两边合起来只做一次。"""
        for moment in MOMENTS:
            with self.subTest(moment):
                self.setUp()
                question = self.replaced()
                self.now.confirm("r1", question, "skipped")
                other, self.now = self.studio(), self.studio()
                said = StandingCase.during(self, *MOMENTS[moment](self.now), lambda: other.confirm("r1", question, "confirmed")["status"], moment == "封存")
                late, done = moment == "派发", self.take()
                self.assertEqual((said, done["status"], self.got()), (["DENIED" if late else "OK"], "OK" if late else "CONFLICT", (1, 0) if late else (0, 0)), done)
                self.assertEqual(bool(self.now.query("r2").get("plan")), late)
                self.now.resume("r1")
                self.assertEqual(self.got(), (1, 0) if late else (0, 1))

    def test_taken_back_in_between(self):
        """正在准备时撤回同意：照撤回后的原任务接过来，做一次。"""
        question = self.replaced()
        other, self.now = self.studio(), self.studio()
        StandingCase.during(self, *MOMENTS["准备"](self.now), lambda: other.confirm("r1", question, "skipped"))
        self.assertEqual((self.take()["status"], self.got()), ("OK", (1, 0)))
        self.now.resume("r1")
        self.assertEqual(self.got(), (1, 0))


if __name__ == "__main__":
    unittest.main()
