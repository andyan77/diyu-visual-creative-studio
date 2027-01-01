"""候选、主责的判断、实际特征、搜索状态与交付清单。

各种判断都按问题 ID 对应，并必须写明是否为替代数据（stand_in）。by 是有权作判断的一方。
由模型代为作出的在 model 写明执行端，一律属于未经校准的模型判断。用户的看图确认和选定没有 model，只能由用户本人作出。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from contracts.codec import Verbatim, added
from contracts.search import Effect, Goal, Lock, Matrix, Mode, Question, TaskPlan, TaskSpec, Want

# 观察时看不清的作用，和方案没有涉及的关系。
UNKNOWN, ABSENT = "unknown", "not_applicable"
# 创作者认为交给他的方向在这次的条件下做不成立时，proposal 以这几个字开头写明原因。这是一次完整的答复，不是候选，也不是少交。
DECLINED = "不成立："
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
    """只看图、不看方案时写下的事实。goods 是画面里商品的样子，seen 逐项关系写看到什么。

    有展示规范的，在 frame 写下画面的环境和取景。
    """

    question_id: str
    goods: str
    seen: dict[str, str]
    by: str
    stand_in: bool
    model: str | None = added(None)
    frame: str | None = added(None)


@dataclass(frozen=True)
class Flaw:
    """某个视图画错商品、遮挡或看不清。这张图因此不能证明任何作用。"""

    view: str
    text: str


@dataclass(frozen=True)
class Shown:
    """一张图符不符合展示规范：met 符合，broken 不符，unclear 看不清。后两种在 text 写明是哪里，这张图因此不能用。"""

    view: str
    result: Literal["met", "broken", "unclear"]
    text: str | None = None


@dataclass(frozen=True)
class Discovery:
    """已列关系之外的一项新关系：靠什么成立、作用于什么、相对已有方向新在哪里、在哪里看到。只在本次使用，不写回矩阵。

    views 是要在哪几个视图里才看得清，这次没有那张图也照写。seen 是在这些图里看清了没有：yes 确实做到，no 看清了却没有做到，unclear 看不清、
    被挡住、裁掉了或没有那张图。两项都写明、图也都合格，才有图证。
    """

    relation: str
    subject: str
    effect: str
    where: str
    views: tuple[str, ...] = added(())
    seen: Literal["yes", "no", "unclear"] | None = added(None)


@dataclass(frozen=True)
class Observation:
    """effects 写明每项关键关系上的作用类。矩阵没有的作用先在 temporary 里立临时类再引用。只重核响应时 effects 留空。

    discovery 由主责核过才写：确是新关系，不只是换了名字。
    display 是逐张对照展示规范的结论，有规范时每张图都要写。
    """

    question_id: str
    response: Literal["full", "partial", "none", "unknown"]
    effects: dict[str, str]
    by: str
    stand_in: bool
    basis: str
    temporary: tuple[Effect, ...] = ()
    flaws: tuple[Flaw, ...] = added(())
    model: str | None = added(None)
    discovery: Discovery | None = added(None)
    display: tuple[Shown, ...] = added(())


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
class Locking:
    """用户锁定或解除一项局部决定。images 是当时确证它的图。同一项关系只有一项锁定有效。

    meaning 是当时矩阵里这项关系和这类作用的含义，写成校验值。
    """

    lock: Lock
    images: dict[str, str]
    locked: bool
    by: str
    stand_in: bool
    meaning: str | None = None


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
class Probe:
    """现有证据分不开两种解释时，主责提出的最小改动：在哪一版的哪个视图上只改哪一处，tells 写明改后怎样各说明什么。"""

    candidate: str
    view: str
    change: str
    tells: str


@dataclass(frozen=True)
class Finding:
    """主责对改派依据的核对。没有 model 字段，因为这一问不交给模型。"""

    question_id: str
    answer: Literal["confirmed", "rejected", "unknown"]
    by: str
    stand_in: bool
    basis: str
    probe: Probe | None = None


@dataclass(frozen=True)
class Habit:
    """没有看过矩阵的一方对一批成果的归纳。works 是方案 → 最后靠什么起作用，同一种写同一句。

    shared 是这几份都采用、委托却没有提出的做法或前提。
    """

    question_id: str
    works: dict[str, str]
    shared: tuple[str, ...]
    by: str
    stand_in: bool
    model: str | None = None


@dataclass(frozen=True)
class Origin:
    """主责对一处共同点的核对：从哪来，去掉它方案还成不成立（needed），有没有挡住用户要的选择（limits）。"""

    question_id: str
    source: Literal["commission", "fact", "professional", "template", "model", "unknown"]
    needed: Literal["yes", "no", "unknown"]
    limits: Literal["yes", "no", "unknown"]
    by: str
    stand_in: bool
    basis: str
    model: str | None = None


@dataclass(frozen=True)
class Clash:
    """主责对一批合格方案的核对：哪几对不能同时采用。pairs 是“甲、乙”→ 原因，unsure 是说不清的几对，没有列出的可以同时采用。"""

    question_id: str
    pairs: dict[str, str]
    unsure: tuple[str, ...]
    by: str
    stand_in: bool
    model: str | None = None


@dataclass(frozen=True)
class Echo:
    """主责对一批合格方案里各处新关系的核对。also 是提出它的方案 → 也做到同一处的几份，unsure 是说不清的几份，没有列出的就是没有做到。"""

    question_id: str
    also: dict[str, tuple[str, ...]]
    unsure: dict[str, tuple[str, ...]]
    by: str
    stand_in: bool
    basis: str
    model: str | None = None


@dataclass(frozen=True)
class Reviews:
    schema: Literal["reviews/1"]
    observations: tuple[Observation, ...] = ()
    appraisals: tuple[Appraisal, ...] = ()
    interchanges: tuple[Interchange, ...] = ()
    rankings: tuple[Ranking, ...] = ()
    viewings: tuple[Viewing, ...] = added(())
    findings: tuple[Finding, ...] = added(())
    habits: tuple[Habit, ...] = added(())
    origins: tuple[Origin, ...] = added(())
    clashes: tuple[Clash, ...] = added(())
    echoes: tuple[Echo, ...] = added(())


# ---- 接续 ----


@dataclass(frozen=True)
class Brought:
    """接续时原样带来的一版方案：它在父运行的位置、当时派发的任务、原返来自哪次运行的哪笔请求，和现在用的预览图。

    held 是它因为改自锁定的那一版而要守住的锁定（编号），那一版没有一起带来时也要守。随任务带着的写在任务里，不在这里。
    """

    candidate: str
    position: str
    task: TaskSpec
    run: str
    request_id: str
    executor: str
    visible: bool
    previews: tuple[Preview, ...] = ()
    held: tuple[str, ...] = ()


@dataclass(frozen=True)
class Continuation:
    """从 parent 开出的接续运行。candidates 是用户指定的父版，resumed 是续做的机会，都写父运行里的位置。

    views 是获准补图的“方案/视图”，为空表示带来的方案缺哪张必要的图就补哪张。
    goal 是这次连同带来的一共要几套。写了就以它为准，委托里原来的数不改，再往后接续也沿用。
    unsure 是锁定的那一版没有一起带来、而在父运行里已经待复核的锁定（关系 → 原因）。basis 是为什么先接着做这几版。
    """

    schema: Literal["continuation/1"]
    parent: str
    candidates: tuple[Brought, ...]
    resumed: tuple[str, ...] = ()
    views: tuple[str, ...] | None = None
    unsure: dict[str, str] = field(default_factory=dict)
    basis: str | None = added(None)
    goal: Goal | None = added(None)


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
    barred 是执行保障现在不放行出图的原因。next 是这张图现在怎样接着做，与查询该位置得到的是同一句，为空就是接续 request_id 那一笔。
    """

    candidate: str
    view: str
    flaw: str | None = None
    barred: Verbatim | None = None
    lost: bool = added(False)
    unseen: bool = added(False)
    request_id: str | None = added(None)
    next: Verbatim | None = added(None)


