"""C07 搜索状态，C08 下一步建议。

状态是按对象身份记下的事实，覆盖、视图和建议每次都由它重新算出，所以重放不会重复计数。
这里只提建议，不派发，也不改计划。
"""

from __future__ import annotations

import itertools
from dataclasses import fields, replace
from typing import NamedTuple

from cie.allot import Need, Split, allot
from cie.matrix import frozen, reach
from cie.observing import fits, weakest
from cie.questions import answered
from cie.spread import match
from contracts.codec import ContractError, parse
from contracts.review import (
    ABSENT, UNKNOWN, Action, AdvanceResult, Cell, Convergence, Coverage, Due, Event, Gap, Progress, SearchStart, SearchState,
)
from contracts.search import OPEN, Want

ORDER = ("pause", "repair", "stop", "exploit", "explore", "keep")
TRIED = ("full", "partial")
# 同一关系写了几类的任务多时，最多比几种做法。
MOST_WAYS = 256


@answered(AdvanceResult)
def advance(state, event) -> AdvanceResult:
    """收下一个事件，返回新状态、四种覆盖、按作用查看的候选和下一步建议。event 也可以是先后排好的几个，全部收下再算一次，结果与逐个送相同。

    合格判断只在它依据的就是当前特征、且不缺图时采用，否则状态不变，也不报错。先于特征到达的，特征到了须再送一次。
    依据相同的几份判断，以及同一候选的几份特征，都以最后送达的为准，由调用方保证次序。
    """
    state = None if state is None else parse(SearchState, state)
    for item in event if isinstance(event, (list, tuple)) else [event]:
        item = parse(Event, item)
        given = [name.name for name in fields(item) if getattr(item, name.name) is not None]
        if len(given) != 1:
            raise ContractError(f"一个事件只能带一件事，实际是 {'、'.join(given) or '空'}")
        if (state is None) != (given == ["start"]):
            raise ContractError("第一个事件应是 start，且只能有一次")
        state = _start(item.start) if state is None else _update(state, item)
    if state is None:
        raise ContractError("没有给出事件")
    responses = respond(state)
    cells, aligned, promised = _cells(state), align(state, responses), owing(state, state.promised)
    return AdvanceResult(
        "OK", state, _coverage(state, responses, cells), cells, aligned["confirmed"],
        tuple(sorted(_actions(state, responses, cells, aligned), key=lambda a: (ORDER.index(a.kind), a.target, a.reason))),
        due=owing(state), promised=promised, complete=_complete(state, promised),
    )


def _complete(state: SearchState, promised: tuple[Due, ...]) -> bool:
    """答应的是不是都做到了。各入口说的“完成”都从这里取。"""
    return not (state.unplanned or state.gaps or state.doubts or any(item.short for item in promised)) and all(
        place.state == "returned" for place in state.progress.values())


def _start(start: SearchStart) -> SearchState:
    known = {task.id: task for task in start.plan.tasks}
    tasks = {row.task_id: known[row.task_id] for row in (*start.plan.rows, *start.plan.carried)}
    progress = {row.position: Progress(row.position, row.task_id, "unsent") for row in start.plan.carried}
    for row in start.plan.rows:
        for number in range(1, known[row.task_id].outputs + 1):
            position = f"{row.batch}/{row.opportunity}/s{number}"
            progress[position] = Progress(position, row.task_id, "unsent")
    effects = {key: relation.effects for key, relation in frozen(start.matrix, start.plan.matrix_ref).key_relations.items()}
    return SearchState(tasks, effects, progress, mode=start.plan.mode, held=start.plan.held, wanted=start.plan.wanted,
        promised=start.plan.promised, **{"lost" if start.plan.amounts else "unplanned": start.plan.unplanned})


