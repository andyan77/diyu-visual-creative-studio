"""留存与追溯：把已有的记录整理给人看。只读，不生成，不派发，不替用户否决。"""

from __future__ import annotations

from cie.delivery import OVER_TOP, OVER_TOTAL
from contracts.codec import dump
from studio.carry import sent

# 接续的计划是按封存时的锁定做的，之后变了就不再照旧发出。
SHIFTED = "计划是按封存时的锁定做的，锁定后来变了"

# 清单里一版方案要一起留给人看的内容。
SHOWN = ("id", "proposal", "key_relations", "conditions", "images", "cea", "verdict", "positions")


def retained(spec, matrix, plan, sealed, pool: dict, view: dict, waiting: dict, deliveries: dict, chosen: set[str], verdicts) -> dict:
    """四类留存，加上说不清结果的和执行失败的位置。waiting 是还没有派发的机会现在怎样接着做（onward）。delivered 和 unshown 按当时交出的清单列，图和判断后来变了也查得到当时的。"""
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
            *({"kind": "to_develop", **_pick(known[item.candidate]), "develop": item.develop, "next": "接续时用 --candidate 写明从它开始"}
              for item in verdicts if item.develop)],
        "not_sent": unsent,
        "unclear": [
            {"position": item["position"], "state": item["state"], "request_id": item["requests"][-1]["request_id"], "next": item["next"]}
            for item in view["positions"] if item["running"] or item["state"] in ("unknown", "unresolved", "abandoned") or item["state"] == "failed" and not item["items"]],
    }


def _draft(item: dict, places: dict[str, dict]) -> dict:
    """一份缺关键内容的草稿，和现在的下一步。这个位置后来补齐了的，原件照留，写明由哪一笔补齐。"""
    place = places[item["position"]]
    if place["lacking"] <= 0:
        made = dict.fromkeys(found["request_id"] for found in place["items"])
        done = "、".join([key for key in made if key != item["request_id"]] or made)
        return {"kind": "incomplete", **item, "filled_by": done, "next": f"已由 {done} 补齐，不用再补。这份原件只供查看"}
    return {"kind": "incomplete", **item, "next": place["next"]}


def onward(run_id: str, plan, view: dict, moved: dict, shifted: bool) -> dict[str, dict]:
    """还没有派发的机会 → 为什么没有派发，怎样接着做。moved 是已由接续运行接过去的，shifted 表示锁定在封存之后变了。"""
    revoked, found = {item["position"] for item in view["revoked"]}, {}
    for place in (f"{row.batch}/{row.opportunity}" for row in plan.rows):
        if sent(view["positions"], place):
            continue
        if place in moved:
            run, name = moved[place]["run"], moved[place]["as"]
            found[place] = {"reason": f"已由运行 {run} 接续，在那边是 {name}", "continued_by": moved[place], "next": (
                f"到运行 {run} 查看。它在那边没有派发就被撤权的，从那次运行接续：--from {run} --resume {name}")}
        elif any(name.startswith(f"{place}/") for name in revoked):
            found[place] = {"reason": "已由用户单独撤权，没有派发", "next": "不能原样续做。要做请在接续时用 --fill 写明要补的作用"}
        elif "整个运行" in revoked:
            found[place] = {"reason": "已撤权，没有派发", "next": f"接续时用 --resume {place} 写明续做"}
        else:
            found[place] = {"reason": SHIFTED if shifted else "计划了还没有派发", "next": f"在原运行执行 resume，或接续时用 --resume {place} 写明续做"}
    if held := [place for place, item in found.items() if item["reason"] == SHIFTED]:
        told = (
            f"{SHIFTED}，{'、'.join(held)} 不再照旧发出，已经发出的照旧。待复核的先重新锁定或解除。锁定回到封存时那样，执行 resume 就接着发，"
            f"否则从这次运行再接续：extend --run 新的运行 --from {run_id} --grant 授权文件 {' '.join(f'--resume {place}' for place in held)}")
        found |= {place: {"reason": SHIFTED, "next": told} for place in held}
    return found


def stuck(waiting: dict[str, dict]) -> str | None:
    """锁定变了、不再照旧发出的那些机会怎样接着做，没有就为空。"""
    return next((item["next"] for item in waiting.values() if item["reason"] == SHIFTED), None)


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
JUDGED = ("judgment", "viewing", "observation", "appraisal", "interchange", "ranking", "finding", "merge", "rehearsal-merge", "reassign", "rehearsal-reassign")
