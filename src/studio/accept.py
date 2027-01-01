"""委托接收：把用户的原话、写成字段的内容和各份原件的版本，整理成一份件件有依据的生效输入，交给专业适配。

只记委托说了什么、没说什么、哪里还说不清。不判专业上适不适用，不定探索方向，也不替用户补条件。
要求已经写成字段的，一次模型也不用。只有文字的，请模型读一次，见 adapt。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from contracts.codec import canonical, digest, dump
from contracts.execution import Grant
from contracts.search import Commission, Goal, Material, Requirement
from studio import table
from studio.table import FORCES, SOFT, Asked, Unsure

CLAUSE = re.compile(r"[，。；！？,;!?\n]+")
# 只用来提醒一句，不据此加要求。
UNLIKE = re.compile("不同|不一样|不重复|不重样|各异|差异|差别|区别")
# 委托里可以写成字段的数目和约定。没有写的不补，由后面推算或照未说明处理。
NUMBERS = ("goal", "distinct", "separate", "opportunities", "opportunity_limit", "max_outputs", "max_candidates", "discovery")
# 两版对照时不比的几栏：认委托用的、原话本身（看要求和引文）、程序写的来历，和只用来打散次序的种子。此外写了什么都比，新加的字段也一样。
UNCOMPARED = ("schema", "id", "version", "text", "prepared", "seed")
# 对照里给人看的名字，没有列的照字段名写。
NAMES = {
    "project": "项目", "lead": "主责", "required": "必保任务", "wanted": "约定作用", "separate": "能不能分开交", "shown": "可以给用户看的图", "mode": "改派方式", "wait_s": "改派最多等几秒"}


@dataclass(frozen=True)
class Origin:
    """一项数目或约定是谁给的。user 用户写成字段，words 从原话读出，none 委托没有说。"""

    field: str
    by: Literal["user", "words", "none"]
    quote: str | None = None


@dataclass(frozen=True)
class Point:
    """还没有澄清的一处。clash 是要人核对的：两处说反了，或同一个编号写了几条，程序不判几条合不合得来。
    loose 是没有归入任何要求的原话，可能是背景，也可能是漏了。
    """

    kind: Literal["count", "clash", "loose", "version"]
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
    limits 是授权给的资源上限，不是要用掉的数。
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
    wrong += [f"要求 {item.id} 写的是{FORCES[item.force]}，又写了{'、'.join(up)}，两处对不上。要做到的请把强度改成必须，不必做到的请去掉那几栏" for item in asks if item.force in SOFT and (
        up := [told for told, value in (("必保任务", item.required), ("约定作用", item.wanted), ("几份之间必须一起变", item.between)) if value])]
    wrong += table.misquoted(commission, asks)
    if goal and goal.quote:
        wrong += table.misquoted(commission, (Asked(goal.quote, goal.quote),)) or (
            [f"委托写明要 {goal.count} 套，引的原话“{goal.quote}”里却不是这个数"] if goal.count not in table.numbers(goal.quote) else [])
    return wrong


def accepted(
    run: str, commission: Commission, material: Material, grant: Grant, asks: tuple[Asked, ...] | None = None, unsure: tuple[Unsure, ...] = (), before: dict | None = None,
) -> Intake:
    """asks 是从原话列出的要求，unsure 是委托自己没有说清的地方。要求写成了字段的，asks 不给。before 是上一版的委托接收。"""
    if asks is None:
        requirements = tuple(Requirement(item.id, item.quote, item.text, force=item.force) for item in commission.asks or ())
    else:
        requirements = table.numbered(commission, asks)
    count, vague = table.counted(commission, requirements)
    points = [Point("count", vague)] if vague else []
    said = requirements if commission.asks is None else commission.asks
    if count.goal and count.distinct is None and not table.together(count.goal, said):
        loose = [item.quote for item in said if item.force == "differ" and not item.between and not item.minor] or [count.goal.quote] * bool(UNLIKE.search(count.goal.quote or ""))
        points += [Point("count", f"“{quote}”没有写明是不是一共要几种彼此不同的，所以没有当成数目要求。要的话请写明 distinct", quote) for quote in dict.fromkeys(loose)]
    points += [*_clash(commission, requirements), *_unsure(commission, unsure, count)]
    quotes = [*(item.quote for item in requirements), commission.goal and commission.goal.quote, *(quote for item in unsure for quote in item.quotes)]
    points += [Point("loose", f"委托里“{part}”没有归入任何一条要求，可能是背景，也可能是漏了，请看一眼", part) for part in unplaced(commission.text, quotes)]
    old = earlier(before) if before else None
    if old and old["commission"]["id"] != commission.id:
        points.append(Point("version", f"给的上一版是另一份委托（{old['commission']['id']}），没有拿来对照"))
        old = None
    if old and old["commission"]["version"] == commission.version and old["commission_ref"] != digest(commission):
        points.append(Point("version", f"委托 {commission.id} 的内容改过，版本号还是 {commission.version}，请换一个版本号，免得两版分不清"))
    return Intake(
        "intake/1", run, digest(commission), commission, material, asks is None, requirements, count.distinct, count.goal, _origins(commission, count), tuple(points),
        dict(grant.limits), old and old["commission_ref"], changes(old, commission, asks is None, requirements, count) if old else ())


def _unsure(commission: Commission, unsure, count: table.Count) -> list[Point]:
    """委托自己说反的、套数没有定的，写明是哪几句，不替用户选。同一个编号写了两条、程序自己已经列出来的不重复说。"""
    names = Counter(item.id for item in commission.facts)
    listed = [item.text for item in commission.facts if names[item.id] > 1]
    points = []
    for item in unsure:
        named = "和".join(f"“{quote}”" for quote in item.quotes)
        if item.kind == "count" and not count.goal and count.distinct is None:
            points.append(Point("count", f"委托里{named}没有定下一共要几套，没有替你选一个数。要定的话请写明 goal"))
        if item.kind == "clash" and not all(any(quote in text for text in listed) for quote in item.quotes):
            points.append(Point("clash", f"委托里{named}没法同时照做：{item.why.rstrip('。')}。各处都照原样留着，请写明以哪一处为准"))
    return points


def misplaced(commission: Commission, unsure) -> list[str]:
    """没说清的地方，引的须是委托或随附事实里的原话。"""
    texts = [commission.text, *commission.open, *(item.text for item in (*commission.facts, *commission.fixed))]
    return [f"“{quote}”不是委托或随附事实里的原话，须逐字照抄" for item in unsure for quote in item.quotes if not any(quote in text for text in texts)]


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


def _clash(commission: Commission, requirements) -> list[Point]:
    """同一个编号写了几条的，和用户写成字段的套数与原话不一样的。字段照用，差别留着给人看。"""
    found = [
        Point("clash", f"{what} {name} 写了不止一次：{'；'.join(texts)}。几条都照样送到。都对的话请各用一个编号，说法不一的话请写明以哪一条为准")
        for what, items in (("事实", commission.facts), ("固定条件", commission.fixed)) for name in dict.fromkeys(item.id for item in items)
        if len(texts := [item.text for item in items if item.id == name]) > 1]
    said = {item.distinct: item.quote for item in requirements if item.distinct}
    mine = commission.goal.count if commission.goal else commission.distinct
    found += [Point("clash", f"委托写明要 {mine} 套，原话“{quote}”读出来是 {number}。现在照写明的算，请核对", quote) for number, quote in said.items() if mine is not None and number != mine]
    return found


def _origins(commission: Commission, count: table.Count) -> tuple[Origin, ...]:
    read = {"goal": count.goal, "distinct": count.distinct}
    return tuple(
        Origin(name, "user", commission.goal.quote if name == "goal" else None) if getattr(commission, name) is not None
        else Origin(name, "words", count.goal.quote if name == "goal" else None) if read.get(name) is not None and not (name == "distinct" and commission.goal) else Origin(name, "none") for name in NUMBERS)


def earlier(before: dict) -> dict | None:
    """上一版的委托接收。可以直接给它，也可以给带着它的旧使用表。旧使用表里没有的为空。"""
    return before if before.get("schema") == "intake/1" else before.get("intake")


def changes(old: dict, commission: Commission, structured: bool, requirements, count: table.Count) -> tuple[Changed, ...]:
    """逐处对照两版委托。要求两版都写成字段的，照编号逐条对全部字段，引文只是依据，不算改动。
    从原话读出来的只看原话：引的那几个字两版都有，就算没有变，读法每次会有出入，不是用户改的。
    """
    mine = dump(commission)
    was, now = _parts(old["commission"], old["goal"], old["distinct"]), _parts(mine, dump(count.goal), count.distinct)
    if structured and old["structured"]:
        for side, asks in zip((was, now), _asks(old["commission"]["asks"], mine["asks"])):
            side |= asks
    else:
        for side, rows, other in ((was, old["requirements"], commission.text), (now, dump(requirements), old["commission"]["text"])):
            side |= {_named(item): (item["quote"], item["quote"]) for item in rows if item["quote"] not in other}
    same = all(old["commission"].get(name) == mine.get(name) for name in ("text", "goal", "distinct"))
    none = (None, None)
    return tuple(
        Changed(name, "added" if name not in was else "removed" if name not in now else "changed", was.get(name, none)[1], now.get(name, none)[1])
        for name in dict.fromkeys((*was, *now)) if was.get(name, none)[0] != now.get(name, none)[0] and not (same and name in ("交付套数", "至少几个不同的")))


def _named(item: dict) -> str:
    return f"要求“{item['quote']}”·{FORCES.get(item.get('force'), '没有定强度')}"


def _value(value):
    """拿来比的值。字段和列表里各项的先后都不算内容，存下再读出来会变。只有图片的先后有意义，另写成第几张。"""
    if isinstance(value, dict):
        return {name: _value(item) for name, item in value.items()}
    return sorted(map(_value, value), key=canonical) if isinstance(value, (list, tuple)) else value


def _told(item: dict, *skip: str) -> tuple:
    """一件东西除编号以外写了什么：（拿来比的值，给人看的字）。没有写和写成空有区别的两栏，写成空的也算写了。"""
    kept = {name: value for name, value in sorted(item.items()) if name not in (*skip, "id") and value is not None and (value not in ([], ()) or name in ("parts", "minor"))}
    return _value(kept), "；".join(f"{name}={value}" for name, value in kept.items())


def _asks(was, now) -> tuple[dict[str, tuple], dict[str, tuple]]:
    """两版写成字段的要求，各按编号和强度列出全部字段。只是换了编号、别的一点没变的，两边都不列。"""
    was, now = ({f"要求 {item['id']}·{FORCES[item['force']]}": _told(item, "quote") for item in rows} for rows in (was, now))
    left, came = ([name for name in mine if name not in other or mine[name][0] != other[name][0]] for mine, other in ((was, now), (now, was)))
    for name in left:
        if other := next((key for key in came if key in now and now[key][0] == was[name][0]), None):
            del was[name], now[other]
    return was, now


def _parts(commission: dict, goal, distinct) -> dict[str, tuple]:
    """一版委托除要求以外，拆成能逐处对照的小件，每件是（拿来比的值，给人看的字）。同一个编号写了几条的合在一起比。"""
    found: dict[str, tuple] = {}
    for what, name in (("事实", "facts"), ("固定条件", "fixed"), ("东西", "things")):
        rows: dict[str, list] = {}
        for item in commission.get(name) or ():
            rows.setdefault(f"{what} {item['id']}", []).append(_told(item))
        found |= {key: (_value([value for value, _ in several]), "；另写 ".join(text for _, text in several)) for key, several in rows.items()}
    found |= {f"开放项 {item}": (item, item) for item in commission.get("open") or ()}
    for n, item in enumerate(commission.get("images") or (), 1):
        value, text = _told(item, "source")
        found[f"图片 {item['source']}"] = (n, value), f"第 {n} 张；{text}"
    apart = (*UNCOMPARED, "facts", "fixed", "things", "open", "images", "asks", "goal", "distinct")
    plain = {NAMES.get(name, name): value for name, value in commission.items() if name not in apart}
    plain |= {"交付套数": goal and f"{goal['rule']} {goal['count']}", "至少几个不同的": distinct}
    return found | {name: (_value(value), str(value)) for name, value in plain.items() if value not in (None, [], ())}
