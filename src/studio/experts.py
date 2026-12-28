"""各位专家专属的展示规范。规则跟着专家走，写在矩阵里，候选预览和以后的商业制作用同一份。

规范的句子与《专家创意候选与交互协作契约》第 3 节逐字相同，由测试核对。没有列在这里的专家没有专属规范，出图不受影响。
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from contracts.codec import ContractError
from contracts.search import Display, Matrix, View


@dataclass(frozen=True)
class Norm:
    """text 是规范原文，look 是请不看方案的一方写下画面里的哪些事实，view 是每案必有的那张图。"""

    text: tuple[str, ...]
    look: str
    view: View


NORMS = {
    "搭配专家": Norm(
        (
            "背景纯白、干净，没有任何环境元素。",
            "以真人模特形态展示，默认头到脚完整入画。必要时可以另加白底模特局部图，不能代替全身图。",
            "禁止室内、街道、自然等场景，禁止家具、车辆、咖啡杯、书籍等场景道具。",
            "鞋、包、帽子、眼镜、首饰等构成穿搭的配饰允许出现，不算道具。",
            "允许自然光影和轻微接地阴影。",
            "组图只用合格的独立原图排版。",
            "这里限制的是画面，不是创意：职业、生活方式、使用场景等专业维度照常探索，通过服装组合、材质、色彩、穿法和配饰体现。",
        ),
        "背景和地面各是什么颜色、有没有墙面、地平线、景物或渐变色块。除了人，和穿在身上、戴着、背着、提着的东西，画面里还有什么，手里拿着什么。"
        "头顶和双脚是不是都在画面里，哪里被裁掉",
        View("full", "全身正面，头顶到鞋底完整入画，背景纯白", "全身"),
    ),
}


def assigned(matrix: Matrix, expert: str) -> Matrix:
    """写明这份矩阵归哪位专家。有专属规范的照抄进去，那张必有的视图没有就补上，已经有的照它原来的写法。

    一个视图都没有的，是委托只要文字：规范照记，不替用户加图。
    """
    norm = NORMS.get(expert)
    if not norm:
        return replace(matrix, expert=expert, display=None)
    views = matrix.views if not matrix.views or norm.view.id in {item.id for item in matrix.views} else (norm.view, *matrix.views)
    return replace(matrix, expert=expert, views=views, display=Display(norm.text, norm.look, norm.view.id))


def check(matrix: Matrix) -> None:
    """新运行派发前核：写明了专家的，规范须与配置逐字相同。手写矩阵没有写明专家的，这里认不出来。"""
    norm = NORMS.get(matrix.expert)
    if not norm and matrix.display:
        raise ContractError(f"矩阵写了展示规范，{f'但 {matrix.expert} 没有专属规范' if matrix.expert else '却没有写明是哪位专家（expert）'}")
    if norm and (not matrix.display or (matrix.display.text, matrix.display.look) != (norm.text, norm.look)):
        raise ContractError(f"矩阵写明是{matrix.expert}，展示规范（display）却{'缺失' if not matrix.display else '与现行规范不同'}。请用 prepare 重新生成，或照抄现行规范")
