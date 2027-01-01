"""C04 搜索规划：在上限内逐一比较全部可行组合，选出整组任务并说明每行落选原因。"""

from __future__ import annotations

import functools
import itertools
from collections import Counter
from dataclasses import replace
from fractions import Fraction

from cie.matrix import Unsupported, check_effect, frozen, normalize, number, read
from cie.questions import Answers
from cie.state import gain, owing
from cie.course import STAGE, Kind, lay, mixed
from cie.spread import UNSEEN, enough
from cie.tasks import aims, axes, discover, named, propose, rebound, reserve, satisfies, toward
from contracts.codec import ContractError, digest, parse, text_digest
from contracts.review import SearchState
from contracts.search import (
    LOCK, Aim, Amounts, Carried, Chosen, Course, FixedItem, Isolated, Judgment, Lock, Matrix, OpenLimit, PlanResult, PlanRow, RequiredTask, Resumed, SearchSpec, TaskPlan,
    TaskSpec, Unselected, Untried, Want,
)

# FIRST 是 1.1.0 及更早封存的计划所用的，按字典序取备选，也没有均衡和搭配这几级。
FIRST = "exhaustive/1+sha256-rank/1"
ALGORITHM = "spread/2+even/1+exhaustive/1+sha256-rank/1"
# 机会多于一批能逐一比较的数目时用的。
COURSE = "course/1+sha256-rank/1"
MOST_CANDIDATES = 16
# 没轮到的两两搭配最多逐条列出几条。
MOST_TOLD = 30


def by_row(task: TaskSpec) -> tuple[str, str, str]:
    """与输入次序无关的规范次序。"""
    return task.direction, task.operator, task.id


def plan(spec, matrix, state, resources, judgments=(), locks=(), beside=None, explored=None, reserved=()) -> PlanResult:
    """返回 TaskPlan、缺口或所需判断。resources 是各项资源的可用余量，calls 为执行次数。

    首次规划时 state 为空。接续（spec.round 大于 1）时，state 是带来的成果现在的搜索状态，由 inherit 给出的计划起头。
    locks 是现在有效的锁定，beside 是带来的方案获准补的图还要用多少，都只用于接续。
    explored 是真的做过的任务，不再当成新的。reserved 是此刻别处计划着、还会派发的，只是这一次先让开，不算做过。两样都由调用方当场给出，不留在计划里。
    """
    try:
        spec = parse(SearchSpec, spec)
        resources = parse(dict[str, int], resources, "资源快照")
        judgments = parse(tuple[Judgment, ...], judgments, "判断")
        rules = frozen(matrix, spec.matrix_ref)
        wanted, ref = _check(spec, rules, state), digest(spec)
        lost = _harmed(spec, rules)
        if lost and not spec.separate:
            raise rules.aside.error("；".join((*lost.values(), APART[spec.separate])), *(f"搜索方向 {_place(item)}" for item in lost))
        spec, answers = replace(spec, required=_named(tuple(item for item in spec.required if item not in lost), rules)), Answers(spec.lead, judgments)
        if spec.round > 1:
            state = parse(SearchState, state)
            if explored is None and spec.tried:
                raise ContractError("规范里的 tried 不再用来避开做过的任务：旧版把做过的和只是排着的混记在里面，分不开。请核实哪些真的做过，用 explored 传入；核实没有做过的，传空的")
            # 带来的成果自己就是做过的凭据，调用方漏写也不会再排一遍。
            explored = {*(explored or ()), *(item.task_id for item in state.progress.values())}
            return _extend(
                spec, rules, wanted, state, resources, answers, parse(tuple[Lock, ...], locks, "锁定"),
                parse(dict[str, int], beside or {}, "补图要用的"), {*explored}, {*reserved})
        if locks or beside or explored or reserved:
            raise ContractError("锁定、获准补的图和做过的任务只用于接续")
        opens = discover(spec, rules)
    except ContractError as error:
        return PlanResult("INVALID_INPUT", reasons=(str(error),))
    except Unsupported as error:
        return PlanResult("UNSUPPORTED", reasons=(str(error),))

    order = tuple(sorted((d.id for d in rules.directions), key=lambda name: text_digest(f"{spec.seed}:{name}")))
    candidates = propose(spec, rules, answers, order)
    if answers.needs:
        return PlanResult("NEEDS", needs=answers.needs, used=answers.used)
    if spec.opportunities > MOST_CANDIDATES:
        return _course(spec, rules, wanted, resources, answers, order, opens, candidates, lost)
    if reason := _cramped(spec, candidates):
        return PlanResult("GAP", used=answers.used, reasons=(reason,))
    if spec.separate and (odd := _hopeless(spec, rules, candidates)):
        # 点名的状态不能同时成立，也是做不了。准许分开交的，其余先做。
        lost |= odd
        spec = replace(spec, required=tuple(item for item in spec.required if item not in odd))
        candidates = propose(spec, rules, answers, order)
    # 开放发现先占住原有的机会、份数和资源，其余任务在剩下的里面选。
    given = {**resources, "机会": spec.opportunities, "方案份数": spec.max_outputs}
    for opens in (opens, ()) if spec.discovery_spare else (opens,):
        spent = total({**need(task), "机会": 1, "方案份数": task.outputs} for task in opens)
        left = {name: given.get(name, 0) - spent.get(name, 0) for name in {*given, *spent}}
        short = [f"{name}不够留给开放发现：需要 {spent[name]}，可用 {given.get(name, 0)}" for name, amount in sorted(left.items()) if amount < 0]
        room = replace(spec, opportunities=max(left["机会"], 0), max_outputs=max(left["方案份数"], 0))
        chosen, dropped = ([], {}) if short else choose(candidates.tasks, room, left, order)
        if not short and candidates.truncated and _thin(chosen, opens, spec, rules, resources):
            # 备选只留了一部分，留的时候没有看费用。照付得起的配法重取一批备选，仍逐级比较。
            spend = (lambda task: whole(rules, task)) if spec.goal else need
            laid = lay(spec, rules, answers, order, opens)
            laid, *_ = _filled(laid, spec, spec.goal.count if spec.goal else 0, spec.max_outputs, resources, spend, lambda quota: lay(spec, rules, answers, order, opens, quota=quota))
            others = tuple(sorted((task for task in laid.tasks if task.id in laid.marks), key=lambda task: (task.direction, task.operator, task.id)))
            if not laid.unmet and len(others) <= spec.max_candidates:
                again = choose(others, room, left, order)
                if sum(task.outputs for task in again[0]) > sum(task.outputs for task in chosen) or not _thin(again[0], opens, spec, rules, resources):
                    (chosen, dropped), candidates = again, replace(candidates, tasks=others, truncated=candidates.truncated + len(candidates.tasks) - len(others))
        if not opens or not spec.discovery_spare or _room_beside(chosen, opens, spec, rules, resources):
            break
    # 委托写明全部机会都用来开放发现时，没有定向任务也是完整的计划。
    if not chosen and (short or not opens or spec.required or (room.opportunities and room.max_outputs)):
        reasons = short or _explain_gap(candidates.tasks, room, left)
        if opens:
            reasons.append(f"其中已为开放发现预留 {len(opens)} 次")
        reasons += [f"{item.direction} 的 {item.operator}：{item.reason}" for item in candidates.excluded]
        reasons += [f"已隔离：{item.reason}" for item in rules.isolated]
        if odd := _hopeless(spec, rules, candidates):
            reasons += [*odd.values(), APART[spec.separate]]
        if candidates.truncated:
            reasons.append(f"另有 {candidates.truncated} 行备选超出上限未比较，只能说明所列备选内无解")
        return PlanResult("GAP", used=answers.used, reasons=tuple(reasons))

    position = {name: index for index, name in enumerate(order)}
    chosen.sort(key=lambda task: (not task.opens, task.opens_priority or 0, task.priority, position[task.direction], task.id))
    opened = {task.opens for task in chosen}
    unresolved = [
        OpenLimit(task.opens, f"能尝试解除它的 {task.id} 未入选：{dropped[task.id]}")
        for task in candidates.tasks if task.opens and task.opens not in opened
    ]
    rows = tuple(PlanRow("b1", f"o{i}", task.id, digest(task)) for i, task in enumerate((*chosen, *opens), 1))
    if reason := _under(spec, rules, (*chosen, *opens), resources):
        if not spec.separate:
            return PlanResult("GAP", used=answers.used, reasons=(reason,))
        lost |= {spec.goal: reason}
    spare = _spare(chosen, spec, wanted) if spec.mode == "FEEDBACK_REASSIGN" else None
    return PlanResult("OK", plan=TaskPlan(
        schema="task-plan/1", spec_ref=ref, matrix_ref=spec.matrix_ref, algorithm=ALGORITHM,
        direction_order=order, rows=rows, tasks=(*candidates.tasks, *opens),
        unselected=tuple(Unselected(key, reason) for key, reason in dropped.items()),
        excluded=candidates.excluded, unresolved_limits=tuple(unresolved),
        truncated=candidates.truncated, resources=resources, mode=spec.mode, wanted=wanted,
        held=tuple(f"{row.batch}/{row.opportunity}" for row in rows if spare and row.task_id == spare.id),
        isolated=rules.isolated, unplanned=tuple(lost.values()), amounts=_amounts(rules, candidates, chosen, room, left, len(rows), spec),
    ), used=answers.used)


