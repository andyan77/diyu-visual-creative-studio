"""C04 搜索规划：在上限内逐一比较全部可行组合，选出整组任务并说明每行落选原因。"""

from __future__ import annotations

import itertools
from collections import Counter
from dataclasses import replace

from cie.matrix import Unsupported, check_effect, frozen, normalize
from cie.questions import Answers
from cie.tasks import discover, propose, task_matches
from contracts.codec import ContractError, digest, parse, text_digest
from contracts.search import (
    Judgment, Matrix, OpenLimit, PlanResult, PlanRow, SearchSpec, TaskPlan, TaskSpec, Unselected, Want,
)

ALGORITHM = "exhaustive/1+sha256-rank/1"
MOST_CANDIDATES = 16


def by_row(task: TaskSpec) -> tuple[str, str, str]:
    """与输入次序无关的规范次序。"""
    return task.direction, task.operator, task.id


def plan(spec, matrix, state, resources, judgments=()) -> PlanResult:
    """返回 TaskPlan、缺口或所需判断。resources 是各项资源的可用余量，calls 为执行次数。"""
    try:
        spec = parse(SearchSpec, spec)
        resources = parse(dict[str, int], resources, "资源快照")
        judgments = parse(tuple[Judgment, ...], judgments, "判断")
        rules = frozen(matrix, spec.matrix_ref)
        wanted = _check(spec, rules, state)
        answers, opens = Answers(spec.lead, judgments), discover(spec, rules)
    except ContractError as error:
        return PlanResult("INVALID_INPUT", reasons=(str(error),))
    except Unsupported as error:
        return PlanResult("UNSUPPORTED", reasons=(str(error),))

    order = tuple(sorted((d.id for d in rules.directions), key=lambda name: text_digest(f"{spec.seed}:{name}")))
    candidates = propose(spec, rules, answers, order)
    if answers.needs:
        return PlanResult("NEEDS", needs=answers.needs, used=answers.used)
    # 开放发现先占住原有的机会、份数和资源，其余任务在剩下的里面选。
    given = {**resources, "机会": spec.opportunities, "方案份数": spec.max_outputs}
    for opens in (opens, ()) if spec.discovery_spare else (opens,):
        spent = total({**need(task), "机会": 1, "方案份数": task.outputs} for task in opens)
        left = {name: given.get(name, 0) - spent.get(name, 0) for name in {*given, *spent}}
        short = [f"{name}不够留给开放发现：需要 {spent[name]}，可用 {given.get(name, 0)}" for name, amount in sorted(left.items()) if amount < 0]
        room = replace(spec, opportunities=max(left["机会"], 0), max_outputs=max(left["方案份数"], 0))
        chosen, dropped = ([], {}) if short else choose(candidates.tasks, room, left, order)
        if not opens or not spec.discovery_spare or _room_beside(chosen, opens, spec, rules, resources):
            break
    # 委托写明全部机会都用来开放发现时，没有定向任务也是完整的计划。
    if not chosen and (short or not opens or spec.required or (room.opportunities and room.max_outputs)):
        reasons = short or _explain_gap(candidates.tasks, room, left)
        if opens:
            reasons.append(f"其中已为开放发现预留 {len(opens)} 次")
        reasons += [f"{item.direction} 的 {item.operator}：{item.reason}" for item in candidates.excluded]
        if candidates.truncated:
            reasons.append(f"另有 {candidates.truncated} 行备选超出上限未比较，只能说明所列备选内无解")
        return PlanResult("GAP", used=answers.used, reasons=tuple(reasons))

    position = {name: index for index, name in enumerate(order)}
    chosen.sort(key=lambda task: (not task.opens, task.opens_priority or 0, task.priority, position[task.direction], task.id))
    opened = {task.opens for task in chosen}
    unresolved = [
        OpenLimit(task.opens, f"能尝试解除它的 {task.id} 未入选：{dropped[task.id]}")
        for task in candidates.tasks if task.opens and task.opens not in opened
    ]
    rows = tuple(PlanRow("b1", f"o{i}", task.id, digest(task)) for i, task in enumerate((*chosen, *opens), 1))
    spare = _spare(chosen, spec, wanted) if spec.mode == "FEEDBACK_REASSIGN" else None
    return PlanResult("OK", plan=TaskPlan(
        schema="task-plan/1", spec_ref=digest(spec), matrix_ref=spec.matrix_ref, algorithm=ALGORITHM,
        direction_order=order, rows=rows, tasks=(*candidates.tasks, *opens),
        unselected=tuple(Unselected(key, reason) for key, reason in dropped.items()),
        excluded=candidates.excluded, unresolved_limits=tuple(unresolved),
        truncated=candidates.truncated, resources=resources, mode=spec.mode, wanted=wanted,
        held=tuple(f"{row.batch}/{row.opportunity}" for row in rows if spare and row.task_id == spare.id),
    ), used=answers.used)


