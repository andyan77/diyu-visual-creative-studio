"""C09 组织清单：按主责的合格判断、互换判断和方向内排序分组、限量，说明每个未展示项的原因。

不改主责的次序，不跨方向打分，不触发生成。切层、改限量都从全部候选重新组织。
看图才能判断的方案，主责判定可互换之后还要用户看图确认，才共用一个代表。没有确认就分开展示，清单照常给出。
"""

from __future__ import annotations

from itertools import combinations

from cie.matrix import CanonicalMatrix, frozen
from cie.novel import NEW, Novel, direction as fresh
from cie.observing import alike, assess, fits, grounds
from cie.questions import Answers, answered, question
from contracts.codec import ContractError, parse, text_digest
from contracts.review import (
    ABSENT, UNKNOWN, USER, Confirmation, DeliverResult, DeliveryList, DeliveryPolicy, DirectionView, Echo, Entry, Feature, Held,
    Interchange, Placement, Ranking, Verdict,
)
from contracts.search import OPEN, DeliveryDirection, Question, SearchSpec


@answered(DeliverResult)
def deliver(spec, matrix, features, verdicts, interchanges=(), rankings=(), policy=None, confirmations=(), echoes=()) -> DeliverResult:
    """返回交付清单，或还需要主责作出的互换判断与排序。

    features 与 verdicts 应出自同一次 observe。判断依据的不是所给特征时返回 INVALID_INPUT，并指明候选。
    同一候选给了几份特征或判断时，以最后一份为准。
    """
    spec = parse(SearchSpec, spec)
    rules = frozen(matrix, spec.matrix_ref)
    policy = parse(DeliveryPolicy, {} if policy is None else policy)
    features = {item.candidate: item for item in parse(tuple[Feature, ...], features, "特征")}
    verdicts = {item.candidate: item for item in parse(tuple[Verdict, ...], verdicts, "合格判断")}
    if set(features) != set(verdicts):
        raise ContractError(f"缺少特征或合格判断：{'、'.join(sorted(set(features) ^ set(verdicts)))}")
    for name, item in features.items():
        if set(item.traits) != set(rules.key_relations):
            raise ContractError(f"候选 {name} 的特征没有恰好覆盖全部关键关系")
    stale = sorted(name for name, item in verdicts.items() if not fits(item, features[name]))
    if stale:
        raise ContractError(f"候选 {'、'.join(stale)} 的合格判断依据的不是当前特征，请重新 observe 取得判断")
    swaps = Answers(spec.lead, parse(tuple[Interchange, ...], interchanges, "互换判断"))
    ranks = Answers(spec.lead, parse(tuple[Ranking, ...], rankings, "排序"))
    merges = Answers(None, parse(tuple[Confirmation, ...], confirmations, "用户确认"))

    tops, held, covered = {}, {}, set()
    novel = Novel(spec, features, verdicts, parse(tuple[Echo, ...], echoes, "新关系的核对"))
    # 同一处新关系还没有核出来时，先问已列的各方向，不必等。
    directions = _directions(rules, policy, [] if novel.pending else [novel.direction(key, rules.levels[0]) for key in novel.groups], not features or novel.pending)
    for direction in directions:
        members, held[direction.id] = _members(rules, direction, features, verdicts, novel)
        covered |= {*members, *held[direction.id]}
        eligible = [name for name in members if verdicts[name].verdict == "qualified"]
        joined = _joined(spec, direction, eligible, features, swaps, merges, novel)
        ranking = ranks.get(_ranking(spec, direction, eligible, features)) if eligible else None
        tops[direction.id] = _top(direction, eligible, joined, ranking, policy, held[direction.id]) if ranking else []
    needs, used = (*novel.answers.needs, *swaps.needs, *ranks.needs), (*novel.answers.used, *swaps.used, *ranks.used, *merges.used)
    if needs:
        return DeliverResult("NEEDS", needs=needs, used=used)
    entries = _fill(directions, tops, held, policy)
    shown = {entry.candidate for entry in entries}
    return DeliverResult("OK", DeliveryList(
        policy, entries,
        tuple(
            DirectionView(
                d.id, d.level, tuple(name for name, _ in tops[d.id] if name in shown),
                tuple(Held(name, reason) for name, reason in sorted(held[d.id].items())), None if d.id in rules.delivery else d.label,
            ) for d in directions
        ),
        tuple(Held(name, "不涉及所列的任何交付方向") for name in sorted(set(features) - covered)),
    ), used=used, offers=merges.needs)