@dataclass(frozen=True)
class Doubt:
    """这一版先不判合格：要守住的锁定待复核，等用户重新锁定或解除；或作者标明的成立条件放错了栏，等主责改一版放回去。"""

    candidate: str
    reason: Verbatim


@dataclass(frozen=True)
class Found:
    """一项新关系和它的来源：reserved 按专业方声明的操作主动寻找，free 出自不指定做法的机会，natural 是别的任务自然带出的。

    lack 是图还证明不了它的原因。有这一项的不算新增，也不凭它判同判异。
    """

    id: str
    relation: str
    subject: str
    effect: str
    where: str
    source: Literal["reserved", "free", "natural"]
    level: Level
    lack: str | None = added(None)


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
    discovery: Found | None = added(None)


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
    """used 列出实际依据了哪些问题的判断。gaps 里的方案要先有合格的图，doubts 里的要先复核锁定，在那之前不问是否合格。

    locks 是据以判断的锁定，待复核的写明原因。held 是各版要守住其中哪几项（编号），没有的不列。
    """

    status: Status
    features: tuple[Feature, ...] = ()
    verdicts: tuple[Verdict, ...] = ()
    needs: tuple[Question, ...] = ()
    used: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    gaps: tuple[Gap, ...] = ()
    doubts: tuple[Doubt, ...] = ()
    locks: tuple[Lock, ...] = ()
    held: dict[str, tuple[str, ...]] = field(default_factory=dict)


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

    sent 表示真的交出去过：执行端收下过，或说不清收没收下。能证明从未收下的不算。visible 表示执行端确认收到的就是实发内容。barred 是下一步需要派发、而执行保障现在不放行的原因。
    revised 是 candidates 里由主责改出来的几版，它们不是任务的原返，不能说明任务做出了什么。
    declined 是创作者答复这个方向做不成立的原因，这时没有候选。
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
    revised: tuple[str, ...] = ()
    declined: Verbatim | None = added(None)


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
    doubt: Doubt | None = None


