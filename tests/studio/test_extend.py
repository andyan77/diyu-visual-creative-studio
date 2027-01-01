"""沿同一项目接续：局部决定、缺口如实、只补获准的、不重复出图、跨运行补发、共用总量。

除执行端外都是真实模块。确认、锁定、选定和判断都是替代数据。
"""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from casting import WANTED, CastingCase
from reassign import PLACE, FeedbackCase

STREET = "在街头快步走过"


def aim(*names):
    return [{"relation": "scene", "effect": name} for name in names]


def short(done):
    return {item["effect"]: item["short"] for item in done["due"] if item["short"]}


class GapTest(CastingCase):
    """约定五个场景，父运行交得出两个。"""

    def test_three_to_fill_and_only_two_turn_out_qualified(self):
        """承诺之前说明放不下，增额之后照原样补三个，交付仍如实报缺一个。旧方案不重问、不重出。"""
        first = self.begin()
        self.assertEqual(short(first), {"studio": 1, "stage": 1, "field": 1})
        before = self.now.query("r1")
        small = self.another(calls=5)
        gap = self.extend(grant=small, fill=WANTED)
        self.assertEqual((gap["status"], gap["reasons"], short(gap)), ("GAP", ["calls至少需要 6，可用 5"], short(first)))
        self.assertEqual(self.mine("r2"), [], "放不下就一项也不派发")
        self.assertEqual(self.now.query("r2")["plan"], None)
        self.now.raise_limits("r2", "加一次", {"calls": 1}, "local-user", "补齐三个场景")
        asked, sent = len(self.asked), len(self.texts())
        self.verdicts["field"] = "rejected"
        done = self.ok(self.extend(grant=small, fill=WANTED))
        self.assertEqual(len(done["plan"]["rows"]), 3)
        listed = self.now.deliver("r2")
        self.assertEqual((listed["status"], short(listed), listed["complete"]), ("OK", {"field": 1}, False))
        self.assertTrue(any("还缺 1 个" in line for line in listed["notices"]))
        self.assertFalse({name for kind, name in self.asked[asked:] if kind in ("observation", "appraisal")} & {self.of("home"), self.of("street")})
        self.assertEqual(len(self.texts()) - sent, 6, "三项构思、三张全景，旧图不重出")
        after = self.studio().query("r1")
        self.assertEqual((after["records"], after["positions"], after["plan"]), (before["records"], before["positions"], before["plan"]))

    def test_nothing_judged_or_chosen_reaches_a_new_scheme(self):
        """父运行判过、排过、选过之后再补：新方案的实收正文里没有别的方案、评语和选定。"""
        mark, lead = "评语标记-紫檀木匣", self.lead

        def marked(question):
            given = lead(question)
            return {name: mark if name == "basis" else dict.fromkeys(value, mark) if name == "reasons" else value for name, value in given.items()}
        self.lead = marked
        first = self.begin()
        self.ok(self.now.choose("r1", first["delivery"], self.of("home")))
        self.assertIn(mark, str(self.now.harness.recorded("r1", "observation")))
        others = [item["proposal"] for item in self.now.harness.recorded("r1", "candidate").values()]
        self.ok(self.extend(fill=WANTED))
        mine = {row["request_id"] for row in self.mine("r2")}
        sent = [text for key, text in self.texts() if key in mine and "选稿预览图" not in text]
        self.assertEqual((len(sent), len(others)), (3, 2))
        for text in sent:
            self.assertEqual([words for words in (mark, *map(self.of, ("home", "street")), first["delivery"], *others) if words in text], [])

    def test_a_scheme_counts_for_one_promise_only(self):
        """同一方案兼有几种作用，也只抵一项。"""
        self.commission["wanted"] = [*self.commission["wanted"], {"relation": "cast", "effect": "calm", "count": 2}]
        done = self.begin()
        self.assertEqual(sum(item["short"] for item in done["due"]), 5)

    def test_batches_cannot_stretch_the_budget_or_shrink_the_need(self):
        """分两批补：额度接着扣。第二批放不下就报缺，缺几个仍写几个。"""
        self.begin()
        left = self.now.query("r1")["balance"]
        one = self.ok(self.extend(fill=aim("studio")))
        self.assertEqual(one["balance"], {"calls": left["calls"] - 2, "images": left["images"] - 1})
        self.now.deliver("r2")
        # 只够再补一个，却要补两个。
        spare = self.now.query("r2")["balance"]["images"] - 1
        self.assertGreater(spare, 0)
        tight = self.another(images=self.grant["limits"]["images"] - spare)
        gap = self.extend("r3", "r2", tight, fill=aim("stage", "field"))
        self.assertEqual((gap["status"], gap["reasons"], short(gap)), ("GAP", ["images至少需要 2，可用 1"], {"stage": 1, "field": 1}))
        self.assertEqual(self.mine("r3"), [])

    def test_the_last_bit_of_budget_is_enough(self):
        """额度刚好用完：正好够就做完，余量归零，再要一次就报缺。"""
        self.begin()
        used = self.grant["limits"]["images"] - self.now.query("r1")["balance"]["images"]
        exact = self.another(calls=2, images=used + 1)
        done = self.ok(self.extend(grant=exact, fill=aim("studio")))
        self.assertEqual((done["balance"], done["gaps"]), ({"calls": 0, "images": 0}, []))
        self.ok(self.now.deliver("r2"))
        gap = self.extend("r3", "r2", exact, fill=aim("stage"))
        self.assertEqual(gap["status"], "GAP")
        # 换一份授权，次数有了，项目张数还是没有。
        self.assertEqual(self.extend("r4", "r2", self.another("casting-3", calls=9, images=used + 1), fill=aim("stage"))["status"], "GAP")

    def test_filling_more_than_is_missing_is_refused(self):
        self.begin()
        done = self.extend(fill=aim("studio", "studio"))
        self.assertEqual((done["status"], self.mine("r2")), ("INVALID_INPUT", []))
        self.assertIn("还缺 1 个", done["reasons"][0])


