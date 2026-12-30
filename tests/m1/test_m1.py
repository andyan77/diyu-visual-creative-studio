"""M1 验收程序自己验不验得住：缺一件、换一版、少一组、反例跑断、没有真的改坏，都不能判通过。

用当场编的小份原件和事实，不碰私有原件，不跑模型。每次只改一处，改回来要能恢复。
"""

import copy
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))
import m1  # noqa: E402

SPEC = m1.read(m1.CASES / "acceptance.json")
sha = lambda text: hashlib.sha256(text.encode()).hexdigest()


class Evidence(unittest.TestCase):
    """一份齐的小证据：甲有真实原返，乙写成字段，丙要拿甲作上一版。"""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.home = Path(self.folder.name)
        (self.home / "data" / "originals").mkdir(parents=True)
        index = []
        for name, path, real in (("甲", "A", True), ("乙", "B", False), ("丙", "D", True)):
            self.put(f"{name}.json", json.dumps({"text": f"{name}的原话", "facts": [{"id": "x", "text": "高 30 厘米"}]}))
            files = {part: f"{name}.{part}" for part in m1.PARTS if part != "commission"}
            for file in files.values():
                self.put(file, f"{file} 的内容")
            index.append({"name": name, "path": path, "commission": f"{name}.json", **files, **({"real": {"home": "data", "run": name}} if real else {}), **({"before": "甲"} if name == "丙" else {})})
        self.put("cases.json", json.dumps({"cases": index}))
        with sqlite3.connect(self.home / "data" / "harness.sqlite3") as ledger:
            ledger.execute("CREATE TABLE requests (run_id, position, sent_ref, raw_ref, visibility, metered)")
        for name in ("甲", "丙"):
            for n in (1, 2):
                self.ask(name, f"requirements-{n}/a1", f"{name}的提问", f"{name}第 {n} 次的回答")
        self.spec = {"seal": "", "duties": [
            {"id": "P1", "by": "真实原返回放", "plain": True, "path": "A", "cases": ["甲"]}, {"id": "P2", "by": "结构化输入", "plain": True, "path": "B", "cases": ["乙"]},
            {"id": "P3", "by": "真实原返回放", "plain": True, "path": "D", "cases": ["丙"]}]}
        self.seal()

    def put(self, name, text):
        (self.home / name).write_text(text, encoding="utf-8")

    def seal(self):
        self.spec["seal"] = m1.seal(self.home)

    def ask(self, run, place, sent, answer, visibility="confirmed"):
        for text in filter(None, (sent, answer)):
            self.put(f"data/originals/{sha(text)}", text)
        with sqlite3.connect(self.home / "data" / "harness.sqlite3") as ledger:
            ledger.execute("INSERT INTO requests VALUES (?, ?, ?, ?, ?, ?)", (run, place, sha(sent), answer and sha(answer), visibility, json.dumps({"total_tokens": 100}) if answer else None))

    def lost(self):
        return [(item["case"], item["part"]) for item in m1.stock(self.home, self.spec)["lost"]]

    def test_the_whole_is_whole(self):
        found = m1.stock(self.home, self.spec)
        self.assertEqual((found["lost"], [case["name"] for case in found["cases"]]), ([], ["甲", "乙", "丙"]))
        self.assertNotIn(None, found["files"].values())

    def test_any_file_gone_or_changed_is_missed_and_comes_back(self):
        files = [path for path in self.home.rglob("*") if path.is_file()]
        self.assertGreater(len(files), 20)
        for path in files:
            kept = path.read_bytes()
            for change in (path.unlink, lambda: path.write_bytes(kept + b" ")):
                if path.suffix == ".sqlite3" and change != path.unlink:
                    continue  # 账本逐行核，另有用例
                with self.subTest(path=path.name):
                    change()
                    self.assertTrue(self.lost(), "少一件或换一版，都要看得出来")
                    path.write_bytes(kept)
            self.assertEqual(self.lost(), [], "放回来就恢复")

    def test_a_case_or_a_whole_group_left_out_is_missed(self):
        """登记里删掉整组，不能只从剩下的算齐。连封存一起重做也一样。"""
        index = m1.read(self.home / "cases.json")
        for gone in ("甲", "乙", "丙"):
            self.put("cases.json", json.dumps({"cases": [case for case in index["cases"] if case["name"] != gone]}))
            self.seal()
            with self.subTest(gone=gone):
                self.assertIn((gone, "整案"), self.lost())

    def test_what_leans_on_a_missing_former_version_is_missed_too(self):
        (self.home / "甲.expected").unlink()
        self.assertIn(("丙", "上一版"), self.lost())

    def test_an_evidence_kind_cannot_be_swapped(self):
        """该有真实原返的换成结构化输入，路径换掉，都不算。"""
        for change in ({"real": None}, {"path": "C"}):
            index = m1.read(self.home / "cases.json")
            kept = json.dumps(index)
            index["cases"][0] |= change
            self.put("cases.json", json.dumps(index))
            self.seal()
            with self.subTest(change=str(change)):
                self.assertIn(("甲", "整案"), self.lost())
            self.put("cases.json", kept)

    def test_a_prefilled_rule_cannot_pass_as_plain(self):
        self.put("甲.json", json.dumps({"text": "话", "facts": [{"id": "p", "text": "穿什么都由你们决定"}]}))
        self.seal()
        self.assertEqual(self.lost()[0], ("甲", "委托"))

    def test_not_asked_yet_is_told_apart_from_lost(self):
        with sqlite3.connect(self.home / "data" / "harness.sqlite3") as ledger:
            ledger.execute("DELETE FROM requests WHERE run_id = '丙'")
        self.assertIn(("丙", "真实原返 requirements-1/a1"), self.lost(), "封存过的不见了，是丢了")
        self.seal()
        found = m1.stock(self.home, self.spec)["lost"]
        self.assertEqual([(item["case"], item["part"], item["pending"]) for item in found], [("丙", "真实原返", True)])

    def test_an_answer_that_never_came_is_not_hidden(self):
        """问过、没有收到的那一次，要照计实发，也要报缺，不能只数收到的。"""
        self.ask("甲", "requirements-2/a2", "甲的提问", None, "unknown")
        self.seal()
        found = m1.stock(self.home, self.spec)
        self.assertIn(("甲", "原返 requirements-2/a2"), [(item["case"], item["part"]) for item in found["lost"]])

    def test_the_same_words_sent_twice_count_twice(self):
        spent = m1.stock(self.home, self.spec)["spent"]["甲"]
        one = len("甲的提问")
        self.assertEqual((spent["times"], spent["characters"], spent["distinct"], spent["received"], spent["tokens"]), (2, one * 2, one, 2, 200))
        self.ask("甲", "requirements-2/a2", "甲的提问", "补答", "confirmed")
        self.seal()
        spent = m1.stock(self.home, self.spec)["spent"]["甲"]
        self.assertEqual((spent["times"], spent["characters"], spent["distinct"]), (3, one * 3, one))

    def write(self, line, *values):
        with sqlite3.connect(self.home / "data" / "harness.sqlite3") as ledger:
            ledger.execute(line, values)

    def test_the_ledger_itself_is_evidence(self):
        """实收和计量只写在账本里。撤掉以后原件一件没少，也要报缺，结果也要失效，改回来就恢复。"""
        whole = m1.stock(self.home, self.spec)["files"]
        for column, gone, back, part in (("visibility", "unknown", "confirmed", "实收 requirements-1/a1"), ("metered", None, '{"total_tokens": 100}', "计量 requirements-1/a1"), ("metered", '{"total_tok', '{"total_tokens": 100}', "计量 requirements-1/a1")):
            change = f"UPDATE requests SET {column} = ? WHERE run_id = '甲' AND position = 'requirements-1/a1'"
            with self.subTest(column=column, gone=gone):
                self.write(change, gone)
                self.assertIn(("甲", part), self.lost())
                now = m1.stock(self.home, self.spec)
                self.assertEqual({name for name in whole if whole[name] != now["files"].get(name)}, {"私有/甲/实收与计量"})
                self.assertIsNone(None if column == "visibility" else now["spent"]["甲"]["tokens"], "说不出的不沿用旧数")
                self.write(change, back)
                self.assertEqual((self.lost(), m1.stock(self.home, self.spec)["files"]), ([], whole))

    def test_a_file_cut_short_is_missed_not_a_crash(self):
        for name in ("cases.json", "封存.json", "甲.json"):
            if not (self.home / name).exists():
                name = m1.SEAL
            kept = (self.home / name).read_bytes()
            (self.home / name).write_bytes(kept[:-9])
            with self.subTest(name=name):
                self.assertTrue(self.lost())
            (self.home / name).write_bytes(kept)
        sent = self.home / "data" / "originals" / sha("甲的提问")
        sent.write_bytes("甲的提问".encode()[:-1])  # 断在半个字上
        self.assertTrue(self.lost())
        sent.write_text("甲的提问", encoding="utf-8")
        self.assertEqual(self.lost(), [])

    def test_a_review_counts_only_for_the_judge_it_read(self):
        """独立复验审的是哪一版判据就只替哪一版作证。没有登记、读不出来、引的话不在原件里，都不算。"""
        home = self.home / "证据"
        home.mkdir()
        self.assertEqual(m1.reviewed(home)["state"], "lack")
        folder = self.home / "board" / "evidence"
        folder.mkdir(parents=True)
        self.put("审查.md", "结论是没有通过")
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=m1.ROOT, capture_output=True, text=True).stdout.strip()
        record = f'[[record]]\nkind = "{m1.REVIEW}"\ntitle = "复验"\npath = "{self.home}/审查.md"\ncommit = "%s"\nquote = "%s"\nresult = "%s"\nat = 2026-12-29T23:00:00-08:00\n'
        for judge, commit, quote, result, want in ((m1.JUDGE, head, "没有通过", "fail", None), (("src",), head, "没有通过", "fail", "fail"), (("src",), head, "没有通过", "pass", "pass"), (("src",), head, "原件里没有这句", "pass", "lack"), (("src",), "0000000", "没有通过", "pass", "lack")):
            kept, m1.JUDGE = m1.JUDGE, judge
            self.addCleanup(setattr, m1, "JUDGE", kept)
            (folder / "sources.toml").write_text(record % (commit, quote, result), encoding="utf-8")
            got = m1.reviewed(home)
            m1.JUDGE = kept
            with self.subTest(judge=judge, quote=quote, result=result, commit=commit):
                same = not subprocess.run(["git", "diff", "--name-only", head, "--", *judge], cwd=m1.ROOT, capture_output=True, text=True).stdout
                self.assertEqual(got["state"], want or ("fail" if same else "lack"))
        (folder / "sources.toml").write_text("[[rec", encoding="utf-8")
        self.assertEqual(m1.reviewed(home)["state"], "lack")

    def test_nothing_given_is_all_missing(self):
        found = m1.stock(None, self.spec)
        self.assertEqual(([item["case"] for item in found["lost"]], found["cases"]), (["甲", "乙", "丙"], []))

    def test_an_old_result_says_what_changed(self):
        spec, kept = m1.CASES, m1.read
        result = {"schema": m1.SCHEMA, "public": False, "evidence": str(self.home), "files": m1.basis() | m1.stock(self.home, self.spec)["files"] | {"独立复验": m1.reviewed(self.home)["ref"]}}
        self.addCleanup(setattr, m1, "read", kept)
        m1.read = lambda path: self.spec if path == spec / "acceptance.json" else kept(path)
        self.assertEqual(m1.stale(result), [])
        before = (self.home / "乙.material").read_text(encoding="utf-8")
        self.put("乙.material", "换了一版资料")
        self.assertEqual(m1.stale(result), ["私有/乙/专业资料"])
        (self.home / "乙.material").unlink()
        self.assertEqual(m1.stale(result), ["私有/乙/专业资料"])
        self.put("乙.material", before)
        self.assertEqual(m1.stale(result), [])
        self.assertTrue(m1.stale({"schema": "m1/2", "files": {}}), "旧判据的结果不再算数")
        self.assertEqual(m1.stale({**result, "files": {**result["files"], "tools/m1.py": "0"}}), ["tools/m1.py"])