def _course(spec, rules, wanted, resources, answers, order, opens, candidates, lost) -> PlanResult:
    """机会多于一批的整程计划。先排出整程的行和先后，再看资源放得下前多少行。

    用户要交付几套的（goal），出图也一起算进去。恰好、至少做不到就先报缺，委托准许分开交才先做能做的。
    只说了一个大概数目的，按整批取：先取达到这个数、又离它最近的一档，放不下才退到紧挨着的下面一档。
    """
    if spec.mode != "PREPLAN":
        return PlanResult("INVALID_INPUT", reasons=(f"反馈改派只用于一次最多 {MOST_CANDIDATES} 次机会的计划，这次是 {spec.opportunities} 次。请改成先定好再分批做，或者把机会减到 {MOST_CANDIDATES} 次以内",))
    if spec.discovery_spare and len(spec.required) + len(opens) > spec.opportunities:
        opens = ()
    laid = lay(spec, rules, answers, order, opens)
    if laid.unmet:
        told = _hopeless(replace(spec, required=laid.unmet), rules, candidates)
        odd = {item: told.get(item) or f"必保任务 {_place(item)} 没有自己的一行：做得成的取法不够各占一项" for item in laid.unmet}
        if not spec.separate:
            return PlanResult("GAP", used=answers.used, reasons=(*odd.values(), APART[spec.separate]))
        lost |= odd
    goal, spend = spec.goal, (lambda task: whole(rules, task)) if spec.goal else need
    full = max(goal.count, spec.pool or 0) if goal else 0
    most = min(spec.max_outputs, full) if goal and goal.rule == "most" else spec.max_outputs
    laid, first, unsure = _filled(laid, spec, full, most, resources, spend, lambda quota: lay(spec, rules, answers, order, opens, quota=quota))
    kept, made, short = _taken(laid.tasks, goal and replace(goal, count=full), most, resources, spend)
    short = short or first
    short += [UNMIXED] * (bool(short) and unsure)
    needs, limit = max(len(spec.required) - len(laid.unmet), 1), f"{'；'.join(short)}" if short else _reach(laid, len(opens))
    if goal and goal.rule == "about" and kept < len(laid.tasks):
        # 不停在半批上。
        kept = kept // STAGE * STAGE
        made = sum(task.outputs for task in laid.tasks[:kept])
    low = _short_of(goal, made, laid.tasks, kept)
    if kept < needs or low and not spec.separate:
        told = [f"委托要{said(goal)} {goal.count} 套，这次最多凑得出 {made} 套，差 {goal.count - made} 套：{limit}"] if goal else [limit]
        return PlanResult("GAP", used=answers.used, reasons=(*told, *([] if not low else [SPLIT[spec.separate]]), *(f"{item.direction} 的 {item.operator}：{item.reason}" for item in candidates.excluded)))
    if low:
        lost |= {goal: f"委托要{said(goal)} {goal.count} 套，这次只排得下 {made} 套，差 {goal.count - made} 套：{limit}"}
    elif spec.pool and made < spec.pool:
        lost |= {"可选": f"委托另约定要有 {spec.pool} 个实质不同的可选，这次只排得下 {made} 份，差 {spec.pool - made} 份：{limit}"}
    elif not goal and kept < spec.opportunities:
        lost |= {"机会": f"委托要 {spec.opportunities} 项任务，这次只排得下 {kept} 项，差 {spec.opportunities - kept} 项：{limit}"}
    tasks, opened = laid.tasks[:kept], {task.opens for task in laid.tasks[:kept]}
    rows, chosen = tuple(PlanRow("b1", f"o{i}", task.id, digest(task)) for i, task in enumerate(tasks, 1)), [task for task in tasks if task.id in laid.marks]
    room = replace(spec, max_outputs=most)
    return PlanResult("OK", plan=TaskPlan(
        schema="task-plan/1", spec_ref=digest(spec), matrix_ref=spec.matrix_ref, algorithm=COURSE, direction_order=order, rows=rows, tasks=tasks, unselected=(),
        excluded=candidates.excluded, unresolved_limits=tuple(
            OpenLimit(name, "能尝试解除它的任务没有排进这次的计划") for name in sorted({task.opens for task in laid.tasks if task.opens} - opened)),
        truncated=max((laid.possible if laid.possible is not None else candidates.combinations) - len(chosen), 0), resources=resources, mode=spec.mode, wanted=wanted,
        isolated=rules.isolated, unplanned=tuple(lost.values()), amounts=_amounts(rules, candidates, chosen, room, resources, len(rows), spec),
        course=Course(STAGE, laid.reached(tasks), laid.joints, laid.possible, laid.order)), used=answers.used)


def _taken(tasks, goal, most: int, resources, spend) -> tuple[int, int, list[str]]:
    """按排好的先后，资源放得下前几行，合起来几份，被哪样资源挡住。够数就停，不超过 most 份。"""
    made, spent, kept, short = 0, Counter(), 0, []
    for task in tasks:
        if goal and goal.rule in ("exact", "least") and made >= goal.count or made + task.outputs > most:
            break
        after = spent + Counter(spend(task))
        if short := lacking(after, resources):
            break
        made, spent, kept = made + task.outputs, after, kept + 1
    return kept, made, short


UNMIXED = "几样资源一起受限，各种配法没有逐一比完，不等于没有更多"


