"""从命令行入口走一遍使用者会做的事。每条命令都是独立进程，相当于每次都重启。"""

import fcntl
import json
import signal
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from support import CASES

from contracts.codec import digest
from harness import Harness
from harness.controlled import ControlledExecutor

START = "import json, runpy, sys; sys.path[:0] = json.loads(sys.argv.pop(1)); runpy.run_module('studio', run_name='__main__')"


class CommandLineTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / "data"

    def studio(self, *options, home=None):
        done = subprocess.run(
            [sys.executable, "-I", "-B", "-c", START, json.dumps(sys.path), "--home", str(home or self.home), *options],
            capture_output=True, text=True, timeout=30,
        )
        return done.returncode, json.loads(done.stdout) if done.stdout else done.stderr

    def inputs(self, case):
        return [item for name in ("commission", "matrix", "grant") for item in (f"--{name}", str(CASES / case / f"{name}.json"))]

    def test_a_declared_material_goes_through_without_a_question(self):
        """README 里的最小样例：资料配了专业声明，从 prepare 到 run 都照原样执行，适配一次请求也没有。"""
        case, out = CASES / "layered", self.home.parent / "out"
        code, done = self.studio("prepare", "--run", "d1", "--expert", "搭配专家", "--out", str(out), "--material", str(case / "material.md"),
                                 *(item for name in ("commission", "declared", "grant") for item in (f"--{name}", str(case / f"{name}.json"))))
        self.assertEqual((code, done["status"]), (0, "OK"), done)
        self.assertEqual(self.studio("query", "--run", "d1")[1].get("positions", []), [])
        code, ran = self.studio("run", "--run", "d2", *(item for name in ("commission", "matrix") for item in (f"--{name}", str(out / f"{name}.json"))), "--grant", str(case / "grant.json"))
        self.assertEqual((code, ran["complete"]), (0, True), ran)

    def test_continue_look_back_and_trace(self):
        """I3.4：从只规划过的运行接续，找回没有派发的，查当时的版本。每条命令都是新进程。"""
        case, grant = "four-pick-three", str(CASES / "four-pick-three" / "grant.json")
        judged = ["--judgments", str(CASES / case / "judgments.json")]
        self.studio("plan", "--run", "f1", *self.inputs(case), *judged)
        code, kept = self.studio("shelf", "--run", "f1")
        waiting = [item["opportunity"] for item in kept["not_sent"] if item["kind"] == "planned"]
        self.assertEqual((code, waiting), (0, ["b1/o1", "b1/o2", "b1/o3"]))
        code, planned = self.studio("extend", "--run", "f2", "--from", "f1", "--grant", grant, "--resume", "b1/o2", "--plan-only")
        self.assertEqual((code, [row["origin"] for row in planned["plan"]["rows"]]), (0, ["f1/b1/o2"]))
        code, done = self.studio("resume", "--run", "f2")
        self.assertEqual((code, done["complete"], len(done["positions"])), (0, True, 1))
        code, rest = self.studio("resume", "--run", "f1")
        self.assertEqual(len(list((self.home / "controlled").glob("R-*.json"))), 3, "两次运行合起来每项只发一次")
        code, found = self.studio("trace", "--run", "f2")
        self.assertEqual((code, found["parent"], found["unknown"], len(found["runtimes"])), (0, "f1", [], 1))
        code, refused = self.studio("extend", "--run", "f3", "--from", "f1", "--grant", grant, "--resume", "b1/o1")
        self.assertEqual((code, refused["status"]), (1, "CONFLICT"))
        self.assertEqual(self.studio("lock", "--run", "f2", "--candidate", "C-0", "--relation", "r")[0], 1)
        self.assertEqual(self.studio("extend", "--run", "f4", "--from", "没有", "--grant", grant)[1]["status"], "NOT_FOUND")

    def test_the_walk_through_in_the_readme(self):
        """照 README 走一遍 I3.4：做出两个场景，锁定人物，补三个，有一个不合格，清单仍报缺一个。"""
        folder, drawn = CASES / "casting", self.home.parent / "drawn"
        subprocess.run([sys.executable, "-B", str(folder / "draw.py"), str(drawn)], check=True, capture_output=True, timeout=30)
        fake = ["--replies", str(folder / "replies.json"), "--pictures", str(drawn / "pictures.json")]
        grant, reviews = str(folder / "grant.json"), ["--reviews", str(folder / "reviews.json")]
        code, _ = self.studio(*fake, "run", "--run", "demo-7", "--commission", str(drawn / "commission.json"), "--matrix", str(folder / "matrix.json"), "--grant", grant, "--rehearse")
        self.assertEqual(code, 0)
        code, first = self.studio("deliver", "--run", "demo-7", *reviews)
        self.assertEqual((code, first["status"], sum(item["short"] for item in first["due"])), (0, "OK", 3))
        home = next(item["id"] for item in first["list"] if "窗边" in item["proposal"])
        self.assertIn(home, (Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8"), "README 写的方案编号须与样例一致")
        self.assertEqual(self.studio("lock", "--run", "demo-7", "--candidate", home, "--relation", "cast")[0], 0)
        fill = [part for name in ("studio", "stage", "field") for part in ("--fill", f"scene={name}")]
        code, done = self.studio(*fake, "extend", "--run", "demo-8", "--from", "demo-7", "--grant", grant, *fill)
        self.assertEqual((code, done["status"], len(done["plan"]["rows"]), done["gaps"]), (1, "OK", 3, []))
        code, listed = self.studio("deliver", "--run", "demo-8", *reviews)
        self.assertEqual((code, listed["status"], [item["effect"] for item in listed["due"] if item["short"]]), (1, "OK", ["field"]))
        self.assertEqual((len(listed["list"]), len(listed["not_listed"]), listed["receipt"]["short"], listed["locks"][0]["candidate"]), (3, 2, [], home))

    def test_plan_judge_run_query(self):
        case = "four-pick-three"
        code, first = self.studio("plan", "--run", "f1", *self.inputs(case))
        self.assertEqual((code, first["status"]), (1, "NEEDS"))
        judged = ["--judgments", str(CASES / case / "judgments.json")]
        code, planned = self.studio("plan", "--run", "f1", *self.inputs(case), *judged)
        self.assertEqual((code, planned["positions"]), (0, []))
        code, done = self.studio("resume", "--run", "f1")
        self.assertEqual((code, done["complete"], done["plan"]), (0, True, planned["plan"]))
        code, seen = self.studio("query", "--run", "f1")
        self.assertEqual((code, seen), (0, done))
        request = seen["positions"][0]["request_id"]
        code, detail = self.studio("query", "--run", "f1", "--request", request)
        self.assertIn("本任务开放", detail["request"]["sent_text"])

    def test_judge_list_and_look_up_the_original(self):
        """I2：先列出要问的问题，给出判断后得到清单，换展示、查原返和旧清单都不再生成。"""
        case = "reading-order"
        files = {name: str(CASES / case / f"{name}.json") for name in ("replies", "reviews")}
        code, done = self.studio("--replies", files["replies"], "run", "--run", "c1", *self.inputs(case))
        self.assertEqual((code, done["complete"], done["records"]), (0, True, []))
        code, asked = self.studio("deliver", "--run", "c1")
        self.assertEqual((code, asked["status"], len(asked["needs"]), len(asked["candidates"])), (1, "NEEDS", 4, 4))
        self.assertEqual({item["kind"] for item in asked["needs"]}, {"observation"}, "先问看到了什么，是否合格留到下一轮")
        code, first = self.studio("deliver", "--run", "c1", "--reviews", files["reviews"])
        self.assertEqual((code, first["status"], len(first["list"]), len(first["not_listed"])), (0, "OK", 3, 1))
        self.assertIn("方案由本地模拟执行端返回，不是模型或专家的创作", first["notices"])
        self.assertEqual(first["delivery"], "D-1e881de4eba29b1c", "改了提示或字段，清单就会换编号")
        code, deep = self.studio("deliver", "--run", "c1", "--reviews", files["reviews"], "--level", "L3", "--direction", "reading", "--top", "1")
        self.assertEqual((code, [d["direction"] for d in deep["directions"]], len(deep["list"])), (0, ["opening"], 1))
        code, limited = self.studio("deliver", "--run", "c1", "--total", "2", "--seed", "3")
        self.assertEqual((code, len(limited["list"])), (0, 2))
        code, detail = self.studio("query", "--run", "c1", "--request", first["list"][0]["request_id"])
        self.assertIn(first["list"][0]["proposal"], detail["request"]["raw"])
        code, saved = self.studio("query", "--run", "c1", "--record", f"delivery/{first['delivery']}")
        self.assertEqual((code, saved["content"]["list"]), (0, first["list"]))
        rest = {name: item for name, item in saved["content"].items() if name != "judgments"}
        self.assertEqual(digest(rest)[:16], "4274f902917cd530", "清单内容或字段变了。1.1.0 的原返多一栏说明，与 1.0.0 逐项比过，只有指向原返的引用不同")
        self.assertEqual(len(list((self.home / "controlled").glob("R-*.json"))), 4)

    def test_look_across_a_batch(self):
        """across：缺回答时列出要问的，非零退出。问题答完就以 0 结束，再执行一次只取回。"""
        case = "reading-order"
        self.studio("--replies", str(CASES / case / "replies.json"), "run", "--run", "x1", *self.inputs(case))
        self.studio("deliver", "--run", "x1", "--reviews", str(CASES / case / "reviews.json"))
        code, asked = self.studio("across", "--run", "x1")
        self.assertEqual((code, asked["status"], "clash" in {item["kind"] for item in asked["needs"]}), (1, "NEEDS", True))
        given = self.home / "across.json"
        for _ in range(3):
            answers = {"schema": "reviews/1", "habits": [], "origins": [], "clashes": []}
            for item in asked.get("needs", ()):
                base = {"question_id": item["question_id"], "by": item["answer_by"], "stand_in": True}
                if item["kind"] == "habit":
                    answers["habits"].append({**base, "works": {name: f"各靠各的 {name}" for name in item["subject"].split("、")}, "shared": ["都默认站着"]})
                elif item["kind"] == "origin":
                    answers["origins"].append({**base, "source": "model", "needed": "no", "limits": "yes", "basis": "委托没有提"})
                else:
                    answers["clashes"].append({**base, "pairs": {}, "unsure": []})
            given.write_text(json.dumps(answers), encoding="utf-8")
            code, asked = self.studio("across", "--run", "x1", "--reviews", str(given))
            if asked["status"] == "OK":
                break
        self.assertEqual((code, asked["status"], [item["ruling"] for item in asked["repeats"] if item["kind"] == "premise"]), (0, "OK", ["open"]), asked)
        self.assertEqual(self.studio("across", "--run", "x1"), (0, asked))

    def test_choose_from_pictures_on_a_local_page(self):
        """I3.2：画好示意图，出预览图，交判断，打开网页选定，关掉再查还在。与 README 的步骤相同。"""
        case, shelf = CASES / "visual-boundary", self.home.parent / "drawn"
        subprocess.run([sys.executable, "-I", "-B", str(case / "draw.py"), str(shelf)], check=True, capture_output=True, timeout=30)
        code, done = self.studio(
            "--replies", str(case / "replies.json"), "--pictures", str(shelf / "pictures.json"), "run", "--run", "v1",
            "--commission", str(shelf / "commission.json"), "--matrix", str(case / "matrix.json"), "--grant", str(case / "grant.json"))
        self.assertEqual((code, done["complete"], done["balance"]["images"]), (0, True, 3))
        code, listed = self.studio("deliver", "--run", "v1", "--reviews", str(case / "reviews.json"))
        self.assertEqual((code, listed["receipt"], listed["unused_answers"]), (0, {"listed": 3, "delivered": 3, "short": []}, []))
        page = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", START, json.dumps(sys.path), "--home", str(self.home), "desk", "--run", "v1", "--rehearse"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            url = page.stderr.readline().rsplit("：", 1)[1].strip()
            with urllib.request.urlopen(url + "state", timeout=20) as answer:
                state = json.load(answer)
            mine = state["listed"][0]
            body = json.dumps({"delivery": state["delivery"], "candidate": mine, "chosen": True}).encode()
            urllib.request.urlopen(urllib.request.Request(url + "choose", body, {"Content-Type": "application/json"}), timeout=20).close()
        finally:
            page.send_signal(signal.SIGINT)
            left, _ = page.communicate(timeout=20)
        self.assertEqual((page.returncode, json.loads(left)["status"]), (0, "OK"))
        self.assertEqual(self.studio("deliver", "--run", "v1", "--top", "1")[1]["choices"], [], "演练不算正式选定")
        code, again = self.studio("deliver", "--run", "v1", "--top", "1", "--rehearse")
        self.assertEqual([(item["candidate"], item["recheck"]) for item in again["choices"]], [(mine, False)])
        self.assertEqual(again["delivery"] != listed["delivery"], True)

    def test_feedback_from_the_first_batch_to_the_changed_task(self):
        """I3.3：先发两项，看图确认趋同，留下的一项换任务后派发。与 README 的步骤相同。"""
        case, shelf = CASES / "converge", self.home.parent / "drawn"
        subprocess.run([sys.executable, "-I", "-B", str(case / "draw.py"), str(shelf)], check=True, capture_output=True, timeout=30)
        fakes = ["--replies", str(case / "replies.json"), "--pictures", str(shelf / "pictures.json")]
        code, first = self.studio(
            *fakes, "run", "--run", "w1", "--commission", str(shelf / "commission.json"), "--matrix", str(case / "matrix.json"),
            "--grant", str(case / "grant.json"), "--rehearse")
        self.assertEqual((code, first["status"], first["complete"], first["balance"]), (1, "OK", False, {"calls": 36, "images": 6}))
        code, listed = self.studio("deliver", "--run", "w1", "--reviews", str(case / "reviews.json"))
        self.assertEqual((listed["status"], len(listed["list"]), listed["feedback"]["waiting"]), ("OK", 2, ["等用户看图确认"]))
        offer, = listed["feedback"]["offers"]
        page = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", START, json.dumps(sys.path), "--home", str(self.home), "desk", "--run", "w1"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            url = page.stderr.readline().rsplit("：", 1)[1].strip()
            body = json.dumps({"question": offer["question_id"], "answer": "confirmed"}).encode()
            urllib.request.urlopen(urllib.request.Request(url + "confirm", body, {"Content-Type": "application/json"}), timeout=20).close()
        finally:
            page.send_signal(signal.SIGINT)
            page.communicate(timeout=20)
        code, done = self.studio(*fakes, "resume", "--run", "w1")
        self.assertEqual((code, done["complete"], done["balance"], "replaces" in done["plan"]["rows"][2]), (0, True, {"calls": 34, "images": 5}, True))
        code, final = self.studio("deliver", "--run", "w1", "--reviews", str(case / "reviews.json"))
        self.assertEqual((code, len(final["list"]), final["reassigned"][0]["stale"]), (0, 3, False))
        self.assertEqual(len(final["unused_answers"]), 1, "只有两案时的那次排序，加进第三案后不再适用")

    def test_mistakes_with_pictures_are_answered_plainly(self):
        case, shelf = CASES / "visual-boundary", self.home.parent / "drawn"
        rest = ["--matrix", str(case / "matrix.json"), "--grant", str(case / "grant.json")]
        code, lost = self.studio("run", "--run", "v1", "--commission", str(case / "commission.json"), *rest)
        self.assertEqual((code, lost["status"]), (1, "INVALID_INPUT"))
        self.assertIn("读不到图片 商品:衬衫与毛衣", lost["reasons"][0])
        self.studio("run", "--run", "t1", *self.inputs("two-chances"))
        code, plain = self.studio("desk", "--run", "t1")
        self.assertEqual((code, plain["status"]), (1, "UNSUPPORTED"))
        code, wrong = self.studio("raise", "--run", "t1", "--id", "a", "--add", "images=很多", "--basis", "不够")
        self.assertEqual((code, wrong["status"]), (1, "INVALID_INPUT"))

    def test_interrupted_run_is_recovered_by_run_id(self):
        """一次只执行一笔，进程中断时另一笔不会正在途中。途中被中断的另有回归，恢复后如实记为失败。"""
        case, grant = CASES / "two-chances", Path(self.home.parent) / "grant.json"
        grant.write_text(json.dumps({**json.loads((case / "grant.json").read_text(encoding="utf-8")), "concurrency": 1}), encoding="utf-8")
        given = ["--commission", str(case / "commission.json"), "--matrix", str(case / "matrix.json"), "--grant", str(grant)]
        code, _ = self.studio("--fault", "袖口=crash", "run", "--run", "t1", *given)
        self.assertEqual(code, 9)
        code, done = self.studio("resume", "--run", "t1")
        self.assertEqual((code, done["complete"], done["balance"]), (0, True, {"calls": 2, "fee": 2}))
        received = [json.loads(p.read_text(encoding="utf-8"))["received"] for p in (self.home / "controlled").glob("R-*.json")]
        self.assertEqual([len(item) for item in received], [1, 1])

    def test_a_run_made_with_harness_alone_is_told_apart(self):
        """单独用 Harness 做的运行，用到委托和矩阵的命令一律说明原因，不派发也不改动。查看、撤权和只处理一笔的照常。"""
        harness = Harness(self.home, "local-user", "p", ControlledExecutor(self.home / "controlled"))
        harness.open_run("h1", "standalone", {
            "schema": "grant/1", "id": "g", "operator": "local-user", "project": "p", "uses": ["text_task"], "limits": {"calls": 3},
            "concurrency": 1, "request_timeout_s": 5, "reconcile_s": 60, "valid_s": 3600})
        request = harness.submit({
            "schema": "execution-task/1", "run_id": "h1", "project": "p", "operator": "local-user", "grant_id": "g", "use": "text_task",
            "executor": "controlled", "task_id": "t1", "version": "1", "slot": "s1", "segments": [{"source": "brief", "text": "写标题"}],
            "visible": ["brief"], "must_carry": ["写标题"], "returns": {"items": 1, "fields": ["title"]}})["request"]["request_id"]
        grant = self.home.parent / "g.json"
        grant.write_text(json.dumps({**json.loads((CASES / "two-chances" / "grant.json").read_text(encoding="utf-8")), "project": "p"}), encoding="utf-8")
        before = self.studio("query", "--run", "h1")
        self.assertEqual((before[0], before[1]["status"]), (0, "OK"))
        for options in (["deliver"], ["shelf"], ["trace"], ["desk"], ["resume"], ["lock", "--candidate", "C-0", "--relation", "r"]):
            with self.subTest(options[0]):
                code, answer = self.studio(options[0], "--run", "h1", *options[1:])
                self.assertEqual((code, answer["status"]), (1, "UNSUPPORTED"))
                self.assertIn("单独用 Harness 做的运行，不是创意搜索", answer["reasons"][0])
        code, answer = self.studio("extend", "--run", "h2", "--from", "h1", "--grant", str(grant))
        self.assertEqual((code, answer["status"]), (1, "UNSUPPORTED"))
        self.assertEqual(self.studio("query", "--run", "h1"), before)
        self.assertEqual(self.studio("resume", "--run", "h1", "--request", request)[1]["status"], "OK")
        self.assertEqual(len(list((self.home / "controlled").glob("R-*.json"))), 1)
        self.assertEqual(self.studio("revoke", "--run", "h1", "--basis", "停")[0], 0)

    def test_interrupted_before_the_run_is_registered(self):
        """建库途中或登记运行之前就中断：各命令都按约定返回 JSON，并提示重新执行 run，照做即可完成。"""
        self.home.mkdir()
        for moment in ("刚建文件", "建好表"):
            with self.subTest(moment):
                (self.home / "harness.sqlite3").touch()
                for options in (["query"], ["resume"], ["revoke", "--basis", "停"]):
                    code, answer = self.studio(options[0], "--run", "t1", *options[1:])
                    self.assertEqual((code, answer["status"]), (1, "NOT_FOUND"))
                    self.assertIn("重新执行 run", answer["reasons"][0])
                self.studio("plan", "--run", "other", *self.inputs("two-chances"))
        self.assertEqual(self.studio("run", "--run", "t1", *self.inputs("two-chances"))[0], 0)

    def test_query_and_revoke_do_not_depend_on_the_executor(self):
        """执行端账本只读、损坏或被占用时：查询照常，撤权照样登记，恢复后不再派发。"""
        ledger, aside = self.home / "controlled", self.home / "aside"

        @contextmanager
        def read_only():
            ledger.chmod(0o500)
            for path in ledger.iterdir():
                path.chmod(0o400)
            try:
                yield
            finally:
                ledger.chmod(0o700)
                for path in ledger.iterdir():
                    path.chmod(0o600)

        @contextmanager
        def broken():
            ledger.rename(aside)
            ledger.write_text("不是目录", encoding="utf-8")
            try:
                yield
            finally:
                ledger.unlink()
                aside.rename(ledger)

        @contextmanager
        def busy():
            with open(ledger / ".lock", "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                yield

        grant = json.loads((CASES / "two-chances" / "grant.json").read_text(encoding="utf-8"))
        for fault in (read_only, broken, busy):
            name = fault.__name__
            with self.subTest(name):
                chosen = self.home.parent / f"{name}.json"
                # 前几种故障留下的执行没有确认停止，换授权也照样占并发，所以留足名额，两笔都能发出。
                chosen.write_text(json.dumps({**grant, "id": name, "concurrency": 4}), encoding="utf-8")
                inputs = [*self.inputs("two-chances")[:4], "--grant", str(chosen)]
                planned, stuck = f"{name}-planned", f"{name}-stuck"
                self.studio("--fault", "袖口=blind", "run", "--run", stuck, *inputs)
                self.studio("plan", "--run", planned, *inputs)
                before = len(list(ledger.glob("R-*.json")))
                with fault():
                    self.assertEqual([self.studio("query", "--run", run)[0] for run in (planned, stuck)], [0, 0])
                    code, revoked = self.studio("revoke", "--run", planned, "--basis", "停")
                    self.assertEqual((code, len(revoked["revoked"])), (0, 1))
                    if fault is not busy:
                        code, revoked = self.studio("revoke", "--run", stuck, "--basis", "停")
                        self.assertEqual((code, [p["note"] for p in revoked["positions"] if p["running"]]), (0, ["已撤权，执行端未确认停止"]))
                code, after = self.studio("resume", "--run", planned)
                self.assertEqual((code, {item["status"] for item in after["refused"]}), (1, {"DENIED"}))
                self.assertEqual(len(list(ledger.glob("R-*.json"))), before)

    def test_revoke_and_mistakes_are_answered_plainly(self):
        self.studio("plan", "--run", "t1", *self.inputs("two-chances"))
        self.assertEqual(self.studio("revoke", "--run", "t1", "--basis", "不做了")[0], 0)
        code, after = self.studio("resume", "--run", "t1")
        self.assertEqual((code, {item["status"] for item in after["refused"]}), (1, {"DENIED"}))
        self.assertEqual(self.studio("query", "--run", "nope")[1]["status"], "NOT_FOUND")
        self.assertEqual(self.studio("query", "--run", "t1", "--request", "R-typo")[1]["status"], "NOT_FOUND")
        self.assertEqual((self.home.stat().st_mode & 0o77, self.studio("--fault", "袖口", "query", "--run", "t1")[0]), (0, 2))
        (self.home / "bad.json").write_text("[]", encoding="utf-8")
        wrong = self.studio("run", "--run", "t2", *self.inputs("two-chances")[:4], "--grant", str(self.home / "bad.json"))
        self.assertEqual(wrong[1]["reasons"], ["Grant 应为键值对象"])
        inside = self.home / "repo"
        (inside / ".git").mkdir(parents=True)
        self.assertEqual(self.studio("query", "--run", "t1", home=inside / "data")[1]["status"], "NOT_FOUND", "空的 .git 目录不是仓库")
        (inside / "data").rmdir() if (inside / "data").exists() else None
        (inside / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        code, refused = self.studio("query", "--run", "t1", home=inside / "data")
        self.assertEqual((code, refused["status"]), (1, "INVALID_INPUT"))
        self.assertFalse((inside / "data").exists())


if __name__ == "__main__":
    unittest.main()
