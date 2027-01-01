"""接续：从父运行挑出要带来的方案、图、判断和决定，合成新运行的全部输入。只读父运行，不登记，不生成。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cache
from typing import NamedTuple

import cie
from contracts.codec import digest, parse
from contracts.review import UNKNOWN, Brought, Continuation, Trait
from contracts.search import LOCK, Aim, Commission, Goal, Ideas, Matrix, Resumed, SearchSpec, TaskPlan
from harness import Refused
from harness.core import DRAWN
from studio.apart import settle
from studio.review import taken

# 带来的回答和用户决定。演练的另有一份，各自原样带来。
ANSWERED = ("judgment", "viewing", "observation", "appraisal", "interchange", "ranking", "echo", "merge", "rehearsal-merge")
CHOSEN, LOCKED = ("choice", "rehearsal-choice"), ("lock", "rehearsal-lock")


@dataclass(frozen=True)
class Recounted(Commission):
    """接续时另写了一共要几套的生效约定。只换套数，要几种不同是另一项约定，照委托原来的，不跟着变多变少。"""

    ideas: Ideas | None = None


def agreed(inputs: dict) -> Commission | None:
    """这次运行按哪份约定核。接续时另写明一共要几套的，以那个数为准，其余照委托。委托原件和由它编号的问题都不变。"""
    if not (given := inputs.get("commission")):
        return None
    commission, goal = parse(Commission, given), (inputs.get("continuation") or {}).get("goal")
    if not goal:
        return commission
    return _recounted(commission, parse(Goal, goal))


def _recounted(commission: Commission, goal: Goal) -> Commission:
    return Recounted(**{**vars(commission), "goal": goal, "ideas": commission.ideas})


def prepare(studio, parent: str, asked: dict, matrix) -> tuple[dict, list[tuple[str, str]]]:
    """返回新运行的输入（授权除外）和要原样带来的记录。asked 是用户指定的范围，缺什么、续什么都以它为准。"""
    harness = studio.harness
    inputs, (old, before, plan, _) = studio.inputs(parent), studio._saved(parent)
    rules = parse(Matrix, matrix) if matrix is not None else before
    pool, (seen, places, _) = studio._pool(parent), studio._look(parent)
    known = {item["id"]: item for item in pool["candidates"]}
    names = list(known) if asked["candidates"] is None else list(dict.fromkeys(asked["candidates"]))
    if absent := [name for name in names if name not in known]:
        raise Refused("NOT_FOUND", f"运行 {parent} 现在没有方案 {'、'.join(absent)}，不能从它接续")
    spots = {name: place for place, mine in pool["placed"].items() for name in mine}
    tasks = {task.id: task for task in plan.tasks}
    brought = tuple(Brought(
        candidate=name, position=spots[name], task=tasks[known[name]["task_id"]], **_origin(pool, spots[name], parent),
        previews=tuple(replace(item, flaw=None, lost=False) for item in places.pictures() if item.candidate == name),
        held=tuple(key for key in seen.held.get(name, ()) if key not in tasks[known[name]["task_id"]].constraints),
    ) for name in names)
    views = asked["views"]
    allowed = {f"{name}/{view.id}" for name in names for view in rules.views}
    if views is not None and (wrong := sorted(set(views) - allowed)):
        raise Refused("INVALID_INPUT", f"获准补的图应写作“带来的方案/视图”：{'、'.join(wrong)}")
    resumed = tuple(_unsent(studio, parent, place) for place in asked["resumed"])
    if asked.get("count") is not None and (asked["fill"] or resumed):
        raise Refused("INVALID_INPUT", "一共要几套（count）和补指定的缺项、续做的机会分开做，一次接续只写一种")
    if not (asked["fill"] or resumed or brought):
        raise Refused("INVALID_INPUT", "没有写明带来哪些方案、补哪些缺项或续做哪些机会")
    same = {item.id: item.same_as for item in rules.relations if item.same_as}

    def named(relation: str) -> str:
        return named(same[relation]) if relation in same else relation
    fill = tuple(replace(aim, relation=named(aim.relation)) for aim in (parse(Aim, item) for item in asked["fill"]))
    spec = _spec(parse(Commission, inputs["commission"]), old, rules, fill, resumed, brought)
    goal = (inputs.get("continuation") or {}).get("goal")
    if count := asked.get("count"):
        goal = Goal(count, parse(Commission, inputs["commission"]).goal.rule if inputs["commission"].get("goal") else "exact", f"接续时写明一共要 {count} 套")
        spec = _topped(studio, parent, spec, rules, agreed(inputs), goal, names, {*known} - {*names})
    content = Continuation("continuation/1", parent, brought, tuple(asked["resumed"]), None if views is None else tuple(views), basis=asked.get("basis"), goal=goal and parse(Goal, goal), unsure={
        lock.relation: lock.recheck for lock in seen.locks if lock.recheck and lock.candidate not in names})
    # 接不上的在登记之前就说明，不留下一个做不了的运行。
    found = cie.inherit(spec, rules, before, [(item.position, item.task) for item in brought], {image.view for item in brought for image in item.previews})
    if found.status != "OK":
        raise Refused(found.status, found.reasons[0])
    given = {"commission": inputs["commission"], "matrix": rules, "spec": spec, "continuation": content, "asked": asked}
    if "rehearsal" in inputs:
        given["rehearsal"] = True
    return given, _copies(harness, parent, brought)


def _origin(pool: dict, position: str, parent: str) -> dict:
    """这个位置的原返来自哪次运行的哪笔请求。再次接续的，仍指向最初那次。"""
    if item := pool["carried"].get(position):
        return {name: item[name] for name in ("run", "request_id", "executor", "visible")}
    place = next(item for item in pool["positions"] if item["position"] == position)
    row = next(row for row in place["requests"] if row["request_id"] == place["items"][0]["request_id"])
    return {"run": parent, "request_id": row["request_id"], "executor": place["executor"], "visible": row["visibility"] == "confirmed"}


def uses(inputs: dict) -> set[str]:
    """这次接续要用到哪几种用途：有新任务就要构思，要看图的矩阵还要出预览图，只补图的只要预览图。"""
    spec, carry, seen = parse(SearchSpec, inputs["spec"]), parse(Continuation, inputs["continuation"]), parse(Matrix, inputs["matrix"]).views
    tasks = bool(spec.opportunities)
    return {*(["ideation"] if tasks else []), *(["preview"] if seen and (tasks or carry.views != ()) else [])}


def _unsent(studio, parent: str, place: str) -> Resumed:
    """父运行里还没有派发的一个机会：原计划的任务，和它答应补的缺项。真正接过来时还要在保存计划的写事务里再核。"""
    harness = studio.harness
    plan = parse(TaskPlan, harness.recorded(parent, "plan").get("plan") or studio._saved(parent)[2])
    row = next((row for row in plan.rows if f"{row.batch}/{row.opportunity}" == place), None)
    if not row:
        raise Refused("NOT_FOUND", f"运行 {parent} 的计划里没有机会 {place}")
    view = harness.query(parent)
    if taken := next((item["run"] for item in view["continued"] if item["position"].startswith(f"{place}/")), None):
        raise Refused("CONFLICT", f"运行 {parent} 的机会 {place} 已由运行 {taken} 接续，要再接着做请从那次运行接续")
    if any(item["position"].startswith(f"{place}/") for item in view["revoked"]):
        raise Refused("CONFLICT", f"运行 {parent} 的机会 {place} 已由用户单独撤权，不能原样续做")
    if sent(view["positions"], place):
        raise Refused("CONFLICT", f"运行 {parent} 的机会 {place} 已经派发，或说不清执行端是否收下，不能另行续做。先在那次运行里执行 resume")
    studio.unagreed(parent, place)
    return Resumed(f"{parent}/{place}", next(task for task in plan.tasks if task.id == row.task_id), row.fills)


def sent(positions, place: str) -> bool:
    """这个机会有没有交出去过。能证明从未被收下的不算。"""
    return any(taken(item["requests"]) for item in positions if item["position"].startswith(f"{place}/"))


def _spec(commission: Commission, old: SearchSpec, rules: Matrix, fill, resumed, brought) -> SearchSpec:
    """沿用父运行冻结的规范，只换成这次获准的范围。旧任务当时带着的锁定要求留在 past，只用来读懂它们。"""
    worn = {key for item in (*brought, *resumed) for key in item.task.constraints if key.startswith(LOCK)}
    past = {item.id: item for item in old.past if item.id in worn}
    # 只补指定的作用，所以只看写了这几类作用的操作。接续不留开放发现，开放发现也不能写 fills，不用算。
    most = max((use.outputs for direction in rules.search_directions for use in direction.operators if set(use.fills) & set(fill)), default=1)
    return replace(
        old, matrix_ref=digest(rules), goal=None, fixed=commission.fixed, past=tuple(past.values()),
        required=(), estimate=None, mode="PREPLAN", wait_s=None, discovery=0, discovery_spare=False, round=old.round + 1, fill=fill, resumed=resumed,
        opportunities=len(fill) + len(resumed), max_outputs=len(fill) * most + sum(item.task.outputs for item in resumed), tried=())


def _topped(studio, parent: str, spec: SearchSpec, rules: Matrix, commission: Commission, goal: Goal, names, left) -> SearchSpec:
    """连同带来的、别处已经补出来的，一共要几套，这次还要新做几套。"""
    owe = owing(studio, parent, rules, _recounted(commission, goal), {*names}, left)
    told = f"一共要{cie.RULES[goal.rule]} {goal.count} 套，{owe.told}"
    if owe.most <= 0:
        if owe.ready or owe.held:
            raise Refused("CONFLICT", f"{told}，不用新做，没有派发。{owe.next}")
        return replace(spec, estimate=f"{told}，不用新做")
    if owe.least <= 0:
        raise Refused("CONFLICT", f"{told}。现在说不准要不要新做，没有派发。{owe.next}")
    each = [use.outputs for direction in rules.search_directions for use in direction.operators]
    turns = -(-owe.least // max(min(each), 1))
    return replace(spec, goal=replace(goal, count=owe.least), opportunities=turns, max_outputs=turns * max(each), estimate=f"{told}，这次新做 {owe.least} 套")


def line(runs: dict, at: str) -> list[str]:
    """这次运行和它一路接续自的各次，由近到远。"""
    found = [at]
    while runs.get(found[-1]):
        found.append(runs[found[-1]]["parent"])
    return found


def omitted(studio, above: list[str]) -> set[str]:
    """一路接续下来，点名带来时明确没有带的。above 见 line。接续之后父运行才做出来的，当时还没有，不算没有带。补套数和补作用都只问这里。"""
    harness, runs, found = studio.harness, studio.harness.runs(), set()
    for run in above[:-1]:
        chosen, parent = harness.recorded(run, "input")["asked"]["candidates"], runs[run]["parent"]
        if chosen is not None:
            born, since = harness.own(parent, ("candidate",)), harness.opened(run)
            found |= {name for name in harness.recorded(parent, "candidate") if since is None or born.get(name, 0) < since} - {*chosen}
    return found


def others(studio, at: str, above: list[str], skip: str | None = None) -> list[str]:
    """同一份委托、同一种用途，已经有计划的各次运行：自己接续自的各次，和别的接续。各自从头另做的不算，那是另一次探索。

    首次运行核自己的（skip 是它自己），只看从它接续出去的：从头另做是另一次探索，别的探索和它们的接续既拦不住它，也替不了它。派发、清单和提示都从这里取范围。
    """
    # 先读同一份委托的，再读全部的：两遍之间别的会话新开了运行，也一定查得到。
    harness, kin = studio.harness, studio.harness.akin(at, "commission")
    runs, rehearsal = harness.runs(), studio.rehearsal(at)
    tree = skip == at and not runs[at]
    return [run for run in kin if run != skip and (at in line(runs, run) if tree else run in above or runs[run]) and studio.rehearsal(run) == rehearsal and harness.recorded(run, "plan")]


class Known:
    """一次计算里，每次运行只读一遍：现在的搜索状态（直接调用），和现在占着哪几个位置（coming）。given 是已经算好的。用完就丢，不跨两次计算留着。"""

    def __init__(self, studio, given: dict | None = None):
        self._read, self._given, self.coming = cache(studio._followed), given or {}, cache(lambda run: studio.coming(run, self))
        self.stage = cache(lambda run: studio._stages(run, self(run).state))
        self.brought = cache(lambda run: {item.position for item in studio._saved(run)[2].carried})

    def own(self, run: str) -> dict:
        """这次运行自己的位置。带来的归真正做它的那次运行：别处做成什么、做过什么、能不能抵，都从这里取，经别人转一手也不变。"""
        return {key: place for key, place in self(run).state.progress.items() if key not in self.brought(run)}

    def __call__(self, run: str):
        return self._given.get(run) or self._read(run)


# 还没有结果，又没有在做的：图还能补但没有发（blank），或自己不会再往下走（shut）。不占缺额，谁先做算谁的。
STUCK = ("blank", "shut")


def deadlocked(know: Known, run: str) -> set[str]:
    """这次运行里等不到判断的方案：必要的图撤了权、没有准这次出，或出坏了要用户决定。不叫人先把它判完。"""
    stage, state = know.stage(run), know(run).state
    return {name for key, place in state.progress.items() if stage[key] == "shut" for name in place.candidates if name not in state.verdicts}


def explored(runs: list[str], know: Known) -> dict[str, str]:
    """真的做过的任务 → 在哪次运行做的。只从各次运行的执行记录取，不留副本，也不一代抄一代。

    只计划、没有派发的不在里面，改判、撤权也抹不掉做过的。runs 按开出的先后给，所以带来的算在原来做它的那次名下。
    """
    found = {}
    for run in runs:
        for place in know.own(run).values():
            if place.sent:
                found.setdefault(place.task_id, run)
    return found


class Said:
    """同一套方案在几次运行里说法不一，听谁的。补套数和补作用都只问这里。

    接续时只带来、没有自己判过的不算说过：那是上一次的旧话，不能拿来压过后来的更正。states 是各次运行现在的搜索状态。
    """

    def __init__(self, studio, states: dict):
        self.studio, self.states, self.seen, self.kept = studio, states, {}, {}
        for run, state in states.items():
            for name in (name for place in state.progress.values() if place.state == "returned" for name in place.candidates):
                self.seen.setdefault(name, []).append(run)

    def verdict(self, run: str, name: str) -> str | None:
        """这次运行里现在记着的，合格、不合格还是待核。没有判的为空。"""
        if run not in self.kept:
            self.kept[run] = self.states[run].verdicts if run in self.states else {item.candidate: item for item in self.studio._look(run)[0].verdicts}
        return (found := self.kept[run].get(name)) and found.verdict

    def spoke(self, run: str, name: str) -> int:
        """这次运行自己就这一套最近一次说话的序号，没有说过为 0。判过、重看过都算。带来时判过、现在因为依据变了要重判的，也是它自己改的。"""
        harness = self.studio.harness
        asked, own = {key for key, item in harness.recorded(run, "question").items() if item["subject"] == name}, harness.own(run, ("observation", "appraisal"))
        last = max((own[key] for key in asked & own.keys()), default=0)
        return last or (harness.mark(run) if self.verdict(run, name) is None and asked & harness.recorded(run, "appraisal").keys() else 0)

    def near(self, above: list[str], name: str) -> tuple[str | None, str | None]:
        """手里的一套：听这条接续线上离得最近、自己说过话的那次。都没有说过的，同不在手里的一样问。"""
        run = next((run for run in above if self.spoke(run, name)), None)
        return (run, self.verdict(run, name)) if run else self.last(name)

    def last(self, name: str) -> tuple[str | None, str | None]:
        """不在手里的一套：几处说法一样就是它，不一样的听最后一次亲自说的。"""
        runs = self.seen.get(name, [])
        if len({self.verdict(run, name) for run in runs}) > 1:
            runs = [max(runs, key=lambda run: self.spoke(run, name))]
        return (runs[0], self.verdict(runs[0], name)) if runs else (None, None)


def does(state, name: str, aim: Aim | None = None) -> frozenset:
    """这一份抵哪几类作用，写作（关系，作用）。判了合格的，只算看清了的。还没有判完的，看清了的照看清的，那一项关系还没有看清的先按原来冲着的 aim 算。

    派发、恢复、占用和清单都从这里取：做成了别的，就抵做成的那一类，不再抵原来那一类。
    """
    sure = {key: trait.effect for key, trait in found.traits.items() if trait.level == "confirmed"} if (found := state.features.get(name)) else {}
    settled = (ruling := state.verdicts.get(name)) and ruling.verdict == "qualified"
    return frozenset(sure.items()) | ({(aim.relation, aim.effect)} if aim and aim.relation not in sure and not settled else frozenset())


class Reached(NamedTuple):
    """别处做成了什么。ready、held、unsure 见 Owing。have 是手里合格的。features、verdicts 是手里的和别处做成的合在一起，各看出了什么、判成什么。"""

    have: set[str]
    ready: dict[str, list[str]]
    held: dict[str, int]
    unsure: dict[str, list[str]]
    features: dict
    verdicts: dict

    def joined(self, state):
        """这一次的状态，连同别处做成的。手里的照这一次现在的说法，别处的才从那边读。"""
        return replace(state, features={**self.features, **state.features}, verdicts={**self.verdicts, **state.verdicts})


@dataclass(frozen=True)
class Owing:
    """还差几份。least 是没有结果的、待核的都算上，至少还差的，most 是都不算、最多还差的。

    ready 是别的运行已经补出来的合格方案，held 是还没有结果或待核的份数，unsure 是照旧版专业资料判的、现在要求变了的。given 是手里的和别处补出的各份看出了什么、判成什么。
    做过哪些任务不在这里，见 explored：还差几份和某一项任务做没做过，是两件事。
    """

    least: int
    most: int
    ready: dict[str, list[str]]
    held: dict[str, int]
    unsure: dict[str, list[str]]
    given: tuple[dict, dict]
    told: str
    next: str


def owing(studio, at: str, rules: Matrix, commission: Commission, names: set[str], left=frozenset(), planned: bool = True, skip: str | None = None, know=None) -> Owing:
    """站在运行 at 看，手里有 names 这几份，照这份约定还差几份。套数按方案身份数，几种不同另数，差得多的那个说了算。

    别处能抵新做的：同一份委托、同一种用途的接续里补出来的合格方案，和自己接续自的各次里后来改判合格的。没有结果的、待核的先占着，免得重复做。
    手里的这几份合不合格，别处的旧说法翻不了案，听谁的见 Said。
    别处计划好、没有派发的，现在去执行还会发才占着，见 Studio.coming。planned 为假时都不算，谁先交出去算谁的。
    不算的：判了不合格的，撤了权的，一路上点名带来时明确没有带的（left 是这一次没有带的），和各自从头另做的——那是另一次探索。
    专业资料换过版的，只看那项任务的要求变没变。变了的待核，不当成有，也不当成没有。skip 是不看的运行，就是自己。看哪几次见 others。
    know 见 Known，同一次计算里一路传下去。
    """
    know = know or Known(studio)
    have, ready, held, unsure, features, verdicts = reached(studio, at, rules, names, left, planned, skip, know)
    group, waiting = studio._joined(at, rules, features, verdicts, names)[0], sum(name not in verdicts for name in {*names} - deadlocked(know, at))
    unruled = sorted(name for name in names if name in verdicts and verdicts[name].verdict == "pending")
    unknown, count = waiting + len(unruled) + sum(held.values()) + sum(map(len, unsure.values())), commission.goal.count if commission.goal else 0
    kinds = commission.ideas.count if commission.ideas else 0
    told = [*([f"带来的里合格的有 {len(have)} 套"] if names else []), *(f"运行 {run} 已经补出 {len(found)} 套" for run, found in ready.items()),
            *(f"运行 {run} 还有 {number} 份没有结果或待核" for run, number in held.items()),
            *(f"运行 {run} 有 {len(found)} 套是照旧版专业资料判的，要求已经变了，待核" for run, found in unsure.items()),
            *([f"合格又两两确实不同的有 {len(group.least())} 套"] if kinds else []), *([f"带来的里还有 {waiting} 份没有判"] if waiting else []),
            *([f"带来的里有 {len(unruled)} 份待核"] if unruled else [])]
    steps = [f"对运行 {at} 执行 deliver，把没有判完的判完"] if waiting else []
    steps += [f"在运行 {at} {settle(unruled)}"] if unruled else []
    steps += [f"对运行 {run} 执行 resume 和 deliver，等它有结果，待核的判完" for run in held]
    steps += [f"运行 {run} 的那几套仍想用，从它接续，沿用它的专业资料。不想用，另开运行从头做" for run in unsure]
    steps += [f"要看已经补出的，对运行 {'、'.join(ready)} 执行 deliver。还要更多，把一共要几套写大，或从那次运行接续"] if ready and not steps else []
    if kinds and not steps:
        steps.append(f"对运行 {at} 执行 deliver，把分不清是不是不同的核清")
    least, most = (max(count - suits, kinds - apart) for suits, apart in ((len(group.names) + unknown, group.most() + unknown), (len(group.names), len(group.least()))))
    return Owing(least, most, ready, held, unsure, (features, verdicts), "，".join(told), "先" * bool(held or waiting or unruled) + "。".join(steps))


def reached(studio, at: str, rules: Matrix, names: set[str], left, planned: bool, skip: str | None, know: Known) -> Reached:
    """站在运行 at 看，手里有 names 这几份，别处做成了什么。补套数、补作用、派发和清单都从这一处取。各项的意思见 owing。"""
    above = line(studio.harness.runs(), at)
    left = {*left} | omitted(studio, above)
    seen = studio._look(at)[0]
    features, verdicts = ({item.candidate: item for item in found if item.candidate in names} for found in (seen.features, seen.verdicts))
    have, ready, held, unsure = {name for name, item in verdicts.items() if item.verdict == "qualified"}, {}, {}, {}
    said = Said(studio, {other: know(other).state for other in others(studio, at, above, skip)})
    # 一套归真正做它的那次运行。从头另做的那次不算在内，别人从它接续、把它带过去，也不算。
    made = {name for other in said.states for place in know.own(other).values() for name in place.candidates}
    # 每一套只听一处：（哪次运行，怎么说）。手里合格的、明确没有带的不用问。
    heard = {name: said.near(above, name) if name in names else said.last(name) for name in said.seen if name not in left | have and name in made | {*names}}
    for other, state in said.states.items():
        before, coming = studio._saved(other)[1], know.coming(other) if planned else ()
        same = {*state.tasks} if before == rules else cie.unchanged(before, rules, state.tasks.values())
        for key, place in state.progress.items():
            if place.state == "unclear" or key in coming and not place.candidates:
                held[other] = held.get(other, 0) + 1
            for name in sorted({*place.candidates} & heard.keys()) if place.state == "returned" else ():
                who, ruling = heard[name]
                if who != other:
                    continue
                verdict = state.verdicts.get(name)
                # 手里的没有判、待核，下面另算。带来时不合格、这里没有再判过的，别处后来改为待核，也先等它判完。
                if ruling in (None, "pending") and (key in coming or know.stage(other)[key] not in STUCK) and (name not in names or name in verdicts and verdicts[name].verdict == "rejected"):
                    held[other] = held.get(other, 0) + 1
                elif ruling == "qualified":
                    (ready if place.task_id in same else unsure).setdefault(other, []).append(name)
                    if place.task_id in same:
                        found, keys = state.features[name], next(iter(features.values()), state.features[name]).traits
                        features[name], verdicts[name] = found if before == rules else _reread(found, keys, before, rules), verdict
    return Reached(have, ready, held, unsure, features, verdicts)


def _reread(feature, keys, before: Matrix, rules: Matrix):
    """换过版的专业资料下看出的作用，拿到现在这一版作不作数：说法没有变的才作数，其余记看不清。"""
    return replace(feature, traits={key: trait if (trait := feature.traits.get(key)) and cie.meaning(before, key, trait.effect) == cie.meaning(rules, key, trait.effect) else Trait(UNKNOWN, "claimed") for key in keys})


def _copies(harness, parent: str, brought) -> list[tuple[str, str]]:
    """带来的记录。只涉及带来的方案和图的才带，别的方案和它们的判断不进新运行。"""
    names, shown = {item.candidate for item in brought}, {image.ref for item in brought for image in item.previews}
    images, saved = harness.recorded(parent, "image"), harness.recorded(parent, "candidate")
    kept = {key for key, item in images.items() if not item["source"].startswith(DRAWN) or item["ref"] in shown}
    foreign = {*(set(saved) - names), *(item["ref"] for key, item in images.items() if key not in kept)}
    questions = harness.recorded(parent, "question")
    related = {
        key for key, item in questions.items()
        if not foreign & {*item["materials"], item["subject"]} and not any(name in item["text"] for name in foreign)}
    looks = {f"{image.candidate}/{image.request_id}" for item in brought for image in item.previews}
    found = [("image", key) for key in sorted(kept)] + [("candidate", key) for key in sorted(names)]
    found += [("look", key) for key in sorted(looks & set(harness.recorded(parent, "look")))]
    for kind in ANSWERED:
        found += [item for key in sorted(set(harness.recorded(parent, kind)) & related) for item in ((kind, key), ("question", key))]
    ceas = harness.recorded(parent, "cea")
    for kind in CHOSEN:
        for key, item in sorted(harness.recorded(parent, kind).items()):
            if key in names:
                found += [(kind, key), *([("cea", item["cea"])] if item["cea"] in ceas else [])]
    found += [(kind, key) for kind in LOCKED for key in sorted(harness.recorded(parent, kind))]
    return list(dict.fromkeys(found))
