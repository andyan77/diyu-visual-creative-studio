"""Codex 适配端：送图、取图、停止证明、恢复和拒绝。用按真实报文写的替身，不装 Codex 也能跑。"""

import base64
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest import mock

from support import HarnessCase, grant, task, until

from contracts.execution import Outbound, ReturnContract
from harness import Harness
from harness.codex import CodexExecutor
from harness.controlled import draw

FAKE = (sys.executable, str(Path(__file__).with_name("fake_codex.py")))
COAT, KNIT = draw("外套正面", 40, 60), draw("毛衣正面", 50, 30)
ONE, TWO = draw("第一次出图"), draw("第二次出图")
# 发送方登记、受理之后被杀。
SENDER = """
import json, sys
sys.path[:0] = json.loads(sys.argv[1])
from support import task
from harness import Harness
from harness.codex import CodexExecutor
folder, home, data = sys.argv[2:5]
Harness(data, "me", "p", CodexExecutor(folder, home, command=tuple(sys.argv[5:])), lambda: 1000.0).submit(task(executor="codex"))
"""


def answer(*items):
    return json.dumps({"items": list(items)}, ensure_ascii=False)


class CodexCase(HarnessCase):
    def setUp(self):
        super().setUp()
        self.login = self.home / "codex-home"
        self.login.mkdir()
        (self.login / "auth.json").write_text("chatgpt")
        self.plan(text=answer({"title": "短"}))

    def plan(self, images=(), **changes):
        pictures = [base64.b64encode(data).decode() for data in images]
        (self.login / "plan.json").write_text(json.dumps({"images": pictures, **changes}))

    def codex(self, **changes):
        return CodexExecutor(**{"folder": self.home / "runs", "codex_home": self.login, "command": FAKE, **changes})

    def turns(self):
        """替身实际收到的回合。"""
        log = self.login / "turns.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def start(self, **changes):
        given = {"uses": ["text_task", "image_task"], "limits": {"calls": 9, "images": 9}, "concurrency": 1, "request_timeout_s": 20, **changes}
        return self.open(executor=self.codex(), **given)

    def text_task(self, name="t1", **changes):
        return task(name, executor="codex", **changes)

    def picture_task(self, harness, name="t1", items=2):
        given = []
        for source, data in (("商品:外套", COAT), ("商品:毛衣", KNIT)):
            (self.home / "待登记").write_bytes(data)
            found = harness.admit_image("r1", self.home / "待登记", source, "1")["image"]
            given.append({"source": source, "version": "1", "role": "product", "media_type": "image/png", "ref": found["ref"]})
        return task(name, "各出一版", executor="codex", use="image_task", images=given, visible=["brief", "商品:外套", "商品:毛衣"],
                    returns={"items": items, "fields": ["title"], "images": 1}, cost={"images": items})


