"""一次运行在同案视图里要用的几样投影：用户目标、单元实测、当次探索矩阵逐行的去向，和适配那一段。

只把账本里已经记下的东西对到一起，不重新规划，也不补猜。没有记的写未知，读不到的写读不到。
"""

from __future__ import annotations

from collections import Counter

import ledger

USES = {"open": "打开", "limited": "受限", "fixed": "固定", "none": "这次用不上", "unclear": "说不清"}
RESPONSES = {"full": "做到", "partial": "部分做到", "none": "没有做到", "unknown": "说不清"}


def adapted(home, run_id: str, operator: str, commission_ref: str | None) -> dict:
    """适配那一次运行留下的条目清单和使用表。要和这次运行出自同一份原委托，对不上的不拿来展示。"""
    records, kept = ledger.records(home, run_id, operator), ledger.Originals(home)
    held = {row["kind"]: kept.json(row["ref"]) for row in records if row["kind"] in ("usage", "inventory")}
    usage = held.get("usage")
    if not usage:
        return {"why": "登记的那次适配没有使用表" if "usage" not in held else "使用表的原件读不到"}
    if usage.get("commission_ref") != commission_ref:
        return {"why": "登记的那次适配用的是另一份委托，对不上，没有展示"}
    table = usage.get("table") or {}
    return {
        "run": run_id, "material": usage.get("material"), "doubts": usage.get("doubts", []), "inventory": (held.get("inventory") or {}).get("entries"),
        **{name: table.get(name, []) for name in ("entries", "unused", "variables", "directions")}}


def extended(case: dict, home, operator: str, prepared: str | None = None) -> dict:
    """在一次运行上添上这几样。prepared 是出这份矩阵的那次适配，登记了才读。"""
    case = {**case, "adapted": adapted(home, prepared, operator, (case["matrix"]["prepared"] or {}).get("commission_ref")) if prepared else {"why": "没有登记这份矩阵出自哪次适配"}}
    return {**case, "sheet": sheet(case), "own": own(case)}


def _where(item: dict) -> str:
    """一条要求去了哪里。"""
    names = {"fixed": "必须保持", "required": "必试任务", "wanted": "约定作用", "distinct": "要几份不同的", "between": "几份之间一起变", "open": "留给专家", "why": "没有安排，写了原因"}
    return "、".join(text for name, text in names.items() if item.get(name))


def own(case: dict) -> dict[str, dict]:
    """只在本机看得到的几个单元实测。没有依据的不列，由页面写未知。"""
    found, plan, amounts = {}, case["plan"], case["plan"]["amounts"] or {}
    if asked := (case["matrix"]["prepared"] or {}).get("requirements"):
        lost = [item["id"] for item in asked if not _where(item)]
        found["要求去向"] = {"text": f"{len(asked)} 条要求，{sum(bool(item.get('quote')) for item in asked)} 条有原话，{len(asked) - len(lost)} 条写明了去向" + ("" if (case["matrix"]["prepared"] or {}).get("confirmed") else "。有没有列全还没有人确认"), "lost": lost}
    use = case["adapted"].get("entries")
    if use:
        told = Counter(item.get("use") for item in use)
        found["专业去向"] = {"text": f"{len(use)} 条专业资料：" + "，".join(f"{USES.get(name, name)} {count}" for name, count in told.most_common()) + f"。{len(case['adapted']['variables'])} 个变量进了矩阵"}
    if amounts:
        found["缩减"] = {"text": f"可行的组合 {amounts['combinations']} 种（{'逐一核过' if amounts.get('counted') else '只是上界，没有逐一核'}），进备选 {plan['pool']} 项，超出备选上限没有比较的 {plan['truncated']} 项"}
    if plan["rows"]:
        asked_for = case["goal"]["planned"]
        found["成表"] = {"text": f"请求 {'未知' if asked_for is None else asked_for} 格，成表 {len(plan['rows'])} 格" + (f"，答应了还没有排进去的 {len(plan['unplanned'])} 项" if plan["unplanned"] else "")}
    if case["candidates"]:
        told = Counter(RESPONSES.get(item["observations"][-1].get("response"), "说不清") if item["observations"] else "还没有核" for item in case["candidates"].values())
        found["响应"] = {"text": "各份方案对本行任务：" + "，".join(f"{name} {count}" for name, count in told.most_common())}
    return found


