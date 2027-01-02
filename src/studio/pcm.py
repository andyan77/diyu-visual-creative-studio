"""PCM 交换声明（pcm-declarations/1-draft）：严格读取、逐案求值，拼成使用表，不调用模型。

这种声明不给变量列取值，正文里的列举都是可扩展的示意。所以不编取值：从哪里切入、靠什么手段做到，才是拿来组合的两条轴，
取值是专业条目本身。变量留给创作者定，原文随任务送到。求值照声明自己的规则：全部要成立、任一成立、缺证待核，只管用到它的那条路。

一条输入有六种情形，各是各的：有值、没有提供、有冲突、写错了类型、由创作者定、要等成果出来。后五种都不当成真，也不当成假。
对象还由创作者挑的，路照走，必要条件随任务送到，成果出来再核。只有事实说不成立的才排除。

每个条目另写一份本案身份（Standing）：资料怎么说、这一案能不能用、这一案拿来做什么，三样分开。资料里只供参阅的引用（related）不参与判断，
手段的条件只管那一条手段。声明里坏了一处，只停那一处和必须靠它的（见 mend），说不清影响到哪里的才整份不收。
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Literal

from contracts.codec import ContractError, added, canonical, digest, parse, text_digest
from contracts.search import (
    Aim, Basis, Chosen, Commission, Conflict, DeliveryDirection, Effect, Material, OperatorUse, Relation, Requirement, Standing, State,
)
from studio import experts
from studio.declared import Worked, fated, worded
from studio.intake import current
from studio.table import Fate, Inventory, Opened, Table, Use, Way

SCHEMA = "pcm-declarations/1-draft"
# 这几类输入由创作者提出方案时定下。其余来源没有给的，谁也不能替它当成成立。
OWN = {"proposed_path", "object_fact", "person_fact"}
FROM = {
    "object_fact": "商品事实", "person_fact": "人物事实", "supply_fact": "供给事实", "commission": "委托", "authorized_decision": "获准决定",
    "proposed_path": "拟议路径", "verified_context": "核实过的条件", "evidence": "成果证据"}
OPS = ("eq", "neq", "gte", "in", "withinClosed")
# 声明里的操作编号 → 搜索用的操作。解除假设要先有写明的前提，这里不自动派。
MOVES = {"opVary": "Vary", "opInvert": "Invert", "opReframe": "Reframe", "opTransfer": "Transfer", "opRecombine": "Recombine"}
ENTRY, MATE, OTHER = "entry", "mate", "other"
UNLIMITED = "委托没有限定搭档来源，按开放"
SHUNNED = "没有触发：委托写明不走这种手段"
# 声明没有写哪项关系凭什么证据才算做到，所以不替它分。能说的只有这一句，随观察的问题送到出图、看图和判断的各方。
STILL = "（静图认定不了动作过程、实际穿着感受和供给，这些写看不清）"


@dataclass(frozen=True)
class Domain:
    type: Literal["open", "relative", "continuous", "integer"]
    reference: str | None = added(None)
    boundary: str | None = added(None)
    unit: str | None = added(None)
    extent: str | None = added(None)
    component: str | None = added(None)
    range: tuple[float, ...] | None = added(None)


@dataclass(frozen=True)
class Entry:
    """一个专业条目。字段照声明原样，含义见资料自己的声明字典。"""

    id: str
    kind: Literal["principle", "perspective", "operation", "input_group", "field", "person", "facet", "variable", "assessment", "evidence", "relation", "mechanism", "opportunity"]
    uses: tuple[Literal["compute", "inspire", "condition", "free", "observe"], ...]
    quoteSha256: str
    paths: tuple[str, ...] = added(())
    related: tuple[str, ...] = added(())
    policy: tuple[str, ...] = added(())
    layer: str | None = added(None)
    origin: str | None = added(None)
    group: str | None = added(None)
    defaultRole: str | None = added(None)
    domain: Domain | None = added(None)
    check: tuple[str, ...] = added(())
    operations: tuple[str, ...] = added(())
    sameAs: str | None = added(None)
    status: str | None = added(None)
    joint: tuple[str, ...] = added(())
    alternatives: tuple[str, ...] = added(())
    hold: tuple[str, ...] = added(())
    observe: tuple[str, ...] = added(())
    opens: tuple[str, ...] = added(())


@dataclass(frozen=True)
class Input:
    id: str
    source: Literal["object_fact", "person_fact", "supply_fact", "commission", "authorized_decision", "proposed_path", "verified_context", "evidence"]
    object: str
    type: Literal["boolean", "integer", "number", "string", "enum", "itemRef"]
    unit: str
    name: str
    missing: Literal["pending"]
    minimum: float | None = added(None)
    values: dict[str, str] | None = added(None)
    requiresRefs: tuple[str, ...] = added(())


@dataclass(frozen=True)
class Rule:
    """when 和 requires 是条件树：all、any 套着单项比较。读进来时逐项核过写法。"""

    id: str
    basis: tuple[str, ...]
    scope: str
    kind: Literal["necessary", "binding", "evidence", "eligibility", "opportunity"]
    when: dict
    requires: dict
    unknown: Literal["pending"]


@dataclass(frozen=True)
class Unread:
    """声明里读不懂的一处：哪一栏、编号、管着哪个条目、为什么。raw 是原样，不改。"""

    part: Literal["items", "inputs", "rules"]
    id: str
    of: str
    why: str
    raw: str


@dataclass(frozen=True)
class Pcm:
    schema: Literal["pcm-declarations/1-draft"]
    version: str
    material: str
    items: tuple[Entry, ...]
    inputs: tuple[Input, ...]
    rules: tuple[Rule, ...]
    # 读不懂的几处，由 load 写。
    unread: tuple[Unread, ...] = added(())

    def inventory(self) -> None:
        """这种声明只带原文的摘要，条目清单要另给。"""

    @property
    def standing(self) -> dict:
        """这份声明凭什么拿来用。候选稿没有正式采用，不替谁写确认。"""
        return {"by": f"声明自带的版本 {self.version}", "basis": "候选稿，用户授权联调，没有正式采用", "stand_in": False, "draft": True}


def load(data) -> Pcm:
    """逐条读。一条里有本版不认识的字段、种类或写法，只记下这一条读不懂。连编号或管着谁都读不出的，说不清影响到哪里，整份不收。"""
    if isinstance(data, Pcm):
        return data
    parts = {"items": Entry, "inputs": Input, "rules": Rule}
    if not isinstance(data, dict) or not all(isinstance(data.get(name), (list, tuple)) for name in parts):
        return parse(Pcm, data, "专业声明")
    made, kept = parse(Pcm, {**data, **{name: [] for name in parts}}, "专业声明"), {}
    unread = list(made.unread)
    for name, kind in parts.items():
        kept[name] = []
        for n, row in enumerate(data[name]):
            try:
                kept[name].append(parse(kind, row, f"专业声明.{name}[{n}]"))
            except ContractError as reason:
                of = row.get("scope" if name == "rules" else "id") if isinstance(row, dict) else None
                if not isinstance(of, str) or not isinstance(row.get("id"), str):
                    raise
                unread.append(Unread(name, row["id"], of, str(reason), canonical(row)))
    return replace(made, **{name: tuple(rows) for name, rows in kept.items()}, unread=tuple(unread))


def _repeated(names, what: str) -> list[str]:
    return [f"{what} {name} 写了不止一次" for name, count in Counter(names).items() if count > 1]


def leaves(tree) -> list[dict]:
    """条件树里的各个单项。"""
    if not isinstance(tree, dict):
        return []
    return [leaf for key in ("all", "any") for branch in (tree[key] if isinstance(tree.get(key), list) else ()) for leaf in leaves(branch)] if {"all", "any"} & set(tree) else [tree]


def picks(rule: Rule, inputs: dict[str, Input]) -> set[str]:
    """这条规则靠哪几个“这次走不走”的真假值触发。由提方案的一方定，不是事实。"""
    return {name for leaf in leaves(rule.when) for name in refs(leaf) if inputs[name].source == "proposed_path" and inputs[name].type == "boolean"}


def undecided(tree, given) -> list[dict]:
    """还定不了的条件里，仍能改变结果的那几条叶子。已经成立、或已经排除的分支不再问。几条合起来才定得了的，逐条都在。"""
    if holds(tree, given) is not None:
        return []
    branch = next((tree[key] for key in ("all", "any") if key in tree), None)
    return [tree] if branch is None else [leaf for item in branch for leaf in undecided(item, given)]


def refs(leaf: dict) -> list[str]:
    return [leaf[name] for name in ("ref", "valueRef", "upperRef", "minRef", "maxRef") if name in leaf]


def _tree(tree, inputs: dict[str, Input], told: list[str]) -> dict:
    """整理条件树。读不懂的那一处换成“不知道”，写明为什么，其余照常：都要满足的因此待证，任一满足的，别的满足了照走。"""
    if isinstance(tree, dict) and len(tree) == 1 and ({"all", "any"} & set(tree)):
        (key, branches), = tree.items()
        if isinstance(branches, (list, tuple)) and branches:
            return {key: [_tree(branch, inputs, told) for branch in branches]}
    if why := _odd(tree, inputs):
        told.append(why)
        return {"unread": why}
    return tree


def _odd(leaf, inputs: dict[str, Input]) -> str | None:
    """一项比较写得对不对。对的为空。"""
    shape = {"eq": {"value"}, "neq": {"value"}, "gte": {"value"}, "in": {"value"}, "withinClosed": {"upperRef", "minRef", "maxRef"}}
    if not isinstance(leaf, dict) or leaf.get("op") not in OPS or not isinstance(leaf.get("ref"), str):
        return f"本版不支持的条件写法 {leaf}"
    need, rest = shape[leaf["op"]], set(leaf) - {"ref", "op"}
    if rest != need and not (leaf["op"] in ("eq", "neq", "gte") and rest == {"valueRef"}):
        return f"本版不支持的条件写法 {leaf}"
    if gone := [name for name in refs(leaf) if name not in inputs]:
        return f"用到的输入 {'、'.join(map(str, gone))} 没有可用的声明"
    if "value" in leaf:
        for value in leaf["value"] if leaf["op"] == "in" and isinstance(leaf["value"], (list, tuple)) else [leaf["value"]]:
            if typed(inputs[leaf["ref"]], value, None) is None:
                return f"拿 {leaf['ref']} 和 {value!r} 比，类型或取值对不上"
    if leaf["op"] == "gte" and inputs[leaf["ref"]].type not in ("integer", "number"):
        return f"拿 {leaf['ref']} 比大小，它不是数"
    if len({(inputs[name].type, inputs[name].unit) for name in refs(leaf)}) > 1:
        return f"比较的几项 {'、'.join(refs(leaf))} 类型或单位不同"
    return None


# 缺了就说不清这一条本身的引用。其余的引用断了，只去掉那一条引用。
NEEDED = ("joint", "hold", "policy")
OPTIONAL = ("paths", "related", "check", "operations", "alternatives", "observe", "opens")


@dataclass(frozen=True)
class Mended:
    """整理过的声明。off 是停用的条目和原因，notes 是去掉的引用和读不懂的条件。正本不改。"""

    made: Pcm
    off: dict[str, str]
    notes: tuple[str, ...]


def mend(made: Pcm, inventory: Inventory) -> Mended:
    """坏了一处，只停那一处和必须靠它的。一条规则依据里的别的条目只作解释，坏了不连累，写了不存在的编号才算依据断了。"""
    quotes, items, off, notes = {item.id: item for item in inventory.entries}, {item.id: item for item in made.items}, {}, []

    def stop(name: str, why: str) -> None:
        off.setdefault(name, why)
    for item in made.unread:
        if item.part == "inputs":
            notes.append(f"输入 {item.id} 读不懂：{item.why}")
        else:
            stop(item.of, f"{'管它的规则 ' + item.id if item.part == 'rules' else '声明里这一条'}本版不支持：{item.why}")
    for name in quotes:
        if name not in items:
            stop(name, "资料里有这一条，没有专业声明")
    known = {*items, *off}
    for name, entry in items.items():
        found = quotes.get(name)
        if not found:
            stop(name, "声明了这一条，资料原文里没有")
            continue
        if text_digest(found.quote) != entry.quoteSha256:
            stop(name, "原文和声明时的不是同一段")
        if found.name and not found.quote.startswith(f"{name} · {found.name}"):
            stop(name, f"名称“{found.name}”和原文开头对不上")
        needs = {*(other for group in NEEDED for other in getattr(entry, group)), *(filter(None, (entry.sameAs, *((entry.domain.reference, entry.domain.boundary) if entry.domain else ()))))}
        if gone := sorted(needs - known):
            stop(name, f"必须靠的 {'、'.join(gone)} 声明里没有")
        elif entry.sameAs in items and items[entry.sameAs].sameAs:
            stop(name, f"写与 {entry.sameAs} 是同一件事，它自己又归到别的条目")
        if cut := {group: tuple(other for other in getattr(entry, group) if other in known) for group in OPTIONAL if not {*getattr(entry, group)} <= known}:
            notes += [f"条目 {name} 的 {group} 引用了 {other}，声明里没有，只去掉这一处引用" for group in cut for other in getattr(entry, group) if other not in known]
            items[name] = replace(entry, **cut)
    good, given = {}, {item.id for item in made.inputs}
    for item in made.inputs:
        if gone := [name for name in item.requiresRefs if name not in given]:
            notes.append(f"输入 {item.id} 要一起有的 {'、'.join(gone)} 没有声明，这条输入不采用")
        elif (item.type == "enum") != bool(item.values):
            notes.append(f"输入 {item.id} 的取值表和类型对不上，这条输入不采用")
        else:
            good[item.id] = item
    rules, seen = [], Counter(rule.scope for rule in made.rules)
    for rule in made.rules:
        if rule.scope not in known:
            notes.append(f"规则 {rule.id} 管的条目 {rule.scope} 声明里没有，用不到")
            continue
        if gone := [name for name in rule.basis if name not in known]:
            stop(rule.scope, f"规则 {rule.id} 的依据 {'、'.join(gone)} 声明里没有")
        if seen[rule.scope] > 1:
            stop(rule.scope, "有不止一条规则管它，说不清照哪一条")
        told: list[str] = []
        rules.append(replace(rule, when=_tree(rule.when, good, told), requires=_tree(rule.requires, good, told)))
        notes += [f"规则 {rule.id} 有一处条件按不知道算：{line}" for line in told]
    while more := {name: other for name, entry in items.items() if name not in off for other in (*entry.joint, *entry.hold, *entry.policy, entry.sameAs, *((entry.domain.reference, entry.domain.boundary) if entry.domain else ())) if other in off}:
        for name, other in more.items():
            stop(name, f"必须靠的 {other} 停用了：{off[other]}")
    return Mended(replace(made, items=tuple(items.values()), inputs=tuple(good.values()), rules=tuple(rules), unread=()), off, tuple(dict.fromkeys(notes)))


def misfit(made: Pcm, inventory: Inventory) -> list[str]:
    """说不清是不是这一版、或说不清影响到哪里的，整份不收。别的毛病只停那一处，见 mend。"""
    wrong = [
        *_repeated((item.id for item in (*made.items, *(item for item in made.unread if item.part == "items"))), "声明里条目"),
        *_repeated((item.id for item in (*made.inputs, *(item for item in made.unread if item.part == "inputs"))), "声明里输入"), *_repeated((item.id for item in made.rules), "声明里规则"),
        *(f"声明里 {name} 既是条目又是输入" for name in sorted({item.id for item in made.items} & {item.id for item in made.inputs}))]
    if not any(made.version in item.quote for item in inventory.entries):
        wrong.append(f"声明写的是 {made.version} 版，资料原文里没有这个版本号，不是同一版")
    if wrong:
        return wrong
    done = mend(made, inventory)
    left = {item.kind for item in done.made.items if item.id not in done.off and "compute" in item.uses}
    if "relation" not in left or not left & {"perspective", "opportunity"}:
        return ["停用对不上的几条之后，没有可用的关系或切入处", *(f"条目 {name}：{why}" for name, why in list(done.off.items())[:12]), *done.notes[:12]]
    return []


# ---- 输入和求值 ----


def typed(item: Input, value, items) -> object | None:
    """值合不合这条输入的类型和下限。不合的为空，等于没有核实。items 是同版条目编号，没有给就不核引用。"""
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    good = {
        "boolean": lambda: isinstance(value, bool), "integer": lambda: number and isinstance(value, int), "number": lambda: number and math.isfinite(value),
        "string": lambda: isinstance(value, str) and bool(value.strip()), "enum": lambda: isinstance(value, str) and value in (item.values or {}),
        "itemRef": lambda: isinstance(value, str) and (items is None or value in items)}[item.type]()
    return value if good and (item.minimum is None or not number or value >= item.minimum) else None


def spelled(item: Input, text: str) -> object | None:
    """把委托里写成文字的值读成这条输入的类型。读不成的为空。"""
    try:
        value = {"boolean": {"true": True, "false": False}.get, "integer": int, "number": float}.get(item.type, str)(text.strip())
    except ValueError:
        return None
    return None if value is None else typed(item, value, None)


class Given:
    """一次判断手上有的值。said 是输入编号 → 各处写的值。写得不一样的有冲突，不挑有利的那个。

    hope 是准许由创作者定的来源。没有值、又由他定的，问“能不能成立”时按能成立算，问“成立没有”时仍是不知道。
    """

    def __init__(self, made: Pcm, said: dict[str, list], hope=frozenset()):
        self.inputs, self.items, self.said, self.hope = {item.id: item for item in made.inputs}, {item.id for item in made.items}, said, hope

    def clash(self, name: str) -> bool:
        return len({repr(value) for value in self.said.get(name, ())}) > 1

    def get(self, name: str, seen=()) -> object | None:
        found = self.said.get(name, ())
        if len(found) == 0 or self.clash(name):
            return None
        item = self.inputs[name]
        if any(other not in seen and self.get(other, (*seen, name)) is None for other in item.requiresRefs):
            return None
        return typed(item, found[0], self.items)

    def own(self, name: str) -> bool:
        """没有人给值，由创作者在方案里定。"""
        return not self.said.get(name) and self.inputs[name].source in self.hope


def _leaf(leaf: dict, given: Given, hoping: bool) -> bool | None:
    if "unread" in leaf:
        return None
    values = {key: given.get(leaf[key]) for key in ("ref", "valueRef", "upperRef", "minRef", "maxRef") if key in leaf}
    if None in values.values():
        blank = [leaf[key] for key, value in values.items() if value is None]
        return True if hoping and all(map(given.own, blank)) else None
    value, other = values["ref"], values.get("valueRef", leaf.get("value"))
    if leaf["op"] == "withinClosed":
        low, high, least, most = values["ref"], values["upperRef"], values["minRef"], values["maxRef"]
        if low > high or least > most:
            return None
        return True if least <= low and high <= most else False if high < least or low > most else None
    return {"eq": lambda: value == other, "neq": lambda: value != other, "gte": lambda: value >= other, "in": lambda: value in other}[leaf["op"]]()


def holds(tree: dict, given: Given, hoping: bool = False) -> bool | None:
    """条件成不成立。不知道为空。"""
    if "all" in tree:
        found = [holds(branch, given, hoping) for branch in tree["all"]]
        return False if False in found else None if None in found else True
    if "any" in tree:
        found = [holds(branch, given, hoping) for branch in tree["any"]]
        return True if True in found else None if None in found else False
    return _leaf(tree, given, hoping)


Verdict = Literal["inactive", "keep", "exclude", "pending", "carried"]


def judge(rule: Rule, given: Given) -> Verdict:
    """这条规则对这一处怎样判。没有触发的不参与排除。carried 是条件都还由创作者定，路照走，条件随任务送到。"""
    when = holds(rule.when, given)
    if when is not True:
        return "inactive" if when is False else "pending"
    found = holds(rule.requires, given)
    return "keep" if found else "exclude" if found is False else "carried" if given.hope and holds(rule.requires, given, True) else "pending"


def spoken(tree: dict, given: Given) -> str:
    """还没有证实的必要条件，照输入的名称写成一句话给创作者。"""
    if "any" in tree:
        return "至少做到一样（" + "；".join(spoken(branch, given) for branch in tree["any"]) + "）"
    if "all" in tree:
        return "；".join(filter(None, (spoken(branch, given) for branch in tree["all"] if holds(branch, given) is not True)))
    if "unread" in tree:
        return "有一处条件这一版读不懂，按不知道算"
    item = given.inputs[tree["ref"]]
    if "valueRef" in tree or tree["op"] == "withinClosed":
        others = [given.inputs[name].name for name in refs(tree)[1:]]
        return f"{item.name}，{ {'eq': '要等于', 'neq': '不能等于', 'gte': '不少于'}.get(tree['op'], '连同上限都要落在许可范围内：')}{'、'.join(others)}"
    if item.type == "boolean":
        return item.name if tree["value"] == (tree["op"] == "eq") else f"不能是：{item.name}"
    label = "、".join((item.values or {}).get(value, str(value)) for value in (tree["value"] if tree["op"] == "in" else [tree["value"]]))
    return f"{item.name}{ {'eq': '是', 'neq': '不是', 'gte': '不少于', 'in': '是其中之一：'}[tree['op']]}{label}{'' if item.type in ('enum', 'string') else f' {item.unit}'}"


# ---- 本案 ----


def _ours(made: Pcm, commission: Commission, expert: str, given: int | None = None) -> dict[str, list]:
    """程序自己就知道的几条，和各条的出处：几件核心商品、这位专家做哪一类委托、搭档来源、展示规范、交付数怎样算。声明没有这条输入的不写。
    given 是委托自己写明的件数。"""
    found, inputs = {}, {item.id: item for item in made.inputs}
    core = [item for item in commission.things if item.role == "core"]
    # 几张图可能是同一件的几面，一张图也可能照了几件，张数不是件数。没有写明的，件数未知，见 uncounted。
    anchors = given or len(core)
    if anchors:
        found["anchorCount"] = anchors, "委托里的核心商品" if core else "委托写明的件数"
        # 一件的就是单品。两件以上的，是配成一套还是一盘货，件数说明不了，留给委托写明。
        code = experts.WORKS.get(expert) if anchors == 1 else None
        if code and "briefKind" in inputs and code in (inputs["briefKind"].values or {}):
            found["briefKind"] = code, f"{anchors} 件核心商品，交给{expert}"
    if "memberPolicy" in inputs and "open" in (inputs["memberPolicy"].values or {}):
        # 没有提搭档就是没有限定，与写明不限一样开放。写明只用清单里的才收紧。
        found["memberPolicy"] = "open", UNLIMITED
    if norm := experts.NORMS.get(expert):
        found["whiteOnly"], found["propBan"] = (norm.white, "展示规范"), (norm.bare, "展示规范")
    if commission.goal and commission.goal.rule != "most":
        found["amountMode"] = {"about": "target", "exact": "exact", "least": "minimum"}[commission.goal.rule], "委托要的套数"
        found["requiredOutputs"] = commission.goal.count, "委托要的套数"
    return {name: value for name, value in found.items() if name in inputs}


@dataclass
class _Case:
    """本案的事实。said 是整案的，things 是各件东西自己的，told 是每条输入的来历，给人查。"""

    said: dict[str, list] = field(default_factory=dict)
    things: dict[str, dict[str, list]] = field(default_factory=dict)
    told: dict[str, dict] = field(default_factory=dict)
    wrong: dict[str, str] = field(default_factory=dict)


def _bound(made: Pcm, commission: Commission, expert: str, extra) -> _Case:
    case, inputs = _Case(), {item.id: item for item in made.inputs}

    def put(where: dict, name: str, value, source: str, shown) -> None:
        where.setdefault(name, []).append(value)
        case.told.setdefault(name, {"id": name, "name": inputs[name].name, "source": FROM[inputs[name].source], "values": []})["values"].append({"value": shown, "from": source})
    given = [(None, item.id, item.value, item.text) for item in commission.facts if item.value is not None]
    given += [(thing.id, item.id, item.value, f"{thing.id}：{item.text}") for thing in commission.things for item in thing.facts if item.value is not None]
    given += [(None, name, value, f"{quote}（局部解读）") for name, (value, quote) in (extra or {}).items()]
    for thing, name, value, source in given:
        if name not in inputs:
            continue
        read = spelled(inputs[name], value)
        put(case.said if thing is None else case.things.setdefault(thing, {}), name, value if read is None else read, source, value)
        if read is None:
            case.wrong[name] = f"{name}（{inputs[name].name}）写的是“{value}”，类型或范围不对，按没有核实算"
    counted = Given(made, case.said).get("anchorCount") if "anchorCount" in inputs else None
    for name, (value, source) in _ours(made, commission, expert, counted).items():
        # 委托自己写明的以委托为准。
        if name not in case.said:
            put(case.said, name, value, source, value)
    return case


PURPOSES = {"alone": "独立探索", "together": "联合探索", "free": "由创作者在格内自主", "limit": "作筛选约束", "observe": "作观察依据", "inspire": "取材"}


def _lifted(made: Pcm, material: Material, rules: dict[str, Rule], inputs: dict[str, Input], case: _Case, out: Worked) -> dict[str, tuple[bool, str]]:
    """写明了什么时候放开的临时限定，逐项判：条目 → 放不放开和判断。只动这一项，缺证据的照旧限定，用户的要求不归它管。"""
    found = {}
    for item in material.adjustments:
        if not (told := item.unless):
            continue
        rule, names = rules.get(told.item), [fact.id for fact in told.facts]
        if item.change != "limit" or not rule or not {*names} <= {*inputs}:
            out.wrong.append(f"{item.item} 的限定写了什么时候放开，却{'不是限定' if item.change != 'limit' else f'没有 {told.item} 这条可以判断的规则' if not rule else f'用了声明里没有的输入 {"、".join(sorted({*names} - {*inputs}))}'}")
            continue
        said = {**case.said, **{name: [True] for name in picks(rule, inputs)}}
        for fact in told.facts:
            value = spelled(inputs[fact.id], fact.value) if fact.value is not None else None
            said[fact.id] = [*(said.get(fact.id, ()) if fact.id not in names else ()), fact.value if value is None else value] if fact.value is not None else []
        verdict = judge(rule, Given(made, said))
        free = verdict == {"holds": "keep", "fails": "exclude"}[told.lifts]
        found[item.item] = free, verdict
        out.lifted.append({
            "item": item.item, "text": item.text, "law": rule.id, "lifted": free, "verdict": {"keep": "成立", "exclude": "不成立", "pending": "待证", "inactive": "没有触发", "carried": "待证"}[verdict],
            "facts": [{"id": fact.id, "text": fact.text, "value": fact.value} for fact in told.facts]})
    return found


def work(made: Pcm, commission: Commission, requirements: tuple[Requirement, ...], inventory: Inventory, material: Material, expert: str = "", fates: dict[str, Fate] | None = None, facts: dict | None = None) -> Worked:
    """逐案求值。fates 和 facts 是局部求助采纳的：没有写成字段的要求去哪里，委托里说到、没有写成字段的事实（编号 → 值和原句）。"""
    commission = current(commission)
    out, quotes, mended = Worked(), {item.id: item for item in inventory.entries}, mend(made, inventory)
    raw, made, off = {item.id: item for item in made.items}, mended.made, mended.off
    out.isolated = [*({"id": name, "why": why} for name, why in off.items()), *({"id": None, "why": line} for line in mended.notes)]
    rules, inputs, case = {rule.scope: rule for rule in made.rules}, {item.id: item for item in made.inputs}, _bound(made, commission, expert, facts)
    judged = _lifted(made, material, rules, inputs, case, out)
    changes = {item.item: item for item in material.adjustments if item.item not in judged or not judged[item.item][0]}
    stopped, held = ({name for name, item in changes.items() if item.change == kind} for kind in ("stop", "hold"))
    items = {item.id: item for item in made.items if item.id not in stopped and item.id not in off}
    label = lambda name: quotes[name].name or name if name in quotes else name
    # 委托点名不许的那一条整个不用。只不许其中一种取法的，别的照旧，见下面的互斥。
    banned = {ask.need: ask for ask in commission.asks or () if ask.force == "forbid" and ask.need in items}
    failed: set[str] = set()
    computes = lambda name: name in items and "compute" in items[name].uses and name not in held and name not in banned and name not in failed
    open_ = Given(made, case.said).get("memberPolicy") == "open" if "memberPolicy" in inputs else False
    hope = frozenset(OWN if open_ else {"proposed_path"})
    asks, choices = {item.id: item for item in commission.asks or ()}, [item for item in commission.things if item.role == "choice"]
    lines: dict[str, dict] = {}
    # 规则 → 判定。后面都用它，不从写给人看的话里再认一遍。
    ruled: dict[str, Verdict | None] = {}
    for item in changes.values():
        out.wrong += [f"对 {item.item} 的限定要 {name} 成立，声明里没有这条是真假值的输入" for name in item.needs if name not in inputs or inputs[name].type != "boolean"]
        if item.needs and item.item not in rules:
            out.wrong.append(f"{item.item} 没有可以加条件的规则，限定只能写成文字")
        if item.change == "add":
            out.unresolved.append({"id": item.item, "kind": "fact", "text": f"本次增加的“{item.text}”没有可执行的声明，只记下，不进计算", "blocks": []})
    if out.wrong:
        return out

    def note(rule: Rule, verdict: Verdict | None, result: str, **more) -> None:
        ruled[rule.id] = verdict
        used = [{"id": name, "value": each["value"], "from": each["from"]} for name in dict.fromkeys(name for tree in (rule.when, rule.requires) for leaf in leaves(tree) for name in refs(leaf)) for each in case.told.get(name, {"values": ()})["values"]]
        lines[rule.id] = {"id": rule.id, "entry": rule.scope, "force": "must", "why": label(rule.scope), "result": result, **more, **({"facts": used} if used and verdict != "inactive" else {})}

    # 一、入口。规则准许的机会打开它列出的条目。没有一条机会适用的，各个视角都还有资格。
    entries: list[str] = []
    uncounted = {"anchorCount", "briefKind"} & {*inputs} if "anchorCount" in inputs and not case.said.get("anchorCount") else set()
    if uncounted:
        out.unresolved.append({"id": "anchorCount", "kind": "input", "text": "没有写明委托要做的是几件商品，写一个整数。只看委托的文字，不数图片，同一件可以附几面图。文字没有说清几件的不答，也可以在 things 里一件写一条", "blocks": []})

    def doubt(name: str, why: str, blocks: list[str]) -> None:
        item, told = inputs[name], ""
        if item.values:
            told = "，取值：" + "；".join(f"{key}={text}" for key, text in item.values.items())
        elif item.type == "string":
            told = "，用一个短词写明是哪件事。两处说的是同一件事就写同一个词，只是叫法不同也算同一件事"
        # 委托的文字里可能说到的，请人凭原句读。商品、供给这些要另有事实，不从文字里猜。
        out.unresolved.append({"id": name, "kind": "input" if item.source in ("commission", "verified_context") else "fact", "text": f"没有写明{item.name}{told}。{why}", "blocks": blocks})
    for item in (item for item in items.values() if item.kind == "opportunity" and item.opens and item.id in rules and computes(item.id)):
        rule = rules[item.id]
        found = judge(rule, Given(made, case.said))
        # 要先有人提出来核的，没有人提出就是没有触发，与触发之后缺依据是两回事，不拿它去问。
        unasked = {name: [False] for name in picks(rule, inputs) if not case.said.get(name)}
        if found == "pending" and unasked and holds(rule.when, Given(made, {**case.said, **unasked})) is False:
            note(rule, "inactive", "没有触发：这次没有提出要核它")
            continue
        note(rule, found, {"keep": "成立，打开它列出的入口", "exclude": "不成立，不打开", "pending": "待证，先不打开", "inactive": "没有触发"}[found])
        if found == "keep":
            entries += item.opens
        if found == "pending":
            for name in dict.fromkeys(name for leaf in undecided({"all": [rule.when, rule.requires]}, Given(made, case.said)) for name in refs(leaf)):
                if not case.said.get(name) and inputs[name].source != "proposed_path" and name not in uncounted:
                    doubt(name, f"{label(item.id)}先不打开", [f"law:{rule.id}"])
    # 按开放算，是因为没有写成字段。硬要求只写成一句话的，里面可能就有限定，请人凭原句读一次。
    if any(value["from"] == UNLIMITED for value in case.told.get("memberPolicy", {"values": ()})["values"]) and any(
            item.force in ("must", "forbid", None) and not item.distinct and not ((ask := asks.get(item.id)) and (ask.states or ask.need or ask.required or ask.wanted)) for item in requirements):
        doubt("memberPolicy", "先按开放", [])
    for ask in asks.values():
        if ask.need and ask.need not in raw:
            out.unresolved.append({"id": ask.id, "kind": "fact", "text": f"{worded(ask)}说的事 {ask.need} 不在专业声明里，只按文字送达", "blocks": []})
    entries = entries or [name for name, item in items.items() if item.kind == "perspective"]

    # 二、关系。每一项都看到它自己的手段为止。和入口相邻不相邻只供参阅，不拿来判有没有资格。
    core = {item.id: case.things.get(item.id, {}) for item in commission.things if item.role == "core"}
    mates = {item.id: case.things.get(item.id, {}) for item in choices}

    # 说整个序列有几套的那几条输入。一项任务只交一套，是另一回事。
    sets = {item.id for item in made.inputs if item.source == "proposed_path" and item.unit == "套"}

    def tried(path: str, mate: str | None, hope=hope, chosen: bool = True, alone: bool = False) -> tuple[Verdict, str]:
        """选了这条手段，成不成立。逐个对象各自核，不把一件的尺寸和另一件的能力拼在一起。返回判断和还要满足什么。

        chosen 为假是没有替谁选它：委托提出来的才算触发，没有提出的是没有触发，和触发之后缺依据是两回事。
        委托自己写明走不走的，以委托为准：写明不走就是没有触发，只关这一条。
        alone 为真是只看一套，问它离了别的几套还成不成立。
        """
        rule, taken = rules[path], {name: [chosen] for name in picks(rules[path], inputs)}
        if extra := changes[path].needs if path in changes else ():
            rule = replace(rule, requires={"all": [rule.requires, *({"ref": name, "op": "eq", "value": True} for name in extra)]})
        # 可选的几件能不能一起穿，资料没有按位置写，不凭写在同一处就当成只能选一件。
        objects = {**core, **(mates if mate != OTHER else {})}
        found, terms = [], {}
        for facts_ in (*objects.values(), *([{}] if open_ or not objects else [])):
            said = {**taken, **{name: [*case.said.get(name, ()), *facts_.get(name, ())] for name in {*case.said, *facts_}}, **{name: [1] for name in sets if alone}}
            given = Given(made, said, hope)
            result = judge(rule, given)
            found.append(result)
            terms.setdefault(result, spoken(rule.requires, given))
        for best in ("keep", "carried", "pending", "exclude", "inactive"):
            if best in found:
                break
        if best == "exclude" and len(objects) > 1 and any(sum(value for thing in objects.values() for value in thing.get(leaf["ref"], ()) if isinstance(value, int)) >= leaf["value"]
                                                         for leaf in leaves(rule.requires) if leaf.get("op") == "gte" and "value" in leaf):
            return "pending", "几件各有几处，合起来算不算在同一处，没有依据"
        return best, terms.get(best, "")

    # 切入处和变量自己也有规则的，不成立或还定不了就不拿来用。
    failed |= {name for name in rules if name in items and items[name].kind in ("perspective", "variable", "facet") and tried(name, None, frozenset(), False)[0] in ("exclude", "pending")}
    ways, relations, axes, conflicts, bare, kept_paths, halted = [], [], [], [], {}, {}, {}
    # 委托给了人物事实的，那几条的原文每项任务都带上。没有给的不带，也不补。
    given_ = [name for name in dict.fromkeys(inputs[told].object for told in case.told if inputs[told].source in ("person_fact", "verified_context")) if computes(name) and items[name].kind == "person"]
    # 只交一套就做不成、要几套合起来的手段 → 几套。资格照判，只是排不进只交一套的任务，怎样跨几项任务去做由后面定。
    apart: dict[str, int] = {}
    # 停用、待确认和委托不许的操作不派。声明没有列出的操作，没有人说不准。
    allowed = lambda move: move not in raw or computes(move)
    # 可选不等于要用，所以总有一项是都不用。
    mating = [*mates, OTHER] if mates else []
    fell: dict[str, tuple[str, str]] = {}  # 条目 → 判断和还要满足或还缺的条件
    told = {"keep": "成立", "carried": "可以走，条件随任务送到，成果出来再核", "pending": "待证，先不采用", "exclude": "不成立", "inactive": "没有触发"}
    declined: set[str] = set()
    for name in (name for name, item in items.items() if item.kind == "relation"):
        if name in banned or name not in held and not computes(name):
            halted[name] = f"没有派：{f'委托不许（“{banned[name].quote}”）' if name in banned else '声明没有写它能拿来算'}"
            out.left_out.append(f"关系 {name} {label(name)}：{halted[name]}")
            continue
        # 判整项关系用资料列出的全部手段，这次停用的也算，不因为停了一条就说别的也不行，或反过来把它放行。
        listed = [path for path in items[name].paths if path in rules and path not in off and "compute" in raw[path].uses]
        paths = [path for path in listed if computes(path)]
        results = {path: {mate: tried(path, mate) for mate in mating or [None]} for path in listed}
        # 现在走得通、只看一套就走不通的。
        split = {(path, mate) for path, found in results.items() for mate, (verdict, _) in found.items() if verdict in ("keep", "carried") and tried(path, mate, alone=True)[0] not in ("keep", "carried")}
        apart |= {path: max((leaf["value"] for leaf in leaves(rules[path].requires) if leaf["ref"] in sets and isinstance(leaf.get("value"), int)), default=2) for path, found in results.items()
                  if (ok := {(path, mate) for mate, (verdict, _) in found.items() if verdict in ("keep", "carried")}) and ok <= split}
        inside = dict.fromkeys(items[other].sameAs or other for other in (*(other for path in paths for other in items[path].joint), *items[name].related) if other in items)
        loose = [*(other for other in inside if computes(other) and items[other].kind in ("variable", "facet")), *given_]
        for path in paths:
            found, kinds = results[path], {verdict for verdict, _ in results[path].values()}
            detail = next((text for verdict, text in found.values() if verdict in ("carried", "pending", "exclude") and text), "")
            fell[path] = next(kind for kind in told if kind in kinds), detail
            if kinds == {"inactive"}:
                declined.add(path)
            later = f"；要 {apart[path]} 套以上合起来做，没有排进只交一套的任务" if path in apart else ""
            note(rules[path], fell[path][0], "；".join(SHUNNED if kind == "inactive" else told[kind] for kind in told if kind in kinds) + later, on=[f"{name}={path}"], needs=detail,
                 barred=[[f"{MATE}={mate}"] if mate else [] for mate, (verdict, _) in found.items() if verdict == "exclude"],
                 pending=[[f"{MATE}={mate}"] if mate else [] for mate, (verdict, _) in found.items() if verdict == "pending"])
        works = [path for path, found in results.items() if {"keep", "carried"} & {verdict for verdict, _ in found.values()}]
        alive = [path for path in works if path in paths and path not in apart]
        if name in held:
            # 整项先不派，只凭专业方待确认的那份数据。手段各自判成什么样照写，撤掉就恢复。
            halted[name] = f"没有派：等专业方确认，{changes[name].text}"
            out.left_out.append(f"关系 {name} {label(name)}：{halted[name]}")
            continue
        # 只从声明写明准许的里面用。声明一种也没有写的才用变化，写了却都停用的，不另补一种。
        listed_ = list(dict.fromkeys(move for other in loose for move in items[other].operations if move in MOVES)) or ["opVary"]
        moves = [move for move in listed_ if allowed(move)]
        shared = [move for move in moves if all(move in items[other].operations for path in alive for other in items[path].joint if other in items)] or moves
        if not shared:
            halted[name] = "没有派：这次一种准许的操作也没有"
            out.left_out.append(f"关系 {name} {label(name)}：{halted[name]}")
            continue
        # 现在缺依据、创作者对着实物补得出的，写给他。供给、授权这些他补不了，不写成他能补。
        short = {path: next((text for mate, (verdict, _) in found.items() if verdict == "pending" for later, text in [tried(path, mate, OWN)] if later == "carried"), None) for path, found in results.items()}
        # 只留列得出依据的手段会变成固定选单，所以总留一条没有列出的。
        axis, options = f"{name}.by", []
        for path in paths:
            entry, text = items[path], next((text for verdict, text in results[path].values() if verdict == "carried" and text), "")
            options.append(State(path, "。".join(filter(None, [
                label(path), path in changes and f"本次限定：{changes[path].text}", text and f"要做成须满足：{text}。对象由你选，方案里写明各由什么满足", entry.hold and f"保持：{'、'.join(map(label, entry.hold))}",
                entry.alternatives and f"做不成可改从这几处另找，同样要成立：{'、'.join(label(other) for other in entry.alternatives if other in items)}"])), basis=(Basis(path, quotes[path].quote),)))
            for mate, (verdict, text) in results[path].items():
                if (path, mate) in split:
                    conflicts.append(Conflict((Chosen(axis, path), *([Chosen(MATE, mate)] if mate else [])), f"要几套合起来做，这一项只交一套：{label(path)}"))
                if verdict in ("exclude", "pending", "inactive"):
                    row = (Chosen(axis, path), *([Chosen(MATE, mate)] if mate else []))
                    reason = f"委托写明不走：{label(path)}" if verdict == "inactive" else f"{'待证，先不采用：' if verdict == 'pending' else '事实不满足：'}{label(path)}{f'，{text}' if text else ''}"
                    if path not in alive:
                        row = row[:1]
                    conflicts.append(Conflict(row, reason))
        options.append(State(OTHER, f"{f'不用资料列出的这几种（{'、'.join(map(label, paths))}）' if paths else '资料列出的手段这次都用不了'}，另找一种能改变“{label(name)}”的手段，写明靠什么成立{''.join(f'。{label(path)}现在缺依据，补得出才用：{text}' for path, text in short.items() if text and path in paths)}"))
        # 列出的手段这次一条都用不了的，只剩另找一种，没有可选的，写进任务里就行。
        choose = (axis,) if paths else ()
        axes += [Opened(axis, f"{label(name)}靠什么做到", tuple(options), (name,))] if paths else []
        bare |= {other: None for other in loose}
        kept_paths[name] = alive
        relations.append(Relation(
            name, (*choose, ENTRY, *([MATE] if mating else []), *loose), f"整身的“{label(name)}”实际成了什么样", label(name),
            effects=tuple(Effect(path, label(path)) for path in alive) or (Effect(OTHER, f"用没有列出的手段改变了“{label(name)}”"),)))
        # 操作只是怎样去改，不按操作名称多算机会，所以一项关系只用一种，各项关系轮着用。
        move = shared[len(ways) % len(shared)]
        bound = f"。{label(move)}这次的限定：{changes[move].text}" if move in changes and changes[move].text else ""
        ways.append(Way(name, name, (OperatorUse(
            MOVES[move], f"从指定的切入处出发，在“{label(name)}”上提出一套完整搭配。指定的只是问题和手段，取什么值、用什么搭档都由你定{'' if paths else '。' + options[-1].text}{bound}", "整身",
            varies=(*choose, ENTRY, *([MATE] if mating else [])), fills=tuple(Aim(name, path) for path in alive)),), label(name)))

    # 其余的规则：委托提出来的就照事实判，没有提出来的是没有触发。判的结果只落在用这种做法的那几条上，别的做法不动。
    marks: dict[str, list[str]] = {}
    for rule in (rule for rule in rules.values() if rule.scope in items and rule.id not in lines and rule.scope not in fell and rule.scope not in held and rule.scope not in banned):
        verdict, terms = tried(rule.scope, None, frozenset(), False)
        fell[rule.scope] = verdict, terms
        users = [name for name, item in items.items() if rule.scope in item.paths]
        note(rule, verdict, told[verdict] + (("，成果出来以后再核" if rule.kind == "evidence" else "：这次没有提出要核它") if verdict == "inactive" else ""), **({} if verdict == "inactive" else {"needs": terms, "on": users}))
        if verdict in ("exclude", "pending"):
            for name in users:
                marks.setdefault(name, []).append(f"“{label(rule.scope)}”这种做法{'在本案不成立' if verdict == 'exclude' else '还缺依据，补得出才用'}{f'（要满足：{terms}）' if terms else ''}，别的做法照旧")
    for ask in asks.values():
        for item in ask.states if ask.force == "forbid" and len(ask.states) == 1 else ():
            if item.dimension in items and item.state not in items[item.dimension].paths:
                marks.setdefault(item.dimension, []).append(f"委托不许取“{item.state}”（“{ask.quote}”），别的取法照旧")

    # 三、每个条目这次能不能用，只在这里判一次。切入处、算不算落实和逐条身份都读这个结果，不各自从原始声明再取。
    judged_ = lambda name: ruled.get(rules[name].id) if name in rules else None
    refused = {item.state: ask for ask in asks.values() if ask.force == "forbid" and len(ask.states) == 1 for item in ask.states if item.dimension in items and item.state in items[item.dimension].paths}
    # 委托写明只要其中几种的，同一项里别的几种也不用。
    refused |= {path: ask for ask in asks.values() if ask.force == "must" for name in {item.dimension for item in ask.states} & {*kept_paths}
                if (only := {item.state for item in ask.states if item.dimension == name}) <= {*items[name].paths} for path in items[name].paths if path not in only}
    kept_paths = {name: [path for path in paths if path not in refused] for name, paths in kept_paths.items()}
    ways = [replace(way, operators=tuple(replace(use, fills=tuple(aim for aim in use.fills if aim.effect in kept_paths[way.id])) for use in way.operators)) for way in ways]
    sent, own = {way.id for way in ways}, {}
    for input_ in case.told:
        own.setdefault(inputs[input_].object, []).append(input_)

    def place(name: str) -> tuple[str, str | None, str | None]:
        """身份、为什么、还缺什么。"""
        item, change, verdict, terms = raw.get(name), changes.get(name), *fell.get(name, (None, ""))
        state, why, lacks, opens = "open", None, None, bool(item and item.kind == "opportunity" and item.opens)
        if name in off:
            state, why = "unknown", f"这一条停用：{off[name]}"
        elif name in stopped:
            state, why = "inapplicable", f"本次停用：{change.basis}"
        elif name in held:
            state, why = "unknown", f"等专业方确认：{change.text}"
        elif name in banned or name in refused:
            state, why = "inapplicable", f"{'委托只要指定的那几个' if name in refused and refused[name].force == 'must' else '委托不许'}（“{(banned.get(name) or refused[name]).quote}”）"
        elif name in halted:
            state, why = "unknown", halted[name]
        elif item.sameAs:
            state, why = "fixed", f"与 {item.sameAs} 是同一件事"
        elif name in declined:
            state, why = "inapplicable", SHUNNED
        elif verdict == "exclude" or opens and judged_(name) == "exclude":
            state, why = "inapplicable", f"本案的事实不满足：{terms or label(name)}"
        elif verdict == "pending" or opens and judged_(name) == "pending":
            state, why, lacks = "unknown", "缺依据，先不采用", terms or "委托还没有写明它要的事实"
        elif name in sent and not kept_paths[name]:
            later = {*item.paths} & {*apart}
            state, why = "limited", f"列出的手段{'要几套合起来做，排不进只交一套的任务' if later else '这次都用不上'}，只能另找手段"
        elif name in apart:
            state, why = "limited", f"要 {apart[name]} 套以上合起来才做得成，一项任务只交一套，资格照留，没有排进任务"
        elif name in marks or change:
            state, why = "limited", "；".join([*([change.text] if change and change.text else []), *marks.get(name, ())])
        elif "compute" not in item.uses:
            state, why = "fixed", "作条件、取材或观察依据，不拿来变化"
        elif item.kind == "person" and name not in own:
            lacks = "委托没有给这一条的事实，作约束时先待证，不替人填"
        return state, why, lacks

    # 委托点名的条目自己也是切入处，前提是这次能用。不能用的说明为什么，原话照送：偏好的别的照做，必须的还不知道做不做得成就是缺口，确认做不成才是冲突。
    called: dict[str, str] = {}
    for ask in (ask for ask in asks.values() if ask.force in ("must", "prefer") and ask.need in raw):
        name = raw[ask.need].sameAs or ask.need
        state, why = next((found for each in (ask.need, name) if (found := place(each)[:2])[0] in ("inapplicable", "unknown") or each in apart), ("open", None))
        # 手段自己可用，也要有一项派出去的关系真的排进了它。
        homes = [each for each, item in items.items() if item.kind == "relation" and name in item.paths]
        if state == "open" and homes and not any(name in kept_paths.get(each, ()) for each in homes):
            state, why = "unknown", "；".join(dict.fromkeys(place(each)[1] or "没有排进任务" for each in homes))
        if state == "open":
            called[ask.id] = name
        elif ask.force == "must" and state == "inapplicable":
            out.wrong.append(f"{worded(ask)}委托说必须，“{label(ask.need)}”这次却用不上：{why}。两处只能改一处：改这条要求，或改那一处")
        else:
            out.unresolved.append({"id": ask.id, "kind": "fact", "text": f"{worded(ask)}点名的“{label(ask.need)}”这次没有采用：{why}。{'这条必须仍是缺口，不算已落实' if ask.force == 'must' else '只是偏好，别的照做'}，原话照送", "blocks": []})
    if out.wrong:
        return out
    entries = [name for name in dict.fromkeys((*called.values(), *(items[name].sameAs or name for name in entries if name in items))) if computes(name)]

    # 切入处和可选的搭档。
    axes.insert(0, Opened(ENTRY, "从哪里切入", tuple(State(name, "。".join([f"{label(name)}：先从这里提出问题，再回到整套搭配", *([f"本次限定：{changes[name].text}"] if name in changes and changes[name].text else []), *marks.get(name, ())]), basis=(Basis(name, quotes[name].quote),)) for name in entries),
                          tuple(name for name, item in items.items() if item.kind == "opportunity" and judged_(name) == "keep" and {*item.opens} & {*entries})
                          or tuple(name for name in ("scope", "authority") if name in items)[:1] or tuple(entries[:1])))
    if mating:
        axes.append(Opened(MATE, "用上哪一件可选的", (*(State(item.id, item.text) for item in choices), State(OTHER, "可选的都不用" + ("，自己提出搭档" if open_ else ""))), found="委托给出的可选商品"))
    axes += [Opened(name, label(name), (), (name,), bare=True) for name in bare]
    for thing in commission.things:
        out.things.append({"id": thing.id, "role": thing.role, "text": thing.text, "used": {
            "core": "已定，不拿来变化", "choice": "可选，不等于要用", "reference": "只供参考，不进计算"}[thing.role]})
    shown = {(each.id, state.id) for each in axes for state in each.states}
    for ask in (ask for ask in asks.values() if ask.states and ask.force in ("must", "forbid")):
        rows = [Chosen(by if (by := f"{item.dimension}.by") in {each.id for each in axes} else item.dimension, item.state) for item in ask.states]
        lost = [item for item, row in zip(ask.states, rows) if (row.dimension, row.state) not in shown]
        out.left_out += [f"要求 {ask.id} 说的 {item.dimension}={item.state} 不是这版声明列出的切入处或手段，只按文字送达" for item in lost]
        if ask.force == "forbid" and not lost:
            conflicts.append(Conflict(tuple(rows), f"委托不许（“{ask.quote}”）"))
        for axis in dict.fromkeys(row.dimension for row in rows) if ask.force == "must" and not lost else ():
            # 写了同一处的几个，就是只能从中取。
            conflicts += [Conflict((Chosen(axis, state),), f"委托只要指定的那几个（“{ask.quote}”）") for name, state in sorted(shown) if name == axis and state not in {row.state for row in rows if row.dimension == axis}]
    if not ways:
        out.wrong.append("照这份声明和本案事实，没有一项关系可以派。先补委托类型、核心商品或来源范围")
    # 点名要的那几处，真的排进任务的方向才先排，也才算落实：自己就是这项关系，或是排进去的手段、这些手段要一起动的。没有排进去的和只供参阅的引用不算。
    tied = {way.id: {way.id, *kept_paths[way.id], *(other for path in kept_paths[way.id] for other in items[path].joint)} for way in ways}
    hit = {way for way, found in tied.items() if found & {*called.values()}}
    ways = [replace(way, priority=2 if hit and way.id not in hit else 1, serves=tuple(name for name, need in called.items() if need in tied[way.id]),
                    explore="专业声明列出的关系，委托没有限定") for way in ways]

    # 四、每个条目和每条输入的去向。
    norm = experts.NORMS.get(expert)
    # 关系说的是整身实际成了什么样，要看图。这次没有图的，成果只能记为待证，不改成文字就能确证。
    if commission.images and norm:
        relations = [replace(item, views=(norm.view.id,), observe=f"{item.observe}{STILL}") for item in relations]
    took = {name: "进入构造：切入处" for name in entries} | {name: "随任务送到，取值由创作者定" for name in bare if name not in entries} | {way.id: "进入构造：要改的关系" for way in ways}
    for way in ways:
        for path in (path for path in items[way.id].paths if path in rules and computes(path) and path not in refused):
            took[path] = "进入构造：可选的手段" if path in kept_paths[way.id] else lines[rules[path].id]["result"]
    unsent = {**halted, **{path: f"没有派：{lines[rules[path].id]['result']}" for name in halted for path in items[name].paths if path in rules and computes(path)}}
    took |= unsent
    took |= {name: "打开入口" for name in next(item for item in axes if item.id == ENTRY).basis if name not in took}
    jointly = {name for way in ways for path in kept_paths[way.id] for name in items[path].joint if name in items}
    uses, stands = [], []
    asked_, pinned = {name: [] for name in quotes}, {name: {} for name in quotes}
    for ask in (ask for ask in asks.values() if ask.force == "must"):
        for name in {ask.need, *(item.direction for item in ask.required), *(item.relation for item in ask.wanted)} & {*quotes}:
            asked_[name].append(ask.id)
        for dimension in {item.dimension for item in ask.states} & {*quotes}:
            if len(said := [item.state for item in ask.states if item.dimension == dimension]) == 1:
                pinned[dimension][ask.id] = said[0]
    for item in commission.required:
        if item.direction in asked_:
            asked_[item.direction].append("委托写明的必保任务")
    for name in quotes:
        item, change, verdict, terms = raw.get(name), changes.get(name), *fell.get(name, (None, ""))
        state, why, lacks = place(name)
        shut, off_ = state in ("inapplicable", "unknown"), name in off or name in stopped
        permits = set(item.uses) if item and not off_ and not item.sameAs else set()
        does = tuple(kind for kind, on in (
            ("alone", "compute" in permits and not shut and item.defaultRole == "独立开格"), ("together", "compute" in permits and not shut and (item.defaultRole == "联合开格" or name in jointly)),
            ("free", "free" in permits and state != "inapplicable"), ("limit", item and not shut and item.defaultRole == "筛选与约束" and bool(permits) or "condition" in permits and "compute" not in permits),
            ("observe", "observe" in permits), ("inspire", "inspire" in permits and state != "inapplicable")) if on)
        law = lines.get(rules[name].id) if name in rules else None
        proof = [*([f"law:{law['id']}"] if law and ruled[law["id"]] != "inactive" else []), *(f"fact:{each}" for each in dict.fromkeys(each["id"] for each in (law or {}).get("facts", ())))]
        proof += [*(f"fact:{each}" for each in own.get(name, ()) if f"fact:{each}" not in proof), *([f"adjust:{name}"] if name in {each.item for each in material.adjustments} else [])]
        if item and item.kind == "relation" and name in items:
            # 整项关系能不能用，凭的是它那几条手段各自判成什么样。
            proof += [f"law:{rules[path].id}" for path in item.paths if path in rules and rules[path].id in lines and path in fell]
            proof += [f"{'adjust' if path in stopped or path in held else 'gap'}:{path}" for path in item.paths if path in stopped or path in held or path in off]
        if name in marks:
            proof += [f"law:{rules[path].id}" for path in item.paths if path in fell and fell[path][0] in ("exclude", "pending")]
        if item and item.kind == "mechanism" and any(name in alive_ for alive_ in kept_paths.values()):
            lacks = "资料没有写明它做成之后是哪一类作用，作用待定，等成果出来判"
        proof += [f"ask:{each.id}" for each in asks.values() if each.need == name and each.force in ("must", "forbid") or any(name in (one.dimension, one.state) for one in each.states) and each.force in ("must", "forbid")]
        stands.append(Standing(
            name, state, item and item.kind, tuple(item.uses) if item else (), item and item.defaultRole, item and item.sameAs, does, tuple(dict.fromkeys(asked_[name])), pinned[name] or None, tuple(proof),
            needs=terms if verdict == "carried" and terms else None, lacks=lacks, why=why, **{link: getattr(item, link) for link in ("joint", "paths", "hold", "alternatives", "related")} if item else {}))
        row = {"id": name, "roles": [] if off_ or not item else list(item.uses), "state": state, "purposes": list(does)}
        if name in stopped:
            out.entries.append({**row, "result": "本次停用", "why": change.basis})
            continue
        if name in off:
            uses.append(Use(name, "unclear", why))
            out.entries.append({**row, "result": "停用，别的照旧", "why": off[name]})
            continue
        result = took.get(name) or (why if shut else f"并到 {item.sameAs}" if item.sameAs else "只作条件或观察" if "compute" not in permits else f"有资格，可以{'、'.join(PURPOSES[each] for each in does)}，这次没有单独为它派题")
        # 去向只从身份推出，不另判一遍。开放的再分这次有没有用到。
        went = {"inapplicable": "none", "unknown": "unclear"}.get(state, state) if state != "open" else "open" if name in took and name not in unsent else "idle"
        uses.append(Use(name, went, None if went == "open" else why or result))
        note_ = "几处一起动才成立的手段要用到它" if name in jointly and name in took else why if state != "open" and result != why and state != "fixed" else None
        out.entries.append({**row, "result": result, "why": note_})
    for item in (item for item in changes.values() if item.change == "add"):
        uses.append(Use(item.item, "unclear", "本次增加，没有可执行的声明，不知道能不能拿来算"))
        stands.append(Standing(item.item, "unknown", basis=(f"adjust:{item.item}",), why="本次增加，没有可执行的声明，不知道能不能拿来算"))
    for rule in made.rules:
        if rule.id not in lines:
            note(rule, None if rule.scope in {*stopped, *off, *held, *banned} else "inactive", "本次停用，只是不走这条路，不解除事实和必须" if rule.scope in stopped else "停用，不拿来判" if rule.scope in off else "等专业方确认，先不采用" if rule.scope in held else "委托不许，不走这条路" if rule.scope in banned else "没有触发")
    out.laws = list(lines.values())
    asked = {name for rule in made.rules if ruled[rule.id] != "inactive" for tree in (rule.when, rule.requires) for leaf in leaves(tree) for name in refs(leaf)}
    out.inputs = [
        {**case.told.get(name, {"id": name, "name": item.name, "source": FROM[item.source], "values": []}),
         "state": "有冲突" if any(len({repr(value) for value in where.get(name, ())}) > 1 for where in (case.said, *case.things.values()))
         else "类型或范围不对" if name in case.wrong else "有值" if name in case.told
         else "选到这条路时由程序写" if item.object in rules and name in picks(rules[item.object], inputs)
         else "没有提供，待证" if name in uncounted
         else "成果出来再核" if item.source == "evidence" else "由创作者在方案里定" if item.source in hope else "没有提供，待证"}
        for name, item in inputs.items() if name in asked or name in case.told]
    out.unresolved += [{"id": item["id"], "kind": "fact", "text": f"{item['name']}：{item['state']}，出处 {'；'.join(str(each['value']) + '（' + each['from'] + '）' for each in item['values'])}", "blocks": []} for item in out.inputs if item["state"] in ("有冲突", "类型或范围不对")]
    ruled = [item for item in conflicts if item.states]
    out.table = Table(
        entries=tuple(uses), variables=tuple(axes), relations=tuple(relations), directions=tuple(ways),
        delivery=(DeliveryDirection("whole", "L2", tuple(item.id for item in relations), label="整套搭配"),) if relations else (),
        requirements=fated(requirements, asks, fates, out), conflicts=tuple({item.states: item for item in ruled}.values()), views=(norm.view,) if commission.images and norm else (),
        standings=tuple(stands), lifted=tuple(name for name, (free, _) in judged.items() if free))
    return out


def outfit(inputs: list[dict]) -> bool:
    """这次是不是开放的单品搭配：核心商品恰好一件，搭档来源开放。inputs 是逐条输入的来历，读不准的不算。"""
    given = {item["id"]: [each["value"] for each in item["values"]] for item in inputs if item["state"] == "有值"}
    return [str(value) for value in given.get("anchorCount", ())] == ["1"] and given.get("memberPolicy") == ["open"]


def ref(made: Pcm) -> str:
    return digest(made)
