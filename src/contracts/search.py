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
class Seen:
    """一条事实是看哪一张图的哪一版得来的。"""

    source: str
    version: str


@dataclass(frozen=True)
class Fact:
    """value 是能直接拿来判断的那个值，供专业声明的适用条件用。没有写就只有文字，看不出来的也不写，不当成没有。

    seen 写了的，只在委托还附着那一版图时才作数。图换了版就要重核。
    """

    id: str
    text: str
    value: str | None = added(None)
    seen: Seen | None = added(None)


@dataclass(frozen=True)
class FixedItem:
    """用户明确固定的条件。locks 列出因此不能打开的共同默认。"""

    id: str
    text: str
    locks: tuple[str, ...] = ()


@dataclass(frozen=True)
class Chosen:
    """某个专业变量取的一个状态。"""

    dimension: str
    state: str


@dataclass(frozen=True)
class Aim:
    """某项关系上的一类作用。"""

    relation: str
    effect: str


@dataclass(frozen=True)
class RequiredTask:
    """必保任务。不写 operator 时，该方向任一操作都算满足。写了 states 的，任务须正好取了点名的这几个状态。

    aim 写明要冲着哪一类作用去。同一方向、同一操作有几项只给问题的任务时，靠它分清是哪一项。
    """

    direction: str
    operator: str | None = None
    states: tuple[Chosen, ...] = added(())
    aim: Aim | None = added(None)


@dataclass(frozen=True)
class Want:
    """委托需要的一类作用，和至少要几个合格的方案。

    shared 写 true：同一份方案可以同时给这一项和别的、同样写了 true 的约定作用作证。不写或写 false，这一项要独占一份，那一份不再抵任何别的。
    同一类要几个的，总是几份不同的方案。
    """

    relation: str
    effect: str
    count: int = 1
    shared: bool | None = added(None)


Rule = Literal["about", "exact", "least", "most"]
Force = Literal["must", "forbid", "prefer", "reference", "open", "differ"]


@dataclass(frozen=True)
class Goal:
    """用户要交付几套。rule 是这个数怎么算：about 只说了一个数目，exact 恰好，least 至少，most 最多。quote 是原话。

    它是要交的套数，不是探索几次，也不是授权：安排几次由应用入口和规划据此推算，写在计划里。
    """

    count: int
    rule: Rule = "about"
    quote: str | None = None


@dataclass(frozen=True)
class Ideas:
    """约定要几种实质不同的，和这个数怎么算。loose 是没有另外写明几种，只是说套数的那一句要彼此不同：报实得几种，不写成欠几种。"""

    count: int
    rule: Rule
    loose: bool = False


@dataclass(frozen=True)
class Requirement:
    """从委托文字里列出的一条要求和它的去向：成为固定条件（fixed 是编号）、必保任务、约定作用、开放项，或写明这次为什么不安排。

    quote 是委托里的原话。alone 表示两次互不相见的列举里只有一次列出它。
    required 管哪些任务必须派出去，派发前核。wanted 管成果里哪类作用至少要几个合格的，成果判过之后核。
    distinct 是这句原话里写明的数目：至少要几个明显不同的方案。原话没有写数目的不填。
    between 是几份之间要一起变的几项关系，单看一份看不出来：要有同一对合格方案，在这几项上都确证不同。成果判过之后核。
    """

    id: str
    quote: str
    text: str
    alone: bool = False
    fixed: str | None = None
    required: tuple[RequiredTask, ...] = ()
    wanted: tuple[Want, ...] = ()
    open: str | None = None
    why: str | None = None
    distinct: int | None = added(None)
    between: tuple[str, ...] = added(())
    # distinct 那个数怎么算，原话里说的。
    rule: Rule | None = added(None)
    # 这句说的是几份之间怎样才算不同：只在这几项关系上不同的不算。只说要明显不同、没有说怎样才算的为空列表。不是这类要求的为空。
    minor: tuple[str, ...] | None = added(None)
    # 委托说这件事的强度，取值与 Ask.force 相同。each 是每一份都要守，还是整批里有就行。读不准的不填。
    force: Force | None = added(None)
    each: bool | None = added(None)


@dataclass(frozen=True)
class Confirmed:
    """有人看过清单和委托原文，认为要求列全了。stand_in 为真是演练。"""

    by: str
    basis: str
    stand_in: bool


