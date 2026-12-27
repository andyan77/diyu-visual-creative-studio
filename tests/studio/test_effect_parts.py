"""一项任务要几份：份数不能拿出图次数去抵；一份说不清时，其余几份怎样收场。"""

import unittest

from effect import EffectCase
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

    def test_the_end_when_nothing_can_be_told(self):
        """始终说不清、依据又变了：其余的先不发。用户放弃那一份之后也不再发，到此为止，如实写明没有做完。依据没变的照做其余的。"""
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