def _update(state: SearchState, event: Event) -> SearchState:
    if item := event.progress:
        planned = state.progress.get(item.position)
        if not planned or planned.task_id != item.task_id:
            raise ContractError(f"位置 {item.position} 与任务 {item.task_id} 不在计划中")
        progress = {**state.progress, item.position: item}
        # 重出或作废后，被替换的候选不再计入。
        current = {name for place in progress.values() for name in place.candidates}
        return replace(
            state, progress=progress, features={k: v for k, v in state.features.items() if k in current},
            verdicts={k: v for k, v in state.verdicts.items() if k in current},
            gaps={k: v for k, v in state.gaps.items() if v.candidate in current},
            doubts={k: v for k, v in state.doubts.items() if k in current},
        )
    item = event.feature or event.verdict or event.gap or event.doubt
    if not any(item.candidate in place.candidates for place in state.progress.values()):
        raise ContractError(f"候选 {item.candidate} 没有对应的返回")
    if event.gap:
        # 缺图或图有问题时没有资格判断可言，补齐并重新看过之前也不再采用。
        return replace(
            state, gaps={**state.gaps, f"{item.candidate}/{item.view}": item},
            verdicts={k: v for k, v in state.verdicts.items() if k != item.candidate})
    if event.doubt:
        # 要守住的锁定待复核时，按它作的合格判断不再采用。
        return replace(
            state, doubts={**state.doubts, item.candidate: item}, verdicts={k: v for k, v in state.verdicts.items() if k != item.candidate})
    if event.verdict:
        waiting = item.candidate in state.doubts or any(gap.candidate == item.candidate for gap in state.gaps.values())
        if waiting or not fits(item, state.features.get(item.candidate)):
            return state
        return replace(state, verdicts={**state.verdicts, item.candidate: item})
    if set(item.traits) != set(state.effects):
        raise ContractError(f"候选 {item.candidate} 的特征没有恰好覆盖全部关键关系")
    features = {**state.features, item.candidate: item}
    # 重新看过图，原先缺的图和图上的问题都以这次为准。还有问题的，随后再送一次。
    return replace(
        state, features=features, verdicts={k: v for k, v in state.verdicts.items() if fits(v, features.get(k))},
        gaps={k: v for k, v in state.gaps.items() if v.candidate != item.candidate})


def respond(state: SearchState) -> dict[str, str]:
    """候选 → 对任务的响应。没有核实送达的，不论主责怎样判都记为未知。"""
    visible = {name for place in state.progress.values() if place.visible for name in place.candidates}
    return {
        key: item.response if key in visible else "unknown" for key, item in state.features.items()
    }


def _cells(state: SearchState) -> tuple[Cell, ...]:
    """每类作用下的候选。其中有文字主张的，整类按文字主张计。"""
    cells = {(key, effect.id): Cell(key, effect.id, effect.text) for key, known in state.effects.items() for effect in known}
    for name, item in sorted(state.features.items()):
        verdict = state.verdicts.get(name)
        group = "pending"
        if verdict and verdict.verdict == "qualified":
            group = "qualified"
        elif verdict and verdict.develop:
            group = "leads"
        elif verdict and verdict.verdict == "rejected":
            group = "rejected"
        for relation, trait in item.traits.items():
            if trait.effect not in (UNKNOWN, ABSENT):
                cell = cells.get((relation, trait.effect)) or Cell(relation, trait.effect, trait.text)
                cells[relation, trait.effect] = replace(
                    cell, level=weakest(cell.level, trait.level), **{group: (*getattr(cell, group), name)})
    return tuple(cell for _, cell in sorted(cells.items()))


def _coverage(state: SearchState, responses: dict[str, str], cells: tuple[Cell, ...]) -> Coverage:
    def tasks(test) -> int:
        return len({place.task_id for place in state.progress.values() if test(place)})

    def tried(answer: str) -> set[str]:
        """开放发现没有对应的已列关系，不计。"""
        return {state.tasks[state.features[name].task_id].relation for name, found in responses.items() if found == answer} - {OPEN}

    def by_level(test) -> dict[str, int]:
        return {level: sum(cell.level == level and test(cell) for cell in cells) for level in ("confirmed", "claimed")}

    return Coverage(
        planned=len(state.tasks), sent=tasks(lambda p: p.sent), visible=tasks(lambda p: p.visible),
        returned=tasks(lambda p: p.candidates), attempted=tuple(sorted(tried("full"))),
        partly=tuple(sorted(tried("partial") - tried("full"))),
        effects=by_level(lambda cell: True), effective=by_level(lambda cell: bool(cell.qualified)),
    )