class DeliverTest(CodexCase):
    def test_pictures_go_out_in_order_and_come_back_to_their_items(self):
        """归属按最终回答写的文件名认，不按出图先后。收到的文字和图片与原件逐字节核对。"""
        self.plan([ONE, TWO], text=answer({"title": "甲", "images": ["call_2.png"]}, {"title": "乙", "images": ["/任意/目录/call_1.png"]}))
        harness = self.start()
        given = self.picture_task(harness)
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "x", "CODEX_API_KEY": "x"}):
            done = harness.submit(given)
        self.assertEqual((done["request"]["state"], done["request"]["visibility"], done["position"]["complete"]), ("received", "confirmed", True))
        self.assertEqual([harness.open_image("r1", item["images"][0])["data"] for item in done["position"]["items"]], [TWO, ONE])
        self.assertEqual((done["balance"], done["request"]["metered"]), ({"calls": 8, "images": 7}, {"total_tokens": 8}))
        (turn,) = self.turns()
        sent = turn["params"]
        self.assertEqual([item["type"] for item in sent["input"]], ["text", "localImage", "localImage"])
        self.assertEqual([Path(item["path"]).read_bytes() for item in sent["input"][1:]], [COAT, KNIT])
        self.assertEqual({item["detail"] for item in sent["input"][1:]}, {"original"})
        self.assertEqual(sent["clientUserMessageId"], done["request"]["request_id"])
        self.assertFalse([name for name in turn["env"] if "API_KEY" in name])
        self.assertNotIn("--disable=image_generation", turn["argv"])
        self.assertEqual(self.attach(executor=self.codex()).submit(given)["request"]["request_id"], done["request"]["request_id"])
        self.assertEqual(len(self.turns()), 1)

    def test_text_tasks_cannot_draw_or_act(self):
        done = self.start().submit(self.text_task())
        self.assertEqual((done["position"]["complete"], done["request"]["visibility"], done["balance"]), (True, "confirmed", {"calls": 8, "images": 9}))
        for flag in ("--disable=image_generation", "--disable=shell_tool", "-cagents.enabled=false", '-cweb_search="disabled"'):
            self.assertIn(flag, self.turns()[0]["argv"])

    def test_ownership_is_never_guessed(self):
        """只有一项时没写归属的图属于它。多项都没写就算不完整，图照样留着。"""
        self.plan([ONE], text=answer({"title": "甲", "images": []}))
        harness = self.start()
        self.assertTrue(harness.submit(self.picture_task(harness, items=1))["position"]["complete"])
        self.plan([ONE, TWO], text=answer({"title": "甲", "images": []}, {"title": "乙", "images": ["别的.png"]}))
        done = harness.submit(self.picture_task(harness, "t2"))
        self.assertEqual((done["request"]["state"], done["position"]["items"]), ("partial", []))
        self.assertEqual([image["item"] for image in done["request"]["result"]["images"]], [None, None])

    def test_what_codex_really_submitted_decides_visibility(self):
        """提交时被缩小算送达不符。会话记录读不出只算不能核实，结果照常采用。"""
        whole = answer({"title": "甲", "images": ["call_1.png"]})
        harness = self.start()
        for name, changes, expected in (("t1", {"shrink": True}, ("mismatch", False)), ("t2", {"log": False}, ("unknown", True))):
            with self.subTest(name):
                self.plan([ONE], text=whole, **changes)
                done = harness.submit(self.picture_task(harness, name, 1))
                self.assertEqual((done["request"]["visibility"], done["position"]["complete"]), expected)

    def test_failures_keep_their_reason(self):
        harness = self.start()
        for name, changes, state, reason in (
            ("t1", {"status": "failed", "error": "额度用尽"}, "failed", "额度用尽"),
            ("t2", {"error": "image", "text": answer({"title": "甲", "images": []})}, "partial", "usageLimitExceeded"),
            ("t3", {"reject": "输入不合要求"}, "failed", "输入不合要求"),
        ):
            with self.subTest(name):
                self.plan(**changes)
                done = harness.submit(self.picture_task(harness, name, 1))["request"]
                self.assertEqual((done["state"], done["running"]), (state, False))
                self.assertIn(reason, done["note"])


