"""一次运行在同案视图里要用的几样投影：用户目标、单元实测、当次探索矩阵逐行的去向，和适配那一段。

只把账本里已经记下的东西对到一起，不重新规划，也不补猜。没有记的写未知，读不到的写读不到。
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations

import ledger

USES = {"open": "打开", "limited": "受限", "fixed": "固定", "none": "这次用不上", "unclear": "说不清", "idle": "有资格没用到"}
# 交换声明的规则各是什么情形，照求值结果的开头认。
RULED = {"成立": "成立", "可以走": "条件随任务送到", "待证": "待证", "不成立": "不成立", "没有触发": "没有触发", "成果出来": "成果出来再核", "本次停用": "本次停用"}
RESPONSES = {"full": "做到", "partial": "部分做到", "none": "没有做到", "unknown": "说不清"}


def _wrote(usage: dict, ref: str | None, matrix: dict | None) -> bool | None:
    """这次运行用的矩阵（ref 是编号，matrix 是原件），是不是这张使用表写出来的。说不清的为空。

    适配时记下了矩阵编号的直接比。以前没有记的，核使用表自己的版本号，再逐项核变量、关系、方向和已定的状态：主责拿去改写过的，版本号没变，也认得出。
    """
    if usage.get("matrix"):
        return usage["matrix"] == ref if ref else None
    if not matrix:
        return None
    try:
        from contracts.codec import dump, parse
        from contracts.search import Material, Matrix
        from studio import table
        made = dump(table.compose(parse(table.Table, usage["table"]), parse(table.Inventory, usage["inventory"]), parse(Material, usage["material"]), usage["expert"]))
        used = dump(parse(Matrix, matrix))
    except Exception:  # 旧版的使用表现在读不懂，就是说不清，不猜
        return None
    if any(made.get(name) != used.get(name) for name in ("dimensions", "relations", "search_directions", "settled")):
        return False
    # 内容都一样、版本号不同，可能只是编号的算法后来变过，不当成对上，也不当成错挂。
    return True if made["revision"] == used["revision"] else None


def adapted(home, run_id: str, operator: str, commission_ref: str | None, matrix_ref: str | None = None) -> dict:
    """适配那一次运行留下的条目清单和使用表。要和这次运行出自同一份原委托，拼出来的又正是这次用的矩阵，对不上的不拿来展示。

    同一份委托、同一版资料可以适配几次，结果各不相同，所以只凭委托相同认不出是哪一次。
    """
    records, kept = ledger.records(home, run_id, operator), ledger.Originals(home)
    held = {row["kind"]: kept.json(row["ref"]) for row in records if row["kind"] in ("usage", "inventory")}
    usage = held.get("usage")
    if not usage:
        return {"why": "登记的那次适配没有使用表" if "usage" not in held else "使用表的原件读不到"}
    if usage.get("commission_ref") != commission_ref:
        return {"why": "登记的那次适配用的是另一份委托，对不上，没有展示"}
    if not (same := _wrote(usage, matrix_ref, kept.json(matrix_ref) if matrix_ref else None)):
        return {"why": "登记的那次适配写出的矩阵，不是这次运行用的那一份，没有展示" if same is False else "说不清登记的那次适配写出的是不是这次用的矩阵，没有展示"}
    table = usage.get("table") or {}
    return {
        "run": run_id, "declared": usage.get("declared"), "material": usage.get("material"), "doubts": usage.get("doubts", []), "inventory": (held.get("inventory") or {}).get("entries"),
        **{name: table.get(name, []) for name in ("entries", "unused", "variables", "directions")}}


def extended(case: dict, home, operator: str, prepared: str | None = None) -> dict:
    """在一次运行上添上这几样。prepared 是出这份矩阵的那次适配，登记了才读。"""
    case = {**case, "adapted": adapted(home, prepared, operator, (case["matrix"]["prepared"] or {}).get("commission_ref"), case["matrix"].get("ref")) if prepared else {"why": "没有登记这份矩阵出自哪次适配"}}
    return {**case, "sheet": sheet(case), "own": own(case)}


def _where(item: dict) -> str:
    """一条要求去了哪里。"""
    names = {"fixed": "必须保持", "required": "必试任务", "wanted": "约定作用", "distinct": "要几份不同的", "between": "几份之间一起变", "minor": "怎样才算不同", "open": "留给专家", "why": "没有安排，写了原因"}
    return "、".join(text for name, text in names.items() if item.get(name) or name == "minor" and item.get(name) is not None)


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
    if told := case["adapted"].get("declared"):
        laws, assist = told["laws"], told["assist"]
        helped = f"还说不清的 {len(told['unresolved'])} 处，请模型看了 {len(assist['asked'])} 处，采纳 {len(assist['used'])} 处"
        if told["confirmed"].get("draft"):
            # 结果写成“成立……”“可以走……”这样的句子，头一种情形就是这条规则的情形。
            kinds = Counter(next((name for name in RULED if item["result"].startswith(name)), "其他") for item in laws)
            found["程序求值"] = {"text": f"候选声明，没有正式采用。{len(laws)} 条规则：" + "，".join(f"{RULED.get(name, name)} {count}" for name, count in kinds.most_common()) + f"。{helped}"}
        else:
            found["程序求值"] = {"text": f"{'合成声明，不是正式资料。' if told['confirmed']['stand_in'] else ''}{len(laws)} 条专业约束：生效 {sum(item['result'] == '生效' for item in laws)}，确证不成立的取法 {sum(len(item.get('barred', [])) for item in laws)} 处，待证 {sum(len(item.get('pending', [])) for item in laws)} 处。{helped}"}
    if amounts:
        found["缩减"] = {"text": f"可行的组合 {amounts['combinations']} 种（{'逐一核过' if amounts.get('counted') else '只是上界，没有逐一核'}），进备选 {plan['pool']} 项，超出备选上限没有比较的 {plan['truncated']} 项"}
    if plan["rows"]:
        asked_for = case["goal"]["planned"]
        found["成表"] = {"text": f"请求 {'未知' if asked_for is None else asked_for} 格，成表 {len(plan['rows'])} 格" + (f"，答应了还没有排进去的 {len(plan['unplanned'])} 项" if plan["unplanned"] else "")}
    if case["candidates"]:
        told = Counter(RESPONSES.get(item["observations"][-1].get("response"), "说不清") if item["observations"] else "还没有核" for item in case["candidates"].values())
        found["响应"] = {"text": "各份方案对本行任务：" + "，".join(f"{name} {count}" for name, count in told.most_common())}
    return found


def standings(runs: list[dict], records: list[dict]) -> list[dict]:
    """专业资料各验证到哪里，一种一行，互不代签。只从登记的运行和记录里数，没有就写没有。

    runs 每项有 no、nature 和 case。
    """
    kinds = {"合成声明的工程验证": [], "原版 PCM 验证": [], "候选版 PCM 接入验证": []}
    for run in runs:
        told, case = run["case"]["adapted"].get("declared"), run["case"]
        if case["adapted"].get("why"):
            continue
        kinds["原版 PCM 验证" if not told else "合成声明的工程验证" if told["confirmed"]["stand_in"] else "候选版 PCM 接入验证" if told["confirmed"].get("draft") else "原版 PCM 验证"].append(run)
    rows = []
    for name, mine in kinds.items():
        got = [f"{run['no']}（{run['nature']}）派 {len(run['case']['plan']['rows'])} 行，可证实收 {sum(request['visibility'] == 'confirmed' for request in run['case']['requests'])} 份" for run in mine]
        rows.append({"name": name, "state": "part" if mine else "none", "text": "；".join(got) if got else "没有登记对得上的运行"})
    judged = [record for record in records if record.get("kind") == "专业评判"]
    rows.append({"name": "真实专业效果", "state": "part" if judged else "none", "text": f"{len(judged)} 份独立专业评判" if judged else "没有独立专业评判的记录，工程走通不说明创意有增益"})
    taken = [record for record in records if record.get("kind") == "用户决定" and record.get("adopts")]
    rows.append({"name": "正式采用", "state": "pass" if taken else "none", "text": f"用户已采用：{taken[-1]['adopts']}" if taken else "没有用户采用新版的决定"})
    return rows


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


def brought(case: dict) -> list[str]:
    """计划的每一行比排在它前面的多试到什么：同一项操作里没见过的取值、两两搭配，和指明要一起看的关系的取法。只从封存的计划数，不重新规划。"""
    seen, told, tasks = {}, [], case["plan"]["tasks"]
    for row in case["plan"]["rows"]:
        task = tasks.get(row["task_id"]) or {}
        states = sorted((item["dimension"], item["state"]) for item in task.get("states") or [])
        if not states:
            told.append("没有逐行指定状态，不按取值数")
            continue
        known = seen.setdefault((task["direction"], task["operator"], task["text"]), (set(), set(), set()))
        names = {name for name, _ in states}
        joint = [(link, tuple(item for item in states if item[0] in (case["matrix"]["relations"].get(link) or {}).get("dimensions", ()))) for link in task.get("links") or [] if len(names & {*(case["matrix"]["relations"].get(link) or {}).get("dimensions", ())}) > 1]
        fresh = [len({*found} - old) for found, old in zip((states, combinations(states, 2), joint), known)]
        for found, old in zip((states, combinations(states, 2), joint), known):
            old.update(found)
        told.append(f"第一次见到 {fresh[0]} 个取值、{fresh[1]} 对搭配" + (f"、{fresh[2]} 种要一起看的取法" if joint else "") + ("。取值、搭配和联合前面都见过，靠的是整行组合不同" if not any(fresh) else ""))
    return told


def sheet(case: dict) -> list[dict]:
    """当次探索矩阵：现行计划的每一行，沿同一行对到组包、实发、实收、原返、方案、图和清单。任务内容不抄，按编号去计划里取。"""
    rows, unread, added = [], case["unread"], brought(case)
    step = lambda name, state, what: {"name": name, "state": state, "what": what}
    for row, more in zip(case["plan"]["rows"], added):
        place = f"{row['batch']}/{row['opportunity']}"
        requests = [item for item in case["requests"] if item["position"].startswith(f"{place}/") and item["use"] not in ("preview", "review")]
        made = [item for item in case["candidates"].values() if item["request_id"] in {request["id"] for request in requests}]
        shots = [picture for item in made for each in item["drawn"] for picture in each["pictures"]]
        lost = sum(picture["file"] is None for picture in shots)
        listed, out = [item["id"] for item in made if item["listed"]], [reason for item in made if not item["listed"] and item["left_out"] for reason in item["left_out"][-1]["reasons"]]
        rows.append({
            "place": place, "row": row, "adds": more, "candidates": [item["id"] for item in made], "requests": [item["id"] for item in requests], "chain": [
                *_asked(requests),
                step("方案", "ok", f"{len(made)} 份") if made else step("方案", "unknown", "有方案的原件读不到，不知道是不是这一行的") if "candidate" in unread else step("方案", "gap", "没有形成方案"),
                step("图", "unknown", f"{len(shots)} 张，{lost} 张的原件读不到") if lost else step("图", "ok", f"{len(shots)} 张") if shots else step("图", "gap", "还没有图"),
                step("清单", "unknown", "有清单的原件读不到") if not listed and any(kind in unread for kind in ledger.LISTS) else step("清单", "ok", f"列入 {len(listed)} 份") if listed
                else step("清单", "gap", "没有列入，原因见“决定与履约”" if out else "还没有列过")]})
    return rows