@dataclass(frozen=True)
class Prepared:
    """生效委托的来历：出自哪份原委托，各条要求怎样落实。没有 confirmed 就是要求是否列全未确认。

    separate 是委托里说各项能不能分开交的那句原话，委托没有说就为空。
    browse 为 all 的，清单缺省全部列出：新的开放单品搭配按这条，别的委托缺省每个方向 3 个。
    pinned 是程序为了不让约定作用被挤掉而写成必保的几项。它们只保证排得上，不是用户点名要的做法，那一类作用由别的方案交出来了也算数。
    """

    commission_ref: str
    requirements: tuple[Requirement, ...]
    confirmed: Confirmed | None = None
    separate: str | None = None
    pinned: tuple[RequiredTask, ...] = added(())
    browse: Literal["all"] | None = added(None)


@dataclass(frozen=True)
class Part:
    """一件东西的一个部位能不能做到某件事，例如一条下缘能不能单独收放。

    id 认的是部位本身：同一个部位在几处被引用只算一个。holds 没有依据就写 unknown 或不写，不当成能，也不当成不能。
    """

    id: str
    can: str
    holds: Literal["yes", "no", "unknown"] = "unknown"
    basis: str | None = None


@dataclass(frozen=True)
class Thing:
    """本案的一件东西。core 是核心商品，states 是它已经定下的专业状态。choice 是可以选用的，放进 slots 里的变量，不等于要用。

    reference 只供参考，不进计算，也不是必选。parts 没有写是没有提供部位资料，写成空的是确认没有这样的部位。
    facts 是只属于这一件的事实，编号照专业声明的输入写。同一条写了两个不同的值就是有冲突。
    """

    id: str
    text: str
    role: Literal["core", "choice", "reference"]
    slots: tuple[str, ...] = ()
    states: tuple[Chosen, ...] = ()
    parts: tuple[Part, ...] | None = None
    source: str | None = None
    facts: tuple[Fact, ...] = added(())


