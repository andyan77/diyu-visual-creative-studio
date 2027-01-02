"""从委托和专业资料到能直接派发的矩阵：两头对账、逐字核引文、错了再问一次、中断接着做。资料是编造的，执行端是模拟的。"""

import copy
import json
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path

from packing import MATERIAL, PackingCase, Scribe
from support import CASES

from contracts.codec import parse
from contracts.search import Commission, Matrix, RequiredTask, Requirement, Want
from studio import table
from studio.desk import Desk

HIKE = "也要适合徒步"


REACH, APART = {"relation": "reach", "effect": "seated"}, {"relation": "layout", "effect": "apart"}


class DirectTest(PackingCase):
    def test_the_products_go_straight_into_a_run(self):
        """同一句话要两种场合：两项都成了必保，够两次机会就都排上，只够一次就先报缺。"""
        done = self.made()
        self.assertTrue(done["complete"])
        self.assertEqual(sorted(self.steps()), ["inventory", "requirements", "space", "usage"])
        commission = done["files"]["commission"]
        self.assertEqual([item["states"] for item in commission["required"]], [[{"dimension": "use", "state": "meeting"}], [{"dimension": "use", "state": "hike"}]])
        self.assertEqual((commission["text"], commission["facts"]), (self.commission["text"], self.commission["facts"]))
        ran = self.go(done)
        self.assertTrue(ran["complete"], ran)
        self.assertTrue(ran["fulfilled"], ran)
        self.assertEqual(len(self.sessions[-1].recorded("r1", "input")["spec"]["required"]), 2)
        taken = [state["state"] for row in ran["plan"]["rows"] for state in row.get("states", ()) if state["dimension"] == "use"]
        self.assertEqual(sorted(taken)[:2], ["hike", "meeting"])
        short = self.studio().run("r2", {**commission, "opportunities": 1}, done["files"]["matrix"], self.grant)
        self.assertEqual((short["status"], short["complete"]), ("GAP", False))

    def test_without_claims_every_entry_still_has_a_standing(self):
        """资料没有专业声明，走模型起草：每条照样写能不能用和为什么，种类和许可没有依据，就写没有，不补造。"""
        done = self.made()
        found = {item["id"]: item for item in done["files"]["matrix"]["standings"]}
        self.assertEqual(set(found), {item["id"] for item in done["files"]["inventory"]["entries"]})
        self.assertFalse(any({"kind", "permits", "purposes"} & set(item) for item in found.values()))
        self.assertTrue(all(item["state"] == "open" or item.get("why") for item in found.values()))

    def test_a_requirement_left_out_is_never_called_delivered(self):
        """徒步写成做不到：会议那份合格了，做没做完照旧是做完，约定仍没有交齐，处处写明缺哪条、为什么、怎么补。写了别的去向又写做不到的，也算。"""
        def drop(required, open_=None):
            def change(found):
                found["requirements"][1].update(required=required, open=open_, why="资料没有写走动时怎么取")
                found["directions"][0]["serves"] = ["R1"]
            return self.changed("usage", change)
        for n, (open_, said) in enumerate(((None, "这次没有安排：资料没有写走动时怎么取"), ("徒步装法", "有一部分这次没有安排：资料没有写走动时怎么取"))):
            with self.subTest(open_):
                Scribe.script["usage"] = [drop([], open_)]
                studio, run_id = self.studio(), f"r{n}"
                done = self.made(studio=studio, run_id=f"a{n}")
                self.assertIn(said, str(done["notices"]))
                planned = self.go(done, run_id, studio, dispatch=False)
                self.go(done, run_id, studio)
                for view in (planned, studio.query(run_id), studio.deliver(run_id), studio.resume(run_id)):
                    self.assertIs(view["fulfilled"], False)
                    lack, = [item for item in view["lacking"] if item["kind"] == "requirement"]
                    self.assertEqual((lack["what"], lack["why"]), (f"委托要求“{HIKE}”", said))
                    self.assertIn("重新执行 prepare", lack["next"])
                self.assertTrue(studio.query(run_id)["complete"])
                self.assertEqual([item["kind"] for item in studio.deliver(run_id)["lacking"]], ["requirement"], "会议已经合格")
        # 要出图的，网页上也写明。
        def pictured(found):
            left = drop([])
            found.update(directions=left["directions"], requirements=left["requirements"], views=[{"id": "whole", "label": "整包图", "text": "整只包打开"}])
            for item in found["relations"]:
                item.update(confirmed_by="preview", views=["whole"])
        Scribe.script["usage"], studio = [self.changed("usage", pictured)], self.studio()
        self.go(self.made(studio=studio, run_id="a8"), "r8", studio)
        page = Desk(studio, "r8", stand_in=True).state({})
        self.assertEqual(page["views"], {"whole": "整包"}, "各处都在后面加“图”字，叫法里不再带一个")
        self.assertEqual((page["fulfilled"], [item["what"] for item in page["lacking"] if item["kind"] == "requirement"]), (False, [f"委托要求“{HIKE}”"]))
        # 照提示从委托里去掉这句再来，就交得齐。
        def without(found):
            found["requirements"].pop(1)
        Scribe.script["requirements"] = [self.changed("requirements", without)]

        def fewer(found):
            without(found)
            for item in found["requirements"][1:]:
                item["id"] = f"R{int(item['id'][1:]) - 1}"
            found["directions"][0]["serves"] = ["R1"]
        Scribe.script["usage"], studio = [self.changed("usage", fewer)], self.studio()
        text = self.commission["text"].replace(HIKE, "")
        self.assertNotEqual(text, self.commission["text"])
        self.go(self.made(studio=studio, run_id="a9", commission={**self.commission, "text": text}), "r9", studio)
        self.assertIs(studio.deliver("r9")["fulfilled"], True)

    def test_rules_between_what_the_creator_settles_reach_the_executor(self):
        """只指定场合，先后和装法留给专家定：两者之间的条件写在执行端实际收到的正文里，主责判响应时看到的也是同一段。"""
        def change(found):
            found["relations"][0]["dimensions"] = ["use", "order", "opening", "cells"]
            found["directions"][0]["operators"][0]["varies"] = ["use"]
            found["conflicts"] = [{"states": [{"dimension": "order", "state": "back"}, {"dimension": "opening", "state": "top"}], "reason": "重的贴背就够不到顶"}]
        Scribe.script["usage"] = [self.changed("usage", change)]
        self.go(self.made())
        sent = [text for _, text in self.texts() if "要变成：场合" in text and "只看" not in text and "专业资料：" not in text]
        self.assertTrue(sent)
        for text in sent:
            self.assertEqual(text.count("没有指定、由你定的变量，定的时候要守住下面几条："), 1)
            for line in ("“分格——一只可拆内袋”要先有“开口——整片前翻打开”，K4 可拆内袋只能配整片前翻", "不能同时成立，重的贴背就够不到顶"):
                self.assertEqual(text.count(line), 1)

    def test_one_limit_written_both_ways_is_sent_once(self):
        """“甲要先有乙”和“甲不能配丙”，乙和丙是同一个变量的两种取法，说的是一件事，只送一遍。真正另有一层意思的互斥照送，能排的组合一个不变。"""
        same = {"states": [{"dimension": "cells", "state": "pouch"}, {"dimension": "opening", "state": "top"}], "reason": "顶开口装不下可拆内袋"}
        other = {"states": [{"dimension": "order", "state": "back"}, {"dimension": "opening", "state": "top"}], "reason": "重的贴背就够不到顶"}
        plans = []
        for n, conflicts in enumerate(([other], [same, other])):
            def change(found):
                found["relations"][0]["dimensions"] = ["use", "order", "opening", "cells"]
                found["directions"][0]["operators"][0]["varies"] = ["use"]
                found["conflicts"] = conflicts
            Scribe.script["usage"], studio = [self.changed("usage", change)], self.studio()
            before = len(self.texts())
            ran = self.go(self.made(studio=studio, run_id=f"a{n}"), f"r{n}", studio)
            plans.append([row.get("states") for row in ran["plan"]["rows"]])
            sent = [text for _, text in self.texts()[before:] if "要变成：场合" in text and "只看" not in text and "专业资料：" not in text]
            self.assertTrue(sent)
            for text in sent:
                self.assertNotIn("顶开口装不下可拆内袋", text)
                self.assertEqual((text.count("K4 可拆内袋只能配整片前翻"), text.count("重的贴背就够不到顶")), (1, 1))
        self.assertEqual(plans[0], plans[1])

    def test_the_entry_text_reaches_the_task_that_uses_it(self):
        """原文由程序照抄到用到它的任务，受限的连同限制一起，没有用到的不送。"""
        self.go(self.made())
        lines = MATERIAL.splitlines()
        structure = next(text for _, text in self.texts() if "换一种开口和分格来组织物品" in text and "交给" not in text and "专业资料：" not in text)
        for number in (7, 8, 10):
            self.assertIn(lines[number - 1], structure)
        self.assertIn("这次只在这个范围里可用：只在用到可拆内袋时起作用", structure)
        self.assertNotIn(lines[8], structure)

    def test_every_line_can_be_traced_both_ways(self):
        done = self.made()
        meeting = next(item for item in done["requirements"] if item["id"] == "R1")
        self.assertEqual((meeting["quote"], len(meeting["tasks"]), meeting["delivery"]), ("既要适合开会", 1, ["by_use"]))
        by_id = {item["id"]: item for item in done["tasks"]}
        self.assertEqual(by_id[meeting["tasks"][0]]["for"], ["R1"])
        self.assertTrue(all(item.get("for") or item.get("explore") for item in done["tasks"]))
        self.assertEqual([item["text"] for item in done["files"]["inventory"]["unassigned"]][:2], ["# 背包收纳手册（样例）", "本手册是为演示编写的，不是真实的专业资料。"])

    def test_images_given_by_relative_path_go_through(self):
        """从命令行走：委托写相对路径的图片，结果写到别的目录，不改一字交给 run。"""
        from harness.controlled import draw
        folder, home = self.home / "in", self.home / "data"
        folder.mkdir()
        (folder / "包.png").write_bytes(draw("包"))
        (folder / "commission.json").write_text(json.dumps({**self.commission, "images": [
            {"source": "包", "version": "1", "role": "product", "path": "包.png"}]}, ensure_ascii=False), encoding="utf-8")
        case, out = CASES / "packing", self.home / "far" / "out"

        def call(*rest):
            code = "import sys; sys.path[:0] = %r; from studio.__main__ import main; sys.exit(main())" % sys.path
            found = subprocess.run([sys.executable, "-B", "-c", code, "--home", str(home), "--replies", str(case / "replies.json"), *map(str, rest)], capture_output=True, text=True)
            return found.returncode, json.loads(found.stdout or "{}"), found.stderr
        given = ("--commission", folder / "commission.json", "--material", case / "material.md", "--grant", case / "grant.json", "--expert", self.expert, "--out", out)
        code, done, error = call("prepare", "--run", "a1", *given)
        self.assertEqual((code, done.get("status")), (0, "OK"), (done, error))
        self.assertNotIn(str(self.home), (out / "commission.json").read_text(encoding="utf-8"))
        code, ran, error = call("run", "--run", "r1", "--commission", out / "commission.json", "--matrix", out / "matrix.json", "--grant", case / "grant.json")
        self.assertEqual((code, ran.get("complete")), (0, True), (ran, error))
        self.assertIn("要求是否列全未确认", str(ran["requirements"]))
        code, other, _ = call("prepare", "--run", "a2", *given)
        self.assertEqual((code, other["status"]), (1, "CONFLICT"), "别的运行写的不覆盖")
        code, sure, _ = call("prepare", "--run", "a1", *given, "--confirm", "对着委托逐句看过", "--rehearse")
        self.assertEqual(code, 0, sure)
        self.assertTrue(json.loads((out / "commission.json").read_text(encoding="utf-8"))["prepared"]["confirmed"]["stand_in"])


