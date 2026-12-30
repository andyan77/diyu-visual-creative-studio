"""工作台自己的验收，全部用隔离样例，不碰真实证据。不进统一检查：工作台坏了不影响主工程的结论。

运行：uv run --no-cache --offline --no-project --python 3.12 tools/board/test_board.py
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:0] = [str(HERE), str(ROOT / "src"), str(ROOT / "tests" / "studio")]

import board  # noqa: E402
import cases  # noqa: E402
import tomllib  # noqa: E402
from visual import VisualCase  # noqa: E402

A, B = "g.test_a.T.test_one", "g.test_b.T.test_two"
PLAN = {"node": [], "layers": {}, "lines": {}, "indicator": [
    {"id": "a", "title": "甲", "layer": "eng", "node": "01", "works": [1], "tests": ["g.test_a.*"], "code": ["src/a.py"]},
    {"id": "b", "title": "乙", "layer": "eng", "node": "02", "works": [1], "tests": ["g.test_b.*"], "code": ["src/b.py"]},
    {"id": "worth", "title": "好不好", "layer": "value", "node": "13", "works": [], "tests": ["g.test_a.*"], "code": ["src/a.py"]},
    {"id": "never", "title": "还没建", "layer": "eng", "node": "03", "works": [], "tests": [], "code": [], "build": "src/c.py::later"},
    {"id": "sent", "title": "实发", "layer": "sys", "node": "07", "works": [], "tests": [], "code": ["src/a.py"], "fact": "sent"},
]}


class BoardCase(unittest.TestCase):
    """一个临时仓库和一个临时证据目录。每次 checked 就像真跑完一遍统一检查。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo, self.kept, self.clock = Path(folder.name) / "repo", Path(folder.name) / "evidence", 1000.0
        (self.kept / "checks").mkdir(parents=True)
        for name, text in {"src/a.py": "a = 1\n", "src/b.py": "b = 1\n", "tests/g/test_a.py": "", "tests/g/test_b.py": "", "tools/x.py": ""}.items():
            self.put(name, text)
        self.git("init", "-q")
        self.sources, self.reached = "", None
        self.commit("first")

    def put(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def git(self, *words, committed=None):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *words], cwd=self.repo, check=True,
                              capture_output=True, text=True, env={**os.environ, **({"GIT_COMMITTER_DATE": f"@{int(committed)} +0000"} if committed else {})}).stdout.strip()

    def commit(self, said):
        self.clock += 10
        self.git("add", "src", "tests", "tools")
        self.git("commit", "-q", "--allow-empty", "-m", said, committed=self.clock)
        return self.git("rev-parse", "HEAD")

    def checked(self, **results):
        """results：a、b 两条用例的结果，缺省都通过，写 None 就是这次没有它。"""
        self.clock += 10
        given = {A: results.get("a", "pass"), B: results.get("b", "pass")}
        (self.kept / "checks" / f"{int(self.clock)}.json").write_text(json.dumps({
            "schema": "check/1", "at": self.clock, "commit": self.git("rev-parse", "HEAD"), "changed": [], "steps": [], "files": board.working_files(self.repo),
            "tests": {name: [result, "" if result == "pass" else "预期 1，实际 2"] for name, result in given.items() if result}}), encoding="utf-8")

    def recorded(self, kind, commit, covers=(), result="pass", quote="审过了", text="审过了，没有阻断", at=None, hits=(), share=True):
        self.clock += 10
        path = self.kept / f"note-{int(self.clock)}.md"
        path.write_text(text, encoding="utf-8")
        self.sources += (f'[[record]]\nkind = "{kind}"\ntitle = "{kind}"\npath = "{path}"\ncommit = "{commit}"\nresult = "{result}"\nquote = "{quote}"\n'
                         f'covers = {json.dumps(list(covers))}\nhits = {json.dumps(list(hits))}\nshare = {str(share).lower()}\nat = {at or self.clock}\n')

    def content(self):
        (self.kept / "sources.toml").write_text(self.sources, encoding="utf-8")
        self.evidence = board.Evidence(self.kept, self.repo)
        self.clock += 1
        return board.build(self.evidence, PLAN, {
            "commit": self.git("rev-parse", "HEAD"), "committed": float(self.git("show", "-s", "--format=%ct", "HEAD")), "changed": False, "at": max(self.clock, time.time()), "files": board.working_files(self.repo), "known": board.symbols(self.repo), "reached": self.reached})

    def states(self):
        self.now = self.content()
        return {key: item["state"] for key, item in self.now["views"][-1]["found"].items()}


