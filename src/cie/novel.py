"""已列关系之外的新关系：这一批里谁和谁是同一处，别的几份有没有也做到。

观察时只问每一份自己有没有，没有报的不等于没有，报了的也可能是同一处换了说法。所以有新关系时，请主责把合格的几份放在一起核一次。
只凭发现的标记、编号和名字，既不判不同，也不判相同。没有核过、说不清、图还证明不了的，都是未知。
"""

from __future__ import annotations

from itertools import combinations

from cie.questions import Answers, question
from contracts.codec import ContractError, digest
from contracts.review import Echo, Feature, Verdict
from contracts.search import DeliveryDirection, SearchSpec

NEW = "N-"


class Novel:
    """groups 是方向编号 → 同一处新关系的几份。一处一个方向，与已列的方向同样择优。"""

    def __init__(self, spec: SearchSpec, features: dict[str, Feature], verdicts: dict[str, Verdict], echoes: tuple[Echo, ...]):
        names = sorted(name for name, item in verdicts.items() if item.verdict == "qualified")
        self.found = {name: item.discovery for name, item in sorted(features.items()) if item.discovery}
        self.names, owners = names, [name for name in names if name in self.found and not self.found[name].lack]
        asked = _echo(spec, owners, names, features) if owners and len(names) > 1 else None
        self.answers = Answers(spec.lead, echoes)
        self.asked, self.told = asked and asked.id, asked and self.answers.get(asked)
        if self.told:
            _check(self.told, owners, names)
        self.pending = bool(asked and not self.told)
        joined = {name: {name} for name in self.found}
        for a, b in combinations(owners, 2):
            # 甲那处乙也做到，乙那处甲也做到，才是同一处。只有一边的，是两处，其中一份两处都有。
            if self.shares(a, b) and self.shares(b, a):
                whole = joined[a] | joined[b]
                joined.update(dict.fromkeys(whole, whole))
        self.groups: dict[str, tuple[str, ...]] = {}
        for group in sorted({tuple(sorted(group)) for group in joined.values()}):
            key = min(self.found[name].id for name in group)
            self.groups[key if key not in self.groups else f"{key}-{group[0]}"] = group

    def shares(self, owner: str, other: str) -> bool | None:
        """owner 的那处新关系，other 是不是也做到了。"""
        if not self.told or owner not in self.told.also and self.found[owner].lack or other in self.told.unsure.get(owner, ()):
            return None
        return other in self.told.also.get(owner, ())

    def pair(self, a: str, b: str) -> str | None:
        """两份在已列关系之外的比较。都没有新关系为空，same 是各处双方都做到，different 是至少一处确证只有一方做到。"""
        seen = [(self.found[one], self.shares(one, two)) for one, two in ((a, b), (b, a)) if one in self.found]
        if any(found.level == "confirmed" and shared is False for found, shared in seen):
            return "different"
        if any(found.level != "confirmed" or not shared for found, shared in seen):
            return "unknown"
        return "same" if seen else None

    def direction(self, key: str, level: str) -> DeliveryDirection:
        return direction(key, level, self.found[self.groups[key][0]].relation)

    def members(self, key: str) -> tuple[list[str], dict[str, str]]:
        """归入这一处的几份，和还不能归入的及原因。"""
        group, held = self.groups[key], {}
        if lack := next((self.found[name].lack for name in group if self.found[name].lack), None):
            return [], {name: f"归属待核：这处新关系{lack}" for name in group}
        members = list(group)
        for name in self.names if self.told else ():
            if name in group:
                continue
            shared = {self.shares(owner, name) for owner in group}
            if shared == {True}:
                members.append(name)
            elif shared != {False}:
                held[name] = "归属待核：是不是也做到这处新关系，还说不清"
        return sorted(members), held


def direction(key: str, level: str, relation: str | None = None) -> DeliveryDirection:
    """一处新关系的展示方向，只在本次使用。它在哪一层都不再细分，编号和依据不随所看的层级变。"""
    return DeliveryDirection(key, level, (), label=f"已列关系之外的新发现：{relation}" if relation else None)


def _echo(spec: SearchSpec, owners: list[str], names: list[str], features: dict[str, Feature]):
    lines = "；".join(
        f"{name} 的这一处是“{found.relation}”，作用于{found.subject}，{found.effect}" for name in owners if (found := features[name].discovery))
    text = (
        f"下面 {len(names)} 份方案里，有的靠已列关系之外的新关系成立：{lines}。逐处核别的几份有没有也做到：作用的对象和实际起的作用相同就算，叫法、说法和做法不同也算。"
        "当时没有报的不等于没有，要重新看方案和图。also 写也做到的几份，unsure 写说不清的几份，其余的就是确实没有做到")
    return question("echo", "、".join(names), text, spec, {
        name: [features[name].discovery, [[item.view, item.ref, item.flaw] for item in features[name].evidence]] for name in names}, owners)


def _check(told: Echo, owners: list[str], names: list[str]) -> None:
    for said in (told.also, told.unsure):
        if not set(said) <= set(owners) or any(not set(others) <= set(names) - {name} or len(set(others)) != len(others) for name, others in said.items()):
            raise ContractError("核新关系的回答须按提出它的方案写别的几份，只写这一批里的编号，不重复，也不写它自己")
    if any(set(told.also.get(name, ())) & set(told.unsure.get(name, ())) for name in owners):
        raise ContractError("同一份既写成也做到，又写成说不清")