def _filled(laid, spec, full: int, most: int, resources, spend, again) -> tuple:
    """照轮着来的先后排不满、又有几种费用时，换成付得起又排得最多的配法。必保和开放发现不动，每个方向尽量都有，离原来的配法最近。

    full 是要做到几套，没有约定套数的为 0，照机会数排满。again 照各项操作的行数重排。返回（排法，第一次排是被哪样资源挡住的，是不是没有逐一比完）。
    换了配法之后的行就是付得起的那些，都排得下，不等于没有别的可做，所以挡住的原因从第一次留下来。
    """
    goal = spec.goal
    if not (short := _taken(laid.tasks, goal and replace(goal, count=full), most, resources, spend)[2]):
        return laid, [], False
    held, free = [], []
    for at, task in enumerate(laid.tasks):
        (free if at >= laid.first and task.id in laid.marks else held).append(task)
    names = sorted({name for task, _ in laid.lanes for name in spend(task)})
    used, rows = total(map(spend, held)), spec.opportunities - len(held)
    left, outputs = tuple(resources.get(name, 0) - used.get(name, 0) for name in names), most - sum(task.outputs for task in held)
    same: dict[tuple, list[int]] = {}
    for at, (task, _) in enumerate(laid.lanes):
        same.setdefault((tuple(spend(task).get(name, 0) for name in names), task.outputs), []).append(at)
    if len(same) < 2 or rows < 1 or min((*left, outputs)) < 0:
        return laid, short, False
    # 前面几类逐一试，后两类直接算，所以能排得最多的放在最后。
    taken, usual = Counter(laid.marks[task.id].lane for task in held if task.id in laid.marks), Counter(laid.marks[task.id].lane for task in free)
    room = [rows if count is None else min(max(count - taken[at], 0), rows) for at, (_, count) in enumerate(laid.lanes)]
    enough = full - sum(task.outputs for task in held) if goal and goal.rule != "about" else None
    whose, best = {}, laid
    for at in sorted((at for at in range(len(room)) if room[at]), key=lambda at: (sum(Fraction(cost, max(have, 1)) for cost, have in zip(next(key for key, mine in same.items() if at in mine)[0], left)), at)):
        whose.setdefault(laid.lanes[at][0].direction, at)
    while True:
        def tried(whole: bool) -> tuple:
            kinds = [Kind(cost, made if goal else 1, made, sum(room[at] for at in mine), sum(at in mine for at in whose.values()) if whole else 0, sum(usual[at] for at in mine)) for (cost, made), mine in same.items()]
            counts, sure = mixed(kinds, rows, left, outputs, enough)
            return counts, sum(count * kind.worth for count, kind in zip(counts or (), kinds)), sure
        counts, made, sure = tried(True)
        # 每个方向都要有就做不够约定套数的，先保套数。
        if counts is None or goal and enough is not None and made < enough:
            other = tried(False)
            if other[0] and (counts is None or other[1] >= enough or not spec.separate):
                counts, made, sure = other
        if counts is None:
            return best, short, not sure
        quota, ways = [0] * len(room), Counter()
        for count, mine in zip(counts, same.values()):
            for _ in range(count):
                at = min((at for at in mine if quota[at] < room[at]), key=lambda at: (ways[laid.lanes[at][0].direction], quota[at], at))
                quota[at] += 1
                ways[laid.lanes[at][0].direction] += 1
        best = again(tuple(quota))
        got = Counter(best.marks[task.id].lane for task in best.tasks[best.first:] if task.id in best.marks)
        # 有的取法以前派发过，实际排得出的比算的少，照实改小再配一次。
        if all(got[at] >= count for at, count in enumerate(quota)):
            return best, short, not sure
        room = [min(have, got[at]) if got[at] < quota[at] else have for at, have in enumerate(room)]


def _topped(spec, rules, wanted, state: SearchState, resources, answers, locks, beside, explored: set, reserved: set) -> PlanResult:
    """接续时补足套数：goal 是还差几套，带来的已经从里面减掉。只排以前没有派发过、别处也没有占着的命题，锁定的不改动。放不下就报缺，一项也不派。"""
    order, goal = tuple(sorted((d.id for d in rules.directions), key=lambda name: text_digest(f"{spec.seed}:{name}"))), spec.goal
    room = replace(spec, fixed=(*spec.fixed, *map(rules.holding, locks))), rules, answers, order, (), frozenset(rules.names[lock.relation] for lock in locks)
    laid = lay(*room, avoid=explored | reserved)
    if answers.needs:
        return PlanResult("NEEDS", needs=answers.needs, used=answers.used)
    left = {name: max(resources.get(name, 0) - beside.get(name, 0), 0) for name in {*resources, *beside}}
    most, spend = goal.count if goal.rule == "most" else spec.max_outputs, lambda task: whole(rules, task)
    laid, first, unsure = _filled(laid, spec, goal.count, most, left, spend, lambda quota: lay(*room, quota, explored | reserved))
    kept, made, short = _taken(laid.tasks, goal, most, left, spend)
    short = short or first
    short += [UNMIXED] * (bool(short) and unsure)
    if over := lacking(beside, resources):
        return PlanResult("GAP", used=answers.used, reasons=tuple(over))
    if goal.rule != "most" and made < goal.count or not kept:
        held = [f"其中会改动已锁定的{'、'.join(f'“{lock.text}”' for lock in locks)}的操作没有用"] if locks else []
        limit = "；".join(short) or (
            f"没有派发过的命题只剩 {len(laid.tasks)} 个，都排上也不够。换个编号、换个说法不算新的" if laid.possible is not None else f"有限的步数里只找到 {len(laid.tasks)} 个没有派发过的，没有逐一核完，不等于没有更多")
        if reserved and not short and len(lay(*room, avoid=explored).tasks) > len(laid.tasks):
            held.append("还有别处已经排进计划、还会派发的，不重复排，不算用尽。先等它有结果，或撤掉它再接续")
        return PlanResult("GAP", used=answers.used, reasons=(f"还差 {goal.count} 套，这次最多再做 {made} 套：{limit}", *held))
    tasks = laid.tasks[:kept]
    rows = tuple(PlanRow(f"b{spec.round}", f"o{i}", task.id, digest(task)) for i, task in enumerate(tasks, 1))
    carried = tuple(Carried(key, item.task_id, digest(state.tasks[item.task_id])) for key, item in state.progress.items())
    return PlanResult("OK", _continued(
        spec, wanted, rows, [*tasks, *state.tasks.values()], resources, carried, direction_order=order, locks=locks, isolated=rules.isolated, algorithm=COURSE,
        course=Course(STAGE, laid.reached(tasks), laid.joints, laid.possible, laid.order)), used=answers.used)


# 交付几套这个数怎么算，写给人看。
RULES = {"about": "大约", "exact": "恰好", "least": "至少", "most": "最多"}
# 要的套数做不够，又没有准许分开交，为什么先停。
SPLIT = {
    None: "委托没有写明能不能先交一部分，先不派发，不花额度。可以先交一部分的，请在委托写 separate 为 true；要做够，请补足上面缺的",
    False: "委托写明须一起交，所以先不派发", True: ""}


def said(goal) -> str:
    return RULES[goal.rule]