class ExtendTest(CastingCase):
    def test_decisions_come_along_and_repeating_adds_nothing(self):
        """选定、锁定和判断都带来，仍指向同一份 CEA。重复执行不加请求，范围不同就拒绝。"""
        first = self.begin()
        self.ok(self.now.choose("r1", first["delivery"], self.of("home")))
        self.ok(self.now.lock("r1", self.of("home"), "cast"))
        self.ok(self.extend(fill=aim("studio")))
        mine = self.mine("r2")
        self.studio()
        self.ok(self.extend(fill=aim("studio")))
        self.assertEqual(self.mine("r2"), mine)
        done = self.now.deliver("r2")
        (chosen,), (held,) = done["choices"], done["locks"]
        self.assertEqual((chosen["candidate"], chosen["recheck"], held["candidate"], held["recheck"]), (self.of("home"), False, self.of("home"), False))
        self.assertEqual(self.extend(fill=aim("stage"))["status"], "CONFLICT")
        self.assertEqual(self.extend(fill=aim("studio"), grant=self.another())["status"], "CONFLICT")

    def test_only_what_was_named_comes_along(self):
        """只带一版时，另一版的方案、图和判断都不进新运行，也不进实发内容。"""
        self.begin()
        self.verdicts["street"] = "qualified"
        self.ok(self.extend(candidates=[self.of("home")], fill=aim("studio")))
        street, saved = self.of("street"), {}
        for kind in ("candidate", "question", "observation", "appraisal", "ranking", "image", "look", "viewing"):
            saved[kind] = self.now.harness.recorded("r2", kind)
        self.assertNotIn(street, str(saved))
        self.assertFalse([name for name in self.names if self.names[name].startswith("street") and name in str(saved)])
        mine = {row["request_id"] for row in self.mine("r2")}
        self.assertFalse([text for key, text in self.texts() if key in mine and STREET in text])

    def test_an_unfinished_judgment_is_asked_before_anything_is_planned(self):
        """带来的还没判完，说不清缺什么：先问，不规划也不派发。答完接着走。"""
        self.studio(ask=None)
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True))
        sent = len(self.texts())
        done = self.extend(fill=aim("studio"))
        self.assertEqual((done["status"], len(self.texts())), ("NEEDS", sent))
        self.assertTrue(done["needs"])
        self.answer("r2")
        self.ok(self.now.resume("r2"))
        self.assertEqual(len(self.texts()), sent + 2)

    def test_it_can_be_continued_again(self):
        """再接一次：带来的方案仍指向最初那次运行，做过的任务不当成新的。"""
        self.begin()
        self.ok(self.extend(fill=aim("studio")))
        self.now.deliver("r2")
        done = self.ok(self.extend("r3", "r2", fill=aim("stage")))
        self.assertEqual([row["opportunity"] for row in done["plan"]["rows"]], ["o1"])
        listed = self.now.deliver("r3")
        self.assertEqual((short(listed), len(listed["list"]) + len(listed["not_listed"])), ({"field": 1}, 4))
        origins = {item["candidate"]: item["run"] for item in self.now.harness.recorded("r3", "input")["continuation"]["candidates"]}
        self.assertEqual(origins, {self.of("home"): "r1", self.of("street"): "r1", self.of("studio", "r2"): "r2"})

    def test_what_cannot_be_continued_is_refused_before_registering(self):
        self.begin()
        for wrong in ({"candidates": ["C-没有"]}, {"resumed": ["b1/o9"]}, {"resumed": ["b1/o1"]}, {"views": [f"{self.of('home')}/back"]}, {"candidates": []}):
            with self.subTest(wrong=wrong):
                self.assertNotIn(self.extend(**wrong)["status"], ("OK", "GAP", "NEEDS"))
                self.assertEqual(self.now.query("r2")["status"], "NOT_FOUND")
        self.assertEqual(self.extend(parent="r9")["status"], "NOT_FOUND")

    def test_a_formal_run_continues_as_formal(self):
        """正式与演练随父运行，接续不能改。"""
        self.rehearse = False
        self.begin()
        self.assertEqual(self.now.lock("r1", self.of("home"), "cast", stand_in=True)["status"], "DENIED")
        self.ok(self.now.lock("r1", self.of("home"), "cast"))
        self.ok(self.extend(fill=aim("studio")))
        self.assertFalse(self.now.rehearsal("r2"))
        self.assertEqual([item["candidate"] for item in self.now.locks("r2")], [self.of("home")])

    def test_making_the_real_thing_is_still_unsupported(self):
        """带着选定的方案，正式制作仍不受理，执行端一次也没收到。"""
        first = self.begin()
        self.now.choose("r1", first["delivery"], self.of("home"))
        self.ok(self.extend(grant={**self.another(), "uses": [*self.grant["uses"], "production"]}, fill=aim("studio")))
        sent = len(self.texts())
        given = self.now.query("r2", self.mine("r2")[0]["request_id"])["request"]["task"]
        self.assertEqual(self.now.harness.submit({**given, "use": "production"})["status"], "UNSUPPORTED")
        self.assertEqual(len(self.texts()), sent)


