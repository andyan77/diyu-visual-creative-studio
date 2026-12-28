"""留下的机会的组合：现在的状态 × 依据 × 操作。每格核执行端实际收到什么、调用数、余额、现行计划和进展。

规则只有三条。还没派发时，做什么只看现在的依据：齐全就换，还可能变就等，已有结论或到时就按原计划。
派发之后，做过什么就是什么，不换也不补发，依据变了只标明。撤权之后一律不再派发，也不再换。
交出去而执行端从未收下的，不算派发，与还没派发的同样对待。
"""

import shutil
import tempfile
from pathlib import Path

from reassign import PLACE, ROLES, FeedbackCase

OLD, NEW = "改变袖口露出的数量与节奏", "借用幕布垂落的机制"
GROUNDS = ("齐全", "缺证", "用户改口", "判断更正")
SWAPPED = ("已换未发", "换后送出中", "换后已返回", "换后没收下")


class Combination(FeedbackCase):
    states = ()

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.ready = Path(folder.name)

    def setUp(self):
        """各格从同一份现场副本开始，慢机器上走到后面已过去几分钟。对账时限写长，只有“到时”才越过它。"""
        super().setUp()
        self.grant["reconcile_s"] = 1800

    def prepare(self, state):
        """走到某个状态。每种状态只跑一次，各格从它的副本开始。"""
        saved = self.ready / state
        for item in list(self.home.iterdir()):
            if item.name != "drawn":
                shutil.rmtree(item) if item.is_dir() else item.unlink()
        if not saved.exists():
            self.shift = 0
            offer, = self.begin()["feedback"]["offers"]
            (self.ready / "question").write_text(offer["question_id"], encoding="utf-8")
            changed = state in SWAPPED
            if changed:
                self.agree()
            fault = {"送出中": {OLD: "blind"}, "换后送出中": {NEW: "blind"}, "失败": {OLD: "fail"},
                     "没收下": {OLD: "reject"}, "换后没收下": {NEW: "reject"}}.get(state)
            self.now = self.studio(fault)
            if state == "已换未发":
                # 登记替换之后、派发之前中断。
                self.now._dispatch = lambda *given: (_ for _ in ()).throw(KeyboardInterrupt)
                with self.assertRaises(KeyboardInterrupt):
                    self.now.resume("r1")
            elif state != "未发":
                self.shift = 0 if changed else 3601
                self.now.resume("r1")
            self.settle()
            shutil.copytree(self.home, saved, ignore=shutil.ignore_patterns("drawn"))
        else:
            shutil.copytree(saved, self.home, dirs_exist_ok=True)
        self.shift, self.now = 0, self.studio()

    def support(self, ground):
        question = (self.ready / "question").read_text(encoding="utf-8")
        if ground == "齐全":
            self.now.confirm("r1", question, "confirmed", stand_in=True)
        if ground == "用户改口":
            self.now.confirm("r1", question, "rejected", stand_in=True)
        if ground == "判断更正":
            self.now.confirm("r1", question, "confirmed", stand_in=True)
            self.correct(ROLES, effects={"layer_boundary": "unknown", "cuff_exposure": "even"})

    def snapshot(self):
        view = self.now.query("r1")
        row = next(item for item in view["plan"]["rows"] if item["opportunity"] == "o3")
        place = next((item for item in view["positions"] if item["position"] == f"{PLACE}/s1"), None)
        return {
            "收到": (self.received(OLD), self.received(NEW)), "余额": view["balance"], "现行": NEW if row["text"].startswith(NEW) else OLD,
            "换过": "replaces" in row, "进展": place and place["state"], "行数": len(view["plan"]["rows"]), "依据失效": (view["feedback"]["assigned"] or {}).get("stale")}

    def expected(self, state, ground, action, before):
        """按上面三条规则推出操作之后应有的样子。"""
        after, sent = dict(before), before["进展"] not in (None, "not_accepted")
        if not sent and action != "撤权":
            swap = ground == "齐全"
            wait = ground in ("缺证", "判断更正") and action != "到时"
            after["现行"], after["换过"] = (NEW, True) if swap else (OLD, False)
            if not wait:
                after["收到"], after["进展"] = ((0, 1) if swap else (1, 0)), "received"
                after["余额"] = {**before["余额"], "calls": before["余额"]["calls"] - 2, "images": before["余额"]["images"] - 1}
        if state == "换后送出中" and action == "到时":
            after["进展"] = "unresolved"
        after["依据失效"] = ground != "齐全" if after["换过"] else None
        return after

    def walk(self):
        for state in self.states:
            for ground in GROUNDS:
                if ground == "缺证" and state in SWAPPED:
                    continue
                for action in ("继续", "撤权", "到时"):
                    with self.subTest(state=state, ground=ground, action=action):
                        self.prepare(state)
                        self.support(ground)
                        before = self.snapshot()
                        if action == "撤权":
                            self.now.revoke("r1", "local-user", "停")
                            before = {**self.snapshot(), "依据失效": before["依据失效"]}
                        if action == "到时":
                            self.shift = 3601
                        want = self.expected(state, ground, action, before)
                        for turn in ("第一次", "再来一次"):
                            self.now.resume("r1")
                            self.assertEqual(self.snapshot(), want, turn)
                        self.now = self.studio()
                        self.assertEqual(self.snapshot(), want, "重启后")