def _short_of(goal, made: int, tasks, kept: int) -> bool:
    """排得下的套数，够不够委托要的。大概的数，退到紧挨着的下面一档仍算。"""
    if not goal or goal.rule == "most" or made >= goal.count:
        return False
    return goal.rule != "about" or made + sum(task.outputs for task in tasks[kept:kept + STAGE]) < goal.count or not made


def _thin(chosen, opens, spec, rules, resources) -> bool:
    """排上的还不够：没有做到约定的套数，连同出图放不下，或没有约定套数而机会没有用满。"""
    if not spec.goal:
        return len(chosen) + len(opens) < spec.opportunities
    return sum(task.outputs for task in (*chosen, *opens)) < spec.goal.count or bool(_under(spec, rules, (*chosen, *opens), resources))


def _reach(laid, opened: int) -> str:
    """再也排不出新的一行，是真的没有了，还是只找了一部分。"""
    if laid.possible is not None:
        return f"可行的不同命题一共 {laid.possible} 个{f'，另有开放发现 {opened} 项' if opened else ''}，都排上了。换个编号、换个说法不算新的"
    return f"有限的步数里找到 {len(laid.tasks)} 项，没有逐一核完，不等于没有更多"


def _under(spec, rules, tasks, resources) -> str | None:
    """用户要交付几套的，派发之前连同出图一起核够不够。"""
    goal, made = spec.goal, sum(task.outputs for task in tasks)
    if not goal or goal.rule not in ("exact", "least"):
        return None
    if short := lacking(total(whole(rules, task) for task in tasks), resources):
        return f"委托要{said(goal)} {goal.count} 套，连同出图放不下：{'；'.join(short)}"
    return f"委托要{said(goal)} {goal.count} 套，这次计划全部做完最多 {made} 套，差 {goal.count - made} 套" if made < goal.count else None


# 必保的一项做不了，又不能先做其余的，为什么整份先停。
APART = {
    None: "委托没有写明各项能不能分开交，先整份停下。能分开交的，请在委托写 separate 为 true，其余各项就先做，这一项仍记为必保缺口",
    False: "委托写明各项须一起成立，所以整份先停", True: ""}


def _place(item: RequiredTask) -> str:
    return f"{item.direction}{f' 的 {item.operator}' if item.operator else ''}{f'（冲着 {item.aim.relation}={item.aim.effect}）' if item.aim else ''}"


def _harmed(spec, rules) -> dict[RequiredTask, str]:
    """必保任务里落在已隔离部分上的，和隔离的真实原因。引用了从来就没有的方向，是委托写错了，不算受损。"""
    known, found = {direction.id: {use.op for use in direction.operators} for direction in rules.directions}, {}
    for item in spec.required:
        told = f"必保任务 {_place(item)} 做不了："
        if reason := rules.aside.directions.get(item.direction):
            found[item] = told + reason
        elif item.direction not in known:
            raise ContractError(f"必保任务引用了不存在的方向 {item.direction}")
        elif item.operator not in known[item.direction] and (reason := rules.aside.operators.get((item.direction, item.operator))):
            found[item] = told + reason
        elif gone := [c for c in item.states if (c.dimension, c.state) not in rules.states]:
            parts = [rules.aside.parts.get(f"状态 {c.dimension}={c.state}") for c in gone]
            if not all(parts):
                raise ContractError(f"必保任务 {_place(item)} 点名了不存在的状态 {'、'.join(f'{c.dimension}={c.state}' for c in gone)}")
            found[item] = told + "；".join(parts)
    return found


def _cramped(spec, candidates) -> str | None:
    """备选上限装不下点名要的各项。这不是资料坏了，不论能不能分开交都先停，由用户取舍。"""
    if candidates.named <= spec.max_candidates:
        return None
    return f"备选上限（max_candidates）是 {spec.max_candidates} 行，" + (
        f"获准补的有 {candidates.named} 项，各要一行，装不下。请分几次补，每次不超过 {spec.max_candidates} 项" if spec.round > 1 else
        f"做得成的必保任务有 {candidates.named} 项，各要一行，装不下。请在委托把它改到至少 {candidates.named}，或者少列几项必保任务")


def _hopeless(spec, rules, candidates) -> dict[RequiredTask, str]:
    """没有任何一行能算数的必保任务，和为什么做不成。机会或备选不够的不算。"""
    found = {}
    for item in spec.required:
        if any(satisfies(task, item) for task in candidates.tasks):
            continue
        states = [(c.dimension, c.state) for c in item.states]
        # 没有逐一核过的，只有规则本身就不许，才说做不了。
        why = rules.rules.broken(states) if states and rules.rules.implied(states) is None else None
        if not why and set(states) & candidates.unseen:
            found[item] = f"必保任务 {_place(item)} 这次没有排上：{'、'.join(f'{name}={state}' for name, state in states)}，{UNSEEN}"
            continue
        told = [row.reason for row in candidates.excluded if row.direction == item.direction and item.operator in (None, row.operator)]
        found[item] = f"必保任务 {_place(item)} 做不了：{why or '；'.join(dict.fromkeys(told)) or '矩阵里没有一项操作符合它点名的内容'}"
    return found


def _amounts(rules, candidates, chosen, room, left, arranged: int, spec) -> Amounts:
    """探索空间有多大、安排了多少，没有轮到的状态各被什么挡住。left 是扣掉开放发现之后的余量。"""
    settled, tried = {name for name, _ in rules.rules.settled}, {(item.dimension, item.state) for task in chosen for item in task.states}
    varied = sorted({name for direction in rules.directions for use in direction.operators for name in use.varies} - settled)
    limits, seen = _limits([task for items in candidates.carriers.values() for task in items], room, left, need), {}
    for name in varied:
        for state in rules.variables[name].states:
            if (name, state) in tried:
                continue
            inside = [task for task in candidates.tasks if Chosen(name, state) in task.states]
            blocked = [[label for label, available, amount in limits if sum(map(amount, chosen)) + amount(task) > available] for task in inside]
            if (name, state) in candidates.unseen:
                seen[name, state] = "unsampled", UNSEEN
            elif (name, state) not in candidates.carriers:
                # 变它的每一项操作都不能取它，才照写原因。
                why = [rules.rules_for(use).broken([(name, state)]) for direction in rules.directions for use in direction.operators if name in use.varies]
                seen[name, state] = "infeasible", "；".join(dict.fromkeys(why)) if all(why) else "没有能和它同时成立、又可以派发的组合"
            elif not inside:
                seen[name, state] = "unsampled", f"备选最多 {spec.max_candidates} 行，没有抽到"
            elif short := min(blocked, key=lambda short: (bool(set(short) - {"机会", "方案份数"}), len(short))):
                scarce = [label for label in short if label not in ("机会", "方案份数")]
                seen[name, state] = "resources" if scarce else "chances", f"{'、'.join(short)}已经用完"
            else:
                seen[name, state] = "chances", "进了备选，按优先级和均衡比较后没有轮到"
    pairs = {pair for pair in candidates.pairs if {name for name, _ in pair} <= set(varied)}
    met = {pair for task in chosen for pair in itertools.combinations(sorted((item.dimension, item.state) for item in task.states), 2)} & pairs
    return Amounts(
        len(varied), sum(name in varied for name, _ in candidates.carriers), candidates.combinations, candidates.counted, spec.opportunities, arranged,
        tuple(Untried(*item, *why) for item, why in seen.items()), len(pairs), len(met),
        tuple(f"{a}={one} 与 {b}={two}" for (a, one), (b, two) in sorted(pairs - met)[:MOST_TOLD]))