class ResumedTest(CastingCase):
    """续做父运行没有派发的机会：两边合起来最多做一次。"""

    def planned(self):
        self.studio()
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True, dispatch=False))

    def test_the_chance_moves_and_the_parent_no_longer_sends_it(self):
        self.planned()
        done = self.ok(self.extend(resumed=["b1/o2"]))
        self.assertEqual([row["origin"] for row in done["plan"]["rows"]], ["r1/b1/o2"])
        text = done["plan"]["rows"][0]["text"]
        self.studio().resume("r1")
        self.assertEqual((self.got(text), self.got(use="idea")), (1, 2))
        told = self.now.query("r1")
        self.assertEqual((told["revoked"], told["continued"]), ([], [{"opportunity": "b1/o2", "run": "r2", "as": "b2/o1"}]), "这不是撤权")
        self.assertNotIn("撤权", str(self.now.deliver("r1")["actions"]))

    def test_what_moved_can_always_be_found_again(self):
        """接过去之后又被撤权：父运行指得出去了哪里，从那次运行还能再接着做，合计只做一次。"""
        self.planned()
        plan = self.now._dispatch
        self.now._dispatch = lambda *given: []
        self.ok(self.extend(resumed=["b1/o2"]))
        self.now._dispatch = plan
        self.now.revoke("r2", "local-user", "先不做")
        waiting = {item["opportunity"]: item for item in self.now.shelf("r1")["not_sent"] if item["kind"] == "planned"}
        self.assertEqual(waiting["b1/o2"]["continued_by"], {"run": "r2", "as": "b2/o1"})
        self.assertNotIn("continued_by", waiting["b1/o1"])
        there, = [item for item in self.now.shelf("r2")["not_sent"] if item["kind"] == "planned"]
        self.assertEqual((there["opportunity"], there["task_id"]), ("b2/o1", waiting["b1/o2"]["task_id"]))
        self.assertEqual(self.extend("r3", resumed=["b1/o2"])["status"], "CONFLICT")
        self.assertEqual(self.now.query("r3")["status"], "NOT_FOUND", "登记之前就说明，不占用运行编号")
        done = self.ok(self.extend("r3", "r2", resumed=["b2/o1"]))
        self.assertEqual((done["plan"]["rows"][0]["origin"], self.got(use="idea")), ("r2/b2/o1", 1))

    def test_what_failed_there_is_listed_there(self):
        self.planned()
        self.studio({"": "fail"})
        self.ok(self.extend(resumed=["b1/o2"]))
        lost, = self.now.shelf("r2")["unclear"]
        self.assertEqual((lost["position"], lost["state"]), ("b2/o1/s1", "failed"))
        self.assertIn("再执行", lost["next"])

    def test_one_the_user_stopped_is_not_taken_up(self):
        """用户单独撤掉的机会，不能借接续绕过去，留存里也照实写。"""
        self.planned()
        with self.now.harness.store.write() as db:
            self.now.harness._withdraw(db, self.now.harness._run("r1"), "b1/o2/s1", "local-user", "这项不要了")
        told = next(item for item in self.now.shelf("r1")["not_sent"] if item.get("opportunity") == "b1/o2")
        self.assertIn("单独撤权", told["reason"])
        done = self.extend(resumed=["b1/o2"])
        self.assertEqual((done["status"], self.got(use="idea")), ("CONFLICT", 0))
        self.assertIn("单独撤权", done["reasons"][0])

    def test_only_one_continuation_gets_it(self):
        self.planned()
        self.ok(self.extend(resumed=["b1/o2"]))
        self.assertEqual(self.extend("r3", resumed=["b1/o2"])["status"], "CONFLICT")
        self.assertEqual(self.got(use="idea"), 1)

    def test_two_continuations_reach_for_it_at_the_same_moment(self):
        """都通过了登记前的核对：保存计划的写事务里只放行一个，另一个的计划不存。"""
        self.planned()
        start, sessions = threading.Barrier(2), {name: self.studio() for name in ("r2", "r3")}

        def go(name):
            plan = sessions[name]._plan
            sessions[name]._plan = lambda *given: (plan(*given), start.wait())[0]
            return sessions[name].extend(name, "r1", self.another(name), resumed=["b1/o2"])
        with ThreadPoolExecutor(2) as pool:
            done = list(pool.map(go, sessions))
        self.assertEqual(sorted(item["status"] for item in done), ["CONFLICT", "OK"], done)
        won = next(item["run_id"] for item in done if item["status"] == "OK")
        self.assertEqual((self.got(use="idea"), self.now.query("r1")["continued"][0]["run"]), (1, won))
        lost = {"r2", "r3"} - {won}
        self.assertEqual(self.now.harness.recorded(lost.pop(), "plan"), {})

    def test_the_parent_sends_it_first(self):
        """登记接续之后、封存计划之前，父运行先发了：接续不另做，计划也不存。"""
        self.planned()
        studio, plan = self.now, self.now._plan
        # 父运行在另一会话里先发出，接续的写事务随后才核。
        studio._plan = lambda *given: (plan(*given), self.studio().resume("r1"))[0]
        done = studio.extend("r2", "r1", self.grant, resumed=["b1/o2"])
        self.assertEqual((done["status"], self.got(use="idea")), ("CONFLICT", 2), done)
        self.assertEqual((self.mine("r2"), self.now.harness.recorded("r2", "plan")), ([], {}))

    def test_a_shortage_leaves_the_chance_with_the_parent(self):
        """接续放不下：父运行的机会不动，仍可照常派发。"""
        self.planned()
        self.assertEqual(self.extend(grant=self.another(calls=1), resumed=["b1/o2"])["status"], "GAP")
        self.ok(self.now.resume("r1"))
        self.assertEqual(self.got(use="idea"), 2)