class ListedTest(PackingCase):
    def test_ideation_is_told_to_write_the_scheme_as_one_text(self):
        """执行端允许把一栏分成几段返回，候选只收整段。由 prepare 写出的矩阵写明这一句，手写的矩阵正文不变。"""
        from studio.express import WHOLE
        studio = self.studio()
        done = self.made(studio=studio)
        self.go(done, studio=studio)
        self.go({"files": done["files"] | {"matrix": {name: value for name, value in done["files"]["matrix"].items() if name != "material"}}}, "r2", studio)
        for run_id, told in (("r1", True), ("r2", False)):
            texts = [studio.query(run_id, request["request_id"])["request"]["sent_text"] for place in studio.harness.query(run_id)["positions"] for request in place["requests"] if place["use"] == "ideation"]
            self.assertTrue(texts)
            self.assertEqual({WHOLE in text for text in texts}, {told})

    def test_missing_it_never_reads_as_all_covered(self):
        """列漏了，程序查不出来：从适配到交付，处处写着没有确认列全。"""
        Scribe.script["requirements"] = [self.changed("requirements", lambda found: found["requirements"].pop(1))]

        def fewer(found):
            found["requirements"].pop(1)
            for item in found["requirements"][1:]:
                item["id"] = f"R{int(item['id'][1:]) - 1}"
            found["directions"][0]["serves"] = ["R1"]
        Scribe.script["usage"] = [self.changed("usage", fewer)]
        done, told = self.made(), "要求是否列全未确认"
        self.assertIn(told, str(done["notices"]))
        self.assertIn(self.commission["text"], done["commission"])
        studio = self.studio()
        for view in (self.go(done, studio=studio), studio.query("r1"), studio.resume("r1"), studio.deliver("r1")):
            self.assertIn(told, json.dumps(view, ensure_ascii=False))

    def test_confirming_is_a_persons_call(self):
        studio = self.studio()
        self.assertEqual(self.adapt(studio, confirm="看过")["status"], "CONFLICT", "还没有清单，不能先确认")
        self.made(studio=studio)
        asked = len(Scribe.asked)
        done = self.made(studio=studio, confirm="演练看过", stand_in=True)
        self.assertIn("演练确认", str(done["notices"]))
        done = self.made(studio=studio, confirm="逐句看过")
        self.assertNotIn("列全", str(done["notices"]))
        self.assertEqual(self.adapt(studio, confirm="演练", stand_in=True)["status"], "CONFLICT")
        self.assertEqual(self.made(studio=studio)["files"]["commission"]["prepared"]["confirmed"]["basis"], "逐句看过")
        self.assertEqual(len(Scribe.asked), asked, "确认不再问模型")