@dataclass(frozen=True)
class SearchState:
    tasks: dict[str, TaskSpec]
    effects: dict[str, tuple[Effect, ...]]
    progress: dict[str, Progress]
    features: dict[str, Feature] = field(default_factory=dict)
    verdicts: dict[str, Verdict] = field(default_factory=dict)
    gaps: dict[str, Gap] = field(default_factory=dict)
    mode: Mode = "PREPLAN"
    held: tuple[str, ...] = ()
    wanted: tuple[Want, ...] = ()
    promised: tuple[Want, ...] = ()
    unplanned: tuple[str, ...] = ()
    doubts: dict[str, Doubt] = field(default_factory=dict)
    # 首次规划时就因资料受损做不了的必保任务。只影响约定有没有交齐，不影响这次运行做没做完。
    lost: tuple[str, ...] = added(())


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
class Due:
    """约定需要的一类作用现在交得出几个。candidates 是抵上的合格方案。要独占一份的，那一份只抵这一项；可以兼证的（shared），同一份也能给别的、同样可以兼证的作证。"""

    relation: str
    effect: str
    count: int
    candidates: tuple[str, ...]
    shared: bool | None = added(None)

    @property
    def short(self) -> int:
        return self.count - len(self.candidates)


@dataclass(frozen=True)
class AdvanceResult:
    """due 是委托约定的各类作用还缺几个，promised 是这次接续答应补的还缺几个。

    complete 是答应的都做到了：都排进了计划，每个位置都收齐，必要的图都合格，锁定没有待复核的，获准补的缺项都补上了。
    """

    status: Status
    state: SearchState | None = None
    coverage: Coverage | None = None
    cells: tuple[Cell, ...] = ()
    convergence: tuple[Convergence, ...] = ()
    actions: tuple[Action, ...] = ()
    reasons: tuple[str, ...] = ()
    due: tuple[Due, ...] = ()
    promised: tuple[Due, ...] = ()
    complete: bool = False


@dataclass(frozen=True)
class Repeat:
    """实际成果里反复出现的一处。只是线索，核过来源、是否必要、有没有挡住选择之后才有结论。

    kind：single 同一项关系反复落在同一种作用上，pairing 单项分散、两项的搭配却总是同一种，mechanism 作用不同、靠的却是同一种机制，
    premise 委托没有提出、成果却共同采用。ruling：necessary 必要的共同点，不算固着，open 可以另试，noted 说不清，只留记录。没有核过为空。
    """

    kind: Literal["single", "pairing", "mechanism", "premise"]
    text: Verbatim
    tasks: tuple[str, ...]
    candidates: tuple[str, ...]
    ruling: Literal["necessary", "open", "noted"] | None = None
    why: Verbatim | None = None


