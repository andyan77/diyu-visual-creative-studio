"""可上传摘要的验收：字段、私有标记、两端一致、发布先后，以及在真浏览器里点一遍。全部用隔离样例，不联网。

运行：uv run --no-cache --offline --no-project --python 3.12 tools/board/test_share.py
浏览器那几条要一个 Chromium，用环境变量 BOARD_BROWSER 指明；没有就跳过，并说明没有验过。
"""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

import test_board
from test_board import A, B, ROOT, BoardCase, RunTest, board

import share  # noqa: E402  test_board 已把工作台目录放进路径
import tomllib

REAL = tomllib.loads((Path(__file__).resolve().parent / "indicators.toml").read_text(encoding="utf-8"))
MARK = "隔离标记第七号仓库的秘密原文"


def shown(folder: Path) -> dict:
    """从待发页里读回它带的数据，和看的人拿到的一样。"""
    return json.loads(re.search(r'id="data">(.*?)</script>', (folder / "待发.html").read_text(encoding="utf-8"), re.S).group(1))


class SummaryTest(BoardCase):
    def setUp(self):
        super().setUp()
        self.out = self.kept.parent / "share"
        self.consent = {"fields": share.contract(), "quote": "同意"}
        self.risks, self.faults = {"risk": [], "path": []}, {}

    def produced(self, consent=None):
        self.states()
        named = [{**{name: f"节点{number}的{name}" for name in ("name", "ask", "owner", "input", "work", "context", "output")}, "id": number, "next": []} for number in ("01", "02", "03", "07", "13")]
        self.now["plan"] = {**self.now["plan"], "node": named, "layers": REAL["layers"], "lines": REAL["lines"]}
        self.now["plan"] |= self.risks
        self.now["plan"]["indicator"] = [{**item, **({"fault": self.faults[item["id"]]} if item["id"] in self.faults else {})} for item in self.now["plan"]["indicator"]]
        return share.produce(self.now, self.out, consent, self.repo)

    def test_the_risk_view_travels_with_the_page_not_in_the_summary(self):
        """风险问什么、看哪几项是公开的固定说明，写在页面里；摘要数据里没有它，字段名单不变。"""
        self.risks = {"risk": [{"id": "01", "name": "矩阵边界", "ask": "问一句", "nodes": ["01"], "items": ["a"]}], "path": []}
        self.checked()
        self.produced()
        self.assertIn("矩阵边界", (self.out / "待发.html").read_text(encoding="utf-8"))
        self.assertNotIn("矩阵边界", json.dumps(shown(self.out), ensure_ascii=False))
        self.assertLessEqual(share.paths(shown(self.out)["now"]), share.FIELDS)

    def test_the_units_travel_with_the_page_and_add_no_field(self):
        """单元和阻断的说明只随模板走。获准的字段名单和用户同意时的指纹一样，一个都没有多。"""
        self.assertEqual(share.contract(), "8de281be0e")
        self.risks = {"unit": REAL["unit"], "block": REAL["block"]}
        self.produced()
        text, page = (self.out / "summary.json").read_text(encoding="utf-8"), (self.out / "待发.html").read_text(encoding="utf-8")
        for unit in REAL["unit"]:
            self.assertNotIn(unit["give"], text)
            self.assertIn(unit["give"], page)

    def test_both_ends_show_the_same_thing(self):
        """同一次计算的每项状态、理由和数目，待发页与本机逐项相同；预期另由样例的事实推出，不取自程序。"""
        approved = self.commit("second")
        self.recorded("独立审查", approved)
        self.checked(b="fail")
        self.produced()
        told = shown(self.out)["now"]
        local = self.now["views"][-1]["found"]
        self.assertEqual({key: value["state"] for key, value in told["views"][-1]["found"].items()}, {key: value["state"] for key, value in local.items()})
        self.assertEqual(told["views"][-1]["found"]["a"]["state"], "pass", "用例通过，又经过独立审查")
        self.assertEqual(told["views"][-1]["found"]["b"]["state"], "fail", "用例实测不符")
        self.assertEqual(sum(told["counts"].values()), len(local))
        self.assertEqual(told["found"]["b"]["proof"][0]["count"], {"fail": 1})
        self.assertEqual(told["found"]["b"]["proof"][0]["cases"], [B])

    def test_words_written_by_hand_stay_unless_marked(self):
        self.sources += f'[[work]]\nid = 1\nname = "工作{MARK}"\nstage = "进行中"\nnow = "{MARK}"\nnext = ""\n[[track]]\nname = "主工程"\nshare = true\nnow = "可以说的进展"\n'
        self.checked()
        self.assertEqual(self.produced()["action"], "held")
        told = shown(self.out)["now"]
        self.assertEqual((told["works"][0]["name"], told["works"][0]["now"], told["tracks"][0]["now"]), (share.HELD, share.HELD, "可以说的进展"))
        self.assertNotIn(MARK, (self.out / "待发.html").read_text(encoding="utf-8"))

    def test_anything_unsure_takes_the_page_down_and_leaves_the_local_one(self):
        """标了可上传，内容却和审查原文相同，或带路径、邮箱：撤下待发页，本机照样出。"""
        self.recorded("独立审查", self.commit("second"), quote=MARK, text=f"结论：{MARK}")
        self.checked()
        self.assertEqual(self.produced()["action"], "held")
        # 样例拼起来才成形：仓库里不留路径、邮箱和密钥的样子，公开检查照常把关。
        for words in (f"审查说{MARK}", "见 /" + "home/someone/x", "写信给 a.b" + "@example.com", "sk" + "-abcdefghijklmnop"):
            with self.subTest(words):
                kept, self.sources = self.sources, self.sources + f'[[track]]\nname = "主工程"\nshare = true\nnow = "{words}"\n'
                found = self.produced()
                self.assertEqual((found["action"], (self.out / "待发.html").exists(), (self.out / "预览.html").exists()), ("refused", False, False), found)
                self.assertTrue(self.now["views"][-1]["found"], "本机结果照常")
                self.sources = kept
        self.assertEqual(self.produced()["action"], "held", "改掉以后又能出页")

    def test_a_file_name_in_the_repository_is_public_the_words_around_it_are_not(self):
        """报错原文带着仓库里的文件名：写“改过这个文件”照样能出页，报错里别的字仍然拦下。"""
        name = (self.repo / "tests" / "studio" / "test_something_long.py")
        name.parent.mkdir(parents=True, exist_ok=True)
        name.write_text("", encoding="utf-8")
        board.git(self.repo, "add", str(name.relative_to(self.repo)))
        kept, private = self.sources, share.private
        with mock.patch.object(share, "private", lambda content: [*private(content), f"File tests/studio/{name.name}, line 81, 断言里写着客户说这件大衣的腰带以后都不再配了"]):
            for words, action in ((f"之后改过 tests/studio/{name.name}", "held"), ("有人引了客户说这件大衣的腰带以后都不再配了这句", "refused")):
                with self.subTest(words):
                    self.sources = kept + f'[[track]]\nname = "主工程"\nshare = true\nnow = "{words}"\n'
                    self.assertEqual(self.produced()["action"], action)

    def test_a_field_nobody_approved_is_refused(self):
        self.checked()
        self.states()
        summary = share.summarize(self.now)
        self.assertLessEqual(share.paths(summary), share.FIELDS)
        with self.assertRaisesRegex(share.Unsafe, "名单外的字段 detail"):
            share.inspect("", {**summary, "detail": "多出来的"}, self.now, "")

    def test_what_may_be_sent_and_when(self):
        """没有同意不发；相同内容不重发；旧的不盖新的；没核对过就先核对；说没发成的，旧页算停在上一版。"""
        self.checked()
        self.assertEqual(self.produced()["action"], "held")
        self.assertEqual(self.produced({**self.consent, "revoked": "2026-12-28"})["action"], "held")
        self.assertEqual(self.produced({**self.consent, "fields": "别的名单"})["action"], "held")
        first = self.produced(self.consent)
        self.assertEqual(first["action"], "send")
        page, old = (self.out / "待发.html").read_text(encoding="utf-8"), json.loads((self.out / "summary.json").read_text(encoding="utf-8"))
        outlet = share.Outlet(self.out)
        outlet.sent(old, "https://claude.ai/artifact/x")
        self.assertEqual(self.produced(self.consent)["action"], "verify", "结果未知，不接着发")
        self.assertEqual(share.Outlet(self.out).confirm(page.replace(old["snapshot"], "0000000000")), "unknown", "回读不是这一版")
        self.assertEqual(share.Outlet(self.out).confirm("<html>打不开</html>"), "unknown")
        self.assertEqual(share.Outlet(self.out).confirm(page), "confirmed")
        again = self.produced(self.consent)
        self.assertEqual((again["action"], again["snapshot"], again["pending"]), ("same", first["snapshot"], []), "内容相同，换个时候算也是同一个快照")
        self.checked(a="fail")
        newer = self.produced(self.consent)
        self.assertEqual((newer["action"], newer["pending"]), ("send", ["a", "worth"]))
        now = json.loads((self.out / "summary.json").read_text(encoding="utf-8"))
        outlet = share.Outlet(self.out)
        with self.assertRaises(share.Unsafe):
            outlet.sent(now, "https://claude.ai/artifact/other")
        outlet.sent(now, "https://claude.ai/artifact/x")
        outlet.failed()
        self.assertEqual(share.Outlet(self.out).confirmed()["id"], first["snapshot"], "没发成，旧页还是上一版")
        self.assertEqual(self.produced(self.consent)["action"], "send")
        outlet = share.Outlet(self.out)
        outlet.sent(now, "https://claude.ai/artifact/x")
        self.assertEqual(outlet.confirm((self.out / "待发.html").read_text(encoding="utf-8").replace(str(json.loads((self.out / "summary.json").read_text())["made"]), str(now["made"]))), "confirmed")
        self.assertEqual(share.Outlet(self.out).decide(old, self.consent)[0], "stale", "晚到的旧快照盖不回去")

    def sent_now(self):
        """把现在这一份发出去，并核对过。"""
        self.assertEqual(self.produced(self.consent)["action"], "send")
        share.Outlet(self.out).sent(json.loads((self.out / "summary.json").read_text(encoding="utf-8")), "https://claude.ai/artifact/x")
        self.assertEqual(share.Outlet(self.out).confirm((self.out / "待发.html").read_text(encoding="utf-8")), "confirmed")

    def test_an_older_checkout_rebuilt_later_cannot_take_the_page_back(self):
        """新版发出以后，旧检出晚些时候重建，或者载入更早的证据，都不能盖回去。同一版补了证据照常能发。"""
        self.checked()
        old = self.git("rev-parse", "HEAD")
        self.commit("newer")
        self.checked()
        self.sent_now()
        kept = {path: path.read_bytes() for path in self.kept.rglob("*") if path.is_file()}
        self.checked(a="fail")
        self.sent_now()
        extra = [path for path in self.kept.rglob("*") if path.is_file() and path not in kept]
        held = {path: path.read_bytes() for path in extra}
        for path in extra:
            path.unlink()
        self.assertEqual(self.produced(self.consent)["action"], "stale", "同一版，证据却更早")
        for path, text in held.items():
            path.write_bytes(text)
        self.assertEqual(self.produced(self.consent)["action"], "same")
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD")
        self.git("checkout", "-q", old)
        self.assertEqual(self.produced(self.consent)["action"], "stale", "旧检出后来才重建")
        self.git("checkout", "-q", branch)
        self.commit("newest")
        self.assertEqual(self.produced(self.consent)["action"], "send")

    def test_the_parent_committed_in_the_same_second_cannot_take_the_page_back(self):
        """提交时间分不出先后的父子两版：认谁从谁接着提交，不看时间。互不相承又同一秒的，分不清就留着已发布的；确实更晚的可以发。"""
        self.checked()
        old, stem = self.git("rev-parse", "HEAD"), self.git("rev-parse", "--abbrev-ref", "HEAD")
        self.clock -= 10
        same = self.clock + 10
        self.commit("child")
        self.git("commit", "-q", "--amend", "--allow-empty", "-m", "child", committed=float(self.git("show", "-s", "--format=%ct", old)))
        self.clock = same + 10
        self.sent_now()
        self.git("checkout", "-q", old)
        found = self.produced(self.consent)
        self.assertEqual(found["action"], "stale", found["why"])
        self.assertIn("之前的", found["why"])
        self.git("checkout", "-q", "-b", "side", old)
        self.git("commit", "-q", "--allow-empty", "-m", "side", committed=float(self.git("show", "-s", "--format=%ct", stem)))
        found = self.produced(self.consent)
        self.assertEqual(found["action"], "stale", found["why"])
        self.assertIn("分不清先后", found["why"])
        self.git("commit", "-q", "--allow-empty", "-m", "later", committed=self.clock + 100)
        self.assertEqual(self.produced(self.consent)["action"], "send", "互不相承但确实更晚，如合并时压成了一条")

    def test_newer_notes_do_not_make_up_for_a_lost_check(self):
        """同一版里没过的那次检查不见了，另有一条更晚的记录：最晚的时刻没有变早，也不能把没过盖成待审。放回去就相同，真正新增的照发。"""
        self.checked()
        self.checked(a="fail")
        bad = self.kept / "checks" / f"{int(self.clock)}.json"
        self.recorded("作者自验", self.git("rev-parse", "HEAD"))
        self.sent_now()
        text = bad.read_bytes()
        bad.unlink()
        found = self.produced(self.consent)
        self.assertEqual((found["action"], self.now["views"][-1]["found"]["a"]["state"]), ("stale", "part"))
        self.assertIn(f"检查 {bad.stem}", found["why"])
        self.commit("newer code, still without it")
        self.assertEqual(self.produced(self.consent)["action"], "stale", "换了新提交，丢了的证据还是丢了")
        bad.write_bytes(text)
        self.assertEqual(self.produced(self.consent)["action"], "send")

    def test_a_result_written_over_is_a_lost_one(self):
        """登记的审查结论从没通过改成通过，不当成同一条。另登记一次新的复核才算。"""
        self.checked()
        self.recorded("独立审查", self.git("rev-parse", "HEAD"), result="fail")
        self.sent_now()
        was = self.sources
        self.sources = was.replace('result = "fail"', 'result = "pass"')
        self.assertEqual(self.produced(self.consent)["action"], "stale")
        self.sources = was
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.assertEqual(self.produced(self.consent)["action"], "send")

    def test_a_past_snapshot_can_be_looked_up(self):
        self.checked()
        first = self.produced()["snapshot"]
        self.checked(a="fail")
        kept = {item["id"]: item["states"]["a"][0] for item in self.produced()["snapshots"]}
        self.assertEqual((len(kept), kept[first]), (2, "part"))

    def test_only_more_delivered_counts_as_better(self):
        """搜索多了、实交没多，不算整体增益。委托或上限不同不比。"""
        def run(no, planned, given, group="g", continues=False, shown="p"):
            return {"no": no, "continues": continues, "group": group, "shown": shown, "funnel": {"可选任务": 9, "排上": planned, "成方案": planned, "有真图": planned, "合格": planned, "实际交出": given}}
        self.assertEqual(share.gain(run("R1", 3, 2), run("R2", 6, 2))["verdict"], "没有整体增益")
        self.assertEqual(share.gain(run("R1", 3, 2), run("R2", 3, 3))["verdict"], "实际交出多了")
        self.assertEqual(share.gain(run("R1", 3, 2), run("R2", 6, 5, "h"))["verdict"], "不可比")
        self.assertEqual(share.gain(run("R1", 3, 2), run("R2", 3, 3, continues=True))["verdict"], "不可比", "接续带着前一次的成果")
        self.assertEqual(share.gain(run("R1", 3, 2), run("R2", 3, 3, shown="q"))["verdict"], "不可比", "只是清单放宽了名额")
        self.assertIn("是不是实质不同没有核", share.gain(run("R1", 3, 2), run("R2", 3, 3))["why"])