class CheckedTest(PackingCase):
    def once(self, change, step="usage"):
        """第一次错一处，第二次改对。返回第二次收到的正文。"""
        Scribe.script[step] = [self.changed(step, change), self.good[step]]
        self.made()
        again = [text for name, text in Scribe.asked if name == step and "上一次的回答没有通过核对" in text]
        self.assertEqual(len(again), 1)
        return again[0]

    def test_each_slip_is_found_and_told(self):
        def add(found):
            found["entries"].append({"id": "K9", "use": "none", "why": "没有"})
        slips = {
            "条目 K3 没有交代这次怎么用": lambda found: found["entries"].pop(2),
            "条目 K9 资料里没有": add,
            "条目 K5 没有打开，也没有写原因": lambda found: found["entries"][4].pop("why"),
            "没有去向": lambda found: found["requirements"][2].update(fixed=False),
            "也没有标明是自主探索": lambda found: found["directions"][1].update(explore=None),
            "不进任何交付方向": lambda found: found["delivery"].pop(1),
            "却没有挂视图": lambda found: (found["relations"][0].update(confirmed_by="preview"), found.update(views=[{"id": "whole", "label": "整包", "text": "整只包打开"}])),
            "不同状态不到两个": lambda found: found["variables"][0].update(states=found["variables"][0]["states"][:1]),
            "创作者看不到它": lambda found: (found["directions"][1]["operators"][0].update(varies=["opening"]), found["relations"][1].update(dimensions=["opening"])),
        }
        for number, (told, change) in enumerate(slips.items()):
            with self.subTest(told):
                self.setUp()
                self.assertIn(told, self.once(change))

    def test_a_quote_off_by_one_word_is_refused(self):
        text = self.once(lambda found: found["requirements"][0].update(quote="既要适合会议"), "requirements")
        self.assertIn("不是委托里的原话", text)
        given = {"schema": "inventory/1", "material": self.made()["files"]["inventory"]["material"], "entries": [{"id": "K1", "quote": "可从顶部或侧面打开"}]}
        done = self.adapt(run_id="a2", inventory=given)
        self.assertEqual((done["status"], done["files"]), ("GAP", {}))
        self.assertIn("引文与资料原文不一致", str(done["reasons"]))

    def test_only_the_columns_that_change_come_back(self):
        """改一处不必整张重抄：写照旧的栏沿用上一次的。上一次就错在那一栏的，照旧也过不了。"""
        wrong = self.changed("usage", lambda found: found["entries"].pop(2))
        fixed = {name: "照旧" for name in self.good["usage"]} | {"entries": self.good["usage"]["entries"]}
        Scribe.script["usage"] = [wrong, fixed]
        self.assertEqual(self.made()["files"]["usage"]["table"]["variables"][0]["id"], "opening")
        Scribe.script["usage"] = [wrong, dict.fromkeys(self.good["usage"], "照旧。")]
        done = self.adapt(run_id="a2")
        self.assertIn("条目 K3 没有交代这次怎么用", str(done["reasons"]))

    def test_twice_wrong_goes_to_a_person_and_writes_nothing(self):
        Scribe.script["usage"] = [self.changed("usage", lambda found: found["entries"].pop(2))]
        studio = self.studio()
        done = self.adapt(studio)
        self.assertEqual((done["status"], done["complete"], done["files"]), ("GAP", False, {}))
        self.assertIn("条目 K3 没有交代这次怎么用", str(done["reasons"]))
        asked = self.steps()
        self.assertEqual(asked.count("usage"), 2)
        self.assertEqual(self.adapt(studio), done)
        self.assertEqual(self.steps(), asked)

    def test_must_haves_are_not_cut_to_fit_a_default(self):
        """委托没有说做几项的，起草方收不到任何数目，必保写了几项就安排几项，不退回去叫它删。
        委托写明了执行上限的，告诉它只限执行，表照写全；排不下的列给人，文件照写，也不退回。"""
        def greedy(found):
            found["requirements"][2]["required"] = [{"direction": "structure", "operator": "Vary", "states": [{"dimension": "opening", "state": name}]} for name in ("top", "side", "front")]
        many = self.changed("usage", greedy)
        Scribe.script["usage"] = [many]
        done = self.made()
        text, = [text for name, text in Scribe.asked if name == "usage"]
        self.assertIn("委托没有限定做几项任务，执行几项由程序照表另排。", text)
        self.assertNotRegex(text, r"最多(派出|执行) \d+ 项|不能超过 \d+ 项")
        self.assertEqual(len(done["files"]["commission"]["required"]), 5)
        ran = self.go(done)
        self.assertEqual((ran["status"], len(ran["plan"]["rows"])), ("OK", 5), "五项都排上")
        self.commission["opportunities"], Scribe.asked = 3, []
        done = self.adapt(run_id="a2")
        text, = [text for name, text in Scribe.asked if name == "usage"]
        self.assertIn("委托写明这次最多执行 3 项任务。这只限执行几项。", text)
        self.assertEqual((done["status"], done["complete"], set(done["files"])), ("GAP", False, {"intake", "usage", "commission", "matrix", "inventory"}))
        self.assertEqual(len(done["files"]["commission"]["required"]), 5, "资格一项不少")
        self.assertEqual(self.go(done, "r2")["status"], "GAP")

    def test_a_softer_word_never_becomes_a_must(self):
        """偏好、参考和留给创作者定的，不能落成每份都要守、少了不行或必须交出的。退回时写明委托说的是哪一种。"""
        for force, told in (("prefer", "偏好"), ("reference", "只作参考"), ("open", "留给创作者定")):
            with self.subTest(force=force):
                Scribe.asked = []
                Scribe.script["requirements"] = [self.changed("requirements", lambda found: found["requirements"][2].update(force=force, each=False))]
                Scribe.script["usage"] = [self.good["usage"], self.changed("usage", lambda found: found["requirements"][2].update(fixed=False, open="照委托说的来"))]
                done = self.made(run_id=f"a-{force}")
                first, again = [text for name, text in Scribe.asked if name == "usage"]
                self.assertIn(f"R3（{told}）：", first)
                self.assertIn(f"委托说的是{told}，却写成了固定条件", again)
                self.assertNotIn("req-R3", [item["id"] for item in done["files"]["commission"]["fixed"]])

    def test_a_must_nobody_said_is_told(self):
        """强度没有说清、起草的一方当成必须的，不停掉整张，逐条写明是谁读出来的。委托说了必须的不提。"""
        for force, told in ((None, True), ("must", False)):
            Scribe.script["requirements"] = [self.changed("requirements", lambda found: [item.update(force="must", each=True) for item in found["requirements"]] and found["requirements"][2].update(force=force))]
            done = self.made(run_id=f"b-{force}")
            self.assertIn("req-R3", [item["id"] for item in done["files"]["commission"]["fixed"]])
            self.assertEqual(any("要求 R3" in line and "没有说清是不是必须" in line for line in done["notices"]), told)

    def test_who_is_what_reaches_the_drafter(self):
        """没有专业声明时，委托写成字段的东西各是什么身份、要求落在哪一处，照样送到起草的一方。"""
        self.commission["things"] = [{"id": "bag", "text": "双肩包", "role": "core"}, {"id": "cup", "text": "水杯", "role": "choice"}, {"id": "desk", "text": "照片里的木桌", "role": "reference"}]
        self.commission["asks"] = [{"id": "R1", "quote": "既要适合开会", "text": "要有适合开会的装法", "force": "must", "wanted": [{"relation": "reach", "effect": "seated", "count": 1}]}]
        self.adapt()
        text = next(text for name, text in Scribe.asked if name == "usage")
        for line in ("bag：双肩包（核心商品，已经定下", "cup：水杯（可以选用，不等于必须用）", "desk：照片里的木桌（只供参考，不等于要用", "R1（必须）：要有适合开会的装法", '"wanted": [{"relation": "reach", "effect": "seated"'):
            self.assertIn(line, text)

    def test_what_the_lead_must_settle_first_is_listed_with_a_trial_plan(self):
        """要解除一条前提，得主责先核。问题与 run 问的是同一个，答一次就能用。"""
        def relax(found):
            found["defaults"] = [{"id": "all_in", "text": "所有东西都装进包里", "source": "model", "directions": ["structure"], "states": []}]
            found["directions"][1]["operators"].append({"op": "Relax", "start": "都装进包里", "varies": [], "text": "不再默认都装进包里", "scope": "包内格局", "links": [], "fills": [], "opens": "all_in"})
        Scribe.script["usage"] = [self.changed("usage", relax)]
        done = self.adapt()
        self.assertEqual((done["status"], done["complete"], len(done["needs"])), ("NEEDS", False, 1))
        self.assertTrue(next(item for item in done["requirements"] if item["id"] == "R1")["tasks"], "没答之前也看得到试排")
        need, = done["needs"]
        self.assertEqual([item["question_id"] for item in self.go(done)["needs"]], [need["question_id"]])
        ran = self.go(done, judgments=[{"question_id": need["question_id"], "answer": "confirmed", "by": need["answer_by"], "basis": "委托没有这样要求"}])
        self.assertTrue(ran["complete"], ran)
        self.assertIn("Relax", [row["operator"] for row in ran["plan"]["rows"]])

    def leaning(self, spare: bool):
        """取用方向要交出两类作用。只挂在解除前提的操作上，或（spare）另有一个不靠前提的操作也能做。"""
        aims = [{"relation": "reach", "effect": name} for name in ("seated", "moving")]

        def change(found):
            found["defaults"] = [{"id": "one_order", "text": "所有场合用同一种取用先后", "source": "model", "directions": ["occasion"], "states": []}]
            way, = found["directions"][0]["operators"]
            relax = {**way, "op": "Relax", "opens": "one_order", "text": "不再默认各场合先后相同", "fills": aims}
            found["directions"][0]["operators"] = [relax, {**way, "fills": aims}] if spare else [relax]
            for item, aim in zip(found["requirements"], aims):
                item.update(required=[], wanted=[{**aim, "count": 1}])
        return self.changed("usage", change)

    def test_what_was_agreed_never_hangs_on_a_guess_alone(self):
        """约定作用和必保任务只有解除前提的操作能做：带原因退回一次。另有不靠前提的操作：主责怎样答都有任务去做。"""
        alone, spare = self.leaning(False), self.leaning(True)
        Scribe.script["usage"] = [alone, spare]
        done = self.adapt()
        again, = [text for name, text in Scribe.asked if name == "usage" and "上一次的回答没有通过核对" in text]
        for name in ("seated", "moving"):
            self.assertIn(f"约定作用 reach={name} 要另有一个不写 opens 的操作去做，否则主责不确认那条前提就没人做", again)
        self.assertEqual((done["status"], len(done["needs"])), ("NEEDS", 1), "解除前提的操作照样留着，照样要主责先核")
        need, = done["needs"]
        for number, answer in enumerate(("confirmed", "rejected", "unknown")):
            with self.subTest(answer):
                ran = self.go(done, f"r{number}", judgments=[{"question_id": need["question_id"], "answer": answer, "by": need["answer_by"], "basis": "看过委托"}])
                self.assertTrue(ran["complete"], ran)
                rows = [(row["direction"], row["operator"]) for row in ran["plan"]["rows"]]
                self.assertIn("occasion", [name for name, _ in rows])
                self.assertEqual(("occasion", "Relax") in rows, answer == "confirmed")
        Scribe.script["usage"] = [alone]
        self.assertEqual((self.adapt(run_id="a2")["status"], self.adapt(run_id="a2")["files"]), ("GAP", {}))

        def must(found):
            for item in found["requirements"][:2]:
                item.update(wanted=[], required=[{"direction": "occasion", "states": [{"dimension": "use", "state": "hike"}]}])
        Scribe.script["usage"], Scribe.asked = [copy.deepcopy(alone), copy.deepcopy(spare)], []
        for found in Scribe.script["usage"]:
            must(found)
        self.assertEqual(self.adapt(run_id="a3")["status"], "NEEDS")
        self.assertIn("必保任务 occasion 要另有一个不写 opens 的操作去做", str(Scribe.asked))

    def promised(self, held: bool):
        """四项约定作用，三个方向各担几项，另有一个解除前提的方向不对应任何要求。held 时三个方向都写成必保。"""
        def aim(relation, effect):
            return {"relation": relation, "effect": effect}

        def change(found):
            found["relations"].append({**found["relations"][1], "id": "weight", "label": "轻重", "dimensions": ["order", "cells"], "observe": "方案里写明的轻重位置",
                                       "effects": [{"id": "steady", "text": "背着走不晃"}]})
            found["delivery"][1]["relations"].append("weight")
            occasion, structure = found["directions"]
            found["defaults"] = [{"id": "all_in", "text": "所有东西都装进包里", "source": "model", "directions": ["outside"], "states": []}]
            weight = {**copy.deepcopy(structure), "id": "weight", "relation": "weight"}
            weight["operators"][0].update(varies=["order"], text="重排轻重的位置")
            outside = {**copy.deepcopy(structure), "id": "outside"}
            outside["operators"][0].update(op="Relax", varies=[], text="不再默认都装进包里", opens="all_in")
            found["directions"] += [weight, outside]
            for way, own in ((occasion, aim("reach", "seated")), (structure, aim("layout", "apart")), (weight, aim("weight", "steady"))):
                way["operators"][0]["fills"] = [own, aim("layout", "open_flat")]
            for item, want, way in zip(found["requirements"], (aim("reach", "seated"), aim("layout", "apart"), aim("weight", "steady"), aim("layout", "open_flat")), (occasion, structure, weight, None)):
                item.update(fixed=False, wanted=[{**want, "shared": False}], required=[{"direction": way["id"], "operator": "Vary"}] if held and way else [])
        return self.changed("usage", change)

    def answered(self, done, run_id, answer):
        """主责这样答之后排出的计划，和没有排到任务的约定作用。只规划，不派发。"""
        need, = done["needs"]
        ran = self.go(done, run_id, dispatch=False, judgments=[{"question_id": need["question_id"], "answer": answer, "by": need["answer_by"], "basis": "看过委托"}])
        self.assertEqual(ran["status"], "OK", ran)
        return ran, sorted(item["what"].partition("=")[2].rstrip("）") for item in ran["lacking"] if "没有排到专做它的任务" in item.get("why", ""))

    def test_what_was_agreed_is_never_crowded_out(self):
        """四样各要单独一份，四次机会正好放得下。主责一确认前提，约定作用却会被解除前提和开放发现挤掉：程序把能做的几项写成必保，不再退回请模型改。主责怎样答都有任务去做。"""
        Scribe.script["usage"] = [self.promised(False)]
        done = self.adapt()
        self.assertEqual((done["status"], self.steps().count("usage")), ("NEEDS", 1))
        self.assertIn("已在生效委托里把 occasion 的 Vary 2 项、structure 的 Vary、weight 的 Vary 写成必保，机会数不变", str(done["notices"]))
        self.assertNotIn("要靠接续补", str(done["notices"]))
        for number, answer in enumerate(("confirmed", "rejected", "unknown")):
            with self.subTest(answer):
                ran, left = self.answered(done, f"r{number}", answer)
                self.assertEqual((len(ran["plan"]["rows"]), left), (4, []))

    def test_whether_one_scheme_may_prove_two_uses_is_said_and_carried(self):
        """两类作用能不能由同一份兼证，写表的一方要说。没有说先退回问一次；再不说就按各要单独一份算，写进提醒。说了的原样进生效委托。"""
        def saying(*marks):
            made = {**self.promised(False), "exclusive": [{"relation": "layout", "why": "各放各的和全部摊平，一次只能是一种"}]}
            for item, mark in zip(made["requirements"], marks):
                item["wanted"] = [{name: value for name, value in {**item["wanted"][0], "shared": mark}.items() if value is not None}]
            return made
        silent = saying(True, None, True, False)
        Scribe.script["usage"] = [silent, saying(True, True, True, False)]
        done = self.adapt()
        again, = [text for name, text in Scribe.asked if name == "usage" and "上一次的回答没有通过核对" in text]
        self.assertIn("要求 R2 的约定作用 layout=apart 没有写 shared", again)
        self.assertNotIn("约定作用 reach=seated 没有写 shared", again)
        self.assertEqual([item.get("shared") for item in done["files"]["commission"]["wanted"]], [True, True, True, False])
        Scribe.script["usage"], Scribe.asked = [silent], []
        done = self.adapt(run_id="a2")
        self.assertIn("要求 R2 的约定作用 layout=apart 没有写 shared，只能按要单独占一份方案算", str(done["notices"]))
        self.assertEqual([item.get("shared") for item in done["files"]["commission"]["wanted"]], [True, None, True, False])

    def lumped(self, **changes):
        """两种场合的要求都只要成果里有。写在同一项关系上，一份只记得下一类；分成两项关系，各看各的。"""
        def change(found):
            for item, effect in zip(found["requirements"][:2], ("seated", "moving")):
                item.update(required=[], wanted=[{"relation": "reach", "effect": effect, "shared": True}])
            found["directions"][0]["operators"][0]["fills"] = [{"relation": "reach", "effect": effect} for effect in ("seated", "moving")]
            found.update(changes)
        return self.changed("usage", change)

    def test_kinds_one_scheme_can_both_reach_are_seen_apart(self):
        """同一项关系上约定两类又准许兼证：先问一次能不能同时做到。分成两项的照新的走；说明互相排除的不再问；一直不答的停下，不写文件：照它做，已经做到的也会被报成欠交。"""
        apart = self.lumped()
        seen, = [item for item in apart["relations"] if item["id"] == "reach"]
        apart["relations"] += [{**seen, "id": "moving", "label": "走动时取用", "effects": seen["effects"][1:]}]
        seen["effects"] = seen["effects"][:1]
        apart["requirements"][1]["wanted"][0]["relation"] = "moving"
        apart["directions"][0]["operators"][0]["fills"][1]["relation"] = "moving"
        apart["delivery"][0]["relations"].append("moving")
        Scribe.script["usage"] = [self.lumped(), apart]
        done = self.made()
        again, = [text for name, text in Scribe.asked if name == "usage" and "上一次的回答没有通过核对" in text]
        self.assertIn("关系 reach 上约定了 seated、moving 这 2 类作用。一份方案在一项关系上只记一类", again)
        self.assertEqual({item["relation"] for item in done["files"]["commission"]["wanted"]}, {"reach", "moving"})
        self.assertNotIn("只记一类", str(done["notices"]))
        Scribe.script["usage"], Scribe.asked = [self.lumped(exclusive=[{"relation": "reach", "why": "坐着和走动取法相反"}])], []
        done = self.made(run_id="a2")
        self.assertEqual(self.steps().count("usage"), 1)
        self.assertEqual(done["files"]["usage"]["table"]["exclusive"][0]["why"], "坐着和走动取法相反", "凭什么说互相排除，查得到")
        Scribe.script["usage"], Scribe.asked = [self.lumped()], []
        done = self.adapt(run_id="a3")
        self.assertEqual((done["status"], done["files"]), ("GAP", {}))
        self.assertIn("只记一类", str(done["reasons"]))
        self.assertIn("在委托里写明能不能由同一份做到", str(done["reasons"]))

    def test_more_kinds_than_schemes_can_carry_is_told_at_once(self):
        """说了互相排除，机会却不够各做一份：全部做完也交不齐，派发之前就说。"""
        self.commission["opportunities"] = 1
        Scribe.script["usage"] = [self.lumped(exclusive=[{"relation": "reach", "why": "取法相反"}])]
        self.assertIn("照这样至少要 2 份，这次计划最多做到 1 份，全部做完也交不齐", str(self.adapt()["notices"]))

    def test_what_does_not_count_as_different_is_carried_and_checked(self):
        """“只换某一样不算不同”写进 minor，原样进生效委托。写错关系，或把分得出作用的关系全写上的退回。"""
        def minor(*keys):
            def change(found):
                found["requirements"][2].update(fixed=False, minor=[item["id"] for item in found["relations"]] if keys == ("all",) else list(keys))
            return self.changed("usage", change)
        Scribe.script["usage"] = [minor("nowhere"), minor("layout")]
        done = self.made()
        self.assertIn("minor 写了关系 nowhere，relations 里没有", next(text for name, text in Scribe.asked if name == "usage" and "上一次的回答没有通过核对" in text))
        self.assertEqual((done["files"]["commission"]["prepared"]["requirements"][2]["minor"], done["requirements"][2]["counts_as_same"]), (["layout"], ["layout"]))
        Scribe.script["usage"], Scribe.asked = [minor("all")], []
        self.assertIn("没有办法再比出不同", str(self.adapt(run_id="a2")["reasons"]))
        Scribe.script["usage"] = [minor()]
        self.assertEqual(self.made(run_id="a3")["requirements"][2]["counts_as_same"], [], "没有说怎样才算，也是一种去向")

    def test_what_changes_between_schemes_is_carried_and_checked(self):
        """几份之间要变的写进 between，原样进生效委托，不变成某几类必交的作用。写错关系、分不出两类、没有操作能把它做成另一类的退回。"""
        def comparing(*keys, effects=None, fills=2):
            def change(found):
                found["requirements"][2].update(fixed=False, between=list(keys))
                for way in found["directions"]:
                    seen = next(item["effects"] for item in found["relations"] if item["id"] == way["relation"])
                    way["operators"][0]["fills"] = [{"relation": way["relation"], "effect": item["id"]} for item in seen[:fills]]
                if effects:
                    found["relations"][1]["effects"] = found["relations"][1]["effects"][:effects]
            return self.changed("usage", change)
        Scribe.script["usage"] = [comparing("nowhere"), comparing("reach", "layout")]
        done = self.made()
        again, = [text for name, text in Scribe.asked if name == "usage" and "上一次的回答没有通过核对" in text]
        self.assertIn("between 写了关系 nowhere，relations 里没有", again)
        commission = done["files"]["commission"]
        self.assertEqual((commission["prepared"]["requirements"][2]["between"], commission.get("wanted", [])), (["reach", "layout"], []))
        self.assertEqual(done["requirements"][2]["between"], ["reach", "layout"])
        ran = self.go(done)
        self.assertFalse(ran["fulfilled"], "没有判过，不说做到了")
        Scribe.script["usage"], Scribe.asked = [comparing("layout", effects=1)], []
        self.assertIn("分不出两类", str(self.adapt(run_id="a2")["reasons"]))
        # 成果出来没有变，要能再补一份不同的。只写明能做成一类，两份正好都是那一类时就没有路了。
        for n, fills in enumerate((0, 1)):
            Scribe.script["usage"] = [comparing("layout", fills=fills)]
            self.assertIn("成果没有变时，就没有路再补一份不同的", str(self.adapt(run_id=f"a{n + 3}")["reasons"]))

    def rivals(self, *ranks, broken=(), extra=()):
        """只剩一类约定作用没有人做，有两种合法补法，各自都做得到。ranks 依书写次序给出（名字，优先级）。broken 是做不成的那一种。"""
        def change(found):
            found["relations"].append({**found["relations"][1], "id": "weight", "label": "轻重", "observe": "方案里写明的轻重位置", "dimensions": ["order", "cells", "opening"],
                                       "effects": [{"id": "steady", "text": "背着走不晃"}]})
            found["delivery"][1]["relations"].append("weight")
            for name, rank in ranks:
                found["directions"].append({
                    "id": name, "label": name, "relation": "weight", "priority": rank, "serves": ["R3"], "explore": None, "operators": [
                        {"op": "Vary", "start": None, "varies": ["order"], "text": f"用 {name} 的办法稳住", "scope": name, "links": [], "fills": [{"relation": "weight", "effect": "steady"}]}]})
                if name in broken:
                    found["directions"][-1]["operators"][0]["varies"] = ["order", "cells", "opening"]
                    states = {item["id"]: [state["id"] for state in item["states"]] for item in found["variables"]}
                    found["conflicts"] = [*found.get("conflicts", []), *({"states": [{"dimension": "order", "state": a}, {"dimension": "cells", "state": b}], "reason": "放不下"}
                                                                         for a in states["order"] for b in states["cells"])]
            found["requirements"][2].update(fixed=False, wanted=[{"relation": "weight", "effect": "steady", "shared": True}])
        return self.changed("usage", change)

    def pinned(self, *ranks, **options):
        self.commission["opportunities"] = 3
        Scribe.script["usage"] = [self.rivals(*ranks, **options)]
        self.count = getattr(self, "count", 0) + 1
        done = self.made(run_id=f"p{self.count}")
        commission = done["files"]["commission"]
        held = [item["direction"] for item in commission["prepared"].get("pinned", [])]
        self.assertTrue(all(item in commission["required"] for item in commission["prepared"].get("pinned", [])))
        self.go(done, f"q{self.count}", dispatch=False)
        plan = self.sessions[-1].recorded(f"q{self.count}", "plan")["plan"]
        self.assertIn(held[0], [item["direction"] for item in plan["tasks"] if item["id"] in {row["task_id"] for row in plan["rows"]}], "真的排上了")
        return held

    def test_which_way_is_protected_follows_priority_not_the_order_written(self):
        """两种补法都行，优先级 3 和 9。换书写次序，都保 3 的那一种；换优先级才换；优先的那种做不成，就换另一种。"""
        self.grant["limits"]["calls"] = 200
        self.assertEqual(self.pinned(("near", 3), ("far", 9)), ["near"])
        self.assertEqual(self.pinned(("far", 9), ("near", 3)), ["near"])
        self.assertEqual(self.pinned(("near", 9), ("far", 3)), ["far"])
        self.assertEqual(self.pinned(("far", 3), ("near", 9)), ["far"])
        self.assertEqual(self.pinned(("near", 5), ("far", 5)), self.pinned(("far", 5), ("near", 5)))
        for separate in (None, True):
            # 可以分开交的委托，做不成的一项会先放下、照样出计划，不能因此当成补好了。
            self.commission["separate"] = separate
            for order in ((("near", 3), ("far", 9)), (("far", 9), ("near", 3))):
                self.assertEqual(self.pinned(*order, broken=("near",)), ["far"])

    def test_what_the_user_wrote_as_separate_is_never_loosened(self):
        """两条要求说的是同一类作用：都准许兼证才算准许。用户自己写明的约定没有准许，照旧要单独一份。"""
        made = table.settle
        asked = parse(Commission, self.commission)
        known = [Requirement(name, name, name) for name in ("R1", "R2")]

        def shared(own, *marks):
            fates = tuple(table.Fate(item.id, wanted=(Want("layout", "apart", shared=mark),)) for item, mark in zip(known, marks))
            return made(replace(asked, wanted=own), tuple(known), table.Table((), (), (), (), (), fates)).wanted[0].shared
        self.assertTrue(shared((), True, True))
        self.assertFalse(shared((), True, False))
        self.assertFalse(shared((), False, True))
        self.assertFalse(shared((Want("layout", "apart"),), True, True))

    def test_two_of_one_kind_need_two_tasks(self):
        """同一类作用约定要两个的，要两项任务。写成必保的那几项指向用不了的方向，不算有人做。"""
        Scribe.script["usage"] = [self.promised(True)]
        files = self.adapt()["files"]
        asked, broken = parse(Commission, files["commission"]), copy.deepcopy(files["matrix"])
        next(item for item in broken["relations"] if item["id"] == "reach")["dimensions"] = ["missing"]

        def held(matrix=files["matrix"], **changes):
            commission, matrix = replace(asked, **changes), parse(Matrix, matrix)
            _, _, (result, opened) = table._tried(commission, matrix)
            return [(item.direction, item.operator) for item in table._pinned(commission, matrix, result.plan, opened.plan)[0]]
        twice = [("weight", "Vary")] * 2
        self.assertEqual(held(required=(), wanted=(Want("weight", "steady", 2),)), twice)
        self.assertEqual(held(required=(RequiredTask("weight", "Vary"),) * 2, wanted=(Want("weight", "steady", 2),)), [])
        self.assertEqual(held(wanted=(Want("weight", "steady", 4),)), [], "加上另外两项必保放不下，不写")
        self.assertEqual(held(broken, separate=True, required=(RequiredTask("occasion", "Vary"),), wanted=(Want("weight", "steady", 2),)), twice)

    def single(self, *ways, chances=3, apart=False, **changes):
        """每个方向各只有一项排得出来的任务。ways 是（名字，优先级，能做的作用）。返回程序补成必保的是哪几项，和它们是不是真的各占一项。

        apart 把几类作用分在几项关系上，一份方案才可能同时做到几类。
        """
        texts = {"steady": "背着走不晃", "quick": "单手拿得到", "dry": "干湿不混", "quiet": "走动没有声响"}
        home = {effect: f"weight-{effect}" if apart else "weight" for effect in texts}

        def change(found):
            for name in dict.fromkeys(home.values()):
                found["relations"].append({**found["relations"][1], "id": name, "label": f"轻重{name[7:]}", "observe": f"方案里写明的轻重位置{name[7:]}", "dimensions": ["order", "use"],
                                           "effects": [{"id": effect, "text": text} for effect, text in texts.items() if home[effect] == name]})
                found["delivery"][1]["relations"].append(name)
            for name, rank, effects in ways:
                found["directions"].append({
                    "id": name, "label": name, "relation": home[effects[0]], "priority": rank, "serves": ["R3"], "explore": None, "operators": [
                        {"op": "Vary", "start": None, "varies": ["order", "use"], "text": f"用 {name} 的办法", "scope": name,
                         "links": sorted({home[effect] for effect in effects} - {home[effects[0]]}), "fills": [{"relation": home[effect], "effect": effect} for effect in effects]}]})
        Scribe.script["usage"] = [self.changed("usage", change)]
        self.count = getattr(self, "count", 0) + 1
        files = self.adapt(run_id=f"s{self.count}")["files"]
        # 先后和场合只留一种搭法，每个方向就只排得出一项。
        order, use = ([state["id"] for state in next(item for item in files["matrix"]["dimensions"] if item["id"] == name)["states"]] for name in ("order", "use"))
        files["matrix"]["conflicts"] = [{"states": [{"dimension": "order", "state": a}, {"dimension": "use", "state": b}], "reason": "放不下"}
                                        for a in order for b in use if (a, b) != (order[0], use[0])]
        commission, matrix = replace(parse(Commission, files["commission"]), required=(), opportunities=chances, **changes), parse(Matrix, files["matrix"])
        _, _, (result, opened) = table._tried(commission, matrix)
        held = table._pinned(commission, matrix, result.plan, opened.plan)[0]
        if held:
            plan = table._tried(replace(commission, required=held), matrix)[2][0].plan
            self.assertTrue(plan, "写成必保以后排得出来")
            self.assertEqual(sum(table.cie.met(matrix, held, [task for task in plan.tasks if task.id in {row.task_id for row in plan.rows}])), len(held), "各占一项，真的排上了")
        return sorted(item.direction for item in held)

    def test_the_protected_way_is_not_counted_twice(self):
        """同一类要两份，两个方向各只排得出一项：两项都保，不把优先的那项算两次。换登记次序结果一样。"""
        both = [("near", 3, ["steady"]), ("far", 9, ["steady"])]
        for ways in (both, both[::-1]):
            self.assertEqual(self.single(*ways, wanted=(Want("weight", "steady", 2),)), ["far", "near"])

    def test_a_way_that_blocks_the_rest_gives_place(self):
        """两次机会、四类作用。先挑优先的那项，剩下两类就要再占两项，放不下；换成另外两项各做两类才刚好。不因为头一种选法不成就都不保。"""
        ways = [("near", 3, ["steady", "quick"]), ("far", 9, ["steady", "dry"]), ("wide", 9, ["quick", "quiet"])]
        wanted = tuple(Want(f"weight-{effect}", effect, shared=True) for effect in ("steady", "quick", "dry", "quiet"))
        for order in (ways, ways[::-1]):
            self.assertEqual(self.single(*order, chances=2, apart=True, wanted=wanted), ["far", "wide"])
        self.assertEqual(self.single(*ways, chances=1, apart=True, wanted=wanted), [], "怎样都放不下的不写")
        # 四类都在同一项关系上，一份只记得下一类，两份抵不了四项，不写成已经保住。
        self.assertEqual(self.single(*ways, chances=2, wanted=tuple(replace(want, relation="weight") for want in wanted)), [])

    def doubled(self, alone, spare=1, extra=1, chances=2):
        """复核阻断①的原样：场合那一项同时冲着坐着够得到和干湿分开两类，另有一项只管干湿分开，还有一项额外探索。

        alone 写明两类各要不要独占。spare、extra 是后两项的优先级。返回补成必保的方向，和真正排上的几项冲着哪几类、提醒了什么。
        """
        def change(found):
            occasion, structure = found["directions"]
            other = {**copy.deepcopy(structure), "id": "extra", "priority": extra}
            other["operators"][0].update(text="换一种摆放的先后", scope="额外探索", fills=[])
            occasion["priority"], structure["priority"] = 1, spare
            occasion["operators"][0]["fills"], structure["operators"][0]["fills"] = [REACH, APART], [APART]
            found["directions"].append(other)
            for item, want, one in zip(found["requirements"], (REACH, APART), alone):
                item.update(required=[], wanted=[{**want, "shared": not one}])
            for item in found["requirements"][2:]:
                item.update(required=[], wanted=[], why="由创作者定")
        Scribe.script["usage"] = [self.changed("usage", change)]
        self.commission |= {"opportunities": chances, "discovery": 0}
        self.count = getattr(self, "count", 0) + 1
        done = self.adapt(run_id=f"d{self.count}")
        self.go(done, f"e{self.count}", dispatch=False)
        plan = self.sessions[-1].recorded(f"e{self.count}", "plan")["plan"]
        rows = {row["task_id"] for row in plan["rows"]}
        return ([item["direction"] for item in done["files"]["commission"]["prepared"].get("pinned", [])],
                sorted(len(item.get("fills") or []) for item in plan["tasks"] if item["id"] in rows), str(done["notices"]))

    def test_one_task_aimed_at_two_is_not_two_when_one_must_stand_alone(self):
        """两次机会，一项约定要独占、一项准许兼证。照优先级会排上双目标的一项和一项额外探索，做完注定少一份：要改成两项各做一类，额外探索让位。
        两类都准许兼证时，双目标的一项就够了，额外探索照留。只有一次机会就放不下，事先说清差一项。"""
        for alone in ((True, False), (False, True), (True, True)):
            with self.subTest(alone=alone):
                held, aims, told = self.doubled(alone, spare=9)
                self.assertTrue(held)
                self.assertEqual((len(aims), 0 in aims, "要靠接续补" in told), (2, False, False), "两次机会都冲着约定去，各抵一类")
        held, aims, told = self.doubled((False, False), spare=9)
        self.assertEqual((held, aims, "要靠接续补" in told), ([], [0, 2], False), "一份兼得下两类，额外探索不用让")
        held, aims, told = self.doubled((True, False), spare=1, extra=9)
        self.assertEqual((held, aims), ([], [1, 2]), "本来就排得上的不用补")
        held, aims, told = self.doubled((True, False), spare=9, extra=9, chances=1)
        self.assertIn("要独占一份的不能两边都算，还差 1 项", told)

    def test_too_few_chances_for_what_was_agreed_is_told_not_sent_back(self):
        """真的放不下的，再问也没有用：不退回，写明哪几项没有任务。"""
        self.commission["opportunities"] = 2
        Scribe.script["usage"] = [self.promised(False)]
        done = self.adapt()
        self.assertEqual(self.steps().count("usage"), 1)
        told = str(done["notices"])
        self.assertIn("主责确认要解除的前提以后，这次冲着它去的任务只有 0 项，还差 1 项，要靠接续补", told)
        for answer in ("confirmed", "rejected"):
            _, left = self.answered(done, f"r-{answer}", answer)
            self.assertTrue(left)
            for name in left:
                self.assertIn(f"={name}：", told, "派发前写明的，适配时就看得到")

    def test_what_no_operator_changes_is_left_to_the_creator(self):
        """只变关键的：列了、没有操作去变的变量不算错，对账里看得出留给创作者，原文照样附到。另一方核对时也知道这不算漏。"""
        Scribe.script["usage"] = [self.changed("usage", lambda found: found["directions"][1]["operators"][0].update(varies=["opening"]))]
        done = self.made()
        self.assertEqual(self.steps().count("usage"), 1, "一次就过")
        self.assertIn("是留给创作者定，原文会照样附给创作者，不算漏", next(text for name, text in Scribe.asked if name == "space"))
        self.assertEqual({item["direction"]: ([state["variable"] for state in item["states"]], item["left"]) for item in done["tasks"] if item["states"]},
                         {"occasion": (["order", "use"], []), "structure": (["opening"], ["cells"])})
        studio = self.studio()
        self.go(done, studio=studio)
        structure = next(text for name, text in self.texts() if "换一种开口和分格来组织物品" in text and "交给" not in text and "专业资料：" not in text)
        for number in (8, 10):
            self.assertIn(MATERIAL.splitlines()[number - 1], structure)
        self.assertIn("参考资料，没有指定状态（K2）：", structure)
        self.assertIn("上面没有指定的，由你按委托和专业判断决定", structure)

    def test_method_parameters_are_optional_and_reach_the_creator_word_for_word(self):
        """方法参数：没写不算缺，正文也没有这一句。写了的逐字送到。写了不支持的名字、没有取值的，带原因退回。"""
        def told(text):
            return [line for line in text.splitlines() if line.startswith(("视角：", "领域距离："))]

        def sent(done, run_id):
            studio = self.studio()
            self.go(done, run_id, studio)
            mine = {request["request_id"] for place in studio.harness.query(run_id)["positions"] for request in place["requests"]}
            return sum((told(text) for key, text in self.texts() if key in mine and "换一种开口和分格来组织物品" in text), [])
        self.assertEqual(sent(self.made(), "r1"), [])
        self.assertIn('"viewpoint" 视角', next(text for name, text in Scribe.asked if name == "usage"))
        value = "站在旁边等他的人看：东西一件件拿出来时乱不乱"

        def given(parameters):
            return self.changed("usage", lambda found: found["directions"][1]["operators"][0].update(parameters=parameters))
        Scribe.script["usage"], Scribe.asked = [given({"viewpoint": [value]})], []
        done = self.made(run_id="a2")
        self.assertEqual(self.steps().count("usage"), 1)
        lines = sent(done, "r2")
        self.assertTrue(lines)
        self.assertEqual(set(lines), {f"视角：{value}"})
        for number, (wrong, reason) in enumerate((({"mood": ["安静"]}, "方法参数 mood 本版不支持，只能用 viewpoint、"), ({"viewpoint": [" "]}, "parameters.viewpoint[0] 应为非空文本"), ({"viewpoint": []}, "方法参数 viewpoint 没有写取值"))):
            with self.subTest(reason):
                Scribe.script["usage"], Scribe.asked = [given(wrong), given({"viewpoint": [value]})], []
                self.assertNotIn("isolated", str(self.made(run_id=f"b{number}")["files"]["matrix"]))
                self.assertIn(reason, next(text for name, text in Scribe.asked if name == "usage" and "上一次的回答没有通过核对" in text))

    def test_five_ways_a_part_of_the_material_can_reach_the_creator(self):
        """看执行端实收的全文：指定了的写要变成什么，留给专家的标参考，没启用的不出现，受限的连限制和前置条件一起，有冲突的写明不能同时成立。"""
        def change(found):
            found["directions"][1]["operators"][0].update(varies=["opening"])
            found["conflicts"] = [{"states": [{"dimension": "opening", "state": name}, {"dimension": "cells", "state": "wet_dry"}], "reason": "湿格会漏到下面"} for name in ("top", "side", "front")]
        Scribe.script["usage"] = [self.changed("usage", change)]
        self.go(self.made())
        mine = [text for _, text in self.texts() if "本次任务：换一种开口和分格来组织物品" in text]
        self.assertTrue(mine)
        lines = MATERIAL.splitlines()
        for text in mine:
            self.assertRegex(text, "要变成：开口——")
            self.assertIn(f"参考资料，没有指定状态（K2）：{lines[7]}", text)
            self.assertIn("这次只在这个范围里可用：只在用到可拆内袋时起作用", text)
            self.assertIn("不能同时成立，湿格会漏到下面", text)
            for absent in (lines[10], "单手半分钟内能取到最常用的一件", lines[8]):
                self.assertNotIn(absent, text, "没启用的，和别的方向才用的")

    def test_a_state_that_needs_another_is_never_lost_quietly(self):
        """变到的状态要先有另一个的，那一个没有写进同一个操作、也没有定下：带原因退回，不悄悄少一个状态。"""
        def only(settled=None):
            def change(found):
                found["directions"][1]["operators"][0].update(varies=["cells"])
                if settled:
                    found["variables"][0].update(settled=settled)
            return change
        self.assertIn("搜索方向 structure 的 Vary 变化 cells，其中 pouch 要先有 opening=front，opening 却没有写进这个操作的 varies", self.once(only()))
        self.setUp()
        self.assertIn("本次却定成了 top，这个状态做不成", self.once(only("top")))
        Scribe.script["usage"], Scribe.asked = [self.changed("usage", only("front"))], []
        done = self.made(run_id="a2")
        self.assertEqual(self.steps().count("usage"), 1, "已经定下的就行")
        self.assertEqual(done["files"]["matrix"]["settled"], [{"dimension": "opening", "state": "front"}])

    def test_one_task_answers_a_requirement_and_its_closer_version(self):
        """两条要求点名同一件事，一条只是说得更具体：派更具体的那一项，两条都算它的，不多占机会。

        同一条要求自己列出的两项、用户亲手写的必保，说几项就是几项。
        """
        def names(use, **more):
            return {"direction": "occasion", "operator": "Vary", "states": [{"dimension": name, "state": state} for name, state in {"use": use, **more}.items()]}

        def rows(first, second):
            def change(found):
                found["requirements"][0]["required"], found["requirements"][1]["required"] = first, second
            return self.changed("usage", change)
        meeting, closer, hike = names("meeting"), names("meeting", order="outer"), names("hike")
        self.commission.update(opportunities=2, discovery=0)
        for number, (first, second) in enumerate((([meeting], [hike, closer]), ([hike, closer], [meeting]))):
            with self.subTest(first=first):
                Scribe.script["usage"] = [rows(first, second)]
                done = self.adapt(run_id=f"a{number}")
                self.assertEqual((done["status"], done["complete"]), ("OK", True), done)
                self.assertEqual([item["states"] for item in done["files"]["commission"]["required"]], [hike["states"], closer["states"]])
                lines = {line["id"]: line for line in done["requirements"]}
                broad, = lines["R1" if first == [meeting] else "R2"]["tasks"]
                self.assertIn(broad, lines["R2" if first == [meeting] else "R1"]["tasks"], "更具体的那一项同时答了两条要求")
        self.commission.update(opportunities=3)
        Scribe.script["usage"] = [rows([meeting, closer], [hike])]
        self.assertEqual(len(self.made(run_id="b1")["files"]["commission"]["required"]), 3, "同一条要求列了两项，就是要两项")
        outer = {"direction": "occasion", "operator": None, "states": [{"dimension": "order", "state": "outer"}]}
        Scribe.script["usage"] = [rows([meeting, outer], [closer])]
        self.assertEqual(len(self.made(run_id="b3")["files"]["commission"]["required"]), 2, "一条要求的两项不能都算在别人的同一项上")
        self.commission["required"] = [meeting]
        Scribe.script["usage"] = [rows([closer], [hike])]
        self.assertEqual(len(self.made(run_id="b2")["files"]["commission"]["required"]), 3, "用户写明的必保原样留着")

    def test_what_a_must_have_names_is_written_in_full(self):
        """必保任务点名了的变量，要由同一个操作一起变。"""
        def change(found):
            found["directions"][0]["operators"][0].update(varies=["order"])
        self.assertIn("必保任务 occasion 的 Vary 点名的 use 没有写进同一个操作的 varies", self.once(change))

    def test_a_premise_says_which_states_keep_it(self):
        """要解除的前提没有写明哪些状态仍在保留它：带原因退回一次。写明了，解除它的任务就不取。"""
        def premise(states):
            def change(found):
                found["defaults"] = [{"id": "one_open", "text": "只能从顶部打开", "source": "model", "directions": ["structure"], **states}]
                way, = found["directions"][1]["operators"]
                found["directions"][1]["operators"].append({**way, "op": "Relax", "opens": "one_open", "text": "不再默认从顶部打开"})
            return self.changed("usage", change)
        top = {"dimension": "opening", "state": "top"}
        every = [{"dimension": "opening", "state": name} for name in ("top", "side", "front")]
        for number, (states, told) in enumerate((
                ({}, "没有写明取哪些状态就等于还在保留它"), ({"states": [{**top, "state": "back"}]}, "变量里没有这个状态"), ({"states": every}, "没有状态可取，做不成"))):
            Scribe.script["usage"], Scribe.asked = [premise(states), premise({"states": [top]})], []
            done = self.adapt(run_id=f"a{number}")
            again, = [text for name, text in Scribe.asked if name == "usage" and "上一次的回答没有通过核对" in text]
            self.assertIn(told, again)
        need, = done["needs"]
        ran = self.go(done, judgments=[{"question_id": need["question_id"], "answer": "confirmed", "by": need["answer_by"], "basis": "委托没有这样要求"}])
        row, = [row for row in ran["plan"]["rows"] if row["operator"] == "Relax"]
        self.assertNotIn(top, row["states"])
        Scribe.script["usage"] = [premise({"states": []})]
        self.assertEqual(self.adapt(run_id="a9")["status"], "NEEDS", "看过、确实没有的，写空就行")

    def test_a_stopped_entry_cannot_be_used(self):
        """只在这一次停用：用到它的要改，资料和别的委托不受影响。"""
        stop = [{"change": "stop", "item": "K2", "by": "用户", "basis": "这次不换分格"}]
        done = self.adapt(adjust=stop)
        self.assertEqual(done["status"], "GAP")
        self.assertIn("变量 cells 依据的条目 K2 这次已停用，不能引用", str(done["reasons"]))

        def without(found):
            found["entries"] = [item for item in found["entries"] if item["id"] != "K2"]
            found["variables"][1].update(basis=["K4"])
        Scribe.script["usage"] = [self.changed("usage", without)]
        done = self.made(run_id="a2", adjust=stop)
        self.assertEqual(done["files"]["matrix"]["material"]["adjustments"][0]["item"], "K2")
        self.assertNotIn(MATERIAL.splitlines()[7], json.dumps(done["files"]["matrix"], ensure_ascii=False))
        Scribe.script["usage"] = [self.good["usage"]]
        other = self.made(run_id="a3")
        self.assertEqual(other["files"]["matrix"]["material"]["ref"], done["files"]["matrix"]["material"]["ref"])