# 只因名额没有展示的，原因都以这两句之一开头。
OVER_TOP, OVER_TOTAL = "排在每方向最多", "整份清单最多"
HANDED = "以前交过，这次要换一批"


def _order(policy: DeliveryPolicy, names) -> list[str]:
    """同级次序由记录的展示种子决定，与输入次序和 ID 大小无关。"""
    return sorted(names, key=lambda name: text_digest(f"delivery:{policy.seed}:{name}"))


def _directions(rules: CanonicalMatrix, policy: DeliveryPolicy, new: list[DeliveryDirection], unsettled: bool) -> list[DeliveryDirection]:
    """该层的方向，加上没有更细划分的上层方向。指定上级方向时展开到该层。

    new 是矩阵外的新关系，一处一个，只在本次使用，与已列的各方向一起按展示种子排次序，不固定压后，也不保送。指定 OPEN 就是全部各处。
    unsettled 为真时还不知道有哪几处，点名的先不核。
    """
    known = rules.delivery
    if not known:
        raise ContractError("矩阵没有声明交付方向，不能组织清单")
    if 0 in (policy.top, policy.total):
        raise ContractError("每方向上限和总限至少为 1")
    levels = rules.levels
    if policy.level not in levels:
        raise ContractError(f"矩阵没有层级 {policy.level}，可用 {'、'.join(levels)}")

    def path(item: DeliveryDirection) -> list[str]:
        return [item.id, *(path(known[item.parent]) if item.parent else [])]

    split = {name for item in known.values() if item.level <= policy.level for name in path(item)[1:]}
    found = {key: path(item) for key, item in known.items() if item.level <= policy.level and key not in split}
    if not policy.directions:
        every = {**{key: known[key] for key in found}, **{item.id: item for item in new}}
        return [every[key] for key in _order(policy, every)]
    known, chosen, lost = {**known, **{item.id: item for item in new}}, [], []
    for wanted in policy.directions:
        if wanted not in rules.delivery and wanted != OPEN and not wanted.startswith(NEW):
            pass
        elif mine := [key for key in _order(policy, [item.id for item in new]) if wanted in (OPEN, key)]:
            chosen += [key for key in mine if key not in chosen]
            continue
        elif wanted not in rules.delivery:
            if not unsettled:
                raise ContractError("这一批没有已列关系之外的新发现" if wanted == OPEN else f"这一批没有新发现 {wanted}")
            continue
        inside = [key for key in _order(policy, found) if wanted in found[key]]
        if not inside and wanted in rules.aside.delivery:
            # 其余点名的照样打开，这一个的缺口由计划里的隔离说明写出。
            lost.append(f"交付方向 {wanted} 这次用不了：{rules.aside.delivery[wanted]}")
            continue
        if not inside:
            raise ContractError(f"层级 {policy.level} 下没有方向 {wanted}，可用 {'、'.join(sorted(found))}")
        chosen += [key for key in inside if key not in chosen]
    if lost and not chosen:
        raise ContractError("；".join(lost))
    return [known[key] for key in chosen]


def _members(rules, direction, features, verdicts, novel: Novel) -> tuple[list[str], dict[str, str]]:
    """按实际作用归属，与来自哪项任务无关。返回归入的候选，和不参加排序的候选及原因。"""
    members, held = [], {}
    if direction.id not in rules.delivery:
        members, held = novel.members(direction.id)
        return members, held | {name: _unfit(verdicts[name]) for name in members if verdicts[name].verdict != "qualified"}
    for name, item in sorted(features.items()):
        effects = {key: item.traits[key].effect for key in direction.relations}
        sound = {found.view for found in item.evidence if not found.flaw}
        blind = [key for key, effect in effects.items() if effect != ABSENT and not set(rules.relations[key].views) <= sound]
        if blind:
            views = [rules.views[view].label or view for view in rules.views_of(blind) if view not in sound]
            held[name] = f"归属待核：{'、'.join(blind)} 还缺合格的图（{'、'.join(views)}）"
        elif any(effect not in (UNKNOWN, ABSENT) for effect in effects.values()):
            members.append(name)
            if verdicts[name].verdict != "qualified":
                held[name] = _unfit(verdicts[name])
        elif UNKNOWN in effects.values():
            held[name] = f"归属待核：{'、'.join(k for k, effect in effects.items() if effect == UNKNOWN)} 看不清"
    return members, held


