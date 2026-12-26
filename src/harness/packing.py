"""H03 隔离组包：核对来源、可见范围和必须送达的内容，拼成实际发出的全文。"""

from __future__ import annotations

from contracts.codec import ContractError
from contracts.execution import ExecutionTask


def assemble(task: ExecutionTask) -> str:
    foreign = sorted({s.source for s in task.segments} - set(task.visible))
    if foreign:
        raise ContractError(f"待发内容含可见范围以外的来源：{'、'.join(foreign)}")
    absent = sorted(set(task.visible) - {s.source for s in task.segments})
    if absent:
        raise ContractError(f"应送达的来源没有进入待发内容：{'、'.join(absent)}")
    text = "\n\n".join(s.text for s in task.segments)
    lost = [item for item in task.must_carry if item not in text]
    if lost:
        raise ContractError(f"待发全文缺少必须送达的内容：{'；'.join(lost)}")
    return text
