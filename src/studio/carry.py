"""接续：从父运行挑出要带来的方案、图、判断和决定，合成新运行的全部输入。只读父运行，不登记，不生成。"""

from __future__ import annotations

from dataclasses import replace

import cie
from cie.observing import under
from contracts.codec import digest, parse
from contracts.review import Brought, Continuation
from contracts.search import LOCK, Aim, Commission, FixedItem, Matrix, Resumed, SearchSpec
from harness import Refused
from harness.core import DRAWN

# 带来的回答和用户决定。演练的另有一份，各自原样带来。
ANSWERED = ("judgment", "viewing", "observation", "appraisal", "interchange", "ranking", "merge", "rehearsal-merge")
CHOSEN, LOCKED = ("choice", "rehearsal-choice"), ("lock", "rehearsal-lock")


def prepare(studio, parent: str, asked: dict, matrix) -> tuple[dict, list[tuple[str, str]]]:
    """返回新运行的输入（授权除外）和要原样带来的记录。asked 是用户指定的范围，缺什么、续什么都以它为准。"""
    harness = studio.harness
    inputs, (old, before, plan, _) = harness.recorded(parent, "input"), studio._saved(parent)
    rules = parse(Matrix, matrix) if matrix is not None else before
    pool, (_, places, _) = studio._pool(parent), studio._look(parent)
    known = {item["id"]: item for item in pool["candidates"]}
    names = list(known) if asked["candidates"] is None else list(dict.fromkeys(asked["candidates"]))
    if absent := [name for name in names if name not in known]:
        raise Refused("NOT_FOUND", f"运行 {parent} 现在没有方案 {'、'.join(absent)}，不能从它接续")
    locks, spots = studio._locks(parent), {name: place for place, mine in pool["placed"].items() for name in mine}
    tasks, versions = {task.id: task for task in plan.tasks}, studio._versions(pool)
    brought = tuple(Brought(
        candidate=name, position=spots[name], task=tasks[known[name]["task_id"]], **_origin(pool, spots[name], parent),
        previews=tuple(replace(item, flaw=None, lost=False) for item in places.pictures() if item.candidate == name),
        held=tuple(sorted({lock.relation for lock in locks if under(lock, versions[name], tasks[known[name]["task_id"]], versions)})),
    ) for name in names)
    views = asked["views"]
    allowed = {f"{name}/{view.id}" for name in names for view in rules.views}
    if views is not None and (wrong := sorted(set(views) - allowed)):
        raise Refused("INVALID_INPUT", f"获准补的图应写作“带来的方案/视图”：{'、'.join(wrong)}")
    resumed = tuple(_unsent(harness, parent, plan, place) for place in asked["resumed"])
    if not (asked["fill"] or resumed or brought):
        raise Refused("INVALID_INPUT", "没有写明带来哪些方案、补哪些缺项或续做哪些机会")
    same = {item.id: item.same_as for item in rules.relations if item.same_as}

    def named(relation: str) -> str:
        return named(same[relation]) if relation in same else relation
    fill = tuple(replace(aim, relation=named(aim.relation)) for aim in (parse(Aim, item) for item in asked["fill"]))
    spec = _spec(parse(Commission, inputs["commission"]), old, rules, plan, harness.query(parent)["positions"], fill, resumed, studio._active(parent))
    content = Continuation("continuation/1", parent, brought, tuple(asked["resumed"]), None if views is None else tuple(views))
    # 接不上的在登记之前就说明，不留下一个做不了的运行。
    found = cie.inherit(spec, rules, before, [(item.position, item.task) for item in brought])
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


def _unsent(harness, parent: str, plan, place: str) -> Resumed:
    """父运行里还没有派发的一个机会。真正接过来时还要在写事务里再核（Harness.take_over）。"""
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
    return Resumed(f"{parent}/{place}", next(task for task in plan.tasks if task.id == row.task_id))


def sent(positions, place: str) -> bool:
    """这个机会有没有交出去过。能证明从未被收下的不算。"""
    return any(row["taken"] is not False for item in positions if item["position"].startswith(f"{place}/") for row in item["requests"])


def _spec(commission: Commission, old: SearchSpec, rules: Matrix, plan, positions, fill, resumed, active) -> SearchSpec:
    """沿用父运行冻结的规范，只换成这次获准的范围。仍有效的锁定各成一条固定项，不再有效的留着读懂旧任务。"""
    known = {item.id: item for item in (*old.fixed, *old.retired) if item.id.startswith(LOCK)}
    labels = {item.id: item.label or item.observe for item in rules.relations}
    held = tuple(known.get(lock.id) or FixedItem(lock.id, f"{labels.get(lock.relation, lock.relation)}已由用户锁定为“{lock.text}”，不能改变") for lock in active)
    most = max((use.outputs for direction in rules.search_directions for use in direction.operators if set(use.fills) & set(fill)), default=1)
    now = {item.id for item in held}
    return replace(
        old, matrix_ref=digest(rules), fixed=(*commission.fixed, *held), retired=tuple(item for key, item in known.items() if key not in now),
        required=(), mode="PREPLAN", wait_s=None, discovery=0, discovery_spare=False, round=old.round + 1, fill=fill, resumed=resumed,
        locks=tuple(active), opportunities=len(fill) + len(resumed), max_outputs=len(fill) * most + sum(item.task.outputs for item in resumed),
        tried=tuple(sorted({*old.tried, *(row.task_id for row in plan.rows if sent(positions, f"{row.batch}/{row.opportunity}"))})))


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