def _unfit(verdict: Verdict) -> str:
    return f"{'未达底线' if verdict.verdict == 'rejected' else '待核'}：{verdict.basis}"


def _joined(spec, direction, eligible, features, swaps: Answers, merges: Answers, novel: Novel) -> dict[str, tuple[str, ...]]:
    """候选 → 可以共用一个展示代表的全组。只有同向成员才问能否互换，组内必须两两确认，否则整组都不合并。

    有图的一组还要用户看图确认，按组只问一次。
    """
    links, kinds = {name: {name} for name in eligible}, {}
    for name in eligible:
        # 各项关系的作用有一处不同，就不会是同向成员，不必逐对展开。
        kinds.setdefault(tuple(sorted((key, trait.effect) for key, trait in features[name].traits.items() if key not in spec.minor)), []).append(name)
    order = {name: at for at, name in enumerate(eligible)}
    for a, b in sorted((pair for mine in kinds.values() for pair in combinations(mine, 2)), key=lambda pair: (order[pair[0]], order[pair[1]])):
        if not alike(features[a], features[b], new := novel.pair(a, b), spec.minor):
            continue
        only = [key for key in spec.minor if key in features[a].traits and assess(features[a], features[b], key).result == "different"]
        # 没有图时双方作用相同，写一方即可。有图或有新关系时，双方的各自成为依据。
        basis = {name: grounds(features[name]) for name in (a, b) if name == a or new or spec.minor or features[name].evidence}
        answer = swaps.get(question("interchange", f"{direction.id}:{a}:{b}", (
            f"在交付方向 {direction.label or direction.id} 上，候选 {a} 与 {b} {f"只在 {'、'.join(only)} 上不同，其余作用相同，委托写明只在这些上不同不算不同" if only else "作用相同"}{"，已列关系之外的那一处也都做到了" if new else ""}。用于这份委托时能否互换，"
            "即条件相容，且都没有独立价值或必须保留的差异？"), spec, _premise(direction, basis), a, b))
        if answer and answer.answer == "confirmed":
            links[a].add(b)
            links[b].add(a)
    groups = {}

    def agreed(group: tuple[str, ...]) -> bool:
        if len(group) == 1 or not any(features[name].evidence for name in group):
            return True
        answer = merges.get(_merging(spec, direction, group, features))
        return answer is not None and answer.answer == "confirmed"

    for name in eligible:
        reach, queue = {name}, [name]
        while queue:
            more = links[queue.pop()] - reach
            reach |= more
            queue += more
        whole = all(links[member] == reach for member in reach)
        groups[name] = tuple(sorted(reach)) if whole and agreed(tuple(sorted(reach))) else (name,)
    return groups


def _merging(spec, direction, group: tuple[str, ...], features) -> Question:
    return question("merge", f"{direction.id}:{'+'.join(group)}", (
        f"在交付方向 {direction.label or direction.id} 上，主责判定 {'、'.join(group)} 用于这份委托时可以互换。"
        "看过原图后，是否同意只展示其中最推荐的一个，其余收在它下面？不回答就分开展示"),
        spec, _premise(direction, {name: grounds(features[name]) for name in group}), *group, by=USER)


def merging(spec, matrix, asked, features) -> bool:
    """请用户确认的这一组合并，按现在的特征重新问，还是不是同一个问题。作用或图有一处变了、打不开，就不是。"""
    spec, asked, features = parse(SearchSpec, spec), parse(Question, asked), {item.candidate: item for item in features}
    (key, *_), group, rules = asked.subject.partition(":"), asked.materials[2:], frozen(matrix, spec.matrix_ref)
    direction = rules.delivery.get(key) or (fresh(key, rules.levels[0]) if key.startswith(NEW) else None)
    return bool(direction) and set(group) <= set(features) and _merging(spec, direction, group, features).id == asked.id


