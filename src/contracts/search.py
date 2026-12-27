"""委托、专业矩阵、搜索规范、判断与计划。"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal

from contracts.codec import added, digest
from contracts.execution import ImageInput

# 开放发现不属于任何已列的方向和关系。不指定做法的一次，操作记为 UNSPECIFIED。
OPEN, UNSPECIFIED = "open", "unspecified"
LOCK = "lock:"
Mode = Literal["PREPLAN", "FEEDBACK_REASSIGN"]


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
class Aim:
    """某项关系上的一类作用。"""

    relation: str
    effect: str


@dataclass(frozen=True)
class Want:
    """委托需要的一类作用，和至少要几个合格的方案。"""

    relation: str
    effect: str
    count: int = 1


@dataclass(frozen=True)
class Commission:
    """用户委托。机会等数值留空时由应用入口按架构第 4.1 节补默认值。

    反馈改派须写明 wanted。wait_s 是留作改派的机会从首次派发起最多等多少秒，到时没有结论就按原计划派发。
    """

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
    mode: Mode = added("PREPLAN")
    wanted: tuple[Want, ...] = added(())
    wait_s: int | None = added(None)


@dataclass(frozen=True)
class Lock:
    """用户锁定的一项局部决定：某一版在某项关系上的作用。之后从它改出或接续出的新版，都要在图里看得见同样的作用。

    recheck 不为空就是待复核，写明依据为什么不再成立。这样的锁定不当成有效，也不能用来规划。
    """

    relation: str
    candidate: str
    effect: str
    text: str
    recheck: str | None = added(None)

    @property
    def id(self) -> str:
        """交给新任务照做的那条固定项的编号。作用编号相同、说法不同的是两项锁定。"""
        return f"{LOCK}{self.relation}:{self.candidate}:{digest([self.effect, self.text])[:12]}"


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
    fills: tuple[Aim, ...] = added(())


@dataclass(frozen=True)
class Resumed:
    """接续时获准续做的一项：父运行计划里还没有派发的任务。origin 写明是哪次运行的哪个机会，fills 是那个机会答应补的缺项。"""

    origin: str
    task: TaskSpec
    fills: Aim | None = added(None)


@dataclass(frozen=True)
class SearchSpec:
    """本次搜索已冻结的唯一规范，所有默认值均已补齐。

    round 大于 1 是接续：只做 fill（获准补的缺项，一条占一次机会）和 resumed，不重新探索。
    tried 是前面各次运行派发过的任务。past 是带来的旧任务当时带着的锁定要求，只用来读懂它们，不表示现在还有效。
    现在有效的锁定不在这里，封存计划时才写进计划。
    """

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
    mode: Mode
    opportunities: int
    max_outputs: int
    max_candidates: int
    discovery: int
    seed: int
    images: tuple[ImageInput, ...] = added(())
    wanted: tuple[Want, ...] = added(())
    wait_s: int | None = added(None)
    # 委托没有写明开放发现的次数，discovery 是缺省值：必保任务连同出图放得下之后才留。
    discovery_spare: bool = added(False)
    round: int = added(1)
    fill: tuple[Aim, ...] = added(())
    resumed: tuple[Resumed, ...] = added(())
    tried: tuple[str, ...] = added(())
    past: tuple[FixedItem, ...] = added(())

    def bound(self, constraints) -> SearchSpec:
        """只留这些编号的固定项。各项任务带着的不同：锁定之前派发的，不受后来的锁定约束。"""
        found = {item.id: item for item in (*self.fixed, *self.past) if item.id in constraints}
        return replace(self, fixed=tuple(found.values()), past=())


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
    """某方向允许的一种操作。text 是专业方提供的中性任务文本。

    fills 是专业方认为它适合尝试的作用，反馈改派只从写了 fills 的操作里找替代。
    observe 只用于开放发现，写明在哪里观察差别。
    """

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
    fills: tuple[Aim, ...] = added(())
    observe: str | None = added(None)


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
    """discovery 是专业方为开放发现声明的操作，不属于任何搜索方向。"""

    schema: Literal["matrix/2"]
    matrix: str
    revision: str
    dimensions: tuple[Dimension, ...]
    relations: tuple[Relation, ...]
    search_directions: tuple[Direction, ...]
    shared_defaults: tuple[SharedDefault, ...] = ()
    delivery_directions: tuple[DeliveryDirection, ...] = added(())
    views: tuple[View, ...] = added(())
    discovery: tuple[OperatorUse, ...] = added(())


@dataclass(frozen=True)
class Question:
    """需要有资格的人回答的一个判断。ID 由问题和材料算出。

    response 只重核响应，用在以前观察时没有给出任务要求的方案上，回答写成不带作用的 Observation。
    """

    id: str
    kind: Literal["shared_limit", "viewing", "observation", "response", "appraisal", "interchange", "ranking", "merge", "finding", "reassign"]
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
    """replaces 只出现在现行计划里，是这个机会在封存计划中原来的任务。origin 是接续时续做的那一项原来在哪里。

    fills 是这个机会答应补的缺项，再接续时跟着机会走。
    """

    batch: str
    opportunity: str
    task_id: str
    task_ref: str
    replaces: str | None = added(None)
    origin: str | None = added(None)
    fills: Aim | None = added(None)


@dataclass(frozen=True)
class Carried:
    """接续时从父运行带来的一个位置，已经有方案。只供查看和核对，不占机会，不再派发。"""

    position: str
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
    """held 是留作反馈改派的机会，写作“批次/机会”。wanted 已换成规范关系。carried 是接续时带来的位置。

    locks 是封存时有效的锁定，新任务都带着它们。promised 是获准补的缺项各要做到几个合格的，按封存时已有的加上要补的算。
    unplanned 是答应了、还没有排进计划的，只出现在接续封存计划之前。
    """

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
    mode: Mode = added("PREPLAN")
    held: tuple[str, ...] = added(())
    wanted: tuple[Want, ...] = added(())
    carried: tuple[Carried, ...] = added(())
    locks: tuple[Lock, ...] = added(())
    promised: tuple[Want, ...] = added(())
    unplanned: tuple[str, ...] = added(())


@dataclass(frozen=True)
class PlanResult:
    """used 列出实际依据了哪些问题的判断。"""

    status: Literal["OK", "GAP", "NEEDS", "INVALID_INPUT", "UNSUPPORTED"]
    plan: TaskPlan | None = None
    needs: tuple[Question, ...] = ()
    used: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