def owing(state: SearchState, wanted: tuple[Want, ...] | None = None) -> tuple[Due, ...]:
    """需要的各类作用现在交得出几个，wanted 缺省为委托约定的。按能抵上的最多项数分配，缺几份与次序无关。"""
    wanted = state.wanted if wanted is None else wanted
    given = _given(state, wanted)
    return tuple(Due(want.relation, want.effect, want.count, tuple(sorted(given[number])), want.shared) for number, want in enumerate(wanted))


def fillable(state: SearchState, wanted: tuple[Want, ...] | None = None) -> tuple[Want, ...]:
    """再补一份只做到这一类的，能多交一份的那几类。已有的方案可以改抵别的，所以不只是现在空着的那一类。真正空着的排在前面。"""
    wanted = state.wanted if wanted is None else wanted
    return tuple(sorted((want for want in wanted if gain(state, wanted, (want,))), key=lambda want: not owing(state, (want,))[0].short))


def gain(state: SearchState, wanted: tuple[Want, ...], more) -> int:
    """假设再有 more 这几份，每份只做到写明的那一类，约定的能多交几份。假设的不算已经有。"""
    return sum(map(len, _given(state, wanted, more))) - sum(map(len, _given(state, wanted)))


# 用一份换下几份，最多核几次。
SWAPS = 2000


class Offer(NamedTuple):
    """手上的一份：做成了能算作什么。counts 算不算一套，aim 是能抵哪一类作用，能抵几类的写成（关系，作用）的集合，task 是哪项任务，serves 是它能抵第几项必做的。fixed 是已经花出去的，keep 是用户点名或本次自己要探索的。"""

    task: str
    counts: bool = False
    aim: object = None
    serves: frozenset = frozenset()
    fixed: bool = False
    keep: bool = False


def worth(state: SearchState, offers, short: int | None = None, theirs=(), done=(), bars: dict | None = None) -> list[bool]:
    """这几份里真要做的是哪几份：都做成以后能补上的，少了它就补不上，才做。排在后面的先去掉，能补的样数少的先去掉。

    几种需求各按完成判定的同一种分法数：套数只数够没够，约定作用照 allot，必做的每项各配一项不同的任务。一份可以同时补几种，同一种里不当两份。
    short 是还差几套，没有约定为空。theirs 是别处先占着的各份，各能抵哪几类，写法同 Offer.aim，done 是已经做过的任务和各能抵第几项必做的。
    state 里判了合格的算已经有，bars 是其中哪几对可以互换、同一类里只算一份，见 allot。
    """
    musts = sorted({at for _, serves in done for at in serves} | {at for item in offers for at in item.serves})
    aimed = any(item.aim for item in offers)

    def cover(chosen) -> tuple[int, int]:
        """约定作用和必做各补上几样。"""
        aims, given = [*theirs, *(item.aim for item in chosen if item.aim)], {**{item.task: item.serves for item in chosen}, **dict(done)}
        return (sum(map(len, _given(state, state.wanted, aims, bars))) if aimed else 0,
                len(match([[task for task, serves in given.items() if at in serves] for at in musts])) if musts else 0)

    def enough(chosen) -> bool:
        return sum(item.counts for item in chosen) >= suits and (not special or cover(chosen) == full)

    def kinds(at: int) -> int:
        """除了算一套，还能补几种。"""
        return bool(offers[at].aim) + bool(offers[at].serves)

    def chosen(names) -> list:
        return [offers[at] for at in sorted(names)]
    suits, special = min(short or 0, sum(item.counts for item in offers)), any(item.aim or item.serves for item in offers)
    full = cover(offers) if special else (0, 0)
    free = [at for at, item in enumerate(offers) if not (item.fixed or item.keep)]
    kept, order = {*range(len(offers))}, sorted(free, key=lambda at: (kinds(at), -at))
    for at in order:
        if enough(chosen(kept - {at})):
            kept.discard(at)
    # 少到不能再少的证明：哪一种需求单独都要这么多份。证明不了的，再试用一份换下两份。
    # 只顶一样的，最多补回一样，换不下两份，不试。试的次数有上限：给出的一定够用，不保证在所有组合里最少。
    base = chosen({*range(len(offers))} - {*free})
    least = max(1, suits - sum(item.counts for item in base), *(a - b for a, b in zip(full, cover(base)))) if special else 0
    tries = SWAPS
    while special and tries > 0 and len(mine := [at for at in order if at in kept]) > least:
        tight = sum(offers[at].counts for at in kept) == suits > 0
        better = None
        for new in (at for at in free if at not in kept and kinds(at) + (tight and offers[at].counts) > 1):
            loose = []
            for at in mine if tries > 0 else ():
                tries -= 1
                if enough(chosen(kept - {at} | {new})):
                    tries -= len(loose)
                    if (pair := next((one for one in loose if enough(chosen(kept - {at, one} | {new}))), None)) is not None:
                        better = kept - {at, pair} | {new}
                        break
                    loose.append(at)
            if better:
                break
        if not better:
            break
        kept = better
    return [at in kept for at in range(len(offers))]


