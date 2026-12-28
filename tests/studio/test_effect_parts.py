"""一项任务要几份：份数不能拿出图次数去抵；一份说不清时，其余几份怎样收场。"""

import json
import threading
import unittest

from contracts.execution import Receipt
from effect import ROLES, EffectCase
from reassign import NEW, PLACE


class PartsTest(EffectCase):
    parts = 2

    def test_outputs_are_not_traded_for_pictures(self):
        """两项任务总调用次数都是 4：一份三个视图，和两份各一个视图。份数多的不能替换进来，反过来视图多的也不能。"""
        for old, new, wide, offered in ((1, 2, "cuff_exposure", False), (2, 1, "layer_boundary", False), (1, 1, "cuff_exposure", True), (2, 2, "cuff_exposure", True)):
            with self.subTest(old=old, new=new, wide=wide):
                self.setUp()
                self.of(old, new)
                self.commission["max_outputs"] = 2 + old
                self.matrix["views"] += [{"id": name, "label": name, "text": f"{name}全身"} for name in ("side", "back")]
                self.pictures = {f"{name}全身": [str(self.shelf / "back-full.png")] for name in ("side", "back")} | self.pictures
                relation = next(item for item in self.matrix["relations"] if item["id"] == wide)
                relation["views"] = [*relation["views"], "side", "back"]
                facts = {"cuff_exposure": "两侧相同", "layer_boundary": "分界在裤腰", "goods": "灰毛衣"}
                self.facts = {name: {**facts, **known} for name, known in type(self).facts.items()}
                self.begin()
                self.now.resume("r1")
                found = self.now.deliver("r1")["feedback"]
                self.assertEqual(bool(found["offers"]), offered, found["next"])

    def stuck(self, answer):
        """替代任务要两份：第一份送出后没有下文，第二份还没有登记。之后用户给出 answer。"""
        question = self.answered("confirmed")
        self.now = self.studio({NEW: "blind"})
        submit = self.now.harness.submit
        self.now.harness.submit = lambda task, *given, **options: submit(task, *given, **options) if task.slot != "s2" else {
            "status": "LIMIT", "reason": "这一份先不登记"}
        self.now.resume("r1")
        self.now = self.studio()
        self.assertEqual((self.got(), self.slots()), ((0, 1), ["unknown"]))
        self.now.harness.executor.lookup = lambda key: None
        if answer:
            self.other.confirm("r1", question, answer)

    def slots(self):
        return [item["state"] for item in self.now.query("r1")["positions"] if item["position"].startswith(f"{PLACE}/")]

    def test_the_rest_follows_once_a_part_is_surely_taken(self):
        """执行端收下过第一份，只是没有下文：这项任务已经派发，用户改口也照做完其余的。"""
        for answer in (None, "rejected"):
            with self.subTest(answer):
                self.setUp()
                self.stuck(answer)
                self.now.resume("r1")
                self.assertEqual((self.got(), self.slots()), ((0, 2), ["unknown", "received"]))

    def test_giving_up_one_that_was_taken_does_not_end_it(self):
        """执行端确实收下过、只是没有下文的一份，用户放弃了：这项任务早已派发，不说到此为止，其余的照做。"""
        self.stuck(None)
        self.busy(0)
        self.shift = 61
        self.now.resume("r1")
        self.now.resume("r1", self.last()["request_id"], {"choice": "abandon", "by": "local-user", "basis": "不等了"})
        self.assertEqual((self.got(), self.slots()), ((0, 1), ["abandoned", "not_accepted"]))
        self.assertNotIn("到此为止", self.now.query("r1")["feedback"]["next"])
        self.quiet()
        self.now.resume("r1")
        self.assertEqual((self.got(), self.slots()), ((0, 2), ["abandoned", "received"]))

    def lost(self, answer):
        """第一份开始送达后中断，说不清执行端是否收下。"""
        question = self.answered("confirmed")
        submit, work = self.now.harness.submit, self.now.harness.executor

        def broken(request, timeout, accepting):
            with accepting():
                raise ConnectionError("收下之前断了")
        work.send = broken
        self.now.harness.submit = lambda task, *given, **options: submit(task, *given, **options) if task.slot != "s2" else {
            "status": "LIMIT", "reason": "这一份先不登记"}
        self.now.resume("r1")
        self.quiet()
        if answer:
            self.other.confirm("r1", question, answer)
        return next(item["request_id"] for item in self.now.query("r1")["positions"] if item["position"] == f"{PLACE}/s1")

    def quiet(self):
        """换一个会话，执行端仍说不清。"""
        self.now = self.studio()
        self.now.harness.executor.lookup = self.now.harness.executor.cancel = lambda key: None

    def busy(self, unclear):
        """执行端前 unclear 次收下之前就断，说不清，其余都不受理。返回说不清的那几笔。"""
        lock, went = threading.Lock(), []

        def send(request, timeout, accepting):
            with lock:
                went.append(request.request_id)
                last = len(went) > unclear
            if last:
                return Receipt("not_accepted", reason="忙")
            with accepting():
                raise ConnectionError("收下之前断了")
        self.now.harness.executor.send = send
        return went

    def given_up(self, answer, parts, lose=False):
        """要 parts 份：一份没有被受理，其余到截止都说不清，用户放弃其中一份。一份都没有确实收下。"""
        self.of(parts, parts)
        question = self.answered(answer)
        went = self.busy(parts - 1)
        self.now.resume("r1")
        first = went[0]
        self.quiet()
        self.busy(0)
        picture = self.now.harness.store.originals / self.picture(ROLES)
        content = picture.read_bytes()
        if lose:
            picture.unlink()
        self.shift = 61
        self.now.resume("r1")
        self.assertEqual(sorted(self.slots()), ["not_accepted", *["unresolved"] * (parts - 1)])
        self.now.resume("r1", first, {"choice": "abandon", "by": "local-user", "basis": "不等了"})
        self.quiet()
        return question, lambda: picture.write_bytes(content)

    def test_giving_up_ends_it_for_good(self):
        """一份都没有确实收下时用户放弃：依据变没变、放弃的是不是全部，都到此为止。怎样再推进都不再发，也不换任务。"""
        for name, answer, parts, lose in (
                ("依据没变", "confirmed", 2, False), ("依据丢失又恢复", "confirmed", 2, True),
                ("原任务", "rejected", 2, False), ("另一份还说不清", "confirmed", 3, False)):
            with self.subTest(name):
                self.setUp()
                question, back = self.given_up(answer, parts, lose)
                task, calls = self.tasks()["o3"], self.calls()
                self.assertIn("其余几份不再发出，这个机会到此为止", self.now.query("r1")["feedback"]["next"])
                for act in (lambda: self.now.resume("r1"), back, lambda: self.now.resume("r1"), lambda: self.start(self.now),
                            lambda: self.now.confirm("r1", question, "rejected"), lambda: self.now.resume("r1"),
                            lambda: setattr(self, "shift", 3601), lambda: self.now.resume("r1")):
                    act()
                    self.quiet()
                    view = self.now.query("r1")
                    self.assertEqual((self.got(), self.calls(), self.tasks()["o3"], view["complete"]), ((0, 0), calls, task, False))
                    self.assertIn("其余几份不再发出，这个机会到此为止", view["feedback"]["next"])
                self.assertEqual((view["gaps"], self.now.deliver("r1")["status"], len(self.now.deliver("r1")["list"])), ([], "OK", 2), "其他机会照常")

    def test_a_part_found_taken_brings_the_rest(self):
        """放弃一份之后，另一份还在对账：其余的先不发，照实写明在等它。查明已经收下就照做其余的，没有收下就到此为止。"""
        for taken in (True, False):
            with self.subTest(taken=taken):
                self.setUp()
                key = self.one_left()
                if taken:
                    self.found(key)
                else:
                    self.now.harness.executor.lookup = lambda name: Receipt("not_accepted", reason="从未受理") if name == key else None
                for _ in range(2):
                    # 对账按登记的先后进行，排在它前面的那份下一次才发。
                    self.now.resume("r1")
                view = self.now.query("r1")
                self.assertEqual((self.got(), sorted(self.slots()), view["complete"]), (
                    ((0, 1), ["abandoned", "received", "received"], False) if taken else ((0, 0), ["abandoned", "not_accepted", "not_accepted"], False)))
                self.assertEqual("其余几份不再发出，这个机会到此为止" in view["feedback"]["next"], not taken)

    def test_a_result_after_the_deadline_brings_nothing(self):
        """放弃一份、另一份也到截止停位之后，才查到它的完整结果：只用于对账。其余的不发，说明不变。"""
        key = self.one_left()
        self.shift = 200
        self.now.resume("r1")
        self.quiet()
        before = self.now.query("r1")["feedback"]["next"]
        self.assertEqual((sorted(self.slots()), "其余几份不再发出，这个机会到此为止" in before), (["abandoned", "not_accepted", "unresolved"], True))
        self.found(key)
        for _ in range(2):
            self.now.resume("r1")
        self.assertTrue(self.now.harness.query("r1", key)["request"]["raw"], "结果确实到了")
        view = self.now.query("r1")
        self.assertEqual((self.got(), sorted(self.slots()), view["feedback"]["next"], view["complete"]),
                         ((0, 0), ["abandoned", "not_accepted", "unresolved"], before, False))

    def one_left(self):
        """要 3 份：一份没有被受理，一份到截止由用户放弃，一份还在对账。返回还在对账的那一笔。"""
        self.of(3, 3)
        self.answered("confirmed")
        went = self.busy(1)
        self.now.resume("r1")
        self.quiet()
        later, self.shift = self.busy(1), 61
        self.now.resume("r1")
        self.assertEqual(sorted(self.slots()), ["not_accepted", "unknown", "unresolved"])
        self.now.resume("r1", went[0], {"choice": "abandon", "by": "local-user", "basis": "不等了"})
        self.quiet()
        self.now.resume("r1")
        self.assertEqual((self.got(), sorted(self.slots())), ((0, 0), ["abandoned", "not_accepted", "unknown"]))
        told = self.now.query("r1")["feedback"]["next"]
        self.assertIn("其余几份先不发。对账查明另一份已经收下，才会做完其余的；没有收下或到截止仍查不清，就到此为止", told)
        self.assertNotIn("不再发出", told)
        return later[0]

    def found(self, key):
        """执行端查得到这一笔的完整结果。"""
        raw = json.dumps([{"proposal": "一直垂到胯下，下摆收尾", "key_relations": ["分界落在下摆"], "conditions": [], "note": "无"}], ensure_ascii=False)
        sent = self.now.harness.query("r1", key)["request"]["sent_ref"]
        self.now.harness.executor.lookup = lambda name: Receipt("completed", raw, received_digest=sent) if name == key else None

    def test_the_end_when_nothing_can_be_told(self):
        """始终说不清、依据又变了：其余的先不发。用户放弃那一份之后也不再发，到此为止，如实写明没有做完。

        依据没变的，放弃之前已经接着发出并收下了其余的，结果不变。
        """
        for answer, rest in (("rejected", 0), (None, 1)):
            with self.subTest(answer):
                self.setUp()
                key = self.lost(answer)
                self.now.resume("r1")
                self.assertEqual(self.got(), (0, rest))
                if answer:
                    self.assertIn("其余几份先不发", self.now.query("r1")["feedback"]["next"])
                self.shift = 3601
                self.now.resume("r1")
                self.assertEqual(self.slots()[0], "unresolved")
                self.now.resume("r1", key, {"choice": "abandon", "by": "local-user", "basis": "不等了"})
                for _ in range(2):
                    self.quiet()
                    done = self.now.resume("r1")
                    self.assertEqual((self.got(), done["complete"], done["refused"], done["feedback"]["waiting"]), ((0, rest), False, [], []))
                if answer:
                    self.assertIn("其余几份不再发出，这个机会到此为止", done["feedback"]["next"])
                    report = self.now.deliver("r1")
                    action, = [item["reason"] for item in report["actions"] if item["target"] == f"{PLACE}/s2"]
                    self.assertEqual((report["status"], report["complete"], "按原计划派发" in action), ("OK", False, False))


if __name__ == "__main__":
    unittest.main()
