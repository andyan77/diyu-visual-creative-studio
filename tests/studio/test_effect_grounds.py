"""决定之后、执行端收下之前，回答以外的依据变了：影响这次决定的拦下重来，不影响的不拦，也不白花次数。"""

import unittest

from effect import MOMENTS, ROLES, AlikeCase


class GroundTest(AlikeCase):
    def test_what_changes_the_decision_stops_it(self):
        """依据的图丢了，或主责改出了还没看过的新版：替代任务不再收下，先留着，到时按原计划。"""
        acts = {"图丢了": lambda: self.lose(self.picture(ROLES)), "改版": self.improved}
        for name, act in acts.items():
            for moment in MOMENTS:
                with self.subTest(name, moment=moment):
                    self.setUp()
                    self.answered("confirmed")
                    self.during(moment, act)
                    self.assertEqual(self.got(), (0, 1) if moment == "收下后" else (0, 0))
                    self.shift = 3601
                    self.now.resume("r1")
                    self.assertEqual(self.got(), (0, 1) if moment == "收下后" else (1, 0))

    def test_just_enough_room_is_enough(self):
        """余量刚好够构思加出图：自己登记时占去的那一次不算余量变少，照常改派并有图。"""
        self.grant["uses"].append("text_task")
        self.answered("confirmed")
        self.spend(2)
        self.now.resume("r1")
        self.assertEqual((self.got(), self.calls(), self.now.query("r1")["complete"]), ((0, 1), 0, True))

    def test_what_comes_back_after_the_deadline_is_too_late(self):
        """到了时限才按原计划的：正在发出时依据的图又找回来了，不再改派，也不白花次数。"""
        for moment in ("登记前", "登记后", "送达时"):
            with self.subTest(moment):
                self.setUp()
                self.answered("confirmed")
                place = self.now.harness.store.originals / self.picture(ROLES)
                content = place.read_bytes()
                place.unlink()
                self.shift = 3601
                self.during(moment, lambda: place.write_bytes(content))
                self.assertEqual((self.got(), self.grant["limits"]["calls"] - self.calls()), ((1, 0), 6))

    def test_what_does_not_matter_is_let_through(self):
        """确认了一组无关的合并；过了时限正按原计划发出时才拒绝或跳过；同意之后又原样同意一次。都不拦。"""
        for name in ("无关的合并", "到时才拒绝", "到时才跳过", "再同意一次"):
            for moment in MOMENTS:
                with self.subTest(name, moment=moment):
                    self.setUp()
                    late = name.startswith("到时")
                    question = self.answered(None if late else "confirmed")
                    self.shift = 3601 if late else 0
                    act = {
                        "无关的合并": lambda: self.other.confirm("r1", self.merging(), "confirmed"), "到时才拒绝": lambda: self.other.confirm("r1", question, "rejected"),
                        "到时才跳过": lambda: self.other.confirm("r1", question, "skipped"),
                        "再同意一次": lambda: self.other.confirm("r1", question, "confirmed")}[name]
                    self.assertEqual(self.during(moment, act)["status"], "OK")
                    self.assertEqual((self.got(), self.done["complete"]), ((1, 0) if late else (0, 1), True))
                    self.assertEqual(self.grant["limits"]["calls"] - self.calls(), 6, "没有白花")


if __name__ == "__main__":
    unittest.main()
