"""C02 提出有界变量组合，C03 归并成任务备选。只提议，不分配机会。"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field, replace

from cie.matrix import CanonicalMatrix, Held, number
from cie.questions import Answers, question
from cie.spread import Spread, held, match, spread
from contracts.codec import canonical, digest
from contracts.codec import ContractError
from contracts.search import (
    LOCK, OPEN, UNSPECIFIED, Aim, Chosen, Excluded, OperatorUse, Question, Resumed, SearchSpec, SharedDefault, TaskSpec, Want,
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
    """carriers 是有效状态 → 能取到它的各项操作的头一行，combinations 是可行组合数，counted 为假时是上界。

    named 是点名要的里有几项做得成，截断之前数的，每项各要一行。unseen 是组合太多、这次没有找到的状态，不等于做不成。
    """

    tasks: tuple[TaskSpec, ...]
    excluded: tuple[Excluded, ...]
    truncated: int
    named: int
    carriers: dict[Held, tuple[TaskSpec, ...]] = field(default_factory=dict)
    combinations: int = 0
    counted: bool = True
    pairs: frozenset = frozenset()
    unseen: frozenset = frozenset()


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


def why_closed(spec, item: SharedDefault, answers: Answers) -> str | None:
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


def axes(matrix: CanonicalMatrix, use: OperatorUse) -> dict:
    """一项操作可以变的各个轴。本次已经定下的变量不再变化。"""
    settled = dict(matrix.rules.settled)
    return {
        **{("p", name): values for name, values in use.parameters.items()},
        **{("s", name): [settled[name]] if name in settled else matrix.variables[name].states for name in use.varies}}


def named(required, direction, use: OperatorUse) -> list[tuple[Held, ...]]:
    """必保任务在这项操作上点名的各组状态。"""
    return [
        tuple((item.dimension, item.state) for item in want.states) for want in required
        if want.states and want.direction == direction.id and want.operator in (None, use.op) and (want.aim is None or want.aim in use.fills)]


def _rows(spec: SearchSpec, matrix: CanonicalMatrix, direction, use: OperatorUse, first: bool) -> Spread:
    """一项操作的各种取法。first 表示照旧版的办法，只按字典序取前几行，那时还没有专业变量。"""
    if first:
        names, values = sorted(use.parameters), [sorted(set(use.parameters[name])) for name in sorted(use.parameters)]
        taken = itertools.islice(itertools.product(*values), spec.max_candidates)
        return Spread(tuple(tuple((("p", name), value) for name, value in zip(names, made)) for made in taken), math.prod(map(len, values)), True, frozenset(), {})
    return spread(
        axes(matrix, use), matrix.rules_for(use), min(spec.opportunities, spec.max_candidates), spec.max_candidates, spec.seed, named(spec.required, direction, use))


def propose(
    spec: SearchSpec, matrix: CanonicalMatrix, answers: Answers, direction_order: tuple[str, ...], opened: str | None = None, first: bool = False,
) -> Candidates:
    """spec 里必保任务点名的状态须已换成规范名。opened 是假定已经可以打开的一项共同默认，只在反馈改派另行取得判断时使用。

    first 表示照旧版的办法取行、归并和截断。计划是旧版封存的，改派要用它，才会得到用户当时同意的那一项。
    """
    found: dict[str, TaskSpec] = {}
    ranks: dict[str, tuple] = {}
    # 依次是用不了的原因，和做得成的各行：任务、它是第几项操作的第几种取法、头一行能取到的状态。
    lines: list[Excluded | tuple] = []
    carriers: dict[Held, list[TaskSpec]] = {}
    beyond, combinations, counted, pairs, unseen = 0, 0, True, set(), set()
    for direction in matrix.directions:
        for turn, use in enumerate(sorted(direction.operators, key=canonical)):
            if use.opens and use.opens != opened:
                closed = why_closed(spec, matrix.defaults[use.opens], answers)
                if closed:
                    lines.append(Excluded(direction.id, use.op, closed))
                    continue
            made = _rows(spec, matrix, direction, use, first)
            lines += [
                Excluded(direction.id, use.op, reason + (f"。含它的 {number} 种组合不进备选" if made.counted else "")) for reason, number in sorted(made.blocked.items())]
            beyond, combinations, counted = beyond + made.total - len(made.rows), combinations + made.total, counted and made.counted
            pairs |= made.pairs
            unseen |= made.unseen
            for index, row in enumerate(made.rows):
                lines.append((written(spec, matrix, direction, use, row), turn, index, () if index else made.reach))
    kept = _merged([line[0] for line in lines if not isinstance(line, Excluded)], () if first else (*spec.required, *spec.fill))
    excluded: list[Excluded] = []
    for line in lines:
        if isinstance(line, Excluded):
            excluded.append(line)
            continue
        task, turn, index, carried = line
        one = next((item for item in kept[task.id] if set(item.fills) == set(task.fills)), kept[task.id][0])
        key = one.id
        if key in found or one.direction != task.direction:
            reason = f"与 {key} 的关系、操作、参数、范围和约束相同，已归并，不增加机会"
            if task.text != one.text:
                reason += "。两处任务文本不同，若含义确有区别，请用参数或范围写明"
            excluded.append(Excluded(task.direction, task.operator, reason))
            continue
        found[key] = one
        for item in carried:
            carriers.setdefault(item, []).append(one)
        order = direction_order.index(one.direction)
        ranks[key] = (
            (not any(satisfies(one, item) for item in (*spec.required, *spec.fill)), not one.opens, one.opens_priority or 0, one.priority, index, order, key)
            if first else (index, not one.opens, one.opens_priority or 0, *([] if index else [turn]), one.priority, order, key))
    ordered = sorted(found, key=ranks.get)
    if not first:
        # 备选超出上限时，先给每项必保任务各留一行，再给每项操作留一行，能解除限制的在前，最后才是同一操作的其他取法。
        kept = reserve([found[key] for key in ordered], (*spec.required, *spec.fill))
        ordered = _varied(sorted(ordered, key=lambda key: key not in kept), lambda key: (key in kept, ranks[key][:-2]), found)
    tasks = sorted((found[key] for key in ordered[: spec.max_candidates]), key=lambda task: (task.direction, task.operator, task.id))
    return Candidates(
        tuple(tasks), tuple(excluded), beyond + len(ordered) - len(tasks),
        sum(any(satisfies(task, item) for task in found.values()) for item in (*spec.required, *spec.fill)), {key: tuple(items) for key, items in sorted(carriers.items())}, combinations, counted, frozenset(pairs), frozenset(unseen - set(carriers)))


def written(spec: SearchSpec, matrix: CanonicalMatrix, direction, use: OperatorUse, row) -> TaskSpec:
    """一项操作的一种取法写成任务。"""
    shared = {key for key, item in matrix.defaults.items() if direction.id in item.directions}
    return _task(
        use, tuple(sorted(item.id for item in spec.fixed)), direction=direction.id, relation=direction.relation,
        parameters={name: value for (kind, name), value in row if kind == "p"}, keeps=tuple(sorted(shared - {use.opens})),
        opens_priority=matrix.defaults[use.opens].priority if use.opens else None, observe=matrix.relations[direction.relation].observe,
        priority=direction.priority, states=tuple(Chosen(*item) for item in sorted(held(row))))


def _task(use: OperatorUse, constraints: tuple[str, ...], **own) -> TaskSpec:
    """由一项操作写成一项任务，own 是各来源自己的几项。"""
    task = TaskSpec(
        id="", operator=use.op, scope=use.scope, constraints=constraints, opens=use.opens, links=use.links, text=use.text, mechanism=use.mechanism,
        outputs=use.outputs, cost=dict(sorted(use.cost.items())), fills=use.fills, start=use.start, **own)
    return replace(task, id=number(task))


def _varied(ordered: list[str], level, found: dict[str, TaskSpec]) -> list[str]:
    """同一级里先各留一种作用机制，再排重复的，上限截掉的就不会是唯一不同的那一种。一级里有没写分类的，比不出异同，照原来的次序。"""
    seen, result = set(), []
    for _, group in itertools.groupby(ordered, key=level):
        group, fresh = list(group), []
        for key in group:
            if (kind := found[key].mechanism) and kind not in seen:
                seen.add(kind)
                fresh.append(key)
        if not all(found[key].mechanism for key in group):
            fresh = []
        result += [*fresh, *(key for key in group if key not in fresh)]
    return result


def _merged(tasks: list[TaskSpec], wants) -> dict[str, list[TaskSpec]]:
    """含义相同的归成一项，拆开写不多占机会。返回编号 → 留下的，一般只有头一个。

    wants 是用户点名要的。分别点名、想要的作用又不同的不是拆写，分开留，各有自己的编号。哪一种配法用得起，由选行按真实限额去比。
    """
    groups: dict[str, list[TaskSpec]] = {}
    for task in tasks:
        groups.setdefault(task.id, []).append(task)
    kept = {key: mine[:1] for key, mine in groups.items()}
    for key, mine in groups.items():
        apart = {frozenset(task.fills): task for task in reversed(mine) if any(satisfies(task, item) for item in wants)}
        if apart and [*apart.values()] != mine[:1]:
            kept[key] = [replace(task, id=number(task, parted=True)) for task in apart.values()]
    return kept


def reserve(tasks, required) -> dict[str, int]:
    """给每项要求各配不同的一行，尽量用排在前面的，返回任务编号 → 第几项要求。配不齐的那几项没有。"""
    return match([[task.id for task in tasks if satisfies(task, item)] for item in required])


def discover(spec: SearchSpec, matrix: CanonicalMatrix) -> tuple[TaskSpec, ...]:
    """开放发现预留的任务：先用专业方声明的做法，按记录的种子排次序，不够时加一次不指定做法的。占用原有机会，不计方向。"""
    found: dict[str, TaskSpec] = {}
    for use in (*sorted(matrix.discovery, key=lambda use: digest([spec.seed, use])), FREE):
        task = _task(
            use, tuple(sorted(item.id for item in spec.fixed)), direction=OPEN, relation=OPEN, keeps=(), opens_priority=None, observe=use.observe, priority=0,
            parameters={name: sorted(values)[0] for name, values in sorted(use.parameters.items())})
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
    parted, task = task.id == number(task, parted=True), replace(task, constraints=constraints)
    return replace(task, id=number(task, parted))


def aims(task: TaskSpec, want: Want | Aim) -> bool:
    """专业方认为这项任务适合尝试这一类作用。"""
    return any((aim.relation, aim.effect) == (want.relation, want.effect) for aim in task.fills)


def toward(task: TaskSpec, want: Want | Aim) -> TaskSpec:
    """补哪一类，任务就只冲着哪一类去。一个操作写明能做出几类的，正文里要写明这次是哪一类，编号也分开；只有一类的不变。"""
    mine = tuple(dict.fromkeys(aim for aim in task.fills if (aim.relation, aim.effect) == (want.relation, want.effect)))
    if {*task.fills} == {*mine}:
        return task
    task = replace(task, fills=mine)
    return replace(task, id=number(task, parted=True))


def satisfies(task: TaskSpec, item) -> bool:
    """这项任务能否算作 item 要求的那一项：必保任务、获准补的缺项，或指定续做的任务。"""
    if isinstance(item, Aim):
        return aims(task, item)
    if isinstance(item, Resumed):
        return task.id == item.task.id
    return task.direction == item.direction and item.operator in (None, task.operator) and set(item.states) <= set(task.states) and (
        item.aim is None or item.aim in task.fills)
