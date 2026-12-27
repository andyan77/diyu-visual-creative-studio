"""留下的机会交出去过，但能证明执行端从未收下：不算派发，每次再发之前都按现在的依据重新决定。"""

import contextlib
import time
import unittest

from reassign import NEW, OLD, PLACE, ROLES, FeedbackCase


class NeverTakenTest(FeedbackCase):
    def swapped(self, fault="reject"):
        """用户同意改派，替代任务的第一次发送出了 fault。返回用户确认的那个问题。"""
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        self.now = self.studio({NEW: fault})
        self.now.resume("r1")
        return question

    def last(self):
        """这个机会最后一笔请求。"""
        return next(item for item in self.now.query("r1")["positions"] if item["position"] == f"{PLACE}/s1")

    def settled(self, want):
        """再恢复一次、重启后再恢复一次，执行端收到的都不变，整次运行已经完成。"""
        for turn in ("再来一次", "重启后"):
            self.now.resume("r1")
            self.assertEqual(self.got(), want, turn)
            self.now = self.studio()
        self.assertTrue(self.now.query("r1")["complete"])

    def test_a_change_of_mind_takes_effect(self):
        """替代任务没有被收下，用户改口：不说来不及，按原计划执行，只多用没被收下的那一次。"""
        question = self.swapped()
        self.assertEqual((self.got(), self.now.query("r1")["feedback"]["sent"]), ((0, 0), False))
        before = self.now.query("r1")["balance"]
        said = self.now.confirm("r1", question, "rejected")
        self.assertEqual((said["status"], "已经派发" in said["next"], "按原计划派发" in said["next"]), ("OK", False, True), said)
        done = self.now.resume("r1")
        self.assertEqual((self.got(), done["refused"]), ((1, 0), []))
        self.assertEqual({name: before[name] - amount for name, amount in done["balance"].items() if name in ("calls", "images")}, {"calls": 2, "images": 1})
        self.assertTrue(self.tasks()["o3"].startswith(OLD))
        self.settled((1, 0))

    def test_what_still_stands_is_sent_again(self):
        self.swapped()
        self.assertIn("改派依据已经齐全", self.now.query("r1")["feedback"]["next"])
        self.now.resume("r1")
        self.settled((0, 1))
        self.assertEqual(len(self.last()["requests"]), 1, "依据没变，沿用原来的身份")

    def test_agreeing_after_the_original_was_turned_away(self):
        """反过来也一样：原任务没有被收下，时限之内用户又同意了，就换。"""
        question = self.offered()
        self.now.confirm("r1", question, "rejected")
        self.now = self.studio({OLD: "reject"})
        self.now.resume("r1")
        self.assertEqual((self.got(), self.now.confirm("r1", question, "confirmed")["status"]), ((0, 0), "OK"))
        self.now.resume("r1")
        self.settled((0, 1))

    def test_the_original_turned_away_after_the_deadline_stays(self):
        question = self.offered()
        self.shift = 3601
        self.now = self.studio({OLD: "reject"})
        self.now.resume("r1")
        self.assertEqual((self.got(), self.now.confirm("r1", question, "confirmed")["status"]), ((0, 0), "DENIED"))
        self.now.resume("r1")
        self.settled((1, 0))

    def test_every_break_in_the_way_back(self):
        """换回途中每一步都可能中断：登记了没发、发送方在送达前中断、撤回后还没登记、原任务登记了没发。"""
        def stop(*given, **options):
            raise KeyboardInterrupt
        for name in ("替代任务登记了没发", "替代任务送达前中断", "撤回后还没登记", "原任务登记了没发"):
            with self.subTest(name):
                self.setUp()
                question = self.offered()
                self.now.confirm("r1", question, "confirmed")
                if name == "替代任务登记了没发":
                    self.now.harness._dispatch = stop
                elif name == "替代任务送达前中断":
                    self.now.harness.executor.send = lambda *given: (_ for _ in ()).throw(ConnectionError("还没有交给执行端"))
                else:
                    self.now = self.studio({NEW: "reject"})
                with contextlib.suppress(KeyboardInterrupt):
                    self.now.resume("r1")
                self.now = self.studio()
                self.now.confirm("r1", question, "rejected")
                if name == "撤回后还没登记":
                    self.now._dispatch = stop
                if name == "原任务登记了没发":
                    self.now.harness._dispatch = stop
                if "撤回" in name or "原任务" in name:
                    with self.assertRaises(KeyboardInterrupt):
                        self.now.resume("r1")
                    self.now = self.studio()
                self.assertEqual(self.got(), (0, 0))
                self.assertEqual(self.now.resume("r1")["refused"], [])
                self.settled((1, 0))

    def test_a_change_of_mind_around_the_moment_of_taking(self):
        """另一会话在登记之后、收下之前改口：同一次 resume 就按原计划发。收下之后、返回之前改口：明说已经派发。"""
        for name, want in (("收下之前", (1, 0)), ("收下之后", (0, 1))):
            with self.subTest(name):
                self.setUp()
                question = self.offered()
                self.now.confirm("r1", question, "confirmed")
                other, self.now, said = self.now, self.studio(), []
                target, hook = (self.now.harness, "_dispatch") if name == "收下之前" else (self.now.harness.executor, "_answer")
                work = getattr(target, hook)

                def step(*given):
                    if not said:
                        said.append(other.confirm("r1", question, "rejected")["next"])
                    return work(*given)
                setattr(target, hook, step)
                done = self.now.resume("r1")
                self.assertEqual((self.got(), done["refused"], "已经派发" in said[0]), (want, [], name == "收下之后"), said)
                self.settled(want)

    def test_what_cannot_be_told_is_treated_as_taken(self):
        """说不清是否收下的不换回，说明里不说已经派发，也不说有成果。查明没有收下，才按改口后的办。"""
        question = self.swapped("blind")
        said = self.now.confirm("r1", question, "rejected")["next"]
        self.assertEqual(("说不清" in said, "已经派发" in said, "照常保留" in said), (True, False, False), said)
        self.now.resume("r1")
        self.assertEqual(self.got(), (0, 1))
        self.shift = 3601
        self.now.resume("r1")
        self.assertEqual((self.got(), self.last()["state"], "说不清" in self.now.query("r1")["feedback"]["next"]), ((0, 1), "unresolved", True))
        self.assertIn("请用户决定", self.now.query("r1")["feedback"]["next"])
        self.now.resume("r1", self.last()["request_id"], {"choice": "abandon", "by": "local-user", "basis": "不等了"})
        self.now.resume("r1")
        self.assertEqual((self.got(), "已决定放弃" in self.now.query("r1")["feedback"]["next"]), ((0, 1), True))

    def test_once_proven_untaken_it_goes_back(self):
        """开始送达之后中断，先是说不清。对账查明执行端没有收下，同一次 resume 就按改口后的办。"""
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        lookup = self.now.harness.executor.lookup

        def broken(request, timeout, accepting):
            with accepting():
                raise ConnectionError("执行端收下之前断了")
        self.now.harness.executor.send, self.now.harness.executor.lookup = broken, lambda key: None
        self.now.resume("r1")
        self.assertIn("说不清", self.now.confirm("r1", question, "rejected")["next"])
        self.now.resume("r1")
        self.assertEqual((self.got(), self.last()["state"]), ((0, 0), "unknown"))
        self.now = self.studio()
        answer = {"outcome": "not_accepted", "reason": "查明没有收下"}
        self.now.harness.executor.lookup = lambda key: answer if key == self.last()["request_id"] else lookup(key)
        self.now.resume("r1")
        self.settled((1, 0))

    def test_one_stopped_at_the_gate_goes_back(self):
        """执行端磨蹭到单次时限，被拦在收下之前：状态是失败，但从未收下，改口照样算数，不改口也不自动重发。

        执行端确认了停止和没有确认停止的都一样。
        """
        for answer, want in (("rejected", (1, 0)), ("confirmed", (0, 0))):
            for sure in (True, False):
                with self.subTest(answer, sure=sure):
                    question = self.late_at_the_gate(sure)
                    self.assertNotIn("已经派发", self.now.confirm("r1", question, answer)["next"])
                    self.now.resume("r1")
                    self.assertEqual(self.got(), want)

    def late_at_the_gate(self, sure=True):
        """用户同意改派，替代任务拖到单次时限也没有走到收下。sure 为假时，执行端说不清有没有停止。"""
        self.setUp()
        self.grant["request_timeout_s"] = 1
        self.grant["uses"].append("text_task")
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        executor, send = self.now.harness.executor, self.now.harness.executor.send

        def slow(request, timeout, accepting):
            time.sleep(timeout + .2)
            return send(request, timeout, accepting)
        executor.send = slow
        if not sure:
            executor.cancel = lambda key: None
        self.now.resume("r1")
        self.settle()
        self.now = self.studio()
        self.assertEqual((self.got(), self.last()["state"]), ((0, 0), "failed"))
        return question

    def test_grounds_other_than_answers_are_checked_when_named(self):
        """依据的图丢了，回答没有变：指明这一笔重出或恢复，也不能把它发出去。"""
        self.late_at_the_gate()
        self.lose(next(item["ref"] for item in self.now.harness.previews("r1")["previews"] if item["candidate"] == self.id_of(ROLES)))
        for work in (lambda key: self.now.redo("r1", key, "user_request"), lambda key: self.now.resume("r1", key)):
            self.assertEqual((work(self.last()["request_id"])["status"], self.got()), ("CONFLICT", (0, 0)))

    def test_what_it_still_needs_is_counted_from_the_start(self):
        """登记了没发的占用不算用掉；从未收下的，说明里照样按从头做完核余量。"""
        self.grant["uses"].append("text_task")
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        self.spend(2)
        with contextlib.suppress(KeyboardInterrupt):
            self.now.harness._dispatch = lambda *given: (_ for _ in ()).throw(KeyboardInterrupt)
            self.now.resume("r1")
        self.now = self.studio()
        self.assertIn("改派依据已经齐全", self.now.query("r1")["feedback"]["next"])
        self.now.resume("r1")
        self.settled((0, 1))
        question = self.late_at_the_gate()
        self.spend(1)
        self.assertIn("calls 的余量不够做完", self.now.confirm("r1", question, "rejected")["next"])

    def test_one_taken_but_not_yet_noted_is_not_replaced(self):
        """执行端已经收下、这边还没来得及登记时中断：没有受理的记录，也不能当成没有收下。"""
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        executor, save = self.now.harness.executor, self.now.harness.executor._save

        def broken(key, entry):
            save(key, entry)
            if entry["received"]:
                raise ConnectionError("收下之后断了")
        executor._save = broken
        self.now.resume("r1")
        self.now = self.studio()
        self.now.confirm("r1", question, "rejected")
        for _ in range(2):
            self.now.resume("r1")
            self.assertEqual((self.got(), self.now.query("r1")["feedback"]["sent"]), ((0, 1), True))

    def test_naming_the_request_does_not_get_around_it(self):
        """指明这一笔恢复、决定再执行或重出，都不能把依据已经失效的发出去。"""
        question = self.swapped()
        key = self.last()["request_id"]
        self.now.confirm("r1", question, "rejected")
        for name, work in {
            "恢复": lambda: self.now.resume("r1", key),
            "决定": lambda: self.now.resume("r1", key, {"choice": "reexecute", "by": "local-user", "basis": "再试"}),
            "重出": lambda: self.now.redo("r1", key, "user_request")}.items():
            with self.subTest(name):
                self.assertEqual((work()["status"], self.got()), ("CONFLICT", (0, 0)))
        self.now.resume("r1")
        self.settled((1, 0))

    def test_a_worn_out_replacement_does_not_block_the_original(self):
        """替代任务三次都没有被收下，用户改口后原任务照样能发，不必再请用户决定。"""
        question = self.swapped()
        for _ in range(2):
            self.now = self.studio({NEW: "reject"})
            self.now.resume("r1")
        self.assertIn("须由用户决定", self.now.resume("r1")["refused"][0]["reason"])
        self.now.confirm("r1", question, "rejected")
        self.assertEqual(self.now.resume("r1")["refused"], [])
        self.settled((1, 0))

    def test_after_a_stop_nothing_goes_out(self):
        """撤权之后改口：不再发任何一项，也不说还会派发。"""
        question = self.swapped()
        self.now.revoke("r1", "local-user", "停")
        said = self.now.confirm("r1", question, "rejected")["next"]
        self.assertEqual(("撤权" in said, "resume" in said), (True, False), said)
        self.now.resume("r1")
        self.assertEqual(self.got(), (0, 0))


if __name__ == "__main__":
    unittest.main()