def wished(matrix, required=(), discovery: int = 1, seed: int = 0, most: int = MOST_CANDIDATES) -> tuple[int, str] | None:
    """要几次机会，和怎样算出来的：各项操作用真正的选行办法试排，到做得成的状态都轮到为止，相加，再加开放发现的预留。

    互斥和前置条件都已算在内。必保任务更多时按必保任务算。没轮到的两两搭配不为它加次数。矩阵有问题的返回空，由规划去说明。
    """
    try:
        rules = read(matrix)
        known = _named(tuple(item for item in required if all((c.dimension, c.state) in rules.states for c in item.states)), rules)
    except (ContractError, Unsupported):
        return None
    rows = sum(enough(axes(rules, use), rules.rules_for(use), seed, named(known, item, use), most) for item in rules.directions for use in item.operators)
    told = f"各项操作试排到做得成的状态都轮到，合计 {rows} 次" if rows >= len(required) else f"必保任务 {len(required)} 项"
    return max(rows, len(required)) + discovery, told + (f"，加开放发现 {discovery} 次" if discovery else "")


def inherit(spec, matrix, before, carried, drawn=()) -> PlanResult:
    """接续的起点：一份还没有任何新任务的计划，只列出带来的位置。before 是父运行的矩阵，carried 是（位置，任务），drawn 是带来的图用到的视图。

    旧任务在新矩阵里的要求必须逐字相同，否则拿新说法判断旧成果，就不是当时实际派发的那一项了。
    带来的判断是照原来的取证条件作的。带来的方案必须看的和已经有图的视图，只要新旧矩阵里有一项关系用到它，这项关系看哪些视图就不能变，
    其中用到的视图按什么要求看也不能变。只改显示名称的、只改用不到的视图怎样看的不算。
    """
    try:
        spec, before = parse(SearchSpec, spec), normalize(parse(Matrix, before))
        rules = frozen(matrix, spec.matrix_ref)
        carried = [(parse(str, position, "位置"), parse(TaskSpec, task)) for position, task in carried]
        wanted = _check(spec, rules, True)
        for task in {task.id: task for task in (*(task for _, task in carried), *(item.task for item in spec.resumed))}.values():
            if _read(before, task) != _read(rules, task):
                raise ContractError(f"新矩阵里，任务“{task.text}”的要求或要看的视图与当时派发的不同，不能直接接续。请用原来的矩阵，或不带这一项")
        if key := _reseen(before, rules, {*drawn, *(view for _, task in carried for view in before.needed(task))}):
            raise ContractError(
                f"新矩阵改了“{rules.relations[rules.names[key]].label or key}”要看的视图或视图的要求，带来的图和判断是照原来的作的，不能直接接续。请用原来的矩阵，或不带用到它的方案")
    except ContractError as error:
        return PlanResult("INVALID_INPUT", reasons=(str(error),))
    except Unsupported as error:
        return PlanResult("UNSUPPORTED", reasons=(str(error),))
    return PlanResult("OK", _continued(spec, wanted, (), [task for _, task in carried], {}, tuple(
        Carried(position, task.id, digest(task)) for position, task in carried),
        isolated=rules.isolated, unplanned=(*(f"{item.relation}={item.effect}" for item in spec.fill), *(item.origin for item in spec.resumed), *([f"还差的 {spec.goal.count} 套"] if spec.goal else []))))


def _read(rules, task: TaskSpec):
    try:
        # 展示规范后来才加上的，方案照常带得来，图到了新运行再按规范重新核。
        return rules.brief(task), rules.for_relations(task)
    except KeyError:
        return None


def _reseen(before, rules, used: set[str]) -> str | None:
    """哪项关系改了要看的视图，或改了其中用到的视图按什么要求看。没有就为空。"""
    new = rules.sights()
    for key, seen in before.sights().items():
        now = new.get(rules.names.get(key), seen)
        mine, theirs = ([(view, text if view in used else None) for view, text in found] for found in (seen, now))
        if mine != theirs and used & {view for view, _ in (*seen, *now)}:
            return key
    return None


def unchanged(before, matrix, tasks) -> set[str]:
    """专业资料从 before 换到 matrix，哪几项任务的要求和取证条件没有变。只看这项任务用到的，不看版本号和别处的改动。与接续能不能带来用同一个判断。"""
    old, rules = normalize(parse(Matrix, before)), normalize(parse(Matrix, matrix))
    return {task.id for task in tasks if (found := _read(old, task)) and found == _read(rules, task) and not _reseen(old, rules, {*old.needed(task)})}


def _continued(spec, wanted, rows, tasks, resources, carried, **found) -> TaskPlan:
    return TaskPlan(**{
        "direction_order": (), "unselected": (), "excluded": (), "unresolved_limits": (), "truncated": 0, "algorithm": ALGORITHM, **found,
        "schema": "task-plan/1", "spec_ref": digest(spec), "matrix_ref": spec.matrix_ref, "rows": rows,
        "tasks": tuple({task.id: task for task in tasks}.values()), "resources": resources, "wanted": wanted, "carried": carried})


def _named(required, rules) -> tuple[RequiredTask, ...]:
    """必保任务点名的状态换成规范名。本次已经定下的本来就成立，不用再点。"""
    return tuple(
        replace(item, states=tuple(Chosen(*state) for state in rules.held(item.states) if state not in rules.rules.settled)) if item.states else item
        for item in required)