class SpaceTest(PackingCase):
    """没有参与起草的一方只查可能性、条件和关系有没有被压缩。"""

    doubts = [
        {"kind": "possibility", "entry": "K3", "quote": "或按一天里用到的时间排", "table": "没有写", "text": "少了按时间排"},
        {"kind": "condition", "entry": "K4", "quote": "可拆内袋只能配整片前翻", "table": "没有写", "text": "没有带上前翻这个条件"},
        {"kind": "relation", "entry": "K6", "quote": "单手半分钟内能取到最常用的一件", "table": "写成了只看取不取得到", "text": "单手和时间两个条件被去掉"}]

    def test_doubts_go_back_once_and_what_remains_goes_to_the_lead(self):
        def narrow(found):
            found["variables"][2]["states"].pop()
            found["conditions"] = []
        better = {**dict.fromkeys(self.good["usage"], "照旧"), **{name: self.good["usage"][name] for name in ("variables", "conditions")}, "answers": [
            {"doubt": "D1", "changed": True, "why": "补了按时间排"}, {"doubt": "D2", "changed": True, "why": "写进了条件"}, {"doubt": "D3", "changed": False, "why": "只作判断标准"}]}
        Scribe.script |= {"usage": [self.changed("usage", narrow), better], "space": [{"doubts": self.doubts}], "again": [{"left": [{"doubt": "D3", "why": "判断标准也要写全"}]}]}
        done = self.made()
        self.assertEqual(self.steps()[-3:], ["space", "usage", "again"])
        self.assertEqual(done["files"]["usage"]["table"]["conditions"][0]["needs"]["state"], "front")
        told = [line for line in done["notices"] if line.startswith("主责请定")]
        self.assertEqual(len(told), 1)
        self.assertIn("单手半分钟内能取到最常用的一件", told[0])
        self.assertEqual([item["table"] for item in done["files"]["usage"]["doubts"]], [item["table"] for item in self.doubts])
        self.assertTrue(done["complete"], "列给主责，不自动加状态，也不拦")

    def test_a_failed_repair_keeps_the_table_that_passed(self):
        Scribe.script |= {"usage": [self.good["usage"], {name: "" for name in (*self.good["usage"], "answers")}], "space": [{"doubts": self.doubts[:1]}]}
        done = self.made()
        self.assertEqual(done["files"]["usage"]["table"]["variables"], json.loads(json.dumps(self.made()["files"]["usage"]["table"]["variables"])))
        self.assertIn("没有通过核对，没有改", str(done["notices"]))

    def test_doubts_with_made_up_quotes_are_not_used(self):
        Scribe.script["space"] = [{"doubts": [{**self.doubts[0], "quote": "资料里没有的话"}]}]
        done = self.made()
        self.assertEqual((self.steps().count("space"), done["files"]["usage"]["doubts"]), (2, []))
        self.assertIn("没有采用", str(done["notices"]))

    clash = {"kind": "clash", "entry": "K1", "quote": "", "table": "整套都要看见；最下面一层不用出现", "text": "照着拍必有一条做不到"}

    def test_a_picture_that_cannot_be_taken_never_leaves(self):
        """同一张画面自相矛盾，换了说法、程序认不出的，由没有参与起草的一方指出。改了就照常走；没有消解的不写文件，派不出去。"""
        doubt = {**self.clash, "quote": self.good["inventory"]["entries"][0]["name"] if isinstance(self.good["inventory"]["entries"], list) else "双肩包"}
        better = {**dict.fromkeys(self.good["usage"], "照旧"), "answers": [{"doubt": "D1", "changed": True, "why": "去掉了后一句"}]}
        Scribe.script |= {"usage": [self.good["usage"], better], "space": [{"doubts": [doubt]}]}
        self.assertTrue(self.made()["files"]["matrix"])
        Scribe.script |= {"usage": [self.good["usage"], better], "again": [{"left": [{"doubt": "D1", "why": "两句都还在"}]}]}
        done = self.adapt(run_id="a2")
        self.assertEqual((done["status"], done["files"]), ("GAP", {}))
        self.assertIn("要求互相矛盾，还没有消解", done["reasons"][0])
        self.assertIn("最下面一层不用出现", done["reasons"][1])

    def test_a_task_told_to_become_its_opposite_never_leaves(self):
        """任务正文说定了一种场合，程序却会从几种场合里任取一个配给它。起草和核对的都被告知这一点；指出来没有消解的不写文件，改掉的照常走。"""
        usage = copy.deepcopy(self.good["usage"])
        way = usage["directions"][0]["operators"][0]
        way["text"], plain = "只为开会找一种取用的先后", way["text"]
        doubt = {**self.clash, "quote": "可从顶部、侧面或整片前翻", "table": f"{way['text']}；use 里却有徒步", "text": "可能配上正相反的场合"}
        self.assertIn(doubt["quote"], MATERIAL)
        replied = [{"doubt": "D1", "changed": True, "why": "正文不再说定是哪一个场合"}]
        kept = dict.fromkeys(usage, "照旧")
        Scribe.script |= {"usage": [usage, {**kept, "directions": self.good["usage"]["directions"], "answers": replied}], "space": [{"doubts": [doubt]}]}
        done = self.made()
        self.assertEqual(done["files"]["matrix"]["search_directions"][0]["operators"][0]["text"], plain)
        asked = dict(Scribe.asked)
        self.assertIn("text 已经说定取哪个状态的，那个变量不写进 varies", asked["usage"])
        self.assertIn("directions 里也逐个操作看", asked["space"])
        Scribe.script |= {"usage": [usage, {**kept, "answers": replied}], "again": [{"left": [{"doubt": "D1", "why": "还是会配上徒步"}]}]}
        done = self.adapt(run_id="a2")
        self.assertEqual((done["status"], done["files"]), ("GAP", {}))
        self.assertIn("同一项任务的要求互相矛盾，还没有消解", done["reasons"][0])


