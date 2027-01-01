"""四类留存与版本追溯：已交未选、因名额没有展示、草稿、没有派发的计划都找得回，调阅零生成；升级之后两次运行各查得到当时的版本。"""

import json
import sqlite3
import unittest
from unittest import mock

from casting import CastingCase

import studio.app
from contracts.codec import digest, parse
from contracts.search import Matrix


def aim(*names):
    return [{"relation": "scene", "effect": name} for name in names]


class ShelfTest(CastingCase):
    def four_kinds(self):
        """做出四类各至少一项，再把额度用完、缩小名额。"""
        self.commission["opportunities"], self.grant["limits"] = 4, {"calls": 40, "images": 12}
        self.commission["required"] = [{"direction": "scene_play", "operator": op} for op in ("Vary", "Invert", "Reframe", "Transfer")]
        self.develop["street"] = "街景还可以更具体"
        self.studio({"把场景换成舞台": "partial"})
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True))
        self.now.deliver("r1", {"top": 3})
        self.now.deliver("r1", {"top": 1})
        self.now.deliver("r1", {"top": 1, "directions": ["people"]})

    def test_all_four_come_back_after_restart_without_making_anything(self):
        self.four_kinds()
        first = next(iter(self.now.deliveries("r1", True)))
        self.ok(self.now.choose("r1", first, self.of("home")))
        used = self.now.query("r1")["balance"]
        sent, before = len(self.texts()), self.now.query("r1")
        self.studio(ask=None)
        for _ in range(2):
            found = self.ok(self.now.shelf("r1"))
        self.assertEqual(found["chosen"], [self.of("home")])
        waiting = {self.scheme(item["id"]): item for item in found["delivered_not_chosen"]}
        self.assertEqual(set(waiting), {"street", "studio"})
        self.assertEqual(waiting["street"]["conditions"], ["包不能被手臂挡住"])
        self.assertEqual({item["kind"] for item in found["drafts"]}, {"incomplete", "to_develop"})
        half = next(item for item in found["drafts"] if item["kind"] == "incomplete")
        self.assertIn("人物站在舞台追光里", str(half["item"]))
        kinds = {item["kind"]: item for item in found["not_sent"]}
        self.assertIn("田野", kinds["unselected"]["text"])
        self.assertIn("手提包的款式、颜色和方扣不变", kinds["unselected"]["conditions"])
        # 当时交出去的那一份，对着原件还能原样打开，图也在。
        content = self.now.query("r1", record=f"rehearsal-delivery/{first}")["content"]
        self.assertEqual({item["id"] for item in content["list"]}, {self.of("home"), *(item["id"] for item in waiting.values())})
        for item in waiting.values():
            for ref in item["images"].values():
                self.assertEqual(self.now.harness.open_image("r1", ref)["status"], "OK")
        after = self.now.query("r1")
        self.assertEqual((len(self.texts()), after["balance"], after["positions"], after["records"]), (sent, used, before["positions"], before["records"]))

    def test_left_out_by_the_limit_only(self):
        """只因名额没有展示的单独列出，不当成不合格。展示过一次的不再算。"""
        self.begin()
        self.studio().deliver("r1", {"top": 1})
        with self.now.harness.store.write() as db:
            # 只留下名额为 1 的那份清单，等于一开始就这样看。
            db.execute("DELETE FROM records WHERE kind = 'rehearsal-delivery' AND key != ?", (self.now.deliver("r1", {"top": 1})["delivery"],))
        found = self.now.shelf("r1")
        item, = found["not_shown_for_limit"]
        self.assertEqual((self.scheme(item["id"]), item["verdict"]["verdict"]), ("street", "qualified"))
        self.assertTrue(any("每方向最多" in reason for reason in item["reasons"]))
        self.now.deliver("r1", {"top": 3})
        self.assertEqual(self.now.shelf("r1")["not_shown_for_limit"], [])

    def test_a_plan_never_sent_is_found_and_can_be_taken_up(self):
        self.studio()
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True, dispatch=False))
        waiting = [item for item in self.now.shelf("r1")["not_sent"] if item["kind"] == "planned"]
        self.assertEqual([item["opportunity"] for item in waiting], ["b1/o1", "b1/o2"])
        self.now.revoke("r1", "local-user", "先停")
        self.assertEqual({item["reason"] for item in self.now.shelf("r1")["not_sent"] if item["kind"] == "planned"}, {"没有派发，已撤权：先停"})
        self.ok(self.extend(resumed=[waiting[0]["opportunity"]]))
        self.assertEqual(self.got(use="idea"), 1)

    def test_picking_up_only_the_named_gap_leaves_the_rest_alone(self):
        """用完预算、恢复额度之后，只接续指定的一项。原版本、已选项和别的留存不变，也不进新分支的实发内容。"""
        self.four_kinds()
        self.now.choose("r1", next(iter(self.now.deliveries("r1", True))), self.of("home"))
        before = self.now.shelf("r1")
        done = self.ok(self.extend(candidates=[self.of("home")], grant=self.another(), fill=aim("field")))
        self.assertEqual(len(done["plan"]["rows"]), 1)
        self.assertEqual([item["candidate"] for item in self.now.choices("r2", True)], [self.of("home")])
        mine = {row["request_id"] for row in self.mine("r2")}
        told = "".join(text for key, text in self.texts() if key in mine)
        self.assertFalse([part for part in ("快步走过", "纯色背景前", "追光") if part in told])
        after = self.now.shelf("r1")
        street = next(item for item in after["drafts"] if item["kind"] == "to_develop")
        self.assertEqual(street.pop("passed"), [{"run": "r2", "instead": [self.of("home")], "basis": None}], "只多记一句这次先做了谁")
        self.assertEqual(after, before)

    def test_a_draft_says_what_can_be_done_now(self):
        """还缺的写现在的下一步。补齐之后原件照留，写明由哪一笔补齐，不再叫人去补。撤了权的不催补。"""
        self.studio({"把场景放到街头": "partial"})
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True))
        draft, = self.now.shelf("r1")["drafts"]
        self.assertEqual((draft["kind"], "filled_by" in draft), ("incomplete", False))
        self.assertIn(f"{draft['request_id']} 为前序再执行（fill_gap）", draft["next"])
        self.studio()
        self.ok(self.now.redo("r1", draft["request_id"], "fill_gap"))
        after, = self.now.shelf("r1")["drafts"]
        later = self.mine("r1")
        filled = next(row["request_id"] for row in later if row["predecessor"] == draft["request_id"])
        self.assertEqual((after["item"], after["filled_by"]), (draft["item"], filled))
        self.assertIn(f"已由 {filled} 补齐", after["next"])
        self.assertEqual(self.now.redo("r1", draft["request_id"], "fill_gap")["status"], "OK", "照旧消息再补，取回同一笔")
        self.assertEqual(len(self.mine("r1")), len(later))

    def test_a_draft_that_cannot_be_filled_does_not_ask_for_it(self):
        self.studio({"把场景放到街头": "partial"})
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True))
        self.ok(self.now.revoke("r1", "local-user", "不做了"))
        draft, = self.now.shelf("r1")["drafts"]
        self.assertIn("现在不能再执行", draft["next"])

    def test_nothing_is_called_rejected_for_not_being_picked(self):
        self.begin()
        self.assertEqual({item["verdict"]["verdict"] for item in self.now.shelf("r1")["delivered_not_chosen"]}, {"qualified"})