def _extend(spec, rules, wanted, state: SearchState, resources, answers, locks, beside, explored: set, reserved: set) -> PlanResult:
    """只安排获准补的缺项和续做的任务，每条各占不同的一行，连同出图放得下才算可行。放不下就报缺口，不替用户减少。

    获准补的图（beside）与新任务合在一起核，差一张也是缺口。已经够了的不补。锁定的关系不再改动。
    做过的和别处占着的任务，只在没有别的办法补这一项时才再做：用户点名要这一类，不因为做过就不补。
    """
    if doubtful := next((item for item in locks if item.recheck), None):
        raise ContractError(f"锁定“{doubtful.text}”待复核，不能据此规划：{doubtful.recheck}")
    if unknown := next((item for item in locks if item.relation not in rules.names), None):
        raise ContractError(f"锁定引用了不存在的关系 {unknown.relation}")
    fill = tuple(Aim(rules.names[item.relation], item.effect) for item in spec.fill)
    # 约定里的按能多交几份核。要单独占一份的，一份方案不同时抵两份，所以补哪一类都可能有用，不只是现在空着的那一类。
    asked, agreed = Counter((item.relation, item.effect) for item in fill), {(item.relation, item.effect) for item in state.wanted}
    counted = [item for item in fill if (item.relation, item.effect) in agreed]
    for (relation, effect), wished in asked.items():
        if (relation, effect) in agreed and wished > (left := gain(state, state.wanted, (Aim(relation, effect),) * wished)):
            raise ContractError(f"{relation}={effect} 现在还缺 {left} 个，获准补的有 {wished} 个，请改成实际缺的数量")
    if len(counted) > (left := gain(state, state.wanted, counted)):
        raise ContractError(f"约定的作用再补 {left} 份就够了，获准补的有 {len(counted)} 份，请改成实际缺的数量")
    if spec.goal:
        return _topped(spec, rules, wanted, state, resources, answers, locks, beside, explored, reserved)
    held = tuple(item.id for item in locks)
    resumed = tuple(replace(item, task=rebound(item.task, held)) for item in spec.resumed)
    for item in resumed:
        if changed := rules.touched(item.task, locks):
            raise ContractError(f"续做的“{item.task.text}”{_barred(changed)}")
    order = tuple(sorted((d.id for d in rules.directions), key=lambda name: text_digest(f"{spec.seed}:{name}")))
    pool, found, avoid = {item.task.id: item.task for item in resumed}, {}, explored | reserved

    def able(tasks, item: Aim) -> list[TaskSpec]:
        """能补这一项的各行。没做过的够用就只用没做过的。"""
        fit = [task for task in tasks if aims(task, item)]
        fresh = [task for task in fit if not {task.id, number(task, parted=True), toward(task, item).id} & avoid]
        return [toward(task, item) for task in (fresh if len(fresh) >= Counter(fill)[item] else fit)]
    if fill:
        asked_ = replace(spec, fill=fill, fixed=(*spec.fixed, *map(rules.holding, locks)))
        candidates = propose(asked_, rules, answers, order)
        if answers.needs:
            return PlanResult("NEEDS", needs=answers.needs, used=answers.used)
        if reason := _cramped(spec, candidates):
            return PlanResult("GAP", used=answers.used, reasons=(reason,))
        found = {"excluded": candidates.excluded, "truncated": candidates.truncated}
        free = [task for task in candidates.tasks if not rules.touched(task, locks)]
        for item in fill:
            if not any(aims(task, item) for task in free) and (ways := [rules.touched(task, locks) for task in candidates.tasks if aims(task, item)]):
                return PlanResult("GAP", used=answers.used, reasons=(f"能补 {item.relation}={item.effect} 的操作{_barred(min(ways, key=len))}",))
            pool |= {task.id: task for task in able(free, item)}
    required, kept = (*fill, *resumed), tuple(replace(item.fills, relation=rules.names[item.fills.relation]) for item in resumed if item.fills)
    if len(pool) > MOST_CANDIDATES:
        raise ContractError(f"一次最多接续 {MOST_CANDIDATES} 项，请分批")
    room = replace(spec, required=required)

    def spend(task: TaskSpec) -> dict[str, int]:
        return whole(rules, task)
    left = {name: max(resources.get(name, 0) - beside.get(name, 0), 0) for name in {*resources, *beside}}
    chosen, dropped = choose(pool.values(), room, left, order, spend) if required else ([], {})
    named = {item.task.id for item in resumed}
    stale = lambda tasks: sum(bool({task.id, number(task, parted=True)} & avoid) for task in tasks if task.id not in named)
    if fill and candidates.truncated and (not chosen or stale(chosen) > 0):
        # 备选只留了一部分，留的时候没有看费用，也没有让开做过的。每项操作多取几行，各项都从省的里面留够，再比一次。
        wide = propose(replace(asked_, max_candidates=MOST_CANDIDATES * sum(len(item.operators) for item in rules.directions)), rules, answers, order)
        thrift = lambda task: (sum(Fraction(cost, max(left.get(name, 0), 1)) for name, cost in spend(task).items()), task.id)
        cheap = {item.task.id: item.task for item in resumed}
        for item, count in Counter(fill).items():
            cheap |= {task.id: task for task in sorted(able([task for task in wide.tasks if not rules.touched(task, locks)], item), key=thrift)[:count]}
        again = choose(cheap.values(), room, left, order, spend)
        if again[0] and (not chosen or stale(again[0]) < stale(chosen)):
            (chosen, dropped), pool, found = again, cheap, {"excluded": wide.excluded, "truncated": max(wide.combinations - len(cheap), 0)}
    if required and not chosen or lacking(beside, resources):
        first = [f"带来的方案获准补 {beside['images']} 张图，也从余量里出"] if beside.get("images") else []
        reasons = _explain_gap(list(pool.values()), room, left, spend) if required and not chosen else lacking(beside, resources)
        return PlanResult("GAP", used=answers.used, reasons=(*first, *reasons))
    made = _matched(tuple(chosen), required)
    chosen.sort(key=lambda task: (task.priority, order.index(task.direction) if task.direction in order else len(order), task.id))
    rows = tuple(PlanRow(
        f"b{spec.round}", f"o{i}", task.id, digest(task), origin=getattr(made[task.id], "origin", None),
        fills=made[task.id].fills if isinstance(made[task.id], Resumed) else made[task.id]) for i, task in enumerate(chosen, 1))
    carried = tuple(Carried(key, item.task_id, digest(state.tasks[item.task_id])) for key, item in state.progress.items())
    return PlanResult("OK", _continued(
        spec, wanted, rows, [*pool.values(), *state.tasks.values()], resources, carried, direction_order=order, locks=locks, promised=_targets(state, (*fill, *kept)),
        unselected=tuple(Unselected(key, reason) for key, reason in dropped.items()), isolated=rules.isolated, **found), used=answers.used)


def _barred(changed) -> str:
    return f"会改动已锁定的{'、'.join(f'“{lock.text}”（{lock.relation}）' for lock in changed)}，要先解除"


def _targets(state: SearchState, fill) -> tuple[Want, ...]:
    """获准补的各类作用要做到几个：现在已有的，加上这次要补的。约定之外的也一样算。"""
    asked = Counter((item.relation, item.effect) for item in fill)
    shared = {(want.relation, want.effect): want.shared for want in state.wanted}
    have = owing(state, tuple(Want(*key, len(state.verdicts), shared.get(key)) for key in asked))
    return tuple(Want(item.relation, item.effect, len(item.candidates) + asked[item.relation, item.effect], item.shared) for item in have)


def _room_beside(chosen, opens, spec, rules, resources) -> bool:
    """没有写明的那次开放发现放得下：必保任务都在，它们和开放发现连同出图，资源都够。没有必保任务时，至少做得成一项定向任务。"""
    return any(
        not lacking(total(whole(rules, task) for task in (*firsts, *opens)), resources)
        for firsts in itertools.combinations(chosen, max(len(spec.required), 1)) if _covers_required(firsts, spec.required))


def _spare(chosen: list[TaskSpec], spec: SearchSpec, wanted) -> TaskSpec | None:
    """留作反馈改派的一项：换掉它不影响必保任务，也不丢掉唯一的突破办法。没有就不留。

    先选不冲着缺口去的，再选次序靠后的。留下它之后，至少还要有两项不同的任务先执行，否则不可能出现跨任务的依据。
    """
    def rest(task):
        return [other for other in chosen if other is not task]

    def aimed(task) -> bool:
        return any(aims(task, want) and not any(aims(other, want) for other in rest(task)) for want in wanted)
    free = [
        task for task in chosen
        if _covers_required(tuple(rest(task)), spec.required) and (not task.opens or task.opens in {t.opens for t in rest(task)})]
    return max(free, key=lambda task: (not aimed(task), chosen.index(task))) if free and len(chosen) > 2 else None


