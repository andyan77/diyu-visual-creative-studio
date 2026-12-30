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

    def test_nothing_given_is_all_missing(self):
        found = m1.stock(None, self.spec)
        self.assertEqual(([item["case"] for item in found["lost"]], found["cases"]), (["甲", "乙", "丙"], []))

    def test_an_old_result_says_what_changed(self):
        spec, kept = m1.CASES, m1.read
        result = {"schema": "m1/2", "public": False, "evidence": str(self.home), "files": m1.basis() | m1.stock(self.home, self.spec)["files"]}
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
        self.assertTrue(m1.stale({"schema": "m1/1", "files": {}}), "旧判据的结果不再算数")
        self.assertEqual(m1.stale({**result, "files": {**result["files"], "tools/m1.py": "0"}}), ["tools/m1.py"])


def facts(public=True):
    """各项都齐都对时的事实。"""
    due = [(name, duty["by"]) for duty in SPEC["duties"] if not (public and duty["id"].startswith("P")) for name in duty["cases"]]
    return {
        "public": public, "lost": [], "dependent": [], "wired": True, "fooled": [0, 9], "board": ("pass", ""), "entry": {"wrong": [], "seen": []},
        "cases": [{"name": name, "kind": by, "crash": None, "intake": {"schema": "intake/1"}, "stages": {stage: [] for stage in m1.STAGES}, "traced": [3, 3], "same": True, "strange": [], "asked": 2} for name, by in due],
        "errors": [{"id": item["id"], "cases": item["cases"], "verdict": "hit", "located": True} for item in SPEC["errors"]],
        "traps": [{"id": item["id"], "expect": item["expect"], "verdict": item["expect"]} for item in SPEC["traps"]],
        "tests": {name: ["pass", ""] for item in SPEC["requirements"] for name in item["tests"]},
        "wordings": [{"text": "话", "name": "它", "bad": bad, "rare": rare, "right": True, "sure": bad, "said": ""} for bad in (False, True) for rare in (False, True)]}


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
            "原返过时": lambda found: found["cases"][0].update(stale="旧"), "缺原件": lambda found: found.update(lost=[{"case": "甲", "part": "预期", "why": "不在", "pending": False}])}.items():
            with self.subTest(name=name):
                self.assertEqual(self.judge(change)["A"], "lack")

    def test_every_due_case_counts(self):
        """必验的一案一案拿掉，分母不能跟着变小。"""
        whole = len(facts(False)["cases"])
        for n in range(whole):
            got = self.judge(lambda found: found["cases"].pop(n), public=False)
            self.assertEqual((got["A"], got["metrics"]["3 有效案例独立执行完成"]["top"], got["metrics"]["3 有效案例独立执行完成"]["all"]), ("lack", whole - 1, whole))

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
        return {"name": "raw", "crash": crash, "crashed": at, "intake": {"schema": "intake/1"}, "seen": {"goal": {"count": count, "rule": rule}}, "stages": {stage: list(told) if stage == "M1" else [] for stage in m1.STAGES}}

    def verdict(self, broken, base=None):
        got = m1.seen_through(self.error, {"raw": base or self.result()}, broken)
        return got["verdict"], got["located"]

    def test_each_kind_is_told_apart(self):
        right, other = m1.finding("goal.count", "要几套", 3, 4, "套数"), m1.finding("goal.rule", "这个数怎么算", "about", "most", "算法")
        for name, broken, want in (
            ("真的改坏，看出来了", [self.result(4, told=[right])], ("hit", True)), ("看出来了，头一个说的是别处", [self.result(4, told=[other, right])], ("hit", False)),
            ("没有改坏", [self.result()], ("没有改坏", False)), ("没有改坏却报错", [self.result(told=[right])], ("没有改坏", False)), ("抛了无关异常", [self.result(4, crash="断了", at="M1")], ("其他异常", False)),
            ("改的是别处", [self.result(3, "most", told=[other])], ("不是指定的错误", False)), ("多算了两套", [self.result(5, told=[right])], ("不是指定的错误", False)),
            ("改坏了没人看出来", [self.result(4)], ("没有认出", False)), ("看出来的是别处", [self.result(4, told=[other])], ("说的不是它", False)), ("要改的那句找不到", None, ("没有跑", False))):
            with self.subTest(name=name):
                self.assertEqual(self.verdict(broken), want)

    def test_what_really_changed_is_said(self):
        """多了哪条、少了哪条，要写得出来，不能只给两列开头一样的字。"""
        one, two = [{"text": "甲"}, {"text": "乙"}], [{"text": "甲"}, {"text": "丙"}]
        self.assertEqual((m1.differs(one, two), m1.differs(3, 4)), ("少了“乙”，多了“丙”", "3 → 4"))

    def test_what_was_already_wrong_is_not_a_catch(self):
        """正常版本本来就有的不符，不能算成这次检出。"""
        same = m1.finding("goal.count", "要几套", 3, 4, "套数")
        self.assertEqual(self.verdict([self.result(4, told=[same])], self.result(told=[same])), ("没有认出", False))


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
            self.assertTrue(set(item["cases"]) <= named and item["target"]["field"] and item["target"]["object"] and item["effect"]["path"], item["id"])
        ids = {item["id"] for item in SPEC["errors"]}
        self.assertEqual({name for item in SPEC["requirements"] for name in item["errors"]} - ids, set())
        self.assertEqual(ids - {name for item in SPEC["requirements"] for name in item["errors"]}, set(), "每个反例都归到一条要求")


if __name__ == "__main__":
    unittest.main()