class NodeTest(BoardCase):
    """用真的指标定义，检查结果是造的。"""

    def told(self, wrong=()):
        self.clock += 10
        names = {name for item in REAL["indicator"] for name in item.get("tests", [])}
        tests = {name.replace("*", "test_x"): ["fail" if any(name.startswith(each) for each in wrong) else "pass", ""] for name in names}
        head = {"commit": board.git(ROOT, "rev-parse", "HEAD").strip(), "committed": 0.0, "changed": False, "at": time.time(), "files": board.working_files(ROOT), "known": board.symbols(ROOT)}
        (self.kept / "checks" / f"{int(self.clock)}.json").write_text(json.dumps({
            "schema": "check/1", "at": self.clock, "commit": head["commit"], "changed": [], "steps": [], "files": head["files"], "tests": tests}), encoding="utf-8")
        (self.kept / "sources.toml").write_text("", encoding="utf-8")
        content = board.build(board.Evidence(self.kept, ROOT), REAL, head)
        out = self.kept.parent / "share"
        self.assertEqual(share.produce(content, out)["action"], "held")
        return content["views"][-1]["found"], shown(out)["now"]["views"][-1]["found"]

    def test_a_broken_link_shows_red_beside_a_condition_that_arrived(self):
        """节点 06：有效条件已送达成立，失效关系已隔离失败。后者两端都要显红，前者不受牵连。"""
        item = next(item for item in REAL["indicator"] if item["id"] == "06-2")
        other = next(item for item in REAL["indicator"] if item["id"] == "06-1")
        self.assertFalse(set(item["tests"]) & set(other["tests"]), "两项各有各的用例")
        for found in self.told(item["tests"]):
            self.assertEqual((found["06-1"]["state"], found["06-2"]["state"]), ("part", "fail"), found["06-1"])

    def test_one_scheme_fitting_both_still_leaves_one_short(self):
        """节点 11：甲乙各要一份，只有一份两样都行，真的主工程仍说缺 1 份，换次序不变；这条用例一坏，11-1 两端都红。"""
        code = ("import sys; sys.path[:0]=['src','tests/cie']; from test_owed import BOTH, board; from cie.state import owing\n"
                "for want in (BOTH, BOTH[::-1]):\n f=board(('e2','e2'),('e1','e1'),want); print(sum(d.short for d in owing(f.follow().state, f.plan.wanted)))")
        told = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(told.stdout.split(), ["1", "1"], told.stderr)
        item = next(item for item in REAL["indicator"] if item["id"] == "11-1")
        for found in self.told(item["tests"]):
            self.assertEqual(found["11-1"]["state"], "fail")