class StateTest(BoardCase):
    def test_green_needs_both_results_and_review(self):
        self.checked()
        self.assertEqual((self.states()["a"], self.states()["b"]), ("part", "part"), "只有结果，没有审查，不算通过")
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.assertEqual((self.states()["a"], self.states()["b"]), ("pass", "pass"))

    def test_the_author_cannot_vouch(self):
        """作者自验和审核线程照列，不能让指标变绿。"""
        self.checked()
        for kind in ("作者自验", "审核线程"):
            self.recorded(kind, self.git("rev-parse", "HEAD"), ["a"])
        self.assertEqual(self.states()["a"], "part")

    def test_one_failure_is_not_outvoted(self):
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.checked(a="fail")
        found = self.states()
        self.assertEqual((found["a"], found["b"]), ("fail", "pass"), "整组里别的都过，不替它变绿")
        self.assertIn("预期 1，实际 2", self.now["views"][-1]["found"]["a"]["proof"][0]["detail"])

    def test_no_evidence_is_grey_and_unbuilt_is_black(self):
        self.checked(a=None)
        found = self.states()
        self.assertEqual((found["a"], found["never"], found["sent"]), ("none", "void", "none"))

    def test_a_changed_version_only_voids_what_rests_on_it(self):
        """改了 a.py：甲的原证失效转灰，乙不受影响。"""
        self.checked()
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.assertEqual(self.states()["a"], "pass")
        self.put("src/a.py", "a = 2\n")
        found = self.states()
        self.assertEqual((found["a"], found["b"]), ("none", "pass"))
        self.assertIn("src/a.py", self.now["views"][-1]["found"]["a"]["why"])

    def test_red_stays_until_it_is_checked_again(self):
        """退化、改代码、复验：改了代码不算修好。复验通过才离开红灯，新代码没有审过就只到黄。"""
        first = self.git("rev-parse", "HEAD")
        self.checked()
        self.recorded("独立审查", first)
        self.put("src/a.py", "a = 2\n")
        self.commit("worse")
        self.checked(a="fail")
        found = self.states()
        self.assertEqual((found["a"], found["b"]), ("fail", "pass"), "只有一处退化")
        self.assertEqual(self.now["views"][-1]["found"]["a"]["proof"][0]["last_pass"]["version"], first, "上次通过的是哪一版")
        self.put("src/a.py", "a = 3\n")
        self.commit("mended")
        self.assertEqual(self.states()["a"], "fail")
        self.assertIn("还没有复验", self.now["views"][-1]["found"]["a"]["why"])
        self.checked()
        self.assertEqual(self.states()["a"], "part")
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.assertEqual(self.states()["a"], "pass")
        self.assertEqual([step["state"] for step in self.now["trail"]["a"]], ["part", "fail", "part", "pass"], "每次变化都由证据更新引起，历史照留")
        self.assertEqual([step["state"] for step in self.now["trail"]["b"]], ["part", "pass"])

    def test_a_case_that_was_renamed_no_longer_counts_but_is_still_listed(self):
        """同一个文件后来又跑过、里面没有它了：照列，不算缺证。整个文件都没再跑的，照旧算原来的。"""
        self.checked()
        kept = next(iter((self.kept / "checks").glob("*.json")))
        found = json.loads(kept.read_text(encoding="utf-8"))
        found["tests"]["g.test_a.T.test_gone"] = ["pass", ""]
        kept.write_text(json.dumps(found), encoding="utf-8")
        self.checked()
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.assertEqual(self.states()["a"], "pass")
        gone, = [entry for entry in self.now["views"][-1]["found"]["a"]["proof"] if entry["what"].endswith("test_gone")]
        self.assertEqual((gone["past"], "删了或改了名" in gone["why"]), (True, True))

    def test_an_old_note_does_not_outlive_the_code_it_was_about(self):
        """登记的实测说甲不符。代码改过，写成还没有复验；同一题目重新核过，以新的为准，旧的照列。没改过代码的，写多少份旧的通过也盖不掉。"""
        self.checked()
        self.recorded("可控", self.commit("probe"), ["a"], result="fail")
        self.assertEqual(self.states()["a"], "fail")
        self.assertIn("1 条实测不符", self.now["views"][-1]["found"]["a"]["why"])
        self.put("src/a.py", "a = 2\n")
        second = self.commit("mended")
        self.checked()
        self.assertEqual(self.states()["a"], "fail", "改了代码不算修好")
        self.assertIn("还没有复验", self.now["views"][-1]["found"]["a"]["why"])
        self.recorded("可控", second, ["a"])
        self.assertEqual((self.states()["a"], self.states()["b"]), ("part", "part"))
        told = [entry for entry in self.now["views"][-1]["found"]["a"]["proof"] if entry["what"] == "可控"]
        self.assertEqual([(entry["result"], bool(entry.get("past"))) for entry in told], [("fail", True), ("pass", False)])
        self.put("src/a.py", "a = 3\n")
        self.assertEqual(self.states()["a"], "none", "又改了，登记过的通过也不再算数")

    def test_a_note_dated_ahead_is_told_not_dropped(self):
        """登记时间写到了以后，查实的不符会一直不显示。要当成读不出来报出来。"""
        self.checked()
        self.recorded("可控", self.commit("probe"), ["a"], result="fail", at=time.time() + 3600)
        self.states()
        self.assertIn("还没有到", str(self.now["broken"]))

    def test_a_requirement_added_later_is_not_met_by_older_results(self):
        """甲是后来才定的要求：之前的通过和审查不抵它，之前查实的不符照留。乙不受影响。早先的版本上不列甲。"""
        item, = (one for one in PLAN["indicator"] if one["id"] == "a")
        self.addCleanup(item.pop, "since", None)
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.checked()
        self.assertEqual((self.states()["a"], self.states()["b"]), ("pass", "pass"))
        item["since"] = self.clock + 5
        self.clock += 10
        found = self.states()
        self.assertEqual((found["a"], found["b"]), ("none", "pass"))
        self.assertIn("之后才定的", self.now["views"][-1]["found"]["a"]["why"])
        self.assertNotIn("a", self.now["views"][0]["found"], "那时还没有这条要求")
        self.checked()
        self.assertEqual(self.states()["a"], "part", "新跑的算数，但更早的审查不抵它")
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.assertEqual(self.states()["a"], "pass")

    def test_a_failure_nobody_claims_is_still_listed(self):
        """坏了的用例不归任何指标：另外列出，不因为没有人认领就看不见。归得到的不重复列。"""
        self.checked(a="fail", b="fail")
        self.assertEqual(self.content()["stray"], [])
        item, = (one for one in PLAN["indicator"] if one["id"] == "b")
        kept, item["tests"] = item["tests"], []
        self.addCleanup(item.__setitem__, "tests", kept)
        self.assertEqual(self.content()["stray"], [B])

    def test_a_repair_of_the_board_is_void_once_the_board_changes(self):
        """工作台自己的阻断，登记过自验通过，之后工作台又改过：那条记录写明要再核。改别处不算。"""
        plan = {**PLAN, "block": [{"mark": "④", "items": []}]}
        self.put("tools/board/x.py", "x = 1\n")
        self.commit("board")
        self.recorded("可控", self.git("rev-parse", "HEAD"))
        self.sources = self.sources.replace('title = "可控"', 'title = "阻断④ 自验"')
        self.content()
        record, = self.evidence.records
        moved = lambda: board.told(record, plan, board.working_files(self.repo))["moved"]
        self.put("src/a.py", "a = 9\n")
        self.assertFalse(moved())
        self.put("tools/board/x.py", "x = 2\n")
        self.assertTrue(moved())

    def test_controlled_results_never_prove_worth(self):
        """专业效果只认真实证据、独立评价和用户决定。"""
        self.checked()
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.assertEqual(self.states()["worth"], "none")

    def test_evidence_that_does_not_hold_is_shown_as_broken(self):
        """引用的话不在原件里、检查记录读不出：单列出来，不沿用旧结果，别的照常。"""
        self.checked()
        self.recorded("独立审查", self.git("rev-parse", "HEAD"), quote="原件里没有这句")
        (self.kept / "checks" / "0.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.states()["a"], "part")
        self.assertEqual(len(self.now["broken"]), 2, self.now["broken"])


class RunTest(VisualCase):
    """真的走一遍可控运行，再从账本读。同一份数据里另有别人的运行和没有登记的运行。"""

    def setUp(self):
        super().setUp()
        self.now = self.studio()
        for run_id in ("r1", "r2"):
            self.start(self.now, run_id)
        self.now.deliver("r1", stand_in=True)
        self.settle()
        self.kept = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.kept)

    def read(self, **changes):
        item = {"name": "样例", "home": str(self.home), "run": "r1", "operator": "local-user", "nature": "可控", **changes}
        (self.kept / "sources.toml").write_text("[[run]]\n" + "".join(f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in item.items()), encoding="utf-8")
        return board.Evidence(self.kept, ROOT)

    def print_of(self):
        return {path.relative_to(self.home).as_posix(): (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns) for path in self.home.rglob("*") if path.is_file()}

    def test_one_case_from_the_brief_to_delivery(self):
        before = self.print_of()
        run, = self.read().runs
        case = run["case"]
        self.assertEqual((run["facts"]["sent"]["result"], run["facts"]["isolated"]["result"], run["facts"]["fields"]["result"], run["facts"]["version"]["result"]), ("pass",) * 4, run["facts"])
        listed = case["delivery"]["list"]
        self.assertTrue(listed)
        for name in listed:
            scheme = case["candidates"][name]
            self.assertIn(scheme["request_id"], {item["id"] for item in case["requests"]}, "从交付能反查到原请求")
            self.assertIn(scheme["task_id"], case["plan"]["tasks"], "再查到计划里的任务")
        self.assertEqual(self.print_of(), before, "看一遍，运行数据一个字节、一个时间都没变")

    def test_what_was_shown_once_is_not_what_was_delivered(self):
        """名额 3、1、再回到 3：同一份清单不会重新登记，账本分不出最后看的是哪一份，写未知，不拿最后登记的那份顶替。选定过就以选稿依据的那一份为准。"""
        self.assertEqual(self.told()["funnel"]["实际交出"], 3, "只看过一份")
        for total in (1, 3):
            self.now.deliver("r1", policy={"total": total}, stand_in=True)
        self.settle()
        run = self.told()
        self.assertEqual((run["funnel"]["列过清单"], run["funnel"]["实际交出"], run["facts"]["given"]["result"]), (3, None, "none"), run["funnel"])
        self.assertIn("记为未知", run["facts"]["given"]["actual"])
        few = self.now.deliver("r1", policy={"total": 1}, stand_in=True)
        self.assertEqual(self.now.choose("r1", few["delivery"], few["list"][0]["id"], stand_in=True)["status"], "OK")
        self.settle()
        run = self.told()
        self.assertEqual((run["funnel"]["实际交出"], run["facts"]["given"]["result"]), (1, "pass"))
        self.assertIn("选稿依据的那份清单：列 1 份，交齐 1 份", run["facts"]["given"]["actual"])
        self.alter(next(iter(few["list"][0]["images"].values())))
        run = self.told()
        self.assertEqual((run["funnel"]["实际交出"], run["facts"]["given"]["result"]), (0, "fail"), "图被换过，接收端打不开")

    def told(self, run="r1"):
        import share
        run, = self.read(run=run).runs
        return share._run({**run["case"], "no": "R1", "nature": "可控", "commit": None, "facts": run["facts"], "stages": board.ledger.stages(run["case"])}, "g")

    def alter(self, ref):
        (self.home / "originals" / ref).chmod(0o644)
        (self.home / "originals" / ref).write_bytes(b"x")

    def test_the_count_is_what_the_receiver_says(self):
        """每一种坏法都和选稿页的接收核验说的一样。接收端自己都核不了的，写待核，不报交出。"""
        from studio.receive import Receiver
        records = self.now.harness.recorded("r1", "rehearsal-delivery")
        (key, content), = records.items()
        first = content["list"][0]
        with self.now.harness.store.read() as db:
            kept = {(row["kind"], row["key"]): row["ref"] for row in db.execute("SELECT kind, key, ref FROM records WHERE run_id = 'r1'")}
        source = next(ref for (kind, name), ref in kept.items() if kind == "image" and first["id"] in json.dumps(self.now.harness.recorded("r1", "image")[name]))
        originals = self.home / "originals"
        for what, ref, unclear in (("图不在", next(iter(first["images"].values())), False), ("图的来源登记不在", source, True), ("CEA 不在", kept["cea", first["cea"]], True)):
            with self.subTest(what):
                text, path = (originals / ref).read_bytes(), originals / ref
                path.unlink()
                try:
                    said = Receiver(self.now.harness, "r1").check(content)["delivered"]
                except OSError:
                    said = None
                run = self.told()
                self.assertEqual((said, run["funnel"]["实际交出"]), (None if unclear else 2,) * 2)
                self.assertEqual(run["facts"]["given"]["result"], "none" if unclear else "fail")
                self.assertNotIn(str(self.home), json.dumps(run["facts"], ensure_ascii=False), "不带本机路径")
                path.write_bytes(text)
        self.assertEqual(self.told()["funnel"]["实际交出"], 3)

    def ref(self, kind, key=None):
        """账本里登记的那份原件叫什么。"""
        with self.now.harness.store.read() as db:
            return next(row["ref"] for row in db.execute("SELECT key, ref FROM records WHERE run_id = 'r1' AND kind = ?", (kind,)) if key in (None, row["key"]))

    def hidden(self, kind, key=None):
        """把一份登记过的原件拿开，返回放回去的办法。"""
        path = self.home / "originals" / self.ref(kind, key)
        data = path.read_bytes()
        path.unlink()
        return lambda: path.write_bytes(data)

    def test_a_list_that_cannot_be_read_is_unknown_not_zero(self):
        """登记过的清单原件丢了：交出几份是未知，写明是哪一份、为什么，不是 0。放回去回到同一结论。真的没有清单才是 0。"""
        whole = self.told()
        self.assertEqual(whole["funnel"]["实际交出"], 3)
        back = self.hidden("rehearsal-delivery")
        run = self.told()
        self.assertEqual((run["funnel"]["实际交出"], run["funnel"]["列过清单"], run["facts"]["given"]["result"], run["facts"]["version"]["result"]), (None, None, "none", "none"), run["funnel"])
        self.assertRegex(run["facts"]["given"]["actual"], "待核.*登记过的清单.*原件不在")
        self.assertNotIn("D-", run["facts"]["given"]["actual"], "清单编号只在本机的明细里")
        self.assertNotIn(str(self.home), json.dumps(run["facts"], ensure_ascii=False))
        back()
        self.assertEqual(self.told(), whole, "原件恢复，回到同一结论")
        self.alter(self.ref("rehearsal-delivery"))
        self.assertIsNone(self.told()["funnel"]["实际交出"], "内容对不上，和丢了一样")
        self.assertEqual(self.told("r2")["funnel"]["实际交出"], 0, "从来没有列过清单，才是 0")

    def test_a_lost_choice_or_chosen_list_does_not_fall_back(self):
        """选定的那份丢了、旧的还在：不退回旧清单的数。选稿记录自己丢了，或指着没有登记的清单，也分不清。依赖这个数的前后比较一并跳过。"""
        import share
        few = self.now.deliver("r1", policy={"total": 1}, stand_in=True)
        self.now.choose("r1", few["delivery"], few["list"][0]["id"], stand_in=True)
        self.settle()
        whole = self.told()
        self.assertEqual(whole["funnel"]["实际交出"], 1)
        for kind, key, said in (("rehearsal-delivery", few["delivery"], "登记过的清单"), ("rehearsal-choice", None, "选稿记录")):
            with self.subTest(kind):
                back = self.hidden(kind, key)
                run = self.told()
                self.assertEqual((run["funnel"]["实际交出"], run["facts"]["given"]["result"]), (None, "none"))
                self.assertIn(said, run["facts"]["given"]["actual"])
                self.assertEqual(share.gain({**whole, "shown": "p"}, {**run, "shown": "p", "continues": False})["verdict"], "不可比")
                back()
                self.assertEqual(self.told(), whole)
        case = self.read().runs[0]["case"]
        lost = [{**item, "content": {**item["content"], "delivery": "D-none"}} if item["kind"].endswith("choice") else item for item in case["choices"]]
        self.assertIsNone(board.ledger.given(case["receipts"], lost)["count"], "选稿指着这份账本里没有的清单")
        self.assertEqual(board.ledger.given({"D-1": {"listed": 2, "delivered": 2}}, [{**item, "carried": True} for item in lost])["count"], 2, "接续时从父运行带来的选定，说的是父运行的清单")

    def test_a_lost_scheme_is_not_counted_as_never_made(self):
        """方案原件丢了：成方案几份是未知，它那个机会不说成没有形成方案，逐字核对也不写全部相符。"""
        whole = self.told()
        back = self.hidden("candidate")
        run = self.told()
        self.assertEqual((run["funnel"]["成方案"], run["funnel"]["排上"]), (None, whole["funnel"]["排上"]))
        self.assertEqual(run["facts"]["fields"]["result"], "none")
        self.assertEqual({item["mark"] for item in run["things"]} & {"没有形成方案"}, set())
        self.assertIn("方案原件读不到", {item["mark"] for item in run["things"]})
        back()
        self.assertEqual(self.told(), whole)

    def test_a_run_that_cannot_be_read_does_not_hand_over_to_an_older_one(self):
        """登记过的运行整份读不出来：不拿更早那次的通过顶替，指标写缺证。"""
        def facts():
            now = {"commit": board.git(ROOT, "rev-parse", "HEAD").strip(), "committed": 0.0, "changed": False, "at": time.time(), "files": board.working_files(ROOT), "known": set()}
            return board.build(board.Evidence(self.kept, ROOT), {"node": [], "layers": {}, "lines": {}, "indicator": [{"id": "x", "title": "实发", "layer": "sys", "node": "07", "fact": "sent", "code": ["src/studio/receive.py"]}]}, now)["views"][-1]["found"]["x"]
        self.read(commit=board.git(ROOT, "rev-parse", "HEAD").strip())
        self.assertEqual(facts()["state"], "part", "实发核过，只差审查")
        self.assertEqual([entry["result"] for entry in facts()["proof"]], ["pass"])
        with (self.kept / "sources.toml").open("a", encoding="utf-8") as file:
            file.write(f'[[run]]\nname = "后来的"\nhome = {json.dumps(str(self.home / "gone"))}\nrun = "r9"\noperator = "local-user"\nnature = "真实"\n')
        found = facts()
        self.assertIn("1/2 条有效", found["why"])
        self.assertTrue(any("读不出" in entry["why"] and entry["result"] == "none" for entry in found["proof"]))

    def test_other_runs_and_other_people_stay_out(self):
        """没有登记的运行不进网页。登记错操作者的读不出来，不给内容。"""
        evidence = self.read()
        others = {item["id"] for item in board.ledger.read(self.home, "r2", "local-user")["requests"]}
        shown = json.dumps(evidence.runs[0]["case"], ensure_ascii=False)
        self.assertTrue(others)
        self.assertFalse([key for key in others if key in shown], "别的运行没有串进来")
        denied = self.read(operator="someone-else")
        self.assertEqual((denied.runs, len(denied.broken)), ([], 1))
        self.assertNotIn(self.commission["text"], json.dumps(denied.broken, ensure_ascii=False))

    def opened(self, **changes):
        run, = self.read(**changes).runs
        return run["case"]

    def test_the_matrix_is_the_plan_followed_row_by_row(self):
        """探索矩阵的行就是计划的行，一行不多一行不少；同一行往下对得到请求、原返、方案、图和清单。"""
        case = self.opened()
        self.assertEqual([line["row"] for line in case["sheet"]], case["plan"]["rows"])
        self.assertTrue(case["sheet"])
        for line in case["sheet"]:
            self.assertEqual([step["name"] for step in line["chain"]], ["组包", "附件", "实发", "可证实收", "原返", "方案", "图", "清单"])
            for name in line["candidates"]:
                self.assertIn(case["candidates"][name]["request_id"], line["requests"])
        self.assertEqual({name for line in case["sheet"] for name in line["candidates"]}, set(case["candidates"]))
        self.assertEqual(case["own"]["成表"]["text"].split("成表 ")[1], f"{len(case['plan']['rows'])} 格")

    def test_the_matrix_marks_the_very_step_that_was_lost(self):
        """清单读不到，只有清单那一步写说不清，前面各步照旧，不写成没有列入。"""
        steps = lambda case: {step["name"]: step["state"] for step in next(line for line in case["sheet"] if line["candidates"])["chain"]}
        before = steps(self.opened())
        self.hidden("rehearsal-delivery")
        after = steps(self.opened())
        self.assertEqual(after["清单"], "unknown")
        self.assertEqual({**before, "清单": 0}, {**after, "清单": 0})

    def test_a_reassigned_row_shows_the_task_in_force(self):
        """改派生效后，那一行是新任务，并写明原来是哪项；改派记录读不到，写说不清，不照旧任务报。"""
        plan = {"rows": [{"batch": "b1", "opportunity": "o1", "task_id": "T1"}, {"batch": "b1", "opportunity": "o2", "task_id": "T2"}], "tasks": [{"id": "T1"}, {"id": "T2"}, {"id": "T3"}], "unselected": [{"task_id": "T3", "reason": "名额不够"}]}
        now = cases.ledger.current(plan, {"b1/o1": {"task": {"id": "T3"}}, "b1/o2": None})
        self.assertEqual((now["rows"][0]["task_id"], now["rows"][0]["replaces"], now["unselected"]), ("T3", "T1", []))
        self.assertIn("说不清", now["rows"][1]["unsure"])
        self.assertEqual(plan["rows"][0]["task_id"], "T1", "封存的计划没有改")

    def test_the_adaptation_must_be_the_one_that_made_the_matrix(self):
        """登记的那次适配用的是另一份委托，或同一份委托另做了一次、写出的矩阵不同：不拿来展示，写明原因。说不清写未知。对得上的，每条资料归到一种去向，合起来不多不少。"""
        usage = {"commission_ref": "same", "matrix": "m1", "table": {"entries": [{"id": "V1", "use": "open"}, {"id": "V2", "use": "none"}], "variables": [{"id": "x", "basis": ["V1"]}]}}
        with mock.patch.object(cases.ledger, "records", lambda *_: [{"kind": "usage", "ref": "u"}]), mock.patch.object(cases.ledger, "Originals", lambda _: mock.Mock(json=lambda ref: usage)):
            self.assertNotIn("entries", cases.adapted(self.home, "p1", "local-user", "other", "m1"))
            self.assertIn("不是这次运行用的那一份", cases.adapted(self.home, "p1", "local-user", "same", "m2")["why"])
            self.assertIn("说不清", cases.adapted(self.home, "p1", "local-user", "same")["why"])
            seen = cases.adapted(self.home, "p1", "local-user", "same", "m1")
            usage.pop("matrix")
            self.assertIn("说不清", cases.adapted(self.home, "p1", "local-user", "same", "m1")["why"], "没有记、又拼不出来")
        self.assertEqual(len(seen["entries"]), 2)
        case = self.opened()
        self.assertNotIn("专业去向", case["own"], "没有登记适配，写未知，不编")
        self.assertIn("2 条专业资料：打开 1，这次用不上 1。1 个变量", cases.own({**case, "adapted": seen})["专业去向"]["text"])

    def test_each_kind_of_material_signs_only_for_itself(self):
        """合成、原版、候选分开数，候选走通不算专业效果，也不算采用。对不上适配的运行一样也不算。"""
        run = lambda no, told, **adapted: {"no": no, "nature": "可控", "case": {"adapted": {"declared": told, **adapted}, "plan": {"rows": [1, 2]}, "requests": [{"visibility": "confirmed"}, {"visibility": None}]}}
        draft = {"confirmed": {"stand_in": False, "draft": True}}
        told = {item["name"]: item for item in cases.standings([run("s", {"confirmed": {"stand_in": True}}), run("d", draft), run("x", draft, why="对不上")], [{"kind": "用户决定"}])}
        self.assertEqual({name: item["state"] for name, item in told.items()}, {
            "合成声明的工程验证": "part", "原版 PCM 验证": "none", "候选版 PCM 接入验证": "part", "真实专业效果": "none", "正式采用": "none"})
        self.assertEqual(told["候选版 PCM 接入验证"]["text"], "d（可控）派 2 行，可证实收 1 份")
        self.assertEqual(cases.standings([], [{"kind": "用户决定", "adopts": "1.3.2"}])[-1]["state"], "pass")

    def test_a_lost_or_altered_original_is_told(self):
        """图的原件被换过：不拿它展示，版本那一项记为不符。"""
        run, = self.read().runs
        name = run["case"]["delivery"]["list"][0]
        ref = next(iter(run["case"]["candidates"][name]["listed"][-1]["images"].values()))
        (self.home / "originals" / ref).chmod(0o644)
        (self.home / "originals" / ref).write_bytes(b"x")
        run, = self.read().runs
        self.assertEqual((run["facts"]["version"]["result"], ref in run["case"]["files"]), ("fail", False))