def _given(state: SearchState, wanted: tuple[Want, ...], more=(), bars: dict | None = None) -> list[list]:
    """每一项约定由哪几份方案抵。还缺几份、补哪一类有用，都只从这一处数，分法见 allot。more 是假设再有的几份，每份写一类作用，能抵几类的写成（关系，作用）的集合。"""
    # 要用的关系已隔离的，没有方案能抵。
    able = {name: {(key, trait.effect) for key, trait in state.features[name].traits.items() if trait.level == "confirmed"}
            for name, verdict in sorted(state.verdicts.items()) if verdict.verdict == "qualified"}
    able |= {number: item if isinstance(item, frozenset) else {(item.relation, item.effect)} for number, item in enumerate(more)}
    return allot([Need(want.count, [name for name, effects in able.items() if (want.relation, want.effect) in effects], bool(want.shared)) for want in wanted], bars).given


def expected(wanted: tuple[Want, ...], aims: list) -> Split:
    """派出去的各项任务都照着做到，约定的各类作用由哪几项来抵、还差几项。与成果交回以后用同一种分法，所以一项任务冲着两类去，也不当成两份。

    aims 是各项任务各自冲着哪几类作用去，写作（关系，作用）的集合。given 里是它们的次序号。一份方案在一项关系上只做得到一类，同一关系写了几类的，挑合起来最好的一种。
    """
    ways = []
    for mine in aims:
        kinds: dict[str, list] = {}
        for aim in sorted(mine):
            if any(aim == (want.relation, want.effect) for want in wanted):
                kinds.setdefault(aim[0], []).append(aim)
        ways.append([set(way) for way in itertools.product(*kinds.values())])
    best = None
    for way in itertools.islice(itertools.product(*ways), MOST_WAYS):
        found = allot([Need(want.count, [number for number, mine in enumerate(way) if (want.relation, want.effect) in mine], bool(want.shared)) for want in wanted])
        if best is None or found.total > best.total:
            best = found
        if best.total == sum(want.count for want in wanted):
            break
    return best


def own_work(state: SearchState) -> SearchState:
    """只留下任务自己做出来的成果：核实收到的就是实发内容、有响应、是原返而不是主责改的。只有它们说明任务做出了什么。"""
    visible = {name for item in state.progress.values() if item.visible for name in item.candidates if name not in item.revised}
    return replace(state, features={name: item for name, item in state.features.items() if name in visible and item.response in TRIED})


def align(state: SearchState, responses: dict[str, str]) -> dict[str, tuple[Convergence, ...]]:
    """不同任务都要改变某项关系、都有响应，结果却是同一类作用。同一任务的多份返回不算。

    至少两项任务都确证才是跨任务趋同，只列确证的候选。不足两项的归入 claimed，只提示待取证。
    """
    groups: dict[tuple[str, str], list] = {}
    for name, item in sorted(state.features.items()):
        task = state.tasks[item.task_id]
        for relation in set(reach(task)) & set(item.traits):
            if responses[name] in TRIED and item.traits[relation].effect not in (UNKNOWN, ABSENT):
                groups.setdefault((relation, item.traits[relation].effect), []).append(item)
    found = {"confirmed": (), "claimed": ()}
    for (relation, effect), members in sorted(groups.items()):
        sure = [item for item in members if item.traits[relation].level == "confirmed"]
        for level, items in (("confirmed", sure), ("claimed", members)):
            tasks = sorted({item.task_id for item in items})
            if len(tasks) > 1:
                shared = set.intersection(*(set(state.tasks[key].keeps) for key in tasks))
                found[level] += (Convergence(
                    relation, effect, tuple(tasks), tuple(item.candidate for item in items), tuple(sorted(shared)),
                ),)
                break
    return found


