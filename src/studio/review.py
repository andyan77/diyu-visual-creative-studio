"""响应与决定：把 Harness 的进展换算成搜索事件，把 CIE 的结论和原件整理成使用者看的结果。"""

from __future__ import annotations

import cie
from contracts.codec import digest, dump
from contracts.review import AdvanceResult, CandidateVersion, DeliveryList, Event, Progress, SearchStart

# Harness 的请求状态 → 搜索看到的进展。
STATES = {
    "reserved": "unsent", "not_accepted": "unsent", "sent": "unclear", "unknown": "unclear", "unresolved": "unclear",
    "partial": "incomplete", "failed": "failed", "received": "returned", "cancelled": "stopped", "abandoned": "abandoned",
}


def progress(plan, pool: dict, barred) -> list[Progress]:
    """计划中每个输出位置的进展。barred(任务, 位置) 说明还没有请求的位置现在为什么不能派发。"""
    found = {place["position"]: place for place in pool["positions"]}
    tasks = {task.id: task for task in plan.tasks}
    result = []
    for row in plan.rows:
        for number in range(1, tasks[row.task_id].outputs + 1):
            position = f"{row.batch}/{row.opportunity}/s{number}"
            place = found.get(position)
            if not place:
                reason = barred(tasks[row.task_id], f"s{number}")
                result.append(Progress(position, row.task_id, "unsent", note=reason, barred=reason))
                continue
            last, mine = place["requests"][-1], tuple(pool["placed"][position])
            # 方案沿用前一笔时，看的是那一笔有没有核实送达。
            source = next((r for r in place["requests"] if place["items"] and r["request_id"] == place["items"][0]["request_id"]), last)
            state = STATES[last["state"]]
            if last["visibility"] == "mismatch" and state in ("returned", "incomplete"):
                state = "misdelivered"
            result.append(Progress(
                position, row.task_id, state, sent=any(r["attempts"] for r in place["requests"]),
                visible=source["visibility"] == "confirmed", candidates=mine, request_id=last["request_id"],
                note="。".join(filter(None, [last["note"], place["next"]])) or None, barred=place["barred"],
            ))
    return result


def follow(plan, matrix, places, features, verdicts, gaps=()) -> AdvanceResult:
    """从计划开始逐个收下事件，得到当前搜索状态和建议。"""
    result = cie.advance(None, Event(start=SearchStart(plan, matrix)))
    events = [
        *(Event(progress=item) for item in places), *(Event(feature=item) for item in features),
        *(Event(verdict=item) for item in verdicts), *(Event(gap=item) for item in gaps),
    ]
    for event in events:
        if result.status == "OK":
            result = cie.advance(result.state, event)
    return result


def candidate_view(item: CandidateVersion, places, tasks, features, verdicts) -> dict:
    """一个候选的方案、来源、实际作用和评价。"""
    feature, verdict = features.get(item.id), verdicts.get(item.id)
    return {
        **{name: value for name, value in dump(item).items() if name != "task_ref"}, "task": tasks[item.task_id].text,
        "positions": [place.position for place in places if item.id in place.candidates],
        "observed": feature and {
            "response": feature.response, "effects": {key: dump(trait) for key, trait in feature.traits.items()},
            "basis": feature.basis, "by": feature.by, "stand_in": feature.stand_in,
            **({"viewing": feature.viewing} if feature.viewing else {}), **({"model": feature.model} if feature.model else {}),
        },
        "verdict": verdict and {key: value for key, value in dump(verdict).items() if key not in ("candidate", "premise")},
    }


def waiting(matrix, gaps) -> dict[str, list[str]]:
    """候选 → 还缺哪些图、哪些图有问题。"""
    labels, found = {view.id: view.label or view.id for view in matrix.views}, {}
    for gap in gaps:
        found.setdefault(gap.candidate, []).append(
            f"待复验：{labels[gap.view]}图有问题，{gap.flaw}" if gap.flaw else f"待补图：缺{labels[gap.view]}图")
    return found


def arrange(delivery: DeliveryList, views: dict[str, dict], lacking: dict[str, list[str]]) -> dict:
    """清单、各方向归属，以及每个未展示候选的原因。每个候选恰好出现在 list 或 not_listed 之一。lacking 是还在等图的候选。"""
    shown = {entry.candidate for entry in delivery.entries}
    why: dict[str, list[str]] = {name: list(lines) for name, lines in lacking.items()}
    for direction in delivery.directions:
        for item in direction.held:
            why.setdefault(item.candidate, []).append(f"{direction.direction}：{item.reason}")
    for item in delivery.unplaced:
        why.setdefault(item.candidate, []).append(item.reason)
    return {
        "policy": dump(delivery.policy),
        "list": [{**views[entry.candidate], "placements": dump(entry.placements)} for entry in delivery.entries],
        "not_listed": [{**views[name], "reasons": why[name]} for name in sorted(set(views) - shown)],
        "directions": dump(delivery.directions),
    }


def notices(features, judgments, places, pictures=(), gaps=()) -> list[str]:
    """使用者必须知道的限制：证据只有文字、判断含替代数据或出自模型、还有没收齐的位置和图。"""
    lines = []
    if any(trait.level == "claimed" and trait.text for item in features for trait in item.traits.values()):
        lines.append(("有的作用" if pictures else "凭画面才能确证的作用") + "目前只有文字主张，没有看图核实")
    stand_in = sum(item.stand_in for item in judgments)
    if stand_in:
        lines.append(f"{len(judgments)} 条判断中有 {stand_in} 条是替代数据，不代表专业质量")
    model = sum(bool(getattr(item, "model", None)) for item in judgments)
    if model:
        lines.append(f"{len(judgments)} 条判断中有 {model} 条是模型判断，未经校准，不代表专业质量")
    unseen = sum(item.visibility != "confirmed" for item in pictures)
    if unseen:
        lines.append(f"有 {unseen} 张图不能证明出图前收到了全部文字和商品原图")
    if gaps:
        lines.append(f"还缺 {len(gaps)} 张合格的图，涉及的方案待核，见 actions")
    missing = sum(place.state != "returned" for place in places)
    if missing:
        lines.append(f"还有 {missing} 个位置没有收齐，见 actions")
    return lines


def snapshot_id(content: dict) -> str:
    return "D-" + digest(content)[:16]
