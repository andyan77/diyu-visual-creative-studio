"""人物与场景分开决定的样例：约定五个场景各一版，父运行先做出两版，其余由接续补。

图是程序生成的纯色图，每张图里“实际画了什么”写在 facts。所有判断、锁定、选定都是替代数据，不代表专业质量。
"""

import hashlib
import time

from support import StudioCase

from contracts.codec import parse
from contracts.review import OBSERVER
from contracts.search import Question
from harness import Harness
from harness.controlled import ControlledExecutor, draw
from studio import Studio
from studio.intake import attach

# 方案原文里的一句 → 这一版是哪个场景。
SCHEMES = {"坐在窗边": "home", "在街头快步走过": "street", "立在纯色背景前": "studio", "站在舞台追光里": "stage", "走在田野小路上": "field"}
WANTED = tuple({"relation": "scene", "effect": name} for name in ("studio", "stage", "field"))


class CastingCase(StudioCase):
    case, rehearse = "casting", True

    def setUp(self):
        super().setUp()
        self.shelf = self.home / "drawn"
        self.shelf.mkdir()
        self.pictures, self.names = {}, {}
        self.picture("product")
        for text, name in SCHEMES.items():
            for view, words in (("full", "全景，环境"), ("face", "人物近景")):
                self.pictures[f"{text} & 这一张的视图：{words}"] = [self.picture(f"{name}-{view}")]
        for image in self.commission["images"]:
            image["path"] = str(self.shelf / image["path"])
        self.commission, self.paths = attach(self.commission, self.shelf)
        # 近景里的人物，缺省都安静。verdicts 是主责对某个场景的合格判断。
        self.people, self.verdicts, self.asked, self.shift, self.develop = {}, {}, [], 0, {}

    def picture(self, name):
        path = self.shelf / f"{name}.png"
        path.write_bytes(draw(name))
        self.names[hashlib.sha256(path.read_bytes()).hexdigest()] = name
        return str(path)

    def studio(self, faults=None, **options):
        self.executor = ControlledExecutor(self.home / "controlled", faults, None, self.replies, self.pictures)
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], self.executor, lambda: time.time() + self.shift))
        self.now = Studio(self.sessions[-1], **{"ask": self.lead, **options})
        return self.now

    def begin(self, run_id="r1", faults=None, **options):
        """父运行：两个场景都做完、出图、判过。"""
        self.studio(faults)
        self.ok(self.now.run(run_id, self.commission, self.matrix, self.grant, paths=self.paths, **{"rehearse": self.rehearse, **options}))
        return self.now.deliver(run_id)

    def extend(self, run_id="r2", parent="r1", grant=None, **options):
        return self.now.extend(run_id, parent, grant or self.grant, **options)

    def another(self, name="casting-2", **limits):
        return {**self.grant, "id": name, "limits": {**self.grant["limits"], **limits}}

    def ok(self, done):
        self.assertEqual(done["status"], "OK", done)
        return done

    # 替代判断：只凭问题里的图和方案原文作答。

    def lead(self, question):
        self.asked.append((question.kind, question.subject))
        base = {"question_id": question.id, "by": question.answer_by, "stand_in": True}
        if question.kind == "viewing":
            seen = [self.names[ref] for ref in question.materials if ref in self.names]
            spots = {"face": "cast", "full": "scene"}
            return {**base, "by": OBSERVER, "goods": "棕色手提包，方扣可见", "seen": {spots[name.rpartition("-")[2]]: f"画面是 {name}" for name in seen}}
        if question.kind == "observation":
            name, shown = self.scheme(question.subject), self.shown(question.subject)
            face = self.names[shown["face"]] if "face" in shown else None
            return {**base, "response": "full", "basis": "看图", "effects": {
                "scene": name if "full" in shown else "unknown", "cast": self.people.get(face, "calm") if face else "unknown"}}
        if question.kind == "appraisal":
            name = self.scheme(question.subject)
            return {**base, "verdict": self.verdicts.get(name, "qualified"), "basis": "看图判断", "develop": self.develop.get(name)}
        if question.kind == "interchange":
            return {**base, "answer": "rejected", "basis": "场景不同"}
        names = sorted(question.materials[2:], key=lambda name: list(SCHEMES.values()).index(self.scheme(name)))
        return {**base, "order": [[name] for name in names], "reasons": {name: "看图比较" for name in names}}

    def answer(self, run_id):
        """像主责看着问题逐条交回答一样，直到没有要问的。"""
        while True:
            done = self.now.deliver(run_id)
            if done["status"] != "NEEDS":
                return self.ok(done)
            given = {}
            for need in done["needs"]:
                asked = parse(Question, self.now.harness.recorded(run_id, "question")[need["question_id"]])
                given.setdefault(f"{asked.kind}s", []).append(self.lead(asked))
            self.assertIn(self.now.deliver(run_id, None, {"schema": "reviews/1", **given})["status"], ("OK", "NEEDS"))

    def saved(self):
        """各次运行里的方案。"""
        found = {}
        with self.now.harness.store.read() as db:
            runs = [row["run_id"] for row in db.execute("SELECT run_id FROM runs")]
        for run_id in runs:
            found |= self.now.harness.recorded(run_id, "candidate")
        return found

    def scheme(self, candidate):
        text = self.saved()[candidate]["proposal"]
        return next(name for part, name in SCHEMES.items() if part in text)

    def shown(self, candidate):
        """正在推进的运行里，这一版现在用的图。"""
        found = {}
        with self.now.harness.store.read() as db:
            runs = [row["run_id"] for row in db.execute("SELECT run_id FROM runs ORDER BY opened_at")]
        for run_id in runs:
            if self.now.harness.recorded(run_id, "candidate").get(candidate):
                found |= {item["view"]: item["ref"] for item in self.now.harness.previews(run_id)["previews"] if item["candidate"] == candidate}
        return found

    # 核对

    def of(self, name, run_id="r1", parent=False):
        saved = self.now.harness.recorded(run_id, "candidate")
        return next(key for key, item in saved.items() if self.scheme(key) == name and bool(item.get("parent")) == parent)

    def got(self, part="", use=None):
        """执行端实际收下、含这段文字的次数。use 为 image 时只数出图的。"""
        return sum(
            all(piece in text for piece in part.split(" & ")) and (use != "image" or "选稿预览图" in text) and (use != "idea" or "选稿预览图" not in text)
            for _, text in self.texts())

    def mine(self, run_id):
        """这次运行自己登记的请求。"""
        with self.now.harness.store.read() as db:
            return [dict(row) for row in db.execute("SELECT * FROM requests WHERE run_id = ? ORDER BY rowid", (run_id,))]

    def place(self, run_id, position):
        return next((item for item in self.now.query(run_id)["positions"] if item["position"] == position), None)
