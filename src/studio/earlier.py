"""与同一项目以前各次的成果对照：这一次新增了什么，哪些只是又做了一遍。只在诊断时回看，不进任何创作和看图的正文。

一批之内彼此不同，不等于比以前多了什么。与以前每一份、和这一批已经算过的都确证不同，才算新增一个有效选择。
"""

from __future__ import annotations

import cie
from contracts.codec import digest
from contracts.review import ABSENT, UNKNOWN


def frame(matrix) -> str:
    """看哪几项关系、怎样认作用。两次运行的不同，作用就没法放在一起比。"""
    return digest(sorted(
        (item.id, [cie.meaning(matrix, item.id, effect.id) for effect in item.effects]) for item in cie.usable(matrix).relations if item.effects and not item.same_as))


def effects(feature) -> dict[tuple[str, str], str]:
    """确证做到的各类作用，连同已列关系之外的那一处。"""
    found = {(key, trait.effect): trait.text or trait.effect for key, trait in feature.traits.items()
             if trait.level == "confirmed" and trait.effect not in (ABSENT, UNKNOWN)}
    new = feature.discovery
    return {**found, **({("新关系", new.id): f"{new.relation}，{new.effect}"} if new and new.level == "confirmed" else {})}


def added(now: dict, before: dict[str, dict], kinds: dict[str, tuple[str, ...]]) -> dict:
    """now 是这一次的，before 是以前各次的，都有 features、verdicts、parents，before 另有 alike：作用能不能与这一次放在一起比。

    kinds 是全部合格方案按靠什么起作用的归类，没有核过为空。带来的同一版不算这一次做的。
    和以前某一份已列作用全同的，只写明像哪一份，有没有独立价值不在这里断定。
    """
    known = {name: run for run, found in before.items() for name in found["features"]}
    good = {name: before[run]["features"][name] for name, run in known.items() if before[run]["verdicts"].get(name) == "qualified"}
    near = {name: item for name, item in good.items() if before[known[name]]["alike"]}
    mine = {name: item for name, item in now["features"].items() if name not in known and now["verdicts"].get(name) == "qualified"}
    apart = {frozenset(item.pair) for item in cie.compare([*near.values(), *mine.values()]).assessments if (item.result, item.level) == ("different", "confirmed")}
    kind = {name: text for text, names in kinds.items() for name in names}
    old, counted, again, unclear = {kind[name] for name in good if name in kind}, [], [], []
    for name, item in sorted(mine.items()):
        like = [other for other in (*sorted(near), *(one["candidate"] for one in counted)) if frozenset((name, other)) not in apart]
        # 作用没法放在一起比的那几次，只有靠的不是同一种，才能说与它们不同。
        far = [other for other in sorted(set(good) - set(near)) if name not in kind or kind[name] == kind.get(other, kind[name])]
        if not like and not far:
            counted.append({"candidate": name, "mechanism": "unknown" if name not in kind else "known" if kind[name] in old else "new"})
        # 有一处没有列出的新关系，或者有说不清的，不能当成新增，也不能当成重复。
        elif not like or item.discovery or any({**near, **mine}[other].discovery for other in like) or any(
                trait.effect == UNKNOWN or trait.level != "confirmed" for trait in item.traits.values()):
            unclear.append({"candidate": name, "like": [*like, *far]})
        else:
            again.append({"candidate": name, "like": like})

    def older(name: str) -> str | None:
        """它改自以前哪一份当时还不合格的。"""
        while name := now["parents"].get(name):
            if name in known:
                return None if name in good else name
        return None
    seen = {effect for item in near.values() for effect in effects(item)}
    return {
        "effects": [{"relation": key, "effect": effect, "text": text} for (key, effect), text in sorted(
            {pair: text for item in mine.values() for pair, text in effects(item).items() if pair not in seen}.items())],
        "mechanisms": sorted({kind[name] for name in mine if name in kind} - old) if kinds or not mine else None,
        "choices": counted, "again": again, "unclear": unclear,
        "matured": [{"candidate": name, "from": source} for name in sorted(mine) if (source := older(name))],
        "brought": sorted(set(now["features"]) & set(known))}
