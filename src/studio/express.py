"""轻量专业适配：把已选的 TaskSpec 和要出的预览图写成待发全文。

statements 和 picture 列出必须原样送达的句子，express 负责排版。Harness 按前者核对后者，
模板漏掉任何一处差别都会在发送前被拦下。展示名称（label）不进入待发内容。
"""

from __future__ import annotations

from contracts.execution import Segment
from contracts.review import CandidateVersion
from contracts.search import OPEN, UNSPECIFIED, Matrix, SearchSpec, TaskSpec, View

FIELDS = ("proposal", "key_relations", "conditions")
OPERATORS = {
    "Vary": "变化", "Invert": "反转", "Relax": "解除假设",
    "Reframe": "重构视角", "Transfer": "机制迁移", "Recombine": "关系重组", UNSPECIFIED: "不指定，由你自己选",
}
PARAMETERS = {
    "viewpoint": "视角", "domain_distance": "领域距离", "abstraction": "抽象层级", "mechanism": "目标机制",
    "open_value": "开放项取值", "radicality": "变化幅度", "temporal_shift": "时间尺度", "system_boundary": "系统边界",
}
ROLES = {"product": "商品原图，商品以它为准", "reference": "参考图，只按委托写明的用途参考"}
# 重出时要改正的问题单独成段，之后据此复验。
ISSUE = "issue"


def given(spec: SearchSpec, *, brief: bool = True) -> dict[str, list[str]]:
    """委托、商品事实、必须保持的条件和随附图片。"""
    commission = [f"委托：{spec.text}"]
    if spec.open and brief:
        commission.append(f"开放项：{'、'.join(spec.open)}")
    commission += [f"随附第 {n} 张图：{image.source}，{ROLES[image.role]}" for n, image in enumerate(spec.images, 1)]
    return {
        "commission": commission,
        **{f"fact:{item.id}": [f"事实：{item.text}"] for item in spec.facts},
        **{f"fixed:{item.id}": [f"必须保持：{item.text}"] for item in spec.fixed},
    }


def views_of(matrix: Matrix, task: TaskSpec) -> list[View]:
    """这项任务的一份方案要出哪几个视图的选稿图。"""
    needed = {view for item in matrix.relations if task.direction == OPEN or item.id in (task.relation, *task.links) for view in item.views}
    return [view for view in matrix.views if view.id in needed]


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
    if task.direction == OPEN:
        lines += [f"已列的关系，新关系须在它们之外：{text}" for text in observe.values()]
        lines.append("没有找到新关系也可以，照常交一份完整方案，在 key_relations 写明它靠的是哪项已列关系")
    lines.append(f"差别在这里观察：{task.observe}")
    # 不先说明，方案里写的取景会与选稿图对不上。
    lines += [f"选稿时按这个视图出图，方案须在其中成立：{view.text}" for view in views_of(matrix, task)]
    return {
        **given(spec), f"task:{task.id}": lines,
        "returns": ["返回一个 JSON 列表，每项写明 proposal（怎么做）、key_relations（靠什么关系成立）、"
                    "conditions（哪些条件不能丢，没有就写空列表）。"],
    }


def scheme(item: CandidateVersion | dict) -> list[str]:
    """方案全文。"""
    read = item.get if isinstance(item, dict) else lambda name: getattr(item, name)
    return [
        f"做法：{read('proposal')}", *(f"关键关系：{line}" for line in read("key_relations")),
        *(f"成立条件：{line}" for line in read("conditions"))]


def picture(spec: SearchSpec, matrix: Matrix, item: CandidateVersion, view: View, issue: str | None) -> dict[str, list[str]]:
    """一张预览图的待发内容。只含这一版方案和这一个视图，不带其他候选。"""
    spots = [relation.observe for relation in matrix.relations if view.id in relation.views]
    return {
        **given(spec, brief=False), f"candidate:{item.id}": scheme(item),
        f"view:{view.id}": [
            "按上面的方案出 1 张选稿预览图，画面以外的内容不要写进图里。", f"这一张的视图：{view.text}",
            *(f"画面里必须看得清：{spot}" for spot in spots)],
        **({ISSUE: [f"上一张图有问题：{issue}", "这一张必须改正上面的问题，前后说法不一致的以后面的为准，其余照方案不变。"]} if issue else {}),
        "returns": ["返回一个 JSON 列表，共 1 项，写明 caption（一句话说明画面里实际画出了什么）。"],
    }


def contrast(spec: SearchSpec, matrix: Matrix, item: CandidateVersion, view: View, change: str) -> dict[str, list[str]]:
    """一张对照图的待发内容：照这一版现在的图，只改一处。不说为什么要改，也不带别的方案。"""
    wanted = picture(spec, matrix, item, view, None)
    returns = wanted.pop("returns")
    return {**wanted, "contrast": [
        f"随附第 {len(spec.images) + 1} 张图：这一版现在的{view.label or view.id}图，照它改画",
        f"只改这一处，其余与现在的图完全相同：{change}"], "returns": returns}


def express(spec: SearchSpec, matrix: Matrix, task: TaskSpec) -> tuple[Segment, ...]:
    return segments(statements(spec, matrix, task))


def segments(wanted: dict[str, list[str]]) -> tuple[Segment, ...]:
    return tuple(Segment(source, "\n".join(lines)) for source, lines in wanted.items())
