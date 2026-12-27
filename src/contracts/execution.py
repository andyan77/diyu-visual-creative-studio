"""授权、运行、执行任务与执行端回执。"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Literal, Protocol

from contracts.codec import Verbatim


@dataclass(frozen=True)
class Grant:
    """用户给出的授权与限额。limits 中没有列出的资源视为 0。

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
class ReturnContract:
    """约定返回几项、每项必须有哪些字段。"""

    items: int
    fields: tuple[str, ...]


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


@dataclass(frozen=True)
class Reexecution:
    """再执行必须写明前序请求。fill_gap 保留前序的完整项，另两种以新结果为准。"""

    predecessor: str
    reason: Literal["fill_gap", "packaging_error", "user_request"]


@dataclass(frozen=True)
class Decision:
    """结果不明到截止、或再执行次数用尽后，由用户作出的决定。"""

    choice: Literal["abandon", "reexecute"]
    by: str
    basis: str


@dataclass(frozen=True)
class Outbound:
    request_id: str
    text: str
    returns: ReturnContract


@dataclass(frozen=True)
class Receipt:
    """执行端回执。usage 是实际消耗，缺失时按预留上界结算。metered 只计量。

    not_accepted 表示确认没有受理，可沿用原身份重试。cancelled 表示已被取消、不计费，该请求号不会再被受理。
    stopped 表示核实执行已经停止、不会再有新动作，但没有结果，是否计费也不清楚：让出并发，费用按预留上界计。
    """

    outcome: Literal["completed", "failed", "not_accepted", "cancelled", "stopped"]
    raw: Verbatim | None = None
    usage: dict[str, int] | None = None
    metered: dict[str, int] | None = None
    received_digest: Verbatim | None = None
    reason: Verbatim | None = None


@dataclass(frozen=True)
class Capabilities:
    """每个执行端接入时登记的三件事。"""

    idempotent: bool
    lookup: bool
    cancel: bool


class Executor(Protocol):
    """name 是执行端的固定身份，不同的执行端不得同名。请求只会找任务指定的那一个。"""

    name: str
    capabilities: Capabilities

    def send(self, request: Outbound, timeout_s: float, accepting: Callable[[], AbstractContextManager]) -> Receipt:
        """发送一次，应在 timeout_s 内结束。抛出异常按结果不明处理。

        收下请求这一步必须放在 with accepting() 之内，进入的时刻即受理时刻。授权已失效或已等到时，进入时会抛出异常，请求不得收下。
        """

    def lookup(self, request_id: str) -> Receipt | None:
        """按请求号查结果，不久等。只有能确认未受理才返回 not_accepted，能证明执行已经停止才返回 stopped。

        查无记录既不等于未受理，也不等于已停止，返回 None。
        """

    def cancel(self, request_id: str) -> Receipt | None:
        """请求停止，不久等。确认已停止、且该请求即使随后才到达也不会被受理时返回回执：不计费的为 cancelled，

        费用不清楚的为 stopped。不能确认、或没有该请求的记录时返回 None。
        """
