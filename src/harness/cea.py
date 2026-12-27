"""H10 候选部分：把已采用的完整项和主责改出的新版存成候选版本。只保存来源和内容，不评价，也不授予任何执行权。"""

from __future__ import annotations

from contracts.codec import ContractError, digest, parse
from contracts.review import CandidateVersion, Revision


def content(item: dict) -> dict:
    """做法、关键关系、成立条件三项齐全才成为候选，否则抛出 ContractError，只作草稿。没有条件须明写为空列表。"""
    def lines(name: str) -> tuple[str, ...]:
        value = item.get(name)
        return parse(tuple[str, ...], [value] if isinstance(value, str) else value, name)

    found = {
        "proposal": parse(str, item.get("proposal"), "proposal"),
        "key_relations": lines("key_relations"), "conditions": lines("conditions"),
    }
    if not found["key_relations"]:
        raise ContractError("没有写明靠什么关系成立")
    return found


def form(item: dict, task: dict, source: dict) -> CandidateVersion:
    found, task_ref = content(item), task["source"]["task_ref"]
    return CandidateVersion(
        id="C-" + digest([task_ref, found])[:16], task_id=task["task_id"], task_ref=task_ref, **found,
        request_id=source["request_id"], index=source["index"], raw_ref=source["raw_ref"],
    )


def revised(parent: dict, revision: Revision) -> CandidateVersion:
    """改出的新版。来源仍指向最初的原返，parent 指向上一版，内容相同也另成一版。"""
    found = content({name: getattr(revision, name) for name in ("proposal", "key_relations", "conditions")})
    return CandidateVersion(**{
        **parent, **found, "id": "C-" + digest([parent["task_ref"], found, revision.parent])[:16], "parent": revision.parent})
