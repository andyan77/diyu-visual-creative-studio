"""候选、主责的判断、实际特征、搜索状态与交付清单。

主责的四种判断都按问题 ID 对应，并必须写明是否为替代数据（stand_in）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from contracts.codec import Verbatim
from contracts.search import Effect, Matrix, Question, TaskPlan, TaskSpec

# 观察时看不清的作用，和方案没有涉及的关系。
UNKNOWN, ABSENT = "unknown", "not_applicable"
Level = Literal["confirmed", "claimed"]
Status = Literal["OK", "NEEDS", "INVALID_INPUT", "UNSUPPORTED"]


@dataclass(frozen=True)
class CandidateVersion:
    """一份完整方案。ID 由任务版本和内容算出，同一内容再次返回不增项。request_id 和 raw_ref 指向首次返回它的原件。"""

    id: str
    task_id: str
    task_ref: str
    proposal: str
    key_relations: tuple[str, ...]
    conditions: tuple[str, ...]
    request_id: str
    index: int
    raw_ref: str


# ---- 主责的判断 ----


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


@dataclass(frozen=True)
class Appraisal:
    """是否合格。develop 写明值得深化时还缺什么。"""

    question_id: str
    verdict: Literal["qualified", "rejected", "pending"]
    by: str
    stand_in: bool
    basis: str
    develop: str | None = None


@dataclass(frozen=True)
class Interchange:
    """两个候选在某交付方向上能否互换。"""

    question_id: str
    answer: Literal["confirmed", "rejected", "unknown"]
    by: str
    stand_in: bool
    basis: str


@dataclass(frozen=True)
class Ranking:
    """order 从最推荐开始，同一档并列。没有列入的即不推荐。reasons 为每个合格候选写明理由。"""

    question_id: str
    order: tuple[tuple[str, ...], ...]
    reasons: dict[str, str]
    by: str
    stand_in: bool


@dataclass(frozen=True)
class Reviews:
    schema: Literal["reviews/1"]
    observations: tuple[Observation, ...] = ()
    appraisals: tuple[Appraisal, ...] = ()
    interchanges: tuple[Interchange, ...] = ()
    rankings: tuple[Ranking, ...] = ()


# ---- C05、C06：特征与比较 ----


@dataclass(frozen=True)
class Trait:
    effect: str
    level: Level
    text: str | None = None


@dataclass(frozen=True)
class Feature:
    """从原件认出的实际特征，与计划意图分开。traits 覆盖全部关键关系。"""

    candidate: str
    task_id: str
    response: Literal["full", "partial", "none", "unknown"]
    traits: dict[str, Trait]
    by: str
    stand_in: bool
    basis: str


@dataclass(frozen=True)
class Verdict:
    """premise 是作出判断时所依据的响应、全部实际作用和证据级别的摘要，供下游核对，不给使用者看。"""

    candidate: str
    verdict: Literal["qualified", "rejected", "pending"]
    by: str
    stand_in: bool
    basis: str
    premise: str
    develop: str | None = None


@dataclass(frozen=True)
class ObserveResult:
    """used 列出实际依据了哪些问题的判断。"""

    status: Status
    features: tuple[Feature, ...] = ()
    verdicts: tuple[Verdict, ...] = ()
    needs: tuple[Question, ...] = ()
    used: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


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


@dataclass(frozen=True)
class SearchState:
    tasks: dict[str, TaskSpec]
    effects: dict[str, tuple[Effect, ...]]
    progress: dict[str, Progress]
    features: dict[str, Feature] = field(default_factory=dict)
    verdicts: dict[str, Verdict] = field(default_factory=dict)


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
    status: Status
    delivery: DeliveryList | None = None
    needs: tuple[Question, ...] = ()
    used: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
