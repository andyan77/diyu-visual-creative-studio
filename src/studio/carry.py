"""接续：从父运行挑出要带来的方案、图、判断和决定，合成新运行的全部输入。只读父运行，不登记，不生成。"""

from __future__ import annotations

from dataclasses import replace

import cie
from contracts.codec import digest, parse
from contracts.review import Brought, Continuation
from contracts.search import LOCK, Aim, Commission, Goal, Matrix, Resumed, SearchSpec, TaskPlan
from harness import Refused
from harness.core import DRAWN

# 带来的回答和用户决定。演练的另有一份，各自原样带来。
ANSWERED = ("judgment", "viewing", "observation", "appraisal", "interchange", "ranking", "echo", "merge", "rehearsal-merge")
CHOSEN, LOCKED = ("choice", "rehearsal-choice"), ("lock", "rehearsal-lock")


def agreed(inputs: dict) -> Commission | None:
    """这次运行按哪份约定核。接续时另写明一共要几套的，以那个数为准，其余照委托。委托原件和由它编号的问题都不变。"""
    if not (given := inputs.get("commission")):
        return None
    commission, goal = parse(Commission, given), (inputs.get("continuation") or {}).get("goal")
    return replace(commission, goal=parse(Goal, goal), distinct=None if goal["rule"] == "most" else goal["count"]) if goal else commission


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
    spec = _spec(parse(Commission, inputs["commission"]), old, rules, plan, harness.query(parent)["positions"], fill, resumed, brought)
    goal = (inputs.get("continuation") or {}).get("goal")
    if count := asked.get("count"):
        goal = Goal(count, parse(Commission, inputs["commission"]).goal.rule if inputs["commission"].get("goal") else "exact", f"接续时写明一共要 {count} 套")
        spec = _topped(studio, parent, spec, rules, goal, names, seen)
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
    return any(row["taken"] is not False for item in positions if item["position"].startswith(f"{place}/") for row in item["requests"])


def _spec(commission: Commission, old: SearchSpec, rules: Matrix, plan, positions, fill, resumed, brought) -> SearchSpec:
    """沿用父运行冻结的规范，只换成这次获准的范围。旧任务当时带着的锁定要求留在 past，只用来读懂它们。"""
    worn = {key for item in (*brought, *resumed) for key in item.task.constraints if key.startswith(LOCK)}
    past = {item.id: item for item in old.past if item.id in worn}
    # 只补指定的作用，所以只看写了这几类作用的操作。接续不留开放发现，开放发现也不能写 fills，不用算。
    most = max((use.outputs for direction in rules.search_directions for use in direction.operators if set(use.fills) & set(fill)), default=1)
    return replace(
        old, matrix_ref=digest(rules), goal=None, fixed=commission.fixed, past=tuple(past.values()),
        required=(), estimate=None, mode="PREPLAN", wait_s=None, discovery=0, discovery_spare=False, round=old.round + 1, fill=fill, resumed=resumed,
        opportunities=len(fill) + len(resumed), max_outputs=len(fill) * most + sum(item.task.outputs for item in resumed),
        tried=tuple(sorted({*old.tried, *(row.task_id for row in plan.rows if sent(positions, f"{row.batch}/{row.opportunity}"))})))


def _topped(studio, parent: str, spec: SearchSpec, rules: Matrix, goal: Goal, names, seen) -> SearchSpec:
    """连同带来的一共要几套，这次还要新做几套。带来的里只数合格、两两又确实不同的，说不清的不当成有，也不当成没有。"""
    kept = {*names}
    held = studio._apart(parent, rules, {item.candidate: item for item in seen.features if item.candidate in kept}, {item.candidate: item for item in seen.verdicts if item.candidate in kept})
    have, most = len(held.least()), held.most()
    most += sum(name not in held.names and not any(item.candidate == name and item.verdict == "rejected" for item in seen.verdicts) for name in names)
    told = f"一共要{cie.RULES[goal.rule]} {goal.count} 套，带来的里合格又两两确实不同的有 {have} 套" + (f"，说不清的都算上最多 {most} 套" if most > have else "")
    if have >= goal.count:
        return replace(spec, estimate=f"{told}，不用新做")
    if most >= goal.count:
        raise Refused("CONFLICT", f"{told}。现在说不准要不要新做，先对运行 {parent} 执行 deliver，把没有判完、分不清是不是不同的核清，再接续")
    left, each = goal.count - most, [use.outputs for direction in rules.search_directions for use in direction.operators]
    turns = -(-left // max(min(each), 1))
    return replace(spec, goal=replace(goal, count=left), opportunities=turns, max_outputs=turns * max(each), estimate=f"{told}，这次新做 {left} 套")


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