class InterruptedTest(PackingCase):
    def test_nothing_is_sent_without_leave(self):
        done = self.adapt(grant={**self.grant, "uses": ["ideation"]})
        self.assertEqual((done["status"], Scribe.asked, self.executor.ledger()), ("DENIED", [], {}))

    def test_repeating_takes_back_what_is_there(self):
        first = self.made()
        self.assertEqual(self.made(), first)
        self.assertEqual(len(self.executor.ledger()), 4)
        self.assertEqual(self.adapt(commission={**self.commission, "text": "换一份"})["status"], "CONFLICT")

    def test_a_list_given_by_the_owner_is_used_as_it_is(self):
        given = self.made()["files"]["inventory"]
        self.setUp()
        self.assertEqual(self.made(inventory=given)["files"]["inventory"], given)
        self.assertNotIn("inventory", self.steps())

    def test_only_who_drafts_is_told_of_pictures(self):
        """没有附图的那几步，正文不说随附了图。"""
        from harness.controlled import draw
        import hashlib
        data = draw("包")
        (self.home / "包.png").write_bytes(data)
        self.paths = {"包": self.home / "包.png"}
        self.made(commission={**self.commission, "images": [
            {"source": "包", "version": "1", "role": "product", "media_type": "image/png", "ref": hashlib.sha256(data).hexdigest()}]})
        for step, text in Scribe.asked:
            self.assertEqual("随附第 1 张图" in text, step == "usage", step)

    def test_who_drafts_is_told_that_every_listed_view_is_drawn(self):
        """关系里列的视图每份都必画。真实模型写过“看不清时再补”的局部图，结果每份多占一张额度。"""
        self.made()
        text = next(text for step, text in Scribe.asked if step == "usage")
        self.assertIn("写进关系 views 的，每份方案都一定会画", text)

    def test_the_same_material_is_listed_once(self):
        self.made()
        self.made(run_id="a2", commission={**self.commission, "id": "another"})
        self.assertEqual(self.steps().count("inventory"), 1)

    def test_a_lost_answer_is_looked_up_not_sent_again(self):
        """回执丢了：先对账取回。执行失败的停在那里，再执行一次才接着问。"""
        mark = "你是这份委托的专业主责"
        studio = self.studio({mark: "lost"})
        first = self.adapt(studio)
        done = first if first["complete"] else self.adapt(studio)
        self.assertTrue(done["complete"], done)
        self.assertEqual(sum(mark in text for _, text in self.texts()), 1 + sum("你没有参与起草" in text and mark in text for _, text in self.texts()))
        studio = self.studio({mark: "fail"})
        failed = self.adapt(studio, run_id="a2")
        self.assertEqual((failed["status"], failed["complete"], failed["files"]), ("OK", False, {}))
        self.assertIn("再执行一次", failed["next"][0])
        before = len(self.executor.ledger())
        self.assertTrue(self.adapt(studio, run_id="a2")["complete"])
        self.assertEqual(len(self.executor.ledger()), before + 2, "只补没有做成的那一步和它后面的一步")

    def test_what_cannot_be_settled_is_left_to_the_user(self):
        mark = "你是这份委托的专业主责"
        self.grant["reconcile_s"] = 0
        studio = self.studio({mark: "blind"})
        done = self.adapt(studio)
        while "请用户决定" not in str(done) and "由用户决定" not in str(done):
            done = self.adapt(studio)
        key = next(row["requests"][-1]["request_id"] for row in self.sessions[-1].query("a1")["positions"] if row["position"] == "usage/a1")
        said = studio.resume("a1", key, {"choice": "reexecute", "by": "local-user", "basis": "接受"})
        self.assertEqual(said["status"], "OK", said)
        self.assertTrue(self.adapt(studio)["complete"])

    def test_an_effective_commission_is_not_adapted_again(self):
        done = self.made()
        again = self.adapt(run_id="a2", commission=done["files"]["commission"])
        self.assertEqual(again["status"], "INVALID_INPUT")
        self.assertIn("生效委托", again["reasons"][0])


