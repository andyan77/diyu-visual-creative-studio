"""轻量专业适配：把已选的 TaskSpec 和要出的预览图写成待发全文。

statements 和 picture 列出必须原样送达的句子，express 负责排版。Harness 按前者核对后者，
模板漏掉任何一处差别都会在发送前被拦下。展示名称（label）不进入待发内容。
"""

from __future__ import annotations

import cie
from contracts.execution import Segment
from contracts.review import DECLINED, CandidateVersion
from contracts.search import OPEN, Matrix, SearchSpec, TaskSpec, Thing, View
from studio import experts

FIELDS = ("proposal", "key_relations", "conditions")
# 方案以外的说明另写一栏，只留在原返里供查看，不进候选，也就不进出图和判断。
NOTE = "note"
ROLES = {"product": "商品原图，商品以它为准", "reference": "参考图，只按委托写明的用途参考"}
# 委托没有写的不是限制。创作者不先知道这一点，会把参考图里有的、资料里举的当成必须用。
OWN = "委托、事实、必须保持和这项任务里没有写明的，都由你定：另外用什么、用几样、怎样合在一起，也可以主动不用。参考图里有的不等于要用"
# 执行端可以把一栏分成几段返回，候选却只收整段的方案。长方案容易分段，所以由 prepare 写出的矩阵都写明这一句。
WHOLE = "proposal 写成一整段文字，要分点就在文字里换行，不要写成列表。"
# 重出时要改正的问题单独成段，之后据此复验。
ISSUE = "issue"
# 专家专属的展示规范单独成段，构思、预览、重出和对照图都原样带着。
DISPLAY = "display"
# 一张图听谁的，只由这一段定下，写在各处说法之后。首拍、重出和对照图共用。
FRAME = "frame"


THINGS = {"core": "核心商品，已经定下，不拿来变化", "choice": "可以选用，不等于必须用", "reference": "只供参考，不等于要用，也不是必选"}
HOLDS = {"yes": "能", "no": "不能"}


def known(item: Thing) -> list[str]:
    """委托写明的一件东西：身份、已经定下的状态、只属于它的事实和确认过的部位。不清楚的部位不写，不替它下结论。"""
    return [
        f"{item.id}：{item.text}（{THINGS[item.role]}）", *(f"{item.id} 已经定下：{state.dimension}={state.state}" for state in item.states),
        *(f"{item.id} 的事实：{fact.text}" for fact in item.facts), *(f"{item.id} 的{part.id}：{HOLDS[part.holds]}{part.can}" for part in item.parts or () if part.holds in HOLDS)]


def given(spec: SearchSpec, *, brief: bool = True) -> dict[str, list[str]]:
    """委托、商品事实、委托写明的东西、必须保持的条件和随附图片。不看预期的独立观察不用它。"""
    commission = [f"委托：{spec.text}"]
    if spec.open and brief:
        commission.append(f"开放项：{'、'.join(spec.open)}")
    commission += [f"随附第 {n} 张图：{image.source}，{ROLES[image.role]}" for n, image in enumerate(spec.images, 1)]
    told = {"commission": commission}
    for name, items in ((("fact", "事实"), spec.facts), (("fixed", "必须保持"), spec.fixed)):
        for item in items:
            # 同一个编号写了两条不同的，两条都带上，不让后一条盖掉前一条。
            lines = told.setdefault(f"{name[0]}:{item.id}", [])
            lines += [line for line in (f"{name[1]}：{item.text}",) if line not in lines]
    return told | {f"thing:{item.id}": known(item) for item in spec.things}


def norm(matrix: Matrix) -> dict[str, list[str]]:
    """展示规范全文。没有规范的专家什么都不多带，只要文字、不出图的也不带。"""
    return {DISPLAY: ["展示规范，选稿图必须逐条遵守，与别处说法不一致的以它为准：", *matrix.display.text]} if matrix.display and matrix.views else {}


def framed(matrix: Matrix, view: View) -> dict[str, list[str]]:
    """别处说法与展示规范矛盾时听谁的。首拍、附没附上一张图的重出、对照图都只用这一句，别处不再各写一遍。

    只看矩阵里的规范和 display.full，不认字句：方案、视图和要改的地方不论怎样说，矛盾都在发出之前定下来。
    规范管的背景、场景和道具每张图都一样；取景只有 display.full 那张必须整个人入画，另加的局部图照各处写的拍。
    """
    if not matrix.display:
        return {}
    shot = (f"要求只取一段、裁掉或不拍哪里的，这一张都不照做，仍然{experts.WHOLE}。" if view.id == matrix.display.full
            else "这一张是另加的局部图，取景照上面写的来，不必改成全身。")
    return {FRAME: [
        "这一张受展示规范约束：上面各处的话，包括方案和要改正的问题，在背景、场景、道具上与展示规范不一致的，都以展示规范为准；"
        f"随附的上一张图里不合规范的，也不照它留下。{shot}其余要求照旧。"]}


