"""C04 搜索规划：在上限内逐一比较全部可行组合，选出整组任务并说明每行落选原因。"""

from __future__ import annotations

import itertools

from cie.matrix import Unsupported, normalize
from cie.tasks import propose, task_matches
from contracts.codec import ContractError, digest, parse, text_digest
from contracts.search import (
    Judgment, Matrix, OpenLimit, PlanResult, PlanRow, SearchSpec, TaskPlan, TaskSpec, Unselected,
)

ALGORITHM = "exhaustive/1+sha256-rank/1"
MOST_CANDIDATES = 16


def plan(spec, matrix, state, resources, judgments=()) -> PlanResult:
    """返回 TaskPlan、缺口或所需判断。resources 是各项资源的可用余量，calls 为执行次数。"""
    try:
        spec, matrix = parse(SearchSpec, spec), parse(Matrix, matrix)
        resources = parse(dict[str, int], resources, "资源快照")
        answers = {item.question_id: item for item in parse(tuple[Judgment, ...], judgments, "判断")}
        rules = normalize(matrix)
        _check(spec, matrix, rules, state, answers)
    except ContractError as error:
        return PlanResult("INVALID_INPUT", reasons=(str(error),))
    except Unsupported as error:
        return PlanResult("UNSUPPORTED", reasons=(str(error),))

    order = tuple(sorted((d.id for d in rules.directions), key=lambda name: text_digest(f"{spec.seed}:{name}")))
    candidates = propose(spec, rules, answers, order)
    if candidates.needs:
        return PlanResult("NEEDS", needs=candidates.needs)
    chosen, dropped = choose(candidates.tasks, spec, resources, order)
    if not chosen:
        reasons = _explain_gap(candidates.tasks, spec, resources)
        reasons += [f"{item.direction} 的 {item.operator}：{item.reason}" for item in candidates.excluded]
        if candidates.truncated:
            reasons.append(f"另有 {candidates.truncated} 行备选超出上限未比较，只能说明所列备选内无解")
        return PlanResult("GAP", reasons=tuple(reasons))

    position = {name: index for index, name in enumerate(order)}
    chosen.sort(key=lambda task: (not task.opens, task.opens_priority or 0, task.priority, position[task.direction], task.id))
    opened = {task.opens for task in chosen}
    unresolved = [
        OpenLimit(task.opens, f"能尝试解除它的 {task.id} 未入选：{dropped[task.id]}")
        for task in candidates.tasks if task.opens and task.opens not in opened
    ]
    return PlanResult("OK", plan=TaskPlan(
        schema="task-plan/1", spec_ref=digest(spec), matrix_ref=spec.matrix_ref, algorithm=ALGORITHM,
        direction_order=order,
        rows=tuple(PlanRow("b1", f"o{i}", task.id, digest(task)) for i, task in enumerate(chosen, 1)),
        tasks=candidates.tasks,
        unselected=tuple(Unselected(key, reason) for key, reason in dropped.items()),
        excluded=candidates.excluded, unresolved_limits=tuple(unresolved),
        truncated=candidates.truncated, resources=resources,
    ))


def _check(spec, matrix, rules, state, answers) -> None:
    if spec.matrix_ref != digest(matrix):
        raise ContractError("矩阵与 SearchSpec 绑定的版本不一致")
    if state:
        raise Unsupported("按已有搜索状态规划在 I2 接入，本版只接受空状态")
    if spec.discovery:
        raise Unsupported("开放发现在 I3 接入，本版 discovery 只能为 0")
    if not spec.opportunities or not spec.max_outputs:
        raise ContractError("机会数和最多方案份数至少为 1")
    if not 1 <= spec.max_candidates <= MOST_CANDIDATES:
        raise ContractError(f"备选行数上限应在 1 到 {MOST_CANDIDATES} 之间")
    known = {direction.id for direction in rules.directions}
    for item in spec.required:
        if item.direction not in known:
            raise ContractError(f"必保任务引用了不存在的方向 {item.direction}")
    for item in spec.fixed:
        if set(item.locks) - set(rules.defaults):
            raise ContractError(f"固定项 {item.id} 锁定了不存在的共同默认")
    for item in answers.values():
        if item.by != spec.lead:
            raise ContractError(f"判断 {item.question_id} 应由主责 {spec.lead} 作出，实际是 {item.by}")


