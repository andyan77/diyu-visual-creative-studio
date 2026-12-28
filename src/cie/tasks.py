"""C02 提出有界变量组合，C03 归并成任务备选。只提议，不分配机会。"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, replace

from cie.matrix import CanonicalMatrix
from cie.questions import Answers, question
from contracts.codec import canonical, digest
from contracts.codec import ContractError
from contracts.search import (
    LOCK, OPEN, UNSPECIFIED, Aim, Excluded, OperatorUse, Question, Resumed, SearchSpec, SharedDefault, TaskSpec, Want,
)

SOURCES = {
    "commission": "用户明确要求",
    "fact": "客观事实",
    "professional": "专业必要条件",
    "template": "模板默认设置",
    "model": "模型自行引入的假设",
    "unknown": "来源未知",
}
# 专业方没有声明开放发现的做法，或声明的不够用时，留给专家自己选切入点的一次。
FREE = OperatorUse(
    UNSPECIFIED, "从委托里还没有被已列关系解释的使用者、作用对象或使用过程出发，自己选一个切入点，提出一种已列关系之外的成立方式",
    "整个委托", observe="由你写明新关系在哪里能看出来")


@dataclass(frozen=True)
class Candidates:
    tasks: tuple[TaskSpec, ...]
    excluded: tuple[Excluded, ...]
    truncated: int


def limit_question(spec: SearchSpec, item: SharedDefault) -> Question:
    """同一默认、同一委托版本只对应一个问题 ID。"""
    content = {"id": item.id, "text": item.text, "source": item.source}
    text = f"“{item.text}”来自{SOURCES[item.source]}。它是否并非必要，且确实挡住了委托需要的可行选择？"
    return question("shared_limit", item.id, text, spec, content)


def firm(spec: SearchSpec, item: SharedDefault) -> str | None:
    """按来源就不能打开的，返回原因。"""
    for fixed in spec.fixed:
        if item.id in fixed.locks:
            return f"“{item.text}”是用户固定的要求（{fixed.id}），不能打开"
    if item.source not in ("template", "model"):
        return f"“{item.text}”属于{SOURCES[item.source]}，保留原边界"
    return None


def _why_closed(spec, item: SharedDefault, answers: Answers) -> str | None:
    """返回不能打开的原因，可以打开时返回 None。还缺判断时问题记在 answers 里。"""
    if reason := firm(spec, item):
        return reason
    answer = answers.get(limit_question(spec, item))
    if answer is None:
        return "等主责判断"
    if answer.answer != "confirmed":
        verdict = "不构成限制" if answer.answer == "rejected" else "未知"
        return f"主责对“{item.text}”的判断为{verdict}，保留原边界"
    return None


def propose(
    spec: SearchSpec, matrix: CanonicalMatrix, answers: Answers, direction_order: tuple[str, ...], opened: str | None = None
) -> Candidates:
    """opened 是假定已经可以打开的一项共同默认，只在反馈改派另行取得判断时使用。"""
    found: dict[str, tuple[tuple, TaskSpec]] = {}
    excluded: list[Excluded] = []
    beyond = 0
    constraints = tuple(sorted(item.id for item in spec.fixed))
    for direction in matrix.directions:
        shared = {key for key, item in matrix.defaults.items() if direction.id in item.directions}
        for use in sorted(direction.operators, key=canonical):
            limit = matrix.defaults[use.opens].priority if use.opens else None
            if use.opens and use.opens != opened:
                closed = _why_closed(spec, matrix.defaults[use.opens], answers)
                if closed:
                    excluded.append(Excluded(direction.id, use.op, closed))
                    continue
            names = sorted(use.parameters)
            values = [sorted(set(use.parameters[name])) for name in names]
            taken = list(itertools.islice(itertools.product(*values), spec.max_candidates))
            beyond += math.prod(map(len, values)) - len(taken)
            for index, combination in enumerate(taken):
                meaning = {
                    "relation": direction.relation, "operator": use.op, "parameters": dict(zip(names, combination)),
                    "scope": use.scope, "constraints": constraints, "keeps": sorted(shared - {use.opens}),
                    "opens": use.opens, "links": use.links,
                }
                key = "T-" + digest(meaning)[:12]
                if key in found:
                    reason = f"与 {key} 的关系、操作、参数、范围和约束相同，已归并，不增加机会"
                    if use.text != found[key][1].text:
                        reason += "。两处任务文本不同，若含义确有区别，请用参数或范围写明"
                    excluded.append(Excluded(direction.id, use.op, reason))
                    continue
                task = TaskSpec(
                    id=key, direction=direction.id, relation=direction.relation, operator=use.op,
                    parameters=meaning["parameters"], scope=use.scope, constraints=constraints,
                    keeps=tuple(meaning["keeps"]), opens=use.opens, opens_priority=limit, links=use.links, text=use.text,
                    observe=matrix.relations[direction.relation].observe, mechanism=use.mechanism,
                    outputs=use.outputs, cost=dict(sorted(use.cost.items())), priority=direction.priority, fills=use.fills,
                )
                # 备选超出上限时，先留必保和能解除限制的行，再让各方向轮流进入。
                must = any(satisfies(task, item) for item in (*spec.required, *spec.fill))
                rank = (not must, not use.opens, limit or 0, direction.priority, index, direction_order.index(direction.id), key)
                found[key] = (rank, task)
    ordered = [task for _, task in sorted(found.values(), key=lambda pair: pair[0])]
    kept = sorted(ordered[: spec.max_candidates], key=lambda task: (task.direction, task.operator, task.id))
    return Candidates(tuple(kept), tuple(excluded), beyond + len(ordered) - len(kept))


def discover(spec: SearchSpec, matrix: CanonicalMatrix) -> tuple[TaskSpec, ...]:
    """开放发现预留的任务：先用专业方声明的做法，按记录的种子排次序，不够时加一次不指定做法的。占用原有机会，不计方向。"""
    found: dict[str, TaskSpec] = {}
    for use in (*sorted(matrix.discovery, key=lambda use: digest([spec.seed, use])), FREE):
        meaning = {
            "relation": OPEN, "operator": use.op, "parameters": {name: sorted(values)[0] for name, values in sorted(use.parameters.items())},
            "scope": use.scope, "constraints": tuple(sorted(item.id for item in spec.fixed)), "keeps": (), "opens": None, "links": use.links}
        task = TaskSpec(
            id="T-" + digest([meaning, use.text])[:12], direction=OPEN, opens_priority=None, text=use.text, observe=use.observe,
            mechanism=use.mechanism, outputs=use.outputs, cost=dict(sorted(use.cost.items())), priority=0, **meaning)
        # 含义相同的是同一项任务，不重复占机会。份数、资源或观察点不同就是自相矛盾，无从判断该按哪一条派发。
        if found.setdefault(task.id, task) != task:
            raise ContractError(f"矩阵为开放发现声明了两条含义相同的做法“{use.text}”，但份数、资源、机制或观察点不同，请合成一条，或用参数、范围写明区别")
    if spec.discovery > len(found):
        raise ContractError(f"矩阵为开放发现声明了 {len(found) - 1} 种不同的做法，加上一次不指定做法的，最多预留 {len(found)} 次")
    return tuple(found.values())[:spec.discovery]


def rebound(task: TaskSpec, held) -> TaskSpec:
    """同一项任务换上现在有效的锁定：解除的去掉，新增的加上。要求变了就是另一项任务，编号随之重算。"""
    constraints = tuple(sorted({*(item for item in task.constraints if not item.startswith(LOCK)), *held}))
    if constraints == task.constraints:
        return task
    task = replace(task, constraints=constraints)
    meaning = {name: getattr(task, name) for name in ("relation", "operator", "parameters", "scope", "constraints", "keeps", "opens", "links")}
    return replace(task, id="T-" + digest([meaning, task.text] if task.direction == OPEN else meaning)[:12])


def aims(task: TaskSpec, want: Want | Aim) -> bool:
    """专业方认为这项任务适合尝试这一类作用。"""
    return any((aim.relation, aim.effect) == (want.relation, want.effect) for aim in task.fills)


def satisfies(task: TaskSpec, item) -> bool:
    """这项任务能否算作 item 要求的那一项：必保任务、获准补的缺项，或指定续做的任务。"""
    if isinstance(item, Aim):
        return aims(task, item)
    if isinstance(item, Resumed):
        return task.id == item.task.id
    return task.direction == item.direction and item.operator in (None, task.operator)
