"""H06 响应完整性：把已保存的原返拆成完整项和缺项。不拼接、不补写、不因一项失败丢掉其他项。"""

from __future__ import annotations

import json

from contracts.codec import ContractError
from contracts.execution import ReturnContract


def split(raw: str | None, contract: ReturnContract, check=None, images=()) -> dict:
    """返回 complete、incomplete、surplus 和 missing（还缺几项）。

    check 核一项的内容，不足时抛出 ContractError。内容不足的不占名额，后面的完整项按原次序补上。
    images 是已保存的返回图，全部留在结果里。约定带图的项，可用的图不够就算不完整，坏图写明原因。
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
            sound = [image["ref"] for image in own if "reason" not in image]
            pictures = {"images": sound[:contract.images]}
            if len(sound) < contract.images and not reason:
                broken = "".join(f"。{image['reason']}" for image in own if "reason" in image)
                reason = f"应带 {contract.images} 张图，可用的只有 {len(sound)} 张{broken}"
        if reason:
            result["incomplete"].append({"index": index, "reason": reason, "item": item, **pictures})
        elif len(result["complete"]) >= contract.items:
            result["surplus"].append({"index": index, "item": item, **pictures})
        else:
            result["complete"].append({"index": index, "item": item, **pictures})
    result["missing"] = contract.items - len(result["complete"])
    return result