def need(task: TaskSpec) -> dict[str, int]:
    """一行的资源需要。隔离生成时每份一次执行。"""
    return {**task.cost, "calls": task.outputs}


def _limits(tasks, spec, resources) -> list[tuple[str, int, object]]:
    """（名称，可用量，某行占用量）。所有硬限用同一方式核对。"""
    names = sorted({name for task in tasks for name in need(task)})
    return [
        ("机会", spec.opportunities, lambda task: 1),
        ("方案份数", spec.max_outputs, lambda task: task.outputs),
        *((name, resources.get(name, 0), lambda task, name=name: need(task).get(name, 0)) for name in names),
    ]


def _covers_required(combination, required) -> bool:
    """每项必保任务各占不同的一行。"""
    if not required:
        return True
    return any(
        task_matches(task, required[0]) and _covers_required(combination[:i] + combination[i + 1:], required[1:])
        for i, task in enumerate(combination)
    )


def _combinations(tasks):
    return (c for size in range(1, len(tasks) + 1) for c in itertools.combinations(tasks, size))


def choose(tasks, spec, resources, direction_order) -> tuple[list[TaskSpec], dict[str, str]]:
    """按架构第 4.2.1 节逐级比较。返回入选行与其余各行的落选原因。"""
    tasks = sorted(tasks, key=lambda task: (task.direction, task.operator, task.id))
    limits = _limits(tasks, spec, resources)
    left = [
        c for c in _combinations(tasks)
        if all(sum(map(amount, c)) <= available for _, available, amount in limits)
        and _covers_required(c, spec.required)
    ]
    dropped: dict[str, str] = {}
    for task in tasks:
        short = [f"{name} 需要 {amount(task)}，可用 {available}" for name, available, amount in limits if amount(task) > available]
        if short:
            dropped[task.id] = "；".join(short)
        elif not any(task in c for c in left):
            dropped[task.id] = "没有同时满足必保任务与各项限额的组合能包含它"

    priorities = sorted({task.priority for task in tasks})
    limit_priorities = sorted({task.opens_priority for task in tasks if task.opens})
    tiers = [
        *(
            (f"解除 {{}} 个优先级 {p} 的共同限制" if len(limit_priorities) > 1 else "解除 {} 个已核实的共同限制",
             lambda c, p=p: len({t.opens for t in c if t.opens and t.opens_priority == p}))
            for p in limit_priorities
        ),
        *(
            (f"覆盖 {{}} 个优先级 {p} 的方向" if len(priorities) > 1 else "覆盖 {} 个方向", lambda c, p=p: len({t.direction for t in c if t.priority == p}))
            for p in priorities
        ),
        ("包含 {} 种不同作用机制", lambda c: len({t.mechanism for t in c})),
        ("", lambda c: tuple(name in {t.direction for t in c} for name in direction_order)),
        ("覆盖 {} 项指定联动", lambda c: len({link for t in c for link in t.links})),
        ("安排 {} 个不同任务", len),
        ("", lambda c: tuple(t in c for t in tasks)),
    ]
    for label, value in tiers:
        if "机制" in label and not all(t.mechanism for c in left for t in c):
            continue
        best = max(map(value, left), default=None)
        kept = [c for c in left if value(c) == best]
        for task in tasks:
            if task.id not in dropped and not any(task in c for c in kept):
                mine = max(value(c) for c in left if task in c)
                dropped[task.id] = (
                    f"含此行的组合最多{label.format(mine)}，入选组合{label.format(best)}" if label
                    else "各项比较均并列，按记录的种子次序选了其他行"
                )
        left = kept
    return (list(left[0]) if left else []), dropped


def _explain_gap(tasks, spec, resources) -> list[str]:
    """列出光是满足必保任务就已超出的限额。"""
    if not tasks:
        return ["没有可用备选"]
    missing = [r for r in spec.required if not any(task_matches(t, r) for t in tasks)]
    if missing:
        return [f"必保任务 {r.direction} {r.operator or ''}".rstrip() + " 没有可用备选" for r in missing]
    enough = [c for c in _combinations(tasks) if _covers_required(c, spec.required)]
    reasons = [
        f"{name}至少需要 {least}，可用 {available}"
        for name, available, amount in _limits(tasks, spec, resources)
        if (least := min((sum(map(amount, c)) for c in enough), default=0)) > available
    ]
    return reasons or ["各项限额单独都够，合在一起没有可行组合"]