def _premise(direction: DeliveryDirection, found: dict) -> list:
    """回答所依据的方向，和候选的全部实际作用与图。任何一项更正后都是新问题，旧答案不再沿用。"""
    return [direction.id, direction.level, direction.relations, found]


def _ranking(spec, direction, eligible, features):
    return question("ranking", direction.id, (
        f"在交付方向 {direction.label or direction.id} 上，把合格候选 {'、'.join(eligible)} 从最推荐开始排序，"
        "可以并列。不推荐的不列入 order。只比用在这份委托里好不好、有没有别的几份给不了的，少见不加分也不减分，常见也一样。"
        "每个候选都在 reasons 写明推荐或不推荐的理由"),
        spec, _premise(direction, {name: grounds(features[name]) for name in eligible}), *eligible)


def _top(direction, eligible, joined, ranking: Ranking, policy, held) -> list[tuple[str, Placement]]:
    """按主责次序取前几名，其余写明原因。组内排在最前的一个作代表。"""
    where, ordered = f"{direction.id} 的排序", [name for tier in ranking.order for name in tier]
    if len(set(ordered)) != len(ordered) or not set(ordered) <= set(eligible):
        raise ContractError(f"{where}有重复，或含有不合格、不属于该方向的候选")
    if set(ranking.reasons) != set(eligible):
        wrong = sorted(set(ranking.reasons) ^ set(eligible))
        raise ContractError(f"{where}须为每个合格候选写明理由，多出或漏掉：{'、'.join(wrong)}")
    for name in set(eligible) - set(ordered):
        held[name] = f"主责未推荐：{ranking.reasons[name]}"
    picks, done = [], set()
    for rank, tier in enumerate(ranking.order, 1):
        for name in _order(policy, tier):
            if name in done:
                continue
            others = tuple(other for other in joined[name] if other != name and other in ordered)
            done |= {name, *others}
            if stay := [item for item in (name, *others) if item in policy.keep]:
                # 用户点名留下的，各列各的。同组交过的不再列，没有交过的仍由第一个代表。
                rest = tuple(item for item in (name, *others) if item not in stay)
                held.update({item: HANDED if item in policy.skip else f"与 {stay[0]} 可互换，由它代表" for item in rest})
                picks += [(item, Placement(
                    direction.id, rank, ranking.reasons[item], ranking.by, ranking.stand_in, () if at else tuple(other for other in rest if other not in policy.skip), ranking.model))
                    for at, item in enumerate(stay)]
                continue
            if gone := next((item for item in (name, *others) if item in policy.skip), None):
                held.update({item: HANDED if item in policy.skip else f"与以前交过的 {gone} 可互换，不算新的" for item in (name, *others)})
                continue
            held.update({other: f"与 {name} 可互换，由它代表" for other in others})
            if policy.top is None or len(picks) < policy.top:
                picks.append((name, Placement(
                    direction.id, rank, ranking.reasons[name], ranking.by, ranking.stand_in, others, ranking.model)))
            else:
                held[name] = f"{OVER_TOP} {policy.top} 个之外：{ranking.reasons[name]}"
    return picks


def _fill(directions, tops, held, policy) -> tuple[Entry, ...]:
    """各方向轮流取第一名、第二名，点名先列的（first）先取。同一候选只占一个总名额，已展示的补上全部归属。"""
    entries: dict[str, list[Placement]] = {}
    turns = [(direction, *tops[direction.id][turn]) for turn in range(max(map(len, tops.values()), default=0))
             for direction in directions if turn < len(tops[direction.id])]
    first = {*policy.first}
    for direction, name, placement in sorted(turns, key=lambda item: item[1] not in first):
        if name not in entries and policy.total and len(entries) >= policy.total:
            held[direction.id][name] = f"{OVER_TOTAL} {policy.total} 个，已满"
            continue
        entries.setdefault(name, []).append(placement)
    return tuple(Entry(name, tuple(placements)) for name, placements in entries.items())