def facts(public=True):
    """各项都齐都对时的事实。"""
    due = [(name, duty["by"]) for duty in SPEC["duties"] if not (public and duty["id"].startswith("P")) for name in duty["cases"]]
    return {
        "public": public, "lost": [], "dependent": [], "wired": True, "fooled": [0, 9], "board": ("pass", ""), "entry": {"wrong": [], "seen": []},
        "cases": [{"name": name, "kind": by, "crash": None, "intake": {"schema": "intake/1"}, "stages": {stage: [] for stage in m1.STAGES}, "traced": [3, 3], "same": True, "strange": [], "asked": 2, "closed": {"tried": 9, "missed": []}} for name, by in due],
        "owed": {name: 3 for name, _ in due}, "posed": [[], 9], "review": {"state": "pass", "why": "", "past": []},
        "errors": [{"id": item["id"], "cases": item["cases"], "verdict": "hit", "located": True} for item in SPEC["errors"]],
        "traps": [{"id": item["id"], "expect": item["expect"], "verdict": item["expect"]} for item in SPEC["traps"]],
        "tests": {name: ["pass", ""] for item in SPEC["requirements"] for name in item["tests"]},
        "wordings": [{"text": "话", "name": "它", "bad": bad, "rare": rare, "right": True, "ran": True, "located": bad, "sure": bad, "said": ""} for bad in (False, True) for rare in (False, True)]}


