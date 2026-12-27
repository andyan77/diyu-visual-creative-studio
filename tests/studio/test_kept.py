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
        self.assertEqual({item["reason"] for item in self.now.shelf("r1")["not_sent"] if item["kind"] == "planned"}, {"已撤权，没有派发"})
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
        self.assertEqual(self.now.shelf("r1"), before)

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