class TraceTest(CastingCase):
    def upgraded(self):
        """矩阵换新版：只改没有做过的一项，带来的任务要求不变。"""
        matrix = json.loads(json.dumps(self.matrix))
        matrix["revision"] = "2"
        use = next(use for use in matrix["search_directions"][0]["operators"] if use["op"] == "Reframe")
        use["text"] = "把场景换成摄影棚的纯色背景，只留一束侧光"
        return matrix

    def test_each_run_shows_the_version_it_really_used(self):
        """矩阵和规划策略都升级，重启之后，父运行和接续各查得到当时的，互不覆盖。"""
        self.begin()
        before = self.now.trace("r1")
        with mock.patch.object(studio.app, "ALGORITHM", "exhaustive/2"), mock.patch.object(studio.app, "loaded", lambda name: {"version": "9", "digest": name}):
            self.studio()
            self.ok(self.extend(matrix=self.upgraded(), fill=aim("studio")))
            self.ok(self.now.deliver("r2"))
        self.studio()
        old, new = self.now.trace("r1"), self.now.trace("r2")
        self.assertEqual(old, before)
        self.assertEqual((old["matrix"]["revision"], new["matrix"]["revision"], new["parent"]), ("1", "2", "r1"))
        self.assertEqual((old["matrix"]["ref"], new["matrix"]["ref"]), (digest(parse(Matrix, self.matrix)), digest(parse(Matrix, self.upgraded()))))

        def used(found, ref):
            return found["runtimes"][ref]["strategy"]["planning"], found["runtimes"][ref]["packages"]["cie"]["version"]
        self.assertEqual(used(new, new["opened"]["runtime"]), ("exhaustive/2", "9"))
        self.assertNotEqual(used(old, old["opened"]["runtime"])[0], "exhaustive/2")
        # 接续里带来的判断，版本仍是父运行当时的；新判断是新版的。
        delivery = list(new["deliveries"].values())[-1]
        versions = {}
        for item in delivery["judgments"].values():
            versions.setdefault(item["run"], set()).add(used(new, item["runtime"])[0])
        self.assertEqual({key: value for key, value in versions.items()}, {"r1": {old["runtimes"][old["opened"]["runtime"]]["strategy"]["planning"]}, "r2": {"exhaustive/2"}})
        # 实际任务：各自的任务版本和实发原件都打得开。
        row, = new["tasks"]
        self.assertIn("只留一束侧光", self.now.query("r2", row["requests"][0])["request"]["sent_text"])
        self.assertFalse(any("只留一束侧光" in self.now.query("r1", key)["request"]["sent_text"] for key in old["requests"]))
        self.assertEqual((old["unknown"], new["unknown"]), ([], []))

    def test_what_an_old_run_did_not_record_stays_unknown(self):
        """旧运行没有留下版本：写未知。用新版打开、查看、接续之后，仍是未知，不拿现在的版本补。"""
        self.begin()
        self.settle()
        with sqlite3.connect(self.home / "harness.sqlite3") as db:
            db.execute("UPDATE events SET body = json_remove(body, '$.runtime') WHERE run_id = 'r1'")
        self.studio()
        found = self.ok(self.now.trace("r1"))
        self.assertIsNone(found["opened"]["runtime"])
        self.assertIn("登记运行时", found["unknown"])
        self.assertTrue(all(ref is None for item in found["requests"].values() for ref in item["runtimes"]))
        self.assertEqual((found["runtimes"], found["matrix"]["revision"]), ({}, "1"), "当时登记的矩阵照样查得到")
        self.ok(self.now.query("r1"))
        self.ok(self.extend(fill=aim("studio")))
        self.ok(self.now.deliver("r2"))
        self.assertEqual(self.now.trace("r1"), found)
        child = self.now.trace("r2")
        judged = list(child["deliveries"].values())[-1]["judgments"].values()
        self.assertEqual({item["run"]: item["runtime"] is None for item in judged}, {"r1": True, "r2": False})
        self.assertIsNotNone(child["opened"]["runtime"])

    def revise_judgment(self, run_id, kind, subject, *versions):
        """主责先后改几次同一条判断。"""
        asked = self.now.harness.recorded(run_id, "question")
        key, item = next((k, v) for k, v in self.now.harness.recorded(run_id, kind).items() if asked[k]["subject"] == subject)
        for changes in versions:
            self.now.deliver(run_id, None, {"schema": "reviews/1", f"{kind}s": [{**item, **changes}]})
        return key

    def test_what_happens_later_does_not_rewrite_what_a_list_was_based_on(self):
        """清单存下之后，判断改过又改回原样，版本也升级了：父运行和接续的旧清单，依据和版本都还是当时的。"""
        self.begin()
        self.ok(self.extend())
        self.ok(self.now.deliver("r2"))
        before = {name: self.now.trace(name)["deliveries"] for name in ("r1", "r2")}
        self.now.harness.describe({"x": "2"}, {"planning": "exhaustive/2"})
        key = self.revise_judgment("r1", "appraisal", self.of("home"), {"basis": "换个说法"}, {})
        after = {name: self.now.trace(name)["deliveries"] for name in ("r1", "r2")}
        for name, lists in before.items():
            for delivery, content in lists.items():
                self.assertEqual(after[name][delivery], content, name)
        history = self.now.trace("r1")["records"][f"appraisal/{key}"]
        self.assertEqual((len(history), history[0]["ref"] == history[2]["ref"]), (3, True))
        self.assertNotEqual(history[0]["runtime"], history[2]["runtime"], "内容相同，也分得清是哪一次存下的")

    def test_a_judgment_that_no_longer_matches_is_unknown(self):
        """清单记的那一版判断对不上当时存着的：写没有留下，不拿内容相近或后来的顶替。"""
        self.begin()
        name, = self.now.trace("r1")["deliveries"]
        content = self.now.harness.recorded("r1", "rehearsal-delivery")[name]
        question = next(iter(content["judgments"]))
        with sqlite3.connect(self.home / "harness.sqlite3") as db:
            db.execute("UPDATE events SET body = json_set(body, '$.ref', 'gone') WHERE kind = 'recorded' AND json_extract(body, '$.key') = ?", (question,))
        self.studio()
        found = self.now.trace("r1")["deliveries"][name]["judgments"][question]
        self.assertEqual(found, {"ref": content["judgments"][question], "runtime": None})

    def test_a_matrix_that_changes_how_pictures_are_taken_is_not_accepted(self):
        """带来的图是照原来的视图要求出的：要求变了、关系要看的视图多了，登记之前就拒绝。只改显示名称的照常。"""
        self.begin()

        def text(matrix):
            matrix["views"][0]["text"] = "全景，人物背对镜头，看得见手提包背面"

        def more(matrix):
            matrix["relations"][1]["views"] = ["full", "face"]
        for change in (text, more):
            matrix = self.upgraded()
            change(matrix)
            done = self.extend(matrix=matrix)
            self.assertEqual((done["status"], self.now.query("r2")["status"]), ("INVALID_INPUT", "NOT_FOUND"))
            self.assertIn("“场景”要看的视图或视图的要求", done["reasons"][0])
        matrix, asked = self.upgraded(), len(self.asked)
        matrix["views"][0]["label"] = "远景"
        self.ok(self.extend(matrix=matrix))
        self.ok(self.now.deliver("r2"))
        self.assertFalse([item for item in self.asked[asked:] if item[0] == "observation"], "没有变的不重问")

    def test_each_relation_is_judged_from_the_same_views_as_before(self):
        """每项关系靠哪些视图取证也不能变：多看一个、两项互换，旧图旧判断都不算数，登记之前就拒绝。"""
        self.begin()
        for name, views in {"人物多看全景": {"cast": ["full", "face"]}, "人物场景互换": {"cast": ["full"], "scene": ["face"]}}.items():
            with self.subTest(name):
                matrix = self.upgraded()
                for relation in matrix["relations"]:
                    relation["views"] = views.get(relation["id"], relation["views"])
                done = self.extend(matrix=matrix)
                self.assertEqual((done["status"], self.now.query("r2")["status"]), ("INVALID_INPUT", "NOT_FOUND"))
                self.assertIn("要看的视图或视图的要求", done["reasons"][0])

    def test_a_view_that_is_not_used_does_not_stop_it(self):
        """摄影棚那一版只有全景：场景或人物改成要靠别的视图看的不能接，只改近景要求的不相干，照常接。"""
        self.begin()
        self.ok(self.extend("r8", grant=self.another("g8", images=20), fill=aim("studio")))
        self.now.deliver("r8")
        given = {"grant": self.another("g9", images=20), "candidates": [self.of("studio", "r8")]}
        for relation in (0, 1):
            matrix = self.upgraded()
            matrix["relations"][relation]["views"] = ["full", "face"]
            self.assertEqual((self.extend("r9", "r8", matrix=matrix, **given)["status"], self.now.query("r9")["status"]), ("INVALID_INPUT", "NOT_FOUND"))
        matrix = self.upgraded()
        matrix["views"][1]["text"] = "人物近景，正脸，看得清手"
        self.ok(self.extend("r9", "r8", matrix=matrix, **given))

    def test_only_the_views_in_use_have_to_say_the_same(self):
        """人物靠全景和近景看，带来的舞台那一版只有全景。只改近景的说明照常接，补的新任务做完。改全景的说明、任一关系换了看哪些视图仍不能接。"""
        def views(matrix, relation, *names):
            matrix["relations"][relation]["views"] = list(names)
        views(self.matrix, 0, "full", "face")
        self.begin()
        self.ok(self.extend("r8", grant=self.another("g8", images=20), fill=aim("stage")))
        self.now.deliver("r8")
        given = {"grant": self.another("g9", images=20), "candidates": [self.of("stage", "r8")], "fill": aim("field")}
        for name, change in {
                "改全景": lambda matrix: matrix["views"][0].update(text="全景，要拍到脚"), "场景加近景": lambda matrix: views(matrix, 1, "full", "face"),
                "人物不看近景": lambda matrix: views(matrix, 0, "full")}.items():
            with self.subTest(name):
                matrix = self.upgraded()
                change(matrix)
                self.assertEqual((self.extend("r9", "r8", matrix=matrix, **given)["status"], self.now.query("r9")["status"]), ("INVALID_INPUT", "NOT_FOUND"))
        matrix = self.upgraded()
        matrix["views"][1]["text"] = "人物近景，正脸，看得清手"
        self.ok(self.extend("r9", "r8", matrix=matrix, **given))
        self.assertTrue(self.ok(self.now.deliver("r9"))["complete"])
        self.assertEqual(len(self.mine("r9")), 2)

    def test_a_lock_judged_from_the_changed_view_needs_review(self):
        """锁定着人物时改近景的说明：带来的那一版用不到近景，可以接，但锁定按待复核处理，先不规划也不派发。"""
        self.matrix["relations"][0]["views"] = ["full", "face"]
        self.begin()
        self.ok(self.extend("r8", grant=self.another("g8", images=20), fill=aim("stage")))
        self.now.deliver("r8")
        self.ok(self.now.lock("r8", self.of("home", "r8"), "cast"))
        matrix = self.upgraded()
        matrix["views"][1]["text"] = "人物近景，正脸，看得清手"
        done = self.extend("r9", "r8", matrix=matrix, grant=self.another("g9", images=20), candidates=[self.of("stage", "r8")], fill=aim("field"))
        self.assertEqual(([(item["relation"], item["recheck"]) for item in done["locks"]], self.mine("r9")), ([("cast", True)], []), done)
        self.assertEqual((done["status"], "请重新锁定或解除，再执行 resume" in done["reasons"][0]), ("CONFLICT", True))
        self.ok(self.now.lock("r9", self.of("home", "r8"), "cast", locked=False))
        self.ok(self.now.resume("r9"))
        self.assertEqual(len(self.mine("r9")), 2)

    def test_a_matrix_that_changes_the_old_task_is_not_accepted(self):
        """新版改了带来的任务的说法：拿新说法判断旧成果就不是当时派发的那一项，登记之前就拒绝。"""
        self.begin()
        matrix = self.upgraded()
        matrix["relations"][0]["observe"] = "近景里人物的手在哪里"
        done = self.extend(matrix=matrix, fill=aim("studio"))
        self.assertEqual((done["status"], self.now.query("r2")["status"]), ("INVALID_INPUT", "NOT_FOUND"))
        self.assertIn("与当时派发的不同", done["reasons"][0])

    def test_changed_effects_are_asked_again_not_reused(self):
        """新版改了作用的说法，旧判断不再算数，重新问；父运行的判断不动。"""
        self.begin()
        matrix = self.upgraded()
        matrix["relations"][0]["effects"][0]["text"] = "人物安静端详商品，没有动作"
        asked, before = len(self.asked), self.now.trace("r1")
        self.studio()
        self.ok(self.extend(matrix=matrix, candidates=[self.of("home")]))
        self.now.deliver("r2")
        self.assertIn(("observation", self.of("home")), self.asked[asked:])
        self.assertEqual(self.now.trace("r1"), before)

    def test_the_version_says_which_program_really_ran(self):
        """版本写着声明的版本号和源文件内容摘要，执行端实际报告的另记一处。"""
        self.begin()
        found = self.now.trace("r1")
        runtime, = found["runtimes"].values()
        self.assertEqual(set(runtime["packages"]), {"contracts", "cie", "harness", "studio"})
        self.assertTrue(all(len(item["digest"]) == 64 for item in runtime["packages"].values()))
        self.assertEqual((runtime["executor"]["name"], runtime["strategy"]["cea"]), ("controlled", "cea/1"))
        self.assertEqual({item["host"] for item in found["requests"].values()}, {None})


if __name__ == "__main__":
    unittest.main()
