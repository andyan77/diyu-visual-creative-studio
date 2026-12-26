"""H10 候选部分：把已采用的完整项存成候选版本。只保存来源和内容，不评价，也不授予任何执行权。"""

from __future__ import annotations

from contracts.codec import ContractError, digest, parse
from contracts.review import CandidateVersion


def form(item: dict, task: dict, source: dict) -> CandidateVersion | str:
    """做法、关键关系、成立条件三项齐全才成为候选，否则返回原因，只作草稿。没有条件须明写为空列表。"""
    def lines(name: str) -> list:
        value = item.get(name)
        return [value] if isinstance(value, str) else value

    content = {"proposal": item.get("proposal"), "key_relations": lines("key_relations"), "conditions": lines("conditions")}
    if content["key_relations"] == []:
        return "没有写明靠什么关系成立"
    origin = {"task_id": task["task_id"], "task_ref": task["source"]["task_ref"]}
    try:
        return parse(CandidateVersion, {
            "id": "C-" + digest([origin["task_ref"], content])[:16], **origin, **content,
            "request_id": source["request_id"], "index": source["index"], "raw_ref": source["raw_ref"],
        })
    except ContractError as error:
        return str(error)
