"""留存与追溯：把已有的记录整理给人看。只读，不生成，不派发，不替用户否决。"""

from __future__ import annotations

from dataclasses import dataclass

from cie.delivery import OVER_TOP, OVER_TOTAL
from contracts.codec import dump
from studio.carry import sent

# 接续的计划是按封存时的锁定做的，之后变了就不再照旧发出。
SHIFTED = "计划是按封存时的锁定做的，锁定后来变了"
# 别处已经补上或正在补，现在恢复也不会发。
MET, MADE = "要补的别处已经有了或正在补，没有派发", "同一种做法别处已经做过，没有派发"

# 清单里一版方案要一起留给人看的内容。
SHOWN = ("id", "proposal", "key_relations", "conditions", "images", "cea", "verdict", "positions")


def retained(spec, matrix, plan, sealed, pool: dict, view: dict, waiting: dict, deliveries: dict, chosen: set[str], verdicts, steps, prospects: dict) -> dict:
    """四类留存，加上说不清结果的和执行失败的位置。waiting 是还没有派发的机会现在怎样接着做（onward），steps 是任何接续之前先要做的。prospects 是值得深化的各份怎样取舍。delivered 和 unshown 按当时交出的清单列，图和判断后来变了也查得到当时的。"""
    delivered, unshown = {}, {}
    for key, content in deliveries.items():
        for item in content["list"]:
            if item["id"] not in chosen:
                delivered[item["id"]] = {**_pick(item), "deliveries": [*delivered.get(item["id"], {}).get("deliveries", []), key]}
        for item in content["not_listed"]:
            if any(OVER_TOP in reason or OVER_TOTAL in reason for reason in item["reasons"]):
                unshown[item["id"]] = {
                    **_pick(item), "reasons": item["reasons"], "deliveries": [*unshown.get(item["id"], {}).get("deliveries", []), key]}
    listed = {item["id"] for content in deliveries.values() for item in content["list"]}
    known = {item["id"]: item for item in pool["candidates"]}
    tasks, defaults = {task.id: task for task in (*plan.tasks, *sealed.tasks)}, {item.id: item.text for item in matrix.shared_defaults}

    def task(key: str, **more) -> dict:
        item = tasks[key]
        return {
            "task_id": key, **{name: getattr(item, name) for name in ("text", "operator", "scope")}, "parameters": item.parameters,
            **({"start": item.start} if item.start else {}), **({"states": dump(item.states)} if item.states else {}),
            "observe": item.observe, "cost": {**item.cost, "calls": item.outputs},
            "conditions": [
                *(fixed.text for fixed in spec.bound(item.constraints).fixed), *(f"沿用默认：{defaults[name]}" for name in item.keeps),
                *([f"要先核实可以打开：{defaults[item.opens]}"] if item.opens else [])], **more}
    unsent = []
    for row in plan.rows:
        place = f"{row.batch}/{row.opportunity}"
        if row.replaces:
            unsent.append(task(row.replaces, kind="replaced", opportunity=place, reason="这个机会按反馈换成了别的任务，原任务没有派发"))
        if place in waiting:
            unsent.append(task(row.task_id, kind="planned", opportunity=place, **waiting[place]))
    unsent += [task(item.task_id, kind="unselected", reason=item.reason) for item in plan.unselected]
    return {
        "delivered_not_chosen": list(delivered.values()),
        "not_shown_for_limit": [item for name, item in unshown.items() if name not in listed],
        "drafts": [
            *(_draft(item, {place["position"]: place for place in pool["positions"]}) for item in pool["drafts"]),
            *({"kind": "to_develop", **_pick(known[item.candidate]), "develop": item.develop, **prospects[item.candidate],
               "next": _deepen(view["run_id"], steps, item.candidate, prospects[item.candidate])} for item in verdicts if item.develop)],
        "not_sent": unsent,
        "unclear": [
            {"position": item["position"], "state": item["state"], "request_id": item["requests"][-1]["request_id"], "next": item["next"]}
            for item in view["positions"] if item["running"] or item["state"] in ("unknown", "unresolved", "abandoned") or item["state"] == "failed" and not item["items"]],
    }


