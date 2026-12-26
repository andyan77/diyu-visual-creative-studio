"""C02 提出有界变量组合，C03 归并成任务备选。只提议，不分配机会。"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

from cie.matrix import CanonicalMatrix
from contracts.codec import canonical, digest
from contracts.search import Excluded, Judgment, Question, SearchSpec, SharedDefault, TaskSpec

SOURCES = {
    "commission": "用户明确要求",
    "fact": "客观事实",
    "professional": "专业必要条件",
    "template": "模板默认设置",
    "model": "模型自行引入的假设",
    "unknown": "来源未知",
}


@dataclass(frozen=True)
class Candidates:
    tasks: tuple[TaskSpec, ...]
    excluded: tuple[Excluded, ...]
    needs: tuple[Question, ...]
    truncated: int


def limit_question(spec: SearchSpec, item: SharedDefault) -> Question:
    """同一默认、同一委托版本只对应一个问题 ID。"""
    content = {"id": item.id, "text": item.text, "source": item.source}
    materials = (spec.commission_ref, digest(content))
    return Question(
        id="Q-" + digest(["shared_limit", item.id, materials])[:16],
        kind="shared_limit",
        subject=item.id,
        text=f"“{item.text}”来自{SOURCES[item.source]}。它是否并非必要，且确实挡住了委托需要的可行选择？",
        answer_by=spec.lead,
        materials=materials,
    )


def _why_closed(spec, item: SharedDefault, answers: dict[str, Judgment]) -> str | Question | None:
    """返回不能打开的原因；还缺判断时返回问题；可以打开时返回 None。"""
    for fixed in spec.fixed:
        if item.id in fixed.locks:
            return f"“{item.text}”是用户固定的要求（{fixed.id}），不能打开"
    if item.source not in ("template", "model"):
        return f"“{item.text}”属于{SOURCES[item.source]}，保留原边界"
    question = limit_question(spec, item)
    answer = answers.get(question.id)
    if answer is None:
        return question
    if answer.answer != "confirmed":
        verdict = "不构成限制" if answer.answer == "rejected" else "未知"
        return f"主责对“{item.text}”的判断为{verdict}，保留原边界"
    return None


def propose(
    spec: SearchSpec, matrix: CanonicalMatrix, answers: dict[str, Judgment], direction_order: tuple[str, ...]
) -> Candidates:
    found: dict[str, tuple[tuple, TaskSpec]] = {}
    excluded: list[Excluded] = []
    needs: dict[str, Question] = {}
    beyond = 0
    constraints = tuple(sorted(item.id for item in spec.fixed))
    for direction in matrix.directions:
        shared = {key for key, item in matrix.defaults.items() if direction.id in item.directions}
        for use in sorted(direction.operators, key=canonical):
            limit = matrix.defaults[use.opens].priority if use.opens else None
            if use.opens:
                closed = _why_closed(spec, matrix.defaults[use.opens], answers)
                if isinstance(closed, Question):
                    needs[closed.id] = closed
                    continue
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
                    outputs=use.outputs, cost=dict(sorted(use.cost.items())), priority=direction.priority,
                )
                # 备选超出上限时，先留必保和能解除限制的行，再让各方向轮流进入。
                must = any(task_matches(task, item) for item in spec.required)
                rank = (not must, not use.opens, limit or 0, direction.priority, index, direction_order.index(direction.id), key)
                found[key] = (rank, task)
    ordered = [task for _, task in sorted(found.values(), key=lambda pair: pair[0])]
    kept = sorted(ordered[: spec.max_candidates], key=lambda task: (task.direction, task.operator, task.id))
    return Candidates(tuple(kept), tuple(excluded), tuple(needs.values()), beyond + len(ordered) - len(kept))


def task_matches(task: TaskSpec, required) -> bool:
    return task.direction == required.direction and required.operator in (None, task.operator)
