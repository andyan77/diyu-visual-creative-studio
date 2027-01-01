"""用新版接着做 1.0.0 停下的运行：当时登记过、还没有得到可用回答的，照登记时的正文和返回约定做完，不停住，也不重复发送。"""

import contextlib
import unittest
from unittest import mock

from reassign import FeedbackCase
from visual import ORDER, Reader, VisualCase

from contracts.execution import ReturnContract
from studio import judge
from studio.app import Studio
from studio.express import FIELDS, returns
from studio.judge import ModelJudge

INVERT, RHYTHM, FOLD = ORDER
CUFF = "本次任务：改变袖口露出的数量与节奏"


@contextlib.contextmanager
def older():
    """像 1.0.0 那样登记：构思约定三栏，看图判断没有逐件核对商品，也不问普通任务有没有新关系，比较时带着单看时的依据。"""
    task, found = Studio._task, ModelJudge._found
    with mock.patch.object(Studio, "_task", lambda this, *given: task(this, *given[:7], ReturnContract(1, FIELDS))), \
            mock.patch.object(ModelJudge, "_goods", lambda *_: {}), mock.patch.object(judge, "NEW", {}), mock.patch.object(judge, "PROVED", {}), \
            mock.patch.object(ModelJudge, "_found", lambda this, name, alone=False: found(this, name, True)):
        yield


class IdeationTest(VisualCase):
    def test_every_way_an_idea_can_stop(self):
        """没有受理的沿用原身份，失败、缺项和送达不符的再执行一次。要求和返回约定都照当时的三栏。"""
        for fault, reason in (("reject", None), ("fail", "user_request"), ("garbled", "fill_gap"), ("truncate", "packaging_error")):
            with self.subTest(fault):
                self.setUp()
                with older():
                    self.start(self.studio({CUFF: fault}))
                now = self.studio()
                if reason:
                    stopped, = [item for item in now.query("r1")["positions"] if item["use"] == "ideation" and "为前序再执行" in (item["next"] or "")]
                    self.assertEqual(now.redo("r1", stopped["request_id"], reason)["status"], "OK")
                done = now.resume("r1")
                self.assertEqual((done["status"], done["complete"], done["refused"]), ("OK", True, []))
                for key in self.executor.ledger():
                    request = now.query("r1", key)["request"]
                    if request["task"]["use"] == "ideation":
                        self.assertEqual(request["task"]["returns"]["fields"], list(FIELDS))
                        self.assertTrue(request["sent_text"].endswith(returns(False)))


class ReviewTest(VisualCase):
    def test_a_question_already_asked_is_finished_as_it_was_asked(self):
        """每种判断停在没有受理、回答不能用、已收下还没有存下：接着做完，收下过的不重发，正文照当时的。"""
        marks = {"observation": "看候选", "ranking": "从最推荐开始"}
        for kind, mark in marks.items():
            for stop in ("没有受理", "回答不能用", "已收下没有存下"):
                with self.subTest(kind=kind, stop=stop):
                    self.setUp()

                    class Model(Reader):
                        names, seen, broken = self.names, [], [kind] if stop == "回答不能用" else []
                    with older():
                        now = self.studio({mark: "reject"} if stop == "没有受理" else None, executor=Model, ask=None)
                        self.start(now)
                        if stop != "没有受理":
                            # 收下之后、存下之前就断了。
                            ask = ModelJudge._send

                            def cut(this, task, again):
                                done = ask(this, task, again)
                                if mark in "".join(part.text for part in task.segments):
                                    raise KeyboardInterrupt
                                return done
                            with mock.patch.object(ModelJudge, "_send", cut), self.assertRaises(KeyboardInterrupt):
                                now.deliver("r1", judge=True)
                        else:
                            now.deliver("r1", judge=True)
                    before = {key: text for key, text in self.texts()}
                    now = self.studio(executor=Model, ask=None)
                    now.resume("r1")
                    done = now.deliver("r1", judge=True)
                    self.assertEqual((done["status"], len(done["list"])), ("OK", 3), done.get("reasons"))
                    ledger = self.executor.ledger()
                    self.assertTrue(all(len(entry["received"]) <= 1 for entry in ledger.values()))
                    asked = [place["requests"] for place in now.harness.query("r1")["positions"] if place["use"] == "review"]
                    again = [rows for rows in asked if len(rows) > 1]
                    self.assertEqual(len(again), stop == "回答不能用")
                    for first, second in again:
                        self.assertEqual(before[first["request_id"]], ledger[second["request_id"]]["received"][0])


    def test_goods_checked_the_earlier_way_still_reach_the_redraw(self):
        """合入前的写法只写结论和视图，问题另写在问题栏。已收下没有存下的，接着读得懂：问题取当时的逐项比对，不重问。"""
        class Model(Reader):
            names, seen, broken = self.names, [], []

            def observation(this, text, fields, names):
                mine = {"goods_1": "扣子六粒，原图四粒", "result_1": "不符", "flaw_full": "裤线不清楚"} if INVERT in text else {}
                return {**super().observation(text, fields, names), **mine}
        now = self.studio(executor=Model, ask=None)
        self.start(now)
        ask, columns = ModelJudge._send, {"goods_1": "逐项比对", "result_1": "结论"}

        def cut(this, task, again):
            done = ask(this, task, again)
            if "看候选" in "".join(part.text for part in task.segments):
                raise KeyboardInterrupt
            return done
        with mock.patch.object(ModelJudge, "_goods", lambda *_: columns), mock.patch.object(ModelJudge, "_send", cut), \
                self.assertRaises(KeyboardInterrupt):
            now.deliver("r1", judge=True)
        now = self.studio(executor=Model, ask=None)
        now.resume("r1")
        done = now.deliver("r1", judge=True)
        self.assertEqual((done["status"], len(done["list"])), ("OK", 2), done.get("reasons"))
        self.assertIn("商品:衬衫与毛衣 不符：扣子六粒，原图四粒；裤线不清楚", "".join(done["not_listed"][0]["reasons"]))
        self.assertTrue(all(len(entry["received"]) <= 1 for entry in self.executor.ledger().values()))


class ReplacedTest(FeedbackCase):
    def test_a_replaced_task_keeps_the_agreed_return(self):
        """替代任务没有被受理，用户又改口：原任务以它为前序接着发，返回约定须与它相同。没有改口的沿用原身份。"""
        for back in (True, False):
            with self.subTest(back=back):
                self.setUp()
                with older():
                    self.begin()
                    self.agree()
                    self.now = self.studio({"本次任务：借用幕布垂落的机制": "reject"})
                    self.now.resume("r1")
                self.now = self.studio()
                if back:
                    (key, _), = self.now.harness.recorded("r1", "rehearsal-reassign").items()
                    self.assertEqual(self.now.confirm("r1", key, "rejected", stand_in=True)["status"], "OK")
                done = self.now.resume("r1")
                self.assertEqual((done["complete"], done["refused"], self.got()), (True, [], (1, 0) if back else (0, 1)))


if __name__ == "__main__":
    unittest.main()
