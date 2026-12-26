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


def progress(plan, pool: dict) -> list[Progress]:
    """计划中每个输出位置的进展，包括还没有请求的位置。"""
    found = {place["position"]: place for place in pool["positions"]}
    stopped = next((item["basis"] for item in pool["revoked"] if item["position"] == "整个运行"), None)
    outputs = {task.id: task.outputs for task in plan.tasks}
    result = []
    for row in plan.rows:
        for number in range(1, outputs[row.task_id] + 1):
            position = f"{row.batch}/{row.opportunity}/s{number}"
            place = found.get(position)
            if not place:
                state = "unsent" if stopped is None else "stopped"
                result.append(Progress(position, row.task_id, state, note=stopped))
                continue
            last, mine = place["requests"][-1], tuple(pool["placed"][position])
            # 方案沿用前一笔时，看的是那一笔有没有核实送达。
            source = next((r for r in place["requests"] if place["items"] and r["request_id"] == place["items"][0]["request_id"]), last)
            state, note = STATES[last["state"]], place["next"] or last["note"]
            if last["visibility"] == "mismatch" and state in ("returned", "incomplete"):
                state = "misdelivered"
            elif state == "returned" and not mine:
                state, note = "incomplete", f"各字段都有但内容不足，要补全请以 {last['request_id']} 为前序重出（user_request）"
            result.append(Progress(
                position, row.task_id, state, sent=any(r["attempts"] for r in place["requests"]),
                visible=source["visibility"] == "confirmed", candidates=mine, request_id=last["request_id"],
                note=note,
            ))
    return result


def follow(plan, matrix, places, features, verdicts) -> AdvanceResult:
    """从计划开始逐个收下事件，得到当前搜索状态和建议。"""
    result = cie.advance(None, Event(start=SearchStart(plan, matrix)))
    events = [
        *(Event(progress=item) for item in places), *(Event(feature=item) for item in features),
        *(Event(verdict=item) for item in verdicts),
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
        },
        "verdict": verdict and {key: value for key, value in dump(verdict).items() if key != "candidate"},
    }


def arrange(delivery: DeliveryList, views: dict[str, dict]) -> dict:
    """清单、各方向归属，以及每个未展示候选的原因。每个候选恰好出现在 list 或 not_listed 之一。"""
    shown = {entry.candidate for entry in delivery.entries}
    why: dict[str, list[str]] = {}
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


def notices(features, judgments, places) -> list[str]:
    """使用者必须知道的限制：证据只有文字、判断含替代数据、还有没收齐的位置。"""
    lines = []
    if any(trait.level == "claimed" and trait.text for item in features for trait in item.traits.values()):
        lines.append("凭画面才能确证的作用目前只有文字主张，没有看图核实")
    stand_in = sum(item.stand_in for item in judgments)
    if stand_in:
        lines.append(f"{len(judgments)} 条判断中有 {stand_in} 条是替代数据，不代表专业质量")
    missing = sum(place.state != "returned" for place in places)
    if missing:
        lines.append(f"还有 {missing} 个位置没有收齐，见 actions")
    return lines


def snapshot_id(content: dict) -> str:
    return "D-" + digest(content)[:16]
