"""合格的方案里，实质不同的有几个。约定几个不同的、约定同一类作用要两个以上的，和数量说明，都从这里数。

两份至少在一项关系上确证不同，或有一处新关系确证只有一方做到，或主责判定不能互换，才算不同。只是有没有报新关系，不算。已确认可以互换的算一个。其余都是说不清，既不当成不同，也不当成相同。
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations

import cie
from contracts.review import ABSENT, UNKNOWN


@dataclass(frozen=True)
class Swaps:
    """已有的互换判断。answers 是一对方案在各交付方向上的回答，asked 是同一对的问题编号，open 是还没有回答的几对。"""

    answers: dict[tuple[str, str], tuple[str, ...]]
    asked: dict[tuple[str, str], tuple[str, ...]]
    open: frozenset[tuple[str, str]]


class Apart:
    """合格的方案里，哪几对已确认可以互换（swap），哪几对说不清（vague），其余都确实不同。都是一对一对的，不传递。

    minor 是委托写明只在这几项关系上不同不算不同的。只差在这上面的几对，主责判定不能互换才算不同。
    features 和 verdicts 是现在的特征与合格判断，novel 是各份在已列关系之外的比较。
    """

    def __init__(self, features, verdicts, swaps: Swaps, novel: cie.Novel | None = None, minor=()):
        self.names, self.swaps, self.novel = sorted(item.candidate for item in verdicts if item.verdict == "qualified"), swaps, novel
        self.swap: dict[str, set[str]] = {name: set() for name in self.names}
        self.vague: dict[str, set[str]] = {name: set() for name in self.names}
        sure, fresh = cie.unlike([item for item in features if item.candidate in self.swap], minor), bool(novel and novel.found)
        for at, a in enumerate(self.names):
            for b in self.names[at + 1:]:
                if b in sure[a]:
                    continue
                given, new = swaps.answers.get((a, b), ()), fresh and novel.pair(a, b)
                if new == "different" or "rejected" in given:
                    continue
                kind = self.vague if new == "unknown" or not given or set(given) != {"confirmed"} else self.swap
                kind[a].add(b)
                kind[b].add(a)

    @property
    def unsure(self) -> list[tuple[str, str]]:
        """说不清的几对。"""
        return [(a, b) for a in self.names for b in sorted(self.vague[a]) if a < b]

    def most(self) -> int:
        """说不清的都算不同，最多有几个。"""
        return cie.largest(self.names, self.swap).most

    def least(self) -> list[str]:
        """已经能证明两两不同的一组，就是现在拿得出手的数目。"""
        return cie.largest(self.names, self._doubt()).members

    def exact(self) -> int | None:
        """下界和上界不相等就是未知。"""
        least = len(self.least())
        return least if least == self.most() else None

    def _doubt(self) -> dict[str, set[str]]:
        """不能当成确实不同的：可以互换的，和说不清的。"""
        return {name: self.swap[name] | self.vague[name] for name in self.names}

    def same(self, names=None) -> list[list[str]]:
        """已确认可以互换的各组，组内两两都确认过。names 限定只看哪些方案。甲乙、乙丙可以互换而甲丙不是的，写成两组。"""
        within, groups = [name for name in self.names if names is None or name in names], []
        for a in within:
            for b in (b for b in within if b > a and b in self.swap[a]):
                if not any({a, b} <= {*group} for group in groups):
                    group = [a, b]
                    group += [name for name in within if name not in group and self.swap[name] >= {*group}]
                    groups.append(sorted(group))
        return groups

    def clear(self, a: str, b: str) -> bool:
        """确实不同。"""
        return a != b and b not in self.swap[a] and b not in self.vague[a]

    def surely(self, needs: list[cie.Need]) -> bool:
        """只认确实不同的，能不能把各项都凑够。同一项里的彼此不同，要独占的那一份不再抵别的。"""
        return cie.allot(needs, self._doubt()).total == sum(need.count for need in needs)


def _able(names, state, relation: str, effect: str) -> list[str]:
    """哪几份确证做到了这一类作用。"""
    return [name for name in names if (trait := state.features[name].traits.get(relation)) and (trait.effect, trait.level) == (effect, "confirmed")]


def _needs(due: list[dict], apart: Apart, state) -> list[cie.Need]:
    return [cie.Need(item["count"], _able(apart.names, state, item["relation"], item["effect"]), bool(item.get("shared"))) for item in due]


def recount(due: list[dict], apart: Apart, state, whole: bool) -> dict | None:
    """约定的各类作用由哪几份抵、还缺几份，数目和作证的方案都出自同一种分法，照着写明的几份代回去，每一项都成立。

    同一项里可以互换的只算一个，从全部合格的方案里分，不只看原来分到名下的那几份。互换让缺口变大的，写明哪几组可以互换（same）。凑不凑得够要看说不清的几对的，写明是哪几对（unclear）。
    whole 是委托还约定了几个不同的（distinct）。那个数的是全部合格方案，不等于抵约定的这几份也彼此不同，所以另外返回：
    有一组两两确实不同、又把各项都凑够的就由它抵，没有的给出现在抵着的几份，写明哪几对说不清或可以互换。
    """
    if not due:
        return None
    needs, counts = _needs(due, apart, state), [item["count"] for item in due]
    group = cie.together(apart.names, needs, apart._doubt()) if whole and sum(counts) > 1 else None
    if group and group.given:
        _written(due, group.given)
        return {"candidates": sorted({name for mine in group.given for name in mine}), "apart": True}
    proved = cie.allot(needs, apart._doubt())
    if proved.total == sum(counts):
        _written(due, proved.given)
    else:
        loose = cie.allot(needs, apart.swap)
        before = [item["short"] for item in due]
        _written(due, loose.given)
        for item, need, was in zip(due, needs, before):
            if item["short"] > was and (same := apart.same(need.options)):
                item["same"] = same
            if item["short"] and loose.most > loose.total:
                item["maybe"] = loose.most - loose.total
        filled = [need._replace(count=len(mine)) for need, mine in zip(needs, loose.given)]
        if not apart.surely(filled):
            doubtful = [n for n, need in enumerate(filled) if need.count > 1 and not apart.surely([need])] or [n for n, need in enumerate(filled) if need.count > 1]
            for n in doubtful:
                if not due[n]["short"]:
                    due[n]["unclear"] = [list(pair) for pair in combinations(sorted(needs[n].options), 2) if pair[1] in apart.vague[pair[0]]]
    if group is None or any(item["short"] for item in due):
        return None
    mine = sorted({name for item in due for name in item["have"]})
    return {"candidates": mine, "apart": False, "unclear": [list(pair) for pair in combinations(mine, 2) if not apart.clear(*pair)]}


def leading(due: list[dict], apart: Apart, state, count: int, keep=(), skip=()) -> list[str]:
    """清单只列得下 count 份时先列哪几份：用户要留的在前，再是抵约定作用的，再是能与它们凑成两两确实不同的。凑不齐也照现有最好的给。skip 是这次不列的。"""
    names, needs = [name for name in apart.names if name not in skip], _needs(due, apart, state)
    group = cie.together(names, [need._replace(options=[name for name in need.options if name in names]) for need in needs], apart._doubt(), must=[name for name in keep if name in names], least=count)
    more = [*(name for mine in group.given for name in mine), *group.members] if group.given is not None else [*(name for item in due for name in item["have"]), *apart.least()]
    return [name for name in dict.fromkeys([*keep, *more]) if name not in skip][:count]


def _written(due: list[dict], given) -> None:
    for item, mine in zip(due, given):
        item.update(have=sorted(mine), short=item["count"] - len(mine))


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
        if b in apart.swap[a]:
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


def lacking(wanted: int, matrix, state, apart: Apart, due, required, done: bool, rule: str = "least") -> dict | None:
    """约定几个实质不同的合格方案，现在还差什么。够了为空。rule 是这个数怎么算，只说了大概的照报实数，够不够由用户定。"""
    most, told = apart.most(), {"kind": "distinct", "what": f"{cie.RULES[rule]} {wanted} 个实质不同的合格方案", "count": wanted}
    if most >= wanted:
        return None if len(apart.least()) >= wanted else {**told, **unsettled(matrix, state, apart, due, required, apart.unsure)}
    placed = [name for place in state.progress.values() for name in place.candidates]
    unjudged = [name for name in placed if name not in state.verdicts]
    coming = sum(place.state not in ("returned", "stopped", "abandoned") for place in state.progress.values())
    merged = "，".join(f"{'、'.join(group)} 已确认可以互换，只算一个" for group in apart.same())
    why = f"现在合格且实质不同的最多 {most} 个" + (f"：{merged}" if merged else "")
    if (limit := most + len(unjudged) + coming) < wanted and (coming or unjudged):
        why += f"。这次计划全部做完也最多 {limit} 个，不会自动加机会"
    if rule == "about":
        why += "。委托只说了一个大概的数目，现在这些够不够由你定，不自动补做"
    if not done:
        step = "先照各位置的 next 把这次运行做完，不够再接续"
    elif unjudged:
        step = "先执行 deliver，把还没有判的方案判完，不够再接续"
    else:
        step = refill(matrix, state, apart, due, required, wanted - most)
    return {**told, "short": wanted - most, "why": why, "next": step}