class PageTest(unittest.TestCase):
    def test_every_indicator_points_at_something_real(self):
        """依据的用例和代码都确实存在，节点、主线和下游都对得上。没有手工填的结论。"""
        plan = tomllib.loads((HERE / "indicators.toml").read_text(encoding="utf-8"))
        files, nodes = board.working_files(ROOT), {node["id"] for node in plan["node"]}
        self.assertEqual(len(nodes), 13)
        self.assertEqual(len({item["id"] for item in plan["indicator"]}), len(plan["indicator"]))
        for item in plan["indicator"]:
            with self.subTest(item["id"]):
                self.assertFalse({"state", "color", "pass", "result"} & set(item), "不许手工写状态")
                self.assertIn(item["node"], nodes)
                self.assertLessEqual(set(item.get("down", [])), nodes)
                self.assertLessEqual({str(line) for line in item["lines"]}, set(plan["lines"]))
                self.assertTrue(item["expect"] and item["clause"])
                for name in item.get("code", []):
                    self.assertTrue(board.concerning(files, [name]), name)
                for name in item.get("tests", []):
                    group, module, *_ = name.split(".")
                    self.assertTrue("*" in module or f"tests/{group}/{module}.py" in files, name)
        self.assertEqual({str(line) for item in plan["indicator"] for line in item["lines"]}, set(plan["lines"]), "六条主线都有指标")
        self.assertEqual({item["node"] for item in plan["indicator"]}, nodes, "十三个节点都有指标")
        # 风险和路径只是换个问法看这些指标：指得到真的指标和节点，自己不带结论。
        self.assertEqual(([item["id"] for item in plan["risk"]], len(plan["path"])), ([f"{n:02}" for n in range(1, 13)], 9))
        for item in (*plan["risk"], *plan["path"]):
            with self.subTest(item["name"]):
                self.assertLessEqual(set(item["items"]), {one["id"] for one in plan["indicator"]})
                self.assertLessEqual(set(item.get("nodes", [])), nodes)
                self.assertLessEqual(set(item), {"id", "name", "ask", "nodes", "items"})

    def misplaced(self, plan):
        """每项指标恰好归一个单元，编号的前两位就是它的节点。返回归错的。"""
        homes = lambda item: [unit["id"] for unit in plan["unit"] if item["node"] in unit["nodes"]]
        return [item["id"] for item in plan["indicator"] if len(homes(item)) != 1 or item["id"][:2] != item["node"]]

    def test_ten_units_hold_every_indicator_once(self):
        plan = board.definitions()
        units = {unit["id"]: unit["nodes"] for unit in plan["unit"]}
        self.assertEqual(list(units), [*(f"M{n}" for n in range(1, 11)), "13"])
        self.assertEqual(sorted(node for nodes in units.values() for node in nodes), [f"{n:02}" for n in range(1, 14)], "十三个节点各归一处")
        self.assertEqual((units["M3"], units["M5"], units["13"]), (["03", "04"], ["06", "07"], ["13"]))
        self.assertEqual(self.misplaced(plan), [])
        old = [item for item in plan["indicator"] if "since" not in item]
        self.assertEqual((sum(item["node"] != "13" for item in old), sum(item["node"] == "13" for item in old)), (70, 5), "原有的一项没有少，也没有重")
        for item in plan["indicator"]:
            if "since" in item:
                self.assertFalse({"later"} & set(item), item["id"])
        wrong = json.loads(json.dumps(plan))
        wrong["indicator"][0]["node"] = "05"
        self.assertEqual(self.misplaced(wrong), [plan["indicator"][0]["id"]], "错挂一个，抓得到")

    def test_the_five_blocks_keep_their_numbers(self):
        plan = board.definitions()
        nodes, units = {item["id"]: item["node"] for item in plan["indicator"]}, {unit["id"]: unit["nodes"] for unit in plan["unit"]}
        self.assertEqual(([block["mark"] for block in plan["block"]], len({block["cause"] for block in plan["block"]})), (list("①②③④⑤"), 3))
        for block in plan["block"]:
            self.assertFalse({"state", "result", "closed"} & set(block), "修没修好只看证据，不在这里写")
            self.assertLessEqual(set(block["units"]), set(units))
            for item in block["items"]:
                self.assertTrue(any(nodes[item] in units[unit] for unit in block["units"]), item)

    def test_private_places_are_refused(self):
        """证据和网页放在代码仓库里就不写。"""
        self.assertEqual(board.main(["--evidence", str(ROOT / "build")]), 2)

    def test_the_main_project_does_not_know_the_board(self):
        """源码、用例和统一检查都不提到工作台，拿掉它什么都不少。"""
        for folder in ("src", "tests"):
            for path in (ROOT / folder).rglob("*.py"):
                self.assertNotIn("tools/board", path.read_text(encoding="utf-8"), path)
        self.assertNotIn("board", (ROOT / "tools" / "check.py").read_text(encoding="utf-8").replace("tools/board/README.md", ""))