def _check(spec, rules, state) -> tuple[Want, ...]:
    """返回已换成规范关系的 wanted。"""
    if bool(state) != (spec.round > 1):
        raise ContractError("按已有搜索状态规划只用于接续：接续须给出状态，首次规划须为空")
    if spec.round > 1:
        if spec.mode != "PREPLAN" or spec.discovery or spec.required:
            raise ContractError("接续只补获准的缺项，不改派，不另留开放发现，也不重列必保任务")
        if spec.goal and (spec.fill or spec.resumed):
            raise ContractError("补足套数（goal）和补指定的缺项、续做的机会分开做，一次接续只写一种")
        if not spec.goal and spec.opportunities != len(spec.fill) + len(spec.resumed):
            raise ContractError("接续的机会数应等于获准补的缺项加上续做的任务数")
    elif spec.fill or spec.resumed:
        raise ContractError("fill 和 resumed 只用于接续")
    if any(item.id.startswith(LOCK) for item in spec.fixed):
        raise ContractError(f"固定项的编号不能以 {LOCK} 开头，这个前缀留给用户锁定的局部决定")
    for item in (*spec.fill, *(item.fills for item in spec.resumed if item.fills)):
        if item.relation not in rules.names:
            raise ContractError(f"接续{_missing(rules, item.relation)}")
        check_effect(rules.relations, replace(item, relation=rules.names[item.relation]), "fill")
    if spec.mode == "FEEDBACK_REASSIGN" and not spec.wanted:
        known = "、".join(rules.key_relations) or "矩阵还没有声明作用类"
        raise ContractError(f"反馈改派缺 wanted：请写明需要哪类作用，每条写 relation 和 effect。可用的关系：{known}")
    if spec.mode == "FEEDBACK_REASSIGN" and not spec.wait_s:
        raise ContractError("反馈改派缺 wait_s：请写明留下的机会最多等多少秒，至少为 1")
    if spec.round == 1 and not (spec.opportunities and spec.max_outputs):
        raise ContractError("机会数和最多方案份数至少为 1")
    if not 1 <= spec.max_candidates <= MOST_CANDIDATES:
        raise ContractError(f"备选行数上限应在 1 到 {MOST_CANDIDATES} 之间")
    for item in spec.fixed:
        if set(item.locks) - set(rules.defaults):
            raise ContractError(f"固定项 {item.id} 锁定了不存在的共同默认")
    found = []
    for item in spec.wanted:
        if item.relation in rules.aside.relations:
            # 要用的关系已隔离：其余照常，这一项一直记为还缺。
            found.append(item)
            continue
        if item.relation not in rules.names:
            raise ContractError(f"wanted {_missing(rules, item.relation)}")
        if not item.count:
            raise ContractError(f"wanted 里 {item.relation} 的数量为 0")
        found.append(replace(item, relation=rules.names[item.relation]))
        check_effect(rules.relations, found[-1], "wanted")
    if len({(item.relation, item.effect) for item in found}) < len(found):
        raise ContractError("wanted 里同一类作用写了两次")
    return tuple(found)


def _missing(rules, relation: str) -> str:
    reason = rules.aside.relations.get(relation)
    return f"要用的关系 {relation} 用不了：{reason}" if reason else f"引用了不存在的关系 {relation}"


def need(task: TaskSpec) -> dict[str, int]:
    """一行的资源需要。隔离生成时每份一次执行。"""
    return {**task.cost, "calls": task.outputs}


def needed(matrix, task: TaskSpec) -> tuple[str, ...]:
    """这项任务的一份方案要出哪几个视图的图。"""
    return read(matrix).needed(task)


def looked(matrix) -> tuple[str, ...]:
    """看图判断用得到的全部视图。"""
    return read(matrix).looked


def left(matrix, task: TaskSpec) -> tuple[str, ...]:
    """这项任务里还有哪些变量没有指定，留给创作者定。"""
    return read(matrix).left(task)


def isolated(matrix) -> tuple[Isolated, ...]:
    """矩阵里这次用不了、已经隔离的各处和原因。还没有计划时也能问。"""
    return read(matrix).isolated


def met(matrix, required, tasks) -> tuple[bool, ...]:
    """各项必保任务，在这些任务里有没有各占一项算数的。点名的状态已经用不了的，就是没有。"""
    rules, required = read(matrix), parse(tuple[RequiredTask, ...], required, "必保任务")
    able = [i for i, item in enumerate(required) if all((c.dimension, c.state) in rules.states for c in item.states)]
    named = _named(tuple(required[i] for i in able), rules)
    found = {able[n] for n in reserve(tasks, named).values()}
    return tuple(i in found for i in range(len(required)))


def serving(matrix, required, tasks) -> dict[str, frozenset]:
    """每项任务能抵第几项必做的。与 met 同一个口径，一次算完。"""
    rules, required = read(matrix), parse(tuple[RequiredTask, ...], required, "必保任务")
    able = [i for i, item in enumerate(required) if all((c.dimension, c.state) in rules.states for c in item.states)]
    named = _named(tuple(required[i] for i in able), rules)
    return {task.id: frozenset(i for i, item in zip(able, named) if satisfies(task, item)) for task in tasks}


def brief(matrix, task: TaskSpec) -> tuple[str, ...]:
    """这项任务要求做什么，逐句列出。交给创作方的和请主责判断响应的都从这里取。"""
    return read(matrix).brief(task)


def holding(matrix, lock: Lock) -> FixedItem:
    """一项锁定写成交给新任务照做的固定项。"""
    return read(matrix).holding(lock)


def meaning(matrix, relation: str, effect: str) -> str | None:
    """一项关系上的一类作用在这份矩阵里的含义，写成校验值。两份矩阵得到的不同，说的就不是同一件事。"""
    return read(matrix).meaning(relation, effect)


def touched(matrix, task, locks) -> tuple[Lock, ...]:
    """这项任务会改动哪几项锁定的关系，与接续规划时的拒绝用同一个判断。"""
    return read(matrix).touched(task, locks)


def whole(rules, task: TaskSpec) -> dict[str, int]:
    """一行从构思做到全部必要视图都有图，一共要多少。每张图一次执行。"""
    pictures = len(rules.needed(task)) * task.outputs
    return total([need(task), {"calls": pictures, "images": pictures} if pictures else {}])


def total(needs) -> dict[str, int]:
    found = Counter()
    for item in needs:
        found.update(item)
    return dict(found)


def lacking(wanted: dict[str, int], left: dict[str, int]) -> list[str]:
    """哪几项不够，各差在哪里。"""
    return [f"{name} 需要 {amount}，{_available(name, max(left.get(name, 0), 0), left)}" for name, amount in sorted(wanted.items()) if amount > left.get(name, 0)]


UNSET = "授权里没有写明可用几张，先向用户问清，再写进授权或增额"


def _limits(tasks, spec, resources, spend) -> list[tuple[str, int, object]]:
    """（名称，可用量，某行占用量）。所有硬限用同一方式核对。没有写明的不派，原因照实写，见 _available。"""
    names = sorted({name for task in tasks for name in spend(task)})
    return [
        ("机会", spec.opportunities, lambda task: 1),
        ("方案份数", spec.max_outputs, lambda task: task.outputs),
        *((name, resources.get(name, 0), lambda task, name=name: spend(task).get(name, 0)) for name in names),
    ]


def _available(name: str, available: int, resources) -> str:
    """还能用多少，对外怎样说。授权没有写明可出几张图的，不写成 0。"""
    return UNSET if name == "images" and name not in resources else f"可用 {available}"


def _covers_required(combination, required) -> bool:
    """每项必保任务各占不同的一行。"""
    return not required or len(combination) >= len(required) and len(reserve(combination, required)) == len(required)


