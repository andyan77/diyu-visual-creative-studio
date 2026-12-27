"""委托、专业矩阵、搜索规范、判断与计划。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from contracts.codec import added
from contracts.execution import ImageInput


@dataclass(frozen=True)
class Fact:
    id: str
    text: str


@dataclass(frozen=True)
class FixedItem:
    """用户明确固定的条件。locks 列出因此不能打开的共同默认。"""

    id: str
    text: str
    locks: tuple[str, ...] = ()


@dataclass(frozen=True)
class RequiredTask:
    """必保任务。不写 operator 时，该方向任一操作都算满足。"""

    direction: str
    operator: str | None = None


@dataclass(frozen=True)
class Commission:
    """用户委托。机会等数值留空时由应用入口按架构第 4.1 节补默认值。"""

    schema: Literal["commission/1"]
    id: str
    version: str
    project: str
    lead: str
    text: str
    facts: tuple[Fact, ...] = ()
    fixed: tuple[FixedItem, ...] = ()
    open: tuple[str, ...] = ()
    required: tuple[RequiredTask, ...] = ()
    opportunities: int | None = None
    max_outputs: int | None = None
    max_candidates: int | None = None
    discovery: int | None = None
    seed: int = 0
    # 商品原图与参考图，按送达次序。shown 列出其中可以在选稿页面上给用户看的来源，没列的一律不外露。
    images: tuple[ImageInput, ...] = added(())
    shown: tuple[str, ...] = added(())


@dataclass(frozen=True)
class SearchSpec:
    """本次搜索已冻结的唯一规范，所有默认值均已补齐。"""

    schema: Literal["search-spec/1"]
    commission_ref: str
    matrix_ref: str
    project: str
    lead: str
    text: str
    facts: tuple[Fact, ...]
    fixed: tuple[FixedItem, ...]
    open: tuple[str, ...]
    required: tuple[RequiredTask, ...]
    mode: Literal["PREPLAN"]
    opportunities: int
    max_outputs: int
    max_candidates: int
    discovery: int
    seed: int
    images: tuple[ImageInput, ...] = added(())


@dataclass(frozen=True)
class View:
    """一种必要视图。text 写明画面里必须看清什么，会原样发给出图的一方。"""

    id: str
    text: str
    label: str | None = None


@dataclass(frozen=True)
class Dimension:
    """same_as 声明与另一维度等义。等义子列不增加关系或机会。"""

    id: str
    type: str
    label: str | None = None
    same_as: str | None = None


@dataclass(frozen=True)
class Effect:
    """一项关系可能起到的一类作用。"""

    id: str
    text: str


@dataclass(frozen=True)
class Relation:
    """effects 由专业方事先声明，写了才是比较候选的关键关系。

    confirmed_by 说明凭什么才能确证作用。凭画面的，只有文字时一律算文字主张。
    views 是看清这项关系所需的全部视图，都有合格的图才算确证。没有写的，凭画面的关系无从确证。
    """

    id: str
    dimensions: tuple[str, ...]
    observe: str
    label: str | None = None
    same_as: str | None = None
    effects: tuple[Effect, ...] = added(())
    confirmed_by: Literal["preview", "text"] = added("preview")
    views: tuple[str, ...] = added(())


@dataclass(frozen=True)
class SharedDefault:
    """多个方向共用的默认前提及其来源。priority 是解除它的业务优先级，数字越小越优先。"""

    id: str
    text: str
    source: Literal["commission", "fact", "professional", "template", "model", "unknown"]
    directions: tuple[str, ...]
    priority: int = 1


@dataclass(frozen=True)
class OperatorUse:
    """某方向允许的一种操作。text 是专业方提供的中性任务文本。"""

    op: str
    text: str
    scope: str
    parameters: dict[str, tuple[str, ...]] = field(default_factory=dict)
    opens: str | None = None
    links: tuple[str, ...] = ()
    mechanism: str | None = None
    outputs: int = 1
    cost: dict[str, int] = field(default_factory=dict)
    label: str | None = None


@dataclass(frozen=True)
class Direction:
    """priority 数字越小越优先，同数字即同级。"""

    id: str
    relation: str
    operators: tuple[OperatorUse, ...]
    priority: int = 1
    label: str | None = None


@dataclass(frozen=True)
class DeliveryDirection:
    """组织清单用的交付方向，与搜索方向分开。level 写作 L1、L2 等，由专业方声明。"""

    id: str
    level: str
    relations: tuple[str, ...]
    parent: str | None = None
    label: str | None = None


@dataclass(frozen=True)
class Matrix:
    schema: Literal["matrix/2"]
    matrix: str
    revision: str
    dimensions: tuple[Dimension, ...]
    relations: tuple[Relation, ...]
    search_directions: tuple[Direction, ...]
    shared_defaults: tuple[SharedDefault, ...] = ()
    delivery_directions: tuple[DeliveryDirection, ...] = added(())
    views: tuple[View, ...] = added(())


@dataclass(frozen=True)
class TaskSpec:
    """CIE 搜索行。五元组为 relation、operator、parameters、scope、constraints。"""

    id: str
    direction: str
    relation: str
    operator: str
    parameters: dict[str, str]
    scope: str
    constraints: tuple[str, ...]
    keeps: tuple[str, ...]
    opens: str | None
    opens_priority: int | None
    links: tuple[str, ...]
    text: str
    observe: str
    mechanism: str | None
    outputs: int
    cost: dict[str, int]
    priority: int


@dataclass(frozen=True)
class Question:
    """需要有资格的人回答的一个判断。ID 由问题和材料算出。"""

    id: str
    kind: Literal["shared_limit", "viewing", "observation", "appraisal", "interchange", "ranking", "merge"]
    subject: str
    text: str
    answer_by: str
    materials: tuple[str, ...]


@dataclass(frozen=True)
class Judgment:
    question_id: str
    answer: Literal["confirmed", "rejected", "unknown"]
    by: str
    basis: str


@dataclass(frozen=True)
class PlanRow:
    batch: str
    opportunity: str
    task_id: str
    task_ref: str


@dataclass(frozen=True)
class Unselected:
    task_id: str
    reason: str


@dataclass(frozen=True)
class Excluded:
    """没有成为备选的组合。"""

    direction: str
    operator: str
    reason: str


@dataclass(frozen=True)
class OpenLimit:
    """已核实但本次未能尝试解除的共同限制。"""

    limit: str
    reason: str


@dataclass(frozen=True)
class TaskPlan:
    schema: Literal["task-plan/1"]
    spec_ref: str
    matrix_ref: str
    algorithm: str
    direction_order: tuple[str, ...]
    rows: tuple[PlanRow, ...]
    tasks: tuple[TaskSpec, ...]
    unselected: tuple[Unselected, ...]
    excluded: tuple[Excluded, ...]
    unresolved_limits: tuple[OpenLimit, ...]
    truncated: int
    resources: dict[str, int]


@dataclass(frozen=True)
class PlanResult:
    """used 列出实际依据了哪些问题的判断。"""

    status: Literal["OK", "GAP", "NEEDS", "INVALID_INPUT", "UNSUPPORTED"]
    plan: TaskPlan | None = None
    needs: tuple[Question, ...] = ()
    used: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
