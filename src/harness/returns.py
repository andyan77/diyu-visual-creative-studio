"""H06 响应完整性：把已保存的原返拆成完整项和缺项。不拼接、不补写、不因一项失败丢掉其他项。"""

from __future__ import annotations

import json

from contracts.execution import ReturnContract


def split(raw: str | None, contract: ReturnContract) -> dict:
    """返回 complete、incomplete、surplus 和 missing（还缺几项）。"""
    result = {"complete": [], "incomplete": [], "surplus": [], "missing": contract.items}
    if raw is None:
        return result
    try:
        data = json.loads(raw)
    except ValueError:
        result["incomplete"].append({"index": 0, "reason": "原返不是可拆分的 JSON，保留原件待核"})
        return result
    items = data if isinstance(data, list) else [data]
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            result["incomplete"].append({"index": index, "reason": "不是键值对象"})
            continue
        # 无条件须明写为空列表。缺字段、null 和空文本都算未给出。
        absent = [name for name in contract.fields if item.get(name) is None or item.get(name) == ""]
        if absent:
            result["incomplete"].append({"index": index, "reason": f"缺少 {'、'.join(absent)}", "item": item})
        elif len(result["complete"]) >= contract.items:
            result["surplus"].append({"index": index, "item": item})
        else:
            result["complete"].append({"index": index, "item": item})
    result["missing"] = contract.items - len(result["complete"])
    return result
