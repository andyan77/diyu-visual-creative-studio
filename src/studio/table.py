"""本次使用表：逐条交代专业资料这次怎么用，拼成矩阵和生效委托，再两头对账。全是确定的计算，不调用模型。

专业原文由程序照抄，使用表里只写条目编号，所以不会在转述中走样。这里不认识任何专业、商品或条目编号。
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, replace
from typing import Literal

import cie
from contracts.codec import ContractError, added, digest, parse, text_digest
from contracts.search import (
    Adjustment, Basis, Chosen, Commission, Condition, Conflict, DeliveryDirection, Dimension, Direction, FixedItem, Material, Matrix, OperatorUse, Prepared,
    Relation, RequiredTask, Requirement, SharedDefault, State, View,
)
from studio.intake import freeze

# 试排只看排不排得下、断不断链，资源按足量给，不派发也不占额度。
AMPLE = 10**6


@dataclass(frozen=True)
class Item:
    """资料里能单独决定用或不用的一条。quote 是原文，name 是原文里的叫法。"""

    id: str
    quote: str
    name: str | None = None


@dataclass(frozen=True)
class Inventory:
    """一版资料的条目清单，只是引文，不含任何判断，同一版资料的委托都可以复用。material 是资料原文的校验值。"""

    schema: Literal["inventory/1"]
    material: str
    entries: tuple[Item, ...]


@dataclass(frozen=True)
class Use:
    """一个条目这次怎么用：打开、固定、受限、不适用、说不清。除打开以外都要写原因。"""

    id: str
    use: Literal["open", "fixed", "limited", "none", "unclear"]
    why: str | None = None


@dataclass(frozen=True)
class Opened:
    """这次的一个专业变量。basis 是依据的条目编号，资料里没有的写 found。settled 是本次已经定下、不再变化的那个状态。"""

    id: str
    label: str
    states: tuple[State, ...]
    basis: tuple[str, ...] = ()
    found: str | None = None
    settled: str | None = None


@dataclass(frozen=True)
class Way:
    """一个搜索方向。serves 是它落实哪几条要求，不对应要求的在 explore 写明为什么值得自主探索。"""

    id: str
    relation: str
    operators: tuple[OperatorUse, ...]
    label: str | None = None
    priority: int = 1
    serves: tuple[str, ...] = ()
    explore: str | None = None


@dataclass(frozen=True)
class Fate:
    """一条要求的去向：固定条件、必保任务、开放项，或写明这次为什么不安排。"""

    id: str
    fixed: bool = False
    required: tuple[RequiredTask, ...] = ()
    open: str | None = None
    why: str | None = None


@dataclass(frozen=True)
class Table:
    entries: tuple[Use, ...]
    variables: tuple[Opened, ...]
    relations: tuple[Relation, ...]
    directions: tuple[Way, ...]
    delivery: tuple[DeliveryDirection, ...]
    requirements: tuple[Fate, ...]
    conflicts: tuple[Conflict, ...] = ()
    conditions: tuple[Condition, ...] = ()
    views: tuple[View, ...] = ()
    defaults: tuple[SharedDefault, ...] = ()


@dataclass(frozen=True)
class Checked:
    """对账的结果。wrong 是使用表自己的错，改对之前不写文件。short 是要人拿主意的缺口，矩阵和委托没有错。

    aside 是隔离掉的部分。它不涉及要求，就不拦。
    """

    wrong: tuple[str, ...]
    short: tuple[str, ...] = ()
    aside: tuple[str, ...] = ()
    needs: tuple = ()
    commission: Commission | None = None
    matrix: Matrix | None = None
    plan: object = None
    estimate: str | None = None


# ---- 条目清单 ----


def quoted(text: str, inventory: Inventory) -> list[str]:
    """清单与原文逐字核对，返回对不上的地方。"""
    if inventory.material != text_digest(text):
        return ["条目清单不是这一版资料的，请重新列"]
    repeated = [name for name, count in Counter(item.id for item in inventory.entries).items() if count > 1]
    return [
        *([] if inventory.entries else ["条目清单是空的"]), *(f"条目 {name} 列了不止一次" for name in repeated),
        *(f"条目 {item.id} 的引文与资料原文不一致" for item in inventory.entries if item.quote not in text),
        *(f"条目 {item.id} 的名称“{item.name}”不在它的引文里" for item in inventory.entries if item.name and item.name not in item.quote)]


def leftover(text: str, inventory: Inventory) -> list[dict]:
    """没有归入任何条目的行，供人看一眼有没有漏。"""
    covered, lines, at = bytearray(len(text) + 1), [], 0
    for item in inventory.entries:
        start = text.find(item.quote)
        while start >= 0:
            covered[start:start + len(item.quote)] = b"\1" * len(item.quote)
            start = text.find(item.quote, start + 1)
    for number, line in enumerate(text.split("\n"), 1):
        body = [at + i for i, char in enumerate(line) if not char.isspace()]
        if body and not all(covered[i] for i in body):
            lines.append({"line": number, "text": line})
        at += len(line) + 1
    return lines


def adjusted(inventory: Inventory, changes: tuple[Adjustment, ...]) -> list[str]:
    """本次的临时调整写得对不对。"""
    known, wrong = {item.id for item in inventory.entries}, []
    for item in changes:
        if item.change == "add" and item.item in known:
            wrong.append(f"要增加的条目 {item.item} 资料里已经有了，请换编号，或改写成 limit")
        if item.change != "add" and item.item not in known:
            wrong.append(f"要调整的条目 {item.item} 资料里没有")
        if item.change != "stop" and not item.text:
            wrong.append(f"{item.item} 的调整没有写明内容（text）")
    repeated = [name for name, count in Counter(item.item for item in changes).items() if count > 1]
    return wrong + [f"条目 {name} 调整了不止一次，请合成一条" for name in repeated]


# ---- 要求 ----


@dataclass(frozen=True)
class Asked:
    """一次列举里的一条要求。quote 是委托里的原话。"""

    quote: str
    text: str


def misquoted(commission: Commission, items: tuple[Asked, ...]) -> list[str]:
    return [f"“{item.quote}”不是委托里的原话，须逐字照抄" for item in items if _spot(commission, item.quote) is None]


def _spot(commission: Commission, quote: str) -> tuple[int, int, int] | None:
    """这句原话在委托的哪一段、从哪到哪。"""
    for part, text in enumerate((commission.text, *commission.open)):
        if (start := text.find(quote)) >= 0:
            return part, start, start + len(quote)
    return None


def merged(commission: Commission, first: tuple[Asked, ...], second: tuple[Asked, ...]) -> tuple[Requirement, ...]:
    """两次互不相见的列举取合并，按原话的先后编号。说的是同一处、意思也相近的才配成一条，两种说法都留着。

    只有一次列出的标 alone。配不上的各算一条，宁可重复也不丢。
    """
    def near(a: Asked, b: Asked) -> float:
        (i, start, end), (j, begin, stop) = _spot(commission, a.quote), _spot(commission, b.quote)
        shared = min(end, stop) - max(start, begin)
        alike = difflib.SequenceMatcher(None, a.text, b.text, autojunk=False).ratio()
        return alike if i == j and shared * 2 >= min(end - start, stop - begin) and alike >= 0.5 else 0

    first, second = tuple(dict.fromkeys(first)), tuple(dict.fromkeys(second))
    pairs = sorted(((near(a, b), i, j) for i, a in enumerate(first) for j, b in enumerate(second)), key=lambda item: (-item[0], item[1:]))
    mate: dict[int, int] = {}
    for score, i, j in pairs:
        if score and i not in mate and j not in mate.values():
            mate[i] = j
    found = [(item, second[mate[i]] if i in mate else None) for i, item in enumerate(first)]
    found += [(item, None) for j, item in enumerate(second) if j not in mate.values()]
    found.sort(key=lambda pair: (_spot(commission, pair[0].quote), pair[0].text))
    return tuple(
        Requirement(
            f"R{number}", item.quote, item.text if not other or other.text == item.text else f"{item.text.rstrip('。')}（另一次列成：{other.text}）", other is None)
        for number, (item, other) in enumerate(found, 1))


# ---- 拼成矩阵和生效委托 ----


def compose(table: Table, inventory: Inventory, material: Material) -> Matrix:
    """维度依据的原文从清单照抄。受限的条目把限制连同原文一起送到用它的任务。"""
    quotes = {item.id: item.quote for item in inventory.entries} | {item.item: item.text for item in material.adjustments if item.change == "add"}
    limits = {item.id: f"这次只在这个范围里可用：{item.why}" for item in table.entries if item.use == "limited"}
    changed = {item.item: item.text for item in material.adjustments if item.change == "limit"}

    def basis(name: str) -> list[Basis]:
        notes = [note for note in (limits.get(name), changed.get(name)) if note]
        return [Basis(name, quotes[name]), *([Basis(f"{name} 的本次限制", "；".join(notes))] if notes else [])]
    return parse(Matrix, Matrix(
        schema="matrix/2", matrix=material.name, revision=digest([table, material])[:12],
        dimensions=tuple(Dimension(
            item.id, "open", item.label, None, item.states, tuple(found for name in item.basis if name in quotes for found in basis(name)), item.found)
            for item in table.variables),
        relations=table.relations,
        search_directions=tuple(Direction(item.id, item.relation, item.operators, item.priority, item.label) for item in table.directions),
        shared_defaults=table.defaults, delivery_directions=table.delivery, views=table.views,
        conflicts=table.conflicts, conditions=table.conditions,
        settled=tuple(Chosen(item.id, item.settled) for item in table.variables if item.settled), material=material))


def settle(commission: Commission, requirements: tuple[Requirement, ...], table: Table) -> Commission:
    """生效委托：原委托加上落实后的固定条件、必保任务和开放项，写明来自哪份委托、每条要求去了哪里。用户已写明的一字不改。"""
    fates, found, fixed, required, opened = {item.id: item for item in table.requirements}, [], [], list(commission.required), list(commission.open)
    for item in requirements:
        fate = fates.get(item.id) or Fate(item.id)
        name = f"req-{item.id}" if fate.fixed else None
        if name:
            fixed.append(FixedItem(name, item.text))
        required += [task for task in fate.required if task not in required]
        if fate.open and fate.open not in opened:
            opened.append(fate.open)
        placed = name or fate.required or fate.open
        found.append(replace(item, fixed=name, required=fate.required, open=fate.open, why=None if placed else fate.why))
    return replace(
        commission, fixed=(*commission.fixed, *fixed), required=tuple(required), open=tuple(opened),
        prepared=Prepared(digest(commission), tuple(found)))


# ---- 对账 ----


def check(
    table: Table, inventory: Inventory, material: Material, commission: Commission, requirements: tuple[Requirement, ...],
) -> Checked:
    """两头对账，再用正常入口的 freeze 和 plan 试排一次。从上往下：要求 → 任务 → 视图 → 交付方向。从下往上：任务 → 状态 → 条目 → 要求。"""
    wrong = [
        *_entries(table, inventory, material), *_variables(table), *_requirements(table, requirements), *_directions(table, commission, requirements)]
    if wrong:
        # 编号对不上的表拼不出可靠的矩阵，先把这些列全。
        return Checked(tuple(dict.fromkeys(wrong)))
    try:
        matrix, effective = compose(table, inventory, material), settle(commission, requirements, table)
        spec = freeze(effective, matrix)
        costs = {name for item in table.directions for use in item.operators for name in use.cost}
        result = cie.plan(spec, matrix, None, dict.fromkeys({"calls", "images", *costs}, AMPLE))
    except ContractError as error:
        return Checked((str(error),))
    if result.status in ("INVALID_INPUT", "UNSUPPORTED"):
        return Checked(result.reasons)
    aside = tuple(f"{item.part}：{item.reason}" for item in cie.isolated(matrix))
    return Checked((), result.reasons, aside, result.needs, effective, matrix, result.plan, spec.estimate)


def _twice(names, what: str) -> list[str]:
    return [f"{what} {name} 写了不止一次" for name, count in Counter(names).items() if count > 1]


def _entries(table: Table, inventory: Inventory, material: Material) -> list[str]:
    stopped = {item.item for item in material.adjustments if item.change == "stop"}
    wanted = ({item.id for item in inventory.entries} | {item.item for item in material.adjustments if item.change == "add"}) - stopped
    uses, cited = {item.id: item for item in table.entries}, {name for item in table.variables for name in item.basis}
    wrong = _twice((item.id for item in table.entries), "条目")
    wrong += [f"条目 {name} 没有交代这次怎么用" for name in sorted(wanted - set(uses))]
    wrong += [f"条目 {name} 这次已停用，不用写" if name in stopped else f"条目 {name} 资料里没有" for name in sorted(set(uses) - wanted)]
    for name in sorted(wanted & set(uses)):
        item = uses[name]
        if item.use != "open" and not item.why:
            wrong.append(f"条目 {name} 没有打开，也没有写原因")
        if item.use == "open" and name not in cited:
            wrong.append(f"条目 {name} 写了打开，却没有任何变量以它为依据")
        if item.use in ("none", "unclear") and name in cited:
            wrong.append(f"条目 {name} 写的是{'不适用' if item.use == 'none' else '说不清'}，却有变量以它为依据")
    for item in table.variables:
        wrong += [
            f"变量 {item.id} 依据的条目 {name} {'这次已停用，不能引用' if name in stopped else '资料里没有'}" for name in item.basis if name not in wanted]
    return wrong


def _variables(table: Table) -> list[str]:
    wrong = _twice((item.id for item in table.variables), "变量")
    used = {name for item in table.directions for use in item.operators for name in use.varies}
    for item in table.variables:
        where = f"变量 {item.id}"
        if not item.basis and not item.found:
            wrong.append(f"{where} 没有写依据哪个条目，也没有写明是本次新发现的")
        if item.settled:
            if item.settled not in {state.id for state in item.states}:
                wrong.append(f"{where} 定下的状态 {item.settled} 不在它的状态里")
            if item.id in used:
                wrong.append(f"{where} 已经定下，不能再变化")
            continue
        if len({state.text for state in item.states if not state.same_as}) < 2:
            wrong.append(f"{where} 的不同状态不到两个，没有选择余地")
        if item.id not in used:
            wrong.append(f"{where} 列了却没有任何操作去变它")
    return wrong


def _requirements(table: Table, requirements: tuple[Requirement, ...]) -> list[str]:
    known, fates = {item.id: item for item in requirements}, {item.id: item for item in table.requirements}
    wrong = _twice((item.id for item in table.requirements), "要求")
    wrong += [f"要求 {name} 不在清单里" for name in sorted(set(fates) - set(known))]
    for name, item in known.items():
        fate = fates.get(name)
        if not fate or not (fate.fixed or fate.required or fate.open or fate.why):
            wrong.append(f"要求 {name}“{item.text}”没有去向：要写成固定条件、必保任务或开放项，或说明这次为什么不安排")
    return wrong


def _directions(table: Table, commission: Commission, requirements: tuple[Requirement, ...]) -> list[str]:
    relations, served = {item.id: item for item in table.relations}, serving(table, commission)
    known, placed, wrong = {item.id for item in requirements}, {name for item in table.delivery for name in item.relations}, []
    for item in table.relations:
        if item.confirmed_by == "preview" and not item.views:
            wrong.append(f"关系 {item.id} 要看图才能确证，却没有挂视图")
        if not item.effects:
            wrong.append(f"关系 {item.id} 没有写明成果里能认出哪几类作用")
    if "L2" not in {item.level for item in table.delivery}:
        wrong.append("交付方向里没有 L2 这一层，清单默认按它组织")
    for item in table.directions:
        where = f"搜索方向 {item.id}"
        wrong += [f"{where} 要落实的要求 {name} 不在清单里" for name in item.serves if name not in known]
        if not served[item.id] and not item.explore:
            wrong.append(f"{where} 不对应任何要求，也没有标明是自主探索")
        relation = relations.get(item.relation)
        if relation and relation.id not in placed:
            wrong.append(f"{where} 用的关系 {relation.id} 不进任何交付方向，做出来也交不出去")
        for use in item.operators:
            at = f"{where} 的 {use.op}"
            if not use.start:
                wrong.append(f"{at} 没有写明这项关系原来是什么（start）")
            if not use.varies and use.op != "Relax":
                wrong.append(f"{at} 没有写明变化哪个变量（varies）")
            if relation and (outside := sorted(set(use.varies) - set(relation.dimensions))):
                wrong.append(f"{at} 变化的 {'、'.join(outside)} 不属于关系 {relation.id}，在它的观察位置看不出来")
    return wrong


def serving(table: Table, commission: Commission) -> dict[str, tuple[str, ...]]:
    """搜索方向 → 它落实的要求。用户自己写的必保任务也算，写作 用户必保。"""
    found = {item.id: list(item.serves) for item in table.directions}
    for fate in table.requirements:
        for task in fate.required:
            if task.direction in found and fate.id not in found[task.direction]:
                found[task.direction].append(fate.id)
    for task in commission.required:
        if task.direction in found:
            found[task.direction].append("用户必保")
    return {name: tuple(dict.fromkeys(items)) for name, items in found.items()}


# ---- 给人看的 ----


def downward(checked: Checked, table: Table) -> list[dict]:
    """每条要求落到了哪里：固定条件、开放项，或哪几项任务、出哪几张图、进哪个交付方向。"""
    lines = []
    for item in checked.commission.prepared.requirements:
        line = {"id": item.id, "quote": item.quote, "text": item.text, **({"listed_once": True} if item.alone else {})}
        if item.fixed:
            line["fixed"] = item.fixed
        if item.open:
            line["open"] = item.open
        if item.why:
            line["not_arranged"] = item.why
        if item.required:
            tasks = [task for task in (checked.plan.tasks if checked.plan else ()) if any(cie.satisfies(task, wanted) for wanted in item.required)]
            line["required"] = [wanted.direction if not wanted.operator else f"{wanted.direction}/{wanted.operator}" for wanted in item.required]
            line["tasks"] = [task.id for task in tasks]
            line["views"] = sorted({view for task in tasks for view in cie.needed(checked.matrix, task)})
            line["delivery"] = _delivered(checked.matrix, {task.relation for task in tasks})
        lines.append(line)
    return lines


def upward(checked: Checked, table: Table, commission: Commission) -> list[dict]:
    """每项任务取了哪些状态、依据哪个条目或是新发现、为哪条要求或是自主探索。"""
    variables, ways, served = {item.id: item for item in table.variables}, {item.id: item for item in table.directions}, serving(table, commission)
    lines = []
    for task in checked.plan.tasks if checked.plan else ():
        way, states = ways.get(task.direction), [{
            "variable": item.dimension, "state": item.state, "basis": list(variables[item.dimension].basis),
            **({"found": variables[item.dimension].found} if variables[item.dimension].found else {})} for item in task.states]
        lines.append({
            "id": task.id, "direction": task.direction, "operator": task.operator, "states": states,
            **({"for": list(served[task.direction])} if way and served[task.direction] else {"explore": way.explore if way else "开放发现"}),
            "delivery": _delivered(checked.matrix, {task.relation})})
    return lines


def _delivered(matrix: Matrix, relations: set[str]) -> list[str]:
    same = {item.id: item.same_as or item.id for item in matrix.relations}
    return [item.id for item in matrix.delivery_directions if relations & {same.get(name, name) for name in item.relations}]


def changes(before: dict, table: Table, inventory: Inventory, material: Material) -> dict:
    """与旧使用表对照：哪些条目的原文、用法或依据变了，要重新验证哪些方向。before 是旧的 usage.json。

    条目自己没变、原文里提到的别的条目变了，也算依据变了。用法的说明文字每次重写都不同，不算变化。
    """
    old = parse(Inventory, before["inventory"]), parse(Material, before["material"]), parse(Table, before["table"])
    was, now = _standing(old[2], old[0], old[1]), _standing(table, inventory, material)
    changed = {name: [word for word, index in (("原文", 0), ("用法", 1), ("本次调整", 2)) if was[name][index] != now[name][index]]
               for name in was.keys() & now.keys()}
    changed = {name: words for name, words in changed.items() if words}
    changed |= {name: ["新增"] for name in now.keys() - was.keys()} | {name: ["删去"] for name in was.keys() - now.keys()}
    called = {item.id: {item.id, item.name or item.id} for item in (*old[0].entries, *inventory.entries)}

    def cites(name: str, other: str) -> bool:
        return any(re.search(rf"(?<![0-9A-Za-z]){re.escape(word)}(?![0-9A-Za-z])", index[name][0])
                   for word in called.get(other, {other}) for index in (was, now) if name in index)
    while more := {name: cited for name in now.keys() - changed.keys() if (cited := sorted(other for other in changed if cites(name, other)))}:
        changed |= {name: [f"原文提到的 {'、'.join(cited)} 变了"] for name, cited in more.items()}

    def touched(table: Table) -> list[str]:
        hit = {item.id for item in table.variables if set(item.basis) & set(changed)}
        return sorted(item.id for item in table.directions if any(hit & set(use.varies) for use in item.operators))
    return {
        "from": {"name": old[1].name, "version": old[1].version, "ref": old[1].ref},
        "entries": [{"id": name, "changed": words} for name, words in sorted(changed.items())],
        "recheck": touched(table), "before": touched(old[2])}


def _standing(table: Table, inventory: Inventory, material: Material) -> dict[str, tuple]:
    uses, moves = {item.id: item.use for item in table.entries}, {item.item: item for item in material.adjustments}
    quotes = {item.id: item.quote for item in inventory.entries} | {name: item.text for name, item in moves.items() if item.change == "add"}
    return {name: (quote, uses.get(name), (moves[name].change, moves[name].text) if name in moves else None) for name, quote in quotes.items()}