@dataclass(frozen=True)
class Ask:
    """委托方自己写成字段的一条要求。quote 是委托里的原话。

    must 必须，forbid 不许，prefer 是偏好、可以不照，reference 只作参考，open 留给创作者定，
    differ 说的是几份之间怎样才算不同（minor）或哪几项要一起变（between）。
    states 是说到的专业状态。must 写了同一个变量的几个状态，就是只能从中取。need 是人真要做的那件事，照专业声明里的编号写。
    """

    id: str
    quote: str
    text: str
    force: Force
    states: tuple[Chosen, ...] = ()
    need: str | None = None
    required: tuple[RequiredTask, ...] = ()
    wanted: tuple[Want, ...] = ()
    between: tuple[str, ...] = ()
    minor: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Commission:
    """用户委托。机会等数值留空时由应用入口按架构第 4.1 节补默认值。

    反馈改派须写明 wanted。wait_s 是留作改派的机会从首次派发起最多等多少秒，到时没有结论就按原计划派发。
    opportunity_limit 是机会上限：没有写明 opportunities 时，按可行的状态试排，不超过它。
    separate 是各项能不能分开交：必保的一项受损时，可以分开交的先做其余各项，须一起成立或没有写的整份先停。
    distinct 是至少要几个合格且实质不同的方案，由应用入口在成果判过之后核。只写它不会因此多派，与 goal 同写时按两个数里大的安排。
    goal 是要交付几套和这个数怎么算。没有写明 opportunities 时，安排几次由它推算。只写它，一套就是一份合格的方案，不要求彼此实质不同；要求不同的另写 distinct。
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
    opportunity_limit: int | None = added(None)
    separate: bool | None = added(None)
    prepared: Prepared | None = added(None)
    distinct: int | None = added(None)
    goal: Goal | None = added(None)
    # 要求和东西已经写成字段的。asks 写了（空的也算）就是要求都在这里，不再从文字里抽取。
    asks: tuple[Ask, ...] | None = added(None)
    things: tuple[Thing, ...] = added(())

    @property
    def suits(self) -> int | None:
        """合格的至少要几套，按各份方案的身份数，不管彼此是不是实质不同。最多几套不是至少要做到的数。"""
        return self.goal.count if self.goal and self.goal.rule != "most" else None

    @property
    def whole(self) -> bool:
        """没有另约每个方向最多几个时，清单全部列出：开放的单品搭配，由 prepare 核过写明。没有经过 prepare 的，写明恰好一件核心商品就按这条。"""
        return self.prepared.browse == "all" if self.prepared else sum(item.role == "core" for item in self.things) == 1

    @property
    def ideas(self) -> Ideas | None:
        """约定要几种实质不同的，没有约定为空。判断、提示、接续和派发都读它，不各自拿套数再推一遍。

        写明了几种的照写明的。没有写明，而说套数的那一句同时说了要彼此不同的，照那一句的数和说法（大约、恰好）。别的句子说怎样算不同的，不算。
        """
        goal = self.goal if self.goal and self.goal.rule != "most" else None
        if self.distinct:
            return Ideas(self.distinct, goal.rule if goal and goal.count == self.distinct else "least")
        said = self.asks if self.asks is not None else self.prepared.requirements if self.prepared else ()
        return Ideas(goal.count, goal.rule, True) if goal and together(goal, said) else None


def together(goal: Goal, said) -> bool:
    """这几条要求里，有没有一条就是说套数的那一句，说的又是彼此不同。不看字眼：从原话读出的看它有没有数目，写成字段的看引的是不是同一句。

    只说怎样才算不同（minor）、哪几样要一起变（between）的，夹在同一句里也不算。
    """
    return any(item.force == "differ" and not item.between and not item.minor and bool(
        item.distinct if isinstance(item, Requirement) else goal.quote and (item.quote in goal.quote or goal.quote in item.quote)) for item in said)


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
    """CIE 搜索行。五元组为 relation、operator、parameters、scope、constraints。

    states 是这一行取的专业变量状态，start 是这项关系原来的样子，都由矩阵给出，任务据此写明从什么变成什么。
    """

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
    states: tuple[Chosen, ...] = added(())
    start: str | None = added(None)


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
    做过哪些任务不写在这里，每次规划时从执行记录取。tried 是 1.3.0 以前留下的副本，只为读得出旧规范，不写也不用，规划时有它又没有另给 explored 就拒绝。past 是带来的旧任务当时带着的锁定要求，只用来读懂它们，不表示现在还有效。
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
    # 机会是试排定下的，写明怎样算出来。
    estimate: str | None = added(None)
    separate: bool | None = added(None)
    goal: Goal | None = added(None)
    # 委托写明只在这几项关系上不同不算不同。
    minor: tuple[str, ...] = added(())
    # 委托写明的东西：身份、已经定下的状态和只属于它的事实。各角色都从这里取，以前冻结的没有。
    things: tuple[Thing, ...] = added(())
    # 清单缺省全部列出。新委托冻结时定一次，以前冻结的没有写，照原来每个方向 3 个。
    browse: Literal["all"] | None = added(None)
    # 可选的要比交付的多时，一共要做到几份。
    pool: int | None = added(None)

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
class Basis:
    """所依据的专业资料条目，text 是原文。"""

    id: str
    text: str


@dataclass(frozen=True)
class State:
    """专业变量的一个可选状态。same_as 声明与同一变量的另一状态等义，不增加机会。

    basis 是只属于这个状态的专业原文，取了它才随任务送到。整个变量共用的依据写在变量上。
    """

    id: str
    text: str
    same_as: str | None = None
    basis: tuple[Basis, ...] = added(())


@dataclass(frozen=True)
class Dimension:
    """same_as 声明与另一维度等义。等义子列不增加关系或机会。

    states 写了才是可以变化的专业变量。basis 是它依据的专业原文，found 写明它是本次新发现的、为什么。
    两样都随用到它的任务送达，label 也因此会发给创作方。
    """

    id: str
    type: str
    label: str | None = None
    same_as: str | None = None
    states: tuple[State, ...] = added(())
    basis: tuple[Basis, ...] = added(())
    found: str | None = added(None)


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
class Conflict:
    """不能同时成立的几个状态。"""

    states: tuple[Chosen, ...]
    reason: str


@dataclass(frozen=True)
class Condition:
    """取了 state，needs 就必须在同一任务里也取了，或者本次已经定下。"""

    state: Chosen
    needs: Chosen
    reason: str


@dataclass(frozen=True)
class Unless:
    """一项临时限定什么时候放开。item 是专业声明里管这种判断的那一条，lifts 写明它成立还是不成立时放开，facts 是判断所据的事实。缺证据的不放开。"""

    item: str
    lifts: Literal["holds", "fails"]
    facts: tuple[Fact, ...]


@dataclass(frozen=True)
class Adjustment:
    """只在本次委托有效的临时调整：增加、停用、改适用范围，或等专业方确认。正式资料不改。

    hold 是资格照留、先不拿来构造，撤掉这一条就恢复。needs 是限定时另外还要成立的输入，编号照专业声明写，都是真假值。原来的条件照旧。
    unless 写了的，是一项可以再判的临时限定：那条规则判出来合乎 lifts，这一项限定就放开，别的限定和用户的要求不动。
    """

    change: Literal["add", "stop", "limit", "hold"]
    item: str
    by: str
    basis: str
    text: str | None = None
    needs: tuple[str, ...] = added(())
    unless: Unless | None = added(None)


@dataclass(frozen=True)
class Material:
    """矩阵所依据的专业资料：哪一份、哪一版、原文的校验值，和本次的临时调整。"""

    name: str
    version: str
    ref: str
    adjustments: tuple[Adjustment, ...] = ()


Purpose = Literal["alone", "together", "free", "limit", "observe", "inspire"]


@dataclass(frozen=True)
class Standing:
    """一个专业条目在本案的身份。三件事分开写：资料怎么说，这一案能不能用，这一案拿来做什么。

    资料怎么说：kind、permits（许可）、default（缺省处置）、same_as，照抄声明，换委托不变。没有专业声明的 kind 为空。
    能不能用：state 为 open 开放、fixed 固定、limited 只在许可部分、inapplicable 不适用、unknown 未知。basis 是所据的规则、事实、调整和要求，
    写作 law:、fact:、adjust:、ask: 加编号，靠的那一条自己坏了的写 gap:。needs 是还要满足的条件，lacks 是还缺什么，why 是为什么不是开放。
    做什么：purposes 可以兼几样，alone 独立探索、together 联合探索、free 格内自主、limit 筛选约束、observe 观察、inspire 取材。
    must 是哪几条要求要它必试，assigned 是哪条要求指定了它取什么。两样都不决定能不能用，撤掉之后资格照旧。
    其余五栏是关联，照资料分开写：joint 要一起动，paths 手段，hold 要保持，alternatives 可替代，related 只供参阅。没有写就是资料没有写，不当成禁止。
    """

    id: str
    state: Literal["open", "fixed", "limited", "inapplicable", "unknown"]
    kind: str | None = added(None)
    permits: tuple[str, ...] = added(())
    default: str | None = added(None)
    same_as: str | None = added(None)
    purposes: tuple[Purpose, ...] = added(())
    must: tuple[str, ...] = added(())
    assigned: dict[str, str] | None = added(None)
    basis: tuple[str, ...] = added(())
    needs: str | None = added(None)
    lacks: str | None = added(None)
    why: str | None = added(None)
    joint: tuple[str, ...] = added(())
    paths: tuple[str, ...] = added(())
    hold: tuple[str, ...] = added(())
    alternatives: tuple[str, ...] = added(())
    related: tuple[str, ...] = added(())


@dataclass(frozen=True)
class SharedDefault:
    """多个方向共用的默认前提及其来源。priority 是解除它的业务优先级，数字越小越优先。

    states 是仍在保留这条前提的状态，解除它的任务不能取。没有写是不知道，写成空的是确认没有。
    """

    id: str
    text: str
    source: Literal["commission", "fact", "professional", "template", "model", "unknown"]
    directions: tuple[str, ...]
    priority: int = 1
    states: tuple[Chosen, ...] | None = added(None)


@dataclass(frozen=True)
class OperatorUse:
    """某方向允许的一种操作。text 是专业方提供的中性任务文本。

    fills 是专业方认为它适合尝试的作用，反馈改派只从写了 fills 的操作里找替代。
    observe 只用于开放发现，写明在哪里观察差别。
    parameters 是方法参数，只说用什么角度去找办法。varies 是这次变化的专业变量，start 是这项关系原来的样子。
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
    varies: tuple[str, ...] = added(())
    start: str | None = added(None)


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
class Display:
    """这位专家的图必须遵守的展示规范，逐张核。text 是规范原文，每句一条，原样送达。

    look 是请只看图的一方写下哪些画面事实。full 是每份方案都必须有的视图。
    """

    text: tuple[str, ...]
    look: str
    full: str


