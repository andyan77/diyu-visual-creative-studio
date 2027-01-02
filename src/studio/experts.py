"""各位专家专属的展示规范。规则跟着专家走，写在矩阵里，候选预览和以后的商业制作用同一份。

规范的句子与《专家创意候选与交互协作契约》第 3 节逐字相同，由测试核对。没有列在这里的专家没有专属规范，出图不受影响。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from contracts.codec import ContractError
from contracts.search import Display, Matrix, View


@dataclass(frozen=True)
class Norm:
    """text 是规范原文，look 是请不看方案的一方写下画面里的哪些事实，view 是每案必有的那张图。

    white 是只许白底，bare 是不许场景道具。程序只读这两项，不从原文的字句里认。
    """

    text: tuple[str, ...]
    look: str
    view: View
    white: bool = False
    bare: bool = False


# 必有的那张图要写明这一句。规范只管头到脚完整，不管从哪个角度拍。背景要求在规范正文里，不靠它认。
WHOLE = "头顶到鞋底完整入画"
# 同一张图又说只取一段、裁掉或不拍哪里，照着拍必有一条做不到。只认说取景的话：衣服裁到哪里、裤脚盖住哪里是穿法，不算。
# 这里只求早一点拦下明显的，好让人改矩阵，认不全，也不必认全，不要为了漏认的说法往里加词：
# 真正定下听谁的，是每次出图都写明的那一句（express.framed），它只看 display.full，与字句无关。出了图还要核头顶和双脚在不在画面里。
PART = "(?:头|脸|面部|上身|上半身|下身|下半身|躯干|胸|腰|臀|大腿|小腿|腿|膝|脚|足|鞋)"
SHOT = "(?:镜头|取景|构图|景别|入画|拍)"
CUTS = tuple(re.compile(text) for text in (
    f"(?:只|仅|单)(?:要|需|用)?(?:拍|取|截|画|呈现|展示|出现)[^，。；]{{0,6}}{PART}",
    # “上半身重心前移”说的是姿态，后面跟着像、照、构图的才是取景。
    "(?<![上下])半身|(?:只|仅)[^，。；]{0,4}[上下]半身|[上下]半身(?:像|照|图|取景|构图|景别|镜头)|七分身|大头|胸像|特写|近景",
    f"(?:不|无需|不必|不用)(?:要)?(?:拍|画|出现|包括|包含|呈现|展示)[^，。；]{{0,6}}{PART}",
    f"{PART}[^，。；]{{0,6}}(?:不入画|不用入画|不必入画|出画|在画外|不进画面|不在画面|不拍|不出现|不要拍)",
    f"(?:画面|照片|图|人物|{SHOT})[^，。；]{{0,8}}(?:裁|截|切)[^，。；]{{0,3}}{PART}|{PART}[^，。；]{{0,6}}(?:裁掉|裁去|裁切|截掉|截去|切掉)",
    f"(?:画面|镜头|取景|构图)[^，。；看露见]{{0,4}}(?:止于|止在|停在|到|从|下缘在|上缘在){PART}",
    f"^截(?:到|至|在){PART}",
    f"{SHOT}[^，。；]{{0,6}}{PART}(?:部|盖)?(?:以上|以下)|{PART}(?:部|盖)?(?:以上|以下)[^，。；]{{0,4}}{SHOT}"))
# 核之前先去掉的几种说法：说整个人的，和说不许裁的。只去掉这几个字，同一句里别的话照核。
KEEPS = re.compile(
    "全身|(?:从)?头(?:顶)?(?:拍|画)?到(?:鞋底|脚底|脚|鞋)"
    "|都?(?:不|别|勿|未|没有|避免|禁止|不得|不能|不可|不要|不许)[^，。；]{0,4}(?:裁|截|切|出画|在画外|半身|特写|近景|只|仅)")
# 说另一张图、另加什么的，只去掉说它的那一段，同一句里说这一张的照核。
OTHER = re.compile("(?:[^，。；]{0,6}(?:特写|近景))?另(?:外)?(?:一张|拍|加|附|配)[^，。；]*")
SPLIT = re.compile(r"[，,、。；;！!\n]|但是|但|却|不过|然而|可是")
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
        View("full", f"全身，{WHOLE}，背景纯白", "全身"), white=True, bare=True,
    ),
}
# 只做一件核心商品时，这位专家接的是声明里的哪一类委托。没有列出的不从名字里猜，由委托写明。
WORKS = {"搭配专家": "singleLook", "买手专家": "singleBuy"}


def assigned(matrix: Matrix, expert: str) -> Matrix:
    """写明这份矩阵归哪位专家。有专属规范的照抄进去，那张必有的视图没有就补上。已经有的一字不改，没有写明头到脚的不收，不替它拼一句上去。

    一个视图都没有的，是委托只要文字：规范照记，不替用户加图。
    """
    norm = NORMS.get(expert)
    if not norm:
        return replace(matrix, expert=expert, display=None)
    views = matrix.views
    if views and norm.view.id not in {item.id for item in views}:
        views = (norm.view, *views)
    given = replace(matrix, expert=expert, views=views, display=Display(norm.text, norm.look, norm.view.id))
    check(given)
    return given


def cropped(text: str) -> tuple[str, ...]:
    """整个人都要入画的那张图里，又说只取一段或裁掉哪里的几句。与先写哪一句无关。"""
    return tuple(clause for clause in SPLIT.split(text) if any(cut.search(KEEPS.sub("", OTHER.sub("", clause))) for cut in CUTS))


def check(matrix: Matrix) -> None:
    """新运行派发前核：写明了专家的，规范须与配置逐字相同，必有的那张图须是配置里的那张。手写矩阵没有写明专家的，这里认不出来。"""
    norm = NORMS.get(matrix.expert)
    if not norm and matrix.display:
        raise ContractError(f"矩阵写了展示规范，{f'但 {matrix.expert} 没有专属规范' if matrix.expert else '却没有写明是哪位专家（expert）'}")
    if norm and (not matrix.display or (matrix.display.text, matrix.display.look) != (norm.text, norm.look)):
        raise ContractError(f"矩阵写明是{matrix.expert}，展示规范（display）却{'缺失' if not matrix.display else '与现行规范不同'}。请用 prepare 重新生成，或照抄现行规范")
    if norm and matrix.views and (matrix.display.full != norm.view.id or not any(item.id == norm.view.id and WHOLE in item.text for item in matrix.views)):
        raise ContractError(
            f"矩阵写明是{matrix.expert}，每份方案必须有一张{norm.view.label}图，局部图不能代替。请把 display.full 写成 {norm.view.id}，"
            f"并在 views 里声明编号为 {norm.view.id} 的视图，text 写明“{WHOLE}”，再写本案的要求。只拍局部的另写一张")
    if norm and (split := [clause for item in matrix.views if item.id == norm.view.id for clause in cropped(item.text)]):
        raise ContractError(
            f"{norm.view.id} 这张既要“{WHOLE}”，又写了“{'”“'.join(split)}”，照着拍必有一条做不到。要整个人入画的去掉后面这几句；要看清局部的，另写一张视图。说的不是取景的，请换个不会误会的说法")