class AcceptedTest(unittest.TestCase):
    """M1 验收的结果原样收进来。旧判据写的、依据变过的、只看公开案例的和没有的，都不会被当成现在通过。"""

    def setUp(self):
        place = tempfile.TemporaryDirectory()
        self.addCleanup(place.cleanup)
        self.root, self.folder, self.private = (Path(place.name) / name for name in ("code", "evidence", "private"))
        (self.root / "build").mkdir(parents=True)
        self.private.mkdir()
        # 这里只看收哪一份、算不算数。逐格显示由 tests/m1 用真的页面脚本和浏览器核。
        self.addCleanup(setattr, board.m1, "sheets", board.m1.sheets)
        board.m1.sheets = lambda result: {"tables": [], "cases": []}
        (self.private / "cases.json").write_text('{"cases": []}', encoding="utf-8")

    def put(self, at=1.0, public=False, **more):
        spec = board.m1.read(board.m1.CASES / "acceptance.json")
        files = board.m1.basis() | ({} if public else board.m1.stock(self.private, spec)["files"] | {"独立复验": board.m1.reviewed(self.private)["ref"]})
        made = {"schema": board.m1.SCHEMA, "own": "lack", "review": {"state": "lack"}, "needs": {}, "lost": [], "at": at, "public": public, "evidence": str(self.private), "commit": "abcdef1", "changed": [], "mark": "m", "files": files, "tests": {}, "A": "pass", **more}
        (self.root / "build" / ("m1-public.json" if public else "m1.json")).write_text(json.dumps(made), encoding="utf-8")
        return board.accepted(self.root, self.folder)

    def test_nothing_run_is_nothing_passed(self):
        self.assertIsNone(board.accepted(self.root, self.folder))

    def test_public_cases_alone_are_not_the_conclusion(self):
        self.assertIsNone(self.put(public=True))
        found = self.put(at=2.0, A="lack")
        self.assertEqual((found["A"], found["public_only"]["A"]), ("lack", "pass"))

    def test_what_was_run_on_other_code_is_marked_old(self):
        self.assertTrue(self.put()["fresh"])
        found = self.put(at=2.0, files={"src/studio/accept.py": "旧"})
        self.assertFalse(found["fresh"])
        self.assertIn("src/studio/accept.py", found["moved"])

    def test_a_private_paper_that_changed_makes_it_old_and_putting_it_back_restores(self):
        self.assertTrue(self.put()["fresh"])
        kept = (self.private / "cases.json").read_bytes()
        (self.private / "cases.json").write_text('{"cases": [], "x": 1}', encoding="utf-8")
        found = board.accepted(self.root, self.folder)
        self.assertEqual((found["fresh"], found["moved"]), (False, ["私有/cases.json"]))
        (self.private / "cases.json").unlink()
        self.assertFalse(board.accepted(self.root, self.folder)["fresh"])
        (self.private / "cases.json").write_bytes(kept)
        self.assertTrue(board.accepted(self.root, self.folder)["fresh"])

    def test_the_former_rule_s_pass_is_withdrawn(self):
        """旧判据写的通过只留在历次里，不显示成结论。"""
        found = self.put(schema="m1/1")
        self.assertEqual((found["withdrawn"], found["fresh"], "metrics" in found), (True, False, False))
        found = self.put(at=90000.0, A="lack")
        self.assertEqual((found["withdrawn"], found["A"], [item["withdrawn"] for item in found["past"]]), (False, "lack", [False, True]))

    def test_a_late_old_result_does_not_take_the_place(self):
        """后来的已经收下，更早的那一份才送到，只进历次。"""
        self.put(at=90000.0, A="fail", mark="n")
        found = self.put(at=2.0, mark="m")
        self.assertEqual((found["mark"], found["A"], [item["mark"] for item in found["past"]]), ("n", "fail", ["n", "m"]))

    def test_a_result_cut_short_is_skipped_and_named(self):
        self.put(mark="m")
        (self.root / "build" / "m1.json").write_text('{"schema": "m1/3", "at": 9', encoding="utf-8")
        found = board.accepted(self.root, self.folder)
        self.assertEqual((found["mark"], found["fresh"], found["unread"]), ("m", True, ["m1.json"]))

        self.assertIn("当前结果不可核", found["standing"])
        self.assertTrue(found["interrupted"])
        self.assertFalse(self.put(at=2.0)["interrupted"])

    def test_the_standing_line_follows_what_is_there(self):
        """首页那一句跟着证据变：撤掉一件就写失效，放回来就恢复。"""
        said = self.put()["standing"]
        self.assertIn("A 通过", said)
        (self.private / "cases.json").write_text("{", encoding="utf-8")
        found = board.accepted(self.root, self.folder)
        self.assertTrue(not found["fresh"] and "已失效" in found["standing"], found["standing"])
        (self.private / "cases.json").write_text('{"cases": []}', encoding="utf-8")
        self.assertEqual(board.accepted(self.root, self.folder)["standing"], said)

    def test_the_latest_is_shown_and_a_failure_stays_a_failure(self):
        self.put()
        found = self.put(at=90000.0, A="fail", mark="n")
        self.assertEqual((found["A"], found["mark"], found["times"]), ("fail", "n", 2))


if __name__ == "__main__":
    os.chdir(ROOT)
    unittest.main()
