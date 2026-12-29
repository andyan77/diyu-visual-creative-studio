"""专业适配用例的共用部分：编造的收纳资料，和按步骤作答的模拟执行端。"""

import copy
import json

from support import CASES, StudioCase

from contracts.execution import Receipt
from harness import Harness
from harness.controlled import ControlledExecutor
from studio import Studio

MATERIAL = (CASES / "packing" / "material.md").read_text(encoding="utf-8")
# 每一步的正文里才有的一句。
STEPS = {
    "again": "之前的疑点里哪几条还没有解决", "space": "你没有参与起草。对照专业资料原文和这张使用表", "usage": "你是这份委托的专业主责。逐条判断",
    "requirements": "把委托里提出的要求逐条列出来", "inventory": "列一张条目清单"}


class Scribe(ControlledExecutor):
    """script 是步骤 → 依次给出的回答，用完了就一直给最后一个。asked 记下每次收到什么。"""

    script, asked = {}, []

    def _answer(self, request, text, fault, pictures):
        step = next((name for name, mark in STEPS.items() if mark in text), None)
        if not step or fault in ("fail", "partial", "garbled", "truncate"):
            return super()._answer(request, text, fault, pictures)
        self.asked.append((step, text))
        given = self.script[step]
        answer = given.pop(0) if len(given) > 1 else given[0]
        usual = super()._answer(request, text, None, pictures)
        fields = {name: value if isinstance(value, str) else json.dumps(value, ensure_ascii=False) for name, value in answer.items()}
        return Receipt("completed", json.dumps([fields], ensure_ascii=False), received_digest=usual.received_digest, received_images=usual.received_images)


class PackingCase(StudioCase):
    case, expert = "packing", "收纳专家"

    def setUp(self):
        super().setUp()
        self.good = {name: {key: self.read(value) for key, value in next(
            items for mark, items in self.replies.items() if mark in STEPS[name])[0].items()} for name in ("inventory", "requirements", "space", "usage")}
        self.good["again"] = {"left": []}
        self.replies = {}
        Scribe.script, Scribe.asked = {name: [value] for name, value in self.good.items()}, []
        self.material = {"name": "收纳手册", "version": "1", "text": MATERIAL}
        self.paths = {}

    @staticmethod
    def read(text):
        try:
            return json.loads(text)
        except ValueError:
            return text

    def studio(self, faults=None, **options):
        self.executor = Scribe(self.home / "controlled", faults, None, self.replies)
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], self.executor))
        return Studio(self.sessions[-1], **options)

    def changed(self, step, change):
        """某一步的好回答改一处。"""
        found = copy.deepcopy(self.good[step])
        change(found)
        return found

    def adapt(self, studio=None, run_id="a1", **options):
        return (studio or self.studio()).prepare(
            run_id, options.pop("commission", self.commission), options.pop("material", self.material), options.pop("grant", self.grant),
            options.pop("expert", self.expert), paths=self.paths, **options)

    def made(self, **options):
        done = self.adapt(**options)
        self.assertEqual(done["status"], "OK", done)
        return done

    def steps(self):
        return [name for name, _ in Scribe.asked]

    def go(self, done, run_id="r1", studio=None, **options):
        """产物不经修改交给 run。"""
        return (studio or self.studio()).run(run_id, done["files"]["commission"], done["files"]["matrix"], self.grant, paths=self.paths, **options)
