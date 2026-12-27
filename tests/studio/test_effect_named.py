"""指明请求号不带来任何特权：只对账，有条件的发不发由同一处决定。重出和决定再执行从未收下的那一项，也先过这一处。"""

import os
import signal
import unittest

from contracts.execution import Receipt
from effect import ROLES, EffectCase
from reassign import NEW, OLD
from visual import Reader

PROBE = {"view": "full", "change": "去掉门襟上的扣子", "tells": "看分界"}


class NamedTest(EffectCase):
    probing = False

    def lead(self, question):
        if question.kind == "finding" and self.probing:
            self.finding = {"answer": "unknown", "probe": {**PROBE, "candidate": self.id_of(ROLES)}}
        return super().lead(question)

    def of_use(self, use):
        return next(item for item in self.now.query("r1")["positions"] if item["use"] == use and item["state"] == "not_accepted")

    def test_extra_work_is_not_sent_by_naming_it(self):
        """对照图和看图判断没有被受理，余量只够留给那个机会：指明它也只对账，余量不变，机会照常做完。"""
        for use in ("probe", "review"):
            with self.subTest(use):
                self.setUp()
                self.grant["limits"]["calls"], self.probing, model = 7, use == "probe", {}
                if use == "review":
                    class Model(Reader):
                        names, seen, facts, works = self.names, [], self.facts, self.effects
                    model = {"ask": None, "executor": Model}
                self.now = self.studio(**model)
                self.start(self.now)
                if use == "probe":
                    self.now.deliver("r1")
                self.now.harness.executor.send = lambda *given: Receipt("not_accepted", reason="忙")
                self.now.resume("r1") if use == "probe" else self.now.deliver("r1", judge=True)
                self.now = self.studio(**model)
                before = self.calls()
                done = self.now.resume("r1", self.of_use(use)["request_id"])
                self.assertEqual((done["status"], self.calls()), ("OK", before))
                self.assertIn({"probe": "不带请求号的 resume", "review": "deliver --judge"}[use], self.of_use(use)["next"])
                self.shift = 3601
                self.assertEqual((self.now.resume("r1")["complete"], self.got()), (True, (1, 0)))

    def test_a_killed_replacement_is_decided_after_reconciling(self):
        """送出途中进程被杀，之后依据变了。指明它恢复：对账查明没收下，不发。随后按现在的依据决定。"""
        acts = {
            "观察更正": lambda: self.correct(ROLES, effects={"layer_boundary": "unknown", "cuff_exposure": "even"}),
            "图丢了": lambda: self.lose(self.picture(ROLES)), "主责更正": lambda: self.amend("rejected"), "什么都没变": lambda: None}
        for name, act in acts.items():
            with self.subTest(name):
                self.setUp()
                self.answered("confirmed")
                child = os.fork()
                if not child:
                    try:
                        self.now.harness.executor.send = lambda *given: os.kill(os.getpid(), signal.SIGKILL)
                        self.now.resume("r1")
                    finally:
                        os._exit(3)
                os.waitpid(child, 0)
                self.now = self.studio()
                act()
                self.assertEqual(self.last()["state"], "sent")
                done = self.now.resume("r1", self.last()["request_id"])
                self.assertEqual((done["status"], self.last()["state"], self.got()), ("OK", "not_accepted", (0, 0)))
                self.assertIn("不带请求号的 resume", self.last()["next"])
                self.shift = 3601
                self.now.resume("r1")
                self.assertEqual(self.got(), (0, 1) if name == "什么都没变" else (1, 0))

    def test_a_picture_for_a_replaced_scheme_is_not_drawn_by_naming_it(self):
        for replaced in (True, False):
            with self.subTest(replaced=replaced):
                self.setUp()
                self.now = self.studio({ROLES: "reject"})
                self.start(self.now)
                key = self.of_use("preview")["request_id"]
                if replaced:
                    source = next(item for item in self.now.query("r1")["positions"] if any(ROLES in found.get("proposal", "") for found in item["items"]))
                    self.replies = {"对调衬衫与毛衣的主次": self.replies["从委托里还没有被已列关系解释的"], **{
                        name: value for name, value in self.replies.items() if not name.startswith("对调")}}
                    self.now = self.studio()
                    self.assertEqual(self.now.redo("r1", source["request_id"], "user_request")["status"], "OK")
                self.now = self.studio()
                self.assertEqual(self.now.resume("r1", key)["status"], "OK")
                self.assertEqual(sum(ROLES in text for _, text in self.texts()), 0 if replaced else 1)

    def test_ordinary_work_is_still_resent_by_naming_it(self):
        """计划里没有条件的任务没有被受理：指明它就重发，与不指明一样。"""
        self.now = self.studio({"对调衬衫与毛衣的主次": "reject"})
        self.start(self.now)
        self.assertEqual(self.now.resume("r1", self.of_use("ideation")["request_id"])["positions"][0]["state"], "received")

    def test_doing_it_again_goes_through_the_same_decision(self):
        """没被收下的替代任务三次用尽，用户改口又改回。重出和决定再执行：现在该做的才发，不该做的写明原因。"""
        for answer, status, want in (("rejected", "CONFLICT", (0, 0)), ("confirmed", "OK", (0, 1))):
            with self.subTest(answer):
                self.setUp()
                question = self.answered("confirmed")
                for _ in range(3):
                    self.now = self.studio({NEW: "reject"})
                    self.now.resume("r1")
                self.now = self.studio()
                self.other.confirm("r1", question, "rejected")
                self.other.confirm("r1", question, answer)
                decision = {"choice": "reexecute", "by": "local-user", "basis": "再试"}
                done = self.now.resume("r1", self.last()["request_id"], decision)
                self.assertEqual((done["status"], self.got()), (status, want), done.get("reasons"))
                if status == "CONFLICT":
                    self.assertIn("按原计划派发", done["reasons"][0])
                    self.now.resume("r1")
                    self.assertEqual(self.got(), (1, 0))

    def ready(self, entry):
        """走到能用这个入口发出替代任务的地方，返回用户答过的问题和这个入口。"""
        if entry == "重出":
            question = self.late_at_the_gate()
        else:
            question = self.answered("confirmed")
            for _ in range(3 if entry == "决定再执行" else 0):
                self.now = self.studio({NEW: "reject"})
                self.now.resume("r1")
        self.other, self.now = self.studio(), self.studio()
        key = self.last()["request_id"] if entry != "再次运行" else None
        return question, {
            "再次运行": lambda: self.start(self.now), "重出": lambda: self.now.redo("r1", key, "user_request"),
            "决定再执行": lambda: self.now.resume("r1", key, {"choice": "reexecute", "by": "local-user", "basis": "再试"})}[entry]

    def test_every_other_entry_checks_when_it_is_taken(self):
        """resume 以外能发出它的三个入口：没有变化就发出。登记之后、收下之前依据变了，都在收下那一刻拦住，到时按原计划。"""
        for entry in ("再次运行", "重出", "决定再执行"):
            for change in ("没变", "改口", "图丢了", "改版"):
                for moment in ("登记后", "送达时") if change != "没变" else ("送达时",):
                    with self.subTest(entry, change=change, moment=moment):
                        self.setUp()
                        question, go = self.ready(entry)
                        self.during(moment, {
                            "没变": lambda: None, "改口": lambda: self.other.confirm("r1", question, "rejected"),
                            "图丢了": lambda: self.lose(self.picture(ROLES)), "改版": self.improved}[change], go)
                        self.assertEqual(self.received(NEW), 1 if change == "没变" else 0)
                        self.shift, self.now = 3601, self.studio()
                        self.now.resume("r1")
                        self.assertEqual(self.got(), (0, 1) if change == "没变" else (1, 0))

    def test_waiting_means_nothing_of_it_is_sent(self):
        """还在等用户时，原任务从前没被收下的那一笔，指明重出也不发。"""
        self.offered()
        self.shift = 3601
        self.now = self.studio({OLD: "reject"})
        self.now.resume("r1")
        self.shift, self.now = 0, self.studio()
        self.assertEqual((self.now.redo("r1", self.last()["request_id"], "user_request")["status"], self.got()), ("CONFLICT", (0, 0)))


if __name__ == "__main__":
    unittest.main()