@dataclass(frozen=True)
class RecurResult:
    """mechanisms 是归纳出的机制 → 靠它的方案，连没有集中的也列。clash 是哪几份不能同时采用，没有核过为空。"""

    status: Status
    repeats: tuple[Repeat, ...] = ()
    mechanisms: dict[str, tuple[str, ...]] = field(default_factory=dict)
    clash: Clash | None = None
    needs: tuple[Question, ...] = ()
    used: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


# ---- C08：反馈改派 ----


@dataclass(frozen=True)
class Change:
    """把一个还没有派发的机会换成另一项任务，连同全部依据。

    converged 是几项任务在 relation 上确证同为 effect，limit 是它们共同沿用的 limit 挡住了 want。
    finding 和 confirmation 是主责和用户各自回答的问题，stand_in 表示其中有替代数据。
    """

    opportunity: str
    planned: str
    task: TaskSpec
    ground: Literal["converged", "limit"]
    want: Want
    tasks: tuple[str, ...]
    candidates: tuple[str, ...]
    effect: str | None
    limit: str | None
    finding: str
    confirmation: str
    stand_in: bool


@dataclass(frozen=True)
class ProbeResult:
    """对照图目前的结果。probe 是实际照着做的改动，state 为 none 表示没有取得可用的图，note 写明原因。"""

    question_id: str
    probe: Probe
    state: Literal["pending", "done", "none"]
    ref: str | None = None
    note: Verbatim | None = None


@dataclass(frozen=True)
class Ablation:
    """一次对照的处置。run 待执行，waiting 等结果或等主责看，told 可区分，unknown 仍未知，needless 无需执行。"""

    question_id: str
    probe: Probe
    outcome: Literal["run", "waiting", "told", "unknown", "needless"]
    reason: Verbatim


@dataclass(frozen=True)
class Decided:
    """用户对一个现行问题已经作出的回答，连同当时要看的几版方案和要比的那项关系。"""

    question: Question
    answer: str
    members: tuple[str, ...]
    relation: str


@dataclass(frozen=True)
class ReassignResult:
    """change 为空时，waiting 列出还在等什么。两者都空即已有结论：沿用原计划，原因见 reasons。

    needs 问主责，offers 请用户看图确认，members 是要看的几版方案，relation 是要比的那项关系。
    decided 是用户已经答过、现在仍算数的，派发之前可以改口。
    """

    status: Status
    change: Change | None = None
    waiting: tuple[str, ...] = ()
    needs: tuple[Question, ...] = ()
    offers: tuple[Question, ...] = ()
    members: tuple[str, ...] = ()
    relation: str | None = None
    decided: tuple[Decided, ...] = ()
    ablations: tuple[Ablation, ...] = ()
    used: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


# ---- C09：交付清单 ----


@dataclass(frozen=True)
class DeliveryPolicy:
    """展示策略，只影响清单。top 是每个方向最多几个，写空就是全部列出。total 是整份清单去重后最多几个。first 是总限装不下全部时先列的几份，次序照旧。

    skip 是这次不列的几份：以前交过，用户要换一批。与它们确认可以互换的也不列，不拿同一个主意换个编号再交一次。
    keep 是换一批时用户点名留下的几版，一定照列这几版本身，不由别的代表，也不因为同组的交过就跳过。
    """

    level: str = "L2"
    top: int | None = 3
    total: int | None = None
    directions: tuple[str, ...] = ()
    seed: int = 0
    first: tuple[str, ...] = added(())
    skip: tuple[str, ...] = added(())
    keep: tuple[str, ...] = added(())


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
    """label 只给矩阵里没有的方向写，说明是哪一处新关系。"""

    direction: str
    level: str
    shown: tuple[str, ...]
    held: tuple[Held, ...]
    label: str | None = added(None)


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
