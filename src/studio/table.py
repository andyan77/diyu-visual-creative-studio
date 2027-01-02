"""本次使用表：逐条交代专业资料这次怎么用，拼成矩阵和生效委托，再两头对账。全是确定的计算，不调用模型。

专业原文由程序照抄，使用表里只写条目编号，所以不会在转述中走样。这里不认识任何专业、商品或条目编号。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from itertools import combinations
from typing import Literal

import cie
from cie.matrix import PARAMETERS
from contracts.codec import ContractError, added, digest, parse, text_digest
from contracts.search import (
    Adjustment, Basis, Chosen, Commission, Condition, Conflict, DeliveryDirection, Dimension, Direction, FixedItem, Force, Goal, Judgment, Material, Matrix, OperatorUse, Prepared,
    Relation, RequiredTask, Requirement, Rule, SharedDefault, Standing, State, View, Want, together,
)
from studio import experts
from studio.intake import ample, current, freeze, sure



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
    """一个条目这次怎么用：打开、固定、受限、不适用、说不清。除打开以外都要写原因。idle 是有计算资格、这次没有用到，只由程序写。"""

    id: str
    use: Literal["open", "fixed", "limited", "none", "unclear", "idle"]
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
    # 只有原句、没有可算的取值：供创作者取材，不拿来变化，也不替它编取值。只由专业声明写。
    bare: bool = added(False)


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
    """一条要求的去向：固定条件、必保任务、约定作用、开放项，或写明这次为什么不安排。

    必须试的写 required，派发前核。必须交得出的写 wanted，成果判过之后核。两样都要就都写。几份之间要变的写 between，列出一起变的几项关系。
    说的是几份之间怎样才算不同的写 minor，列出只在哪几项关系上不同不算数，没有说怎样才算的写空列表。
    """

    id: str
    fixed: bool = False
    required: tuple[RequiredTask, ...] = ()
    wanted: tuple[Want, ...] = ()
    open: str | None = None
    why: str | None = None
    between: tuple[str, ...] = ()
    minor: tuple[str, ...] | None = added(None)


@dataclass(frozen=True)
class Unused:
    """打开的条目里，原文列了、这次没有展开的一种可能，和为什么。说得准不准，由没有参与起草的一方拿原文对照。"""

    entry: str
    what: str
    why: str


@dataclass(frozen=True)
class Kind:
    """一类作用机制，供比较几项任务是不是换汤不换药。quote 是资料里说谁和谁同类、谁和谁不同类的原句。"""

    id: str
    text: str
    quote: str


@dataclass(frozen=True)
class Exclusive:
    """这项关系上约定的几类作用，一份方案为什么只能落在其中一类。"""

    relation: str
    why: str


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
    unused: tuple[Unused, ...] = ()
    kinds: tuple[Kind, ...] = added(())
    exclusive: tuple[Exclusive, ...] = added(())
    # 下面两栏只由专业声明算出来。standings 是逐条的本案身份，lifted 是判过之后放开的临时限定。
    standings: tuple[Standing, ...] = added(())
    lifted: tuple[str, ...] = added(())


# 使用表各栏和每一项的类型。
KINDS = {
    "entries": Use, "variables": Opened, "relations": Relation, "directions": Way, "delivery": DeliveryDirection, "requirements": Fate,
    "conflicts": Conflict, "conditions": Condition, "views": View, "defaults": SharedDefault, "unused": Unused, "kinds": Kind, "exclusive": Exclusive}


@dataclass(frozen=True)
class Checked:
    """对账的结果。wrong 是使用表自己的错，改对之前不写文件。short 是要人拿主意的缺口，矩阵和委托没有错。

    aside 是隔离掉的部分。它不涉及要求，就不拦。needs 是要主责先答的，这时 plan 是都按“未知”试排的。
    pinned 写明为了不让约定作用被挤掉、由程序写成必保的几项，late 是只在主责确认前提之后才排不上的几项，见 _pinned。
    vague 是写表的一方要说清的几处：只有正文不同、会被当成同一项的，和没有说能不能兼证的约定作用。
    tight 是互相排除、机会却不够各做一份的几处。capped 是只因委托写明的执行上限才排不下。两样都只告诉人，不退回去叫人删表。
    mixed 是挤在同一项关系上、没有说互相排除的几类约定作用。照这样派出去，做到了也认不出，所以没有分开就不写文件。
    """

    wrong: tuple[str, ...]
    short: tuple[str, ...] = ()
    aside: tuple[str, ...] = ()
    needs: tuple = ()
    commission: Commission | None = None
    matrix: Matrix | None = None
    plan: object = None
    estimate: str | None = None
    pinned: str | None = None
    late: tuple[str, ...] = ()
    vague: tuple[str, ...] = ()
    mixed: tuple[str, ...] = ()
    tight: tuple[str, ...] = ()
    capped: bool = False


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
        if item.unless and item.change != "limit":
            wrong.append(f"{item.item} 写了什么时候放开，只有限定（limit）能这样写")
        if item.change != "stop" and not item.text:
            wrong.append(f"{item.item} 的调整没有写明内容（text）")
    repeated = [name for name, count in Counter(item.item for item in changes).items() if count > 1]
    return wrong + [f"条目 {name} 调整了不止一次，请合成一条" for name in repeated]


def classed(table: Table, texts: tuple[str, ...]) -> list[str]:
    """作用机制的可比分类有没有依据：每一类都引得出资料原句，操作只引用列出的类。没有依据的类会让换汤不换药的看起来不同。"""
    known = {item.id for item in table.kinds}
    return [
        *_twice((item.id for item in table.kinds), "可比分类"),
        *(f"可比分类 {item.id} 引的“{item.quote}”不是资料原文，须逐字照抄。资料没有说谁和谁同类的，这一类不写" for item in table.kinds if not item.quote or not any(item.quote in text for text in texts)),
        *(f"搜索方向 {item.id} 的 {use.op} 写的 mechanism“{use.mechanism}”不在可比分类（kinds）里。没有依据就不写这一项"
          for item in table.directions for use in item.operators if use.mechanism is not None and use.mechanism not in known)]


# ---- 要求 ----

# 委托说一件事的强度，对外怎样写。后三种不能落成每份都要守、少了不行或必须交出的。
FORCES = {"must": "必须", "forbid": "不许", "prefer": "偏好", "reference": "只作参考", "open": "留给创作者定", "differ": "说的是几份之间怎样才算不同"}
SOFT = ("prefer", "reference", "open")


def raised(item: Requirement, fate: Fate) -> list[str]:
    """一条要求的去向里，比委托说的更硬的几处。偏好、参考、留给创作者定的，和强度没有说清的，都不能变成必须做到。只对整批说的，不能变成每份都守。"""
    hard = [told for told, value in (("固定条件", fate.fixed), ("必保任务", fate.required), ("约定作用", fate.wanted), ("几份之间必须一起变", fate.between)) if value]
    return hard if item.force in (None, *SOFT) else ["每份都守的固定条件"] if fate.fixed and item.each is False else []


def strength(item: Requirement) -> str:
    """这条要求有多强、管每一份还是整批，写给要读它的一方。没有定的写没有说清，不替用户加重或放宽。"""
    return FORCES.get(item.force, "强度没有说清") + {True: "，每一份都要", False: "，只对整批说", None: ""}[item.each if item.force in ("must", "forbid", None) else None]


@dataclass(frozen=True)
class Asked:
    """一次列举里的一条要求。quote 是委托里的原话。distinct 是原话里写明一共要交几个方案，rule 是这个数怎么算。force 和 each 见 Requirement。"""

    quote: str
    text: str
    distinct: int | None = None
    rule: Rule | None = None
    force: Force | None = None
    each: bool | None = None


@dataclass(frozen=True)
class Unsure:
    """委托自己没有说清的一处。clash 是两处说法不能同时照做，count 是一共要几套没有说死。quotes 是涉及的各处原话。"""

    kind: Literal["clash", "count"]
    quotes: tuple[str, ...]
    why: str


NUMBER = re.compile(r"(\d+(?:[,，]\d{3})*)\s*([百千万]?)|([零一二两三四五六七八九十百千万]+)")
UNITS = {"十": 10, "百": 100, "千": 1000, "万": 10_000}
DIGITS = {**{name: n for n, name in enumerate("零一二三四五六七八九")}, "两": 2}


def numbers(text: str) -> set[int]:
    """一句话里写出来的数目，认阿拉伯数字（可以带千位逗号、后面跟百千万）和中文数字。读不成一个数的不猜。"""
    found = set()
    for digits, unit, word in NUMBER.findall(text):
        if digits:
            found.add(int(re.sub("[,，]", "", digits)) * UNITS.get(unit, 1))
        elif (value := _spoken(word)) is not None:
            found.add(value)
    return found


def _spoken(word: str) -> int | None:
    """中文数字换成数，如 三、二十、一千零五十、两万。不是正常念法的为空。"""
    total, part, digit, last = 0, 0, None, 10 ** 9
    for letter in word:
        if letter == "零":
            if digit is not None:
                return None
        elif letter in DIGITS:
            if digit is not None:
                return None
            digit = DIGITS[letter]
        elif letter == "万":
            total, part, digit, last = (part + (digit or 0)) * UNITS[letter], 0, None, UNITS[letter]
        else:
            if UNITS[letter] >= last or digit is None and letter != "十":
                return None
            part, digit, last = part + (1 if digit is None else digit) * UNITS[letter], None, UNITS[letter]
    # “一百二”这样省了单位的，说的是一百二十，不按一百零二读，也不猜。
    if digit is not None and 10 < last < 10 ** 9 and "零" not in word:
        return None
    return total + part + (digit or 0)


def miscounted(items: tuple[Asked, ...]) -> list[str]:
    """要交几个，只能照抄原话里的数目。"""
    return [f"“{item.quote}”里没有写要 {item.distinct} 个。distinct 只照抄原话里两个以上的数目，没有写就不写这一项"
            for item in items if item.distinct is not None and (item.distinct < 2 or item.distinct not in numbers(item.quote))]


@dataclass(frozen=True)
class Count:
    """委托约定要交几套。goal 是要交几套和这个数怎么算，安排几次由它推算。distinct 是至少几个明显不同的方案，委托说了要不同才有。都在成果判过之后核。"""

    distinct: int | None = None
    goal: Goal | None = None

    @property
    def said(self) -> str | None:
        if self.goal:
            named = f"{cie.RULES[self.goal.rule]} {self.goal.count}"
            return f"{named} 个明显不同的方案" if self.distinct == self.goal.count else f"{named} 套方案{f'，至少 {self.distinct} 个明显不同' if self.distinct else ''}"
        return f"至少 {self.distinct} 个明显不同的方案" if self.distinct else None


def counted(commission: Commission, requirements: tuple[Requirement, ...]) -> tuple[Count, str | None]:
    """委托要几套，和没有采用时要请用户说清的话。用户自己写成字段的为准。

    只说要几套的，不替用户加上“要彼此不同”。说套数的那一句同时说了要彼此不同（读成 differ），那个数才同时是至少几个不同的。
    强度没有读出来的，不当成要求。别处说怎样才算不同、哪几份要一起变的，都不产生数目。
    只说了一个数目的（about）是近似目标，最多几套是上限，都不是至少要做到的数，不进 distinct。没有读出怎么算的、不止一处写了数目的不采用。
    """
    mine = requirements if commission.asks is None else commission.asks

    def kinds(goal: Goal) -> int | None:
        return goal.count if goal.rule in ("exact", "least") and together(goal, mine) else None
    if goal := commission.goal:
        return Count(commission.distinct if commission.distinct is not None else kinds(goal), goal), None
    if commission.distinct is not None:
        return Count(commission.distinct), None
    said = [item for item in requirements if item.distinct]
    if len({item.distinct for item in said}) == 1 and (one := said[0]).rule:
        goal = Goal(one.distinct, one.rule, one.quote)
        return Count(kinds(goal), goal), None
    why = "不止一处写了数目" if len({item.distinct for item in said}) > 1 else "没有读出是恰好、至少、最多还是大概"
    return Count(), f"委托里{'、'.join(f'“{item.quote}”' for item in said)}是不是约定了几个明显不同的方案，{why}，没有采用。请在委托写明 goal" if said else None


def misquoted(commission: Commission, items: tuple[Asked, ...]) -> list[str]:
    return [f"“{item.quote}”不是委托里的原话，须逐字照抄" for item in items if _spot(commission, item.quote) is None]


def _spot(commission: Commission, quote: str) -> tuple[int, int, int] | None:
    """这句原话在委托的哪一段、从哪到哪。"""
    for part, text in enumerate((commission.text, *commission.open)):
        if (start := text.find(quote)) >= 0:
            return part, start, start + len(quote)
    return None


def numbered(commission: Commission, asks: tuple[Asked, ...]) -> tuple[Requirement, ...]:
    """列出的要求按原话的先后编号，一模一样的只留一条。"""
    found = sorted(dict.fromkeys(asks), key=lambda item: (_spot(commission, item.quote), item.text))
    return tuple(Requirement(f"R{n}", item.quote, item.text, distinct=item.distinct, rule=item.rule, force=item.force, each=item.each) for n, item in enumerate(found, 1))


# ---- 拼成矩阵和生效委托 ----


def _conflicts(table: Table) -> tuple[Conflict, ...]:
    """“甲要先有乙”已经说了甲不能配乙的其他取法，再写成互斥就是同一件事说两遍，只留前一种。规划排得出的组合不变。"""
    same = {(item.id, state.id): (item.id, state.same_as or state.id) for item in table.variables for state in item.states}

    def held(item) -> tuple[str, str]:
        return same.get((item.dimension, item.state), (item.dimension, item.state))
    needs = {(held(item.state), held(item.needs)) for item in table.conditions}
    return tuple(item for item in table.conflicts if not any(
        state in taken and any(name == need[0] and value != need[1] for name, value in taken)
        for taken in [{held(state) for state in item.states}] for state, need in needs))


def compose(table: Table, inventory: Inventory, material: Material, expert: str) -> Matrix:
    """维度依据的原文从清单照抄。受限的条目把限制连同原文一起送到用它的任务。专家的展示规范由程序照抄，使用表不能改。"""
    quotes = {item.id: item.quote for item in inventory.entries} | {item.item: item.text for item in material.adjustments if item.change == "add"}
    limits = {item.id: f"这次只在这个范围里可用：{item.why}" for item in table.entries if item.use == "limited"}
    changed = {item.item: item.text for item in material.adjustments if item.change == "limit" and item.item not in table.lifted}

    def basis(name: str) -> list[Basis]:
        notes = [note for note in (limits.get(name), changed.get(name)) if note]
        return [Basis(name, quotes[name]), *([Basis(f"{name} 的本次限制", "；".join(notes))] if notes else [])]
    return experts.assigned(parse(Matrix, Matrix(
        schema="matrix/2", matrix=material.name, revision=digest([table, material])[:12],
        dimensions=tuple(Dimension(
            item.id, "open", item.label, None, item.states, tuple(found for name in item.basis if name in quotes for found in basis(name)), item.found)
            for item in table.variables),
        relations=table.relations,
        search_directions=tuple(Direction(item.id, item.relation, item.operators, item.priority, item.label) for item in table.directions),
        shared_defaults=table.defaults, delivery_directions=table.delivery,
        views=tuple(replace(item, label=(item.label or "").removesuffix("图") or item.label) for item in table.views),  # 各处都会在后面加“图”字
        conflicts=_conflicts(table), conditions=table.conditions,
        settled=tuple(Chosen(item.id, item.settled) for item in table.variables if item.settled), material=material,
        standings=table.standings or standing(table, material))), expert)


STANDS = {"open": "open", "fixed": "fixed", "limited": "limited", "none": "inapplicable", "unclear": "unknown", "idle": "open"}


def standing(table: Table, material: Material) -> tuple[Standing, ...]:
    """没有逐条声明的，只写得出能不能用和为什么。种类、许可和关联没有依据，留空，不补造。"""
    return (*(Standing(item.id, STANDS[item.use], why=item.why) for item in table.entries),
            *(Standing(item.item, "inapplicable", basis=(f"adjust:{item.item}",), why=f"本次停用：{item.basis}") for item in material.adjustments if item.change == "stop"))


def settle(
    commission: Commission, requirements: tuple[Requirement, ...], table: Table, count: Count = Count(),
) -> Commission:
    """生效委托：原委托加上落实后的固定条件、必保任务、约定作用和开放项，写明来自哪份委托、每条要求去了哪里。用户已写明的一字不改。

    count 是约定要交几套，见 counted。
    """
    fates, found, fixed, required, opened = {item.id: item for item in table.requirements}, [], [], [(None, task) for task in commission.required], list(commission.open)
    wanted = {(item.relation, item.effect): item for item in commission.wanted}
    for item in requirements:
        fate = fates.get(item.id) or Fate(item.id)
        name = f"req-{item.id}" if fate.fixed else None
        if name:
            fixed.append(FixedItem(name, item.text))
        required += [(item.id, task) for task in fate.required]
        for want in fate.wanted:
            # 几条要求要同一类作用的，数量取大的，不重复计。都准许兼证的才算准许，用户写明要单独一份的不放宽。
            known = wanted.get((want.relation, want.effect), want)
            wanted[want.relation, want.effect] = replace(known, count=max(want.count, known.count), shared=known.shared and want.shared)
        if fate.open and fate.open not in opened:
            opened.append(fate.open)
        # 写了 why 就是有做不到或不安排的地方，写了别的去向也照留。数目由程序核的那一条不看它。
        found.append(replace(item, fixed=name, required=fate.required, wanted=fate.wanted, open=fate.open, between=fate.between, minor=fate.minor,
                             why=None if item.distinct and count.said else fate.why))
    return replace(
        current(commission), fixed=(*commission.fixed, *fixed), required=_gathered(required), wanted=tuple(wanted.values()), open=tuple(opened),
        distinct=count.distinct, goal=count.goal,
        prepared=Prepared(digest(commission), tuple(found)))


def _gathered(named) -> tuple[RequiredTask, ...]:
    """各条要求点名的必保任务，合起来要派哪几项。named 是（要求编号，任务），用户亲手写的没有编号。

    两条要求点名同一件事，一条只是说得更具体的，派更具体的那一项就都答到了，不各占一次机会。
    同一条要求列了几项就是要几项，不并成一项。用户写明的原样留着。
    """
    whose: dict[RequiredTask, set] = {}
    for name, task in named:
        whose.setdefault(task, set()).add(name)
    for task in sorted(whose, key=lambda item: (len(item.states), item.operator is not None)):
        closer = next((item for item in whose if item != task and item.direction == task.direction and task.operator in (None, item.operator)
                       and set(task.states) <= set(item.states) and not whose[item] & whose[task]), None)
        if closer and None not in whose[task]:
            whose[closer] |= whose.pop(task)
    return tuple(whose)


# ---- 对账 ----


def check(
    table: Table, inventory: Inventory, material: Material, commission: Commission, requirements: tuple[Requirement, ...], expert: str,
    count: Count = Count(),
) -> Checked:
    """两头对账，再用正常入口的 freeze 和 plan 试排一次。从上往下：要求 → 任务 → 视图 → 交付方向。从下往上：任务 → 状态 → 条目 → 要求。"""
    wrong = [
        *_entries(table, inventory, material), *_variables(table), *_requirements(table, requirements, count), *_directions(table, commission, requirements),
        *_dependent(table, commission), *_premises(table), *_needed(table), *_stood(table, inventory, material)]
    if wrong:
        # 编号对不上的表拼不出可靠的矩阵，先把这些列全。
        return Checked(tuple(dict.fromkeys(wrong)))
    try:
        matrix, effective = compose(table, inventory, material, expert), settle(commission, requirements, table, count)
        estimate, needs, (result, opened) = _tried(effective, matrix)
        held, pinned, late = _pinned(effective, matrix, result.plan, opened.plan)
        if held:
            effective = replace(effective, required=(*effective.required, *held), prepared=replace(effective.prepared, pinned=held))
            estimate, needs, (result, _) = _tried(effective, matrix)
    except ContractError as error:
        return Checked((str(error),))
    if result.status in ("INVALID_INPUT", "UNSUPPORTED"):
        return Checked(result.reasons)
    aside = tuple(f"{item.part}：{item.reason}" for item in cie.isolated(matrix))
    mixed, tight = _lumped(table, effective, result.plan)
    return Checked(
        (), result.reasons, aside, needs, effective, matrix, result.plan, estimate, pinned, late, (*_alike(table), *_apiece(table)), mixed, tight,
        bool(result.reasons) and _capped(effective, matrix))


def _capped(commission: Commission, matrix: Matrix) -> bool:
    """排不下是不是只因为委托写明了执行上限：去掉这几个数再试排，排得下就是。"""
    free = replace(commission, opportunities=None, opportunity_limit=None, max_outputs=None, max_candidates=None)
    try:
        return free != commission and not _tried(free, matrix)[2][0].reasons
    except ContractError:
        return False


def _alike(table: Table) -> tuple[str, ...]:
    """两处任务只有正文不同，规划只当一项。是不是同一个问题由写表的一方说清，程序不猜字面。"""
    ways = [(way.relation, use) for way in table.directions for use in way.operators]
    return tuple(
        f"关系 {one[0]} 上的两个 {one[1].op}，“{one[1].text}”和“{two[1].text}”写法不同，变量、范围、参数和要一起考虑的关系都相同，只会当成一项，派一次。"
        "是同一个问题就只留一处。确实是两个问题的，用 scope、parameters 或 links 写明差在哪里"
        for one, two in combinations(ways, 2) if one[1].text != two[1].text and one[0] == two[0] and all(
            getattr(one[1], name) == getattr(two[1], name) for name in ("op", "varies", "scope", "parameters", "links", "opens", "start")))


def _apiece(table: Table) -> tuple[str, ...]:
    """约定作用不止一项时，能不能由同一份方案兼证，写表的一方要说明。同一关系的两类作用本来就要两份，不用说。没有说的按各要单独一份算。"""
    wants = [(fate.id, want) for fate in table.requirements for want in fate.wanted]
    return tuple(
        f"要求 {name} 的约定作用 {want.relation}={want.effect} 没有写 shared，只能按要单独占一份方案算。委托没有说要分开交的写 true，说了的写 false"
        for name, want in wants if want.shared is None and any(other.relation != want.relation for _, other in wants))


def _lumped(table: Table, commission: Commission, plan) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """同一项关系上约定了几类作用、又准许兼证的，写表的一方要说明一份方案为什么只能落在一类。返回（没有说明的，说明了却放不下的）。

    一份方案在一项关系上只记一类。同时做到了两类，也只认得出一类，另一类就成了假缺口。能同时做到的是两种结果，要分成两项关系，各自看、各自核。
    说了互相排除、机会却不够各做一份的，也列出来：照这样约定，全部做完也交不齐。
    """
    wants: dict[str, dict[str, Want]] = {}
    for want in commission.wanted:
        wants.setdefault(want.relation, {})[want.effect] = want
    known, sent, mixed, tight = {item.relation for item in table.exclusive}, _most(plan), [], []
    for name, mine in wants.items():
        if len(mine) < 2 or not any(want.shared for want in mine.values()):
            continue
        told = f"关系 {name} 上约定了 {'、'.join(mine)} 这 {len(mine)} 类作用。一份方案在一项关系上只记一类，同时做到了几类也只算一类"
        split = "一份成果能同时做到的，是几种结果，分成几项关系，各写各的作用和看什么，dimensions 各自写全，可以重复"
        if name not in known:
            mixed.append(f"{told}。{split}。确实互相排除的才留在一起，在 exclusive 写明为什么")
        elif plan and (count := sum(want.count for want in mine.values())) > sent:
            tight.append(f"{told}，照这样至少要 {count} 份，这次计划最多做到 {sent} 份，全部做完也交不齐。要交齐，请在委托里放宽执行上限，或先交一部分")
    return tuple(mixed), tuple(tight)


def _most(plan) -> int:
    """这次计划全部做完，最多有几份方案。"""
    tasks = {task.id: task for task in plan.tasks} if plan else {}
    return sum(tasks[row.task_id].outputs for row in plan.rows) if plan else 0


def _tried(commission: Commission, matrix: Matrix) -> tuple[str | None, tuple, tuple]:
    """用正常入口试排，资源按足量给。返回机会数的由来、要主责先答的，和都答“未知”、都答“确认”时的两份结果。

    要主责先答的照列，放不放得下这时就看得见，不等答完才说。没有要答的，两份是同一个。
    """
    spec = freeze(commission, matrix)
    first = cie.plan(spec, matrix, None, ample(matrix))
    if first.status != "NEEDS":
        return spec.estimate, first.needs, (first, first)
    return spec.estimate, first.needs, tuple(
        cie.plan(spec, matrix, None, ample(matrix), [Judgment(item.id, answer, item.answer_by, "还没有答") for item in first.needs]) for answer in ("unknown", "confirmed"))


TRIES = 60  # 找补法时最多试排几次。真实适配试排一次不到 1 秒。


def _pinned(commission: Commission, matrix: Matrix, plan, opened) -> tuple[tuple[RequiredTask, ...], str | None, tuple[str, ...]]:
    """约定作用排得下，机会却先给了解除前提、开放发现或别的任务：由程序把能做它的几项写成必保，机会数不变。

    规划先排必保任务，之后的比较不看约定作用，所以要靠必保守住。够不够照成果交回以后的分法数（cie.expected）：一项任务冲着两类去，有一类要独占的，只能抵一类。
    真的放不下的不写，返回只在主责确认前提之后才排不上的几项。
    几种补法都行的，先取一次能顾到最多几类的，再取业务优先级高的（数小的），与书写次序无关。
    每添一项都试排一遍，要和已经添的各占一项任务。添不进去的换下一种，后面走不通的退回来换前面的。
    试排次数用完还没有找到的，写明是没有找到，不写成排不下。
    """
    def short(plan) -> dict[tuple[str, str], str]:
        return {key: line["next"] for key, line in aimed(plan, commission.wanted).items() if "next" in line} if plan else {}
    now, then = short(plan), short(opened)
    late = tuple(f"约定作用 {relation}={effect}：主责确认要解除的前提以后，{told}" for (relation, effect), told in then.items() if (relation, effect) not in now)
    if not (now or then):
        return (), None, ()
    ways = [(way.id, use) for way in cie.usable(matrix).search_directions for use in way.operators]
    ranks = {way.id: way.priority for way in cie.usable(matrix).search_directions}

    def kept(tasks) -> int:
        """只靠写成必保的这几项，约定的抵得上几项。"""
        return cie.expected(commission.wanted, [sure(ways, task) for task in tasks]).total
    # 同一方向、同一操作有几项的，只写方向和操作分不清是哪一项，另写冲着哪一类去。
    able = sorted(
        {made for name, use in ways if not use.opens for made in (RequiredTask(name, use.op), *(RequiredTask(name, use.op, aim=aim) for aim in use.fills))},
        key=lambda task: (ranks[task.direction], task.direction, task.operator, task.aim is not None, str(task.aim)))
    whole, left, seen = sum(want.count for want in commission.wanted), TRIES, set()

    def fits(added) -> tuple[bool, bool]:
        """把这几项都写成必保再试排：是不是各占一项、真的排上了，约定作用是不是也都有人做了。可以分开交的，做不成的会先放下、照样出计划，所以要看计划里有没有。"""
        plans = [result.plan for result in _tried(replace(commission, required=(*commission.required, *added)), matrix)[2]]
        if not all(plans):
            return False, False
        rows = [[task for task in plan.tasks if task.id in {row.task_id for row in plan.rows}] for plan in plans]
        placed = all(all(cie.met(matrix, (*commission.required, *added), tasks)[len(commission.required):]) for tasks in rows)
        return placed, placed and not any(map(short, plans))

    def choose(added=()) -> tuple[RequiredTask, ...]:
        nonlocal left
        had = kept((*commission.required, *added))
        more = [(kept((*commission.required, *added, task)) - had, task) for task in able]
        # 稳定排序：顾到的类数相同时，仍是优先级高的在前。
        for _, task in sorted((item for item in more if item[0] > 0), key=lambda item: -item[0]):
            tried = (*added, task)
            if left < 1 or (same := frozenset(Counter(tried).items())) in seen:
                continue
            seen.add(same)
            left -= 1
            placed, done = fits(tried)
            if done and kept((*commission.required, *tried)) == whole:
                return tried
            if placed and (found := choose(tried)):
                return found
        return ()
    if not (added := choose()):
        return (), None if left else f"约定作用会不会被挤掉，试排了 {TRIES} 次还没有找到都排得下的一种，不等于排不下。把必保任务或约定作用减几项，再试一次", late
    names = "、".join(f"{relation}={effect}" for relation, effect in dict.fromkeys((*now, *then)))
    told = "、".join(f"{task.direction} 的 {task.operator}{f'（冲着 {task.aim.relation}={task.aim.effect}）' if task.aim else ''}{f' {count} 项' if count > 1 else ''}" for task, count in Counter(added).items())
    return added, (
        f"约定作用 {names} 排得下，{'主责确认要解除的前提以后，' if late else ''}机会却会先给别的任务。已在生效委托里把 {told} 写成必保，机会数不变"), late


def unmatched(names, known, what: str) -> list[str]:
    """该恰好各写一次的，漏了、多了、重复了哪些。"""
    names = list(names)
    return [
        *_twice(names, what), *(f"{what} {name} 没有写" for name in known if name not in names),
        *(f"{what} {name} 不在清单里" for name in dict.fromkeys(names) if name not in known)]


def _twice(names, what: str) -> list[str]:
    return [f"{what} {name} 写了不止一次" for name, count in Counter(names).items() if count > 1]


def _entries(table: Table, inventory: Inventory, material: Material) -> list[str]:
    stopped = {item.item for item in material.adjustments if item.change == "stop"}
    wanted = ({item.id for item in inventory.entries} | {item.item for item in material.adjustments if item.change == "add"}) - stopped
    uses, cited = {item.id: item for item in table.entries}, {name for item in table.variables for name in (*item.basis, *(found.id for state in item.states for found in state.basis))}
    # 列出来又写明理由整个排除的取值，是交代为什么不用它，不算拿它作依据。
    barred = {(item.states[0].dimension, item.states[0].state) for item in table.conflicts if len(item.states) == 1}
    relied = {name for item in table.variables for name in (*item.basis, *(found.id for state in item.states if (item.id, state.id) not in barred for found in state.basis))}
    wrong = _twice((item.id for item in table.entries), "条目")
    wrong += [f"条目 {name} 没有交代这次怎么用" for name in sorted(wanted - set(uses))]
    wrong += [f"条目 {name} 这次已停用，不用写" if name in stopped else f"条目 {name} 资料里没有" for name in sorted(set(uses) - wanted)]
    for name in sorted(wanted & set(uses)):
        item = uses[name]
        if item.use != "open" and not item.why:
            wrong.append(f"条目 {name} 没有打开，也没有写原因")
        if item.use == "open" and name not in cited:
            wrong.append(f"条目 {name} 写了打开，却没有任何变量以它为依据")
        if item.use in ("none", "unclear") and name in relied:
            wrong.append(f"条目 {name} 写的是{'不适用' if item.use == 'none' else '说不清'}，却有变量以它为依据")
    quotes = {item.id: item.quote for item in inventory.entries}
    wrong += [f"变量 {item.id} 的状态 {state.id} 附的 {found.id} 不是资料原文" for item in table.variables for state in item.states for found in state.basis if quotes.get(found.id) != found.text]
    wrong += [f"unused 里的条目 {item.entry} 资料里没有" for item in table.unused if item.entry not in wanted]
    for item in table.variables:
        wrong += [
            f"变量 {item.id} 依据的条目 {name} {'这次已停用，不能引用' if name in stopped else '资料里没有'}" for name in item.basis if name not in wanted]
    return wrong


def _stood(table: Table, inventory: Inventory, material: Material) -> list[str]:
    """逐条身份写全了没有，和使用表说的是不是一回事。没有逐条声明的由 compose 从使用表写，不用核。"""
    if not table.standings:
        return []
    found, wanted = {item.id: item for item in table.standings}, {*(item.id for item in inventory.entries), *(item.item for item in material.adjustments if item.change == "add")}
    wrong = _twice((item.id for item in table.standings), "条目身份")
    wrong += [f"条目 {name} 没有写本案身份" for name in sorted(wanted - {*found})] + [f"条目身份 {name} 资料里没有" for name in sorted({*found} - wanted)]
    wrong += [f"条目 {item.id} 不是开放，没有写为什么" for item in table.standings if item.state != "open" and not item.why]
    wrong += [f"条目 {item.id} 写了{'受限' if item.state == 'limited' else '不适用'}，指不出依据" for item in table.standings if item.state in ("limited", "inapplicable") and not item.basis]
    wrong += [f"条目 {item.id} 的用途超出了资料的许可" for item in table.standings if item.kind and (
        {"free", "observe", "inspire"} & {*item.purposes} - {*item.permits} or {"alone", "together"} & {*item.purposes} and "compute" not in item.permits)]
    return wrong + [f"搜索方向 {item.id} 要改的关系在本案{'不适用' if found[item.relation].state == 'inapplicable' else '未知'}" for item in table.directions
                    if item.relation in found and found[item.relation].state in ("inapplicable", "unknown")]


def _variables(table: Table) -> list[str]:
    wrong = _twice((item.id for item in table.variables), "变量")
    used = {name for item in table.directions for use in item.operators for name in use.varies}
    # 没有操作去变的留给创作者定。他拿到的是任务所在那项关系的资料，不在里面的谁也看不到。
    aimed_at = {item.relation for item in table.directions if item.operators}
    seen = used | {name for item in table.relations if item.id in aimed_at for name in item.dimensions}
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
        if item.bare:
            if item.id in used:
                wrong.append(f"{where} 没有可算的取值，不能拿来变化")
            continue
        if len({state.text for state in item.states if not state.same_as}) < 2:
            wrong.append(f"{where} 的不同状态不到两个，没有选择余地")
        if item.id not in seen:
            wrong.append(f"{where} 没有操作去变它，也不在任何一项要改的关系里，创作者看不到它。写进它起作用的那项关系的 dimensions")
    return wrong


def _needed(table: Table) -> list[str]:
    """一个操作变到的状态要先有另一个的，那一个也要由它一起变，或者本次已经定下。否则规划会把这个状态当成做不成的，悄悄少掉。"""
    known = {item.id: {state.id: state.same_as or state.id for state in item.states} for item in table.variables}
    settled, wrong = {item.id: known[item.id].get(item.settled) for item in table.variables if item.settled}, []
    for item in table.conditions:
        state, needs = item.state, item.needs
        for way in table.directions:
            for use in way.operators:
                if state.dimension not in use.varies or needs.dimension in use.varies:
                    continue
                where = f"搜索方向 {way.id} 的 {use.op} 变化 {state.dimension}，其中 {state.state} 要先有 {needs.dimension}={needs.state}"
                if needs.dimension not in settled:
                    wrong.append(f"{where}，{needs.dimension} 却没有写进这个操作的 varies，也没有定下，这个状态会做不成。把 {needs.dimension} 一起写进 varies 和这项关系的 dimensions")
                elif settled[needs.dimension] != known[needs.dimension].get(needs.state):
                    wrong.append(f"{where}，本次却定成了 {settled[needs.dimension]}，这个状态做不成。去掉这个状态，或改掉定下的那一个")
    return wrong


def _requirements(table: Table, requirements: tuple[Requirement, ...], count: Count = Count()) -> list[str]:
    known, fates = {item.id: item for item in requirements}, {item.id: item for item in table.requirements}
    wrong = _twice((item.id for item in table.requirements), "要求")
    wrong += [f"要求 {name} 不在清单里" for name in sorted(set(fates) - set(known))]
    for name, item in known.items():
        fate = fates.get(name)
        # 强度没有说清的不在这里拦，免得一条停掉整张，由 prepare 逐条告诉人。
        if fate and item.force and (up := raised(item, fate)):
            wrong.append(f"要求 {name}“{item.text}”委托说的是{strength(item)}，却写成了{'、'.join(up)}。改写进 open，或挂在相关方向的 serves")
        if item.distinct and count.said:
            continue
        if not fate or not (fate.fixed or fate.required or fate.wanted or fate.open or fate.between or fate.minor is not None or fate.why):
            wrong.append(f"要求 {name}“{item.text}”没有去向：要写成固定条件、必保任务、约定作用、几份之间的变化、怎样才算不同或开放项，或说明这次为什么不安排")
    relations = {item.id: item for item in table.relations}
    for fate in table.requirements:
        wrong += [f"要求 {fate.id} 的 minor 写了关系 {name}，relations 里没有" for name in fate.minor or () if name not in relations]
        if fate.minor and not {item.id for item in table.relations if item.effects} - {*fate.minor}:
            wrong.append(f"要求 {fate.id} 的 minor 把分得出作用的关系全写上了，几份就没有办法再比出不同")
        for name in fate.between:
            if name not in relations:
                wrong.append(f"要求 {fate.id} 的 between 写了关系 {name}，relations 里没有")
            elif len(relations[name].effects) < 2:
                wrong.append(f"要求 {fate.id} 要看几份之间 {name} 变没变，它的 effects 却分不出两类，变了也认不出来")
            elif len({aim.effect for way in table.directions for use in way.operators if not use.opens for aim in use.fills if aim.relation == name}) < 2:
                wrong.append(f"要求 {fate.id} 要看几份之间 {name} 变没变，操作的 fills 里却没有写明哪些操作能把它做成哪几类（合起来至少两类）。成果没有变时，就没有路再补一份不同的")
    return wrong + [f"exclusive 写了关系 {item.relation}，relations 里没有" for item in table.exclusive if item.relation not in relations]


def _premises(table: Table) -> list[str]:
    """要解除的前提，写明了哪些状态仍在保留它没有，去掉以后还有没有得取。"""
    known, wrong = {item.id: item for item in table.variables}, []
    opened = {use.opens: set() for item in table.directions for use in item.operators if use.opens}
    for item in table.directions:
        for use in item.operators:
            if use.opens:
                opened[use.opens] |= set(use.varies)
    for item in table.defaults:
        where = f"前提 {item.id}"
        if item.id not in opened:
            continue
        if item.states is None:
            wrong.append(f"{where} 有操作要解除它，却没有写明取哪些状态就等于还在保留它（states）。逐个状态看过，确实没有的写 []")
            continue
        gone = [c for c in item.states if c.dimension not in known or c.state not in {state.id for state in known[c.dimension].states}]
        wrong += [f"{where} 的 states 写了 {c.dimension}={c.state}，变量里没有这个状态" for c in gone]
        kept = {(c.dimension, c.state) for c in item.states}
        for name in sorted(opened[item.id] & set(known)):
            if not {state.id for state in known[name].states} - {state for key, state in kept if key == name}:
                wrong.append(f"{where} 的 states 把 {name} 的状态全写上了，解除它的操作就没有状态可取，做不成")
        wrong += [f"{where} 仍由本次已定下的 {v.id}={v.settled} 保留，解除不了" for v in table.variables if v.settled and (v.id, v.settled) in kept]
    return wrong


def _dependent(table: Table, commission: Commission) -> list[str]:
    """必保任务和约定作用，都要有不靠解除前提的操作去做。

    写了 opens 的操作，主责没有确认就派不出去。前提是模型自己想出来的，委托要的不能取决于它获不获确认。
    用户自己点名要解除前提的，照用户写的。
    """
    ways = [(item, use) for item in table.directions for use in item.operators if not use.opens]
    wants = [(f"要求 {fate.id} 的", want) for fate in table.requirements for want in fate.wanted] + [("委托写明的", want) for want in commission.wanted]
    musts = [(f"要求 {fate.id} 的", task) for fate in table.requirements for task in fate.required]
    musts += [("委托写明的", task) for task in commission.required if task.operator != "Relax"]
    told = "要另有一个不写 opens 的操作去做，否则主责不确认那条前提就没人做"

    def undone(task: RequiredTask) -> str | None:
        """没有操作做得了这项必保任务的原因。能做的为空。"""
        named = {name.dimension for name in task.states}
        able = [named - set(use.varies) for item, use in ways if item.id == task.direction and task.operator in (None, use.op)]
        return None if set() in able else f"点名的 {'、'.join(sorted(min(able, key=len)))} 没有写进同一个操作的 varies，没人去做" if able else told
    return [
        *(f"{whose}约定作用 {want.relation}={want.effect} {told}。在那个操作的 fills 写明它" for whose, want in wants if not any(
            (aim.relation, aim.effect) == (want.relation, want.effect) for _, use in ways for aim in use.fills)),
        *(f"{whose}必保任务 {task.direction}{f' 的 {task.operator}' if task.operator else ''} {why}" for whose, task in musts if (why := undone(task)))]


def _directions(table: Table, commission: Commission, requirements: tuple[Requirement, ...]) -> list[str]:
    relations, served = {item.id: item for item in table.relations}, serving(table, commission)
    known, placed, wrong = {item.id for item in requirements}, {name for item in table.delivery for name in item.relations}, []
    for item in table.relations:
        # 只交文字、一张图都不出的，要看图的关系照样写 preview，成果只能记为待证，不改成文字就能确证。
        if item.confirmed_by == "preview" and not item.views and table.views:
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
            if strange := sorted(set(use.parameters) - set(PARAMETERS)):
                wrong.append(f"{at} 的方法参数 {'、'.join(strange)} 本版不支持，只能用 {'、'.join(PARAMETERS)}。不需要就不写 parameters")
            wrong += [f"{at} 的方法参数 {name} 没有写取值" for name, values in sorted(use.parameters.items()) if not values]
            if relation and (outside := sorted(set(use.varies) - set(relation.dimensions))):
                wrong.append(f"{at} 变化的 {'、'.join(outside)} 不属于关系 {relation.id}，在它的观察位置看不出来")
    return wrong


def serving(table: Table, commission: Commission) -> dict[str, tuple[str, ...]]:
    """搜索方向 → 它落实的要求。用户自己写的必保任务也算，写作 用户必保。冲着约定作用去的，也算落实那一条。"""
    found = {item.id: list(item.serves) for item in table.directions}
    aims = {item.id: {(aim.relation, aim.effect) for use in item.operators for aim in use.fills} for item in table.directions}
    for fate in table.requirements:
        for task in fate.required:
            if task.direction in found and fate.id not in found[task.direction]:
                found[task.direction].append(fate.id)
        for name, mine in aims.items():
            if mine & {(want.relation, want.effect) for want in fate.wanted}:
                found[name].append(fate.id)
    for task in commission.required:
        if task.direction in found:
            found[task.direction].append("用户必保")
    for name, mine in aims.items():
        if mine & {(want.relation, want.effect) for want in commission.wanted}:
            found[name].append("用户约定")
    return {name: tuple(dict.fromkeys(items)) for name, items in found.items()}


# ---- 给人看的 ----


def downward(checked: Checked, table: Table) -> list[dict]:
    """每条要求落到了哪里：固定条件、开放项，或哪几项任务、出哪几张图、进哪个交付方向。"""
    lines, told = [], aimed(checked.plan, checked.commission.wanted)
    for item in checked.commission.prepared.requirements:
        line = {"id": item.id, "quote": item.quote, "text": item.text}
        if item.fixed:
            line["fixed"] = item.fixed
        if item.distinct:
            line["distinct"] = item.distinct
            if item.rule:
                line["rule"] = cie.RULES[item.rule]
        if item.open:
            line["open"] = item.open
        if item.why:
            line["not_arranged"] = item.why
        if item.required:
            rows = {row.task_id for row in checked.plan.rows} if checked.plan else set()
            tasks = [task for task in (checked.plan.tasks if checked.plan else ()) if task.id in rows and any(cie.satisfies(task, wanted) for wanted in item.required)]
            line["required"] = [wanted.direction if not wanted.operator else f"{wanted.direction}/{wanted.operator}" for wanted in item.required]
            line["tasks"] = [task.id for task in tasks]
            line["views"] = sorted({view for task in tasks for view in cie.needed(checked.matrix, task)})
            line["delivery"] = _delivered(checked.matrix, {task.relation for task in tasks})
        if item.wanted:
            line["wanted"] = [{**told[want.relation, want.effect], "count": want.count} for want in item.wanted]
        if item.between:
            line["between"] = list(item.between)
        if item.minor is not None:
            line["counts_as_same"] = list(item.minor)
        lines.append(line)
    return lines


def few(checked: Checked) -> str | None:
    """约定几个明显不同的，这次计划全部做完也不够时，派发前先写明最多能做到几个。"""
    wanted, most = checked.commission.distinct, _most(checked.plan)
    return f"委托约定至少 {wanted} 个明显不同的方案，这次计划最多做到 {most} 个，不会自动加机会。要做够，请把委托的 opportunities 写大" if wanted and most < wanted and checked.plan else None


def aimed(plan, wanted: tuple[Want, ...]) -> dict[tuple[str, str], dict]:
    """每一项约定作用，这次有哪几项任务冲着它去，合起来够不够。没有的先提示要靠接续补，不因此拦下。

    tasks 是冲着它去的全部任务，next 只在合起来分不够时有：几项约定都指着同一项任务、又有一项要独占的，照样算少一项。
    """
    rows = {row.task_id for row in plan.rows} if plan else set()
    tasks = [task for task in (plan.tasks if plan else ()) if task.id in rows]
    aims, found = [{(aim.relation, aim.effect) for aim in task.fills} for task in tasks], {}
    split = cie.expected(wanted, aims) if wanted else None
    for number, want in enumerate(wanted):
        key, given = (want.relation, want.effect), [tasks[at].id for at in split.given[number]]
        mine, short = [task.id for task, aim in zip(tasks, aims) if key in aim], want.count - len(given)
        taken = f"，其中 {len(mine) - len(given)} 项要抵别的约定，要独占一份的不能两边都算" if len(mine) > len(given) and short else ""
        found[key] = {"relation": want.relation, "effect": want.effect, "count": want.count, **({"shared": True} if want.shared else {}), "tasks": mine,
                      **({"next": f"这次冲着它去的任务只有 {len(mine)} 项{taken}，还差 {short} 项，要靠接续补"} if short else {})}
    return found


def upward(checked: Checked, table: Table, commission: Commission) -> list[dict]:
    """每项任务取了哪些状态、依据哪个条目或是新发现、同一关系里哪几个变量留给创作者定、为哪条要求或是自主探索。"""
    variables, ways, served = {item.id: item for item in table.variables}, {item.id: item for item in table.directions}, serving(table, commission)
    lines, fates = [], {item.id: item for item in table.requirements}
    rows = {row.task_id for row in checked.plan.rows} if checked.plan else set()
    for task in checked.plan.tasks if checked.plan else ():
        if task.id not in rows:
            continue
        # 点名了别的状态的要求，不算这一项替它做的。
        mine = [name for name in served.get(task.direction, ()) if not (
            named := fates[name].required if name in fates else commission.required if name == "用户必保" else ()) or any(
                cie.satisfies(task, wanted) for wanted in named)]
        way, states = ways.get(task.direction), [{
            "variable": item.dimension, "state": item.state, "basis": list(variables[item.dimension].basis),
            **({"found": variables[item.dimension].found} if variables[item.dimension].found else {})} for item in task.states]
        lines.append({
            "id": task.id, "direction": task.direction, "operator": task.operator, "states": states, "left": list(cie.left(checked.matrix, task)),
            **({"for": mine} if mine else {"explore": (way.explore or "同一方向上多试一种") if way else "开放发现"}),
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
        """用得到变了的原文的方向：由程序去变的，和只给问题、整项关系都交给创作者定的。"""
        hit, within = {item.id for item in table.variables if set(item.basis) & set(changed)}, {item.id: set(item.dimensions) for item in table.relations}
        return sorted(item.id for item in table.directions if any(hit & (set(use.varies) or within.get(item.relation, set())) for use in item.operators))
    return {
        "from": {"name": old[1].name, "version": old[1].version, "ref": old[1].ref},
        "entries": [{"id": name, "changed": words} for name, words in sorted(changed.items())],
        "recheck": touched(table), "before": touched(old[2])}


def _standing(table: Table, inventory: Inventory, material: Material) -> dict[str, tuple]:
    uses, moves = {item.id: item.use for item in table.entries}, {item.item: item for item in material.adjustments}
    quotes = {item.id: item.quote for item in inventory.entries} | {name: item.text for name, item in moves.items() if item.change == "add"}
    return {name: (quote, uses.get(name), (moves[name].change, moves[name].text) if name in moves else None) for name, quote in quotes.items()}