class Verdict(unittest.TestCase):
    def judge(self, change, public=True):
        found = facts(public)
        change(found)
        return m1.judge(SPEC, found)

    def test_all_there_passes(self):
        for public in (True, False):
            self.assertEqual(self.judge(lambda found: None, public)["A"], "pass")

    def test_missing_is_never_pass_nor_fail(self):
        for name, change in {
            "少一案": lambda found: found["cases"].pop(), "一案没跑": lambda found: found["cases"].clear(), "没有用例结果": lambda found: found.update(tests={}), "少一个反例": lambda found: found["errors"].pop(),
            "反例没有跑": lambda found: found["errors"][4].update(verdict="没有跑", located=False), "没有陷阱": lambda found: found.update(traps=[]), "没有改写": lambda found: found.update(fooled=[0, 0]),
            "没有互相冒充过": lambda found: found.update(posed=[[], 0]), "一种说法没有跑": lambda found: found["wordings"][2].update(ran=False, right=False, located=False),
            "原返过时": lambda found: found["cases"][0].update(stale="旧"), "缺原件": lambda found: found.update(lost=[{"case": "甲", "part": "预期", "why": "不在", "pending": False}])}.items():
            with self.subTest(name=name):
                self.assertEqual(self.judge(change)["A"], "lack")

    def test_every_due_case_counts(self):
        """必验的一案一案拿掉，分母不能跟着变小。"""
        whole = len(facts(False)["cases"])
        for n in range(whole):
            got = self.judge(lambda found: found["cases"].pop(n), public=False)
            self.assertEqual((got["A"], got["metrics"]["3 有效案例独立执行完成"]["top"], got["metrics"]["3 有效案例独立执行完成"]["all"]), ("lack", whole - 1, whole))

    def test_the_missing_case_stays_in_the_denominator(self):
        """缺一案，它应回到依据的几处照样在分母里，九项里数案的也一样。"""
        got = self.judge(lambda found: (found["cases"].pop(), found.update(lost=[{"case": "甲", "part": "真实原返", "why": "没有", "pending": True}])), public=False)["metrics"]
        whole = len(facts(False)["cases"])
        self.assertEqual([(got[name]["top"], got[name]["all"], got[name]["state"]) for name in got if name[0] in "17"], [(3 * whole - 3, 3 * whole, "lack"), (whole - 1, whole, "lack")])

    def test_missing_material_or_permission_does_not_define_the_population(self):
        raw = m1.public_plan(SPEC)[0]
        # 9 原话，数量、分交各一，8 处来历，1 事实，4 委托字段，原文版本摘要各一，
        # 3 处资料，1 个授权上限，2 次列举。实收无权决定其中任何一项。
        for key in ("grant", "material"):
            self.assertEqual(m1.obligations(SPEC, [{**raw, key: "absent"}], None, []), {"raw": 34})
        missing = self.judge(lambda f: (f["cases"].pop(), f["owed"].popitem()))
        metric = missing["metrics"]["1 必要输入、输出和来源可追溯"]
        self.assertEqual((metric["all"], metric["state"]), (None, "lack"))

    def test_a_denominator_counted_two_ways_must_agree(self):
        """应有的照原件数，和这次运行数出来的不一样，说明数法错了。"""
        self.assertEqual(self.judge(lambda found: found["owed"].update(raw=2))["A"], "fail")

    def test_the_author_never_signs_alone(self):
        """自验全过，独立复验没有做、或做出来不通过，完整组都不能通过。公开组只说自验。"""
        for state, want in (("lack", "lack"), ("fail", "fail"), ("pass", "pass")):
            got = self.judge(lambda found: found["review"].update(state=state), public=False)
            self.assertEqual((got["own"], got["A"]), ("pass", want))

    def test_a_cell_nobody_checks_fails(self):
        self.assertEqual(self.judge(lambda found: found["cases"][0]["closed"]["missed"].append("intake.limits.calls"))["A"], "fail")

    def test_an_error_taken_for_another_fails(self):
        self.assertEqual(self.judge(lambda found: found.update(posed=[["E07 冒充 E01"], 9]))["A"], "fail")

    def test_a_rewording_seen_in_the_wrong_place_fails(self):
        self.assertEqual(self.judge(lambda found: found["wordings"][2].update(located=False))["A"], "fail")

    def test_wrong_beats_missing(self):
        self.assertEqual(self.judge(lambda found: (found["cases"].pop(), found["errors"][0].update(verdict="没有认出", located=False)))["A"], "fail")

    def test_a_counterexample_counts_only_when_the_right_thing_is_seen(self):
        for verdict in ("其他异常", "没有改坏", "不是指定的错误", "没有认出", "说的不是它"):
            with self.subTest(verdict=verdict):
                self.assertEqual(self.judge(lambda found: found["errors"][4].update(verdict=verdict, located=False))["A"], "fail")
        self.assertEqual(self.judge(lambda found: found["errors"][4].update(located=False))["A"], "fail", "认出来了，首偏却指错")

    def test_a_trap_taken_for_a_hit_fails(self):
        self.assertEqual(self.judge(lambda found: found["traps"][1].update(verdict="hit"))["A"], "fail")

    def test_known_defects_fail_the_business_not_the_readiness(self):
        def seen(found):
            next(item for item in found["cases"] if item["name"] == "vague")["stages"]["M1"].append(m1.finding("points.count", "count", "提示", None, "没有提示"))
        got = self.judge(seen)
        self.assertEqual((got["A"], got["B"]["state"]), ("pass", "fail"))
        self.assertIn("本次复现：vague", " ".join(got["B"]["why"]))

    def test_another_error_in_a_booked_field_is_not_the_booked_one(self):
        got = self.judge(lambda found: next(item for item in found["cases"] if item["name"] == "twice")["stages"]["M1"].append(m1.finding("points.loose", "没有归入要求的原话", ["这是一只白色陶瓶"], [], "漏了提示")))
        self.assertEqual(got["A"], "fail")

    def test_an_unbooked_mismatch_fails(self):
        got = self.judge(lambda found: found["cases"][0]["stages"]["M1"].append(m1.finding("goal.count", "要几套", 3, 4, "套数不对")))
        self.assertEqual((got["A"], got["B"]["state"]), ("fail", "fail"))

    def test_not_sure_is_neither(self):
        self.assertEqual(self.judge(lambda found: found["cases"][0]["stages"]["M1"].append(m1.finding("requirement.content", "它", "", "", "多出几个字", False)))["A"], "lack")

    def test_a_crash_is_a_failure(self):
        self.assertEqual(self.judge(lambda found: found["cases"][0].update(crash="断了", intake=None))["A"], "fail")

    def test_doing_downstream_work_fails(self):
        self.assertEqual(self.judge(lambda found: found["cases"][0].update(strange=["work/1"]))["A"], "fail")