def _room_beside(chosen, opens, spec, rules, resources) -> bool:
    """没有写明的那次开放发现放得下：必保任务都在，它们和开放发现连同出图，资源都够。没有必保任务时，至少做得成一项定向任务。"""
    return any(
        not lacking(total(whole(rules, task) for task in (*firsts, *opens)), resources)
        for firsts in itertools.combinations(chosen, max(len(spec.required), 1)) if _covers_required(firsts, spec.required))


def _spare(chosen: list[TaskSpec], spec: SearchSpec, wanted) -> TaskSpec | None:
    """留作反馈改派的一项：换掉它不影响必保任务，也不丢掉唯一的突破办法。没有就不留。

    先选不冲着缺口去的，再选次序靠后的。留下它之后，至少还要有两项不同的任务先执行，否则不可能出现跨任务的依据。
    """
    def rest(task):
        return [other for other in chosen if other is not task]

    def aimed(task) -> bool:
        return any(aims(task, want) and not any(aims(other, want) for other in rest(task)) for want in wanted)
    free = [
        task for task in chosen
        if _covers_required(tuple(rest(task)), spec.required) and (not task.opens or task.opens in {t.opens for t in rest(task)})]
    return max(free, key=lambda task: (not aimed(task), chosen.index(task))) if free and len(chosen) > 2 else None


def aims(task: TaskSpec, want: Want) -> bool:
    """专业方认为这项任务适合尝试这一类作用。"""
    return any((aim.relation, aim.effect) == (want.relation, want.effect) for aim in task.fills)


def _check(spec, rules, state) -> tuple[Want, ...]:
    """返回已换成规范关系的 wanted。"""
    if state:
        raise Unsupported("按已有搜索状态规划随接续在 I3 接入，本版只接受空状态")
    if spec.mode == "FEEDBACK_REASSIGN" and not spec.wanted:
        known = "、".join(rules.key_relations) or "矩阵还没有声明作用类"
        raise ContractError(f"反馈改派缺 wanted：请写明需要哪类作用，每条写 relation 和 effect。可用的关系：{known}")
    if spec.mode == "FEEDBACK_REASSIGN" and not spec.wait_s:
        raise ContractError("反馈改派缺 wait_s：请写明留下的机会最多等多少秒，至少为 1")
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
    found = []
    for item in spec.wanted:
        if item.relation not in rules.names or not item.count:
            raise ContractError(f"wanted 引用了不存在的关系 {item.relation}，或数量为 0")
        found.append(replace(item, relation=rules.names[item.relation]))
        check_effect(rules.relations, found[-1], "wanted")
    if len({(item.relation, item.effect) for item in found}) < len(found):
        raise ContractError("wanted 里同一类作用写了两次")
    return tuple(found)


def need(task: TaskSpec) -> dict[str, int]:
    """一行的资源需要。隔离生成时每份一次执行。"""
    return {**task.cost, "calls": task.outputs}


def needed(matrix, task: TaskSpec) -> tuple[str, ...]:
    """这项任务的一份方案要出哪几个视图的图。"""
    return normalize(parse(Matrix, matrix)).needed(task)


def brief(matrix, task: TaskSpec) -> tuple[str, ...]:
    """这项任务要求做什么，逐句列出。交给创作方的和请主责判断响应的都从这里取。"""
    return normalize(parse(Matrix, matrix)).brief(task)


def whole(rules, task: TaskSpec) -> dict[str, int]:
    """一行从构思做到全部必要视图都有图，一共要多少。每张图一次执行。"""
    pictures = len(rules.needed(task)) * task.outputs
    return total([need(task), {"calls": pictures, "images": pictures} if pictures else {}])


def total(needs) -> dict[str, int]:
    found = Counter()
    for item in needs:
        found.update(item)
    return dict(found)


def lacking(wanted: dict[str, int], left: dict[str, int]) -> list[str]:
    """哪几项不够，各差在哪里。"""
    return [f"{name} 需要 {amount}，可用 {max(left.get(name, 0), 0)}" for name, amount in sorted(wanted.items()) if amount > left.get(name, 0)]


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
    tasks = sorted(tasks, key=by_row)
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

    for label, value, best, before, left in compare(left, tasks, direction_order):
        for task in tasks:
            if task.id not in dropped and not any(task in c for c in left):
                mine = max(value(c) for c in before if task in c)
                dropped[task.id] = (
                    f"含此行的组合最多{label.format(mine)}，入选组合{label.format(best)}" if label
                    else "各项比较均并列，按记录的种子次序选了其他行"
                )
    return (list(left[0]) if left else []), dropped


def compare(left, tasks, direction_order):
    """逐级比较各组合。每级给出比法、最好值，以及比较前后留下的组合。"""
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
        yield label, value, best, left, kept
        left = kept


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
