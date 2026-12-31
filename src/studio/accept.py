"""委托接收：把用户的原话、写成字段的内容和各份原件的版本，整理成一份件件有依据的生效输入，交给专业适配。

只记委托说了什么、没说什么、哪里还说不清。不判专业上适不适用，不定探索方向，也不替用户补条件。
要求已经写成字段的，一次模型也不用。只有文字的，由两次互不相见的列举读出来，两次一样才采用，见 adapt。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from typing import Literal

from contracts.codec import digest, dump
from contracts.execution import Grant
from contracts.search import Commission, Goal, Material, Requirement
from studio import table
from studio.table import Asked, Permit, Said, Unsure

CLAUSE = re.compile(r"[，。；！？,;!?\n]+")
FORCES = {"must": "必须", "forbid": "不许", "prefer": "偏好", "reference": "只作参考", "open": "留给创作者定", "differ": "说的是几份之间怎样才算不同"}
PERMITS = {"early": "做好的可以先交", "batch": "凑够约定的一批才交", "short": "最后不够也可以结清", "together": "须一起交", "apart": "可以分开交"}
PARTED = ("early", "batch", "apart")
# 委托里可以写成字段的数目和约定。没有写的不补，由后面推算或照未说明处理。
NUMBERS = ("goal", "distinct", "separate", "opportunities", "opportunity_limit", "max_outputs", "max_candidates", "discovery")


@dataclass(frozen=True)
class Heard:
    """一次列举读到的：要求、怎样交的话、委托自己没有说清的地方。"""

    asks: tuple[Asked, ...] = ()
    permits: tuple[Permit, ...] = ()
    unsure: tuple[Unsure, ...] = ()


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
    separate 只记从原话读出来的，用户写成字段的在 commission 里。permits 是委托里怎样交的各句原话，先交、分批、最后缺额分开记，separate 由它推出。limits 是授权给的资源上限，不是要用掉的数。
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
    permits: tuple[Permit, ...] = ()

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
    run: str, commission: Commission, material: Material, grant: Grant, first: Heard | None = None, second: Heard | None = None, before: dict | None = None,
) -> Intake:
    """first 和 second 是两次列举各自读到的。要求写成了字段的两样都不给。before 是上一版的委托接收。"""
    heard = first or Heard(), second or Heard()
    unsure, doubts = _unsure(commission, *(item.unsure for item in heard))
    # 两次都说数目没有定下来的那一句，不当成说定了一个数。
    loose = [quote for item in unsure if item.kind == "count" for quote in item.quotes]
    one, two = (tuple(replace(item, distinct=None, rule=None) if any(_same(commission, item.quote, quote) for quote in loose) else item for item in each.asks) for each in heard)
    if first is None:
        requirements = tuple(Requirement(item.id, item.quote, item.text, force=item.force) for item in commission.asks or ())
    else:
        requirements = table.merged(commission, one, two)
    listed = (*one, *two)
    permits, unread = _permits(commission, *(item.permits for item in heard))
    parted, whole = ([item for item in permits if item.kind in kinds] for kinds in (PARTED, ("together",)))
    agreed = None if parted and whole or not (parted or whole) else Said((parted or whole)[0].quote, bool(parted))
    count, vague = table.counted(commission, requirements, listed)
    points = [Point("once", f"要求 {item.id}“{item.text}”只有一次列举列出它，请看一眼", item.quote) for item in requirements if item.alone]
    points += [Point("force", f"要求 {item.id}“{item.text}”是必须、偏好还是留给创作者定，或者是每份都要还是整批里有就行，两次读法不一致，没有采用", item.quote)
               for item in requirements if not item.alone and _split(item, listed)]
    if vague:
        points.append(Point("count", vague))
    points += unread
    if parted and whole and commission.separate is None:
        points.append(Point("clash", f"委托里“{parted[0].quote}”说可以分开交，“{whole[0].quote}”说须一起交，没有采用。请写明以哪一处为准", parted[0].quote))
    points += [*_clash(commission, requirements, agreed), *doubts]
    quotes = [*(item.quote for item in (*requirements, *listed, *heard[0].permits, *heard[1].permits)), *([commission.goal.quote] if commission.goal and commission.goal.quote else []),
              *(quote for each in heard for item in each.unsure for quote in item.quotes)]
    points += [Point("loose", f"委托里“{part}”没有归入任何一条要求，可能是背景，也可能是漏了，请看一眼", part) for part in unplaced(commission.text, quotes)]
    old = earlier(before) if before else None
    if old and old["commission"]["id"] != commission.id:
        points.append(Point("version", f"给的上一版是另一份委托（{old['commission']['id']}），没有拿来对照"))
        old = None
    if old and old["commission"]["version"] == commission.version and old["commission_ref"] != digest(commission):
        points.append(Point("version", f"委托 {commission.id} 的内容改过，版本号还是 {commission.version}，请换一个版本号，免得两版分不清"))
    kept = agreed if commission.separate is None else None
    origins = _origins(commission, count, kept)
    return Intake(
        "intake/1", run, digest(commission), commission, material, first is None, requirements, count.distinct, count.goal, kept,
        origins, tuple(points), dict(grant.limits), old and old["commission_ref"], changes(old, commission, requirements, count, kept, origins, permits) if old else (), permits)


def _parts_of(commission: Commission) -> dict[str, str]:
    """委托里能引原话的各段：正文、开放项、随附的事实、必须保持的条件。"""
    parts = {"正文": commission.text, **{f"开放项 {n}": text for n, text in enumerate(commission.open, 1)}}
    for name, items in (("事实", commission.facts), ("必须保持", commission.fixed)):
        parts |= {f"{name} {item.id} 第 {n} 处": item.text for n, item in enumerate(items, 1)}
    return parts


def _spots(commission: Commission, quote: str) -> list[tuple[str, int, int]]:
    """这句话出自哪几段，各从哪到哪。都没有就是空的。"""
    return [(name, start, start + len(quote)) for name, text in _parts_of(commission).items() if (start := text.find(quote)) >= 0]


def _joined(commission: Commission, one: str, two: str) -> str | None:
    """两句引文说的是同一处时，两句合起来覆盖的原话，先后不影响结果。不是同一处返回空。

    同一处是在同一段里，重叠的不少于短的那句的一半。只看位置，不猜意思。
    """
    return next((_parts_of(commission)[a][min(start, begin):max(end, stop)] for a, start, end in _spots(commission, one) for b, begin, stop in _spots(commission, two)
                 if a == b and (min(end, stop) - max(start, begin)) * 2 >= min(end - start, stop - begin)), None)


def _same(commission: Commission, one: str, two: str) -> bool:
    return _joined(commission, one, two) is not None


def unfounded(commission: Commission, items) -> list[str]:
    """没说清的地方，引的须是委托或随附事实里的原话，冲突须写明两处。"""
    return [f"“{quote}”不是委托或随附事实里的原话，须逐字照抄" for item in items for quote in item.quotes if not quote or not _spots(commission, quote)] + [
        f"“{'、'.join(item.quotes)}”：冲突的两处原话都要写" if item.quotes else "没说清的地方要写原话" for item in items if len(set(item.quotes)) < (2 if item.kind == "clash" else 1)]


def _permits(commission: Commission, one, two) -> tuple[tuple[Permit, ...], list[Point]]:
    """两次都支持的才采用，和写给用户看的分歧。

    同一处读成同一种的照采用，引文取两次合起来的，条件不因谁先谁后丢掉。都说可以分开交、只是哪一种不一样的，只记可以分开交。
    其余的不采用。用户写明了能不能分开交的，分歧里只留字段写不出的分批和缺额。
    """
    def beside(item: Permit, others) -> list[Permit]:
        return [other for other in others if _same(commission, item.quote, other.quote)]
    kept, odd = [], []
    for item in one:
        kept += [Permit(_joined(commission, item.quote, other.quote), item.kind) for other in beside(item, two) if other.kind == item.kind]
    left, right = ([item for item in mine if all(other.kind != item.kind for other in beside(item, others))] for mine, others in ((one, two), (two, one)))
    for item in left:
        for other in beside(item, right):
            quote = _joined(commission, item.quote, other.quote)
            apart = item.kind in PARTED and other.kind in PARTED
            kept += [Permit(quote, "apart")] if apart else []
            odd.append(({item.kind, other.kind}, quote, f"两次都说可以分开交，怎样分没有读成一样：一次是{PERMITS[item.kind]}，一次是{PERMITS[other.kind]}。先只记可以分开交" if apart else
                        f"一次读成{PERMITS[item.kind]}，一次读成{PERMITS[other.kind]}，没有采用"))
    odd += [({item.kind}, item.quote, f"只有一次列举读成{PERMITS[item.kind]}，没有采用") for mine, others in ((left, right), (right, left)) for item in mine if not beside(item, others)]
    return tuple(dict.fromkeys(kept)), [Point("separate", f"委托里“{quote}”{text}。请写明怎样交", quote) for kinds, quote, text in odd if commission.separate is None or kinds & {"batch", "short"}]


def _unsure(commission: Commission, one, two) -> tuple[list[Unsure], list[Point]]:
    """两次都说到的，和写给用户看的话。只有一次说到的也列，写明只有一次。照原样留着，不替用户选。"""
    def beside(item: Unsure, others) -> bool:
        return any(other.kind == item.kind and all(any(_same(commission, quote, each) for each in other.quotes) for quote in item.quotes) for other in others)

    def known(item: Unsure) -> bool:
        # 同一个编号写了两条、程序自己已经列出来的，不重复说。写在同一条里的没有列过，要说。
        places = [[spot[0] for spot in _spots(commission, quote) if " 第 " in spot[0]] for quote in item.quotes]
        return item.kind == "clash" and any(a != b and a.rpartition(" 第 ")[0] == b.rpartition(" 第 ")[0] for one, two in zip(places, places[1:]) for a in one for b in two)

    def told(item: Unsure, twice: bool) -> Point:
        # 只有一次提到的，另一次可能读出了一个数，不能写成没有采用。
        named = [f"“{quote}”（{_spots(commission, quote)[0][0].partition(' 第 ')[0]}）" for quote in item.quotes]
        text = (f"委托里{'和'.join(named)}没法同时照做：{item.why.rstrip('。')}。各处都照原样留着，没有替你选，请写明以哪一处为准" if item.kind == "clash" else
                f"委托里{'、'.join(named)}没有定下一共要几套，没有采用，也没有替你选一个数。请写明 goal" if twice else f"委托里{'、'.join(named)}可能没有定下一共要几套")
        return Point(item.kind, text + ("" if twice else "。这一处只有一次列举提到，请看一眼"), next((quote for quote in item.quotes if quote in commission.text), None))
    # 引文对不上的不采用，也不悄悄丢掉。用户自己写明了套数的，以写明的为准。
    odd = [item for item in dict.fromkeys((*one, *two)) if unfounded(commission, [item])]
    settled = commission.goal or commission.distinct is not None
    one, two = ([item for item in each if item not in odd and not known(item) and not (settled and item.kind == "count")] for each in (one, two))
    # 两次引的长短不一样，取合起来的，不看谁先谁后。
    both = list(dict.fromkeys(replace(item, quotes=tuple(next(filter(None, (_joined(commission, quote, each) for each in other.quotes)), quote) for quote in item.quotes))
                              for item in one for other in two if beside(item, (other,))))
    single = [item for mine, others in ((one, two), (two, one)) for item in mine if not beside(item, others)]
    return both, [*(told(item, True) for item in both), *(told(item, False) for item in single), *(
        Point(item.kind, f"列举说委托可能有一处没有说清，引的话却对不上原文，没有采用：{item.why}。请看一眼") for item in odd)]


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


def changes(old: dict, commission: Commission, requirements, count: table.Count, separate: Said | None, origins, permits=()) -> tuple[Changed, ...]:
    """逐处对照两版委托。只看用户的话变没变：读法、引法每次会有出入，换了程序推算也会不同，那都不是用户改的。

    要求引的那几个字两版都有，就算没有变。从原话读出的数目和怎样交，所在的那一小句两版都有，也算没有变。用户写成字段的照值对。
    """
    now = {"commission": dump(commission), "requirements": dump(requirements), "goal": dump(count.goal), "distinct": count.distinct, "separate": dump(separate), "origins": dump(origins), "permits": dump(permits)}
    (was, back), (new, here) = _parts(old), _parts(now)
    texts = [_clauses(side["commission"]) for side in (old, now)]
    for mine, rows, other in ((was, old["requirements"], commission.text), (new, now["requirements"], old["commission"]["text"])):
        for name in {_named(item) for item in rows if item["quote"] in other}:
            mine.pop(name, None)
    found = [name for name in dict.fromkeys((*was, *new)) if was.get(name) != new.get(name) and not all(
        name in quotes and _clauses({"text": quotes[name]}) <= other for mine, quotes, other in ((was, back, texts[1]), (new, here, texts[0])) if name in mine)]
    # 能不能分开交已经列出来的，不再把先交和一起交的原话重列一遍。
    if "能不能分开交" in found:
        found = [name for name in found if not name.startswith(tuple(f"{PERMITS[kind]}“" for kind in ("early", "apart", "together")))]
    return tuple(Changed(name, "added" if name not in was else "removed" if name not in new else "changed", was.get(name), new.get(name)) for name in found)


def _clauses(commission: dict) -> set[str]:
    """委托的正文和开放项按标点断开的各小句。"""
    return {part.strip() for text in (commission["text"], *(commission.get("open") or ())) for part in CLAUSE.split(text) if part.strip()}


def _named(item: dict) -> str:
    return f"要求“{item['quote']}”·{FORCES.get(item.get('force'), '没有定强度')}"


def _parts(side: dict) -> tuple[dict[str, str], dict[str, str]]:
    """一版委托拆成能逐处对照的小件，和从原话读出的几件各出自哪一小句。图片的次序也算内容。"""
    def told(item: dict, *skip: str) -> str:
        return "；".join(f"{name}={value}" for name, value in sorted(item.items()) if name not in (*skip, "id") and value not in (None, [], ()))
    commission, requirements, goal, separate = side["commission"], side["requirements"], side["goal"], side["separate"]
    found = {f"{what} {item['id']}": told(item) for what, name in (("事实", "facts"), ("固定条件", "fixed"), ("东西", "things")) for item in commission.get(name) or ()}
    found |= {f"开放项 {item}": item for item in commission.get("open") or ()}
    found |= {f"图片 {item['source']}": f"第 {n} 张；{told(item, 'source')}" for n, item in enumerate(commission.get("images") or (), 1)}
    found |= {_named(item): item["quote"] for item in requirements}
    found |= {name: str(value) for name in NUMBERS[3:] if (value := commission.get(name)) is not None}
    words = {item["field"] for item in side["origins"] if item["by"] == "words"}
    counted = goal["quote"] if goal and goal.get("quote") else next((item["quote"] for item in requirements if item.get("distinct")), None)
    quotes = {}
    for name, field, value, quote in (
            ("交付套数", "goal", goal and f"{goal['rule']} {goal['count']}", counted), ("至少几个不同的", "distinct", side["distinct"], counted),
            ("能不能分开交", "separate", commission.get("separate") if commission.get("separate") is not None else separate and separate["apart"], separate and separate["quote"])):
        if value is not None:
            found[name] = str(value)
            quotes |= {name: quote} if field in words and quote else {}
    permits = {f"{PERMITS[item['kind']]}“{item['quote']}”": item["quote"] for item in side.get("permits") or ()}
    return found | permits, quotes | permits