class Counterexample(unittest.TestCase):
    """E05 套数多算一套，逐种冒充。"""

    error = next(item for item in SPEC["errors"] if item["id"] == "E05")

    def result(self, count=3, rule="about", told=(), crash=None, at=None):
        return {"name": "raw", "crash": crash, "crashed": at, "intake": {"schema": "intake/1"}, "seen": {"intake": {"goal": {"count": count, "rule": rule}}}, "stages": {stage: list(told) if stage == "M1" else [] for stage in m1.STAGES}}

    def verdict(self, broken, base=None):
        got = m1.seen_through(self.error, {"raw": base or self.result()}, broken)
        return got["verdict"], got["located"]

    def test_each_kind_is_told_apart(self):
        right, other = m1.finding("goal.count", "要几套", 3, 4, "套数"), m1.finding("goal.rule", "这个数怎么算", "about", "most", "算法")
        for name, broken, want in (
            ("看出来的是同一栏的另一个值", [self.result(4, told=[m1.finding("goal.count", "要几套", 3, 7, "套数")])], ("说的不是它", False)), ("真的改坏，另外还变了一处", [self.result(4, "most", told=[right])], ("不是指定的错误", False)),
            ("真的改坏，看出来了", [self.result(4, told=[right])], ("hit", True)), ("看出来了，头一个说的是别处", [self.result(4, told=[other, right])], ("hit", False)),
            ("没有改坏", [self.result()], ("没有改坏", False)), ("没有改坏却报错", [self.result(told=[right])], ("没有改坏", False)), ("抛了无关异常", [self.result(4, crash="断了", at="M1")], ("其他异常", False)),
            ("改的是别处", [self.result(3, "most", told=[other])], ("不是指定的错误", False)), ("多算了两套", [self.result(5, told=[right])], ("不是指定的错误", False)),
            ("改坏了没人看出来", [self.result(4)], ("没有认出", False)), ("看出来的是别处", [self.result(4, told=[other])], ("说的不是它", False)), ("要改的那句找不到", None, ("没有跑", False))):
            with self.subTest(name=name):
                self.assertEqual(self.verdict(broken), want)

    def test_another_number_type_direction_stage_or_crash_never_counts(self):
        for before, after in ((3, 14), (3, 40), (3, 4.0), (3, "4"), (4, 3), (13, 4)):
            wrong = m1.finding("goal.count", "要几套", before, after, "实际 4")
            self.assertEqual(self.verdict([self.result(4, told=[wrong])]), ("说的不是它", False))
        right = m1.finding("goal.count", "要几套", 3, 4, "套数")
        wrong = self.result(4)
        wrong["stages"]["交接"].append(right)
        self.assertEqual(self.verdict([wrong]), ("说的不是它", False))
        self.assertEqual(self.verdict([self.result(4.0, told=[right])]), ("不是指定的错误", False))
        self.assertEqual(self.verdict([self.result(4, told=[right], crash="无关异常", at="交接")]), ("其他异常", False))

    def test_reversing_the_diagnosis_does_not_change_the_actual_effect(self):
        for id_ in ("E20", "E25", "E27", "E29", "E44", "E49"):
            target = next(e["target"] for e in SPEC["errors"] if e["id"] == id_)
            self.assertNotEqual(m1.told(target), m1.told({**target, "want": target["got"], "got": target["want"]}))

    def test_what_really_changed_is_said(self):
        """多了哪条、少了哪条，要写得出来，不能只给两列开头一样的字。"""
        one, two = [{"text": "甲"}, {"text": "乙"}], [{"text": "甲"}, {"text": "丙"}]
        self.assertEqual((m1.differs(one, two), m1.differs(3, 4)), ("少了“乙”，多了“丙”", "3 → 4"))

    def test_what_was_already_wrong_is_not_a_catch(self):
        """正常版本本来就有的不符，不能算成这次检出。"""
        same = m1.finding("goal.count", "要几套", 3, 4, "套数")
        self.assertEqual(self.verdict([self.result(4, told=[same])], self.result(told=[same])), ("没有认出", False))