class SpareChanceTest(FeedbackCase):
    """父运行按反馈改派留着一个机会：接续、恢复和改派是三件事，这个机会只做一次。"""

    def test_a_spare_chance_taken_up_is_no_longer_reassigned(self):
        question = self.offered()
        child = {**self.grant, "id": "converge-2"}
        done = self.now.extend("r2", "r1", child, resumed=[PLACE])
        self.assertEqual((done["status"], self.got()), ("OK", (1, 0)), done)
        self.assertEqual(done["plan"]["rows"][0]["origin"], f"r1/{PLACE}")
        self.assertNotIn("feedback", done, "接续按预先规划做，不再改派")
        self.assertEqual(self.now.confirm("r1", question, "confirmed")["status"], "DENIED")
        for shift in (0, 3601):
            self.shift = shift
            self.now.resume("r1")
        self.assertEqual(self.got(), (1, 0))

    def test_a_chance_already_reassigned_and_sent_cannot_be_taken(self):
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        self.now.resume("r1")
        done = self.now.extend("r2", "r1", {**self.grant, "id": "converge-2"}, resumed=[PLACE])
        self.assertEqual((done["status"], self.got()), ("CONFLICT", (0, 1)))


class LockTest(CastingCase):
    def test_the_person_stays_while_the_scene_changes(self):
        """锁定人物、只换场景。新图里看不见这个人物，只暂停那一版，带着问题重出，复验通过后照常。"""
        self.begin()
        self.ok(self.now.lock("r1", self.of("home"), "cast"))
        self.people["stage-face"] = "active"
        self.ok(self.extend(fill=aim("studio", "stage")))
        told = [text for key, text in self.texts() if key in {row["request_id"] for row in self.mine("r2")}]
        self.assertTrue(all("已由用户锁定为“人物安静看着商品”" in text for text in told), "锁定须原样送到")
        done = self.now.deliver("r2")
        stage, studio = self.of("stage", "r2"), self.of("studio", "r2")
        gap, = [item for item in done["actions"] if item["kind"] == "repair"]
        self.assertEqual(gap["target"], f"{stage}/face")
        self.assertIn("已锁定的“人物”在这张图里变成了“人物正在使用商品”", gap["reason"])
        self.assertEqual({item["id"] for item in done["list"]} | {i["id"] for i in done["not_listed"] if i["verdict"]}, {self.of("home"), self.of("street"), studio})
        self.assertEqual(done["locks"][0]["candidate"], self.of("home"), "人物的决定照旧")
        # 带着原问题重出，再看一次。
        old = self.place("r2", f"{stage}/face")["request_id"]
        self.pictures = {"站在舞台追光里 & 上一张图有问题": [self.picture("fixed-stage-face")], **self.pictures}
        self.studio()
        self.ok(self.now.redo("r2", old, "user_request"))
        self.assertIn("已锁定的“人物”", next(text for key, text in reversed(self.texts()) if "上一张图有问题" in text))
        done = self.now.deliver("r2")
        self.assertIn(stage, {item["id"] for item in (*done["list"], *done["not_listed"]) if (item["verdict"] or {}).get("verdict") == "qualified"})

    def test_a_revision_from_the_locked_one_is_held_to_it(self):
        """直接改版也一样：没有再出近景，就缺这张图，不当成人物还在。"""
        self.begin()
        home = self.of("home")
        self.ok(self.now.lock("r1", home, "cast"))
        made = self.ok(self.now.revise("r1", {
            "parent": home, "proposal": "人物坐在窗边，低头看着手提包，窗外改成雨天", "key_relations": ["雨天窗光"], "conditions": [],
            "by": "视觉主责", "stand_in": True, "basis": "换天气", "keeps": {}}))["candidate"]["id"]
        self.assertEqual({(gap["candidate"], gap["view"]) for gap in self.now.query("r1")["gaps"]}, {(made, "full"), (made, "face")})
        # 从改版接着做，锁定的那一版没有一起带来，照样守住。
        self.people["home-face"] = "calm"
        self.ok(self.extend(candidates=[made], views=None))
        lock, = self.now._look("r2")[0].locks
        self.assertEqual((lock.candidate, self.now._look("r2")[0].held), (home, {made: (lock.id,)}))
        self.assertEqual(self.now.harness.recorded("r2", "input")["continuation"]["candidates"][0]["held"], [lock.id])
        self.people["home-face"] = "active"
        done = self.now.deliver("r2")
        self.assertTrue(any("已锁定的“人物”" in item["reason"] for item in done["actions"]), done["actions"])

    def test_only_what_was_seen_can_be_locked_and_it_can_be_released(self):
        self.studio(ask=None)
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True))
        home = self.of("home")
        self.assertEqual(self.now.lock("r1", home, "cast")["status"], "NOT_FOUND")
        self.studio()
        self.now.deliver("r1")
        self.assertEqual(self.now.lock("r1", home, "light")["status"], "NOT_FOUND")
        self.ok(self.now.lock("r1", home, "cast"))
        self.assertEqual(self.now.lock("r1", self.of("street"), "cast", locked=False)["status"], "NOT_FOUND")
        self.assertEqual(self.ok(self.now.lock("r1", home, "cast", locked=False))["locks"], [])

    def test_releasing_it_stops_holding_later_versions(self):
        """改口：解除之后，接续不再带这条要求。旧任务当时带着它，仍读得懂。"""
        self.begin()
        self.ok(self.now.lock("r1", self.of("home"), "cast"))
        self.ok(self.extend(fill=aim("studio")))
        self.now.deliver("r2")
        self.ok(self.now.lock("r2", self.of("home"), "cast", locked=False))
        self.ok(self.extend("r3", "r2", fill=aim("stage")))
        mine = {row["request_id"] for row in self.mine("r3")}
        self.assertFalse([text for key, text in self.texts() if key in mine and "已由用户锁定" in text])
        self.assertEqual(self.ok(self.now.deliver("r3")).get("locks", []), [])
        self.assertEqual([item["candidate"] for item in self.now.locks("r1")], [self.of("home")], "父运行里的决定不变")

    def test_a_lock_whose_ground_fell_away_says_so(self):
        """锁定之后主责更正了观察：锁定写明要复核，不悄悄换成新的作用，也不替用户解除。"""
        self.begin()
        home = self.of("home")
        self.ok(self.now.lock("r1", home, "cast"))
        asked = self.now.harness.recorded("r1", "question")
        for key, item in self.now.harness.recorded("r1", "observation").items():
            if asked[key]["subject"] == home:
                item["effects"]["cast"] = "active"
                self.now.deliver("r1", None, {"schema": "reviews/1", "observations": [item]})
        self.assertEqual([(item["effect"], item["recheck"]) for item in self.now.locks("r1")], [("calm", True)])
        self.assertTrue(self.now.deliver("r1")["locks"][0]["recheck"])

    def test_a_locked_relation_is_not_worked_on(self):
        """会改动人物的做法，锁定人物之后不拿来补场景。"""
        self.commission["wanted"] = [*self.commission["wanted"][1:]]
        for use in self.matrix["search_directions"][0]["operators"]:
            if use["op"] == "Reframe":
                use["links"] = ["cast"]
        self.begin()
        self.ok(self.now.lock("r1", self.of("home"), "cast"))
        done = self.extend(fill=aim("studio"))
        self.assertEqual((done["status"], self.mine("r2")), ("GAP", []), done)