def _actions(state: SearchState, responses, cells, aligned):
    waiting = {
        "unclear": ("pause", "unclear", "结果不明", "先对账，仍查不清由用户决定。这期间不重发"),
        "stopped": ("pause", "unsent", "已撤权或授权到期", "停止派发，等用户另行授权"),
        "misdelivered": ("repair", "undelivered", "执行端收到的与实发不符，原返保留但作废",
                         "修正送达后以原请求为前序再执行，不增加机会，也不归因创作"),
        "incomplete": ("repair", "incomplete", "返回缺少关键内容，只作草稿", "只补所缺部分，不增加机会"),
        "failed": ("repair", "incomplete", "执行失败", "在授权内以原请求为前序再执行，不增加机会"),
        "unsent": ("explore", "unsent", "仍在计划内", "按原计划派发"),
    }
    finished = True
    for position, place in state.progress.items():
        if place.state in waiting:
            kind, gap, fact, advice = waiting[place.state]
            if place.barred and kind != "pause":
                kind, advice = "pause", "执行保障现在不放行，先不派发"
            finished = False
            if place.state == "unsent" and not place.barred and (held := position.rpartition("/")[0]) in state.held:
                begun = any(item.sent for key, item in state.progress.items() if key != position and key.rpartition("/")[0] == held)
                kind, advice = "keep", (
                    "同一项任务已有一份交出去，其余几份发不发跟着它定" if begun else
                    "留作反馈改派。依据齐全且用户看图确认后才换成别的任务，否则按原计划派发")
            yield Action(kind, position, "。".join(filter(None, [fact, advice, place.note])), gap, tuple(filter(None, [place.request_id])))
        elif place.declined:
            yield Action("keep", position, (
                f"创作者答复这个方向在这次的条件下做不成立：{_clause(place.declined)}。答复完整，不是少交，不自动重做，也不算做成。理由和他提的替代由主责看原返定"),
                "quality", tuple(filter(None, [place.request_id])))

    for key, item in sorted(state.gaps.items()):
        finished = False
        yield _fill(key, item)
    for name, item in sorted(state.doubts.items()):
        finished = False
        yield Action("pause", name, item.reason, "evidence", (name,))
    for name in dict.fromkeys(state.unplanned):
        finished = False
        yield Action("pause", name, "答应了还没有排进计划。余量够、锁定没有待复核的，执行 resume 才会排进去并派发", "unsent")
    for name in state.lost:
        yield Action("pause", "plan", f"{name}。其余各项照常做，这一项仍是必保缺口。资料修好以后另开运行补它，再执行 resume 补不回来", "unsent")
    placed = {name for place in state.progress.values() for name in place.candidates}
    for name in sorted(placed):
        item, verdict = state.features.get(name), state.verdicts.get(name)
        if item:
            if responses[name] == "none":
                yield Action("keep", name, "没有响应指定的操作，不能据此说该操作无效。方案本身照常参加择优", "unresponsive", (name,))
            if new := item.discovery:
                sure = "已核" if new.level == "confirmed" else f"{new.lack or '只有文字主张'}，图证齐了再算新增"
                yield Action("keep", name, (
                    f"提出了已列关系之外的 {new.id}：{_clause(new.relation)}。{sure}。只在本次参加择优，不写回矩阵"), None, (name,))
            elif state.tasks[item.task_id].direction == OPEN:
                yield Action("keep", name, "开放发现这次没有得到新关系，属于允许的结果，不因此加跑", None, (name,))
            unclear = sorted(key for key, trait in item.traits.items() if trait.effect == UNKNOWN)
            if unclear or responses[name] == "unknown":
                what = "、".join(unclear) or "对任务的响应"
                yield Action("keep", name, f"{what}看不清、缺判断依据或没有核实送达，先查原件和待答的问题。核清之前不作依赖它的合并或改派", "evidence", (name,))
        if verdict and verdict.verdict == "pending":
            yield Action("keep", name, f"关键依据不足，暂列待核：{_clause(verdict.basis)}", "evidence", (name,))
        if verdict and verdict.develop:
            gap = None if verdict.verdict == "qualified" else "quality"
            yield Action("exploit", name, f"值得深化，还缺：{_clause(verdict.develop)}。须另有获准的深化机会，本次不自动执行", gap, (name,))
        elif verdict and verdict.verdict == "rejected":
            yield Action("keep", name, f"未达底线，原件保留，不因此换题：{verdict.basis}", "quality", (name,))

    for item in aligned["claimed"]:
        yield Action("keep", f"{item.relation}={item.effect}", (
            "几项不同任务看来同向，但确证的不足两项，不算跨任务趋同，也不作合并或改派的依据"), "evidence", item.candidates)
    for item in aligned["confirmed"]:
        source = f"它们共同沿用 {'、'.join(item.shared_defaults)}，先查这些前提的来源" if item.shared_defaults else "没有共同沿用的默认前提"
        rule = "预先规划模式不改派" if state.mode == "PREPLAN" else "能否改派另按反馈改派的条件核对"
        yield Action("keep", f"{item.relation}={item.effect}", f"几项不同任务确证同向。{source}。{rule}，同向的方案可作变体保留", None, item.candidates)

    if finished:
        if placed - set(state.features) or placed - set(state.verdicts):
            rest = "还有候选等主责判断"
        else:
            missing = [f"{cell.relation}={cell.effect}" for cell in cells if not cell.qualified]
            rest = f"已声明但还没有合格选择的作用：{'、'.join(missing)}" if missing else "已声明的作用都有合格选择"
            if any(cell.qualified and cell.level == "claimed" for cell in cells):
                rest += "，其中有的只有文字主张，没有都确证"
        if lacking := [f"{item.relation}={item.effect}" for item in (*owing(state), *owing(state, state.promised)) if item.short]:
            promise = f"约定需要的作用还缺：{'、'.join(dict.fromkeys(lacking))}"
        else:
            promise = "约定需要的作用都已有合格选择" if state.wanted else "没有预先约定所需作用，不据此报充分"
        yield Action("stop", "plan", f"计划内的机会已处理完，不自行加跑。{rest}。{promise}")