class Told(unittest.TestCase):
    """应有的由原件推出，不从交出的结果里数。"""

    given = {"commission": m1.read(m1.CASES / "raw.json"), "grant": m1.read(m1.HAND / "grant.json"), "material": {"name": "手册", "version": "1", "text": "一行\n中间这一行很要紧\n末了一行"}, "run": "raw", "former": None}

    def asked(self, *more, drop=None):
        lines = [line for line in (m1.CASES / "asked.txt").read_text(encoding="utf-8").splitlines() if line != drop]
        facts_ = "\n".join(item["text"] for item in self.given["commission"]["facts"])
        return [{"position": "requirements-1/a1", "sent_text": "\n\n".join([f"委托：{self.given['commission']['text']}", f"事实：{facts_}", *lines, *more]), "raw": None}]

    def test_only_the_question_and_the_words_are_sent(self):
        former = {"commission": {"text": "上一版说要贴金边", "facts": []}}
        for more, given, want in (((), {}, []), (("中间这一行很要紧",), {}, [("context.stray", "专业资料", True)]), (("上一版说要贴金边",), {"former": former}, [("context.stray", "上一版的委托", True)]), (("谁也没说过的一行",), {}, [("context.stray", "说不清来历的一行", False)])):
            wrong = []
            m1.context(self.asked(*more), {**self.given, **given}, wrong)
            with self.subTest(more=more):
                self.assertEqual([(item["field"], item["object"], item["sure"]) for item in wrong], want)

    def test_roles_counts_and_retry_boundaries(self):
        sent = self.asked()
        given = copy.deepcopy(self.given)
        given["commission"]["facts"].append({"id": "also", "text": given["commission"]["text"]})
        first = sent[0]
        first["sent_text"] = first["sent_text"].replace("底平", "底平\n事实：" + given["commission"]["text"])
        wrong = []
        m1.context(sent, given, wrong)
        self.assertFalse(wrong)
        for tag in ("委托", "必须保持"):
            wrong = []
            m1.context([{**first, "sent_text": first["sent_text"].replace("事实：", tag + "：", 1)}], given, wrong)
            self.assertEqual([w["field"] for w in wrong], ["context.role"])
        answer = {"requirements": json.dumps([{"quote": "别处的要求"}], ensure_ascii=False)}
        first["raw"] = json.dumps([answer])
        reason = "- “别处的要求”不是委托里的原话，须逐字照抄"
        previous = json.dumps(answer, ensure_ascii=False)
        block = "\n".join([m1.AGAIN, reason, "只交回要改的栏，每栏写完整。不用改的栏整栏只写“照旧”两个字，程序沿用上一次的。", "上一次的回答：", previous])
        end = (m1.CASES / "asked.txt").read_text(encoding="utf-8").splitlines()[-3]
        for change, field in ((block, None), (block.replace(reason, ""), "context.retry"),
                              (block.replace(previous, ""), "context.previous"), (block.replace(reason, reason + "\n引入上一季样片"), "context.retry")):
            wrong = []
            retry = {"position": "requirements-1/a2", "sent_text": first["sent_text"].replace(end, change + "\n" + end)}
            m1.context([first, retry], given, wrong)
            if field is None:
                self.assertFalse(wrong)
            else:
                self.assertIn(field, [w["field"] for w in wrong])

    def test_short_quotes_belong_to_a_claim_and_version(self):
        supports = m1.checker["supports"]
        source = "只换外壳或只换贴纸不算不同"
        claim = {"in": source, "on": ["外壳"]}
        for quote in (source, "只换外壳"):
            self.assertTrue(supports(claim, quote, source))
        for quote in ("只换贴纸不算不同", "算不同", "只换"):
            self.assertFalse(supports(claim, quote, source))
        self.assertFalse(supports(claim, "只换外壳", "只换贴纸不算不同"))

    def test_strength_is_about_the_entire_open_clause(self):
        row = {"force": "prefer", "text": "最好能折叠"}
        for lead, valid in (("偏好，并不是必须做到，可以不照", True), ("偏好，不是必须，可以不照，但至少一款必须有", False),
                            ("这项偏好不是必须每款都遵守，但必须做到一次", False), ("偏好，不是必须，可以不照", True)):
            self.assertEqual(m1.opened_as(row, lead + "：" + row["text"]), valid)

    def test_a_missing_line_of_the_question_is_seen(self):
        wrong, line = [], (m1.CASES / "asked.txt").read_text(encoding="utf-8").splitlines()[2]
        m1.context(self.asked(drop=line), self.given, wrong)
        self.assertEqual([item["field"] for item in wrong], ["context.fixed"])

    def test_the_same_number_is_due_whatever_was_handed_over(self):
        want = m1.read(m1.CASES / "raw.expected.json")
        whole = m1.checker["due"](want, self.given)
        self.assertEqual(len(m1.checker["untraced"](want, self.given, [m1.finding("goal.quote", "要几套", "原句", None, "没有")])), 1)
        self.assertEqual(m1.owed(want, self.given), len(whole) + 2)
        self.assertTrue({"goal.quote", "separate.quote", "limits", "material", "commission_ref", "origins"} <= {field for field, _ in whole})

    def test_an_expectation_must_place_every_clause(self):
        want = m1.read(m1.CASES / "basket.expected.json")
        self.assertEqual(m1.checker["uncovered"](want), ["做好两种就先交两种"])
        want["requirements"].pop(2)
        self.assertIn("提手不能拆下来", m1.checker["uncovered"](want))


