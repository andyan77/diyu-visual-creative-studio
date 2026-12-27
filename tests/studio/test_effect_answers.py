"""决定之后、执行端收下之前，用户改了主意：两个方向、五个时点、要一份和要两份，都照收下那一刻的回答办。"""

import threading
import unittest

from effect import MOMENTS, ROLES, EffectCase
from reassign import PLACE


class AnswerTest(EffectCase):
    def walk(self, parts):
        for first, then in (("confirmed", "rejected"), ("rejected", "confirmed")):
            for moment in MOMENTS:
                with self.subTest(first=first, then=then, moment=moment, parts=parts):
                    self.setUp()
                    self.of(parts, parts)
                    question = self.answered(first)
                    said = self.during(moment, lambda: self.other.confirm("r1", question, then))
                    # 改成同意的，只有还能证明没有交出去才收。改成拒绝的随时都收。
                    kept = then == "rejected" or moment not in ("送达时", "收下后")
                    last = first if moment == "收下后" or not kept else then
                    want = (0, parts) if last == "confirmed" else (parts, 0)
                    self.assertEqual((said["status"], self.got(), self.done["complete"]), ("OK" if kept else "CONFLICT", want, True), said)
                    if then == "rejected":
                        told = {"收下后": "已经派发", "送达时": "还没收下的不会再收下"}.get(moment, "按原计划派发")
                        self.assertIn(told, said["next"])
                    # 只有恰好落在登记之后、收下之前的改口，才白用交出去的那几次。
                    wasted = parts if kept and moment in ("登记后", "送达时") else 0
                    # 两份构思交回的是同一案，只出一张图。
                    self.assertEqual(self.grant["limits"]["calls"] - self.calls(), 5 + parts + wasted)
                    self.finish(want)

    def test_one_part(self):
        self.walk(1)


class AnswersInTwoPartsTest(AnswerTest):
    def test_one_part(self):
        """这一组只走两份的。"""
        self.walk(2)

    def test_the_rest_follows_the_first_one_taken(self):
        """第一份已经收下，第二份正要收下时依据变了：同一项任务照做完，第二份不拦，也不白花次数。"""
        for name in ("改口", "图丢了", "改版"):
            with self.subTest(name):
                self.setUp()
                self.of(2, 2)
                question = self.answered("confirmed")
                act = {"改口": lambda: self.other.confirm("r1", question, "rejected"), "图丢了": lambda: self.lose(self.picture(ROLES)), "改版": self.improved}[name]
                work, turn, sent = self.now.harness.executor.send, threading.Lock(), []

                def step(*given):
                    with turn:
                        if len(sent) == 1:
                            act()
                        sent.append(1)
                        return work(*given)
                self.now.harness.executor.send = step
                self.now.resume("r1")
                tries = [item["attempts"] for place in self.now.harness.query("r1")["positions"] if place["position"].startswith(PLACE) for item in place["requests"]]
                self.assertEqual((self.got(), tries), ((0, 2), [1, 1]))


if __name__ == "__main__":
    unittest.main()
