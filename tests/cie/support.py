"""CIE 独用时的最小输入。只依赖 contracts 和 cie。"""

import itertools
import json
from dataclasses import replace
from pathlib import Path

from cie import advance, deliver, observe, plan
from cie.observing import premise
from contracts.codec import digest, parse
from contracts.search import Commission, Matrix, SearchSpec


def direction(name, *operators, relation=None, **extra):
    return {"id": name, "relation": relation or f"r_{name}", "operators": list(operators), **extra}


def vary(text="任务", **extra):
    return {"op": "Vary", "text": text, "scope": "整身", **extra}


def matrix(directions, defaults=(), relations=None, dimensions=None):
    names = sorted({d["relation"] for d in directions})
    return {
        "schema": "matrix/2", "matrix": "m", "revision": "1",
        "dimensions": dimensions or [{"id": f"d_{n}", "type": "open"} for n in names],
        "relations": relations or [{"id": n, "dimensions": [f"d_{n}"], "observe": f"观察 {n}"} for n in names],
        "search_directions": list(directions), "shared_defaults": list(defaults),
    }


def spec(rules, **changes):
    base = {
        "schema": "search-spec/1", "commission_ref": "c" * 64, "matrix_ref": digest(parse(Matrix, rules)),
        "project": "p", "lead": "主责", "text": "委托", "facts": [], "fixed": [], "open": [], "required": [],
        "mode": "PREPLAN", "opportunities": 2, "max_outputs": 2, "max_candidates": 12, "discovery": 0, "seed": 0,
    }
    base.update(changes)
    if "opportunities" in changes and "max_outputs" not in changes:
        base["max_outputs"] = changes["opportunities"]
    return parse(SearchSpec, base)


def solve(directions, resources, judgments=(), defaults=(), **changes):
    rules = matrix(directions, defaults)
    return plan(spec(rules, **changes), rules, {}, {"calls": 99, **resources}, judgments)


def chosen(result):
    """入选行的（方向，操作）。"""
    tasks = {task.id: task for task in result.plan.tasks}
    return {(tasks[row.task_id].direction, tasks[row.task_id].operator) for row in result.plan.rows}


permutations = itertools.permutations


def four(change=None):
    """四选三样例的规范与矩阵。change 可在绑定版本前改动矩阵。"""
    folder = Path(__file__).resolve().parent.parent / "cases" / "four-pick-three"
    commission, rules, judgments = (
        json.loads((folder / f"{name}.json").read_text(encoding="utf-8")) for name in ("commission", "matrix", "judgments")
    )
    if change:
        change(rules)
    frozen = spec(
        rules, commission_ref=digest(parse(Commission, commission)), lead=commission["lead"], text=commission["text"],
        facts=commission["facts"], fixed=commission["fixed"], open=commission["open"], opportunities=3,
    )
    return frozen, rules, judgments


def split_boundary(rules, count=10):
    """把上下分界一列等义拆成多列。"""
    rules["dimensions"] = [
        {"id": f"boundary_{i}", "type": "open", "label": f"分界线索 {i}", "same_as": "boundary"} for i in range(count)
    ] + rules["dimensions"][1:]
    rules["relations"][0]["dimensions"] = [f"boundary_{i}" for i in reversed(range(count))]


# ---- 响应与决定的回放 ----

EFFECTS = ("e1", "e2", "e3")


def review_rules(confirmed_by="text", delivery=None, relations=("ra", "rb"), defaults=()):
    """每项关系各有三类作用、一个同名搜索方向，方向下有 Vary 和 Invert 两种操作。"""
    rules = matrix(
        [direction(name, vary(f"{name} 变化"), {"op": "Invert", "text": f"{name} 反转", "scope": "整身"}, relation=name) for name in relations],
        defaults,
        relations=[
            {"id": name, "dimensions": [f"d_{name}"], "observe": f"观察 {name}", "confirmed_by": confirmed_by,
             "effects": [{"id": key, "text": f"{name} 的 {key}"} for key in EFFECTS]} for name in relations
        ],
    )
    rules["delivery_directions"] = delivery or [{"id": f"看{name}", "level": "L2", "relations": [name]} for name in relations]
    return rules