class SharedPictureTest(CastingCase):
    """父运行缺一张近景，由接续补。"""

    def lacking(self):
        """父运行只够出三张图，少的是哪一张由它自己定。"""
        self.grant = {**self.grant, "limits": {"calls": 40, "images": 3}}
        self.begin()
        gap, = self.now.query("r1")["gaps"]
        self.gap = f"{gap['candidate']}/{gap['view']}"
        return self.gap

    def drawn(self):
        name, view = self.gap.split("/")
        text = self.saved()[name]["proposal"]
        return self.got(f"{text} & {'人物近景' if view == 'face' else '全景，环境'}", "image")

    def test_two_continuations_at_once_draw_it_once(self):
        gap, start, grants = self.lacking(), threading.Barrier(2), {name: self.another(name, images=8) for name in ("r2", "r3")}
        sessions = {name: self.studio() for name in grants}

        def go(name):
            start.wait()
            return sessions[name].extend(name, "r1", grants[name], views=[gap])
        with ThreadPoolExecutor(2) as pool:
            done = list(pool.map(go, grants))
        self.assertEqual([item["status"] for item in done], ["OK", "OK"], done)
        self.assertEqual((self.drawn(), len(self.mine("r2")) + len(self.mine("r3"))), (1, 1))
        for name in grants:
            self.studio()
            self.assertEqual(self.ok(self.now.resume(name))["gaps"], [])
            self.assertEqual(len(self.ok(self.now.deliver(name))["list"]), 2)
        self.assertEqual(self.drawn(), 1)

    def flawed(self):
        """r2 补出了那张图，主责看出画错了。r3 是同一父版的另一次接续。"""
        gap = self.lacking()
        self.ok(self.extend(grant=self.another("r2", images=8), views=[gap]))
        name, view = gap.split("/")
        self.wrong[f"{self.scheme(name)}-{view}"] = "方扣画成了圆扣"
        self.now.deliver("r2")
        return gap, self.mine("r2")[0]["request_id"]

    def test_a_picture_known_to_be_wrong_brings_its_problem_along(self):
        """有图但主责已判有问题：取来时问题一起来，不算合格，也不另起首发。重出接在最新一笔后面，复验过才算数。"""
        gap, old = self.flawed()
        self.studio(ask=None)
        done = self.ok(self.extend("r3", grant=self.another("r3", images=8), views=[gap]))
        item, = done["gaps"]
        self.assertEqual((item["flaw"], item["request_id"], done["complete"], self.mine("r3")), ("方扣画成了圆扣", old, False, []))
        self.assertEqual(self.drawn(), 1)
        name, view = gap.split("/")
        again = f"fixed-{self.scheme(name)}-{view}"
        text = self.saved()[name]["proposal"]
        self.pictures = {f"{text} & 上一张图有问题": [self.picture(again)], **self.pictures}
        self.people[again] = "calm"
        self.studio()
        self.ok(self.now.redo("r3", old, "user_request"))
        new, = self.mine("r3")
        self.assertEqual(new["predecessor"], old)
        self.assertTrue(any("方扣画成了圆扣" in text for key, text in self.texts() if key == new["request_id"]), "原问题须送到")
        done = self.ok(self.now.deliver("r3"))
        self.assertEqual((done["complete"], [item for item in done["actions"] if item["kind"] == "repair"]), (True, []))
        self.assertEqual(self.ok(self.now.query("r3"))["gaps"], [])
        # 另一次接续仍用自己判过的那张，知道后来重出过。
        self.assertEqual(self.now.query("r2")["gaps"][0]["flaw"], "方扣画成了圆扣")
        self.assertEqual(self.now.redo("r2", old, "user_request")["status"], "CONFLICT")
        self.assertIn(new["request_id"], self.place("r2", gap)["next"])

    def test_a_picture_whose_file_is_gone_is_not_redrawn_by_itself(self):
        """有过图而原件打不开：照实写缺图，不自动重画，也不当成没有出过。恢复原件就能用。"""
        gap = self.lacking()
        self.ok(self.extend(grant=self.another("r2", images=8), views=[gap]))
        name, view = gap.split("/")
        ref = next(item["ref"] for item in self.now.harness.previews("r2")["previews"] if (item["candidate"], item["view"]) == (name, view))
        fetch = self.now.harness.store.fetch_bytes

        def lost(wanted):
            if wanted == ref:
                raise OSError("打不开")
            return fetch(wanted)
        self.studio(ask=None).harness.store.fetch_bytes = lost
        done = self.ok(self.extend("r3", grant=self.another("r3", images=8), views=[gap]))
        self.assertEqual((done["gaps"][0]["lost"], done["gaps"][0]["request_id"], self.mine("r3"), self.drawn()), (True, self.mine("r2")[0]["request_id"], [], 1))
        self.studio()
        self.assertEqual(self.ok(self.now.resume("r3"))["gaps"], [])

    def test_a_revision_keeping_a_redrawn_picture_travels_alone(self):
        """改版沿用的是上一版重出过的图，只带这一版接续：图照用，再要改时接在那张后面。"""
        self.begin()
        home = self.of("home")
        old = self.place("r1", f"{home}/full")["request_id"]
        self.pictures = {"坐在窗边 & 上一张图有问题": [self.picture("again-home-full")], **self.pictures}
        self.studio()
        self.ok(self.now.redo("r1", old, "user_request", "窗外太亮"))
        self.now.deliver("r1")
        kept = self.place("r1", f"{home}/full")["request_id"]
        made = self.ok(self.now.revise("r1", {
            "parent": home, "proposal": "人物坐在窗边，手提包放在膝上，坐姿更放松", "key_relations": ["窗光"], "conditions": [],
            "by": "视觉主责", "stand_in": True, "basis": "调坐姿", "keeps": {"full": "取景没有变", "face": "人物没有变"}}))["candidate"]["id"]
        self.ok(self.extend(candidates=[made]))
        self.assertEqual({(item["candidate"], item["request_id"]) for item in self.now.harness.previews("r2")["previews"] if item["view"] == "full"}, {(made, kept)})
        self.ok(self.now.deliver("r2"))
        self.assertEqual((self.now.query("r2")["gaps"], self.mine("r2")), ([], []))

    def test_the_bill_is_plain_before_anything_is_sent(self):
        gap = self.lacking()
        done = self.ok(self.extend(grant=self.another(images=5), views=[gap], dispatch=False))
        self.assertEqual((done["project_images"], self.drawn()), ({"used": 3, "received": 3, "limit": 5, "left": 2}, 0))
        short = self.extend("r3", grant=self.another("r3", images=4), fill=aim("studio", "stage"))
        self.assertEqual((short["status"], short["project_images"]), ("GAP", {"used": 3, "received": 3, "limit": 4, "left": 1}))

    def test_it_is_not_drawn_without_leave(self):
        """没有写明获准补的图不出，缺口照报。"""
        gap = self.lacking()
        done = self.ok(self.extend(grant=self.another(images=8)))
        self.assertEqual((self.mine("r2"), len(done["gaps"]), done["complete"]), ([], 1, False))
        self.assertIn("没有获准", str(done["refused"]))
        self.assertIn(gap, str(done["refused"]))

    def test_revoked_unclear_then_proven_stopped(self):
        """发出的一方撤权，还没核实停止：另一次接续不补。核实停了、仍没有图，接着补一次。"""
        gap = self.lacking()
        self.studio({"人物近景": "blind", "全景，环境": "blind"})
        self.extend(grant=self.another("r2", images=8), views=[gap])
        old, = self.mine("r2")
        self.now.revoke("r2", "local-user", "不做了")
        self.studio()
        done = self.ok(self.extend("r3", grant=self.another("r3", images=8), views=[gap]))
        self.assertEqual((self.mine("r3"), self.drawn(), len(done["gaps"])), ([], 1, 1))
        self.assertIn("还没有核实停止", str(done["refused"]))
        entry = self.executor._load(old["request_id"])
        self.executor._save(old["request_id"], {**entry, "hidden": False, "dead": True})
        spent = self.now.query("r2")["balance"]["calls"]
        done = self.ok(self.now.resume("r3"))
        new, = self.mine("r3")
        self.assertEqual((new["predecessor"], self.drawn(), done["gaps"]), (old["request_id"], 2, []))
        self.assertEqual((self.now.query("r2")["balance"]["calls"], self.now.query("r3")["balance"]["calls"]), (spent, 39))
        self.now.resume("r3")
        self.assertEqual(self.drawn(), 2, "只补一次")

    def test_a_worn_out_total_needs_the_users_word(self):
        gap = self.lacking()
        same = self.another("r2", images=3)
        done = self.extend(grant=same, views=[gap])
        self.assertEqual((done["status"], self.mine("r2"), len(done["gaps"]), done["complete"]), ("GAP", [], 1, False))
        self.assertIn("images 需要 1，可用 0", done["reasons"])
        self.ok(self.now.raise_limits("r2", "一张", {"images": 1}, "local-user", "补近景"))
        self.assertEqual(self.ok(self.now.resume("r2"))["gaps"], [])
        self.assertEqual((self.drawn(), self.now.query("r2")["balance"]["images"]), (1, 0))


if __name__ == "__main__":
    unittest.main()
