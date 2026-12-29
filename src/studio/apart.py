"""合格的方案里，实质不同的有几个。约定几个不同的、约定同一类作用要两个以上的，和数量说明，都从这里数。

两份至少在一项关系上确证不同，或有一处新关系确证只有一方做到，或主责判定不能互换，才算不同。只是有没有报新关系，不算。已确认可以互换的算一个。其余都是说不清，既不当成不同，也不当成相同。
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import NamedTuple

import cie
from contracts.review import ABSENT, UNKNOWN


@dataclass(frozen=True)
class Swaps:
    """已有的互换判断。answers 是一对方案在各交付方向上的回答，asked 是同一对的问题编号，open 是还没有回答的几对。"""

    answers: dict[tuple[str, str], tuple[str, ...]]
    asked: dict[tuple[str, str], tuple[str, ...]]
    open: frozenset[tuple[str, str]]


class Need(NamedTuple):
    """一项约定要几份、可以从哪几份里选。shared 是准许同一份也给别的约定作证。"""

    count: int
    options: list[str]
    shared: bool = False


class Apart:
    """features 和 verdicts 是现在的特征与合格判断，novel 是各份在已列关系之外的比较。groups 是方案 → 与它可以互换的一组，unsure 是说不清的几对。"""

    def __init__(self, features, verdicts, swaps: Swaps, novel: cie.Novel | None = None):
        self.names, self.swaps, self.novel = sorted(item.candidate for item in verdicts if item.verdict == "qualified"), swaps, novel
        judged = [item for item in features if item.candidate in self.names]
        sure = set()
        for item in cie.compare(judged).assessments:
            if item.result == "different" and item.level == "confirmed":
                sure.add(tuple(sorted(item.pair)))
        self.groups, self.unsure = {name: frozenset([name]) for name in self.names}, []
        for pair in combinations(self.names, 2):
            given, new = swaps.answers.get(pair, ()), novel and novel.pair(*pair)
            if pair in sure or new == "different" or "rejected" in given:
                continue
            if new == "unknown" or not given or set(given) != {"confirmed"}:
                self.unsure.append(pair)
                continue
            merged = self.groups[pair[0]] | self.groups[pair[1]]
            self.groups.update(dict.fromkeys(merged, merged))
        self.blurred = {frozenset(self.groups[name] for name in pair) for pair in self.unsure}

    def most(self) -> int:
        """说不清的都算不同，最多有几个。"""
        return len(set(self.groups.values()))

    def exact(self) -> int | None:
        """有说不清的就是未知。"""
        return None if self.unsure else self.most()

    def same(self, names=None) -> list[list[str]]:
        """已确认可以互换的各组。names 限定只看哪些方案。"""
        within = set(self.names if names is None else names)
        return sorted(sorted(group & within) for group in set(self.groups.values()) if len(group & within) > 1)

    def clear(self, a: str, b: str) -> bool:
        """确实不同。"""
        one, two = self.groups[a], self.groups[b]
        return one != two and frozenset((one, two)) not in self.blurred

    def surely(self, needs: list[Need]) -> bool:
        """只认确实不同的，能不能把各项都凑够。同一项里的彼此不同，要单独占一份的不共用方案。"""
        own = [need for need in needs if not need.shared]
        return all(self._surely([need]) for need in needs if need.shared) and self._surely(own)

    def _surely(self, needs: list[Need]) -> bool:
        def pick(at: int, left: int, options: list[str], taken: tuple[str, ...], used: frozenset[str]) -> bool:
            if not left:
                return at + 1 == len(needs) or pick(at + 1, *needs[at + 1][:2], (), used)
            if len(options) < left:
                return False
            name, *rest = options
            return name not in used and all(self.clear(name, other) for other in taken) and pick(
                at, left - 1, rest, (*taken, name), used | {name}) or pick(at, left, rest, taken, used)
        return not needs or pick(0, *needs[0][:2], (), frozenset())

    def together(self, needs: list[Need]) -> list[str] | None:
        """能不能由同一组方案把各项都凑够，而且这一组两两确实不同，与分到哪一项无关。凑得出就给出这一组。"""
        slots = [(number, need) for number, need in enumerate(needs) for _ in range(need.count)]

        def pick(at: int, taken: tuple[tuple[str, int], ...]) -> tuple[tuple[str, int], ...] | None:
            """taken 是（方案，抵的是哪一项）。"""
            if at == len(slots):
                return taken
            number, need = slots[at]
            barred = {name for name, holder in taken if holder == number or not (need.shared or needs[holder].shared)}
            return next((found for name in need.options if name not in barred and all(name == other or self.clear(name, other) for other, _ in taken)
                         and (found := pick(at + 1, (*taken, (name, number))))), None)
        found = pick(0, ())
        return found and sorted({name for name, _ in found})

    def share(self, needs: list[Need]) -> list[list[str]]:
        """说不清的都算不同，各项最多凑得出哪几份。同一项里可以互换的只算一个，要单独占一份的不共用方案。"""
        own = iter(self._share([need for need in needs if not need.shared]))
        return [self._share([need])[0] if need.shared else next(own) for need in needs]

    def _share(self, needs: list[Need]) -> list[list[str]]:
        given: dict[str, int] = {}

        def place(need: int, seen: set, barred=frozenset()) -> bool:
            """给这一项再找一份。占着的那份能挪去别处的先挪。barred 是它刚让出的那一份。"""
            mine = {self.groups[name] for name, holder in given.items() if holder == need}
            for name in needs[need].options:
                if (need, name) in seen or name in barred or self.groups[name] in mine:
                    continue
                seen.add((need, name))
                holder = given.get(name)
                if holder is None:
                    given[name] = need
                    return True
                del given[name]
                given[name] = need
                if place(holder, seen, {name}):
                    return True
                given[name] = holder
            return False
        for need, item in enumerate(needs):
            for _ in range(item.count):
                if not place(need, set()):
                    break
        return [sorted(name for name, holder in given.items() if holder == need) for need in range(len(needs))]


def _able(names, state, relation: str, effect: str) -> list[str]:
    """哪几份确证做到了这一类作用。"""
    return [name for name in names if (trait := state.features[name].traits.get(relation)) and (trait.effect, trait.level) == (effect, "confirmed")]


def _needs(due: list[dict], apart: Apart, state) -> list[Need]:
    return [Need(item["count"], _able(apart.names, state, item["relation"], item["effect"]), bool(item.get("shared"))) for item in due]


def recount(due: list[dict], apart: Apart, state) -> None:
    """约定同一类作用要几个的，可以互换的只算一个。从全部合格的方案里数，不只看分到名下的那几份。

    比原来缺得更多的，改写 have 和 short，写明哪几组可以互换（same）。凑不凑得够要看说不清的几对的，写明是哪几对（unclear）。
    """
    needs = _needs(due, apart, state)
    shares = apart.share(needs)
    for item, need, mine in zip(due, needs, shares):
        if need.count - len(mine) > item["short"]:
            item.update(have=mine, short=need.count - len(mine), same=apart.same(need.options))
    sure = [need._replace(count=len(mine)) for need, mine in zip(needs, shares)]
    if apart.surely(sure):
        return
    doubtful = [n for n, need in enumerate(sure) if need.count > 1 and not apart.surely([need])] or [n for n, need in enumerate(sure) if need.count > 1]
    for n in doubtful:
        if not due[n]["short"]:
            due[n]["unclear"] = [list(pair) for pair in apart.unsure if set(pair) <= set(needs[n].options)]


def handed(due: list[dict], apart: Apart, state) -> dict | None:
    """约定的各类作用由哪几份来抵，这几份彼此是不是实质不同。

    约定几个不同的（distinct）数的是全部合格方案，不等于抵约定的这几份也彼此不同，所以另说。
    有一组两两确实不同的就给出它，没有的给出现在抵着的几份，写明哪几对说不清、哪几对可以互换。
    """
    if any(item["short"] for item in due) or sum(item["count"] for item in due) < 2:
        return None
    if group := apart.together(_needs(due, apart, state)):
        return {"candidates": group, "apart": True}
    group = sorted({name for item in due for name in item["have"]})
    pairs = [list(pair) for pair in combinations(group, 2) if not apart.clear(*pair)]
    return {"candidates": group, "apart": False, "unclear": pairs}


def between(apart: Apart, features, clash) -> list[dict]:
    """合格的方案两两之间：interchangeable 可互换，complementary 互补，conflict 不能同时采用，different 有差别，unknown 说不清。

    按双向替换算：去掉其中一份，另一份给不了的确证作用写进 gives，已列关系之外的也算，双方都做到的不算。各有对方给不了的，又核过可以同时采用，才算互补，只有一方多出的算有差别。
    clash 是主责核过的哪几对不能同时采用，没有核过为空。
    """
    held = {item.candidate: item for item in features if item.candidate in apart.names}
    gives: dict[tuple, dict[str, list[str]]] = {}
    for item in cie.compare(list(held.values())).assessments:
        if (item.result, item.level) == ("different", "confirmed"):
            for name in item.pair:
                if (trait := held[name].traits[item.relation]).effect != ABSENT:
                    gives.setdefault(tuple(sorted(item.pair)), {}).setdefault(name, []).append(trait.text or trait.effect)
    found = []
    for a, b in combinations(apart.names, 2):
        key, mine = f"{a}、{b}", gives.get((a, b), {})
        mine |= {name: [*mine.get(name, []), f"新关系：{new.effect}"] for name, other in ((a, b), (b, a))
                 if (new := held[name].discovery) and new.level == "confirmed" and apart.novel and apart.novel.shares(name, other) is False}
        told = {"pair": [a, b], **({"gives": mine} if mine else {})}
        if apart.groups[a] == apart.groups[b]:
            found.append({**told, "relation": "interchangeable", "why": "主责确认用于这份委托时可以互换"})
        elif clash and key in clash.pairs:
            found.append({**told, "relation": "conflict", "why": f"不能同时采用：{clash.pairs[key]}"})
        elif not apart.clear(a, b):
            found.append({**told, "relation": "unknown", "why": "是不是实质不同还说不清，两份都保留"})
        elif len(mine) < 2:
            found.append({**told, "relation": "different", "why": "只有一方多出作用" if mine else "主责判定不能互换"})
        elif clash is None or key in clash.unsure:
            found.append({**told, "relation": "different", "why": "各有对方给不了的作用，能不能同时采用还" + ("没有核" if clash is None else "说不清")})
        else:
            found.append({**told, "relation": "complementary", "why": "各有对方给不了的作用，可以同时采用"})
    return found


def alone(name: str, features: dict, verdicts: dict, novel: cie.Novel | None) -> list[str]:
    """只有这一份确证做到、别的合格方案都没有的作用。放弃它，就少了这些。"""
    others = [item for other, item in features.items() if other != name and other in verdicts and verdicts[other].verdict == "qualified"]
    found = [
        trait.text or trait.effect for key, trait in sorted(features[name].traits.items())
        if trait.level == "confirmed" and trait.effect not in (ABSENT, UNKNOWN) and all(other.traits[key].effect != trait.effect for other in others)]
    new = features[name].discovery
    if new and new.level == "confirmed" and all(novel and novel.shares(name, other.candidate) is False for other in others):
        found.append(f"新关系：{new.effect}")
    return found


def standing(features: dict, verdicts: dict, novel, due, before: tuple[str, ...]) -> list[dict]:
    """每份方案的四种依据分开列，不合成一个分数：做得好不好、新在哪里、对上约定的哪一项、放弃它会少什么。before 是新不新和以前哪几次比过。"""
    lines = []
    for name, verdict in sorted(verdicts.items()):
        new, held = features[name].discovery, {(key, trait.effect) for key, trait in features[name].traits.items() if trait.level == "confirmed"}
        lines.append({
            "candidate": name, "quality": {"verdict": verdict.verdict, "basis": verdict.basis},
            "novelty": {"beyond": f"{new.relation}，{new.effect}" if new else None, "proven": bool(new) and new.level == "confirmed",
                        "compared": f"与以前的 {'、'.join(before)} 和这一批比过" if before else "只和这一批比过，以前有没有做过未知"},
            "use": [f"{item['relation']}={item['effect']}" for item in due if (item["relation"], item["effect"]) in held],
            "only": alone(name, features, verdicts, novel)})
    return lines


def unsettled(matrix, state, apart: Apart, due, required, pairs, only=None) -> dict[str, str]:
    """有几对说不清能不能互换：为什么，怎样核清。作用没有确证的不一定核得清，另写怎样再补一份。"""
    said, steps = "、".join(f"{a} 与 {b}" for a, b in pairs), []
    if waiting := [pair for pair in map(tuple, pairs) if pair in apart.swaps.open]:
        steps.append(f"执行 deliver，答完 {'、'.join(f'{a} 与 {b}' for a, b in waiting)} 能不能互换")
    if vague := [key for pair in map(tuple, pairs) if pair not in apart.swaps.open for key in apart.swaps.asked.get(pair, ())]:
        steps.append(f"看清以后用 deliver --reviews 更正互换判断 {'、'.join(vague)}")
    if blind := [pair for pair in map(tuple, pairs) if pair not in apart.swaps.open and pair not in apart.swaps.asked]:
        steps.append(f"{'、'.join(f'{a} 与 {b}' for a, b in blind)} 的作用还没有都确证，执行 deliver，照 actions 核。核不清的另补一份：{refill(matrix, state, apart, due, required, 1, only, blind)}")
    return {"why": f"{said} 是不是实质不同还说不清", "next": "。".join(steps)}


def refill(matrix, state, apart: Apart, due, required, count: int, only=None, doubtful=()) -> str:
    """怎样再补 count 份。only 是只补这一类作用，不写就优先补还没有合格方案的作用。doubtful 是说不清同不同的几对。

    已经够数的作用，接续时不会再补。因为可以互换或说不清才不够的，接续时只带其中一份，缺口就露出来了，才补得了。
    必保任务只有那一份方案的，不能不带。这样还露不出缺口的，接续补不了。
    """
    same = {item.id: item.same_as or item.id for item in matrix.relations}
    ways = sorted((bool(use.opens), way.priority) + ((same.get(aim.relation, aim.relation), aim.effect),)
                  for way in cie.usable(matrix).search_directions for use in way.operators for aim in use.fills)
    has = {(key, trait.effect) for name in apart.names for key, trait in state.features[name].traits.items()}
    aims = [only] if only else sorted(dict.fromkeys(aim for *_, aim in ways), key=lambda aim: aim in has)
    every, extra = {name: state.tasks[place.task_id] for place in state.progress.values() for name in place.candidates}, set()

    def kept_all(gone: set[str]) -> bool:
        return sum(cie.met(matrix, required, [task for name, task in every.items() if name not in gone])) == sum(cie.met(matrix, required, list(every.values())))
    for group in (*apart.same(), *doubtful):
        for name in reversed(group):
            if len(set(group) - extra) > 1 and name not in extra and kept_all({*extra, name}):
                extra.add(name)
    for spare in (set(), extra) if extra else (set(),):
        kept = [name for name in apart.names if name not in spare]
        room = {(item.relation, item.effect): item.count - len(_able(kept, state, item.relation, item.effect)) if spare else item.short for item in due}
        picked = []
        for turn in range(count):
            picked += [aim for aim in aims if turn < room.get(aim, count)][:count - len(picked)]
        if len(picked) == count:
            only_these = "".join(f" --candidate {name}" for name in every if name not in spare) if spare else ""
            told = "接续时可以互换或说不清的只带一份，" if spare else ""
            return f"{told}用 extend{only_these}{''.join(f' --fill {relation}={effect}' for relation, effect in picked)} 补，每补一个占一次机会，仍在授权和余额之内"
    return "接续补不了，另开一次运行，把 opportunities 写大"


def lacking(wanted: int, matrix, state, apart: Apart, due, required, done: bool) -> dict | None:
    """约定至少几个实质不同的合格方案，现在还差什么。够了为空。"""
    most, told = apart.most(), {"kind": "distinct", "what": f"至少 {wanted} 个实质不同的合格方案", "count": wanted}
    if most >= wanted:
        return None if apart.surely([Need(wanted, apart.names)]) else {**told, **unsettled(matrix, state, apart, due, required, apart.unsure)}
    placed = [name for place in state.progress.values() for name in place.candidates]
    unjudged = [name for name in placed if name not in state.verdicts]
    coming = sum(place.state not in ("returned", "stopped", "abandoned") for place in state.progress.values())
    merged = "，".join(f"{'、'.join(group)} 已确认可以互换，只算一个" for group in apart.same())
    why = f"现在合格且实质不同的最多 {most} 个" + (f"：{merged}" if merged else "")
    if (limit := most + len(unjudged) + coming) < wanted and (coming or unjudged):
        why += f"。这次计划全部做完也最多 {limit} 个，不会自动加机会"
    if not done:
        step = "先照各位置的 next 把这次运行做完，不够再接续"
    elif unjudged:
        step = "先执行 deliver，把还没有判的方案判完，不够再接续"
    else:
        step = refill(matrix, state, apart, due, required, wanted - most)
    return {**told, "short": wanted - most, "why": why, "next": step}
