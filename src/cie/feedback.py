"""C08 反馈改派：依据齐全时，把留下的那个未发机会换成专业方预先提供的另一项任务。

只给结论，不派发，也不改封存的计划。依据只取其他机会的结果，替代任务自己的返回不影响当初的依据，
所以同一份证据什么时候重算都得到同一个结论：依据变了，结论跟着变，由调用方决定还来不来得及换。
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, replace

from cie.matrix import CanonicalMatrix, frozen
from cie.observing import grounds
from cie.planning import FIRST, aims, by_row, compare, lacking, need, whole
from cie.questions import Answers, answered, question
from cie.state import TRIED, align, respond, short
from cie.tasks import SOURCES, firm, propose
from contracts.codec import ContractError, digest, parse
from contracts.review import (
    ABSENT, UNKNOWN, USER, Ablation, Change, Confirmation, Decided, Feature, Finding, Preview, ProbeResult, ReassignResult, SearchState,
)
from contracts.search import OPEN, SearchSpec, TaskPlan, TaskSpec, Want

UNSETTLED = ("unsent", "unclear", "misdelivered", "incomplete")


@dataclass(frozen=True)
class Ground:
    """一条可能成立的依据和它对应的替代任务。"""

    kind: str
    want: Want
    tasks: tuple[str, ...]
    candidates: tuple[str, ...]
    effect: str | None
    limit: str | None
    task: TaskSpec


@answered(ReassignResult)
def reassign(spec, matrix, plan, state, resources, findings=(), confirmations=(), probes=(), previews=()) -> ReassignResult:
    """plan 是封存的计划，state 是目前的搜索状态，resources 是可用余量，probes 是已经出过的对照图，
    previews 是各版现在的预览图，与 observe 收到的相同。

    依次核对：是否允许改派，还缺哪类作用，其他机会是否都有结果且判断齐全，有没有两项不同任务确证同向、
    或共同沿用的前提挡住了缺口，有没有放得下的替代任务。都成立才先问主责，主责确认后再请用户看图确认，一次只问一件事。
    """
    spec, plan, state = parse(SearchSpec, spec), parse(TaskPlan, plan), parse(SearchState, state)
    resources = parse(dict[str, int], resources, "资源快照")
    rules, findings = frozen(matrix, spec.matrix_ref), parse(tuple[Finding, ...], findings, "依据核对")
    if plan.spec_ref != digest(spec):
        raise ContractError("计划不是按这份搜索规范作出的")
    asked = Answers(spec.lead, findings)
    agreed = Answers(None, parse(tuple[Confirmation, ...], confirmations, "用户确认"))
    shown = {item.question_id: item for item in parse(tuple[ProbeResult, ...], probes, "对照图")}
    seen = {(item.candidate, item.view) for item in parse(tuple[Preview, ...], previews, "预览图") if not item.lost}
    ablations: dict[str, Ablation] = {}
    decided: list[Decided] = []

    def result(early: bool = False, **found) -> ReassignResult:
        for item in findings:
            if item.probe and item.question_id not in ablations:
                ablations[item.question_id] = Ablation(item.question_id, item.probe, *(
                    ("unknown", "依据后来变了，这次对照不再采用") if item.question_id in shown else
                    ("waiting", "先等其他机会的结果") if early else ("needless", "它的结论不影响现在的决定，不执行")))
        return ReassignResult(
            "NEEDS" if found.get("needs") else "OK", decided=tuple(decided), ablations=tuple(ablations.values()), used=(*asked.used, *agreed.used), **found)

    if plan.mode != "FEEDBACK_REASSIGN":
        return result(reasons=("预先规划模式不改派",))
    if not plan.held:
        return result(reasons=("计划里没有可以调整的机会：定向任务不足 3 项，或都必须保留",))
    place, = plan.held
    rest = _without(state, place)
    wants = [want for want in plan.wanted if short(rest, want)]
    if not wants:
        return result(reasons=("需要的作用都已有合格选择",))
    if waiting := _unsettled(rest, wants):
        return result(early=True, waiting=waiting)

    reasons: list[str] = []
    for ground in _grounds(spec, rules, plan, rest, resources, wants, place, seen, reasons):
        # 问句写明了全部前提，连同它一起算进编号，前提或图有一处变了就是新问题。
        basis = [place, _planned(plan, place).id, ground.want, ground.task, {name: grounds(rest.features[name]) for name in ground.candidates}]
        subject, text = f"{place}:{ground.task.id}", _to_lead(rules, state, ground)
        first = question("finding", subject, text, spec, basis, [text])
        found = asked.get(first)
        if found and found.answer == "unknown" and found.probe:
            step = _ablate(rules, found, shown.get(first.id), ground, seen)
            ablations[first.id] = step
            if step.outcome in ("run", "waiting"):
                return result(waiting=(step.reason,))
            if step.outcome == "told":
                # 对照图是新材料，要主责看过再答一次。
                text = f"{text}。对照图已出，只改了：{step.probe.change}。{step.probe.tells}"
                first = question("finding", subject, text, spec, basis, [text], shown[first.id].ref)
                found = asked.get(first)
                if not found:
                    step = replace(step, outcome="waiting", reason="对照图已出，等主责看过再答")
                elif found.answer == "unknown":
                    step = replace(step, outcome="unknown", reason="看过对照图仍分不清")
                ablations[step.question_id] = step
        if not found:
            return result(needs=(first,), waiting=("等主责核对改派依据",))
        if found.answer != "confirmed":
            verdict = "不成立" if found.answer == "rejected" else "分不清，按未知处理"
            reasons.append(f"主责核对改派依据：{verdict}。{found.basis}")
            continue
        text = _to_user(rules, state, plan, place, ground)
        second = question("reassign", subject, text, spec, basis, [text], by=USER)
        given = agreed.get(second)
        if not given:
            return result(offers=(second,), members=ground.candidates, relation=ground.want.relation, waiting=("等用户看图确认",))
        decided.append(Decided(second, given.answer, ground.candidates, ground.want.relation))
        if given.answer != "confirmed":
            reasons.append("用户看图后没有同意改派")
            continue
        return result(change=Change(
            opportunity=place, planned=_planned(plan, place).id, task=ground.task, ground=ground.kind, want=ground.want,
            tasks=ground.tasks, candidates=ground.candidates, effect=ground.effect, limit=ground.limit,
            finding=first.id, confirmation=second.id, stand_in=found.stand_in or given.stand_in))
    return result(reasons=tuple(reasons))


def _planned(plan: TaskPlan, place: str) -> TaskSpec:
    row = next(row for row in plan.rows if f"{row.batch}/{row.opportunity}" == place)
    return next(task for task in plan.tasks if task.id == row.task_id)


def _without(state: SearchState, place: str) -> SearchState:
    """其他机会的状态。"""
    progress = {key: item for key, item in state.progress.items() if key.rpartition("/")[0] != place}
    names = {name for item in progress.values() for name in item.candidates}
    return replace(
        state, progress=progress, features={key: item for key, item in state.features.items() if key in names},
        verdicts={key: item for key, item in state.verdicts.items() if key in names},
        gaps={key: item for key, item in state.gaps.items() if item.candidate in names})


def _unsettled(state: SearchState, wants) -> tuple[str, ...]:
    """还可能改变缺口的事：没收齐的位置、没看完的方案、可能正好补上缺口而依据不足的方案。"""
    found = []
    if late := [key for key, item in state.progress.items() if item.state in UNSETTLED]:
        found.append(f"还有 {len(late)} 个位置没有收齐")
    names = {name for item in state.progress.values() for name in item.candidates}
    if unseen := names - set(state.verdicts):
        found.append(f"还有 {len(unseen)} 个方案等补图或等判断")
    for want in wants:
        doubt = []
        for name, verdict in sorted(state.verdicts.items()):
            trait, task = state.features[name].traits[want.relation], state.tasks[state.features[name].task_id]
            blurred = trait.effect == UNKNOWN and want.relation in (task.relation, *task.links)
            unsure = trait.effect == want.effect and (trait.level == "claimed" or verdict.verdict == "pending")
            if verdict.verdict != "rejected" and (blurred or unsure):
                doubt.append(name)
        if doubt:
            found.append(f"{'、'.join(doubt)} 可能就是所缺的 {want.relation}={want.effect}，依据不足，先查原件")
    return tuple(found)


def _grounds(spec, rules: CanonicalMatrix, plan: TaskPlan, state: SearchState, resources, wants, place, seen, reasons):
    """按 wanted 的次序，逐条给出可以据以改派的依据。每条都已找好替代任务，用户要看的图也都在。"""
    # 只有核实收到的就是实发内容、有响应、并且是任务原返的，才说明这项任务做出了什么。
    visible = {name for item in state.progress.values() if item.visible for name in item.candidates if name not in item.revised}
    tried = replace(state, features={
        name: item for name, item in state.features.items() if name in visible and item.response in TRIED})
    aligned = align(tried, respond(tried))["confirmed"]
    spare = _planned(plan, place)

    def ready(names, task: TaskSpec | str, where: str) -> bool:
        """用户要看着图确认，所以每一版都要有看清这项关系的图。"""
        views = rules.views_of([want.relation])
        blind = [name for name in names if not views or any((name, view) not in seen for view in views)]
        if blind:
            reasons.append(f"{'、'.join(blind)} 在 {want.relation} 上没有对应的图可看，不能请用户看图确认")
        elif isinstance(task, str):
            reasons.append(f"还缺 {where}，{task}")
        return not blind and not isinstance(task, str)

    for want in wants:
        where = f"{want.relation}={want.effect}"
        if aims(spare, want):
            reasons.append(f"留下的任务本来就适合尝试 {where}，不必换")
            continue
        same = [item for item in aligned if item.relation == want.relation and item.effect != want.effect]
        if not same:
            reasons.append(f"还缺 {where}，但没有两项不同任务在 {want.relation} 上确证同向")
        for item in same:
            task = _pick(rules, plan, spare, resources, plan.tasks, want)
            if ready(item.candidates, task, where):
                yield Ground("converged", want, item.tasks, item.candidates, item.effect, None, task)
        for key, default in sorted(rules.defaults.items()):
            kept = {
                name: item for name, item in sorted(tried.features.items())
                if key in state.tasks[item.task_id].keeps and _seen(item, want.relation)
                and want.relation in (state.tasks[item.task_id].relation, *state.tasks[item.task_id].links)}
            tasks = tuple(sorted({item.task_id for item in kept.values()}))
            if len(tasks) < 2 or firm(spec, default):
                continue
            opened = propose(spec, rules, Answers(None, ()), plan.direction_order, opened=key, first=plan.algorithm == FIRST).tasks
            task = _pick(rules, plan, spare, resources, [task for task in opened if task.opens == key], want)
            if ready(kept, task, where):
                yield Ground("limit", want, tasks, tuple(kept), None, key, task)


def _seen(item: Feature, relation: str) -> bool:
    return item.traits[relation].level == "confirmed" and item.traits[relation].effect not in (UNKNOWN, ABSENT)


def _pick(rules: CanonicalMatrix, plan: TaskPlan, spare: TaskSpec, resources, pool, want: Want) -> TaskSpec | str:
    """从没有用过、适合补缺口的任务里，按整批比较选一项，没有就说明为什么。

    其余行不动。它要的份数、各项资源和出图张数，逐项都不超过原任务，少出图也不能换成多做几份。现在的余量也都够。
    """
    known, used = {task.id: task for task in plan.tasks}, {row.task_id for row in plan.rows}
    others = tuple(known[row.task_id] for row in plan.rows if row.task_id != spare.id)

    def pictures(task: TaskSpec) -> int:
        return len(rules.needed(task)) * task.outputs
    fit = sorted((
        task for task in pool if task.id not in used and task.direction != OPEN and aims(task, want)
        and not lacking(need(task), need(spare)) and pictures(task) <= pictures(spare)), key=by_row)
    if not fit:
        return "没有预先提供、能补上又放得下的替代任务"
    if not any(affordable := [not lacking(whole(rules, task), resources) for task in fit]):
        return f"余量不够改派：“{fit[0].text}”连同出图，{'；'.join(lacking(whole(rules, fit[0]), resources))}"
    fit = list(itertools.compress(fit, affordable))
    rows = tuple(task for task in others if task.direction != OPEN)
    left = [(*rows, task) for task in fit]
    for *_, left in compare(left, sorted((*rows, *fit), key=by_row), plan.direction_order):
        pass
    return left[0][-1]


def _ablate(rules, found: Finding, shown: ProbeResult | None, ground: Ground, seen) -> Ablation:
    """现有证据分不开时，主责提出的那一次对照现在到了哪一步。每条依据只对照一次，已经做过的以实际做的为准。"""
    probe = shown.probe if shown else found.probe
    if probe.candidate not in ground.candidates or probe.view not in rules.views:
        raise ContractError(f"对照须针对这条依据里的方案和矩阵声明的视图，实际是 {probe.candidate} 的 {probe.view}")
    if not shown and (probe.candidate, probe.view) not in seen:
        return Ablation(found.question_id, probe, "unknown", f"{probe.candidate} 的 {probe.view} 没有可用的图，没有底图可改")
    if not shown:
        return Ablation(found.question_id, probe, "run", "主责提出了一次对照，等出对照图")
    if shown.state == "pending":
        return Ablation(found.question_id, probe, "waiting", "对照图还没有结果")
    if shown.state == "none" or not shown.ref:
        return Ablation(found.question_id, probe, "unknown", f"没有得到可用的对照图：{shown.note or '原因不明'}")
    return Ablation(found.question_id, probe, "told", "对照图已出")


def _said(rules: CanonicalMatrix, relation: str, effect: str) -> str:
    return next((item.text for item in rules.relations[relation].effects if item.id == effect), effect)


def _name(rules: CanonicalMatrix, task: TaskSpec) -> str:
    """任务的叫法：文字之后写明操作、范围、参数等要求，写法与创作方拿到的一致。文字相同、只差参数的几项也分得清。"""
    _, *lines, _ = rules.brief(task, quoted=False)
    return f"“{task.text}”（{'；'.join(lines)}）"


def _names(rules: CanonicalMatrix, state: SearchState, tasks) -> str:
    return "、".join(_name(rules, state.tasks[key]) for key in tasks)


def _to_lead(rules: CanonicalMatrix, state: SearchState, ground: Ground) -> str:
    want, relation = ground.want, rules.relations[ground.want.relation]
    lacking = f"委托还缺“{_said(rules, want.relation, want.effect)}”"
    if ground.kind == "converged":
        fact = (
            f"任务 {_names(rules, state, ground.tasks)} 确证同向：{relation.observe} 都是“{_said(rules, want.relation, ground.effect)}”。{lacking}。"
            f"是否三件事都成立：这几项任务的探索意图确有区别，这项关系本来允许变化，改做{_name(rules, ground.task)}适合补这个缺口？")
    else:
        default = rules.defaults[ground.limit]
        fact = (
            f"任务 {_names(rules, state, ground.tasks)} 都沿用“{default.text}”，它来自{SOURCES[default.source]}。{lacking}。"
            f"看过原件，它是否并非必要，确实挡住了这个缺口，而且改做{_name(rules, ground.task)}适合补上？")
    return f"{fact}都成立答 confirmed，有一件不成立答 rejected。现有的图分不清答 unknown，要对照就在 probe 写明只改哪一处"


def _to_user(rules: CanonicalMatrix, state: SearchState, plan: TaskPlan, place: str, ground: Ground) -> str:
    names, relation = "、".join(ground.candidates), rules.relations[ground.want.relation]
    if ground.kind == "converged":
        fact = f"{names} 在“{relation.label or relation.observe}”上是否确实趋同，都是“{_said(rules, ground.want.relation, ground.effect)}”"
    else:
        fact = f"{names} 是否确实都受“{rules.defaults[ground.limit].text}”限制"
    return (
        f"看过这几张图，{fact}？同意的话，还没有派发的机会 {place.rpartition('/')[2].lstrip('o')} 改为尝试{_name(rules, ground.task)}，"
        f"不再执行原来的{_name(rules, _planned(plan, place))}。不回答就按原计划执行。这不表示它们可以互相替代")
