"""候选、主责的判断、实际特征、搜索状态与交付清单。

各种判断都按问题 ID 对应，并必须写明是否为替代数据（stand_in）。by 是有权作判断的一方。
由模型代为作出的在 model 写明执行端，一律属于未经校准的模型判断。用户的看图确认和选定没有 model，只能由用户本人作出。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from contracts.codec import Verbatim, added
from contracts.search import Effect, Matrix, Question, TaskPlan, TaskSpec

# 观察时看不清的作用，和方案没有涉及的关系。
UNKNOWN, ABSENT = "unknown", "not_applicable"
Level = Literal["confirmed", "claimed"]
Status = Literal["OK", "NEEDS", "INVALID_INPUT", "UNSUPPORTED"]
# 先看图的一方不是主责，看的时候也不知道方案。
OBSERVER, USER = "独立观察者", "用户"


@dataclass(frozen=True)
class CandidateVersion:
    """一份完整方案。ID 由任务版本和内容算出，同一内容再次返回不增项。request_id 和 raw_ref 指向首次返回它的原件。

    parent 是改版所依据的上一版。
    """

    id: str
    task_id: str
    task_ref: str
    proposal: str
    key_relations: tuple[str, ...]
    conditions: tuple[str, ...]
    request_id: str
    index: int
    raw_ref: str
    parent: str | None = added(None)


@dataclass(frozen=True)
class Revision:
    """主责改出的新版。keeps 写明哪些视图不受影响、可以沿用上一版的图，以及依据。没有写的视图重新出图。"""

    parent: str
    proposal: str
    key_relations: tuple[str, ...]
    conditions: tuple[str, ...]
    by: str
    stand_in: bool
    basis: str
    keeps: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Preview:
    """某一版方案的一张预览图。reused 写明沿用自哪一版及依据，lost 表示原件打不开。

    issue 是这一版看它之前就要复验的问题：重出时要改正的，或上一版在同一张图上记下的。
    flaw 是到现在还没有复验的问题，看过并且没有问题就为空。
    visibility 为 confirmed 才证明出图的一方收到了全部文字和商品原图。
    """

    candidate: str
    view: str
    source: str
    version: str
    ref: str
    media_type: str
    width: int
    height: int
    request_id: str
    visibility: Literal["confirmed", "unknown"]
    issue: str | None = None
    reused: str | None = None
    flaw: str | None = added(None)
    lost: bool = added(False)


# ---- 观察与主责的判断 ----


@dataclass(frozen=True)
class Viewing:
    """只看图、不看方案时写下的事实。goods 是画面里商品的样子，seen 逐项关系写看到什么。"""

    question_id: str
    goods: str
    seen: dict[str, str]
    by: str
    stand_in: bool
    model: str | None = added(None)


@dataclass(frozen=True)
class Flaw:
    """某个视图画错商品、遮挡或看不清。这张图因此不能证明任何作用。"""

    view: str
    text: str


@dataclass(frozen=True)
class Observation:
    """effects 写明每项关键关系上的作用类。矩阵没有的作用先在 temporary 里立临时类再引用。"""

    question_id: str
    response: Literal["full", "partial", "none", "unknown"]
    effects: dict[str, str]
    by: str
    stand_in: bool
    basis: str
    temporary: tuple[Effect, ...] = ()
    flaws: tuple[Flaw, ...] = added(())
    model: str | None = added(None)


@dataclass(frozen=True)
class Appraisal:
    """是否合格。develop 写明值得深化时还缺什么。"""

    question_id: str
    verdict: Literal["qualified", "rejected", "pending"]
    by: str
    stand_in: bool
    basis: str
    develop: str | None = None
    model: str | None = added(None)


@dataclass(frozen=True)
class Interchange:
    """两个候选在某交付方向上能否互换。"""

    question_id: str
    answer: Literal["confirmed", "rejected", "unknown"]
    by: str
    stand_in: bool
    basis: str
    model: str | None = added(None)


@dataclass(frozen=True)
class Confirmation:
    """用户看过原图后，决定一组可互换的方案是否共用一个代表。没有回答或跳过都不合并。"""

    question_id: str
    answer: Literal["confirmed", "rejected", "skipped"]
    by: str
    stand_in: bool


@dataclass(frozen=True)
class Choice:
    """用户选定或撤回某一版。cea 就是选定的那一版，现在的 CEA 与它不同就要复核。"""

    candidate: str
    delivery: str
    cea: str
    images: dict[str, str]
    chosen: bool
    by: str
    stand_in: bool


@dataclass(frozen=True)
class Ranking:
    """order 从最推荐开始，同一档并列。没有列入的即不推荐。reasons 为每个合格候选写明理由。"""

    question_id: str
    order: tuple[tuple[str, ...], ...]
    reasons: dict[str, str]
    by: str
    stand_in: bool
    model: str | None = added(None)


@dataclass(frozen=True)
class Reviews:
    schema: Literal["reviews/1"]
    observations: tuple[Observation, ...] = ()
    appraisals: tuple[Appraisal, ...] = ()
    interchanges: tuple[Interchange, ...] = ()
    rankings: tuple[Ranking, ...] = ()
    viewings: tuple[Viewing, ...] = added(())


# ---- C05、C06：特征与比较 ----


@dataclass(frozen=True)
class Trait:
    effect: str
    level: Level
    text: str | None = None


@dataclass(frozen=True)
class Evidence:
    """认作用时依据的一张图。有 flaw 的不能证明作用。"""

    view: str
    ref: str
    flaw: str | None = None


@dataclass(frozen=True)
class Gap:
    """方案的一张必要的图还不能用：没有图，原件打不开（lost），或有问题没有复验（flaw）。

    unseen 表示这组图还没有看过，先看图再决定要不要重出。request_id 是再出这一张时要接续的请求。
    barred 是执行保障现在不放行出图的原因。
    """

    candidate: str
    view: str
    flaw: str | None = None
    barred: Verbatim | None = None
    lost: bool = added(False)
    unseen: bool = added(False)
    request_id: str | None = added(None)


@dataclass(frozen=True)
class Feature:
    """从原件认出的实际特征，与计划意图分开。traits 覆盖全部关键关系。

    evidence 是所依据的图，viewing 是所依据的独立观察的摘要，都没有图时为空。
    """

    candidate: str
    task_id: str
    response: Literal["full", "partial", "none", "unknown"]
    traits: dict[str, Trait]
    by: str
    stand_in: bool
    basis: str
    evidence: tuple[Evidence, ...] = added(())
    viewing: str | None = added(None)
    model: str | None = added(None)


@dataclass(frozen=True)
class Verdict:
    """premise 是作出判断时所依据的响应、全部实际作用、证据级别、图和独立观察的摘要，供下游核对，不给使用者看。"""

    candidate: str
    verdict: Literal["qualified", "rejected", "pending"]
    by: str
    stand_in: bool
    basis: str
    premise: str
    develop: str | None = None
    model: str | None = added(None)


@dataclass(frozen=True)
class ObserveResult:
    """used 列出实际依据了哪些问题的判断。gaps 里的方案要先有合格的图，在那之前不问是否合格。"""

    status: Status
    features: tuple[Feature, ...] = ()
    verdicts: tuple[Verdict, ...] = ()
    needs: tuple[Question, ...] = ()
    used: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    gaps: tuple[Gap, ...] = ()


@dataclass(frozen=True)
class RelationAssessment:
    pair: tuple[str, ...]
    relation: str
    result: Literal["same", "different", "unknown", "not_applicable"]
    level: Level
    reason: str


@dataclass(frozen=True)
class CompareResult:
    status: Status
    assessments: tuple[RelationAssessment, ...] = ()
    reasons: tuple[str, ...] = ()


# ---- C07、C08：搜索状态与建议 ----


@dataclass(frozen=True)
class Progress:
    """一个输出位置的进展。unclear 为结果不明，stopped 为撤权或授权到期，misdelivered 为收到的与实发不符。

    visible 表示执行端确认收到的就是实发内容。barred 是下一步需要派发、而执行保障现在不放行的原因。
    """

    position: str
    task_id: str
    state: Literal["unsent", "unclear", "misdelivered", "incomplete", "failed", "returned", "stopped", "abandoned"]
    sent: bool = False
    visible: bool = False
    candidates: tuple[str, ...] = ()
    request_id: str | None = None
    note: Verbatim | None = None
    barred: Verbatim | None = None


@dataclass(frozen=True)
class SearchStart:
    plan: TaskPlan
    matrix: Matrix


@dataclass(frozen=True)
class Event:
    """一次只带一件事。同一位置或候选的事件再次到达，只更新不增项。"""

    start: SearchStart | None = None
    progress: Progress | None = None
    feature: Feature | None = None
    verdict: Verdict | None = None
    gap: Gap | None = None


@dataclass(frozen=True)
class SearchState:
    tasks: dict[str, TaskSpec]
    effects: dict[str, tuple[Effect, ...]]
    progress: dict[str, Progress]
    features: dict[str, Feature] = field(default_factory=dict)
    verdicts: dict[str, Verdict] = field(default_factory=dict)
    gaps: dict[str, Gap] = field(default_factory=dict)


@dataclass(frozen=True)
class Coverage:
    """四种覆盖。前四项按任务计数，attempted 与 partly 列出关系，后两项按证据级别计作用类。"""

    planned: int
    sent: int
    visible: int
    returned: int
    attempted: tuple[str, ...]
    partly: tuple[str, ...]
    effects: dict[str, int]
    effective: dict[str, int]


@dataclass(frozen=True)
class Cell:
    """一类作用下的候选。全部为空表示已声明而尚未出现。"""

    relation: str
    effect: str
    text: str
    level: Level | None = None
    qualified: tuple[str, ...] = ()
    leads: tuple[str, ...] = ()
    pending: tuple[str, ...] = ()
    rejected: tuple[str, ...] = ()


@dataclass(frozen=True)
class Convergence:
    """不同任务在共同目标关系上确证得到同一类作用。shared_defaults 是它们共同沿用的前提。"""

    relation: str
    effect: str
    tasks: tuple[str, ...]
    candidates: tuple[str, ...]
    shared_defaults: tuple[str, ...]


@dataclass(frozen=True)
class Action:
    """只是建议。gap 是它要处理的缺口，evidence 列出对应的请求或候选。"""

    kind: Literal["pause", "repair", "stop", "exploit", "explore", "keep"]
    target: str
    reason: str
    gap: Literal["unsent", "undelivered", "incomplete", "unclear", "unresponsive", "evidence", "quality"] | None = None
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class AdvanceResult:
    status: Status
    state: SearchState | None = None
    coverage: Coverage | None = None
    cells: tuple[Cell, ...] = ()
    convergence: tuple[Convergence, ...] = ()
    actions: tuple[Action, ...] = ()
    reasons: tuple[str, ...] = ()


# ---- C09：交付清单 ----


@dataclass(frozen=True)
class DeliveryPolicy:
    """展示策略，只影响清单。top 是每个方向最多几个，total 是整份清单去重后最多几个。"""

    level: str = "L2"
    top: int = 3
    total: int | None = None
    directions: tuple[str, ...] = ()
    seed: int = 0


@dataclass(frozen=True)
class Placement:
    """在某方向的名次。members 是由它代表的可互换候选。"""

    direction: str
    rank: int
    reason: str
    by: str
    stand_in: bool
    members: tuple[str, ...] = ()
    model: str | None = added(None)


@dataclass(frozen=True)
class Entry:
    candidate: str
    placements: tuple[Placement, ...]


@dataclass(frozen=True)
class Held:
    candidate: str
    reason: str


@dataclass(frozen=True)
class DirectionView:
    direction: str
    level: str
    shown: tuple[str, ...]
    held: tuple[Held, ...]


@dataclass(frozen=True)
class DeliveryList:
    """entries 按展示次序。unplaced 是不属于所列任何方向的候选。"""

    policy: DeliveryPolicy
    entries: tuple[Entry, ...]
    directions: tuple[DirectionView, ...]
    unplaced: tuple[Held, ...]


@dataclass(frozen=True)
class DeliverResult:
    """offers 是请用户看图确认的合并，不回答也不影响清单。"""

    status: Status
    delivery: DeliveryList | None = None
    needs: tuple[Question, ...] = ()
    used: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    offers: tuple[Question, ...] = ()