def _asked(requests: list[dict]) -> list[dict]:
    """一行的组包、附件、实发、实收和原返，各到哪一步。ok 有据，gap 还没有，bad 不符，unknown 说不清。"""
    if not requests:
        return [{"name": name, "state": "gap", "what": "还没有登记请求"} for name in ("组包", "附件", "实发", "可证实收", "原返")]
    last = requests[-1]
    seen = {event["kind"] for event in last["events"]}
    out, wanted, got = bool(seen & {"accepted", "received", "partial"}), last["asked_images"], last["got_images"]
    step = lambda name, state, what: {"name": name, "state": state, "what": what}
    return [
        step("组包", "ok", f"{len(last['segments'])} 段，必带 {len(last['must_carry'])} 句") if last["segments"] else step("组包", "unknown", "组包的原件读不到"),
        step("附件", "ok", "这一行没有附图") if not wanted else step("附件", "unknown", f"登记 {len(wanted)} 张，执行端没有报收到哪几张") if got is None
        else step("附件", "ok", f"{len(wanted)} 张，次序一致") if got == wanted else step("附件", "bad", f"登记 {len(wanted)} 张，收到的和登记的不一致"),
        step("实发", "unknown", "发过，原件读不到") if out and last["sent"] is None else step("实发", "ok", f"{last['id']}，{len(last['sent'])} 字" + (f"，共 {len(requests)} 笔" if len(requests) > 1 else "")) if out
        else step("实发", "unknown", "发出去了，执行端有没有收下不知道") if "delivering" in seen or "sent" in seen else step("实发", "gap", "登记了，还没有发"),
        step("可证实收", *{"confirmed": ("ok", "正文和附图与实发一致"), "mismatch": ("bad", "收到的和实发的不一致")}.get(last["visibility"], ("unknown", "没有回执，不当成已收"))),
        step("原返", "ok", f"{len(last['raw'])} 字") if last["raw"] is not None else step("原返", "unknown", "原件读不到") if last["raw_ref"] else step("原返", "gap", f"没有收到，状态 {last['state']}")]


def sheet(case: dict) -> list[dict]:
    """当次探索矩阵：现行计划的每一行，沿同一行对到组包、实发、实收、原返、方案、图和清单。任务内容不抄，按编号去计划里取。"""
    rows, unread = [], case["unread"]
    step = lambda name, state, what: {"name": name, "state": state, "what": what}
    for row in case["plan"]["rows"]:
        place = f"{row['batch']}/{row['opportunity']}"
        requests = [item for item in case["requests"] if item["position"].startswith(f"{place}/") and item["use"] not in ("preview", "review")]
        made = [item for item in case["candidates"].values() if item["request_id"] in {request["id"] for request in requests}]
        shots = [picture for item in made for each in item["drawn"] for picture in each["pictures"]]
        lost = sum(picture["file"] is None for picture in shots)
        listed, out = [item["id"] for item in made if item["listed"]], [reason for item in made if not item["listed"] and item["left_out"] for reason in item["left_out"][-1]["reasons"]]
        rows.append({
            "place": place, "row": row, "candidates": [item["id"] for item in made], "requests": [item["id"] for item in requests], "chain": [
                *_asked(requests),
                step("方案", "ok", f"{len(made)} 份") if made else step("方案", "unknown", "有方案的原件读不到，不知道是不是这一行的") if "candidate" in unread else step("方案", "gap", "没有形成方案"),
                step("图", "unknown", f"{len(shots)} 张，{lost} 张的原件读不到") if lost else step("图", "ok", f"{len(shots)} 张") if shots else step("图", "gap", "还没有图"),
                step("清单", "unknown", "有清单的原件读不到") if not listed and any(kind in unread for kind in ledger.LISTS) else step("清单", "ok", f"列入 {len(listed)} 份") if listed
                else step("清单", "gap", "没有列入，原因见“决定与履约”" if out else "还没有列过")]})
    return rows
