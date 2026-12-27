"""接续时在每个写事务前后中断的共用部分。几个文件分着跑，各负责一部分写事务。"""

import shutil
import threading
from contextlib import contextmanager

from casting import CastingCase

SHARES = 3


def aim(*names):
    return [{"relation": "scene", "effect": name} for name in names]


class InterruptedCase(CastingCase):
    """turn 是这个文件负责的那几个写事务：序号除以 SHARES 的余数。"""

    turn = 0

    def walk(self):
        """在接续的每个写事务之前和之后各中断一次，重启后用同样的输入接着做：每项构思和图都只收下一次，结果相同。

        执行端收下之后、给出结果之前中断的，核实已停止也不自动重做，等用户重出那一项。发送次数照实累计，重试也算。
        """
        self.begin()
        self.ok(self.now.lock("r1", self.of("home"), "cast"))
        self.settle()
        ready = self.home.parent / f"{self.home.name}-ready"
        shutil.copytree(self.home, ready)
        self.addCleanup(shutil.rmtree, ready)

        def go():
            return self.extend(grant=self.another(), fill=aim("studio"))
        whole = self.ok(go())
        self.settle()
        wanted, at, moments = self.outcome(whole), self.turn, 0
        while True:
            for after in (False, True):
                shutil.rmtree(self.home)
                shutil.copytree(ready, self.home)
                self.studio()
                broke = self.break_at(at, after)
                try:
                    go()
                except KeyboardInterrupt:
                    pass
                self.settle()
                if not broke():
                    self.assertGreater(moments, 6)
                    return
                moments += 1
                with self.subTest(write=at, after=after):
                    self.studio()
                    done = go()
                    for _ in range(2):
                        if done["status"] != "OK" or not done["complete"]:
                            done = self.now.resume("r2") if self.now.query("r2")["status"] == "OK" else go()
                    stopped = [item for item in done["positions"] if item["state"] == "failed"]
                    for item in stopped:
                        self.ok(self.now.redo("r2", item["request_id"], "user_request"))
                        done = self.now.resume("r2")
                    self.assertLessEqual(len(stopped), 1)
                    self.assertEqual(self.outcome(done, stopped), wanted)
            at += SHARES

    def outcome(self, done, stopped=()):
        """stopped 是中断后由用户重出过的，各多收一次，那一次的张数按上界占着。"""
        self.ok(done)
        mine, more = self.mine("r2"), [item["use"] for item in stopped]
        self.assertEqual(done["balance"]["calls"], 40 - sum(row["attempts"] for row in mine))
        return {
            "收下": (self.got("摄影棚", "idea") - more.count("ideation"), self.got("立在纯色背景前", "image") - more.count("preview")),
            "张数": done["balance"]["images"] + more.count("preview"), "计划": done["plan"]["rows"],
            "缺图": done["gaps"], "带来": sorted(self.now.harness.recorded("r2", "candidate")), "锁定": self.now.locks("r2")}

    def break_at(self, number, after):
        """第 number 个写事务之前或之后，这个会话就此中断，之后什么也写不进去。"""
        store, seen = self.now.harness.store, {"count": 0, "dead": False}
        write, lock, inside = store.write, threading.Lock(), threading.local()

        @contextmanager
        def counted():
            if getattr(inside, "depth", 0):
                with write() as db:
                    yield db
                return
            with lock:
                mine, seen["count"] = seen["count"], seen["count"] + 1
            if seen["dead"] or (mine == number and not after):
                seen["dead"] = True
                raise KeyboardInterrupt
            inside.depth = 1
            try:
                with write() as db:
                    yield db
            finally:
                inside.depth = 0
            if mine == number:
                seen["dead"] = True
                raise KeyboardInterrupt
        store.write = counted
        return lambda: seen["dead"]