class Desk:
    """冻结的一次搜索回放。候选和主责判断用简写给出，依次走真实的 observe、advance、deliver。

    works：候选名 → {task: (方向, 操作), effects: {关系: 作用}, response, verdict, develop}，缺省为合格的完整响应。
    swaps：（交付方向，候选对）→ 互换判断，只写候选对的各方向都用它。ranks：交付方向 → 排序，缺省按候选名依次排列。
    echo、unsure：提出新关系的一版 → 也做到的、说不清的几版，缺省别的都没有做到。
    """

    def __init__(self, works, rules=None, swaps=None, ranks=None, temporary=(), echo=None, unsure=None, **changes):
        self.works, self.rules, self.swaps, self.ranks = works, rules or review_rules(), swaps or {}, ranks or {}
        self.temporary, self.echo, self.unsure = temporary, echo or {}, unsure or {}
        used = sorted({work.get("task", ("ra", "Vary")) for work in works.values()} - {("open", "unspecified")})
        required = [{"direction": name, "operator": operator} for name, operator in used]
        self.spec = spec(self.rules, **{"opportunities": 4, "required": required, **changes})
        found = plan(self.spec, self.rules, {}, {"calls": 99})
        if found.status == "NEEDS":
            # 规划时问到共同默认的，一律答不构成限制。
            found = plan(self.spec, self.rules, {}, {"calls": 99}, [
                {"question_id": item.id, "answer": "rejected", "by": "主责", "basis": "规划时看不出"} for item in found.needs])
        assert found.status == "OK", found.reasons
        self.plan = found.plan
        self.tasks = {(task.direction, task.operator): task for task in self.plan.tasks}
        self.asked = []

    def task(self, name):
        return self.tasks[self.works[name].get("task", ("ra", "Vary"))]

    def candidates(self):
        return [
            {"id": name, "task_id": self.task(name).id, "task_ref": digest(self.task(name)), "proposal": work.get("text", name),
             "key_relations": ["靠"], "conditions": [], "request_id": f"R-{name}", "index": 0, "raw_ref": "r"}
            for name, work in self.works.items()
        ]

    def answer(self, question):
        """按问题给出主责的判断。"""
        self.asked.append((question.kind, question.subject))
        base, work = {"question_id": question.id, "by": "主责", "stand_in": True}, self.works.get(question.subject, {})
        if question.kind == "observation":
            return {**base, "basis": "原文", "response": work.get("response", "full"), "temporary": self.temporary,
                    **({"discovery": work["discovery"]} if work.get("discovery") else {}),
                    "effects": {key: work.get("effects", {}).get(key, "not_applicable") for key in self.relations()}}
        if question.kind == "appraisal":
            return {**base, "basis": "看过", "verdict": work.get("verdict", "qualified"), "develop": work.get("develop")}
        if question.kind == "interchange":
            where, a, b = question.subject.split(":")
            return {**base, "basis": "看过", "answer": self.swaps.get((where, a + b), self.swaps.get("".join(sorted(a + b)), "unknown"))}
        if question.kind == "echo":
            return {**base, "basis": "逐份看过", "also": self.echo, "unsure": self.unsure}
        names = question.materials[2:]
        order = self.ranks.get(question.subject, [[name] for name in sorted(names)])
        return {**base, "order": order, "reasons": {name: f"{name} 的理由" for name in names}}

    def relations(self):
        return [item["id"] for item in self.rules["relations"] if item.get("effects")]

    def observe(self):
        """先答观察，再答是否合格。"""
        seen, judged = [], []
        for kind, answers in (("observation", seen), ("appraisal", judged)):
            answers += [self.answer(q) for q in self.look(seen, judged).needs if q.kind == kind]
        return self.look(seen, judged)

    def look(self, observations=(), appraisals=()):
        return observe(self.spec, self.rules, self.plan.tasks, self.candidates(), observations, appraisals)

    def deliver(self, **policy):
        seen = self.observe()
        assert seen.status == "OK", seen.reasons
        return self.settle(seen.features, seen.verdicts, policy)

    def settle(self, features, verdicts, policy, confirms=()):
        """答完组织清单要问的。有新关系的先核是不是同一处，再问互换和排序。"""
        answers = {"interchange": [], "ranking": [], "echo": []}
        for _ in range(4):
            found = deliver(self.spec, self.rules, features, verdicts, answers["interchange"], answers["ranking"], policy, confirms, answers["echo"])
            if found.status != "NEEDS":
                break
            for question in found.needs:
                answers[question.kind].append(self.answer(question))
        return found

    def start(self):
        return advance(None, {"start": {"plan": self.plan, "matrix": self.rules}})

    def places(self, **changes):
        """任务 → 位置进展。缺省每项任务都已返回并核实送达，changes 按候选名改动。"""
        found = {}
        for row in self.plan.rows:
            mine = tuple(name for name in self.works if self.task(name).id == row.task_id)
            found[row.task_id] = {
                "position": f"{row.batch}/{row.opportunity}/s1", "task_id": row.task_id, "candidates": mine,
                **({"state": "returned", "sent": True, "visible": True} if mine else {"state": "unsent"}),
            }
        for name, change in changes.items():
            found[self.task(name).id].update(change)
        return list(found.values())

    def follow(self, places=None, twice=False, **levels):
        """依次收下全部事件，返回最后的结果。twice 时每个事件重放一次，levels 按候选名改证据级别。"""
        seen, result = self.observe(), self.start()
        events = [{"progress": item} for item in places or self.places()]
        live = {name for item in places or self.places() for name in item["candidates"]}
        features = at_level(seen.features, **levels)
        events += [{"feature": item} for item in features if item.candidate in live]
        events += [{"verdict": item} for item in judged_again(features, seen.verdicts) if item.candidate in live]
        for event in [e for e in events for _ in range(1 + twice)]:
            result = advance(result.state, event)
            assert result.status == "OK", result.reasons
        return result


def at_level(features, **levels):
    """按候选名改证据级别，其余不变。"""
    return [
        replace(item, traits={key: replace(trait, level=levels.get(item.candidate, trait.level)) for key, trait in item.traits.items()})
        for item in features
    ]


def judged_again(features, verdicts):
    """主责看过改动后的特征，仍给出同样的判断。"""
    seen = {item.candidate: premise(item) for item in features}
    return [replace(item, premise=seen[item.candidate]) for item in verdicts]


def shown(result):
    """清单上的（候选，[(方向，名次，代表的成员)]）。"""
    return [(e.candidate, [(p.direction, p.rank, p.members) for p in e.placements]) for e in result.delivery.entries]


def reasons(result):
    """方向 → {候选: 未展示原因}。"""
    return {d.direction: {item.candidate: item.reason for item in d.held} for d in result.delivery.directions}