class PrivateRunTest(RunTest):
    """真的走一遍可控运行。运行名、说明、委托、方案、收发全文都不许出现在待发页里。"""
    test_one_case_from_the_brief_to_delivery = test_other_runs_and_other_people_stay_out = test_a_lost_or_altered_original_is_told = None

    def test_nothing_private_leaves(self):
        evidence = self.read(name=f"运行{MARK}", note=MARK)
        head = {"commit": board.git(ROOT, "rev-parse", "HEAD").strip(), "committed": 0.0, "changed": False, "at": time.time(), "files": board.working_files(ROOT), "known": board.symbols(ROOT)}
        content = board.build(evidence, REAL, head)
        self.assertEqual(share.produce(content, self.kept / "share")["action"], "held")
        text = (self.kept / "share" / "待发.html").read_text(encoding="utf-8") + (self.kept / "share" / "summary.json").read_text(encoding="utf-8")
        case, = content["cases"]
        originals = [MARK, case["commission"]["text"], str(self.home), *(item["proposal"] for item in case["candidates"].values()), *(item["text"] for item in case["plan"]["tasks"].values())]
        self.assertTrue(all(originals))
        self.assertEqual([part[:20] for part in originals if part in text], [])
        run, = shown(self.kept / "share")["now"]["runs"]
        self.assertEqual({key for key in case["stages"]}, {item["id"] for item in run["things"]})
        listed = [item for item in run["things"] if item["mark"] == "已列入清单"]
        self.assertEqual((len(listed), run["funnel"]["实际交出"]), (len(case["delivery"]["list"]),) * 2)
        for item in listed:
            self.assertEqual(item["have"], [True] * 12, "交出的方案，从委托到同版 CEA 每一步都有原件")