@dataclass(frozen=True)
class Matrix:
    """discovery 是专业方为开放发现声明的操作，不属于任何搜索方向。settled 是本次已经定下、不再变化的状态。
    expert 是这份矩阵归哪位专家，display 是那位专家的展示规范，没有就为空。
    standings 逐条写明每个专业条目在本案的身份，新做的一定写。为空是以前的版本做的，没有记录，不替它补。
    """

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
    conflicts: tuple[Conflict, ...] = added(())
    conditions: tuple[Condition, ...] = added(())
    settled: tuple[Chosen, ...] = added(())
    material: Material | None = added(None)
    expert: str | None = added(None)
    display: Display | None = added(None)
    standings: tuple[Standing, ...] | None = added(None)


@dataclass(frozen=True)
class Question:
    """需要有资格的人回答的一个判断。ID 由问题和材料算出。

    response 只重核响应，用在以前观察时没有给出任务要求的方案上，回答写成不带作用的 Observation。
    habit 请没有看过矩阵的一方归纳一批成果的共同点，origin 请主责核其中一处从哪来，clash 请主责核哪几份不能同时采用，
    echo 请主责核别的几份有没有也做到同一处新关系。
    """

    id: str
    kind: Literal["shared_limit", "viewing", "observation", "response", "appraisal", "interchange", "ranking", "merge", "finding", "reassign", "habit", "origin", "clash", "echo"]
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
class Isolated:
    """矩阵里这次用不了、已经隔离的一处，和原因。其余照常。"""

    part: str
    reason: str


