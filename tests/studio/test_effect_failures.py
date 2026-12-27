"""收下那一刻的重算：出了错就算没有收下；只算，不提问、不发送、不登记；与另一会话保存回答撞在一起时，不互相卡住，结果只有一种。"""

import threading
import time
import unittest

from contracts.codec import ContractError
from effect import ROLES, EffectCase


class FailureTest(EffectCase):
    def hide(self):
        """一条观察记录的原件不在了。返回放回去的办法。"""
        with self.now.harness.store.read() as db:
            row = db.execute("SELECT ref FROM records WHERE run_id = 'r1' AND kind = 'observation'").fetchone()
        place = self.now.harness.store.originals / row["ref"]
        content = place.read_bytes()
        place.unlink()
        return lambda: place.write_bytes(content)

    def test_a_check_that_breaks_sends_nothing(self):
        """两个方向都一样：重算出错就不发出，也不变成说不清、不占并发。好了之后照现在的依据发。"""
        for answer, want in (("confirmed", (0, 1)), ("rejected", (1, 0))):
            for name in ("记录不全", "对不上"):
                for at in (1, 2):
                    with self.subTest(answer, name=name, at="登记时" if at == 1 else "收下时"):
                        self.setUp()
                        self.answered(answer)
                        back = []

                        def broken():
                            if name == "对不上":
                                raise ContractError("状态与记录不一致")
                            back.append(self.hide())
                        self.rechecking(broken, at)
                        try:
                            self.now.resume("r1")
                        except OSError:
                            self.assertEqual(name, "记录不全")
                        if name == "记录不全":
                            self.assertEqual(self.got(), (0, 0))
                            back[0]()
                        self.now = self.studio()
                        view = self.now.harness.query("r1")["positions"]
                        mine = [item for item in view if item["position"].startswith("b1/o3/")]
                        self.assertNotIn(None, [request["taken"] for item in mine for request in item["requests"]])
                        self.assertEqual([item["running"] for item in mine if item["state"] == "not_accepted"], [[]] * (self.got() == (0, 0) and len(mine)))
                        self.now.resume("r1")
                        self.finish(want)

    def test_the_check_only_computes(self):
        """重算时不问人、不找执行端，也不登记问题和回答。依据变了之后才在事务外面去问。"""
        question = self.answered("confirmed")
        inside, wrong = threading.local(), []
        weigh = self.now._weigh

        def watch(owner, name):
            work = getattr(owner, name)

            def step(*given, **options):
                if getattr(inside, "on", False):
                    wrong.append((name, given[1:3]))
                return work(*given, **options)
            setattr(owner, name, step)
        for owner, name in ((self.now, "ask"), (self.now, "_resolve"), (self.now.harness, "record"), (self.now.harness, "submit"),
                            (self.now.harness.executor, "send"), (self.now.harness.executor, "lookup"), (self.now.harness.executor, "cancel")):
            watch(owner, name)

        def step(run_id, then=None):
            inside.on = bool(then)
            return weigh(run_id, then)
        amended = self.now._amended

        def done(*given):
            try:
                return amended(*given)
            finally:
                inside.on = False
        self.now._weigh, self.now._amended = step, done
        self.during("送达时", self.improved)
        self.assertEqual((wrong, self.got()), ([], (0, 0)))
        self.assertEqual(self.now.confirm("r1", question, "rejected")["status"], "OK")


class TogetherTest(EffectCase):
    """另一会话的保存与这边的收下同时进行。"""

    def say(self, question, answer):
        """在另一个线程里保存回答。返回线程和它得到的结果。"""
        said = []
        thread = threading.Thread(target=lambda: said.append(self.other.confirm("r1", question, answer)))
        thread.start()
        return thread, said

    def settled(self, thread, said, first):
        """两边都在时限内结束，执行端收到的恰好与存下的回答和说明相符。"""
        thread.join(20)
        self.assertFalse(thread.is_alive(), "卡住了")
        got, last = self.got(), first if said[0]["status"] != "OK" else self.answers()
        self.assertEqual(sum(got), 1)
        if got != ((0, 1) if last == "confirmed" else (1, 0)):
            self.assertTrue("已经派发" in said[0]["next"] or "说不清" in said[0]["next"], said)
        self.finish(got)
        return got

    def answers(self):
        (item,) = self.now.harness.recorded("r1", "rehearsal-reassign").values()
        return item["answer"]

    def test_saving_while_the_other_is_being_taken(self):
        """收下的事务正开着，另一会话来保存：等它收下之后再存。改成同意的不再收，改成拒绝的存下并写明来不及。"""
        for first, then, status, want in (("confirmed", "rejected", "OK", (0, 1)), ("rejected", "confirmed", "CONFLICT", (1, 0))):
            with self.subTest(first=first):
                self.setUp()
                question, started = self.answered(first), []

                def act():
                    started.append(self.say(question, then))
                    time.sleep(.3)
                self.rechecking(act, 2)
                self.now.resume("r1")
                thread, said = started[0]
                self.assertEqual((self.settled(thread, said, first), said[0]["status"]), (want, status))

    def test_taking_while_a_consent_is_being_saved(self):
        """保存同意的事务正开着，这边正要收下原任务：等它存好再核，改发替代任务。"""
        question = self.answered("rejected")
        agreeable, saving = self.other._agreeable, threading.Event()

        def slow(*given):
            saving.set()
            time.sleep(.3)
            return agreeable(*given)
        self.other._agreeable = slow
        dispatch, started = self.now.harness._dispatch, []

        def step(*given):
            if not started:
                started.append(self.say(question, "confirmed"))
                self.assertTrue(saving.wait(20))
            return dispatch(*given)
        self.now.harness._dispatch = step
        self.now.resume("r1")
        self.assertEqual((self.settled(*started[0], "rejected"), started[0][1][0]["status"]), ((0, 1), "OK"))

    def test_any_overlap_has_one_outcome(self):
        """不安排先后，错开不同的时间一起开始：不卡住，只派发一项，并与存下的回答和说明相符。"""
        for first, then in (("confirmed", "rejected"), ("rejected", "confirmed")):
            for number in range(8):
                with self.subTest(first=first, number=number):
                    self.setUp()
                    question = self.answered(first)
                    runner = threading.Thread(target=lambda: self.now.resume("r1"))
                    runner.start()
                    time.sleep(number * .05)
                    thread, said = self.say(question, then)
                    runner.join(20)
                    self.assertFalse(runner.is_alive(), "卡住了")
                    self.settled(thread, said, first)


if __name__ == "__main__":
    unittest.main()