class Page(unittest.TestCase):
    """数据在页面里不等于用户看得到。"""

    def test_what_is_embedded_but_never_drawn_is_not_seen(self):
        tool = m1.browser()
        if not tool:
            self.skipTest("这台机器上没有浏览器")
        with tempfile.TemporaryDirectory() as folder:
            page = Path(folder) / "index.html"
            for body, want in (("<section id='m1'><p>结果 abc</p></section>", True), ("<script>const D='结果 abc'</script><p>别的</p>", False), ("<section id='m1' hidden>结果 abc</section>", False), ("<section id='m1'><details><summary>展开</summary>结果 abc</details></section>", False)):
                page.write_text(f"<!doctype html><html><head><meta charset='utf-8'></head><body>{body}</body></html>", encoding="utf-8")
                with self.subTest(body=body):
                    self.assertEqual("结果 abc" in m1.opened(page, tool), want)

    def test_the_standing_line_follows_the_evidence(self):
        result = {**m1.judge(SPEC, facts(False)), "mark": "0123456789ab", "lost": []}
        self.assertIn("A 通过", m1.standing(result, []))
        said = m1.standing(result, ["私有/甲/实收与计量", "tools/m1.py"])
        self.assertTrue("已失效" in said and "实收与计量" in said and "甲" not in said and "通过" not in said, said)


