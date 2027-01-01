"""授权、运行、执行任务与执行端回执。"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Literal, Protocol

from contracts.codec import Verbatim, added


@dataclass(frozen=True)
class Grant:
    """用户给出的授权与限额。limits 中没有列出的资源不能用。图片张数没有写的，对外照实说没有写明，不说成 0，也不当成不限：先向用户问清，问清之前不派发。

    calls 是发送次数，未受理和重试也各算一次。次数、并发和时长为硬限，token 等只在回执中计量。
    """

    schema: Literal["grant/1"]
    id: str
    operator: str
    project: str
    uses: tuple[str, ...]
    limits: dict[str, int]
    concurrency: int
    request_timeout_s: int
    reconcile_s: int
    valid_s: int


@dataclass(frozen=True)
class Segment:
    """待发全文的一段，注明来源，供隔离核对。"""

    source: str
    text: str


@dataclass(frozen=True)
class ImageInput:
    """随任务送达的一张图。来源与版本须先在本项目登记，ref 是文件校验值。列表中的次序就是送达次序。"""

    source: str
    version: str
    role: Literal["product", "reference"]
    media_type: str
    ref: str


@dataclass(frozen=True)
class ReturnContract:
    """约定返回几项、每项必须有哪些字段、每项带不带图。images 只能是 0 或 1，多个视图分成多项或多个请求。"""

    items: int
    fields: tuple[str, ...]
    images: int = added(0)


@dataclass(frozen=True)
class SearchSource:
    """搜索行执行所关联的计划、批次、机会和 TaskSpec 版本。"""

    plan_ref: str
    batch: str
    opportunity: str
    task_ref: str


@dataclass(frozen=True)
class ExecutionTask:
    schema: Literal["execution-task/1"]
    run_id: str
    project: str
    operator: str
    grant_id: str
    use: str
    executor: str
    task_id: str
    version: str
    slot: str
    segments: tuple[Segment, ...]
    visible: tuple[str, ...]
    must_carry: tuple[str, ...]
    returns: ReturnContract
    cost: dict[str, int] = field(default_factory=dict)
    source: SearchSource | None = None
    images: tuple[ImageInput, ...] = added(())


@dataclass(frozen=True)
class Reexecution:
    """再执行必须写明前序请求。fill_gap 保留前序的完整项，其余以新结果为准。

    changed 只用在前序从未被收下、而要发的内容按现在的决定已经变了的时候，不算重发。
    """

    predecessor: str
    reason: Literal["fill_gap", "packaging_error", "user_request", "changed"]


@dataclass(frozen=True)
class Decision:
    """结果不明到截止、或再执行次数用尽后，由用户作出的决定。"""

    choice: Literal["abandon", "reexecute"]
    by: str
    basis: str


@dataclass(frozen=True)
class OutboundImage:
    """交给执行端的一张图。path 是本机上已核过校验值的只读原件。"""

    ref: str
    media_type: str
    path: str


@dataclass(frozen=True)
class Outbound:
    request_id: str
    text: str
    returns: ReturnContract
    images: tuple[OutboundImage, ...] = ()


@dataclass(frozen=True)
class ReturnedImage:
    """执行端留在本机的一张返回图。item 是它所属的那一项在原返中的序号，说不清属于哪项的留空。"""

    path: str
    item: int | None = None


@dataclass(frozen=True)
class Receipt:
    """执行端回执。usage 是实际消耗，缺失时按预留上界结算。metered 只计量。

    not_accepted 表示确认没有受理，可沿用原身份重试。cancelled 表示已被取消、不计费，该请求号不会再被受理。
    stopped 表示核实执行已经停止、不会再有新动作，但没有结果，是否计费也不清楚：让出并发，费用按预留上界计。
    limited 只与 not_accepted 同用：执行端明确是暂时限流或过载，过一阵可以再发。由执行端照它收到的状态写，不从 reason 的文字里猜。
    """

    outcome: Literal["completed", "failed", "not_accepted", "cancelled", "stopped"]
    raw: Verbatim | None = None
    usage: dict[str, int] | None = None
    metered: dict[str, int] | None = None
    received_digest: Verbatim | None = None
    reason: Verbatim | None = None
    # 已返回的图，和执行端实际收到的图的校验值（按收到的次序，不能核实的留空）。
    images: tuple[ReturnedImage, ...] = added(())
    received_images: tuple[str, ...] | None = added(None)
    # 执行端实际报告的程序版本、模型等。没有报告就为空，不用请求里的设置代替。
    host: dict[str, str] | None = added(None)
    limited: bool = added(False)


@dataclass(frozen=True)
class ImageLimits:
    """执行端收图和出图的上限。inputs 为一次最多几张，要出图时改按 references。edge 为长边像素。"""

    inputs: int
    references: int
    edge: int
    pixels: int


@dataclass(frozen=True)
class Capabilities:
    """每个执行端接入时登记的三件事，以及能否收图和出图。"""

    idempotent: bool
    lookup: bool
    cancel: bool
    images: ImageLimits | None = added(None)


class Executor(Protocol):
    """name 是执行端的固定身份，不同的执行端不得同名。请求只会找任务指定的那一个。

    可另有 settings，写明请求时采用的设置，例如指定的模型，随版本快照保存。
    """

    name: str
    capabilities: Capabilities

    def send(self, request: Outbound, timeout_s: float, accepting: Callable[[], AbstractContextManager]) -> Receipt:
        """发送一次，应在 timeout_s 内结束。抛出异常按结果不明处理。

        收下请求这一步必须放在 with accepting() 之内，进入的时刻即受理时刻。授权已失效或已等到时，进入时会抛出异常，请求不得收下。
        进入之前须先留下自己的记录，写明还没有收下。中断在两步之间时，lookup 据此才能证明没有受理。
        """

    def lookup(self, request_id: str) -> Receipt | None:
        """按请求号查结果，不久等。只有能确认未受理才返回 not_accepted，能证明执行已经停止才返回 stopped。

        查无记录既不等于未受理，也不等于已停止，返回 None。
        """

    def cancel(self, request_id: str) -> Receipt | None:
        """请求停止，不久等。确认已停止、且该请求即使随后才到达也不会被受理时返回回执：不计费的为 cancelled，

        费用不清楚的为 stopped。不能确认、或没有该请求的记录时返回 None。
        """