def views_of(matrix: Matrix, task: TaskSpec) -> list[View]:
    """这项任务的一份方案要出哪几个视图的选稿图。"""
    needed = cie.needed(matrix, task)
    return [view for view in matrix.views if view.id in needed]


def returns(noted: bool = True) -> str:
    """构思要交回什么。1.0.0 登记过的位置沿用当时三栏的约定，noted 为假。"""
    wanted = "返回一个 JSON 列表，每项写明 proposal（怎么做）、key_relations（靠什么关系成立）、"
    if not noted:
        return wanted + "conditions（哪些条件不能丢，没有就写空列表）。"
    return wanted + (
        f"conditions（画面里哪些条件不能丢，没有就写空列表）、{NOTE}（方案以外的说明，如这次做了什么、没做什么，没有就写无）。"
        "选稿图由后面的步骤照方案出，这一步只写方案。"
        f"这个方向在这次的条件下确实做不成立的，不要硬凑：proposal 以“{DECLINED}”开头写明为什么，有更好的做法写进 {NOTE}。")


def statements(spec: SearchSpec, matrix: Matrix, task: TaskSpec) -> dict[str, list[str]]:
    """来源 → 必须原样送达的句子。"""
    *lines, where = cie.brief(matrix, task)
    if task.direction == OPEN:
        # 只列现在还能用的。写明同义的别名说法相同就不再说一遍，说法不同的照列，不按字面猜。
        known = dict.fromkeys((item.same_as or item.id, item.observe) for item in cie.usable(matrix).relations)
        lines += [f"已列的关系，新关系须在它们之外：{observe}" for _, observe in known]
        lines.append("没有找到新关系也可以，照常交一份完整方案，在 key_relations 写明它靠的是哪项已列关系")
    lines += [where, OWN]
    # 不先说明，方案里写的取景会与选稿图对不上。
    lines += [f"选稿时按这个视图出图，方案须在其中成立：{view.text}" for view in views_of(matrix, task)]
    return {**given(spec), f"task:{task.id}": lines, **norm(matrix), "returns": [returns(), *([WHOLE] if matrix.material else [])]}


def scheme(item: CandidateVersion | dict) -> list[str]:
    """方案全文。"""
    read = item.get if isinstance(item, dict) else lambda name: getattr(item, name)
    return [
        f"做法：{read('proposal')}", *(f"关键关系：{line}" for line in read("key_relations")),
        *(f"成立条件：{line}" for line in read("conditions"))]


def picture(
    spec: SearchSpec, matrix: Matrix, item: CandidateVersion, view: View, issue: str | None, base: str | None = None,
) -> dict[str, list[str]]:
    """一张预览图的待发内容。只含这一版方案和这一个视图，不带其他候选。

    base 是附在商品图之后的上一张图出自哪一版，只在重出时有。写明照它改，只改列出的问题。
    """
    change = "这一张必须改正上面的问题，前后说法不一致的以后面的为准，其余照方案不变。"
    if base:
        older = "" if base == item.id else "它是按改版之前的方案出的，与现在的方案不一致的地方以现在的方案为准。"
        change = (
            f"随附第 {len(spec.images) + 1} 张图就是上一张图，照它改画。上面的问题必须全部改正，前后说法不一致的以后面的为准。{older}"
            f"没有提到要改的，人物、姿态、构图、背景、光线和其余商品，都与它完全相同。")
    spots = [relation.observe for relation in cie.usable(matrix).relations if view.id in relation.views]
    return {
        **given(spec, brief=False), f"candidate:{item.id}": scheme(item),
        f"view:{view.id}": [
            "按上面的方案出 1 张选稿预览图，画面以外的内容不要写进图里。", f"这一张的视图：{view.text}",
            *(f"画面里必须看得清：{spot}" for spot in spots)],
        **norm(matrix),
        **({ISSUE: [f"上一张图有问题：{issue}", change]} if issue else {}), **framed(matrix, view),
        "returns": ["返回一个 JSON 列表，共 1 项，写明 caption（一句话说明画面里实际画出了什么）。"],
    }


def contrast(spec: SearchSpec, matrix: Matrix, item: CandidateVersion, view: View, change: str) -> dict[str, list[str]]:
    """一张对照图的待发内容：照这一版现在的图，只改一处。不说为什么要改，也不带别的方案。"""
    wanted = picture(spec, matrix, item, view, None)
    returns, last = wanted.pop("returns"), {FRAME: wanted.pop(FRAME)} if FRAME in wanted else {}
    return {**wanted, "contrast": [
        f"随附第 {len(spec.images) + 1} 张图：这一版现在的{view.label or view.id}图，照它改画",
        f"只改这一处，其余与现在的图完全相同：{change}", *(["现在的图与展示规范不一致的地方，以规范为准。"] if matrix.display else [])], **last, "returns": returns}


def express(spec: SearchSpec, matrix: Matrix, task: TaskSpec) -> tuple[Segment, ...]:
    return segments(statements(spec, matrix, task))


def segments(wanted: dict[str, list[str]]) -> tuple[Segment, ...]:
    return tuple(Segment(source, "\n".join(lines)) for source, lines in wanted.items())