class Shell(unittest.TestCase):
    def test_wrong_use_is_64(self):
        for words in (["--没有这个"], ["--seal"]):
            done = subprocess.run([sys.executable, "-B", str(TOOLS / "m1.py"), *words], capture_output=True, text=True, env={"PATH": ""})
            self.assertEqual((done.returncode, done.stdout), (64, ""))

    def test_the_real_definition_is_whole(self):
        """必验集合、反例和登记互相对得上，没有指到不存在的案例。"""
        named = {case["name"] for case in SPEC["cases"]}
        self.assertEqual(named, {name for duty in SPEC["duties"] if duty["id"].startswith("N") for name in duty["cases"]})
        for item in SPEC["errors"]:
            self.assertTrue(set(item["cases"]) <= named and item["target"]["field"] and item["target"]["object"] and {"want", "got"} <= item["target"].keys() and item["effect"], item["id"])
            self.assertEqual({len(each) for each in item["effect"]}, {3}, f"{item['id']} 要写明每一处从什么变成什么")
        ids = {item["id"] for item in SPEC["errors"]}
        self.assertEqual({name for item in SPEC["requirements"] for name in item["errors"]} - ids, set())
        self.assertEqual(ids - {name for item in SPEC["requirements"] for name in item["errors"]}, set(), "每个反例都归到一条要求")


if __name__ == "__main__":
    unittest.main()
