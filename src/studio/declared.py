"""专业声明：专业方确认过、程序能直接求值的那部分资料。逐案算出每个条目用不用、每条约束管到哪里，拼成使用表，不调用模型。

声明跟着一版资料走，由专业方确认，这里只解析和求值，不替专业方定规矩。写不成声明的留在 unresolved，交给局部求助、补证或保留未知。
约束编成矩阵已有的互斥，所以选行、整程规划和送给创作者的正文用的是同一份。
能与不能都要有依据：确证不行的写“不成立”，缺依据的写“待证”，两样都不放行，分开列。没有限定的一律保留。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from itertools import combinations, product
from typing import Literal

from contracts.codec import digest, dump
from contracts.search import (
    Ask, Chosen, Commission, Confirmed, Conflict, DeliveryDirection, Material, Part, Relation, Requirement, SharedDefault, State, View,
)
from studio.intake import current
from studio.table import Fate, Inventory, Item, Kind, Opened, Table, Use, Way, strength

MOST = 5000  # 一条约束最多逐一核多少种组合。更多的不猜，触发它的取法先写待证。
FORCES = {"prefer": "偏好，不是必须，可以不照", "reference": "只作参考，不等于要用"}


@dataclass(frozen=True)
class Meant:
    """一个条目可以怎么用，可以兼几样：calc 拿来算，draw 供创作者取材，observe 只用来看成果，bound 是约束。

    quote 和 name 只在没有另给条目清单时才要写。
    """

    entry: str
    roles: tuple[Literal["calc", "draw", "observe", "bound"], ...]
    why: str | None = None
    quote: str | None = None
    name: str | None = None


@dataclass(frozen=True)
class Option:
    id: str
    text: str
    same_as: str | None = None
    parts: tuple[Part, ...] | None = None


@dataclass(frozen=True)
class Axis:
    """一个专业变量。没有写 options 的只有原句，供取材和发现。本案的东西（Thing.slots）会加进来作取值。

    same_as 写明与另一个变量是同一件事。两边的取值照编号对上，编号不同的由取值自己的 same_as 写明。
    """

    id: str
    label: str
    basis: tuple[str, ...]
    options: tuple[Option, ...] = ()
    same_as: str | None = None


@dataclass(frozen=True)
class Able:
    """要有几个不同的部位都能做到同一件事。

    among 是在哪几个变量选到的东西里数。没有写就都数，核心商品也在内。核心商品写明了有这样部位的，总是算上。
    """

    can: str
    count: int = 1
    among: tuple[str, ...] = ()


@dataclass(frozen=True)
class Law:
    """on 都取了的时候，all 要同时成立，any 里至少有一组成立，able 要凑得够。三样都没写，就是 on 不能同时成立。

    force 写 usual 的是惯例和建议，只告诉人，不排除任何取法。entry 是它出自哪个条目，why 会连同它送给创作者。
    """

    id: str
    entry: str
    on: tuple[Chosen, ...]
    why: str
    force: Literal["must", "usual"] = "must"
    all: tuple[Chosen, ...] = ()
    any: tuple[tuple[Chosen, ...], ...] = ()
    able: Able | None = None


@dataclass(frozen=True)
class Need:
    """人真要做的一件事，靠 relation 那几处一起成立。委托提了才一起比，没有提就照旧开放。"""

    id: str
    entry: str
    text: str
    relation: str


@dataclass(frozen=True)
class Gate:
    """of 这一处什么时候才用，写作 类别:编号，类别有 entry、variable、law、relation、direction、view。各项条件都要满足。

    fact 对上委托里那条事实的 value。委托没有写这条事实就是待证，不当成不适用，也不当成适用。
    """

    of: str
    fact: str
    values: tuple[str, ...]


@dataclass(frozen=True)
class Declared:
    """一版资料的专业声明。material 是资料原文的校验值，confirmed 是谁凭什么确认的，stand_in 为真的是工程用的合成声明。"""

    schema: Literal["declared/1"]
    material: str
    confirmed: Confirmed
    entries: tuple[Meant, ...]
    variables: tuple[Axis, ...]
    relations: tuple[Relation, ...]
    directions: tuple[Way, ...]
    delivery: tuple[DeliveryDirection, ...]
    laws: tuple[Law, ...] = ()
    needs: tuple[Need, ...] = ()
    gates: tuple[Gate, ...] = ()
    views: tuple[View, ...] = ()
    kinds: tuple[Kind, ...] = ()
    defaults: tuple[SharedDefault, ...] = ()

    @property
    def standing(self) -> dict:
        """凭什么拿来用，见 confirmed。"""
        return dump(self.confirmed)

    def inventory(self) -> Inventory | None:
        """每个条目都带原文的，就是条目清单。"""
        if not all(item.quote for item in self.entries):
            return None
        return Inventory("inventory/1", self.material, tuple(Item(item.entry, item.quote, item.name) for item in self.entries))


@dataclass
class Worked:
    """算出来的使用表和逐条依据。wrong 是委托或声明自己矛盾、说不清算到哪里的，改好之前不往下走。

    unresolved 是程序定不了的，逐条写明是哪一类（entry 条目没有声明，part 部位能不能做到没有依据，fact 委托缺一条事实，ask 要求对不上专业资料）和挡住什么。
    """

    table: Table | None = None
    wrong: list[str] = field(default_factory=list)
    entries: list[dict] = field(default_factory=list)
    laws: list[dict] = field(default_factory=list)
    things: list[dict] = field(default_factory=list)
    unresolved: list[dict] = field(default_factory=list)
    left_out: list[str] = field(default_factory=list)
    # 声明给了输入字典的，本案用到的每条输入是什么情形。
    inputs: list[dict] = field(default_factory=list)
    # 声明里坏了、只停那一处的，和逐项判过放不放开的临时限定。
    isolated: list[dict] = field(default_factory=list)
    lifted: list[dict] = field(default_factory=list)


def _repeated(names, what: str) -> list[str]:
    return [f"{what} {name} 写了不止一次" for name, count in Counter(names).items() if count > 1]


def misfit(declared: Declared, inventory: Inventory) -> list[str]:
    """声明自己写得对不对：引用的编号都在不在，有没有写明谁确认的。"""
    known, axes = {item.id for item in inventory.entries}, {item.id: item for item in declared.variables}
    places = {
        "entry": known, "variable": set(axes), "law": {item.id for item in declared.laws}, "relation": {item.id for item in declared.relations},
        "direction": {item.id for item in declared.directions}, "view": {item.id for item in declared.views}}
    wrong = [
        *_repeated((item.entry for item in declared.entries), "声明里条目"), *_repeated(axes and (item.id for item in declared.variables), "声明里变量"),
        *_repeated((item.id for item in declared.laws), "声明里约束"), *_repeated((item.id for item in declared.needs), "声明里人物需求"),
        *([] if declared.confirmed.by.strip() and declared.confirmed.basis.strip() else ["专业声明没有写明由谁、凭什么确认"])]
    wrong += [f"声明写了条目 {item.entry}，资料里没有" for item in declared.entries if item.entry not in known]
    for item in declared.variables:
        wrong += [f"声明里变量 {item.id} 依据的条目 {name} 资料里没有" for name in item.basis if name not in known]
        wrong += _repeated((option.id for option in item.options), f"声明里变量 {item.id} 的取值")
        if item.same_as and (item.same_as not in axes or axes[item.same_as].same_as):
            wrong.append(f"声明里变量 {item.id} 写与 {item.same_as} 是同一件事，它不在声明里，或自己又归到别的变量")
        if not item.basis:
            wrong.append(f"声明里变量 {item.id} 没有写依据哪个条目")
    for law in declared.laws:
        if law.entry not in known:
            wrong.append(f"声明里约束 {law.id} 出自的条目 {law.entry} 资料里没有")
        if not law.on:
            wrong.append(f"声明里约束 {law.id} 没有写明取了什么才生效（on）")
        for item in (*law.on, *law.all, *(each for group in law.any for each in group)):
            if item.dimension not in axes:
                wrong.append(f"声明里约束 {law.id} 引用的变量 {item.dimension} 不在声明里")
    wrong += [f"声明里人物需求 {item.id} 引用的{'条目' if item.entry not in known else '关系'} 不在资料或声明里"
              for item in declared.needs if item.entry not in known or item.relation not in places["relation"]]
    for gate in declared.gates:
        kind, _, name = gate.of.partition(":")
        if name not in places.get(kind, ()):
            wrong.append(f"声明里的适用条件指着 {gate.of}，声明里没有这一处")
    return wrong


def _merged(declared: Declared) -> tuple[dict[str, Axis], dict]:
    """说的是同一件事的变量并成一个，取值照编号或 same_as 对上。返回（变量，旧名 → 规范名），拆成几份、换名和换序都不多算。"""
    axes, names = {item.id: item for item in declared.variables if not item.same_as}, {}
    for item in declared.variables:
        home = axes[item.same_as or item.id]
        known = {option.id for option in home.options}
        fresh = []
        for option in item.options:
            root = option.same_as or option.id
            names[item.id, option.id] = (home.id, root)
            if item.same_as and root not in known:
                fresh.append(replace(option, id=root, same_as=None))
        if item.same_as:
            axes[home.id] = replace(home, basis=tuple(dict.fromkeys((*home.basis, *item.basis))), options=(*home.options, *fresh))
        names[item.id] = home.id
    return axes, names


def _silent(parts: tuple[Part, ...] | None, can: str) -> bool:
    """这件东西有没有能做到这件事的部位，根本没有说。写成空的是确认没有。"""
    return parts is None or bool(parts) and not any(part.can == can for part in parts)


def _count(owned, able: Able) -> bool | None:
    """凑不凑得够。owned 是各件东西的部位。同一个部位只算一次。没有依据的、没有提供资料的，不算有，也不算没有。"""
    held: dict[str, set[str]] = {}
    for part in (part for parts in owned for part in parts or ()):
        if part.can == able.can:
            held.setdefault(part.id, set()).add(part.holds)
    sure, open_ = sum("yes" in found for found in held.values()), sum(found == {"unknown"} for found in held.values())
    return True if sure >= able.count else None if sure + open_ >= able.count or any(_silent(parts, able.can) for parts in owned) else False


def _every(found) -> bool | None:
    found = list(found)
    return False if False in found else None if None in found else True


def _some(found) -> bool | None:
    found = list(found)
    return True if True in found else None if None in found else False


def _barred(law: Law, on: dict[str, str], options: dict[str, dict[str, Option]], settled: dict[str, str], base: list[tuple[Part, ...] | None]):
    """这条约束生效时，哪些取法不行，哪些待证。返回 [(除 on 以外的取值, 是不是待证)]，只列最小的几个。组合太多算不动的返回空。

    settled 和 on 是已经知道取什么的，base 是各件核心商品自己的部位。
    """
    fixed = {**settled, **on}
    named = {item.dimension for item in (*law.all, *(each for group in law.any for each in group))}
    able = {name for name, found in options.items() if law.able and (name in law.able.among if law.able.among else any(part.can == law.able.can for item in found.values() for part in item.parts or ()))}
    free = sorted(name for name in named | able if name not in fixed and name in options)

    def holds(row: dict[str, str]) -> bool | None:
        def took(item: Chosen) -> bool | None:
            return row[item.dimension] == item.state if item.dimension in row else None
        found = [took(item) for item in law.all]
        if law.any:
            found.append(_some(_every(map(took, group)) for group in law.any))
        if law.able:
            mine = [parts for parts in base if not law.able.among or not _silent(parts, law.able.can)]
            found.append(_count([*mine, *(options[name][row[name]].parts for name in sorted(row) if name in able and row[name] in options.get(name, {}))], law.able))
        return _every(found) if found else False
    size = 1
    for name in free:
        size *= max(len(options[name]), 1)
    if size > MOST:
        return None
    rows = [dict(zip(free, values)) for values in product(*(sorted(options[name]) for name in free))]
    result = {tuple(sorted(row.items())): holds({**fixed, **row}) for row in rows}
    least: list[tuple[frozenset, bool]] = []
    for count in range(len(free) + 1):
        for names in combinations(free, count):
            groups: dict[tuple, list] = {}
            for row, value in result.items():
                groups.setdefault(tuple(item for item in row if item[0] in names), []).append(value)
            for took, values in groups.items():
                if True not in values and not any(known <= {*took} for known, _ in least):
                    least.append((frozenset(took), None in values))
    return least


def work(declared: Declared, commission: Commission, requirements: tuple[Requirement, ...], inventory: Inventory, material: Material, fates: dict[str, Fate] | None = None, holds: dict[str, str] | None = None) -> Worked:
    """逐案求值。fates 和 holds 是局部求助采纳的：没有写成字段的要求去哪里，没有依据的部位能不能做到。已经写明的不受影响。"""
    commission = current(commission)
    made, facts = Worked(), {item.id: item.value for item in commission.facts}
    axes, names = _merged(declared)
    changes, asks = {item.item: item for item in material.adjustments}, {item.id: item for item in commission.asks or ()}

    def held(item: Chosen) -> Chosen:
        return Chosen(*names.get((item.dimension, item.state), (names.get(item.dimension, item.dimension), item.state)))

    def said(items) -> str:
        return "、".join(f"{axes[item.dimension].label if item.dimension in axes else item.dimension}={next((option.text for option in found if option.id == item.state), item.state) if (found := pool.get(item.dimension, {}).values()) else item.state}" for item in items)

    def known(parts) -> tuple[Part, ...] | None:
        return parts and tuple(replace(part, holds=holds[part.id]) if holds and part.holds == "unknown" and part.id in holds else part for part in parts)

    # 适用条件。
    waits: dict[str, bool | None] = {}
    for gate in declared.gates:
        value = facts.get(gate.fact)
        now = None if value is None else value in gate.values
        waits[gate.of] = _every((waits.get(gate.of, True), now))
        if now is None:
            made.unresolved.append({"id": gate.fact, "kind": "fact", "text": f"委托没有写明 {gate.fact}，{gate.of} 用不用得上待证", "blocks": [gate.of]})

    def on(kind: str, name: str) -> bool | None:
        return waits.get(f"{kind}:{name}", True)
    stopped = {name for name, item in changes.items() if item.change == "stop"}
    alive = {item.entry for item in declared.entries if item.entry not in stopped and on("entry", item.entry)}

    # 变量和取值。本案可选用的东西加进它的位置，只供参考的不进来。
    pool: dict[str, dict[str, Option]] = {}
    for name, axis in axes.items():
        basis = [entry for entry in axis.basis if entry in alive]
        if on("variable", name) and basis:
            pool[name] = {item.id: replace(item, parts=known(item.parts)) for item in axis.options if not item.same_as}
        else:
            made.left_out.append(f"变量 {name}：{'适用条件待证' if on('variable', name) is None else '这次不适用' if not on('variable', name) else '依据的条目这次都用不上'}")
    base, settled, why = [], {}, {}

    def fix(item: Chosen, reason: str) -> None:
        item = held(item)
        if item.dimension not in pool:
            made.left_out.append(f"{reason}：没有 {item.dimension} 这个变量，只按文字送达")
        elif item.state not in pool[item.dimension]:
            made.wrong.append(f"{reason} 写了 {item.dimension}={item.state}，声明里没有这个取值")
        elif settled.setdefault(item.dimension, item.state) != item.state:
            made.wrong.append(f"{why[item.dimension]} 与 {reason} 对 {item.dimension} 说得不一样，先解开冲突再来")
        else:
            why.setdefault(item.dimension, reason)
    for thing in commission.things:
        told = {"id": thing.id, "role": thing.role, "text": thing.text}
        slots = [names.get(slot, slot) for slot in thing.slots]
        if thing.role == "core":
            base.append(known(thing.parts))
            for item in thing.states:
                fix(item, f"核心商品 {thing.id}")
        if thing.role == "choice":
            for slot in slots:
                if slot not in pool:
                    made.left_out.append(f"可选的 {thing.id}：没有 {slot} 这个位置，不进计算")
                elif thing.id in pool[slot] and pool[slot][thing.id].text != thing.text:
                    made.wrong.append(f"可选的 {thing.id} 与声明里 {slot} 的同名取值说的不是同一件")
                else:
                    pool[slot][thing.id] = Option(thing.id, thing.text, parts=known(thing.parts))
        made.things.append({**told, "used": {"core": "已定，不拿来变化", "choice": f"可选，放在 {'、'.join(slots)}" if slots else "没有写放在哪里，不进计算", "reference": "只供参考，不进计算"}[thing.role]})
    seen: dict[tuple[str, str], str] = {}
    for part in (part for parts in (*base, *(item.parts for found in pool.values() for item in found.values())) for part in parts or ()):
        if part.holds != "unknown" and seen.setdefault((part.id, part.can), part.holds) != part.holds:
            made.wrong.append(f"部位 {part.id} 能不能{part.can}，两处写得相反")

    # 用户的要求。必须的定下来或限定范围，不许的写成互斥，偏好和参考不排除任何取法。
    conflicts, needs = [], {item.id: item for item in declared.needs}
    for ask in asks.values():
        groups: dict[str, list[Chosen]] = {}
        for item in map(held, ask.states):
            groups.setdefault(item.dimension, []).append(item)
        if ask.force == "must":
            for name, items in groups.items():
                if len(items) == 1:
                    fix(items[0], f"要求 {ask.id}")
                elif name in pool:
                    made.wrong += [f"要求 {ask.id} 写了 {name}={item.state}，声明里没有这个取值" for item in items if item.state not in pool[name]]
                    conflicts += [Conflict((Chosen(name, state),), f"委托只要{said(items)}（“{ask.quote}”）") for state in sorted(set(pool[name]) - {item.state for item in items})]
        if ask.force == "forbid" and groups:
            conflicts.append(Conflict(tuple(item for items in groups.values() for item in items), f"委托不许（“{ask.quote}”）"))
        if ask.need and ask.need not in needs:
            made.unresolved.append({"id": ask.id, "kind": "ask", "text": f"{worded(ask)}说的事 {ask.need} 不在专业声明里，只按文字送达", "blocks": []})
    asked = {ask.need: ask for ask in asks.values() if ask.need in needs and ask.force in ("must", "prefer")}

    # 专业约束。
    unknown: dict[str, list[str]] = {}
    silent: dict[str, list[str]] = {}
    for law in declared.laws:
        line = {"id": law.id, "entry": law.entry, "force": law.force, "why": law.why}
        when = list(map(held, law.on))
        triggered = {item.dimension: item.state for item in when}
        law = replace(law, all=tuple(map(held, law.all)), any=tuple(tuple(map(held, group)) for group in law.any))
        if law.force == "usual":
            line["result"] = "惯例，只作建议，不排除任何取法"
        elif law.entry not in alive or on("law", law.id) is not True:
            waiting = law.entry not in stopped and None in (on("law", law.id), on("entry", law.entry))
            line["result"] = "这条约束的适用条件待证，先不放行" if waiting else "这次不适用"
            if waiting and all(name in pool for name in triggered):
                conflicts.append(Conflict(tuple(when), f"待证：{law.why}，这条用不用得上还没有依据"))
                line["pending"] = [[dump_(item) for item in when]]
        elif len(triggered) < len(when) or any(name not in pool or state not in pool[name] for name, state in triggered.items()) or any(settled.get(name, state) != state for name, state in triggered.items()):
            line["result"] = "没有触发：这次取不到它管的做法"
        else:
            found = _barred(law, triggered, pool, settled, base)
            line |= {"result": "生效", "on": [dump_(item) for item in when], "barred": [], "pending": []}
            if found is None:
                line["result"] = f"组合超过 {MOST} 种，没有逐一核，触发它的取法先写待证"
                found = [(frozenset(), True)]
            for took, pending in found:
                rest = tuple(Chosen(*item) for item in sorted(took))
                line["pending" if pending else "barred"].append([dump_(item) for item in rest])
                conflicts.append(Conflict((*when, *rest), f"{'待证，先不采用：' if pending else ''}{law.why}"))
                if pending and law.able:
                    for name, parts in (*((item.id, known(item.parts)) for item in commission.things if item.role == "core" and not law.able.among), *((said([item]), pool[item.dimension][item.state].parts) for item in rest)):
                        if _silent(parts, law.able.can):
                            silent.setdefault(name, []).append(law.id)
                        for part in parts or ():
                            if part.can == law.able.can and part.holds == "unknown":
                                unknown.setdefault(part.id, []).append(law.id)
        made.laws.append(line)
    made.unresolved += [{"id": name, "kind": "part", "text": f"{name} 能不能做到，没有依据", "blocks": [f"law:{law}" for law in dict.fromkeys(laws)]} for name, laws in sorted(unknown.items())]
    made.unresolved += [{"id": name, "kind": "fact", "text": f"{name} 没有提供部位资料，不知道有没有能做到的部位", "blocks": [f"law:{law}" for law in dict.fromkeys(laws)]} for name, laws in sorted(silent.items())]

    # 关系、方向和视图，只留还有依据的部分。
    views = tuple(item for item in declared.views if on("view", item.id))
    shown, relations = {item.id for item in views}, {}
    for item in declared.relations:
        dims = tuple(dict.fromkeys(name for old in item.dimensions if (name := names.get(old, old)) in pool))
        if not on("relation", item.id) or not dims:
            made.left_out.append(f"关系 {item.id}：{'这次不适用或适用条件待证' if dims else '涉及的变量这次都用不上'}")
            continue
        # 这次不出图的，要看图的关系没有图可看，成果只能记为待证，不改成文字就能确证。
        relations[item.id] = replace(item, dimensions=dims, views=tuple(name for name in item.views if name in shown))
    several = {name for name, found in pool.items() if len(found) > 1 and name not in settled}
    ways, serves = [], {}
    for item in declared.directions:
        uses = []
        for use in item.operators if on("direction", item.id) and item.relation in relations else ():
            varies = tuple(dict.fromkeys(name for old in use.varies if (name := names.get(old, old)) in several and name in relations[item.relation].dimensions))
            if use.varies and not varies:
                made.left_out.append(f"方向 {item.id} 的 {use.op}：要变的都已经定下，或这次用不上")
                continue
            # 人真要做的事牵涉的几处，这个操作都碰得到，就一起比。
            tied = [key for key in asked if (link := needs[key].relation) in relations and len({*relations[link].dimensions} & {*varies}) > 1]
            serves.setdefault(item.id, []).extend(asked[key].id for key in tied)
            uses.append(replace(use, varies=varies, links=tuple(dict.fromkeys((*(name for name in use.links if name in relations), *(needs[key].relation for key in tied)))),
                                fills=tuple(aim for aim in use.fills if aim.relation in relations)))
        if uses:
            ways.append(replace(item, operators=tuple(uses), serves=tuple(dict.fromkeys(serves.get(item.id, ()))), explore=item.explore or "专业声明列出的方向，委托没有限定"))
        else:
            made.left_out.append(f"方向 {item.id}：这次没有可做的操作")
    made.unresolved += [{"id": ask.id, "kind": "ask", "text": f"{worded(ask)}牵涉的几处，没有一个操作能一起变，只按文字送达", "blocks": []}
                        for ask in asked.values() if not any(ask.id in found for found in serves.values())]

    # 条目去向。创作者看得到的，是有操作要改的那几项关系里的变量。
    used = {name for item in relations.values() for name in item.dimensions}
    reached = {name for item in ways for name in relations[item.relation].dimensions}
    cited = {entry for name in pool if name in used for entry in axes[name].basis if entry in alive}
    meant, uses = {item.entry: item for item in declared.entries}, []
    for item in (*inventory.entries, *(Item(change.item, change.text) for change in changes.values() if change.change == "add")):
        if item.id in stopped:
            made.entries.append({"id": item.id, "roles": [], "result": "本次停用", "why": changes[item.id].basis})
            continue
        entry, now = meant.get(item.id), on("entry", item.id)
        if not entry:
            made.unresolved.append({"id": item.id, "kind": "entry", "text": "这一条没有可执行的声明，不知道能不能拿来算", "blocks": []})
            uses.append(Use(item.id, "unclear", "没有可执行的声明，这次不拿来算，也没有当成限制"))
        elif not now:
            uses.append(Use(item.id, "unclear" if now is None else "none", "适用条件待证" if now is None else "委托的事实不满足它的适用条件"))
        elif item.id in cited:
            uses.append(Use(item.id, "limited", changes[item.id].text) if item.id in changes else Use(item.id, "open"))
        else:
            uses.append(Use(item.id, "fixed", entry.why or ("作为约束或观察依据，不拿来变化" if {*entry.roles} & {"bound", "observe"} else "它依据的变量这次用不上")))
        last = uses[-1]
        made.entries.append({"id": item.id, "roles": list(entry.roles) if entry else [], "result": {
            "open": "可用", "limited": "限定范围内可用", "fixed": "不进计算", "none": "不适用", "unclear": "待判" if not entry else "待证"}[last.use], "why": last.why})

    delivery = tuple(replace(item, relations=kept) for item in declared.delivery if (kept := tuple(name for name in item.relations if name in relations)))
    made.table = Table(
        entries=tuple(uses),
        variables=tuple(Opened(
            name, axes[name].label, tuple(State(item.id, item.text) for item in pool[name].values()), tuple(entry for entry in axes[name].basis if entry in alive),
            settled=settled.get(name), bare=name not in settled and (len(pool[name]) < 2 or name not in reached)) for name in pool if name in used),
        relations=tuple(relations.values()), directions=tuple(ways), delivery=delivery, requirements=fated(requirements, asks, fates, made),
        conflicts=tuple(Conflict(states, reason) for states, reason in {tuple(sorted(item.states, key=lambda each: (each.dimension, each.state))): item.reason for item in conflicts if all(each.dimension in used for each in item.states)}.items()),
        views=views, kinds=declared.kinds, defaults=declared.defaults)
    return made


def fated(requirements: tuple[Requirement, ...], asks: dict, fates: dict[str, Fate] | None, made: Worked) -> tuple[Fate, ...]:
    """每条要求的去向。写成字段的照字段，没有写成字段的照局部求助采纳的，都没有就留给主责。"""
    told = []
    for item in requirements:
        ask = asks.get(item.id)
        if not ask:
            fate = _plain(item) or (fates or {}).get(item.id)
            if not fate and not item.distinct:
                made.unresolved.append({"id": item.id, "kind": "ask", "text": f"{worded(item)}（{strength(item)}）没有写成字段，不知道落到哪里", "blocks": []})
            told.append(fate or Fate(item.id, why="还没有可靠的落点，等补成字段或由主责定"))
            continue
        told.append(Fate(
            item.id, ask.force in ("must", "forbid"), ask.required, ask.wanted, between=ask.between, minor=ask.minor if ask.minor is not None or ask.force != "differ" or ask.between else (),
            open=ask.text if ask.force == "open" else f"{FORCES[ask.force]}：{ask.text}" if ask.force in FORCES else None))
    return tuple(told)


def _plain(item: Requirement) -> Fate | None:
    """委托说清了强度、又不牵涉专业关系的，照它落实。说几份之间的、只对整批说的和强度没有定的，留给后面。"""
    if item.force in ("must", "forbid"):
        return Fate(item.id, True) if item.each and not item.distinct else None
    return Fate(item.id, open=item.text if item.force == "open" else f"{FORCES[item.force]}：{item.text}") if item.force == "open" or item.force in FORCES else None


def worded(item: Requirement | Ask) -> str:
    """一条要求对外怎样称呼。几条要求可以引同一句原话，只写原话就分不清是哪一条。"""
    return f"要求“{item.text}”" if item.text == item.quote else f"要求“{item.text}”（原话“{item.quote}”）"


def dump_(item: Chosen) -> str:
    return f"{item.dimension}={item.state}"


def ref(declared: Declared) -> str:
    return digest(declared)
