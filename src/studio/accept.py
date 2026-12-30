"""委托接收：把用户的原话、写成字段的内容和各份原件的版本，整理成一份件件有依据的生效输入，交给专业适配。

只记委托说了什么、没说什么、哪里还说不清。不判专业上适不适用，不定探索方向，也不替用户补条件。
要求已经写成字段的，一次模型也不用。只有文字的，由两次互不相见的列举读出来，两次一样才采用，见 adapt。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from contracts.codec import digest, dump
from contracts.execution import Grant
from contracts.search import Commission, Goal, Material, Requirement
from studio import table
from studio.table import Asked, Said

CLAUSE = re.compile(r"[，。；！？,;!?\n]+")
FORCES = {"must": "必须", "forbid": "不许", "prefer": "偏好", "reference": "只作参考", "open": "留给创作者定", "differ": "说的是几份之间怎样才算不同"}
# 委托里可以写成字段的数目和约定。没有写的不补，由后面推算或照未说明处理。
NUMBERS = ("goal", "distinct", "separate", "opportunities", "opportunity_limit", "max_outputs", "max_candidates", "discovery")


@dataclass(frozen=True)
class Origin:
    """一项数目或约定是谁给的。user 用户写成字段，words 两次都从原话读出，none 委托没有说。"""

    field: str
    by: Literal["user", "words", "none"]
    quote: str | None = None


@dataclass(frozen=True)
class Point:
    """还没有澄清的一处。loose 是没有归入任何要求的原话，可能是背景，也可能是漏了。"""

    kind: Literal["once", "force", "count", "separate", "clash", "loose", "version"]
    text: str
    quote: str | None = None


@dataclass(frozen=True)
class Changed:
    """与上一版委托相比变了的一处。"""

    what: str
    kind: Literal["added", "removed", "changed"]
    was: str | None = None
    now: str | None = None


@dataclass(frozen=True)
class Intake:
    """委托接收的输出，专业适配只从这里读要求、数目和分交。

    commission 是原委托，一字不改。structured 为真时要求都来自用户写的字段，没有经过语义识别，不能拿来证明读得懂原话。
    separate 只记从原话读出来的，用户写成字段的在 commission 里。limits 是授权给的资源上限，不是要用掉的数。
    parent 是上一版委托的摘要，changes 是逐处的差别。
    """

    schema: Literal["intake/1"]
    run: str
    commission_ref: str
    commission: Commission
    material: Material
    structured: bool
    requirements: tuple[Requirement, ...]
    distinct: int | None
    goal: Goal | None
    separate: Said | None
    origins: tuple[Origin, ...]
    points: tuple[Point, ...]
    limits: dict[str, int]
    parent: str | None = None
    changes: tuple[Changed, ...] = ()

    @property
    def count(self) -> table.Count:
        return table.Count(self.distinct, self.goal)

    @property
    def notices(self) -> list[str]:
        return [item.text for item in self.points]


def misfit(commission: Commission) -> list[str]:
    """用户写成字段的内容自己对不对得上：编号有没有重，引的是不是原话，数目是不是原话里的那个。"""
    asks, goal = commission.asks or (), commission.goal
    wrong = [f"{what} {name} 写了不止一次，分不清以哪一条为准" for what, names in (
        ("要求", (item.id for item in asks)),
        ("东西", (item.id for item in commission.things)), ("图片", (item.source for item in commission.images)))
        for name, count in Counter(names).items() if count > 1]
    wrong += table.misquoted(commission, asks)
    if goal and goal.quote:
        wrong += table.misquoted(commission, (Asked(goal.quote, goal.quote),)) or (
            [f"委托写明要 {goal.count} 套，引的原话“{goal.quote}”里却不是这个数"] if goal.count not in table.numbers(goal.quote) else [])
    return wrong


def accepted(
    run: str, commission: Commission, material: Material, grant: Grant, first: tuple[tuple[Asked, ...], Said | None] | None = None,
    second: tuple[tuple[Asked, ...], Said | None] | None = None, before: dict | None = None,
) -> Intake:
    """first 和 second 是两次列举各自读到的（要求，分交）。要求写成了字段的两样都不给。before 是上一版的委托接收。"""
    if first is None:
        (one, said), (two, again) = ((), None), ((), None)
        requirements = tuple(Requirement(item.id, item.quote, item.text, force=item.force) for item in commission.asks or ())
    else:
        (one, said), (two, again) = first, second
        requirements = table.merged(commission, one, two)
    listed = (*one, *two)
    # 两次读到的一样才算委托说了。只有一次读到、或读法相反的，请用户说清楚。
    agreed = said if said and again and said.apart == again.apart else None
    count, vague = table.counted(commission, requirements, listed)
    points = [Point("once", f"要求 {item.id}“{item.text}”只有一次列举列出它，请看一眼", item.quote) for item in requirements if item.alone]
    points += [Point("force", f"要求 {item.id}“{item.text}”是必须、偏好还是留给创作者定，或者是每份都要还是整批里有就行，两次读法不一致，没有采用", item.quote)
               for item in requirements if not item.alone and _split(item, listed)]
    if vague:
        points.append(Point("count", vague))
    if commission.separate is None and not agreed and (unsure := said or again):
        points.append(Point("separate", f"委托里“{unsure.quote}”是不是说各项{'可以分开交' if unsure.apart else '须一起交'}，两次读法不一致，没有采用。请在委托写明 separate", unsure.quote))
    points += _clash(commission, requirements, agreed)
    quotes = [*(item.quote for item in requirements), *(item.quote for item in listed), *(item.quote for item in (said, again, commission.goal) if item and item.quote)]
    points += [Point("loose", f"委托里“{part}”没有归入任何一条要求，可能是背景，也可能是漏了，请看一眼", part) for part in unplaced(commission.text, quotes)]
    old = earlier(before) if before else None
    if old and old["commission"]["id"] != commission.id:
        points.append(Point("version", f"给的上一版是另一份委托（{old['commission']['id']}），没有拿来对照"))
        old = None
    if old and old["commission"]["version"] == commission.version and old["commission_ref"] != digest(commission):
        points.append(Point("version", f"委托 {commission.id} 的内容改过，版本号还是 {commission.version}，请换一个版本号，免得两版分不清"))
    kept = agreed if commission.separate is None else None
    return Intake(
        "intake/1", run, digest(commission), commission, material, first is None, requirements, count.distinct, count.goal, kept,
        _origins(commission, count, kept), tuple(points), dict(grant.limits), old and old["commission_ref"], changes(old, commission, requirements, count, kept) if old else ())


def unplaced(text: str, quotes) -> list[str]:
    """按标点断开的各小句里，一个字都没有被任何一条引到的。只看位置，不猜意思。"""
    taken, at, found = bytearray(len(text)), 0, []
    for quote in filter(None, quotes):
        start = text.find(quote)
        while start >= 0:
            taken[start:start + len(quote)] = b"\1" * len(quote)
            start = text.find(quote, start + 1)
    for part in (*CLAUSE.finditer(text), None):
        end = part.start() if part else len(text)
        if text[at:end].strip() and not any(taken[at:end]):
            found.append(text[at:end].strip())
        at = part.end() if part else end
    return found


def _split(item: Requirement, listed) -> bool:
    """两次都列出了这一条，强度或范围却读得不一样。两次都没有写强度的，是照旧约定做完的请求，不算。"""
    return any(each.force for each in listed) and (not item.force or item.force in ("must", "forbid") and item.each is None)


def _clash(commission: Commission, requirements, agreed: Said | None) -> list[Point]:
    """用户写成字段的，和原话两次一致读出来的不一样。字段照用，差别留着给人看。"""
    found = [
        Point("clash", f"{what} {name} 写了不止一次：{'；'.join(texts)}。两条都照样送到，按有冲突处理，请写明以哪一条为准")
        for what, items in (("事实", commission.facts), ("固定条件", commission.fixed)) for name in dict.fromkeys(item.id for item in items)
        if len(texts := [item.text for item in items if item.id == name]) > 1]
    said = {item.distinct: item.quote for item in requirements if item.distinct}
    mine = commission.goal.count if commission.goal else commission.distinct
    found += [Point("clash", f"委托写明要 {mine} 套，原话“{quote}”读出来是 {number}。现在照写明的算，请核对", quote) for number, quote in said.items() if mine is not None and number != mine]
    if agreed and commission.separate is not None and agreed.apart != commission.separate:
        found.append(Point("clash", f"委托写明{'可以分开交' if commission.separate else '须一起交'}，原话“{agreed.quote}”说的相反。现在照写明的算，请核对", agreed.quote))
    return found


def _origins(commission: Commission, count: table.Count, separate: Said | None) -> tuple[Origin, ...]:
    words = {"goal": count.goal and count.goal.quote, "distinct": None, "separate": separate and separate.quote}
    read = {"goal": count.goal, "distinct": count.distinct, "separate": separate}
    return tuple(
        Origin(name, "user", commission.goal.quote if name == "goal" else None) if getattr(commission, name) is not None
        else Origin(name, "words", words[name]) if read.get(name) is not None and not (name == "distinct" and commission.goal) else Origin(name, "none") for name in NUMBERS)


def earlier(before: dict) -> dict | None:
    """上一版的委托接收。可以直接给它，也可以给带着它的旧使用表。旧使用表里没有的为空。"""
    return before if before.get("schema") == "intake/1" else before.get("intake")


def changes(old: dict, commission: Commission, requirements, count: table.Count, separate: Said | None) -> tuple[Changed, ...]:
    """逐处对照两版委托。要求变没变只看原话：引的那几个字两版都有，就算没有变。读法和引法每次会有出入，那不是用户改的。"""
    was, now = _parts(old["commission"], old["requirements"], old["goal"], old["distinct"], old["separate"]), _parts(
        dump(commission), dump(requirements), dump(count.goal), count.distinct, dump(separate))
    for mine, rows, other in ((was, old["requirements"], commission.text), (now, dump(requirements), old["commission"]["text"])):
        for name in {_named(item) for item in rows if item["quote"] in other}:
            mine.pop(name, None)
    return tuple(
        Changed(name, "added" if name not in was else "removed" if name not in now else "changed", was.get(name), now.get(name))
        for name in dict.fromkeys((*was, *now)) if was.get(name) != now.get(name))


def _named(item: dict) -> str:
    return f"要求“{item['quote']}”·{FORCES.get(item.get('force'), '没有定强度')}"


def _parts(commission: dict, requirements, goal, distinct, separate) -> dict[str, str]:
    """一版委托拆成能逐处对照的小件。图片的次序也算内容。"""
    def told(item: dict, *skip: str) -> str:
        return "；".join(f"{name}={value}" for name, value in sorted(item.items()) if name not in (*skip, "id") and value not in (None, [], ()))
    found = {f"{what} {item['id']}": told(item) for what, name in (("事实", "facts"), ("固定条件", "fixed"), ("东西", "things")) for item in commission.get(name) or ()}
    found |= {f"开放项 {item}": item for item in commission.get("open") or ()}
    found |= {f"图片 {item['source']}": f"第 {n} 张；{told(item, 'source')}" for n, item in enumerate(commission.get("images") or (), 1)}
    found |= {_named(item): item["quote"] for item in requirements}
    found |= {name: str(value) for name in NUMBERS[3:] if (value := commission.get(name)) is not None}
    for name, value in (("交付套数", goal and f"{goal['rule']} {goal['count']}"), ("至少几个不同的", distinct), ("能不能分开交", commission.get("separate") if commission.get("separate") is not None else separate and separate["apart"])):
        if value is not None:
            found[name] = str(value)
    return found