def _matched(combination, required) -> dict | None:
    """哪一行（任务编号）顶哪一项必保的，各占不同的一行。凑不齐就为空。"""
    if not required:
        return {}
    for i, task in enumerate(combination):
        if satisfies(task, required[0]) and (rest := _matched(combination[:i] + combination[i + 1:], required[1:])) is not None:
            return {task.id: required[0], **rest}
    return None


def _combinations(tasks, most: int | None = None):
    return (c for size in range(1, min(len(tasks), len(tasks) if most is None else most) + 1) for c in itertools.combinations(tasks, size))


def _even(tasks) -> list[tuple]:
    """机会先在各方向之间均衡，再看各方向自己的状态、搭配各用到几成。

    一个方向的机会够它把状态各做一遍了，就不再往上加。后两级按比例算，变量多、拆得细的方向不因此占先。
    搭配只算备选里做得成的。只有一种取值的不参加，所以没有写多个状态的矩阵不受影响。
    """
    found: dict[str, dict] = {}
    marks = {task.id: _marks(task) for task in tasks}
    for task in tasks:
        for name, value in marks[task.id]:
            found.setdefault(task.direction, {}).setdefault(name, set()).add(value)
    found = {direction: {name: values for name, values in mine.items() if len(values) > 1} for direction, mine in found.items()}
    found = {direction: mine for direction, mine in found.items() if mine}
    if not found:
        return []
    enough = {**{task.direction: 1 for task in tasks}, **{direction: max(map(len, mine.values())) for direction, mine in found.items()}}
    single, double, bits = {}, {}, {}
    for task in tasks:
        mine = [mark for mark in marks[task.id] if mark[0] in found.get(task.direction, ())]
        single[task.id] = sum(1 << bits.setdefault((task.direction, mark), len(bits)) for mark in mine)
        double[task.id] = sum(1 << bits.setdefault((task.direction, pair), len(bits)) for pair in itertools.combinations(mine, 2))

    def shares(table: dict[str, int]):
        """各方向用到几成，相加。"""
        whole = {direction: functools.reduce(int.__or__, (table[task.id] for task in tasks if task.direction == direction), 0) for direction in found}

        def value(c) -> Fraction:
            got = functools.reduce(int.__or__, (table[task.id] for task in c), 0)
            return sum((Fraction((got & full).bit_count(), full.bit_count()) for full in whole.values() if full), Fraction(0))
        return value

    def spread(c) -> tuple[int, ...]:
        count = Counter(task.direction for task in c)
        return tuple(sorted(min(count[direction], most) for direction, most in enough.items()))
    return [("", spread), ("", shares(single)), ("", shares(double))]


def _marks(task: TaskSpec) -> list[tuple]:
    """这一行指定的专业变量状态和方法参数。"""
    return [(("s", item.dimension), item.state) for item in task.states] + [(("p", name), value) for name, value in sorted(task.parameters.items())]


def choose(tasks, spec, resources, direction_order, spend=need) -> tuple[list[TaskSpec], dict[str, str]]:
    """按架构第 4.2.1 节逐级比较。返回入选行与其余各行的落选原因。spend 是一行要用多少，缺省只算构思。"""
    tasks = sorted(tasks, key=by_row)
    limits = _limits(tasks, spec, resources, spend)
    left = [
        c for c in _combinations(tasks, spec.opportunities)
        if all(sum(map(amount, c)) <= available for _, available, amount in limits)
        and _covers_required(c, spec.required)
    ]
    dropped: dict[str, str] = {}
    for task in tasks:
        short = [f"{name} 需要 {amount(task)}，{_available(name, available, resources)}" for name, available, amount in limits if amount(task) > available]
        if short:
            dropped[task.id] = "；".join(short)
        elif not any(task in c for c in left):
            dropped[task.id] = "没有同时满足必保任务与各项限额的组合能包含它"

    for label, value, best, before, left in compare(left, tasks, direction_order, even=True):
        for task in tasks:
            if task.id not in dropped and not any(task in c for c in left):
                mine = max(value(c) for c in before if task in c)
                dropped[task.id] = (
                    f"含此行的组合最多{label.format(mine)}，入选组合{label.format(best)}" if label
                    else "各项比较均并列，按记录的种子次序选了其他行"
                )
    return (list(left[0]) if left else []), dropped


def compare(left, tasks, direction_order, even: bool = False):
    """逐级比较各组合。每级给出比法、最好值，以及比较前后留下的组合。

    even 表示还要比机会均衡、状态和搭配。反馈改派不比这几级，用户已经同意的改派不因换版而变。
    """
    priorities = sorted({task.priority for task in tasks})
    limit_priorities = sorted({task.opens_priority for task in tasks if task.opens})
    tiers = [
        *(
            (f"解除 {{}} 个优先级 {p} 的共同限制" if len(limit_priorities) > 1 else "解除 {} 个已核实的共同限制",
             lambda c, p=p: len({t.opens for t in c if t.opens and t.opens_priority == p}))
            for p in limit_priorities
        ),
        *(
            (f"覆盖 {{}} 个优先级 {p} 的方向" if len(priorities) > 1 else "覆盖 {} 个方向", lambda c, p=p: len({t.direction for t in c if t.priority == p}))
            for p in priorities
        ),
        ("包含 {} 种不同作用机制", lambda c: len({t.mechanism for t in c})),
        ("", lambda c: tuple(name in {t.direction for t in c} for name in direction_order)),
        ("覆盖 {} 项指定联动", lambda c: len({link for t in c for link in t.links})),
        *(_even(tasks) if even else ()),
        ("安排 {} 个不同任务", len),
        ("", lambda c: tuple(t in c for t in tasks)),
    ]
    for label, value in tiers:
        if "机制" in label and not all(t.mechanism for c in left for t in c):
            continue
        best = max(map(value, left), default=None)
        kept = [c for c in left if value(c) == best]
        yield label, value, best, left, kept
        left = kept


def _explain_gap(tasks, spec, resources, spend=need) -> list[str]:
    """列出光是满足必保任务就已超出的限额。"""
    if lost := [item for item in spec.required if isinstance(item, Aim) and not any(satisfies(task, item) for task in tasks)]:
        return [f"矩阵里没有还能用来补 {item.relation}={item.effect} 的操作（操作须在 fills 写明它）" for item in dict.fromkeys(lost)]
    if not tasks:
        return ["没有可用备选"]
    missing = [r for r in spec.required if not any(satisfies(t, r) for t in tasks)]
    if missing:
        return [
            " ".join(filter(None, [f"必保任务 {r.direction}", r.operator, "、".join(f"{c.dimension}={c.state}" for c in r.states)])) + " 没有可用备选" for r in missing]
    # 多带几行只会用得更多，正好各占一行的就是最省的。没有必保的也至少要排一行。
    enough = [c for c in itertools.combinations(tasks, len(spec.required) or 1) if _covers_required(c, spec.required)]
    reasons = [
        f"{name}至少需要 {least}，{_available(name, available, resources)}"
        for name, available, amount in _limits(tasks, spec, resources, spend)
        if (least := min((sum(map(amount, c)) for c in enough), default=0)) > available
    ]
    if not enough and spec.round > 1:
        return ["可用的做法不够各补一项，有几项缺口只能靠同一项任务去补"]
    return reasons or ["各项限额单独都够，合在一起没有可行组合"]