def _deepen(run_id: str, steps, name: str, prospect: dict) -> str:
    """值得深化的一份怎样接着做。已经带走的去那边看，放不下的先写差多少。"""
    if taken := prospect.get("taken"):
        return f"已由运行 {'、'.join(item['run'] for item in taken)} 带去接着做，用 shelf --run {taken[-1]['run']} 查看"
    short = "、".join(f"{'图' if key == 'images' else '调用'}还差 {amount}" for key, amount in prospect.get("short", {}).items())
    told = f"按这次的授权放不下再做一次（{short}），要用额度够的授权。" if short else ""
    return f"{told}{route(run_id, steps, f'--candidate {name} --basis 为什么先做这一份')}，再由主责用 revise 改一版。原来的方案和图照留，不重做"


def _draft(item: dict, places: dict[str, dict]) -> dict:
    """一份缺关键内容的草稿，和现在的下一步。这个位置后来补齐了的，原件照留，写明由哪一笔补齐。"""
    place = places[item["position"]]
    if place["lacking"] <= 0:
        made = dict.fromkeys(found["request_id"] for found in place["items"])
        done = "、".join([key for key in made if key != item["request_id"]] or made)
        return {"kind": "incomplete", **item, "filled_by": done, "next": f"已由 {done} 补齐，不用再补。这份原件只供查看"}
    return {"kind": "incomplete", **item, "next": place["next"]}


@dataclass(frozen=True)
class Barred:
    """一个机会现在不该再发。kind 是哪一种：不缺了（MET），还是同一项做过了（MADE）。runs 是在补同一类作用的各次运行。"""

    kind: str
    why: str
    runs: str = ""


def onward(run_id: str, plan, view: dict, moved: dict, shifted: bool, closed: str | None, kept: tuple | None, first: dict[str, tuple[str, ...]], met: dict[str, Barred]) -> dict[str, dict]:
    """还没有派发的机会 → 为什么没有派发，怎样接着做。每条都照做得通。

    moved 是已由接续运行接过去的，shifted 表示锁定在封存之后变了，closed 是原运行现在不能派发的原因。
    kept 是留着等改派的机会和它接下来怎样。first 是各机会接续之前先要做的，由与执行时相同的判断给出。先要做的相同的写成一条命令。
    met 是现在恢复也不会发的机会和原因，由派发前的同一道核对给出。
    """
    revoked, found, groups, tasks = {item["position"] for item in view["revoked"]}, {}, {}, {task.id: task for task in plan.tasks}
    for row in plan.rows:
        place = f"{row.batch}/{row.opportunity}"
        if sent(view["positions"], place):
            continue
        if place in moved:
            run, name = moved[place]["run"], moved[place]["as"]
            found[place] = {"reason": f"已由运行 {run} 接续，在那边是 {name}", "continued_by": moved[place], "next": f"怎样接着做，用 shelf --run {run} 查看"}
        elif any(name.startswith(f"{place}/") for name in revoked):
            found[place] = {"reason": "已由用户单独撤权，没有派发", "next": f"不能原样续做。{refill(run_id, row.fills, tasks[row.task_id], first[place])}"}
        else:
            groups.setdefault((kept[1] if kept and kept[0] == place else None, first[place], met.get(place)), []).append(place)
    for (waiting, steps, enough), places in groups.items():
        names = "、".join(places)
        here = f"现在不能在原运行派发：{closed}" if closed else "锁定回到封存时那样，执行 resume 就接着发" if shifted else f"{enough.why}。现在不用做" if enough and enough.kind == MET else f"{enough.why}。还缺的，接续时另排没有做过的" if enough else waiting or "可以在原运行执行 resume"
        told = f"{f'{SHIFTED}，{names} 不再照旧发出，已经发出的照旧。' if shifted else ''}{here}。{('仍想多做' if enough.kind == MET else '仍想照原样再做一次') if enough else '要另行接续'} {names}：{route(run_id, steps, ' '.join(f'--resume {place}' for place in places))}"
        found |= {place: {"reason": "；".join(filter(None, [SHIFTED if shifted else None, closed and f"没有派发，{closed}"])) or (enough.kind if enough else "计划了还没有派发"), "next": told} for place in places}
    return found