@dataclass(frozen=True)
class Untried:
    """这次没有轮到的状态，和被什么挡住。

    kind：infeasible 不可行，unsampled 备选里没有抽到，chances 进了备选但机会或份数不够，resources 资源不够。
    """

    dimension: str
    state: str
    kind: Literal["infeasible", "unsampled", "chances", "resources"]
    reason: str


@dataclass(frozen=True)
class Amounts:
    """探索空间有多大，这次安排了多少。counted 为假时组合太多，没有逐一核，combinations 是上界。

    pairs 是做得成的两两搭配数，paired 是这次轮到的。unpaired 列出没轮到的，太多时只列前面一些。
    """

    variables: int
    states: int
    combinations: int
    counted: bool
    opportunities: int
    arranged: int
    untried: tuple[Untried, ...] = ()
    pairs: int = 0
    paired: int = 0
    unpaired: tuple[str, ...] = ()


@dataclass(frozen=True)
class Stop:
    """整程计划做到第 end 行停下，累计做到多少：轮到的状态和参数取值、两两搭配、关键联合各几种。

    fresh 是这一批新见的关键联合。uneven 是同一个轴上用得最多和最少的取值差几次，apart 是各项操作之间差几行。
    """

    end: int
    values: int
    pairs: int
    joints: int
    fresh: int
    uneven: int
    apart: int


@dataclass(frozen=True)
class Course:
    """机会多于一批时的整程计划。batch 是一批几行，做完一批可以停下来。stops 是每个可以停下的位置。

    joints 是有依据的关键联合，写作“操作：变量、变量”。possible 是可行的不同命题一共几个，没有逐一核过的为空。
    order 写明先后次序怎样来的、和什么比过。它只在比过的几种排法里不差，没有证明是全部排法里最好的。
    """

    batch: int
    stops: tuple[Stop, ...]
    joints: tuple[str, ...]
    possible: int | None
    order: str


@dataclass(frozen=True)
class TaskPlan:
    """held 是留作反馈改派的机会，写作“批次/机会”。wanted 已换成规范关系。carried 是接续时带来的位置。

    locks 是封存时有效的锁定，新任务都带着它们。promised 是获准补的缺项各要做到几个合格的，按封存时已有的加上要补的算。
    unplanned 是答应了、还没有排进计划的。接续封存计划之前，执行 resume 会把它们排进去。
    首次规划里的，是因资料受损做不了、委托又准许其余先做的必保任务，写明原因，再执行 resume 也补不回来。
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
    isolated: tuple[Isolated, ...] = added(())
    amounts: Amounts | None = added(None)
    course: Course | None = added(None)


@dataclass(frozen=True)
class PlanResult:
    """used 列出实际依据了哪些问题的判断。"""

    status: Literal["OK", "GAP", "NEEDS", "INVALID_INPUT", "UNSUPPORTED"]
    plan: TaskPlan | None = None
    needs: tuple[Question, ...] = ()
    used: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
