"""看图选稿用例的共用部分：程序画的图、按图作答的替代判断。除执行端外都是真实模块。"""

import hashlib
import importlib.util
import json

from support import CASES, StudioCase, load

from contracts.review import OBSERVER
from harness import Harness
from harness.controlled import ControlledExecutor
from studio import Studio
from studio.intake import attach

CASE = "visual-boundary"
_spec = importlib.util.spec_from_file_location("draw_case", CASES / CASE / "draw.py")
drawing = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(drawing)

# 每张图里实际画了什么。与方案文字无关，看图的一方只能知道这些。
SEEN = {
    "invert-full": {"goods": "蓝衬衫，六粒深色扣", "layer_boundary": "分界在衬衫下摆"},
    "invert-wrong": {"goods": "蓝衬衫，四粒深色扣", "layer_boundary": "分界在衬衫下摆"},
    "rhythm-full": {"goods": "灰毛衣，下沿露出蓝衬衫", "layer_boundary": "分界在腰部"},
    "fold-full": {"goods": "灰毛衣，下沿露出蓝衬衫", "layer_boundary": "分界在腰部"},
    "rhythm-cuffs": {"cuff_exposure": "左侧露出很长，右侧很短"},
    "fold-cuffs": {"cuff_exposure": "左侧露出较长，右侧较短"},
}
EFFECTS = {"衬衫作为外露主层": ("hem_line", "even"), "左袖翻出两折": ("waist_line", "uneven"), "一侧袖口外翻": ("waist_line", "uneven")}
ORDER = ("衬衫作为外露主层", "左袖翻出两折", "一侧袖口外翻")


class VisualCase(StudioCase):
    case = CASE

    def setUp(self):
        super().setUp()
        self.shelf = self.home / "drawn"
        commission, self.pictures = drawing.prepare(self.shelf)
        self.commission, self.paths = attach(commission, self.shelf)
        self.names = {hashlib.sha256((self.shelf / f"{name}.png").read_bytes()).hexdigest(): name for name in drawing.PICTURES}
        self.asked, self.interchange = [], {"form": "confirmed", "detail": "rejected"}

    def studio(self, faults=None, executor=ControlledExecutor, **options):
        self.executor = executor(self.home / "controlled", faults, None, self.replies, self.pictures)
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], self.executor))
        return Studio(self.sessions[-1], **{"ask": self.lead, **options})

    def start(self, studio, run_id="r1", **options):
        return super().start(studio, run_id, paths=self.paths, **options)

    def wrong_picture(self):
        """把第一案的全身图画错一次，改正之后才对。"""
        key = "衬衫作为外露主层 & 视图：全身"
        good = self.pictures.pop(key)
        self.pictures = {f"{key} & 上一张图有问题": good, key: [str(self.shelf / "invert-wrong.png")], **self.pictures}

    # 替代判断

    def record(self, kind, key):
        return self.sessions[-1].recorded("r1", kind).get(key)

    def works(self, candidate):
        """候选是哪一案。改版沿用原案的写法。"""
        return next(name for name in ORDER if name in self.record("candidate", candidate)["proposal"])

    def shown(self, candidate):
        return {item["view"]: self.names[item["ref"]] for item in self.sessions[-1].previews("r1")["previews"] if item["candidate"] == candidate}

    def lead(self, question):
        """只凭问题里的图和方案作答。"""
        self.asked.append((question.kind, question.subject))
        base = {"question_id": question.id, "by": question.answer_by, "stand_in": True}
        if question.kind == "viewing":
            facts = [SEEN[self.names[ref]] for ref in question.materials if ref in self.names]
            return {**base, "by": OBSERVER, "goods": facts[0]["goods"], "seen": {k: v for fact in facts for k, v in fact.items() if k != "goods"}}
        if question.kind == "observation":
            shown, (boundary, cuff) = self.shown(question.subject), EFFECTS[self.works(question.subject)]
            flaws = [{"view": "full", "text": "六粒扣画成了四粒"}] if shown.get("full") == "invert-wrong" else []
            return {**base, "response": "full", "basis": "看图", "flaws": flaws,
                    "effects": {"layer_boundary": boundary, "cuff_exposure": cuff if "cuffs" in shown else "unknown"}}
        if question.kind == "appraisal":
            return {**base, "verdict": "qualified", "basis": "关系成立，商品无误"}
        if question.kind == "interchange":
            return {**base, "answer": self.interchange[question.subject.split(":")[0]], "basis": "看图比较"}
        names = sorted(question.materials[2:], key=lambda name: ORDER.index(self.works(name)))
        return {**base, "order": [[name] for name in names], "reasons": {name: f"{self.works(name)}更清楚" for name in names}}

    # 核对

    def drawn(self):
        """执行端实际出图的请求数。"""
        return sum(bool(entry["receipt"] and entry["receipt"].get("images")) for entry in self.executor.ledger().values())

    def ranks(self, done):
        """方向 → 按名次排好的各案。"""
        found = {}
        for item in done["list"]:
            for place in item["placements"]:
                found.setdefault(place["direction"], []).append((place["rank"], self.works(item["id"])))
        return {key: [name for _, name in sorted(names)] for key, names in found.items()}

    def id_of(self, name):
        saved = self.sessions[-1].recorded("r1", "candidate")
        return next(key for key, item in saved.items() if name in item["proposal"] and not item.get("parent"))

    def request_of(self, name, view):
        found = self.sessions[-1].previews("r1")["previews"]
        return next(item["request_id"] for item in found if (item["candidate"], item["view"]) == (self.id_of(name), view))


__all__ = ["CASE", "CASES", "EFFECTS", "ORDER", "VisualCase", "drawing", "json", "load"]
