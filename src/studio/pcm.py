"""PCM 交换声明（pcm-declarations/1-draft）：严格读取、逐案求值，拼成使用表，不调用模型。

这种声明不给变量列取值，正文里的列举都是可扩展的示意。所以不编取值：从哪里切入、靠什么手段做到，才是拿来组合的两条轴，
取值是专业条目本身。变量留给创作者定，原文随任务送到。求值照声明自己的规则：全部要成立、任一成立、缺证待核，只管用到它的那条路。

一条输入有六种情形，各是各的：有值、没有提供、有冲突、写错了类型、由创作者定、要等成果出来。后五种都不当成真，也不当成假。
对象还由创作者挑的，路照走，必要条件随任务送到，成果出来再核。只有事实说不成立的才排除。
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Literal

from contracts.codec import added, digest, text_digest
from contracts.search import (
    Aim, Basis, Chosen, Commission, Conflict, DeliveryDirection, Effect, Material, OperatorUse, Relation, Requirement, State,
)
from studio import experts
from studio.declared import Worked, fated, worded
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
class Pcm:
    schema: Literal["pcm-declarations/1-draft"]
    version: str
    material: str
    items: tuple[Entry, ...]
    inputs: tuple[Input, ...]
    rules: tuple[Rule, ...]

    def inventory(self) -> None:
        """这种声明只带原文的摘要，条目清单要另给。"""

    @property
    def standing(self) -> dict:
        """这份声明凭什么拿来用。候选稿没有正式采用，不替谁写确认。"""
        return {"by": f"声明自带的版本 {self.version}", "basis": "候选稿，用户授权联调，没有正式采用", "stand_in": False, "draft": True}


def _repeated(names, what: str) -> list[str]:
    return [f"{what} {name} 写了不止一次" for name, count in Counter(names).items() if count > 1]


def leaves(tree) -> list[dict]:
    """条件树里的各个单项。"""
    if not isinstance(tree, dict):
        return []
    return [leaf for key in ("all", "any") for branch in (tree[key] if isinstance(tree.get(key), list) else ()) for leaf in leaves(branch)] if {"all", "any"} & set(tree) else [tree]


def undecided(tree, given) -> list[dict]:
    """还定不了的条件里，仍能改变结果的那几条叶子。已经成立、或已经排除的分支不再问。几条合起来才定得了的，逐条都在。"""
    if holds(tree, given) is not None:
        return []
    branch = next((tree[key] for key in ("all", "any") if key in tree), None)
    return [tree] if branch is None else [leaf for item in branch for leaf in undecided(item, given)]


def refs(leaf: dict) -> list[str]:
    return [leaf[name] for name in ("ref", "valueRef", "upperRef", "minRef", "maxRef") if name in leaf]


def _tree(tree, inputs: dict[str, Input], where: str) -> list[str]:
    """条件写得对不对。认不出的写法整份拒收，不悄悄略过。"""
    if isinstance(tree, dict) and len(tree) == 1 and ({"all", "any"} & set(tree)):
        branches = next(iter(tree.values()))
        if not isinstance(branches, (list, tuple)) or not branches:
            return [f"{where} 的 all 或 any 里没有条件"]
        return [line for branch in branches for line in _tree(branch, inputs, where)]
    shape = {"eq": {"value"}, "neq": {"value"}, "gte": {"value"}, "in": {"value"}, "withinClosed": {"upperRef", "minRef", "maxRef"}}
    if not isinstance(tree, dict) or tree.get("op") not in OPS or not isinstance(tree.get("ref"), str):
        return [f"{where} 有本版不支持的条件写法：{tree}"]
    need, rest = shape[tree["op"]], set(tree) - {"ref", "op"}
    if rest != need and not (tree["op"] in ("eq", "neq", "gte") and rest == {"valueRef"}):
        return [f"{where} 有本版不支持的条件写法：{tree}"]
    wrong = [f"{where} 引用的输入 {name} 没有声明" for name in refs(tree) if name not in inputs]
    if not wrong and "value" in tree:
        for value in tree["value"] if tree["op"] == "in" and isinstance(tree["value"], (list, tuple)) else [tree["value"]]:
            if typed(inputs[tree["ref"]], value, None) is None:
                wrong.append(f"{where} 拿 {tree['ref']} 和 {value!r} 比，类型或取值对不上")
    if not wrong and tree["op"] == "gte" and inputs[tree["ref"]].type not in ("integer", "number"):
        wrong.append(f"{where} 拿 {tree['ref']} 比大小，它不是数")
    if not wrong and len({(inputs[name].type, inputs[name].unit) for name in refs(tree)}) > 1:
        wrong.append(f"{where} 比较的几项 {'、'.join(refs(tree))} 类型或单位不同")
    return wrong


def misfit(made: Pcm, inventory: Inventory) -> list[str]:
    """声明和这一版资料对不对得上：原文逐条同摘要，名称没有换，引用都在，没有认不出的写法。"""
    quotes, items, inputs = {item.id: item for item in inventory.entries}, {item.id: item for item in made.items}, {item.id: item for item in made.inputs}
    wrong = [
        *_repeated((item.id for item in made.items), "声明里条目"), *_repeated((item.id for item in made.inputs), "声明里输入"), *_repeated((item.id for item in made.rules), "声明里规则"),
        *(f"声明里 {name} 既是条目又是输入" for name in sorted(set(items) & set(inputs))),
        *(f"资料里的条目 {name} 没有声明" for name in quotes if name not in items), *(f"声明写了条目 {name}，资料里没有" for name in items if name not in quotes)]
    if not any(made.version in item.quote for item in inventory.entries):
        wrong.append(f"声明写的是 {made.version} 版，资料原文里没有这个版本号，不是同一版")
    for name in (name for name in items if name in quotes):
        entry, found = items[name], quotes[name]
        if text_digest(found.quote) != entry.quoteSha256:
            wrong.append(f"条目 {name} 的原文和声明时的不是同一段")
        if found.name and not found.quote.startswith(f"{name} · {found.name}"):
            wrong.append(f"条目 {name} 的名称“{found.name}”和原文开头对不上")
        for group in ("paths", "related", "policy", "check", "operations", "joint", "alternatives", "hold", "observe", "opens"):
            wrong += [f"条目 {name} 的 {group} 引用了 {other}，声明里没有" for other in getattr(entry, group) if other not in items]
        if entry.sameAs and (entry.sameAs not in items or items[entry.sameAs].sameAs):
            wrong.append(f"条目 {name} 写与 {entry.sameAs} 是同一件事，它不在声明里，或自己又归到别的条目")
        wrong += [f"条目 {name} 的定义域引用了 {other}，声明里没有" for other in (entry.domain and (entry.domain.reference, entry.domain.boundary)) or () if other and other not in items]
    for item in made.inputs:
        if item.object not in items:
            wrong.append(f"输入 {item.id} 指着的条目 {item.object} 声明里没有")
        wrong += [f"输入 {item.id} 要一起有的 {name} 没有声明" for name in item.requiresRefs if name not in inputs]
        if (item.type == "enum") != bool(item.values):
            wrong.append(f"输入 {item.id} 的取值表和类型对不上")
    for rule in made.rules:
        wrong += [f"规则 {rule.id} 引用的条目 {name} 声明里没有" for name in (rule.scope, *rule.basis) if name not in items]
        wrong += [*_tree(rule.when, inputs, f"规则 {rule.id} 的 when"), *_tree(rule.requires, inputs, f"规则 {rule.id} 的 requires")]
    return list(dict.fromkeys(wrong))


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
    """程序自己就知道的几条，和各条的出处：几件核心商品、这位专家做哪一类委托、搭档来源、展示规范、交付数怎样算、一格交几套。声明没有这条输入的不写。
    given 是委托自己写明的件数。"""
    found, inputs = {}, {item.id: item for item in made.inputs}
    core = [item for item in commission.things if item.role == "core"]
    # 几张图可能是同一件的几面，一张图也可能照了几件，张数不是件数。没有写明的，件数未知，见 uncounted。
    anchors = given or len(core)
    if anchors:
        found["anchorCount"] = anchors, "委托里的核心商品" if core else "委托写明的件数"
        kind = f"{'单品' if anchors == 1 else '货盘'}{'搭配' if '搭配' in expert else '买手' if '买手' in expert else ''}"
        if code := next((code for code, label in ((inputs["briefKind"].values if "briefKind" in inputs else None) or {}).items() if label == kind), None):
            found["briefKind"] = code, f"{anchors} 件核心商品，交给{expert}"
    if "memberPolicy" in inputs and "open" in (inputs["memberPolicy"].values or {}):
        # 没有提搭档就是没有限定，与写明不限一样开放。写明只用清单里的才收紧。
        found["memberPolicy"] = "open", UNLIMITED
    if norm := experts.NORMS.get(expert):
        found["whiteOnly"] = any("纯白" in line for line in norm.text), "展示规范"
        found["propBan"] = any("禁止" in line and "道具" in line for line in norm.text), "展示规范"
    if commission.goal and commission.goal.rule != "most":
        found["amountMode"] = {"about": "target", "exact": "exact", "least": "minimum"}[commission.goal.rule], "委托要的套数"
        found["requiredOutputs"] = commission.goal.count, "委托要的套数"
    found |= {item.id: (1, "一格只交一套完整搭配") for item in made.inputs if item.source == "proposed_path" and item.unit == "套"}
    found["comparePersons"] = False, "一格只做一位穿着者，没有对照两份人物记录"
    return {name: value for name, value in found.items() if name in inputs}


@dataclass
class _Case:
    """本案的事实。said 是整案的，things 是各件东西自己的，told 是每条输入的来历，给人查。"""

    said: dict[str, list] = field(default_factory=dict)
    things: dict[str, dict[str, list]] = field(default_factory=dict)
    told: dict[str, dict] = field(default_factory=dict)
    wrong: list[str] = field(default_factory=list)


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
            case.wrong.append(f"{name}（{inputs[name].name}）写的是“{value}”，类型或范围不对，按没有核实算")
    counted = Given(made, case.said).get("anchorCount") if "anchorCount" in inputs else None
    for name, (value, source) in _ours(made, commission, expert, counted).items():
        # 委托自己写明的以委托为准。
        if name not in case.said:
            put(case.said, name, value, source, value)
    return case


def work(made: Pcm, commission: Commission, requirements: tuple[Requirement, ...], inventory: Inventory, material: Material, expert: str = "", fates: dict[str, Fate] | None = None, facts: dict | None = None) -> Worked:
    """逐案求值。fates 和 facts 是局部求助采纳的：没有写成字段的要求去哪里，委托里说到、没有写成字段的事实（编号 → 值和原句）。"""
    out, quotes = Worked(), {item.id: item for item in inventory.entries}
    changes = {item.item: item for item in material.adjustments}
    stopped = {name for name, item in changes.items() if item.change == "stop"}
    items = {item.id: item for item in made.items if item.id not in stopped}
    rules = {rule.scope: rule for rule in made.rules}
    case, inputs = _bound(made, commission, expert, facts), {item.id: item for item in made.inputs}
    label = lambda name: quotes[name].name or name
    computes = lambda name: name in items and "compute" in items[name].uses
    open_ = Given(made, case.said).get("memberPolicy") == "open" if "memberPolicy" in inputs else False
    hope = frozenset(OWN - ({"person_fact"} if any(inputs[name].source == "person_fact" for name in case.said) else set()) if open_ else {"proposed_path"})
    asks, choices = {item.id: item for item in commission.asks or ()}, [item for item in commission.things if item.role == "choice"]
    lines: dict[str, dict] = {}
    for item in changes.values():
        out.wrong += [f"对 {item.item} 的限定要 {name} 成立，声明里没有这条是真假值的输入" for name in item.needs if name not in inputs or inputs[name].type != "boolean"]
        if item.needs and item.item not in rules:
            out.wrong.append(f"{item.item} 没有可以加条件的规则，限定只能写成文字")
        if item.change == "add":
            out.unresolved.append({"id": item.item, "kind": "fact", "text": f"本次增加的“{item.text}”没有可执行的声明，只记下，不进计算", "blocks": []})
    if out.wrong:
        return out

    def note(rule: Rule, result: str, **more) -> None:
        lines[rule.id] = {"id": rule.id, "entry": rule.scope, "force": "must", "why": label(rule.scope), "result": result, **more}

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
    for item in (item for item in items.values() if item.kind == "opportunity" and item.id in rules):
        rule = rules[item.id]
        found = judge(rule, Given(made, case.said))
        # 要先有人提出来核的，没有人提出就是没有触发，与触发之后缺依据是两回事，不拿它去问。
        unasked = {name: [False] for leaf in leaves(rule.when) for name in refs(leaf) if inputs[name].source == "proposed_path" and inputs[name].type == "boolean" and not case.said.get(name)}
        if found == "pending" and unasked and holds(rule.when, Given(made, {**case.said, **unasked})) is False:
            note(rule, "没有触发：这次没有提出要核它")
            continue
        note(rule, {"keep": "成立，打开它列出的入口", "exclude": "不成立，不打开", "pending": "待证，先不打开", "inactive": "没有触发"}[found])
        if found == "keep":
            entries += item.opens
        if found == "pending":
            for name in dict.fromkeys(name for leaf in undecided({"all": [rule.when, rule.requires]}, Given(made, case.said)) for name in refs(leaf)):
                if not case.said.get(name) and inputs[name].source != "proposed_path" and name not in uncounted:
                    doubt(name, f"{label(item.id)}先不打开", [f"law:{rule.id}"])
    # 按开放算，是因为没有写成字段。硬要求只写成一句话的，里面可能就有限定，请人凭原句读一次。
    if UNLIMITED in str(case.told.get("memberPolicy")) and any(
            item.force in ("must", "forbid", None) and not item.distinct and not ((ask := asks.get(item.id)) and (ask.states or ask.need or ask.required or ask.wanted)) for item in requirements):
        doubt("memberPolicy", "先按开放", [])
    needed = dict.fromkeys(ask.need for ask in asks.values() if ask.need in items and ask.force in ("must", "prefer"))
    for ask in asks.values():
        if ask.need and ask.need not in items:
            out.unresolved.append({"id": ask.id, "kind": "fact", "text": f"{worded(ask)}说的事 {ask.need} 不在专业声明里，只按文字送达", "blocks": []})
    # 委托说到的专业条目自己也是入口，连同以它为依据的机会列出的那几处。
    called = [*needed, *(name for item in items.values() if item.kind == "opportunity" and item.id in rules and {*rules[item.id].basis} & {*needed} for name in item.opens)]
    entries = [items[name].sameAs or name for name in (*called, *(entries or [name for name, item in items.items() if item.kind == "perspective"])) if name in items]
    entries = [name for name in dict.fromkeys(entries) if computes(name)]

    # 二、关系。入口直接指到的，或它列出的手段要一起动的几处都够得着的。候选身份的条目不能反过来挡住别的。
    near = {*entries, *(other for name in entries for other in items[name].related if other in items)}
    direct = {name for name in near if items[name].kind == "relation"}

    def reached(name: str) -> bool:
        ways = [{other for other in items[path].joint if other in items and items[other].status != "candidate"} for path in items[name].paths if path in items]
        return name in direct or any(way and way <= near for way in ways)
    core = {item.id: case.things.get(item.id, {}) for item in commission.things if item.role == "core"}
    mates = {item.id: case.things.get(item.id, {}) for item in choices}
    slots = {item.id: {*item.slots} for item in choices}

    def tried(path: str, mate: str | None, hope=hope) -> tuple[Verdict, str]:
        """选了这条手段，成不成立。逐个对象各自核，不把一件的尺寸和另一件的能力拼在一起。返回判断和还要满足什么。"""
        rule, taken = rules[path], {name: [True] for leaf in leaves(rules[path].when) for name in refs(leaf) if inputs[name].source == "proposed_path" and inputs[name].type == "boolean"}
        if extra := changes[path].needs if path in changes else ():
            rule = replace(rule, requires={"all": [rule.requires, *({"ref": name, "op": "eq", "value": True} for name in extra)]})
        objects = {**core, **{name: value for name, value in mates.items() if mate != OTHER and (mate in (None, name) or not slots[name] & slots.get(mate, set()))}}
        if mate not in (None, OTHER):
            objects[mate] = mates[mate]
        found, terms = [], {}
        for facts_ in (*objects.values(), *([{}] if open_ or not objects else [])):
            said = {name: [*taken.get(name, ()), *case.said.get(name, ()), *facts_.get(name, ())] for name in {*taken, *case.said, *facts_}}
            given = Given(made, said, hope)
            result = judge(rule, given)
            found.append(result)
            terms.setdefault(result, spoken(rule.requires, given))
        for best in ("keep", "carried", "pending", "exclude", "inactive"):
            if best in found:
                break
        if best == "exclude" and len(objects) > 1 and any(sum(value for thing in objects.values() for value in thing.get(leaf["ref"], ()) if isinstance(value, int)) >= leaf["value"]
                                                         for leaf in leaves(rule.requires) if leaf["op"] == "gte" and "value" in leaf):
            return "pending", "几件各有几处，合起来算不算在同一处，没有依据"
        return best, terms.get(best, "")
    ways, relations, axes, conflicts, bare, kept_paths, halted = [], [], [], [], {}, {}, {}
    # 委托给了人物事实的，那几条的原文每项任务都带上。没有给的不带，也不补。
    given_ = [name for name in dict.fromkeys(inputs[told].object for told in case.told if inputs[told].source in ("person_fact", "verified_context")) if computes(name) and items[name].kind == "person"]
    # 可选不等于要用，所以总有一项是都不用。
    mating = [*mates, OTHER] if mates else []
    for name in (name for name, item in items.items() if item.kind == "relation" and computes(name)):
        if not reached(name):
            continue
        paths = [path for path in items[name].paths if computes(path) and path in rules]
        results = {path: {mate: tried(path, mate) for mate in mating or [None]} for path in paths}
        for path, found in results.items():
            kinds = {verdict for verdict, _ in found.values()}
            detail = next((text for verdict, text in found.values() if verdict in ("carried", "pending", "exclude") and text), "")
            told = {"keep": "成立", "carried": "可以走，条件随任务送到，成果出来再核", "pending": "待证，先不采用", "exclude": "不成立", "inactive": "没有触发"}
            note(rules[path], "；".join(told[kind] for kind in told if kind in kinds), on=[f"{name}={path}"], needs=detail,
                 barred=[[f"{MATE}={mate}"] if mate else [] for mate, (verdict, _) in found.items() if verdict == "exclude"],
                 pending=[[f"{MATE}={mate}"] if mate else [] for mate, (verdict, _) in found.items() if verdict == "pending"])
        alive = [path for path, found in results.items() if {"keep", "carried"} & {verdict for verdict, _ in found.values()}]
        many = [path for path in paths if any(inputs[ref].unit == "套" and holds(leaf, Given(made, case.said)) is False for leaf in leaves(rules[path].requires) for ref in refs(leaf))]
        if not alive and (not paths or len(many) == len(paths)):
            halted[name] = "没有派：要几套之间才成立，一格只交一套"
            out.left_out.append(f"关系 {name} {label(name)}：要几套之间才成立，一格只交一套，放到几份之间比")
            continue
        # 缺的是商品或人物事实，创作者对着实物补得出依据，这一项照派。缺的是供给、授权这些，他补不了。
        short = {path: next((text for mate, (verdict, _) in found.items() if verdict == "pending" for later, text in [tried(path, mate, OWN)] if later == "carried"), None) for path, found in results.items()}
        if not alive and not any(short.values()) and any("pending" in {verdict for verdict, _ in found.values()} for found in results.values()):
            halted[name] = "没有派：列出的手段都缺依据，创作者补不了"
            out.left_out.append(f"关系 {name} {label(name)}：列出的手段都缺依据，先不派")
            continue
        # 只留列得出依据的手段会变成固定选单，所以总留一条没有列出的。
        axis, options = f"{name}.by", []
        for path in paths:
            entry, text = items[path], next((text for verdict, text in results[path].values() if verdict == "carried" and text), "")
            options.append(State(path, "。".join(filter(None, [
                label(path), path in changes and f"本次限定：{changes[path].text}", text and f"要做成须满足：{text}。对象由你选，方案里写明各由什么满足", entry.hold and f"保持：{'、'.join(map(label, entry.hold))}",
                entry.alternatives and f"做不成可改从这几处另找，同样要成立：{'、'.join(label(other) for other in entry.alternatives if other in items)}"])), basis=(Basis(path, quotes[path].quote),)))
            for mate, (verdict, text) in results[path].items():
                if verdict in ("exclude", "pending", "inactive"):
                    row = (Chosen(axis, path), *([Chosen(MATE, mate)] if mate else []))
                    reason = f"{'待证，先不采用：' if verdict != 'exclude' else '事实不满足：'}{label(path)}{f'，{text}' if text else ''}"
                    if path not in alive:
                        row = row[:1]
                    conflicts.append(Conflict(row, reason))
        options.append(State(OTHER, f"不用资料列出的这几种（{'、'.join(map(label, paths))}），另找一种能改变“{label(name)}”的手段，写明靠什么成立{''.join(f'。{label(path)}现在缺依据，补得出才用：{text}' for path, text in short.items() if text)}"))
        axes.append(Opened(axis, f"{label(name)}靠什么做到", tuple(options), (name,)))
        inside = dict.fromkeys(items[other].sameAs or other for other in (*(other for path in paths for other in items[path].joint), *items[name].related) if other in items)
        loose = [*(other for other in inside if computes(other) and items[other].kind in ("variable", "facet")), *given_]
        bare |= {other: None for other in loose}
        kept_paths[name] = alive
        moves = list(dict.fromkeys(move for other in loose for move in items[other].operations if move in MOVES))
        shared = [move for move in moves if all(move in items[other].operations for path in alive for other in items[path].joint if other in items)] or moves or ["opVary"]
        relations.append(Relation(
            name, (axis, ENTRY, *([MATE] if mating else []), *loose), f"整身的“{label(name)}”实际成了什么样", label(name),
            effects=tuple(Effect(path, label(path)) for path in alive) or (Effect(OTHER, f"用没有列出的手段改变了“{label(name)}”"),)))
        # 操作只是怎样去改，不按操作名称多算机会，所以一项关系只用一种，各项关系轮着用。
        ways.append(Way(name, name, (OperatorUse(
            MOVES[shared[len(ways) % len(shared)]], f"从指定的切入处出发，在“{label(name)}”上提出一套完整搭配。指定的只是问题和手段，取什么值、用什么搭档都由你定", "整身",
            varies=(axis, ENTRY, *([MATE] if mating else [])), fills=tuple(Aim(name, path) for path in alive)),), label(name)))

    # 三、切入处和可选的搭档。
    axes.insert(0, Opened(ENTRY, "从哪里切入", tuple(State(name, f"{label(name)}：先从这里提出问题，再回到整套搭配", basis=(Basis(name, quotes[name].quote),)) for name in entries),
                          tuple(name for name, item in items.items() if item.kind == "opportunity" and entries and name in rules and {*item.opens} & {*entries} and "成立，" in lines.get(rules[name].id, {}).get("result", ""))
                          or tuple(name for name in ("scope", "authority") if name in items)[:1] or tuple(entries[:1])))
    if mating:
        axes.append(Opened(MATE, "用上哪一件可选的", (*(State(item.id, item.text) for item in choices), State(OTHER, "可选的都不用" + ("，自己提出搭档" if open_ else ""))), found="委托给出的可选商品"))
    axes += [Opened(name, label(name), (), (name,), bare=True) for name in bare]
    for thing in commission.things:
        out.things.append({"id": thing.id, "role": thing.role, "text": thing.text, "used": {
            "core": "已定，不拿来变化", "choice": "可选，不等于要用", "reference": "只供参考，不进计算"}[thing.role]})
    for ask in asks.values():
        for item in ask.states:
            axis = f"{item.dimension}.by" if any(each.id == f"{item.dimension}.by" for each in axes) else item.dimension
            found = next((each for each in axes if each.id == axis), None)
            if ask.force == "forbid" and len(ask.states) == 1 and found and item.state in {each.id for each in found.states}:
                conflicts.append(Conflict((Chosen(axis, item.state),), f"委托不许（“{ask.quote}”）"))
            elif ask.force in ("must", "forbid"):
                out.left_out.append(f"要求 {ask.id} 说的 {item.dimension}={item.state} 不是这版声明列出的切入处或手段，只按文字送达")
    if not ways:
        out.wrong.append("照这份声明和本案事实，没有一项关系可以派。先补委托类型、核心商品或来源范围")
    # 点名要的那几处，牵涉它们的方向先排。
    touched = {*called, *(other for name in called if name in items for other in items[name].related)}
    ways = [replace(way, priority=1 if not called or way.id in touched else 2, serves=tuple(ask.id for ask in asks.values() if ask.need in needed and way.id in {*items[ask.need].related, *touched}),
                    explore="专业声明列出的关系，委托没有限定") for way in ways]

    # 四、每个条目和每条输入的去向。
    norm = experts.NORMS.get(expert)
    # 关系说的是整身实际成了什么样，要看图。这次没有图的，成果只能记为待证，不改成文字就能确证。
    if commission.images and norm:
        relations = [replace(item, views=(norm.view.id,)) for item in relations]
    took = {name: "进入构造：切入处" for name in entries} | {name: "随任务送到，取值由创作者定" for name in bare if name not in entries} | {way.id: "进入构造：要改的关系" for way in ways}
    for way in ways:
        for path in (path for path in items[way.id].paths if path in rules and computes(path)):
            took[path] = "进入构造：可选的手段" if path in kept_paths[way.id] else lines[rules[path].id]["result"]
    for name, why in halted.items():
        took |= {name: why} | {path: f"没有派：{lines[rules[path].id]['result']}" for path in items[name].paths if path in rules and computes(path)}
    took |= {name: "打开入口" for name in next(item for item in axes if item.id == ENTRY).basis if name not in took}
    jointly = {name for way in ways for path in kept_paths[way.id] for name in items[path].joint if name in items}
    uses = []
    for name, found in quotes.items():
        if name in stopped:
            out.entries.append({"id": name, "roles": [], "result": "本次停用", "why": changes[name].basis})
            continue
        item, limit = items[name], changes.get(name)
        if name in took:
            use = Use(name, "limited", limit.text if limit else took[name]) if limit or took[name][:2] in ("不成", "待证", "没有") else Use(name, "open")
            result, why = took[name], "几处一起动才成立的手段要用到它" if name in jointly else None
        elif item.sameAs:
            use, result, why = Use(name, "fixed", f"与 {item.sameAs} 是同一件事"), f"并到 {item.sameAs}", None
        elif "compute" in item.uses:
            result, why = "有资格，这次没有入口或关系用到", None
            use = Use(name, "idle", result)
        else:
            use, result, why = Use(name, "fixed", "作条件、取材或观察依据，不拿来变化"), "只作条件或观察", None
        uses.append(use)
        out.entries.append({"id": name, "roles": list(item.uses), "result": result, "why": why})
    uses += [Use(item.item, "unclear", "本次增加，没有可执行的声明，不知道能不能拿来算") for item in changes.values() if item.change == "add"]
    for rule in made.rules:
        if rule.id not in lines:
            held = rule.scope in stopped
            note(rule, "本次停用，只是不走这条路，不解除事实和必须" if held else "成果出来以后核" if rule.kind == "evidence" else "没有触发：这次没有哪条路用到它" if rule.scope in items and items[rule.scope].kind == "mechanism" else "没有触发")
    out.laws = list(lines.values())
    asked = {name for rule in made.rules if "没有触发" not in lines[rule.id]["result"] for tree in (rule.when, rule.requires) for leaf in leaves(tree) for name in refs(leaf)}
    out.inputs = [
        {**case.told.get(name, {"id": name, "name": item.name, "source": FROM[item.source], "values": []}),
         "state": "有冲突" if any(len({repr(value) for value in where.get(name, ())}) > 1 for where in (case.said, *case.things.values()))
         else "类型或范围不对" if any(line.startswith(f"{name}（") for line in case.wrong) else "有值" if name in case.told
         else "选到这条路时由程序写" if item.source == "proposed_path" and item.type == "boolean" and item.object in rules and name.startswith("try")
         else "成果出来再核" if item.source == "evidence" else "由创作者在方案里定" if item.source in hope else "没有提供，待证"}
        for name, item in inputs.items() if name in asked or name in case.told]
    out.unresolved += [{"id": item["id"], "kind": "fact", "text": f"{item['name']}：{item['state']}，出处 {'；'.join(str(each['value']) + '（' + each['from'] + '）' for each in item['values'])}", "blocks": []} for item in out.inputs if item["state"] in ("有冲突", "类型或范围不对")]
    ruled = [item for item in conflicts if item.states]
    out.table = Table(
        entries=tuple(uses), variables=tuple(axes), relations=tuple(relations), directions=tuple(ways),
        delivery=(DeliveryDirection("whole", "L2", tuple(item.id for item in relations), label="整套搭配"),) if relations else (),
        requirements=fated(requirements, asks, fates, out), conflicts=tuple({item.states: item for item in ruled}.values()), views=(norm.view,) if commission.images and norm else ())
    return out


def outfit(inputs: list[dict]) -> bool:
    """这次是不是开放的单品搭配：核心商品恰好一件，搭档来源开放。inputs 是逐条输入的来历，读不准的不算。"""
    given = {item["id"]: [each["value"] for each in item["values"]] for item in inputs if item["state"] == "有值"}
    return [str(value) for value in given.get("anchorCount", ())] == ["1"] and given.get("memberPolicy") == ["open"]


def ref(made: Pcm) -> str:
    return digest(made)