def route(run_id: str, steps, options: str) -> str:
    """从这次运行接续要执行的命令，和在它之前先要做的。"""
    return f"{'先'.join(['', *(f'{step}，' for step in steps)])}{'再' if steps else ''}执行 extend --run 新的运行 --from {run_id} --grant 授权文件 {options}"


def refill(run_id: str, aim, task, steps) -> str:
    """原来的任务不能照做时，另补一个同样作用的。"""
    if not (aim := aim or next(iter(task.fills), None)):
        return "要补就在接续时用 --fill 写明还缺的作用"
    return f"还缺这项作用时，{route(run_id, steps, f'--fill {aim.relation}={aim.effect}')}"


def stuck(waiting: dict[str, dict]) -> str | None:
    """锁定变了、不再照旧发出的那些机会怎样接着做，没有就为空。"""
    return "。".join(dict.fromkeys(item["next"] for item in waiting.values() if item["reason"].startswith(SHIFTED))) or None


def _pick(item: dict) -> dict:
    return {name: item[name] for name in SHOWN if name in item}


def traced(found: dict, inputs: dict, plan, content_of) -> dict:
    """在 Harness 的版本记录上，写明这次运行的矩阵、规范、算法，每项任务和每份清单各用了哪一版、依据哪些判断。

    没有留下版本的列入 unknown，一律不用现在的版本补。content_of(清单标识) 取清单内容。
    """
    matrix, records = inputs["matrix"], found["records"]
    unknown = [] if (found["opened"] or {}).get("runtime") else ["登记运行时"]
    unknown += [f"请求 {key} 的第 {n} 次发送" for key, item in found["requests"].items() for n, ref in enumerate(item["runtimes"], 1) if not ref]
    unknown += [f"记录 {name}" for name, items in records.items() if any(not item["runtime"] for item in items)]

    def judged(question: str, ref: str, seq: int) -> dict:
        """清单存下之前最近一次存着的那份判断。内容与清单记的对不上，就是没有留下，不拿别的顶替。"""
        for kind in JUDGED:
            last = next((item for item in reversed(records.get(f"{kind}/{question}", ())) if item["seq"] < seq), None)
            if last and last["ref"] == ref:
                return {"ref": ref, **{name: last[name] for name in ("run", "at", "runtime")}}
        return {"ref": ref, "runtime": None}
    deliveries = {}
    for name, items in records.items():
        if name.partition("/")[0] in ("delivery", "rehearsal-delivery"):
            key = name.partition("/")[2]
            deliveries[key] = {
                "runtime": items[0]["runtime"], "judgments": {
                    question: judged(question, ref, items[0]["seq"]) for question, ref in content_of(key)["judgments"].items()}}
    rows = [
        {"opportunity": f"{row.batch}/{row.opportunity}", "task_id": row.task_id, "task_ref": row.task_ref,
         **({"origin": row.origin} if row.origin else {}), **({"replaces": row.replaces} if row.replaces else {}),
         "requests": [key for key, item in found["requests"].items() if item["position"].startswith(f"{row.batch}/{row.opportunity}/")]}
        for row in (plan.rows if plan else ())]
    return {
        "run_id": found["run_id"], "parent": (inputs.get("continuation") or {}).get("parent"), "grant_id": found["grant_id"],
        "matrix": {"name": matrix["matrix"], "revision": matrix["revision"], "ref": found["inputs"].get("matrix")},
        "spec_ref": found["inputs"].get("spec"), "commission_ref": found["inputs"].get("commission"), "algorithm": plan and plan.algorithm,
        "plan": (records.get("plan/plan") or [None])[-1], "tasks": rows, "carried": dump(plan.carried) if plan else [],
        "deliveries": deliveries, **{name: found[name] for name in ("opened", "requests", "records", "runtimes")}, "unknown": unknown}


# 清单依据的判断和用户确认，各存在这些种类里。
JUDGED = ("judgment", "viewing", "observation", "appraisal", "interchange", "ranking", "echo", "finding", "merge", "rehearsal-merge", "reassign", "rehearsal-reassign")