class RevisedMaterialTest(PackingCase):
    def test_what_changed_and_what_leans_on_it_is_listed(self):
        """乙变了，正文提到乙的甲也列出来。旧运行仍用原来的快照接续。"""
        self.material["text"] = MATERIAL.replace("K6 取用检验：单手", "K6 取用检验：按 K3 排好后，单手")
        first = self.made()
        ran = self.go(first)
        newer = {**self.material, "version": "2", "text": self.material["text"].replace("重的贴背", "重的贴背且居中")}
        done = self.made(run_id="a2", material=newer, before=first["files"]["usage"])
        self.assertEqual({item["id"] for item in done["changes"]["entries"]}, {"K3", "K6"})
        self.assertEqual(done["changes"]["recheck"], ["occasion"])
        self.assertNotEqual(done["files"]["matrix"]["revision"], first["files"]["matrix"]["revision"])
        again = self.studio().query("r1")
        self.assertEqual((again["plan"], again["complete"]), (ran["plan"], True))
        self.assertEqual(self.sessions[-1].recorded("r1", "input")["matrix"]["material"]["version"], "1")


class StylistTest(PackingCase):
    """有专属规范的专家：规范由程序照抄，全身图必有，场景类条目照样展开。"""

    expert = "搭配专家"

    def test_the_norm_is_copied_by_the_program(self):
        from studio import experts
        norm = experts.NORMS[self.expert]

        def pictured(found):
            found["views"] = [{"id": "full", "label": "全身", "text": norm.view.text}]
            for item in found["relations"]:
                item.update(confirmed_by="preview", views=["full"])
        Scribe.script["usage"] = [self.changed("usage", pictured)]
        done = self.made()["files"]["matrix"]
        self.assertEqual((done["expert"], tuple(done["display"]["text"]), done["display"]["full"]), (self.expert, norm.text, "full"))
        for step in ("usage", "space"):
            text = next(text for name, text in Scribe.asked if name == step)
            self.assertIn("不能因为它就把条目写成不适用", text)
        self.assertNotIn(norm.text[0], next(text for name, text in Scribe.asked if name == "requirements"))

    def test_a_commission_for_words_only_gets_no_pictures(self):
        """委托只要文字：不因为规范替用户加图，写明这次不出图，直接能跑完。"""
        done = self.made()
        self.assertEqual((done["files"]["matrix"].get("views", []), done["files"]["matrix"]["expert"]), ([], self.expert))
        self.assertIn("按只出文字处理", str(done["notices"]))
        ran = self.go(done)
        self.assertTrue(ran["complete"], ran)
        self.assertEqual({item["use"] for item in self.sessions[-1].query("r1")["positions"]}, {"ideation"})
        self.assertFalse([text for _, text in self.texts() if "展示规范，选稿图必须" in text])


if __name__ == "__main__":
    unittest.main()