def _clause(text: str) -> str:
    """判断者写的话接进句子中间，去掉末尾的句号。"""
    return text.rstrip("。")


def _fill(key: str, item: Gap) -> Action:
    """补一张必要的图。在那之前方案保留待核，不凭文字淘汰。怎样接着做由提出缺口的一方给出（next），这里只转述，没有给出才写接续哪一笔。"""
    before = f"以{f' {item.request_id} ' if item.request_id else '原请求'}为前序"
    issue = item.flaw and f"图有问题：{_clause(item.flaw)}"
    if item.unseen:
        return Action("keep", key, f"{issue}。这个问题还没有复验，先看现在的这组图，仍有问题再{f"重出：{item.next}" if item.next else f"{before}重出"}", "evidence", (item.candidate,))
    fact = "。".join(filter(None, [item.lost and "图的原件打不开，保留待核", issue])) or "缺必要的图，保留待核，不凭文字淘汰"
    if item.barred:
        return Action("pause", key, f"{fact}。执行保障现在不放行，先不出图。{item.barred}", "evidence", (item.candidate,))
    if item.lost:
        advice = f"不会自动重画。先恢复原件，或{f'重出：{item.next}' if item.next else f'{before}重出这一张'}"
    elif item.next:
        advice = item.next
    elif item.flaw:
        advice = f"{before}重出这一张，并复验原来的问题。重出一次仍是同样的问题，可以请主责改方案（revise）"
    else:
        advice = f"{before}再执行，只补这一张" if item.request_id else "只补这一张"
    return Action("repair", key, f"{fact}。{advice}", "evidence", (item.candidate,))