class StopTest(CodexCase):
    def test_timeout_is_proved_and_keeps_finished_pictures(self):
        self.plan([ONE], delay=30)
        harness = self.start(request_timeout_s=2)
        done = harness.submit(self.picture_task(harness))
        self.assertEqual((done["request"]["state"], done["request"]["running"], done["balance"]), ("failed", False, {"calls": 8, "images": 7}))
        self.assertIn("预留上界", done["request"]["note"])
        self.assertEqual(harness.open_image("r1", done["request"]["result"]["images"][0]["ref"])["data"], ONE)
        self.plan(text=answer({"title": "短"}))
        self.assertTrue(harness.submit(self.text_task("t2"))["position"]["complete"])

    def test_another_session_can_stop_it(self):
        self.plan(delay=30)
        harness, other, done = self.start(), self.attach(executor=self.codex()), []
        sending = threading.Thread(target=lambda: done.append(harness.submit(self.text_task())))
        sending.start()
        self.assertTrue(until(self.turns))
        began = time.monotonic()
        place = other.revoke("r1", "me", "停止")["positions"][0]
        self.assertEqual((place["state"], place["running"]), ("cancelled", []))
        self.assertLess(time.monotonic() - began, 4)
        sending.join(5)
        self.assertEqual(done[0]["request"]["state"], "cancelled")

    def test_a_leftover_child_means_not_stopped(self):
        """主进程已退出、它启动的子进程还在：不能说已停止，继续占并发，全部退出后恢复才让出。"""
        self.plan(delay=30, linger=4)
        harness = self.start(request_timeout_s=1)
        with mock.patch("harness.codex.STOP_S", 0.5):
            first = harness.submit(self.text_task())["request"]
        self.assertEqual((first["state"], first["running"]), ("unknown", True))
        self.assertEqual(harness.submit(self.text_task("t2"))["status"], "LIMIT")
        self.assertTrue(until(lambda: not harness.executor._alive(self.home / "runs" / first["request_id"])))
        self.assertEqual(harness.resume("r1")["positions"][0]["running"], [])
        self.assertEqual(len(self.turns()), 1)

    def test_killed_sender_takes_codex_down_with_it(self):
        """发送方被杀：Codex 随标准输入关闭而退出，重启恢复即核实已停止，不重发。"""
        self.plan(delay=30)
        harness = self.start()
        sender = subprocess.Popen([
            sys.executable, "-I", "-B", "-c", SENDER, json.dumps(sys.path), str(self.home / "runs"), str(self.login), str(self.home), *FAKE])
        self.assertTrue(until(self.turns))
        (request_id,) = [path.name for path in (self.home / "runs").iterdir()]
        self.assertIsNone(harness.executor.lookup(request_id))
        sender.kill()
        sender.wait()
        self.assertTrue(until(lambda: not harness.executor._alive(self.home / "runs" / request_id)))
        place = harness.resume("r1")["positions"][0]
        self.assertEqual((place["state"], place["running"], len(self.turns())), ("failed", [], 1))

    def test_finished_answer_survives_a_lost_receipt(self):
        """回合已完成、读取结果前中断：恢复时取回原结果，不再调用。"""
        self.plan([ONE], text=answer({"title": "甲", "images": ["call_1.png"]}))
        harness = self.start()
        with mock.patch.object(CodexExecutor, "lookup", side_effect=ConnectionError("中断")):
            self.assertEqual(harness.submit(self.picture_task(harness, items=1))["request"]["state"], "unknown")
        place = self.attach(executor=self.codex()).resume("r1")["positions"][0]
        self.assertEqual((place["state"], place["complete"], len(self.turns())), ("received", True, 1))

    def test_stop_before_sending_and_no_second_send(self):
        executor, order = self.codex(), Outbound("R-1", "标题", ReturnContract(1, ("title",)))
        self.assertIsNone(executor.cancel("R-1"))
        executor.folder.mkdir()
        self.assertIsNone(executor.cancel("R-1"))
        self.assertEqual((executor.send(order, 5, nullcontext).outcome, executor.lookup("R-1").outcome), ("cancelled", "cancelled"))
        self.assertEqual(self.turns(), [])
        again = Outbound("R-2", "标题", ReturnContract(1, ("title",)))
        first = executor.send(again, 5, nullcontext)
        self.assertEqual(executor.send(again, 5, lambda: self.fail("不应再次受理")), first)
        self.assertEqual((first.outcome, len(self.turns())), ("completed", 1))


class RefuseTest(CodexCase):
    def test_unfit_environment_sends_nothing_and_recovers_once_fixed(self):
        """环境不合要求：一次也不调用，写明原因，修好后沿用原身份继续。"""
        repository = self.home / "repo"
        (repository / ".git").mkdir(parents=True)
        (self.home / ".codex").mkdir()
        cases = {
            "日常使用的": {"codex_home": self.home / ".codex"}, "先建好": {"codex_home": self.home / "没有"},
            "仓库外": {"folder": repository / "runs"}, "无法运行": {"command": ("没有这个程序",)}, "没有用 ChatGPT": {}, "API key": {}, "额外的指令": {},
        }
        prepare = {
            "没有用 ChatGPT": lambda: (self.login / "auth.json").unlink(), "API key": lambda: (self.login / "auth.json").write_text("api"),
            "额外的指令": lambda: ((self.login / "auth.json").write_text("chatgpt"), (self.login / "AGENTS.md").write_text("另有要求")),
        }
        for number, (reason, changes) in enumerate(cases.items()):
            with self.subTest(reason), mock.patch.object(Path, "home", return_value=self.home):
                prepare.get(reason, lambda: None)()
                name = f"r-{number}"
                harness = self.attach(executor=self.codex(**changes))
                harness.open_run(name, "standalone", grant(id=name))
                done = harness.submit(self.text_task(run_id=name, grant_id=name))["request"]
                self.assertEqual((done["state"], done["running"]), ("not_accepted", False))
                self.assertIn(reason, done["note"])
        self.assertEqual(self.turns(), [])
        (self.login / "AGENTS.md").unlink()
        self.assertTrue(self.attach(executor=self.codex()).resume("r-0")["positions"][0]["complete"])


if __name__ == "__main__":
    unittest.main()
