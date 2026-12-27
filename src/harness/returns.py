"""H06 响应完整性：把已保存的原返拆成完整项和缺项。不拼接、不补写、不因一项失败丢掉其他项。"""

from __future__ import annotations

import json

from contracts.codec import ContractError
from contracts.execution import ReturnContract


def split(raw: str | None, contract: ReturnContract, check=None, images=()) -> dict:
    """返回 complete、incomplete、surplus 和 missing（还缺几项）。

    check 核一项的内容，不足时抛出 ContractError。内容不足的不占名额，后面的完整项按原次序补上。
    images 是已保存的返回图，全部留在结果里。约定带图的项须恰好有一张可用的图，坏图写明原因，多出时不猜用哪张。
    """
    result = {"complete": [], "incomplete": [], "surplus": [], "missing": contract.items}
    if images:
        result["images"] = list(images)
    if raw is None:
        return result
    try:
        data = json.loads(raw)
    except ValueError:
        result["incomplete"].append({"index": 0, "reason": "原返不是可拆分的 JSON，保留原件待核"})
        return result
    if isinstance(data, dict) and list(data) == ["items"] and "items" not in contract.fields:
        # 有的执行端要求最外层是对象，列表放在 items 里。
        data = data["items"]
    items = data if isinstance(data, list) else [data]
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            result["incomplete"].append({"index": index, "reason": "不是键值对象"})
            continue
        # 无条件须明写为空列表。缺字段、null 和空文本都算未给出。
        absent = [name for name in contract.fields if item.get(name) is None or item.get(name) == ""]
        reason = f"缺少 {'、'.join(absent)}" if absent else None
        if check and not reason:
            try:
                check(item)
            except ContractError as error:
                reason = str(error)
        pictures = {}
        if contract.images:
            own = [image for image in images if image["item"] == index]
            pictures = {"images": [image["ref"] for image in own if "reason" not in image]}
            if len(own) != 1:
                reason = reason or f"应带 1 张图，{f'返回了 {len(own)} 张' if own else '没有归属明确的返回图'}"
            else:
                reason = reason or own[0].get("reason")
        if reason:
            result["incomplete"].append({"index": index, "reason": reason, "item": item, **pictures})
        elif len(result["complete"]) >= contract.items:
            result["surplus"].append({"index": index, "item": item, **pictures})
        else:
            result["complete"].append({"index": index, "item": item, **pictures})
    result["missing"] = contract.items - len(result["complete"])
    return result


def place(result: dict, later: dict[int, dict]) -> dict[int, dict]:
    """约定中的第几项 → 完整项。本次的按原次序占位，later 是随后补缺得到的，依次放进本次所缺的位置。"""
    size = slot = len(result["complete"]) + result["missing"]
    placed = {}
    for item in reversed(result["complete"]):
        # 前面有不完整的项、后面多出完整项时，往前靠，次序不变。
        slot = min(item["index"], slot - 1)
        placed[slot] = item
    holes = [slot for slot in range(size) if slot not in placed]
    return placed | {holes[slot]: item for slot, item in later.items()}