class LedgerTest(RunTest):
    """同一提交、同一运行，账本走到不同的地方。用真的可控运行，旧账本是中途抄下来的一份。"""
    for _name in [name for name in dir(RunTest) if name.startswith("test_")]:
        locals()[_name] = None
    del _name

    def setUp(self):
        super().setUp()
        self.out, self.consent = self.kept / "share", {"fields": share.contract(), "quote": "同意"}
        self.git = lambda *words: board.git(ROOT, *words).strip()
        self.early = self.copy()
        self.now.deliver("r1", policy={"total": 1}, stand_in=True)
        self.settle()

    def copy(self):
        """把现在的运行数据另抄一份，之后各走各的。"""
        kept = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, kept)
        return shutil.copytree(self.home, kept / "home")

    def produced(self, home=None, **more):
        """拿某一份账本重建一次。重建得越晚，时刻越大。"""
        head = {"commit": self.git("rev-parse", "HEAD"), "committed": 0.0, "changed": False, "at": time.time(), "files": board.working_files(ROOT), "known": board.symbols(ROOT)}
        content = board.build(self.read(home=str(home or self.home), **more), REAL, head)
        return share.produce(content, self.out, self.consent)

    def sent_now(self, home=None):
        self.assertEqual(self.produced(home)["action"], "send")
        share.Outlet(self.out).sent(json.loads((self.out / "summary.json").read_text(encoding="utf-8")), "https://claude.ai/artifact/x")
        self.assertEqual(share.Outlet(self.out).confirm((self.out / "待发.html").read_text(encoding="utf-8")), "confirmed")

    def test_an_older_ledger_of_the_same_run_cannot_take_the_page_back(self):
        """提交相同、运行相同，旧账本晚些重建：拦下，说清各到第几步。反过来，从旧的走到新的照常能发。"""
        self.sent_now(self.early)
        self.sent_now()
        found = self.produced(self.early)
        self.assertEqual(found["action"], "stale", found["why"])
        self.assertRegex(found["why"], r"账本只到第 \d+ 步，已发布的到第 \d+ 步")
        self.assertEqual(share.main(["--share", str(self.out), "next"]), 1, "命令行说的一样")
        self.assertEqual(self.produced()["action"], "same", "换回来就是已发布的那一份")

    def test_more_progress_or_a_new_failure_goes_ahead(self):
        """同一版里账本接着往后走，能发。账本没有动、图坏了，是新证实的失败，也能发。"""
        self.sent_now()
        self.now.deliver("r1", policy={"total": 2}, stand_in=True)
        self.settle()
        self.sent_now()
        run, = self.read().runs
        self.alter(next(iter(run["case"]["candidates"][run["case"]["delivery"]["list"][0]]["listed"][-1]["images"].values())))
        found = self.produced()
        self.assertEqual(found["action"], "send", found["why"])
        self.assertIn("12-3", found["pending"])

    def test_two_ledgers_that_parted_leave_the_page_alone(self):
        """两份从同一处分开、各自往后走：分不出先后，留着已发布的。"""
        self.sent_now()
        with sqlite3.connect(self.early / "harness.sqlite3") as db:
            for number in range(200):
                db.execute("INSERT INTO events (run_id, request_id, kind, body, at) VALUES ('r1', NULL, 'recorded', ?, 1.0)", (json.dumps({"n": number}),))
        db.close()
        found = self.produced(self.early)
        self.assertEqual((found["action"], "分开走" in found["why"]), ("stale", True), found["why"])

    def test_progress_that_changes_nothing_shown_is_still_remembered(self):
        """账本往后走了、摘要一个字没变：是同一个快照，但记下走到的地方，之后夹在中间的旧账本盖不回来。"""
        self.sent_now()
        first = self.kept_ledger()
        with sqlite3.connect(self.home / "harness.sqlite3") as db:
            db.execute("INSERT INTO events (run_id, request_id, kind, body, at) VALUES ('r1', NULL, 'looked', '{}', 1.0)")
        db.close()
        self.assertEqual(self.produced()["action"], "same")
        self.assertNotEqual(self.kept_ledger(), first)
        now = self.kept_ledger()
        self.produced(self.early)
        self.assertEqual(self.kept_ledger(), now)

    def kept_ledger(self):
        outlet = share.Outlet(self.out)
        done = next(item for item in outlet.held["snapshots"] if item["id"] == outlet.confirmed()["id"])
        return [item for item in done["evidence"] if item.startswith("运行 ")]

    def test_after_an_interruption_it_goes_on_from_the_last_confirmed_one(self):
        """发到一半断了，账本又往后走：先核对上一次，核对过以后从那一份接着算差异。进度只在台账里，不进摘要。"""
        self.produced(self.early)
        page = (self.out / "待发.html").read_text(encoding="utf-8")
        share.Outlet(self.out).sent(json.loads((self.out / "summary.json").read_text(encoding="utf-8")), "https://claude.ai/artifact/x")
        self.assertEqual(self.produced()["action"], "verify")
        self.assertEqual(share.Outlet(self.out).confirm(page), "confirmed")
        found = self.produced()
        self.assertEqual((found["action"], found["done"]["id"]), ("send", shown_id(page)))
        self.assertLessEqual(share.paths(shown(self.out)["now"]), share.FIELDS)
        self.assertNotIn("第 ", json.dumps(shown(self.out)["now"]["runs"], ensure_ascii=False))

    def test_a_page_sent_before_progress_was_kept(self):
        """以前发布的只记了运行的名字：先拿线上回读到的那一页再核对一次，补上当时有多少，再比。补不上就留着。"""
        self.sent_now()
        path, page = self.out / "outlet.json", (self.out / "待发.html").read_text(encoding="utf-8")
        held = json.loads(path.read_text(encoding="utf-8"))
        held.pop("ledgers")
        for item in held["snapshots"]:
            item.pop("amounts", None)
            item["evidence"] = [name.partition("#")[0] for name in item["evidence"]]
        path.write_text(json.dumps(held, ensure_ascii=False), encoding="utf-8")
        self.now.deliver("r1", policy={"total": 2}, stand_in=True)
        self.settle()
        found = self.produced()
        self.assertEqual((found["action"], "再核对一次" in found["why"]), ("stale", True), found["why"])
        self.assertEqual(share.Outlet(self.out).confirm(page), "confirmed")
        self.assertEqual(self.produced()["action"], "send")
        short = self.copy()
        with sqlite3.connect(short / "harness.sqlite3") as db:
            db.execute("DELETE FROM requests WHERE request_id = (SELECT request_id FROM requests WHERE run_id = 'r1' ORDER BY rowid DESC LIMIT 1)")
        db.close()
        self.assertEqual(self.produced(short)["action"], "stale", "请求比已发布的少")


