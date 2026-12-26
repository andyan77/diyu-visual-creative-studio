"""轻量专业适配：把已选的 TaskSpec 写成待发全文。

statements 列出必须原样送达的句子，express 负责排版。Harness 按前者核对后者，
模板漏掉任何一处差别都会在发送前被拦下。展示名称（label）不进入待发内容。
"""

from __future__ import annotations

from contracts.execution import Segment
from contracts.search import Matrix, SearchSpec, TaskSpec

FIELDS = ("proposal", "key_relations", "conditions")
OPERATORS = {
    "Vary": "变化", "Invert": "反转", "Relax": "解除假设",
    "Reframe": "重构视角", "Transfer": "机制迁移", "Recombine": "关系重组",
}
PARAMETERS = {
    "viewpoint": "视角", "domain_distance": "领域距离", "abstraction": "抽象层级", "mechanism": "目标机制",
    "open_value": "开放项取值", "radicality": "变化幅度", "temporal_shift": "时间尺度", "system_boundary": "系统边界",
}


def statements(spec: SearchSpec, matrix: Matrix, task: TaskSpec) -> dict[str, list[str]]:
    """来源 → 必须原样送达的句子。"""
    defaults = {item.id: item.text for item in matrix.shared_defaults}
    observe = {item.id: item.observe for item in matrix.relations}
    lines = [f"本次任务：{task.text}", f"操作：{OPERATORS[task.operator]}", f"作用范围：{task.scope}"]
    lines += [f"{PARAMETERS[name]}：{value}" for name, value in sorted(task.parameters.items())]
    lines += [f"沿用默认前提：{defaults[name]}" for name in task.keeps]
    if task.opens:
        lines.append(f"本任务开放：不再要求“{defaults[task.opens]}”，可以改变它")
    lines += [f"同时考虑：{observe[name]}" for name in task.links]
    lines.append(f"差别在这里观察：{task.observe}")
    commission = [f"委托：{spec.text}"]
    if spec.open:
        commission.append(f"开放项：{'、'.join(spec.open)}")
    return {
        "commission": commission,
        **{f"fact:{item.id}": [f"事实：{item.text}"] for item in spec.facts},
        **{f"fixed:{item.id}": [f"必须保持：{item.text}"] for item in spec.fixed},
        f"task:{task.id}": lines,
        "returns": ["返回一个 JSON 列表，每项写明 proposal（怎么做）、key_relations（靠什么关系成立）、"
                    "conditions（哪些条件不能丢，没有就写空列表）。"],
    }


def express(spec: SearchSpec, matrix: Matrix, task: TaskSpec) -> tuple[Segment, ...]:
    return tuple(Segment(source, "\n".join(lines)) for source, lines in statements(spec, matrix, task).items())