def shown_id(page: str) -> str:
    return json.loads(re.search(r'id="data">(.*?)</script>', page, re.S).group(1))["now"]["snapshot"]


CHROME = os.environ.get("BOARD_BROWSER")


def look(case, page: Path, profile: str, script: str, route: str, width=1280, spoil=""):
    """用真浏览器打开一页，跑一段脚本，取回它的返回值。"""
    probe, text = page.parent / "probe.html", page.read_text(encoding="utf-8")
    probe.write_text(text.replace("<title>", "<script>window.wrong=[];addEventListener('error',e=>wrong.push(e.message+' '+((e.error||{}).stack||'')));" + spoil + "</script><title>", 1).replace("</body>", "<script>addEventListener('load',async()=>{const wait=()=>new Promise(r=>setTimeout(r,60)),Q=s=>document.querySelector(s),T=()=>document.body.innerText;let r;try{r=await(async()=>{" + script + "})()}catch(e){r='出错 '+e}if(wrong.length)r='出错 '+wrong.join('；');document.documentElement.setAttribute('data-got',JSON.stringify(r))})</script></body>"), encoding="utf-8")
    done = subprocess.run([CHROME, "--headless", "--no-sandbox", "--disable-gpu", f"--user-data-dir={profile}", f"--window-size={width},900", "--virtual-time-budget=4000", "--dump-dom", f"{probe.as_uri()}#{route}"], capture_output=True, text=True, timeout=60)
    got = re.search(r'data-got="([^"]*)"', done.stdout)
    case.assertTrue(got, done.stderr[-500:])
    told = json.loads(got.group(1).replace("&quot;", '"').replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&"))
    case.assertFalse(isinstance(told, str) and told.startswith("出错"), told)
    return told


@unittest.skipUnless(CHROME, "没有指明浏览器（BOARD_BROWSER），页面上的点击没有验过")
class BrowserTest(SummaryTest):
    """在真浏览器里打开预览页点一遍。每段脚本把看到的写进 title，再取出来核。"""
    for _name in [name for name in dir(SummaryTest) if name.startswith("test_")]:
        locals()[_name] = None
    del _name

    def setUp(self):
        super().setUp()
        self.profile = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.profile.cleanup)

    def see(self, script: str, route="now", width=1280, spoil=""):
        """打开页面，跑一段脚本，取回它的返回值。同一个 profile，相当于同一台设备。"""
        return look(self, self.out / "预览.html", self.profile.name, script, route, width, spoil)

    def test_change_since_the_last_look(self):
        """首次说没有记录；点了“看过了”才记；切历史、刷新都不清掉；新快照里的失败标成自上次查看的新增失败。"""
        self.checked()
        self.produced()
        self.assertIn("这台设备还没有查看记录", self.see("return T()"))
        self.assertIn("这台设备还没有查看记录", self.see("return T()"), "只是刷新，不算看过")
        self.assertIn("记住了", self.see("Q('#seen').click();await wait();return Q('#said').innerText"))
        self.assertIn("没有变化", self.see("return T()"))
        self.checked(a="fail")
        self.produced()
        self.assertTrue(self.see("location.hash='history';await wait();Q('[data-at=\"0\"]').click();await wait();return T().includes('回到本次快照')||T().includes('正在看')"))
        told = self.see("return [Q('#base').selectedOptions[0].innerText,T()]")
        self.assertIn("自上次查看", told[0])
        self.assertIn("新增失败 2 项", told[1], "甲坏了，靠同一条用例的“好不好”也坏了")
        self.assertIn("2 项实测不符，先看这里", told[1])

    def test_without_storage_it_still_works_and_says_so(self):
        self.checked()
        self.produced()
        spoil = "Object.defineProperty(window,'localStorage',{get(){throw new Error('no')}})"
        self.assertIn("存不下查看记录", self.see("Q('#seen').click();await wait();return Q('#said').innerText", spoil=spoil))

    def test_filter_and_place_are_kept_on_the_way_back(self):
        self.checked(b="fail")
        self.produced()
        told = self.see("""const f=Q('#f-state');f.value='fail';f.dispatchEvent(new Event('change',{bubbles:true}));await wait();const n=document.querySelectorAll('#hits .item').length;
            Q('#hits .item').click();await wait();const one=T();Q('[data-return]').click();await wait();return [n,one,Q('#f-state').value,document.querySelectorAll('#hits .item').length]""", route="map")
        self.assertEqual((told[0], told[2], told[3]), (1, "fail", 1))
        self.assertIn("首次可证偏差", told[1])
        self.assertIn("还没有定位", told[1], "没有定位过的，写未知")

    def test_from_a_risk_down_to_the_evidence_and_back(self):
        """普通路径不符、开放路径通过：这项风险照样是红的，两条各报各的。点进指标看得到首次偏差，返回还在原处。
        证据变了跟着变，没有牵涉的那项风险不变；没有证据的一项不亮绿。改正以后，旧偏差只作历史列出。"""
        self.risks = {"risk": [
            {"id": "01", "name": "边界", "ask": "自然发现保住了吗", "nodes": ["01"], "items": ["a", "b"]}, {"id": "02", "name": "别的", "ask": "与甲无关", "nodes": ["02"], "items": ["b"]},
            {"id": "03", "name": "没证据", "ask": "没有证据的", "nodes": ["03"], "items": ["sent"]}], "path": [{"name": "起点", "items": ["a"]}, {"name": "终点", "items": ["b", "sent"]}]}
        fault = {"last": "候选写了", "first": "判断没有问", "cause": "只问开放任务", "basis": "隔离样例"}
        self.faults = {"a": fault}
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.checked(a="fail")
        self.produced()
        lights = "return [...document.querySelectorAll('.item .chip')].map(x=>x.innerText)"
        self.assertEqual(self.see(lights, route="risks"), ["未通过", "本范围通过", "缺证或原证失效"])
        told = self.see("""const one=T(),items=[...document.querySelectorAll('.item .chip')].map(x=>x.innerText);Q('.item[href="#i-a"]').click();await wait();const deep=T();
            Q('[data-return]').click();await wait();return [one,items,deep,location.hash]""", route="risk-01")
        self.assertIn("最早不符的一项", told[0])
        self.assertIn("判断没有问", told[0])
        self.assertEqual((told[1], told[3]), (["未通过", "本范围通过"], "#risk-01"))
        self.assertIn("首次可证偏差", told[2])
        self.assertIn("起点", self.see("return T()", route="now"))
        self.assertIn("最早还差的一项", self.see("return T()", route="step-2"))
        self.assertIn("没有这个编号", self.see("return T()", route="risk-99"))
        self.checked()
        self.produced()
        self.assertEqual(self.see(lights, route="risks"), ["本范围通过", "本范围通过", "缺证或原证失效"])
        after = self.see("return T()", route="risk-01")
        self.assertIn("现在没有实测不符", after)
        self.assertIn("这些是历史记录，不是现在的故障", after)

    def test_the_four_sides_from_the_first_page_to_one_indicator(self):
        """全景看得到五个各自的分母和十三个环节的表；点环节、点指标，四个维度各写各的理由。"""
        self.reached = {"src/a.py", "src/b.py"}
        self.checked(b="fail")
        self.produced()
        told = self.see("""location.hash='map';await wait();const tops=[...document.querySelectorAll('.tops b')].map(x=>x.innerText.replace(/\\s/g,'')),row=[...document.querySelectorAll('.faces tbody tr')][0].innerText;
            Q('.faces a').click();await wait();const node=T();Q('.faces a').click();await wait();return [tops,row,node,[...document.querySelectorAll('.fours>div')].map(x=>x.innerText)]""")
        self.assertEqual(told[0], ["2/5", "2/5", "0/4", "0/1", "0/5"])
        self.assertIn("待验证", told[1])
        self.assertIn("四个维度", told[2])
        self.assertEqual(len(told[3]), 5)
        self.assertIn("从正常入口走得到", told[3][0])
        self.assertIn("自动用例 1/1 通过", told[3][1])
        self.assertIn("下一步：送审", told[3][2])
        self.assertIn("只管工程", told[3][3])

    def test_history_goes_back_and_returns(self):
        self.checked()
        self.checked(a="fail")
        self.produced()
        told = self.see("Q('[data-at=\"0\"]').click();await wait();location.hash='i-a';await wait();const old=T();Q('#back').click();await wait();location.hash='i-a';await wait();return [old,T()]", route="history")
        self.assertIn("当时的状态", told[0])
        self.assertNotIn("未通过", told[0].split("这项的历史")[0])
        self.assertIn("未通过", told[1].split("这项的历史")[0])

    def test_the_first_page_is_the_ten_units(self):
        """打开就是十行，13 单列。点开原位展开四组；筛选只收起行，清掉回到原来的位置；窄屏每行仍写全。"""
        self.risks = {"unit": REAL["unit"]}
        self.checked(b="fail")
        self.produced()
        told = self.see("""const ids=()=>[...document.querySelectorAll('.unit')].map(x=>x.dataset.unit),pick=async(k,v)=>{const e=Q(`[data-u=${k}]`);e.value=v;e.dispatchEvent(new Event('change',{bubbles:true}));await wait()};
            const all=ids();Q('#unit-M2').open=true;await wait();const heads=[...document.querySelectorAll('#unit-M2 .in h3')].map(x=>x.innerText);
            const row=Q('#unit-M2>summary').innerText;scrollTo({top:300,behavior:'instant'});await pick('node','02');const some=ids(),same=Q('#unit-M2 .five').innerText;Q('[data-clear=units]').click();await wait();return [all,heads,row,some,row.includes(same.trim().split('\\n')[1]),ids().length,scrollY]""")
        self.assertEqual(told[0], [*(f"M{n}" for n in range(1, 11)), "13"])
        self.assertEqual(told[1], ["一　输入与运行", "二　指标与验证", "三　测试与验收", "四　证据与处置"])
        for word in ("要交", "主指标目标", "有据实测", "工程实现", "测试验证", "独立审查", "专业效力", "最终验收", "差在哪里", "下一步", "未通过"):
            self.assertIn(word, told[2])
        self.assertEqual(told[3:], [["M2"], True, 11, 300])
        self.assertEqual(self.see("return [Q('#unit-M7').open,document.documentElement.scrollWidth<=innerWidth,innerWidth]", route="unit-M7", width=390), [True, True, 390])

    def test_the_headline_is_on_the_first_page(self):
        """首页要看得到那一句当前状态，只在数据里不算。"""
        made = self.content
        self.content = lambda *given, **more: {**made(*given, **more), "about": {"share": True, "goal": "某一项 证据不足"}}
        self.checked(b="fail")
        self.produced()
        self.assertTrue(self.see("return Q('main').innerText.includes('某一项 证据不足')"))

    def test_no_sideways_scroll_on_a_phone(self):
        self.checked(b="fail")
        self.produced()
        wide = self.see("const l=[];for(const h of ['now','map','runs','worth','asks','history','risks','i-a','i-b','unit-M1']){location.hash=h;await wait();if(document.documentElement.scrollWidth>innerWidth)l.push([h,document.documentElement.scrollWidth])}return l", width=390)
        self.assertEqual(wide, [])


@unittest.skipUnless(CHROME, "没有指明浏览器（BOARD_BROWSER），本机页上的查看入口没有验过")
class LocalPageTest(RunTest):
    """真的走一遍可控运行，用真的指标定义出本机页，在真浏览器里打开。"""
    for _name in [name for name in dir(RunTest) if name.startswith("test_")]:
        locals()[_name] = None
    del _name

    def test_one_case_through_the_three_views(self):
        """首页十行；探索矩阵的行和计划一样多，每行八步；专业空间和决定与履约都打得开；没有记的写未知；宽窄两种屏都不横着滚。"""
        evidence = self.read()
        head = {"commit": board.git(ROOT, "rev-parse", "HEAD").strip(), "committed": 0.0, "changed": False, "at": time.time(), "files": board.working_files(ROOT), "known": board.symbols(ROOT)}
        content = board.build(evidence, board.definitions(), head)
        content["share"] = share.produce(content, self.kept / "share", None)
        page, case = board.write(self.kept / "page", content, evidence), content["cases"][0]
        profile = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(profile.cleanup)
        script = """const out={},wide=[],go=async h=>{location.hash=h;await wait();if(document.documentElement.scrollWidth>innerWidth)wide.push([h,document.documentElement.scrollWidth]);return T()},K=encodeURIComponent('样例');
            await go('/');out.units=[...document.querySelectorAll('.unit')].map(x=>x.dataset.unit);await go('/unit/M4');out.open=Q('#unit-M4').open;
            out.sheet=await go('/sheet/'+K);if(!Q('[data-row]'))return out.sheet;out.rows=[...document.querySelectorAll('[data-row]')].map(x=>x.dataset.row);out.steps=Q('[data-row]').querySelectorAll('[data-step]').length;
            out.space=await go('/space/'+K);out.deliver=await go('/deliver/'+K);out.schemes=document.querySelectorAll('[data-scheme]').length;
            for(const h of ['/case/'+K,'/node','/node/06','/line','/risk','/log','/i/05-3'])await go(h);out.wide=wide;out.width=innerWidth;return out"""
        for width in (1280, 390):
            told = look(self, Path(page), profile.name, script, "/", width)
            self.assertIsInstance(told, dict, told)
            self.assertEqual((told["units"], told["open"], told["width"]), ([*(f"M{n}" for n in range(1, 11)), "13"], True, width))
            self.assertEqual(told["rows"], [f"{row['batch']}/{row['opportunity']}" for row in case["plan"]["rows"]])
            self.assertEqual((told["steps"], told["schemes"], told["wide"]), (8, len(case["candidates"]), []))
            self.assertIn("没有登记这份矩阵出自哪次适配", told["space"])
            self.assertIn("归并掉的、入池前截断的\n账本没有记，未知", told["space"])
            self.assertIn("交出了几份", told["deliver"])

    def test_a_long_course_and_a_count(self):
        """机会多于一批的计划，逐处写出停在哪里累计做到多少。约定了几套的，写清合格、列出和还欠几套。宽窄两种屏都看得到。"""
        from test_goal import GoalTest
        made = GoalTest("deliver")
        made.setUp()
        self.addCleanup(made.doCleanups)
        made.begin(20, distinct=20)
        made.deliver(top=3)
        made.settle()
        evidence = self.read(home=str(made.home))
        head = {"commit": board.git(ROOT, "rev-parse", "HEAD").strip(), "committed": 0.0, "changed": False, "at": time.time(), "files": board.working_files(ROOT), "known": board.symbols(ROOT)}
        content = board.build(evidence, board.definitions(), head)
        content["share"] = share.produce(content, self.kept / "share", None)
        page = board.write(self.kept / "page", content, evidence)
        profile = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(profile.cleanup)
        script = """const K=encodeURIComponent('样例');location.hash='/sheet/'+K;await wait();const s=Q('[data-course]'),adds=[...document.querySelectorAll('[data-adds]')].map(x=>x.textContent),rows=[...s.querySelectorAll('tbody tr')].map(x=>x.children[0].innerText);
            const wide=[document.documentElement.scrollWidth>innerWidth];location.hash='/deliver/'+K;await wait();return [rows,adds,Q('[data-goal]').innerText,[...wide,document.documentElement.scrollWidth>innerWidth]]"""
        for width in (1280, 390):
            rows, adds, told, wide = look(self, Path(page), profile.name, script, "/", width)
            self.assertEqual((rows, wide), (["16", "20"], [False, False]))
            self.assertEqual((len(adds), adds[0]), (20, "比排在前面的多试到：第一次见到 3 个取值、3 对搭配、1 种要一起看的取法"))
            self.assertEqual(sum(int(re.search(r"(\d+) 对搭配", line)[1]) for line in adds), content["cases"][0]["plan"]["course"]["stops"][-1]["pairs"], "逐行加起来，与停点累计的一样")
            self.assertIn("用户要恰好 20 套。合格 20 套，彼此确实不同的 20 套。这份清单列了 3 套，还欠 17 套", told)


del RunTest, BoardCase
if __name__ == "__main__":
    os.chdir(ROOT)
    unittest.main()
