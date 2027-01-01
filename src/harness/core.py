"""Harness 的四个入口：submit、query、resume、revoke，以及登记运行和来源记录。

每次外部调用都走同一条路：核输入与授权 → 同一事务内查重、核余额、预留、登记意图
→ 发送前再核一次授权 → 发送 → 原返先存成文件，再登记回执并结算。

一笔请求有五个互不替代的事实，分别记录：
state    调用方看到的进展。
attempts 已发送几次，即占用的 calls，发出后不退回。
running  执行是否尚未核实结束。为真就占并发，与等待是否结束、用户如何决定都无关。
stopping 是否要求停止过，撤权即算，不论执行端能否取消。为真则这个身份不再重试，无论停止结论和回执谁先到。
hold     计入授权的资源占用，收到回执后按实更正。

同一运行同一时刻只由一个会话推进（submit、resume），发出的执行没有结束就不交出推进权。
query 和 revoke 不受此限。会话指一个 Harness 对象。

受理与撤权的先后由数据库的写事务排定：核权、执行端收下、记下受理时刻在同一个写事务里完成，撤权登记也是写事务。
所以先登记撤权或已到时的一律收不下，先收下的按在途处理，受理时刻取收下之后的实际时间。

一个机会现在是哪项任务，只从 current_plan 取：封存的计划，加上 assign 登记的替换。封存的计划不改。
登记替换和真正发出都由写事务排定，前者核“执行端还没有可能收下过任何一笔”，后者核“任务就是现行的那项”，所以原任务和替代任务最多被收下一个。
能证明从未收下的（_taken）不算派发：换了任务就以它为前序接着发，每笔只能被接续一次。说不清的按收下过算，不换。

执行端限流而没有受理的，把可以再发的时刻一起记在 not_accepted 事件里。没到时刻，resume 和 submit 都不发，也不占次数，换会话、重启都一样（_cooling）。
这里不自己睡着等，也没有后台程序，到时候再恢复一次就发。

存着的请求不是发送的许可。发不发有条件的，每次都由提出的一方当场决定，resume 对它们只对账，指明请求号也一样（_conditional）：
准许调整、还没有确实收下过的机会，看图判断和对照图（EXTRA），方案已经换掉的预览图。
提出的一方决定要发，就用 submit 带上 still：把同一个决定再算一次，不成立就抛出 Refused。它在登记和执行端收下的写事务里各执行一次，
后一次才算数，前一次只为少白花一次发送。保存用户的同意时也这样核。这里只管在那一刻调用它，不过问为什么要做。
leave 写明发出之后至少还要给别的任务留多少，在登记的事务里核。

同一张预览图跨运行只出一次。图位由项目、方案版本和视图认定，委托和授权不算在内。它的请求按前序连成一条，每笔仍归发出它的运行和授权。
同一版方案指同一次原返带出来的（_root）。互不相干的两次运行碰巧写出同样的文字，不是同一版，图也不通用。
能不能另发一笔只由 _claim 在登记的写事务里决定：没有请求就首发，有图或还没核实停止就取回已有的，已停止又没有图的才可接着补一次。
对账别的运行的请求只查询，不替它重发或取消（_settle_others）。

每次登记、发送和存下来源记录，都在事件里留下当时的版本快照引用（runtime）。旧事件没有就是未知，不用现在的版本补。

交给执行端之前先单独提交一条 delivering。发送方中断后没有这一条，就证明执行端从未有机会收下，不必问执行端。
有这一条而执行端说不清的，一律按可能受理过处理。还没开始送达就已停止的，和执行端想收下时被授权或时限拦住的，当场留一条 untaken，也证明从未收下。
"""

from __future__ import annotations

import functools
import random
import threading
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from contracts.codec import ContractError, canonical, digest, dump, parse
from contracts.execution import (
    Decision, ExecutionTask, Executor, Grant, Outbound, OutboundImage, Receipt, Reexecution, ReturnContract,
)
from contracts.review import Continuation, Preview, Revision
from contracts.search import TaskPlan, TaskSpec
from contracts.versions import loaded
from harness.cea import content, declined, form, revised
from harness.images import inspect
from harness.packing import assemble
from harness.returns import place, split
from harness.store import Busy, Store, event, loads

# 本版支持的用途。正式制作和发布一律返回 UNSUPPORTED。
USES = {"ideation", "text_task", "image_task", "preview", "review", "probe"}
# 搜索运行里不对应计划行的用途，任务 ID 须是本次运行已登记的哪种记录，每次出几张图：预览图对候选，看图判断对问题，对照图对一次对照。
SUBJECTS = {"preview": ("candidate", 1), "review": ("question", 0), "probe": ("probe", 1)}
# 本系统出的预览图登记为可引用图片时，来源都以此开头。
DRAWN = "preview:"
# 看图判断和对照图不在计划里，也不是每次都还需要。
EXTRA = ("review", "probe")
UNTAKEN = "执行端从未收下，不算派发。发不发、发哪一项，由提出的一方按现在的依据决定，指明这一笔也不会自行重发"
IN_FLIGHT = ("reserved", "sent", "unknown")
# 停位或放弃之后才到的结果只用于对账。
CLOSED = ("unresolved", "abandoned")
# 同一位置首发之后，技术重试与再执行合计最多 2 次，再多由用户决定。
MOST_SENDS = 3
# 确认没有受理、原因是执行端暂时限流的：先等一阵再发，每次翻倍，另加随机错开。次数仍受上面那条限制。
WAIT_S, MOST_WAIT_S = 5, 60
UNSET = "授权里没有写明可用几张，先向用户问清，再写进授权或增额"


class Refused(Exception):
    """按契约拒绝。拒绝不产生新的派发。"""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


class Moved(Refused):
    """准备接续期间父运行的记录变了，什么都没有登记，可以重新准备。"""


def kept(images) -> int:
    """真正存下的有几张。只记了错误、没有存下的不算。"""
    return sum("ref" in item for item in images)


def entry(method):
    """对外入口统一返回带 status 的结果，不向调用方抛业务拒绝。"""

    @functools.wraps(method)
    def call(*args, **kwargs):
        try:
            return {"status": "OK", **method(*args, **kwargs)}
        except Refused as refusal:
            return {"status": refusal.status, "reason": refusal.reason}
        except ContractError as error:
            return {"status": "INVALID_INPUT", "reason": str(error)}
        except Busy as error:
            return {"status": "CONFLICT", "reason": str(error)}

    return call


class Harness:
    """绑定一个操作者和一个项目。其他项目或操作者的运行一律查不到。"""

    def __init__(self, home, operator: str, project: str, executor: Executor, clock=time.time):
        self.operator, self.project, self.executor, self.clock = operator, project, executor, clock
        self.store = Store(home)
        self.describe({}, {})
        # 本会话内：同一请求的处理依次进行；执行端尚未返回的请求。
        self._turns: dict[str, threading.Lock] = {}
        self._sending: set[str] = set()
        self._plan_read: tuple = (None, None)

    def describe(self, packages: dict, strategy: dict) -> None:
        """写明现在用的是哪一版。packages 和 strategy 是调用方自己的包和策略，与执行保障、执行端的一起存成版本快照。"""
        self.runtime = {
            "schema": "runtime/1", "packages": {**{name: loaded(name) for name in ("contracts", "harness")}, **packages}, "strategy": strategy,
            "executor": {
                "name": self.executor.name, "capabilities": dump(self.executor.capabilities), "settings": getattr(self.executor, "settings", {})}}
        self._stamp = functools.cache(lambda: self.store.keep(canonical(self.runtime)))

    @contextmanager
    def lead(self, run_id: str, wait_s: float | None = None, alone: bool = False):
        """取得一个运行的推进权，会话内可重入，alone 表示不重入。别处正在推进时最多等一个单次时长。"""
        with self._leading(run_id, wait_s, alone) as leading:
            if not leading:
                raise Refused("CONFLICT", f"运行 {run_id} 正由另一会话推进，请等它结束后再试")
            yield

    @contextmanager
    def _leading(self, run_id: str, wait_s: float | None = None, alone: bool = False):
        if wait_s is None:
            wait_s = loads(self._run(run_id)["grant_body"])["request_timeout_s"]
        lease = self.store.lease(run_id)
        leading = lease.acquire(wait_s, alone)
        try:
            yield leading
        finally:
            if leading:
                lease.release()

    def _turn(self, request_id: str) -> threading.Lock:
        return self._turns.setdefault(request_id, threading.Lock())

    # ---- 登记运行与来源 ----

    def open_run(self, run_id: str, kind: str, grant, inputs: dict | None = None, copies=(), mark: int | None = None) -> None:
        """登记运行、授权和全部输入，要么都登记要么都不登记。

        限额按授权 ID 累计，换运行 ID 不会得到新的额度。图片张数按项目累计，换授权也不会。
        inputs 里有 continuation 就是接续：copies 是从父运行原样带来的记录（种类，标识），只登记引用，父运行的记录不动。
        mark 是准备这些输入之前取的 mark(父运行)。准备期间父运行又存下或更正了记录，就抛出 Moved，须重新准备。
        """
        grant, run_id = parse(Grant, grant), parse(str, run_id, "运行 ID")
        if (grant.operator, grant.project) != (self.operator, self.project):
            raise Refused("DENIED", "授权不属于当前操作者和项目")
        if kind not in ("search", "standalone"):
            raise Refused("UNSUPPORTED", f"不支持的运行类型 {kind}")
        if "calls" not in grant.limits:
            raise Refused("INVALID_INPUT", "授权没有写明执行次数上限 calls")
        if not (grant.concurrency and grant.request_timeout_s and grant.valid_s):
            raise Refused("INVALID_INPUT", "授权的并发、单次时长和有效期都至少为 1")
        body, inputs = canonical(grant), dict(inputs or {})
        carry = parse(Continuation, inputs["continuation"], "接续范围") if "continuation" in inputs else None
        if carry:
            inputs["continuation"] = carry
        refs, stamp = {key: self.store.keep(canonical(content)) for key, content in inputs.items()}, self._stamp()
        with self.store.write() as db:
            old = db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if old:
                saved = db.execute("SELECT key, ref FROM records WHERE run_id = ? AND kind = 'input'", (run_id,))
                if (old["project"], old["operator"], old["kind"], old["grant_body"], dict(map(tuple, saved))) != (
                    self.project, self.operator, kind, body, refs
                ):
                    raise Refused("CONFLICT", f"运行 {run_id} 已按不同的项目、授权或输入登记，新的输入请另开运行")
                return
            same = db.execute(
                "SELECT grant_body FROM runs WHERE project = ? AND grant_id = ?", (self.project, grant.id)
            ).fetchone()
            if same and same["grant_body"] != body:
                raise Refused("CONFLICT", f"授权 {grant.id} 已登记过不同内容，新的授权请换 ID")
            now = self.clock()
            db.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?)",
                (run_id, self.project, self.operator, kind, grant.id, body, now),
            )
            db.executemany("INSERT INTO records VALUES (?, 'input', ?, ?)", [(run_id, *item) for item in refs.items()])
            event(db, run_id, None, "run_opened", {"kind": kind, "grant": grant.id, "inputs": refs, "runtime": stamp}, now)
            if carry:
                if mark is not None and self._mark(db, carry.parent) != mark:
                    raise Moved("CONFLICT", f"准备接续时，父运行 {carry.parent} 的记录变了")
                self._carry(db, run_id, carry, copies)

    def mark(self, run_id: str) -> int:
        """这次运行最近一次存下或更正记录的序号。两次相同，其间的记录就没有变过。"""
        self._run(run_id)
        with self.store.read() as db:
            return self._mark(db, run_id)

    @staticmethod
    def _mark(db, run_id: str) -> int:
        return db.execute("SELECT MAX(seq) FROM events WHERE run_id = ? AND kind IN ('recorded', 'revised')", (run_id,)).fetchone()[0] or 0

    def _carry(self, db, run_id: str, carry: Continuation, copies) -> None:
        self._run(carry.parent)
        sources = {}
        for row in self._events(db, carry.parent):
            if row["kind"] in ("recorded", "revised", "carried"):
                body = loads(row["body"])
                sources[body["kind"], body["key"]] = row["seq"]
        for kind, key in copies:
            row = db.execute("SELECT ref FROM records WHERE run_id = ? AND kind = ? AND key = ?", (carry.parent, kind, key)).fetchone()
            if not row:
                raise Refused("NOT_FOUND", f"父运行 {carry.parent} 没有记录 {kind}/{key}")
            db.execute("INSERT INTO records VALUES (?, ?, ?, ?)", (run_id, kind, key, row["ref"]))
            event(db, run_id, None, "carried", {"kind": kind, "key": key, "ref": row["ref"], "run": carry.parent, "source": sources.get((kind, key))}, self.clock())
        known = {row["key"] for row in db.execute("SELECT key FROM records WHERE run_id = ? AND kind = 'candidate'", (run_id,))}
        if missing := {item.candidate for item in carry.candidates} - known:
            raise Refused("INVALID_INPUT", f"接续的方案没有带来原件：{'、'.join(sorted(missing))}")

    def take_over(self, run_id: str) -> None:
        """接续运行封存计划时，从父运行接过获准续做的机会：核它从未被收下，并停掉父运行的那个位置，所以两边最多做一次。
        接的是原计划的任务，还登记着的替换一并撤回。
        这不是撤权，父运行里写明已由哪次运行接续（continued）。接的一方没有资格做的，两边都不变。

        应在保存计划的写事务里调用。不成立就抛出 Refused，计划也不保存。
        """
        with self.store.write() as db:
            found = db.execute("SELECT ref FROM records WHERE run_id = ? AND kind = 'input' AND key = 'continuation'", (run_id,)).fetchone()
            carry = parse(Continuation, loads(self.store.fetch(found["ref"])))
            run, parent = self._run(run_id), self._run(carry.parent)
            for row in db.execute("SELECT key, ref FROM records WHERE run_id = ? AND kind = 'assignment'", (carry.parent,)).fetchall():
                if row["key"] in carry.resumed and loads(self.store.fetch(row["ref"]))["task"]:
                    self._note(db, carry.parent, "assignment", row["key"], self.store.keep(canonical({"task": None, "basis": None})), revise=True)
            plan = carry.resumed and self._current(db, carry.parent)[0]
            if carry.resumed:
                self._able(db, run, [next(task for task in plan.tasks if task.id == row.task_id) for row in plan.rows if f"{row.batch}/{row.opportunity}" in carry.resumed])
            for place in carry.resumed:
                if any(part is not False for part in self._parts(db, carry.parent, place)):
                    raise Refused("CONFLICT", f"运行 {carry.parent} 的机会 {place} 已经派发，或说不清执行端是否收下，不能另行续做")
                row = next(row for row in plan.rows if f"{row.batch}/{row.opportunity}" == place)
                for number in range(1, next(task.outputs for task in plan.tasks if task.id == row.task_id) + 1):
                    if not self._withdraw(db, parent, f"{place}/s{number}", self.operator, f"已由运行 {run_id} 接续", to=run_id):
                        why = self._continued(db, carry.parent).get(f"{place}/s{number}")
                        raise Refused("CONFLICT", f"运行 {carry.parent} 的机会 {place} {f'已由运行 {why} 接续' if why else '已由用户单独撤权'}")

    def _able(self, db, run, tasks) -> None:
        """这次运行现在有没有资格做这几项任务：授权含构思用途，没有撤权或到期，余量够把它们各做一遍。"""
        if "ideation" not in loads(run["grant_body"])["uses"]:
            raise Refused("DENIED", f"授权 {run['grant_id']} 不含用途 ideation，不能续做")
        self._authorize(db, run, "")
        need, left = Counter(), self._balance(db, run)
        for task in tasks:
            need.update({**task.cost, "calls": task.outputs})
        if short := [f"{name} 需要 {amount}，{UNSET if name == 'images' and name not in left else f'可用 {max(left.get(name, 0), 0)}'}" for name, amount in need.items() if amount > left.get(name, 0)]:
            raise Refused("LIMIT", "余量不足，不能续做：" + "；".join(short))

    def unfit(self, grant, uses) -> str | None:
        """还没有登记运行之前，这份授权能不能用来做这几种用途。不能时返回原因。"""
        grant = parse(Grant, grant)
        if lost := sorted(set(uses) - set(grant.uses)):
            return f"授权 {grant.id} 不含用途 {'、'.join(lost)}"
        with self.store.read() as db:
            since = db.execute("SELECT MIN(opened_at) FROM runs WHERE project = ? AND grant_id = ?", (self.project, grant.id)).fetchone()[0]
        return f"授权 {grant.id} 已到期" if since is not None and since + grant.valid_s <= self.clock() else None

    def _withdraw(self, db, run, position: str, by: str, basis: str, request_id: str | None = None, to: str | None = None) -> bool:
        """在给定的写事务里停掉一个位置或整个运行，停下还没有发出的。已经停掉的返回假。to 是接过去的运行，为空就是用户撤权。"""
        run_id = run["run_id"]
        fresh = db.execute("INSERT OR IGNORE INTO revocations VALUES (?, ?, ?, ?)", (run_id, position, by, basis)).rowcount
        if fresh:
            kind, more = ("continued", {"run": to}) if to else ("revoked", {})
            event(db, run_id, request_id, kind, {"by": by, "basis": basis, "position": position, **more}, self.clock())
        for row in db.execute("SELECT * FROM requests WHERE run_id = ? AND state = 'reserved'", (run_id,)).fetchall():
            if position in ("", row["position"]):
                self._end(db, row, *(("not_accepted", f"{basis}，这里从未发出") if to else ("cancelled", "撤权时尚未发出")))
        db.execute("UPDATE requests SET stopping = 1 WHERE run_id = ? AND running AND ? IN ('', position)", (run_id, position))
        return bool(fresh)

    @staticmethod
    def _continued(db, run_id: str) -> dict[str, str]:
        """已由别的运行接过去的位置，和接过去的是哪次运行。"""
        rows = db.execute("SELECT body FROM events WHERE run_id = ? AND kind = 'continued' ORDER BY seq", (run_id,)).fetchall()
        return {item["position"]: item["run"] for item in (loads(row["body"]) for row in rows)}

    def record(self, run_id: str, kind: str, key: str, content, revise: bool = False, still=None) -> bool:
        """保存一份来源记录（问题、判断、计划等）。同一键只写一次，revise 准许更正，旧内容留在原件和事件里。

        still 在保存的写事务里执行，抛出 Refused 就不保存。内容与已存的相同时不必再核。
        本项目内第一次出现这个键时返回 True，据此决定由谁去询问判断。
        """
        return self.record_all(run_id, [(kind, key, content, revise)], still)[0]

    def record_all(self, run_id: str, items, still=None) -> list[bool]:
        """一次保存几份，写作（种类，键，内容，准不准更正），要么都登记要么都不登记。逐份返回是不是本项目内第一次出现。其余同 record。"""
        self._run(run_id)
        refs = self.store.keep_all([canonical(content) for _, _, content, _ in items])
        with self.store.write() as db:
            first = [not self._known(db, kind, key) for kind, key, *_ in items]
            for (kind, key, _, revise), ref in zip(items, refs):
                self._note(db, run_id, kind, key, ref, revise, still)
        return first

    def _note(self, db, run_id: str, kind: str, key: str, ref: str, revise: bool = False, still=None) -> None:
        """在给定的写事务里登记一条记录。几条须同时成立的记录放在同一个事务里。"""
        old = db.execute("SELECT ref FROM records WHERE run_id = ? AND kind = ? AND key = ?", (run_id, kind, key)).fetchone()
        # 记下的时刻取在核对之前，核对时还没有过的时限，记录也一定在它之前。
        now = self.clock()
        if still and not (old and old["ref"] == ref):
            still()
        if old and old["ref"] != ref:
            if not revise:
                raise Refused("CONFLICT", f"运行 {run_id} 已登记过不同内容的 {kind}/{key}")
            db.execute("UPDATE records SET ref = ? WHERE run_id = ? AND kind = ? AND key = ?", (ref, run_id, kind, key))
            event(db, run_id, None, "revised", {"kind": kind, "key": key, "ref": ref, "previous": old["ref"], "runtime": self._stamp()}, now)
        if not old:
            db.execute("INSERT INTO records VALUES (?, ?, ?, ?)", (run_id, kind, key, ref))
            event(db, run_id, None, "recorded", {"kind": kind, "key": key, "ref": ref, "runtime": self._stamp()}, now)

    def recall(self, kind: str, key: str):
        """取回本项目其他运行已登记的同一条记录，没有则返回 None。"""
        return self.recall_all([(kind, key)])[0]

    def recall_all(self, items) -> list:
        """一次取回几条，写作（种类，键）。没有的为空。"""
        with self.store.read() as db:
            known = [self._known(db, *item) for item in items]
        return [loads(self.store.fetch(row["ref"])) if row else None for row in known]

    def _known(self, db, kind: str, key: str):
        """本项目里登记过的这一条。几次运行存的内容不一样时，取最后一次存下或更正的那一份，接续时原样带来的不算。"""
        rows = db.execute(
            "SELECT c.run_id, c.ref FROM records c JOIN runs r USING (run_id)"
            " WHERE r.project = ? AND r.operator = ? AND c.kind = ? AND c.key = ? ORDER BY r.opened_at DESC",
            (self.project, self.operator, kind, key),
        ).fetchall()
        if len({row["ref"] for row in rows}) > 1:
            last = {row["run_id"]: row["seq"] for row in db.execute(
                "SELECT run_id, MAX(seq) AS seq FROM events WHERE kind IN ('recorded', 'revised') AND run_id IN (SELECT value FROM json_each(?))"
                " AND json_extract(body, '$.kind') = ? AND json_extract(body, '$.key') = ? GROUP BY run_id", (canonical([row["run_id"] for row in rows]), kind, key))}
            return max(rows, key=lambda row: last.get(row["run_id"], 0))
        return rows[0] if rows else None

    def elsewhere(self, run_id: str, kind: str, keys) -> dict[str, list]:
        """本项目其他运行就同一标识存下的内容，按存入的先后。"""
        self._run(run_id)
        found: dict[str, list] = {}
        with self.store.read() as db:
            for row in db.execute(
                "SELECT c.key, c.ref FROM records c JOIN runs r USING (run_id) WHERE r.project = ? AND r.operator = ? AND r.run_id != ?"
                " AND c.kind = ? AND c.key IN (SELECT value FROM json_each(?)) ORDER BY c.rowid",
                (self.project, self.operator, run_id, kind, canonical(sorted(keys)))).fetchall():
                found.setdefault(row["key"], []).append(loads(self.store.fetch(row["ref"])))
        return found

    def runs(self) -> dict[str, dict | None]:
        """本项目里开过的各次搜索，按先后：运行 → 接续时登记的范围，不是接续的为空。"""
        with self.store.read() as db:
            rows = db.execute(
                "SELECT r.run_id, c.ref FROM runs r LEFT JOIN records c ON c.run_id = r.run_id AND c.kind = 'input' AND c.key = 'continuation'"
                " WHERE r.project = ? AND r.operator = ? AND r.kind = 'search' ORDER BY r.rowid", (self.project, self.operator)).fetchall()
        return {row["run_id"]: loads(self.store.fetch(row["ref"])) if row["ref"] else None for row in rows}

    def akin(self, run_id: str, key: str) -> dict[str, int]:
        """本项目里登记的这一项输入与它逐字相同的各次搜索，连同它自己，按开出的先后：运行 → 最近一次变动的序号。序号没变，那次运行就没有变过。"""
        self._run(run_id)
        with self.store.read() as db:
            return {row["run_id"]: row["seq"] for row in db.execute(
                "SELECT r.run_id, (SELECT MAX(seq) FROM events e WHERE e.run_id = r.run_id) AS seq FROM runs r JOIN records c USING (run_id)"
                " WHERE r.project = ? AND r.operator = ? AND r.kind = 'search' AND c.kind = 'input' AND c.key = ?"
                " AND c.ref = (SELECT ref FROM records WHERE run_id = ? AND kind = 'input' AND key = ?) ORDER BY r.rowid",
                (self.project, self.operator, key, run_id, key)).fetchall()}

    def sequence(self, runs, kinds) -> list[tuple[str, str]]:
        """这几次运行里这几类记录存入的先后，写作（运行，键）。更正不改先后。"""
        with self.store.read() as db:
            return [(row["run_id"], row["key"]) for row in db.execute(
                "SELECT run_id, key FROM records WHERE run_id IN (SELECT value FROM json_each(?)) AND kind IN (SELECT value FROM json_each(?)) ORDER BY rowid",
                (canonical(sorted(runs)), canonical(sorted(kinds)))).fetchall()]

    def own(self, run_id: str, kinds) -> dict[str, int]:
        """这次运行自己存下或更正过的这几类记录：键 → 最近一次的序号，各次运行之间也能比先后。接续时原样带来的不算。"""
        self._run(run_id)
        with self.store.read() as db:
            rows = [(row["seq"], loads(row["body"])) for row in db.execute(
                "SELECT seq, body FROM events WHERE run_id = ? AND kind IN ('recorded', 'revised') ORDER BY seq", (run_id,))]
        return {body["key"]: seq for seq, body in rows if body["kind"] in kinds}

    def opened(self, run_id: str) -> int | None:
        """开出这次运行时的序号，能与 own 给出的比先后。没有留下的为空。"""
        self._run(run_id)
        with self.store.read() as db:
            return db.execute("SELECT MIN(seq) FROM events WHERE run_id = ? AND kind = 'run_opened'", (run_id,)).fetchone()[0]

    def recorded(self, run_id: str, kind: str, before: float | None = None) -> dict:
        """这一类的全部记录，按存入的先后。给出 before 时，取那一刻之前存着的那一版。"""
        self._run(run_id)
        with self.store.read() as db:
            if before is None:
                rows = db.execute("SELECT key, ref FROM records WHERE run_id = ? AND kind = ? ORDER BY rowid", (run_id, kind)).fetchall()
            else:
                rows = [loads(row["body"]) for row in db.execute(
                    "SELECT body FROM events WHERE run_id = ? AND kind IN ('recorded', 'revised') AND at < ? ORDER BY seq", (run_id, before))]
                rows = [row for row in rows if row["kind"] == kind]
        return {row["key"]: loads(self.store.fetch(row["ref"])) for row in rows}

    def current_plan(self, run_id: str) -> tuple[TaskPlan, str]:
        """现行计划和封存计划的引用。换过任务的机会在 replaces 写明原来的任务。"""
        self._run(run_id)
        with self.store.read() as db:
            found = self._current(db, run_id)
        if not found:
            raise Refused("NOT_FOUND", f"运行 {run_id} 还没有计划")
        return found

    def _current(self, db, run_id: str) -> tuple[TaskPlan, str] | None:
        rows = db.execute("SELECT kind, key, ref FROM records WHERE run_id = ? AND kind IN ('plan', 'assignment')", (run_id,)).fetchall()
        sealed = next((row["ref"] for row in rows if row["kind"] == "plan"), None)
        if not sealed:
            return None
        plan = self._sealed(sealed)
        for item in rows:
            task = loads(self.store.fetch(item["ref"]))["task"] if item["kind"] == "assignment" else None
            if task:
                task = parse(TaskSpec, task)
                plan = replace(
                    plan, unselected=tuple(known for known in plan.unselected if known.task_id != task.id), tasks=plan.tasks if any(known.id == task.id for known in plan.tasks) else (*plan.tasks, task),
                    rows=tuple(
                        replace(row, task_id=task.id, task_ref=digest(task), replaces=row.task_id)
                        if f"{row.batch}/{row.opportunity}" == item["key"] else row for row in plan.rows))
        return plan, sealed

    def _sealed(self, ref: str) -> TaskPlan:
        """封存的计划。原件每次都照样读回核对，读法只做一次：引用就是内容的校验值，同一引用不会是别的内容。"""
        text, (known, plan) = self.store.fetch(ref), self._plan_read
        if known != ref:
            plan = parse(TaskPlan, loads(text))
            self._plan_read = ref, plan
        return plan

    @entry
    def assign(self, run_id: str, place: str, task, basis: dict | None = None) -> dict:
        """把计划准许调整、执行端还没有收下过的一个机会换成另一项任务，basis 写明依据。task 为空时撤回，换回原来的任务。

        只登记，不派发，也不占额度。机会数不变，额度在登记请求时照常核对和预留。
        同一份替换重复登记只算一次。要换成别的，或依据变了，须先撤回。各次登记和撤回都留在事件里。
        """
        run, task = self._run(run_id), None if task is None else parse(TaskSpec, task)
        ref = self.store.keep(canonical({"task": task, "basis": basis}))
        with self.lead(run_id), self.store.write() as db:
            found = self._current(db, run_id)
            if not found or place not in found[0].held:
                raise Refused("INVALID_INPUT", f"计划没有准许调整机会 {place}")
            known = db.execute(
                "SELECT ref FROM records WHERE run_id = ? AND kind = 'assignment' AND key = ?", (run_id, place)).fetchone()
            old = loads(self.store.fetch(known["ref"]))["task"] if known else None
            if (known and known["ref"] == ref) or (old is None and task is None):
                return {"changed": False}
            if any(part is not False for part in self._parts(db, run_id, place)):
                raise Refused("CONFLICT", f"机会 {place} 已经派发，或说不清执行端是否收下，不能再换任务")
            if old and task:
                raise Refused("CONFLICT", f"机会 {place} 已登记过另一份替换，须先撤回")
            self._authorize(db, run, place)
            self._note(db, run_id, "assignment", place, ref, revise=True)
        return {"changed": True}

    def _parts(self, db, run_id: str, place: str) -> list[bool | None]:
        """这个机会的每一笔，执行端有没有收下。能不能换任务，看是不是笔笔都能证明没有；算不算已经派发，看有没有一笔确实收下。"""
        return [self._taken(db, row) for row in db.execute(
            "SELECT * FROM requests WHERE run_id = ? AND substr(position, 1, ?) = ?", (run_id, len(place) + 1, f"{place}/")).fetchall()]

    @staticmethod
    def _taken(db, row) -> bool | None:
        """执行端有没有收下这一笔，说不清的返回 None，按可能收下过处理。能证明没有的只有三种：登记了还没发，确认未受理，留下过 untaken。

        只是没有受理的记录不算证明：执行端收下之后、这边登记之前也会中断。到截止仍查不清和用户已放弃的（CLOSED），一律算说不清。
        """
        if row["state"] in ("reserved", "not_accepted"):
            return False
        last = db.execute(
            "SELECT kind FROM events WHERE request_id = ? AND kind IN ('sent', 'accepted', 'untaken') ORDER BY seq DESC LIMIT 1",
            (row["request_id"],)).fetchone()
        if last and last["kind"] == "untaken" and row["state"] not in CLOSED:
            return False
        return True if row["state"] in ("received", "partial") or last and last["kind"] == "accepted" else None

    def _conditional(self, db, run_id: str, row) -> bool:
        """没有发出或没有被受理的这一笔，现在发不发是否要由提出的一方决定。没有条件的照常重试。"""
        task = loads(self.store.fetch(row["task_ref"]))
        if task["use"] in EXTRA:
            return True
        place, found = row["position"].rpartition("/")[0], self._current(db, run_id) if task["source"] else None
        mine = found and next((item for item in found[0].rows if f"{item.batch}/{item.opportunity}" == place), None)
        return bool(mine) and (task["task_id"] != mine.task_id or place in found[0].held and True not in self._parts(db, run_id, place))

    @entry
    def admit_image(self, run_id: str, path, source: str, version: str) -> dict:
        """登记一张获准使用的图片：核文件完整、读出像素、存入原件库。任务只能引用本项目登记过的图。

        同一来源的同一版本只对应一份文件，换了文件须换版本号。
        """
        self._run(run_id)
        source, version = parse(str, source, "图片来源"), parse(str, version, "图片版本")
        if source.startswith(DRAWN):
            raise Refused("INVALID_INPUT", f"图片来源不能以 {DRAWN} 开头，这个前缀留给本系统出的预览图")
        try:
            data = Path(path).read_bytes()
        except OSError as error:
            raise Refused("INVALID_INPUT", f"读不到图片 {source}：{error.strerror}")
        found = {"source": source, "version": version, **inspect(data), "bytes": len(data)}
        found["ref"], key = self.store.keep(data), canonical([source, version])
        known = self.recall("image", key)
        if known and known != found:
            raise Refused("CONFLICT", f"图片 {source} 的版本 {version} 已登记过不同的文件，新文件请换版本号")
        self.record(run_id, "image", key, found)
        return {"image": found}

    @entry
    def open_image(self, run_id: str, ref: str) -> dict:
        """按校验值读回一张图。只能读本次运行登记或返回的图，不触发生成。"""
        run = self._run(run_id)
        known = [*self.recorded(run_id, "image").values()]
        for row in self._rows(run, None):
            known += (loads(row["result"]) or {}).get("images", [])
        found = next((item for item in known if item.get("ref") == ref), None)
        if not found:
            raise Refused("NOT_FOUND", f"运行 {run_id} 没有图片 {ref[:12]}")
        try:
            return {"image": found, "data": self.store.fetch_bytes(ref)}
        except OSError as error:
            raise Refused("INVALID_INPUT", f"图片原件无法读回：{error}")

    @entry
    def candidates(self, run_id: str, keep: bool = True) -> dict:
        """H10：把目前采用的完整项存成候选版本，连同各位置进展一次返回。不触发任何生成。keep 为假时只看，不存。

        草稿、越限项单列，答复方向做不成立的也单列（declined），它不是候选。送达不符的原返不采用。placed 是各位置上的候选，改出的新版排在它依据的那一版之后。
        executors 是实际用到的执行端。carried 是接续时带来的位置，已经有方案，不再派发。
        """
        run = self._run(run_id)
        if run["kind"] != "search":
            raise Refused("UNSUPPORTED", "只有搜索运行产生候选")
        view, saved = self._view(run, None), self.recorded(run_id, "candidate")
        revisions = self.recorded(run_id, "revision")
        placed, drafts, surplus, refused = {}, [], [], []
        positions = [place for place in view["positions"] if place["use"] not in SUBJECTS]
        with self.store.read() as db:
            brought = self._brought(db, run_id)

        def edited(names: list[str]) -> list[str]:
            for name in names:
                names += sorted(key for key, item in revisions.items() if item["parent"] == name and key not in names)
            return names
        for item in brought:
            placed.setdefault(item["position"], []).append(item["candidate"])
        for names in placed.values():
            edited(names)
        for place in positions:
            rows = {row["request_id"]: row for row in place["requests"] if row["visibility"] != "mismatch"}
            placed[place["position"]] = mine = []
            for item in place["items"]:
                row = rows[item["request_id"]]
                found = form(item["item"], loads(self.store.fetch(row["task_ref"])), {**item, "raw_ref": row["raw_ref"]})
                if found.id not in saved:
                    if why := declined(item["item"]):
                        refused.append({"position": place["position"], "request_id": item["request_id"], "why": why, "item": item["item"]})
                        continue
                    if keep:
                        self.record(run_id, "candidate", found.id, found)
                    saved[found.id] = dump(found)
                mine.append(found.id)
            edited(mine)
            for key, row in rows.items():
                result = row["result"] or {"incomplete": [], "surplus": []}
                drafts += [{"position": place["position"], "request_id": key, **item} for item in result["incomplete"]]
                surplus += [{"position": place["position"], "request_id": key, **item} for item in result["surplus"]]
        current = sorted({name for names in placed.values() for name in names})
        return {
            "candidates": [saved[name] for name in current], "placed": placed, "drafts": drafts, "surplus": surplus, "declined": refused,
            "positions": positions, "carried": {item["position"]: item for item in brought},
            "executors": sorted({*(place["executor"] for place in view["positions"]), *(item["executor"] for item in brought)}),
        }

    def _brought(self, db, run_id: str) -> list[dict]:
        """接续时带来的各版方案，不是接续就为空。"""
        found = db.execute("SELECT ref FROM records WHERE run_id = ? AND kind = 'input' AND key = 'continuation'", (run_id,)).fetchone()
        return loads(self.store.fetch(found["ref"]))["candidates"] if found else []

    @entry
    def revise(self, run_id: str, revision) -> dict:
        """把主责改出的新版存成候选。上一版保留。只记录，不出图。"""
        revision = parse(Revision, revision)
        saved = self.recorded(run_id, "candidate")
        if revision.parent not in saved:
            raise Refused("NOT_FOUND", f"运行 {run_id} 没有候选 {revision.parent}")
        kept = {
            item["view"]: item for item in self.previews(run_id)["previews"]
            if item["candidate"] == revision.parent and not item.get("lost")}
        absent = sorted(set(revision.keeps) - set(kept))
        if absent:
            raise Refused("INVALID_INPUT", f"上一版没有这些视图的图，或原件打不开，不能沿用：{'、'.join(absent)}")
        found = revised(saved[revision.parent], revision)
        body = {**dump(revision), "previews": {view: kept[view] for view in revision.keeps}}
        refs = {kind: self.store.keep(canonical(content)) for kind, content in (("candidate", found), ("revision", body))}
        with self.store.write() as db:
            for kind, ref in refs.items():
                self._note(db, run_id, kind, found.id, ref)
        return {"candidate": dump(found)}

    @entry
    def previews(self, run_id: str) -> dict:
        """各候选目前采用的预览图，并登记为本项目可引用的图片，供看图判断使用。不触发任何生成。

        原件打不开的照列，写明 lost。改版沿用上一版的图，自己出过之后就不再沿用。接续带来的图也是这样。
        contrasts 是各次对照的图，能证明送达并且打得开的才列。
        """
        found, contrasts, known, mine = [], {}, self.recorded(run_id, "image"), self.recorded(run_id, "candidate")
        for place in self._view(self._run(run_id), None)["positions"]:
            if place["use"] == "probe" and place["items"] and place["requests"][-1]["visibility"] == "confirmed":
                ref = place["items"][0]["images"][0]
                contrasts |= {place["position"].partition("/")[0]: ref} if self.intact(ref) else {}
            if place["use"] != "preview" or not place["items"]:
                continue
            (item,), (candidate, view) = place["items"], place["position"].split("/")
            if candidate not in mine:
                # 带来的图出自没有带来的上一版，下面随带来的那一版列出。
                continue
            row = next(row for row in place["requests"] if row["request_id"] == item["request_id"])
            image = next(image for image in row["result"]["images"] if image["ref"] == item["images"][0])
            picture = {
                "source": f"{DRAWN}{place['position']}", "version": image["ref"][:16],
                **{name: image[name] for name in ("media_type", "width", "height", "ref")},
            }
            if canonical([picture["source"], picture["version"]]) not in known:
                self.record(run_id, "image", canonical([picture["source"], picture["version"]]), picture)
            found.append(dump(Preview(
                candidate=candidate, view=view, **picture, request_id=row["request_id"], visibility=row["visibility"])))
        have = {(image["candidate"], image["view"]) for image in found}
        with self.store.read() as db:
            brought = self._brought(db, run_id)
        found += [
            {name: value for name, value in image.items() if name not in ("issue", "flaw", "lost")} | {"issue": None}
            for item in brought for image in item["previews"] if (image["candidate"], image["view"]) not in have]
        for name, item in self.recorded(run_id, "revision").items():
            drawn = {image["view"] for image in found if image["candidate"] == name}
            found += [
                {**image, "candidate": name, "reused": f"沿用 {item['parent']} 的图：{item['keeps'][view]}"}
                for view, image in item["previews"].items() if view not in drawn]
        return {"previews": [image if self.intact(image["ref"]) else {**image, "lost": True} for image in found], "contrasts": contrasts}

    def intact(self, ref: str) -> bool:
        """这份原件还打不打得开。"""
        try:
            return bool(self.store.fetch_bytes(ref))
        except OSError:
            return False

    def barred(self, run_id: str, cost: dict[str, int], use: str | None = None, leave: dict[str, int] | None = None) -> str | None:
        """现在能否为这次运行新派发一项，leave 是还要留下多少。不能时返回原因，与真正派发时的拒绝相同。"""
        run = self._run(run_id)
        if use and use not in loads(run["grant_body"])["uses"]:
            return f"授权 {run['grant_id']} 不含用途 {use}"
        with self.store.read() as db:
            return self._barred(db, run, "", {"calls": 1, **cost}, leave)

    def balance(self, run_id: str) -> dict[str, int]:
        """授权范围内各项资源的可用余量。图片张数减去的是整个项目的累计用量，换授权不会重新起算。"""
        run = self._run(run_id)
        with self.store.read() as db:
            return self._balance(db, run)

    # ---- 四个入口 ----

    @entry
    def submit(self, task, again=None, leave: dict[str, int] | None = None, still=None, resend: bool = False) -> dict:
        """执行一项任务，等到完成或超时才返回。重复提交等待并返回同一笔记录，不另行发送。

        补缺、修正组包和用户要求重出都经此入口，again 写明前序请求 ID。leave 是发出之后至少还要留下的资源，不够就不发。
        still 在登记和执行端收下的写事务里各执行一次，抛出 Refused 就不发。resend 表示上次没有被受理的，现在沿用原身份再发。
        """
        task = parse(ExecutionTask, task)
        again = None if again is None else parse(Reexecution, again)
        run = self._run(task.run_id)
        if task.use == "preview":
            self._settle_others(run, f"{task.task_id}/{task.slot}")
        with self._leading(task.run_id) as leading:
            return self._execute(run, task, again, None, leading, leave, still, resend)

    @entry
    def query(self, run_id: str, request_id: str | None = None) -> dict:
        """按运行 ID 查询，可选请求 ID 查看实发全文、原返和事件。不触发任何生成。"""
        return self._view(self._run(run_id), request_id)

    @entry
    def trace(self, run_id: str) -> dict:
        """这次运行的每次登记、发送和每条来源记录当时用的是哪一版。没有留下的记为空，不用现在的版本补。

        runtimes 是版本快照的内容。records 逐条列出先后存过的各版，seq 是存下的先后。从父运行带来的写明 run，版本取当时那次运行记下的。
        host 是执行端实际报告的程序和模型，与 runtimes 里请求时的设置分开。
        """
        run = self._run(run_id)
        with self.store.read() as db:
            opened, records, requests = None, {}, {}
            for row in self._events(db, run_id):
                body = loads(row["body"])
                if row["kind"] == "run_opened":
                    opened = {"at": row["at"], "runtime": body.get("runtime")}
                elif row["kind"] in ("recorded", "revised", "carried"):
                    records.setdefault(f"{body['kind']}/{body['key']}", []).append({"seq": row["seq"], **self._origin(db, run_id, row)})
                elif row["request_id"]:
                    found = requests.setdefault(row["request_id"], {"runtimes": [], "host": None})
                    if row["kind"] == "sent":
                        found["runtimes"].append(body.get("runtime"))
                    found["host"] = body.get("host") or found["host"]
            for row in db.execute("SELECT * FROM requests WHERE run_id = ? ORDER BY rowid", (run_id,)).fetchall():
                requests[row["request_id"]] = {
                    "position": row["position"], "task_ref": row["task_ref"], "sent_ref": row["sent_ref"], "raw_ref": row["raw_ref"],
                    **requests.get(row["request_id"], {"runtimes": [], "host": None})}
            inputs = {row["key"]: row["ref"] for row in db.execute("SELECT key, ref FROM records WHERE run_id = ? AND kind = 'input'", (run_id,))}
        used = {opened and opened["runtime"], *(ref for item in requests.values() for ref in item["runtimes"]),
                *(item["runtime"] for items in records.values() for item in items)}
        return {
            "run_id": run_id, "grant_id": run["grant_id"], "opened": opened, "inputs": inputs, "requests": requests, "records": records,
            "runtimes": {ref: loads(self.store.fetch(ref)) for ref in sorted(filter(None, used))}}

    @staticmethod
    def _events(db, run_id: str) -> list:
        return db.execute("SELECT seq, kind, request_id, body, at FROM events WHERE run_id = ? ORDER BY seq", (run_id,)).fetchall()

    def _origin(self, db, run_id: str, row) -> dict:
        """这一版记录最初由哪次运行、在什么版本下存下。带来的按当时记下的来源序号逐级回到最初那次，后来改过又改回的不算。"""
        body = loads(row["body"])
        if row["kind"] != "carried":
            return {"ref": body["ref"], "run": run_id, "at": row["at"], "runtime": body.get("runtime")}
        source = body.get("source") and db.execute(
            "SELECT seq, kind, body, at FROM events WHERE seq = ? AND run_id = ?", (body["source"], body["run"])).fetchone()
        if source and loads(source["body"]).get("ref") == body["ref"]:
            return self._origin(db, body["run"], source)
        return {"ref": body["ref"], "run": body["run"], "at": None, "runtime": None}

    @entry
    def resume(self, run_id: str, request_id: str | None = None, decision=None, still=None, resend: bool = True) -> dict:
        """对账结果不明项，安全重试确认未受理项，继续已登记未发项。发不发有条件的只对账，指明请求也一样。

        resend 为假时一律只对账，发不发、发什么由提出的一方按现在的决定用 submit 发。

        结果不明到截止仍查不清、或执行次数已用尽的位置，凭用户 decision 放弃或再执行一次。
        still 由提出的一方给，收下位置，在重发之前和执行端收下的写事务里各核一次，抛出 Refused 就不发。
        """
        run = self._run(run_id)
        if decision is not None and request_id is None:
            raise Refused("INVALID_INPUT", "用户决定须指明请求 ID")
        with self.lead(run_id):
            if decision is not None:
                at = self._rows(run, request_id)[0]["position"]
                return self._decide(run, request_id, parse(Decision, decision), still and (lambda: still(at)))
            if request_id is None:
                self._settle_others(run)
            refused = []
            for row in self._rows(run, request_id):
                if row["run_id"] != run_id:
                    self._settle_others(run, row["position"])
                    continue
                try:
                    self._recover(run, row["request_id"], resend, still and (lambda at=row["position"]: still(at)))
                except Refused as refusal:
                    refused.append(
                        {"request_id": row["request_id"], "status": refusal.status, "reason": refusal.reason}
                    )
            return {**self._view(run, request_id), "refused": refused}

    @entry
    def revoke(self, run_id: str, by: str, basis: str, request_id: str | None = None) -> dict:
        """登记撤权并停止范围内的新派发。指定请求时，撤销该请求所在的位置。

        重复撤销不重复登记，只对仍在途的请求再试一次取消。
        """
        run = self._run(run_id)
        self._user_only(run, by)
        parse(str, basis, "撤权依据")
        rows = self._rows(run, request_id)
        position = rows[0]["position"] if request_id else ""
        with self.store.write() as db:
            self._withdraw(db, run, position, by, basis, request_id)
        for row in self._rows(run, None):
            if row["running"] and position in ("", row["position"]) and not self._halt(row["request_id"], "执行端已确认停止"):
                with self.store.write() as db:
                    row = self._row(db, row["request_id"])
                    if row["running"]:
                        self._set(db, row, row["state"], "已撤权，执行端未确认停止")
        return self._view(run, None)

    @entry
    def raise_limits(self, run_id: str, key: str, add: dict[str, int], by: str, basis: str) -> dict:
        """用户明确给这份授权增加额度。只加数量，不改用途、期限和并发。同一个 key 在这份授权下只算一次，换运行提交也一样。"""
        run = self._run(run_id)
        self._user_only(run, by)
        add = parse(dict[str, int], add, "增加的额度")
        if not any(add.values()):
            raise Refused("INVALID_INPUT", "没有写明增加哪项额度")
        key = parse(str, key, "增额标识")
        ref = self.store.keep(canonical({"add": add, "by": by, "basis": parse(str, basis, "增额依据")}))
        with self.store.write() as db:
            known = {row["ref"] for row in self._increases(db, run) if row["key"] == key}
            if known - {ref}:
                raise Refused("CONFLICT", f"增额 {key} 已按不同内容登记过，另一次增额请换标识")
            if not known:
                self._note(db, run_id, "increase", key, ref)
        return {"balance": self.balance(run_id)}

    def follow_up(self, run_id: str, request_id: str, reason: str) -> ExecutionTask:
        """取回原任务，供以它为前序再执行。前序出自别的运行时，新的一笔归这次运行和它的授权。"""
        run = self._run(run_id)
        row = self._rows(run, request_id)[0]
        with self.store.read() as db:
            returns = self._returns(db, row, reason)
        task = parse(ExecutionTask, loads(self.store.fetch(row["task_ref"])))
        return replace(task, returns=returns, run_id=run_id, grant_id=run["grant_id"])

    def _returns(self, db, last, reason: str) -> ReturnContract:
        """再执行应有的返回约定：补缺只要所缺的项数，其他原因沿用该位置最初的约定。"""
        first = last
        while first["predecessor"]:
            first = self._row(db, first["predecessor"])
        source = last if reason == "fill_gap" else first
        returns = parse(ExecutionTask, loads(self.store.fetch(source["task_ref"]))).returns
        if reason == "fill_gap" and last["state"] == "partial":
            return replace(returns, items=loads(last["result"])["missing"])
        return returns

    # ---- 核对 ----

    def _run(self, run_id: str):
        with self.store.read() as db:
            run = db.execute(
                "SELECT * FROM runs WHERE run_id = ? AND project = ? AND operator = ?",
                (run_id, self.project, self.operator),
            ).fetchone()
        if not run:
            raise Refused("NOT_FOUND", f"当前操作者和项目下没有运行 {run_id}")
        return run

    def _rows(self, run, request_id: str | None) -> list:
        with self.store.read() as db:
            rows = db.execute(
                "SELECT * FROM requests WHERE run_id = ? AND ? IN ('', request_id) ORDER BY rowid",
                (run["run_id"], request_id or ""),
            ).fetchall()
            if request_id and not rows:
                rows = [row for row in self._shared(db, run) if row["request_id"] == request_id]
        if request_id and not rows:
            raise Refused("NOT_FOUND", f"运行 {run['run_id']} 下没有请求 {request_id}")
        return rows

    @staticmethod
    def _row(db, request_id: str):
        """在事务内重读一笔请求。"""
        return db.execute("SELECT * FROM requests WHERE request_id = ?", (request_id,)).fetchone()

    # ---- 跨运行的同一张图 ----

    def _shared(self, db, run, position: str | None = None) -> list:
        """别的运行为同一张图发过的请求，按登记次序。同一项目里这次运行也有的方案版本，同一个视图，就是同一张图，委托不同也一样。

        带来的图可能出自上一版方案的位置，也在其中，只供查看和接续。
        """
        def mine(name: str):
            return db.execute("SELECT 1 FROM records WHERE run_id = ? AND kind = 'candidate' AND key = ?", (run["run_id"], name)).fetchone()
        # 预览图的位置只有“方案/视图”两段，构思的位置是三段。
        if run["kind"] != "search" or position and (position.count("/") != 1 or not mine(position.partition("/")[0])):
            return []
        kept = [image["request_id"] for item in self._brought(db, run["run_id"]) for image in item["previews"]]
        rows = db.execute(
            "SELECT q.* FROM requests q JOIN runs r USING (run_id) WHERE r.project = ? AND r.operator = ? AND r.kind = 'search'"
            " AND q.run_id != ? AND ? IN ('', q.position)"
            " AND (q.request_id IN (SELECT value FROM json_each(?)) OR substr(q.position, 1, instr(q.position, '/') - 1)"
            " IN (SELECT key FROM records WHERE run_id = ? AND kind = 'candidate')) ORDER BY q.rowid",
            (self.project, self.operator, run["run_id"], position or "", canonical(kept), run["run_id"])).fetchall()
        root = functools.cache(lambda run_id, name: self._root(db, run_id, name))
        return [row for row in rows if row["request_id"] in kept or (
            name := row["position"].partition("/")[0]) and root(row["run_id"], name) == root(run["run_id"], name)]

    def _root(self, db, run_id: str, name: str) -> str:
        """这一版方案，或它改自的最初那一版，是哪次运行的原返。"""
        brought = {item["candidate"]: item["run"] for item in self._brought(db, run_id)}
        while name not in brought:
            row = db.execute("SELECT ref FROM records WHERE run_id = ? AND kind = 'candidate' AND key = ?", (run_id, name)).fetchone()
            name = row and loads(self.store.fetch(row["ref"])).get("parent")
            if not name:
                return run_id
        return brought[name]

    @staticmethod
    def _pictured(row) -> bool:
        return row["state"] in ("received", "partial") and row["visibility"] != "mismatch" and bool(loads(row["result"])["complete"])

    def _line(self, rows: list, run_id: str) -> list:
        """一个位置的请求按前序连成的一条。只带来其中一张图的，从那一张起。有几条时取自己的，没有就取有图的、再取还没停止的。"""
        after, known = {row["predecessor"]: row for row in rows if row["predecessor"]}, {row["request_id"] for row in rows}
        lines = []
        for row in rows:
            if row["predecessor"] in known:
                continue
            line = [row]
            while line[-1]["request_id"] in after:
                line.append(after[line[-1]["request_id"]])
            lines.append(line)
        return max(lines, default=[], key=lambda line: (
            any(row["run_id"] == run_id for row in line), any(map(self._pictured, line)), any(row["running"] for row in line)))

    def _claim(self, db, run, position: str, task: ExecutionTask, again: Reexecution | None):
        """能不能为这张预览图另发一笔，只在登记的写事务里由这里决定。返回应直接取回的已有请求，为空才登记新的。

        自己接着自己的上一笔重出，仍按同一运行内的规则核（_may_follow）。接着别的运行的，须整条都核实停止，因此不会有两笔同时在出。
        原因是补缺的（fill_gap），登记时已经有图就取回，不另发。用户明确要求重出的才会在有图之后再出。
        """
        line = self._line([*self._own(db, run["run_id"], position), *self._shared(db, run, position)], run["run_id"])
        if not line:
            return None
        tip, busy = line[-1], next((row for row in line if row["running"] or row["state"] in IN_FLIGHT), None)
        if not again:
            if busy or any(map(self._pictured, line)):
                return busy or next(row for row in reversed(line) if self._pictured(row))
            raise Refused("CONFLICT", f"这张图已由运行 {tip['run_id']} 的 {tip['request_id']} 出过，没有得到图，请以它为前序再执行")
        last = next((row for row in line if row["request_id"] == again.predecessor), None)
        if not last:
            return None
        if last["run_id"] != run["run_id"] and again.reason == "fill_gap":
            # 补缺只为得到图。决定要补之后、登记之前，那边恢复或别的运行已经出了图的，取回那张。
            if got := next((row for row in reversed(line[line.index(last):]) if self._pictured(row)), None):
                return got
        if last is not tip:
            # 已经被接续过。要求相同又还没有结果或已得到图的，取回那一笔。
            taken = line[line.index(last) + 1]
            alike = {**loads(self.store.fetch(taken["task_ref"])), "run_id": task.run_id, "grant_id": task.grant_id} == dump(task)
            if alike and taken is tip and (busy or self._pictured(tip)):
                return tip
            raise Refused("CONFLICT", f"{again.predecessor} 已经由运行 {taken['run_id']} 接着执行过，请以 {tip['request_id']} 为前序")
        if last["run_id"] != run["run_id"] and busy:
            raise Refused("CONFLICT", self._stuck(busy))
        return None

    @staticmethod
    def _stuck(row) -> str:
        return (
            f"运行 {row['run_id']} 的 {row['request_id']} 已为这张图发出，还没有核实停止（{row['state']}），不能另发。"
            "执行 resume 会先对账，核实停止且没有图之后才能接着补")

    def _settle_others(self, run, position: str | None = None) -> None:
        """同一张图由别的运行发出、还没有核实结束的，先对账。只查询和登记结论，不替它重发，也不替它取消。

        那个运行正在推进时不打扰，仍按在途处理。
        """
        with self.store.read() as db:
            rows = [row for row in self._shared(db, run, position) if row["running"]]
        for row in rows:
            if row["request_id"] in self._sending:
                continue
            with self._leading(row["run_id"], 0) as leading:
                if leading:
                    try:
                        self._recover(self._run(row["run_id"]), row["request_id"], resend=False)
                    except Refused:
                        pass

    @staticmethod
    def _own(db, run_id: str, position: str) -> list:
        return db.execute("SELECT * FROM requests WHERE run_id = ? AND position = ? ORDER BY rowid", (run_id, position)).fetchall()

    def _user_only(self, run, by: str) -> None:
        if by != run["operator"]:
            raise Refused("DENIED", "只有本次授权的操作者可以作此决定")

    def _bind(self, run, task: ExecutionTask) -> None:
        """H01：核任务与运行、授权、计划来源一致。"""
        grant = parse(Grant, loads(run["grant_body"]))
        if (task.project, task.operator, task.grant_id) != (run["project"], run["operator"], grant.id):
            raise Refused("DENIED", "任务的项目、操作者或授权与运行登记不一致")
        if task.use not in USES:
            raise Refused("UNSUPPORTED", f"本版不支持用途 {task.use}")
        if task.executor != self.executor.name:
            raise Refused("UNSUPPORTED", f"当前没有接入执行端 {task.executor}")
        if task.use not in grant.uses:
            raise Refused("DENIED", f"授权 {grant.id} 不含用途 {task.use}")
        if "calls" in task.cost:
            raise Refused("INVALID_INPUT", "calls 由 Harness 计入，不在 cost 中填写")
        if not task.returns.items:
            raise Refused("INVALID_INPUT", "返回约定至少为 1 项")
        self._bind_images(task)
        if "/" in task.task_id + task.slot:
            raise Refused("INVALID_INPUT", "任务 ID 和输出位置不能含 /")
        if run["kind"] == "standalone":
            if task.source or task.use in SUBJECTS:
                raise Refused("INVALID_INPUT", "独用运行的任务不应带搜索关联")
            return
        if task.use in SUBJECTS:
            kind, images = SUBJECTS[task.use]
            if task.source or task.task_id not in self.recorded(run["run_id"], kind):
                raise Refused("INVALID_INPUT", f"用途 {task.use} 的任务 ID 应是本次运行已登记的 {kind}，且不带计划关联")
            if task.use == "preview" and task.version != task.task_id:
                raise Refused("INVALID_INPUT", "预览图的任务 ID 和版本应是同一个候选版本")
            if (task.returns.items, task.returns.images) != (1, images):
                raise Refused("INVALID_INPUT", f"用途 {task.use} 每次返回 1 项，带 {images} 张图")
            return
        if not task.source:
            raise Refused("INVALID_INPUT", "搜索运行的任务缺少计划关联，不能改按独用受理")
        if task.returns.items != 1:
            raise Refused("INVALID_INPUT", "搜索的每个输出位置只接纳一份方案")
        with self.store.read() as db:
            self._bind_plan(db, run, task)

    def _bind_plan(self, db, run, task: ExecutionTask) -> None:
        """任务须是它所占机会现行的那一项。登记、重发和执行端收下时，都在写事务里核。"""
        plan, ref = self._current(db, run["run_id"]) or (None, None)
        if ref is None or ref != task.source.plan_ref:
            raise Refused("INVALID_INPUT", "任务引用的计划不是本次运行已保存的计划")
        wanted = (task.source.batch, task.source.opportunity, task.task_id, task.source.task_ref)
        row = next((r for r in plan.rows if (r.batch, r.opportunity, r.task_id, r.task_ref) == wanted), None)
        if not row:
            raise Refused("INVALID_INPUT", "任务与计划中该机会的 TaskSpec 或版本不一致")
        outputs = next(t.outputs for t in plan.tasks if t.id == task.task_id)
        if task.slot not in {f"s{i}" for i in range(1, outputs + 1)}:
            raise Refused("INVALID_INPUT", f"输出位置 {task.slot} 超出该行的 {outputs} 份上限")

    def _bind_images(self, task: ExecutionTask) -> None:
        """核收图和出图是否在执行端能力、用途和额度之内。做不到就拒绝，不改按文字任务执行。"""
        if not task.images and not task.returns.images:
            return
        if task.returns.images > 1:
            raise Refused("UNSUPPORTED", "每项最多返回一张图，多个视图请分成多项或多个请求")
        limits, wanted = self.executor.capabilities.images, task.returns.items * task.returns.images
        if not limits:
            raise Refused("UNSUPPORTED", f"执行端 {self.executor.name} 不能收图或出图")
        if wanted and task.use not in ("image_task", "preview", "probe"):
            raise Refused("INVALID_INPUT", f"用途 {task.use} 不出图，要出图须用 image_task、preview 或 probe 并取得授权")
        if task.cost.get("images", 0) < wanted:
            raise Refused("INVALID_INPUT", f"约定出图 {wanted} 张，cost 里的 images 不能少于这个数")
        most = limits.references if wanted else limits.inputs
        if len(task.images) > most:
            raise Refused("UNSUPPORTED", f"执行端一次最多收 {most} 张图，任务带了 {len(task.images)} 张")
        self._outbound_images(task)

    def _outbound_images(self, task: ExecutionTask) -> tuple[OutboundImage, ...]:
        """逐张核对登记的版本、校验值、尺寸和原件，按任务写明的次序交给执行端。"""
        found, limits = [], self.executor.capabilities.images
        for number, image in enumerate(task.images, 1):
            name = f"第 {number} 张图 {image.source} 版本 {image.version}"
            known = self.recall("image", canonical([image.source, image.version]))
            if not known:
                raise Refused("DENIED", f"{name} 没有在本项目登记")
            if (known["ref"], known["media_type"]) != (image.ref, image.media_type):
                raise Refused("INVALID_INPUT", f"{name} 与登记的文件不符")
            if max(known["width"], known["height"]) > limits.edge or known["width"] * known["height"] > limits.pixels:
                raise Refused("UNSUPPORTED", f"{name} 为 {known['width']}×{known['height']}，超过执行端能原样接收的大小，请缩小后登记为新版本")
            try:
                self.store.fetch_bytes(image.ref)
            except OSError as error:
                raise Refused("INVALID_INPUT", (
                    f"{name} 的原件无法读回（{error.strerror or error}）。没有发出，也不占次数。把这张图放回数据目录的 originals/{image.ref}，"
                    "或从备份恢复，再做就会接着发"))
            found.append(OutboundImage(image.ref, image.media_type, str(self.store.originals / image.ref)))
        return tuple(found)

    def _keep_images(self, receipt: Receipt) -> list[dict]:
        """先把返回的每张图存成原件再核验。坏图也留下原件，写明原因。读不到的只记原因。"""
        kept = []
        for number, image in enumerate(receipt.images, 1):
            entry = {"item": image.item}
            try:
                data = Path(image.path).read_bytes()
                entry["ref"] = self.store.keep(data)
                entry.update(inspect(data))
            except OSError as error:
                entry["reason"] = f"第 {number} 张返回图读不到：{error.strerror or error}"
            except ContractError as error:
                entry["reason"] = f"第 {number} 张返回图不可用：{error}"
            kept.append(entry)
        return kept

    def _mine(self, row) -> bool:
        """这笔请求是否由当前接入的执行端负责。"""
        return loads(self.store.fetch(row["task_ref"]))["executor"] == self.executor.name

    def _authorize(self, db, run, position: str) -> None:
        """H02：撤权优先于一切快照，授权到期即失效。"""
        revoked = db.execute(
            "SELECT basis FROM revocations WHERE run_id = ? AND position IN ('', ?) ORDER BY position DESC", (run["run_id"], position)
        ).fetchone()
        if revoked:
            raise Refused("DENIED", revoked["basis"] if position in self._continued(db, run["run_id"]) else f"已撤权：{revoked['basis']}")
        if self._remaining(db, run) <= 0:
            raise Refused("DENIED", "授权已到期")

    def _remaining(self, db, run) -> float:
        return self._expires(db, run) - self.clock()

    @staticmethod
    def _expires(db, run) -> float:
        """授权到期的时刻，从该授权首次登记起算。"""
        since = db.execute(
            "SELECT MIN(opened_at) FROM runs WHERE project = ? AND grant_id = ?", (run["project"], run["grant_id"])
        ).fetchone()[0]
        return since + loads(run["grant_body"])["valid_s"]

    @staticmethod
    def _increases(db, run) -> list:
        """同一授权下登记过的全部增额，不论从哪个运行提交。"""
        return db.execute(
            "SELECT c.key, c.ref FROM records c JOIN runs r USING (run_id) WHERE r.project = ? AND r.grant_id = ? AND c.kind = 'increase'",
            (run["project"], run["grant_id"]),
        ).fetchall()

    def _occupying(self, db, run) -> list:
        """占着并发的执行：本授权下尚未结束的，加上本项目其他授权下查不清的、要求停止而未确认的。后两种不因换授权而不算。"""
        return db.execute(
            "SELECT q.request_id, q.run_id, q.stopping OR q.state IN ('unknown', 'unresolved', 'abandoned') AS stuck"
            " FROM requests q JOIN runs r USING (run_id) WHERE r.project = ? AND q.running AND (r.grant_id = ? OR stuck)"
            " ORDER BY q.rowid",
            (run["project"], run["grant_id"]),
        ).fetchall()

    def _limits(self, db, run) -> dict[str, int]:
        """本授权的上限加增额。"""
        most = dict(loads(run["grant_body"])["limits"])
        for row in self._increases(db, run):
            for name, amount in loads(self.store.fetch(row["ref"]))["add"].items():
                most[name] = most.get(name, 0) + amount
        return most

    def _balance(self, db, run) -> dict[str, int]:
        """本授权的上限加增额，减去占用。图片张数减项目累计，其余只减本授权下的。"""
        left = self._limits(db, run)
        for row in db.execute(
            "SELECT q.hold, r.grant_id = ? AS mine, COUNT(*) AS times FROM requests q JOIN runs r USING (run_id) WHERE r.project = ? GROUP BY q.hold, mine",
            (run["grant_id"], run["project"]),
        ).fetchall():
            for name, amount in loads(row["hold"]).items():
                if row["mine"] or (name == "images" and name in left):
                    left[name] = left.get(name, 0) - amount * row["times"]
        return left

    def _afford(self, db, run, position: str, need: dict[str, int], decided: bool = False, leave: dict[str, int] | None = None, seen: tuple | None = None) -> None:
        """H05、H09：该位置的执行次数、各项资源和并发都够，也过了限流要等的时间，才放行。同一张图跨运行合计次数。次数用尽后凭用户决定可再执行。要用到的资源还得留下 leave。

        seen 是同一次读取里已经查出的（这个位置的各笔，余量，占着并发的），列整个运行时用，不逐个位置重查。
        """
        rows = seen[0] if seen else self._line([*self._own(db, run["run_id"], position), *self._shared(db, run, position)], run["run_id"])
        if not decided and sum(row["attempts"] for row in rows) >= MOST_SENDS:
            raise Refused("LIMIT", f"该位置已执行 {MOST_SENDS} 次，再要执行须由用户决定")
        if (until := self._cooling(db, rows)) > self.clock():
            raise Refused("LIMIT", f"执行端暂时限流，约 {max(round(until - self.clock()), 1)} 秒后再执行 resume，现在不重发，也不占次数")
        left, leave = seen[1] if seen else self._balance(db, run), leave or {}
        short = [
            f"{name} 需要 {amount}，{f'另须留下 {leave[name]}，' if leave.get(name) else ''}{UNSET if name == 'images' and name not in left else f'可用 {left.get(name, 0)}'}"
            for name, amount in need.items() if amount + (leave.get(name, 0) if amount else 0) > left.get(name, 0)]
        if short:
            raise Refused("LIMIT", "余量不足：" + "；".join(short))
        most = loads(run["grant_body"])["concurrency"]
        busy = seen[2] if seen else self._occupying(db, run)
        if len(busy) >= most:
            stuck = "、".join(f"{row['request_id']}（运行 {row['run_id']}）" for row in busy if row["stuck"])
            way = f"。其中结果不明或未确认停止的有 {stuck}，对它所在的运行执行 resume，核实已停止就会让出" if stuck else "，须先等它结束"
            raise Refused("LIMIT", f"尚未核实结束的执行已达并发上限 {most}{way}")

    @staticmethod
    def _cooling(db, rows) -> float:
        """这个位置因执行端限流要等到什么时候。没有限流就是 0。"""
        limited = [row["request_id"] for row in rows if row["state"] == "not_accepted"]
        found = [db.execute("SELECT json_extract(body, '$.until') FROM events WHERE request_id = ? AND kind = 'not_accepted' ORDER BY seq DESC LIMIT 1", (name,)).fetchone()[0]
                 for name in limited]
        return max((until for until in found if until), default=0)

    def _barred(self, db, run, position: str, need: dict[str, int] | None, leave: dict[str, int] | None = None, seen: tuple | None = None) -> str | None:
        """此刻在该位置上再派发一次会被拒绝的原因。need 为 None 时只核授权。seen 见 _afford。"""
        try:
            self._authorize(db, run, position)
            if need is not None:
                self._afford(db, run, position, need, leave=leave, seen=seen)
        except Refused as refusal:
            return refusal.reason

    # ---- 登记与发送 ----

    def _execute(
        self, run, task: ExecutionTask, again: Reexecution | None, decision: Decision | None, leading: bool = True,
        leave: dict[str, int] | None = None, still=None, resend: bool = False,
    ) -> dict:
        self._bind(run, task)
        text = assemble(task)
        task_ref, sent_ref = self.store.keep(canonical(task)), self.store.keep(text)
        place = f"{task.source.batch}/{task.source.opportunity}" if task.source else task.task_id
        position = f"{place}/{task.slot}"
        predecessor = again.predecessor if again else None
        request_id = "R-" + digest([self.project, task.run_id, position, predecessor])[:24]
        need = {"calls": 1, **task.cost}
        with self._turn(request_id):
            with self.store.write() as db:
                old = self._row(db, request_id)
                if old and old["task_ref"] != task_ref:
                    raise Refused("CONFLICT", f"请求 {request_id} 已登记过不同的内容或版本")
                if not old and task.use == "preview" and (known := self._claim(db, run, position, task, again)):
                    return self._view(run, known["request_id"])
                resend = resend and bool(old) and old["state"] in ("reserved", "not_accepted") and not self._followed(db, request_id)
                if not old or resend:
                    if not leading:
                        raise Refused("CONFLICT", f"运行 {run['run_id']} 正由另一会话推进，请等它结束后再试")
                    self._authorize(db, run, position)
                    if task.source:
                        self._bind_plan(db, run, task)
                    if still:
                        still()
                if resend:
                    self._retry(db, run, old, leave)
                if not old:
                    moved = bool(again) and self._may_follow(db, run, position, task, again, decision)
                    self._afford(db, run, position, need, moved or decision is not None, leave)
                    db.execute(
                        "INSERT INTO requests (request_id, run_id, position, predecessor, reason, task_ref, sent_ref,"
                        " state, need, hold) VALUES (?, ?, ?, ?, ?, ?, ?, 'reserved', ?, ?)",
                        (request_id, run["run_id"], position, predecessor, again and again.reason, task_ref, sent_ref,
                         canonical(need), canonical(need)),
                    )
                    if decision:
                        event(db, run["run_id"], predecessor, "decision", decision, self.clock())
                    event(db, run["run_id"], request_id, "reserved",
                          {"position": position, "again": again, "task": task_ref, "need": need}, self.clock())
            if not old or resend:
                self._dispatch(run, request_id, still)
        return self._view(run, request_id)

    @staticmethod
    def _followed(db, request_id: str) -> bool:
        """已经有别的请求以这一笔为前序。"""
        return bool(db.execute("SELECT 1 FROM requests WHERE predecessor = ?", (request_id,)).fetchone())

    def _retry(self, db, run, row, leave: dict[str, int] | None = None) -> None:
        """确认没有被受理的，沿用原身份重新登记，等着发出。已登记未发的用的就是原来那一份占用。"""
        if row["state"] == "reserved":
            return
        self._authorize(db, run, row["position"])
        need = loads(row["need"])
        self._afford(db, run, row["position"], need, leave=leave)
        db.execute("UPDATE requests SET settled = NULL WHERE request_id = ?", (row["request_id"],))
        self._set(db, row, "reserved", "确认未受理，沿用原身份重试", hold=canonical({**need, "calls": row["attempts"] + 1}), running=1)

    def _may_follow(
        self, db, run, position: str, task: ExecutionTask, again: Reexecution, decision: Decision | None
    ) -> bool:
        """H09：再执行须以同一位置上已结束的一笔为前序，且每笔只能被接续一次。

        返回是否只是换了任务或内容：前序从未被收下，这个位置现在改发别的。这是头一次发，不算重发，不用请用户决定。
        """
        last = self._row(db, again.predecessor)
        if last and task.use == "preview" and last["run_id"] != run["run_id"]:
            if last["request_id"] not in {row["request_id"] for row in self._shared(db, run, position)}:
                raise Refused("INVALID_INPUT", "前序请求不是同一张图的")
            if task.returns != self._returns(db, last, again.reason):
                raise Refused("INVALID_INPUT", "再执行须沿用原返回约定")
            return False
        if not last or (last["run_id"], last["position"]) != (run["run_id"], position):
            raise Refused("INVALID_INPUT", "前序请求不在同一运行的同一位置")
        if last["state"] in IN_FLIGHT:
            raise Refused("CONFLICT", "前序结果不明或仍在途，先用 resume 对账")
        if last["state"] in ("cancelled", "abandoned"):
            raise Refused("CONFLICT", f"前序状态为 {last['state']}，不能再执行")
        untaken = self._taken(db, last) is False
        if again.reason == "changed" and not untaken:
            raise Refused("CONFLICT", "前序可能已经被收下，不能按没有发过改换内容")
        moved = untaken and (again.reason == "changed" or loads(self.store.fetch(last["task_ref"]))["task_id"] != task.task_id)
        if last["state"] == "not_accepted" and not (decision or moved):
            raise Refused("CONFLICT", "前序确认未受理，用 resume 沿用原身份重试，次数用尽后由用户决定")
        if last["state"] == "unresolved" and not decision:
            raise Refused("LIMIT", "结果不明已到截止，须由用户决定放弃，或接受可能重复扣费后再执行一次")
        if again.reason == "fill_gap":
            if last["visibility"] == "mismatch":
                raise Refused("CONFLICT", "前序送达不符，原返已作废，应按 packaging_error 整份再执行")
            if last["state"] == "received":
                raise Refused("CONFLICT", "前序没有缺项")
        returns = self._returns(db, last, again.reason)
        if task.returns != returns:
            raise Refused("INVALID_INPUT", f"再执行须沿用原返回约定：{returns.items} 项，每项含 {'、'.join(returns.fields)}")
        return moved

    def _dispatch(self, run, request_id: str, still=None) -> None:
        """先读齐要带的图，读不到就按没有受理结束，不占着名额。发送前再核一次授权，再把状态改为已发出，然后发送并等到完成或超时。still 见 submit。"""
        row, stamp = self._rows(run, request_id)[0], self._stamp()
        task = parse(ExecutionTask, loads(self.store.fetch(row["task_ref"])))
        try:
            pictures = self._outbound_images(task)
        except Refused as refusal:
            # 发出之前就读不到图：没有受理，让出占用。放回原件后沿用原来的身份再发。
            with self.store.write() as db:
                row = self._row(db, request_id)
                if row["state"] == "reserved":
                    self._end(db, row, "not_accepted", refusal.reason)
            raise
        outbound = Outbound(request_id, self.store.fetch(row["sent_ref"]), task.returns, pictures)
        with self.store.write() as db:
            row = self._row(db, request_id)
            if row["state"] != "reserved":
                return
            try:
                self._authorize(db, run, row["position"])
            except Refused as refusal:
                self._end(db, row, "cancelled", refusal.reason)
                return
            expires = self.clock() + self._remaining(db, run)
            db.execute("UPDATE requests SET attempts = attempts + 1 WHERE request_id = ?", (request_id,))
            self._set(
                db, row, "sent", None, attempt=row["attempts"] + 1, sent_ref=row["sent_ref"],
                capabilities=self.executor.capabilities, delivery="pending", runtime=stamp,
            )
        failure: list[Exception] = []
        barred: list[Refused] = []
        lease = self.store.lease(run["run_id"])

        @contextmanager
        def accepting():
            """先登记开始送达，再在一个写事务里核授权、单次截止、现行任务和 still，由执行端收下，记下实际受理时刻。"""
            with self.store.write() as db:
                event(db, run["run_id"], request_id, "delivering", {}, self.clock())
            with self.store.write() as db:
                try:
                    self._authorize(db, run, row["position"])
                    if time.monotonic() >= deadline:
                        raise Refused("DENIED", "等待已到时，未被收下")
                    try:
                        if task.source:
                            self._bind_plan(db, run, task)
                        if still:
                            still()
                    except Exception as error:
                        raise Refused("CONFLICT", f"执行端收下之前，该不该做已经变了：{error}")
                except Refused as refusal:
                    barred.append(refusal)
                    raise
                yield
                late = time.monotonic() >= deadline
                event(db, run["run_id"], request_id, "accepted", {"late": late}, self.clock())

        def work():
            try:
                self._receive(request_id, self.executor.send(outbound, timeout, accepting))
            except Exception as error:
                if barred:
                    with self.store.write() as db:
                        event(db, run["run_id"], request_id, "untaken", {"note": barred[0].reason}, self.clock())
                    # 授权和时限不会再放行，任务或依据变了的还可以按现在的重新决定。
                    outcome = "not_accepted" if barred[0].status == "CONFLICT" else "cancelled"
                    self._receive(request_id, Receipt(outcome, reason=barred[0].reason))
                else:
                    failure.append(error)
            finally:
                self._sending.discard(request_id)
                lease.release()

        # 执行端没有返回之前，这个会话不交出推进权。
        lease.acquire(0)
        self._sending.add(request_id)
        timeout = max(min(loads(run["grant_body"])["request_timeout_s"], expires - self.clock()), 0)
        deadline = time.monotonic() + timeout
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(timeout)
        if worker.is_alive():
            if not self._halt(request_id, f"超过 {timeout:g} 秒，执行端已确认停止"):
                self._unknown(run, request_id, f"等待超过 {timeout:g} 秒，执行端未确认停止")
        elif failure:
            self._unknown(run, request_id, f"没有取得可确认的回执：{failure[0]}")
        elif barred and barred[0].status == "CONFLICT":
            raise barred[0]

    # ---- 回执、对账与结算 ----

    def _set(
        self, db, row, state: str, note: str | None, hold=None, settled=None, running=None, **detail
    ) -> None:
        db.execute(
            "UPDATE requests SET state = ?, note = ?, hold = COALESCE(?, hold), settled = COALESCE(?, settled),"
            " running = COALESCE(?, running) WHERE request_id = ?",
            (state, note, hold, settled, running, row["request_id"]),
        )
        event(db, row["run_id"], row["request_id"], state, {"note": note, **dump(detail)}, self.clock())

    def _end(self, db, row, state: str, note: str | None, free: bool = True, **detail) -> None:
        """核实没有执行或已经停止：让出并发，已发送的次数不退。不计费的释放资源，费用不清楚的按预留上界计。"""
        spent = canonical({"calls": row["attempts"]}) if free else row["hold"]
        if row["state"] == "reserved":
            event(db, row["run_id"], row["request_id"], "untaken", {"note": note}, self.clock())
        self._set(db, row, state, note, hold=spent, settled=spent, running=0, **detail)

    def _halt(self, request_id: str, note: str) -> bool:
        """请执行端停止一笔尚未核实结束的执行，返回是否确认停止。

        先登记再请求：取消可能已在执行端生效而结论没有传回，此后不能再用这个身份重试。
        """
        if not self.executor.capabilities.cancel:
            return False
        with self.store.write() as db:
            row = self._row(db, request_id)
            if not row["running"]:
                return True
            if not self._mine(row):
                return False
            db.execute("UPDATE requests SET stopping = 1 WHERE request_id = ?", (request_id,))
        try:
            receipt = parse(Receipt | None, self.executor.cancel(request_id))
        except Exception:
            receipt = None
        if not receipt or receipt.outcome not in ("cancelled", "stopped"):
            return False
        self._receive(request_id, receipt, note)
        return True

    def _stopped(self, db, row, note: str | None, free: bool) -> None:
        """已确认停止。无论由超时、撤权、用户决定还是执行端回报得知，结论都一样。"""
        if not row["running"]:
            return
        state = row["state"] if row["state"] in CLOSED else "failed"
        if state != "abandoned":
            try:
                self._authorize(db, self._run(row["run_id"]), row["position"])
            except Refused:
                state = "cancelled"
        self._end(db, row, state, note if free else f"{note or '执行端已确认停止'}。没有结果，费用按预留上界计", free)

    def _unknown(self, run, request_id: str, why: str) -> None:
        with self.store.write() as db:
            row = self._row(db, request_id)
            if row["state"] == "sent":
                until = self.clock() + loads(run["grant_body"])["reconcile_s"]
                db.execute("UPDATE requests SET reconcile_by = ? WHERE request_id = ?", (until, request_id))
                self._set(db, row, "unknown", why)

    def _receive(self, request_id: str, receipt: Receipt, note: str | None = None) -> None:
        """先存原返再拆分和结算。停位或放弃之后才到的，只留证据并更正费用。note 是主动要求停止的原因。"""
        receipt = parse(Receipt, receipt)
        raw_ref, images = None if receipt.raw is None else self.store.keep(receipt.raw), self._keep_images(receipt)
        early = receipt.outcome == "cancelled" and self._undelivered(request_id)
        with self.store.write() as db:
            row = self._row(db, request_id)
            if not row["running"]:
                return
            if early:
                event(db, row["run_id"], request_id, "untaken", {"note": note or receipt.reason}, self.clock())
            task = parse(ExecutionTask, loads(self.store.fetch(row["task_ref"])))
            if images and receipt.outcome == "stopped":
                # 停止之前已经出好的图留作证据。费用按预留上界计，实际收到的图更多时按收到的计。
                hold = loads(row["hold"])
                hold["images"] = max(hold.get("images", 0), kept(images))
                db.execute("UPDATE requests SET result = ?, hold = ? WHERE request_id = ?",
                           (canonical(split(None, task.returns, None, images)), canonical(hold), request_id))
                row = self._row(db, request_id)
            late = row["state"] in CLOSED
            if receipt.outcome in ("cancelled", "stopped") or (receipt.outcome == "not_accepted" and row["stopping"]):
                self._stopped(db, row, note or receipt.reason, receipt.outcome != "stopped")
                return
            if receipt.outcome == "not_accepted":
                wait = min(WAIT_S * 2 ** (row["attempts"] - 1), MOST_WAIT_S) * random.uniform(0.5, 1) if receipt.limited and not late else 0
                self._end(db, row, row["state"] if late else "not_accepted", receipt.reason, **({"until": self.clock() + wait} if wait else {}))
                return
            need = loads(row["need"])
            # 没有报告的资源按预留上界结算。已经受理的图片按预留和真正存下的里多的计：少收不退，没有出成或存不下的不加。执行端报了几张照留在 usage。
            actual = {**need, **(receipt.usage or {}), "calls": row["attempts"]}
            actual.pop("images", None)
            if drawn := max(need.get("images", 0), kept(images)):
                actual["images"] = drawn
            result = split(
                receipt.raw if receipt.outcome == "completed" else None, task.returns, content if task.source else None, images)
            state = "failed" if receipt.outcome == "failed" else "partial" if result["missing"] else "received"
            visibility = self._visibility(row, task, receipt)
            db.execute(
                "UPDATE requests SET raw_ref = ?, visibility = ?, result = ?, metered = ? WHERE request_id = ?",
                (raw_ref, visibility, canonical(result), canonical(receipt.metered or {}), request_id),
            )
            settled = canonical(actual)
            self._set(
                db, row, row["state"] if late else state,
                "停位或决定之后才到的结果，只用于对账，不采用" if late else receipt.reason, settled, settled, 0,
                raw=raw_ref, visibility=visibility, usage=receipt.usage, metered=receipt.metered,
                **({"received_images": receipt.received_images} if task.images else {}),
                over={k: v for k, v in actual.items() if k != "calls" and v > need.get(k, 0)}, **({"host": receipt.host} if receipt.host else {}),
            )

    @staticmethod
    def _visibility(row, task: ExecutionTask, receipt: Receipt) -> str:
        """执行端收到的文字和每张图是否与实发一致，包括次序。有一处不符即不符，有一处不能核实即未知。"""
        pairs = [(receipt.received_digest or None, row["sent_ref"])]
        if task.images:
            pairs.append((receipt.received_images, tuple(image.ref for image in task.images)))
        if any(got is not None and got != sent for got, sent in pairs):
            return "mismatch"
        return "unknown" if any(got is None for got, _ in pairs) else "confirmed"

    def _undelivered(self, request_id: str) -> bool:
        """最近一次发送是否还没有开始送达。旧版的发送没有 delivery 标记，不作结论。"""
        with self.store.read() as db:
            last = db.execute(
                "SELECT kind FROM events WHERE request_id = ? AND (kind = 'delivering' OR"
                " kind = 'sent' AND json_extract(body, '$.delivery') = 'pending') ORDER BY seq DESC LIMIT 1",
                (request_id,),
            ).fetchone()
        return bool(last) and last["kind"] == "sent"

    def _lookup(self, request_id: str, sending: bool) -> None:
        if not self.executor.capabilities.lookup:
            return
        try:
            receipt = parse(Receipt | None, self.executor.lookup(request_id))
        except Exception:
            return
        # 发送还没有返回时，查无此请求可能只是尚未到达。
        if receipt and not (sending and receipt.outcome == "not_accepted"):
            self._receive(request_id, receipt)

    def _recover(self, run, request_id: str, resend: bool = True, still=None) -> None:
        """H08：按已提交状态恢复一笔请求。发不发有条件的只对账，登记了还没发的退回未受理，让出占用。resend 为假时一律只对账。

        推进权在手，且本会话没有等着执行端返回，就说明没有别人在处理它。
        """
        with self._turn(request_id):
            row = self._rows(run, request_id)[0]
            mine = not (row["running"] or row["state"] == "not_accepted") or self._mine(row)
            sending = request_id in self._sending
            if row["running"] and row["state"] != "reserved":
                if not sending and self._undelivered(request_id):
                    self._receive(request_id, Receipt("not_accepted", reason="发送方在交给执行端之前中断，从未受理"))
                else:
                    if not sending:
                        self._unknown(run, request_id, "执行进程已中断，没有回执")
                    if mine:
                        self._lookup(request_id, sending)
            # 对账可能刚查明从未受理，所以要不要重发按对账之后的状态定。
            row = self._rows(run, request_id)[0]
            idle = row["state"] in ("reserved", "not_accepted") and (not resend or self._needless(run, row))
            with self.store.write() as db:
                row = self._row(db, request_id)
                if idle and row["state"] == "reserved":
                    self._end(db, row, "not_accepted", "还没有发出就中断，从未受理")
                    row = self._row(db, request_id)
                ready = row["state"] == "reserved"
                if row["state"] == "unknown" and self.clock() >= row["reconcile_by"]:
                    self._set(db, row, "unresolved", "到截止仍查不清，按预留上界计费，等用户决定", settled=row["hold"])
                retry = row["state"] == "not_accepted" and not idle and not self._followed(db, request_id)
                waiting = row["running"] or retry
                if retry and mine:
                    if still:
                        still()
                    self._retry(db, run, row)
                    ready = True
            # 截止停位是本地的事，不依赖执行端。需要执行端的，只找任务指定的那一个。
            if waiting and not mine:
                raise Refused("UNSUPPORTED", f"该请求由其他执行端负责，当前接入的是 {self.executor.name}，没有向它查询或发送")
            if ready:
                self._dispatch(run, request_id, still)

    def _needless(self, run, row) -> bool:
        """没有发出或没有被受理的，resume 是否不该自行重发：发不发有条件的，和方案已经换掉的预览图。"""
        with self.store.read() as db:
            if self._conditional(db, run["run_id"], row):
                return True
        task = loads(self.store.fetch(row["task_ref"]))
        return task["use"] == "preview" and task["task_id"] not in {item["id"] for item in self.candidates(run["run_id"])["candidates"]}

    def _decide(self, run, request_id: str, decision: Decision, still=None) -> dict:
        self._user_only(run, decision.by)
        row = self._rows(run, request_id)[0]
        if row["run_id"] != run["run_id"]:
            self._settle_others(run, row["position"])
            if decision.choice == "abandon":
                raise Refused("DENIED", f"请求 {request_id} 属于运行 {row['run_id']}，是否放弃由那次运行决定")
        elif row["state"] == "unresolved" and row["running"]:
            self._halt(request_id, "用户决定时，执行端已确认停止")
        if decision.choice == "abandon":
            with self.store.write() as db:
                row = self._row(db, request_id)
                state = row["state"]
                if state == "unresolved":
                    event(db, run["run_id"], request_id, "decision", decision, self.clock())
                    self._set(db, row, "abandoned", decision.basis)
                elif state not in ("abandoned", "cancelled"):
                    raise Refused("CONFLICT", f"请求状态为 {state}，只有结果不明已到截止的位置才需要决定放弃")
            return self._view(run, request_id)
        reason = self._next_reason(row)
        task = self.follow_up(run["run_id"], request_id, reason)
        return self._execute(run, task, Reexecution(request_id, reason), decision, still=still)

    @staticmethod
    def _next_reason(row) -> str:
        """以这一笔为前序再执行时的原因。补缺没有得到结果的，接着补缺，不重出已有的完整项。"""
        if row["visibility"] == "mismatch":
            return "packaging_error"
        if row["state"] == "partial" or (row["reason"] == "fill_gap" and row["state"] != "received"):
            return "fill_gap"
        return "user_request"

    # ---- 查询 ----

    def _view(self, run, request_id: str | None) -> dict:
        """同一时刻的完整视图，全部取自一次读取。同一张图由别的运行发出的请求也在其中，写明是哪次运行。"""
        with self.store.read() as db:
            rows = db.execute("SELECT * FROM requests WHERE run_id = ? ORDER BY rowid", (run["run_id"],)).fetchall()
            balance, most, continued = self._balance(db, run), self._limits(db, run).get("images"), self._continued(db, run["run_id"])
            records = db.execute("SELECT kind, key, ref FROM records WHERE run_id = ?", (run["run_id"],)).fetchall()
            revoked = db.execute(
                "SELECT position, decided_by, basis FROM revocations WHERE run_id = ?", (run["run_id"],)
            ).fetchall()
            expires = self._expires(db, run)
            counted = db.execute(
                "SELECT q.hold, COUNT(*) AS times, SUM((SELECT COUNT(*) FROM json_each(q.result, '$.images') WHERE json_extract(value, '$.ref') IS NOT NULL)) AS got FROM requests q JOIN runs r USING (run_id) WHERE r.project = ? GROUP BY q.hold",
                (run["project"],)).fetchall()
            used, got = sum(loads(row["hold"]).get("images", 0) * row["times"] for row in counted), sum(row["got"] or 0 for row in counted)
            started = db.execute("SELECT MIN(at) FROM events WHERE run_id = ? AND kind = 'reserved'", (run["run_id"],)).fetchone()[0]
            events = db.execute(
                "SELECT kind, body, at FROM events WHERE request_id = ? ORDER BY seq", (request_id,),
            ).fetchall()
            groups: dict[str, list] = {}
            for row in (*rows, *self._shared(db, run)):
                groups.setdefault(row["position"], []).append(row)
            rows = [row for found in groups.values() for row in found]
            # 只看一笔请求时，别的位置不用算。
            asked = {row["position"] for row in rows if request_id in (None, row["request_id"])}
            chains = {key: self._line(found, run["run_id"]) for key, found in groups.items() if key in asked}
            rows, busy = [row for row in rows if row["position"] in asked], self._occupying(db, run)
            adopted = {tuple(loads(row["key"])) for row in records if row["kind"] == "image"}
            # 已登记未发的和等用户决定的，占用还没有结算，只核授权。
            barred = {
                key: self._barred(db, run, key, None if chain[-1]["state"] in ("reserved", "unresolved") else loads(chain[-1]["need"]), seen=(chain, balance, busy))
                for key, chain in chains.items()
            }
            taken = {row["request_id"]: self._taken(db, row) for row in rows}
            open_ = {
                key for key, chain in chains.items()
                if chain[-1]["state"] in ("reserved", "not_accepted") and self._conditional(db, run["run_id"], chain[-1])}
        chosen = next((row for row in rows if row["request_id"] == request_id), None)
        if request_id and not chosen:
            raise Refused("NOT_FOUND", f"运行 {run['run_id']} 下没有请求 {request_id}")
        view = {
            "run_id": run["run_id"], "project": run["project"], "kind": run["kind"], "balance": balance, "started_at": started, "expires_at": expires,
            # 图片张数整个项目共用：已占用几张，实际收到并存下几张，本授权准许累计到几张，还能出几张。授权没有写明的后两样为空。
            "project_images": {"used": used, "received": got, "limit": most, "left": None if most is None else max(balance["images"], 0)},
            "revoked": [
                {"position": r["position"] or "整个运行", "by": r["decided_by"], "basis": r["basis"]} for r in revoked if r["position"] not in continued],
            "continued": [{"position": position, "run": name} for position, name in continued.items()],
        }
        if request_id is None:
            view["records"] = {f"{r['kind']}/{r['key']}": r["ref"] for r in records}
            view["positions"] = [
                self._position(position, chain, barred[position], taken, position in open_, run["run_id"], adopted) for position, chain in sorted(chains.items())]
            return view
        view["request"] = {
            **self._summary(chosen, taken),
            "task": loads(self.store.fetch(chosen["task_ref"])),
            "sent_text": self.store.fetch(chosen["sent_ref"]),
            "raw": chosen["raw_ref"] and self.store.fetch(chosen["raw_ref"]),
            "events": [{"kind": e["kind"], "at": e["at"], **loads(e["body"])} for e in events],
        }
        name = chosen["position"]
        view["position"] = self._position(name, chains[name], barred[name], taken, name in open_, run["run_id"], adopted)
        return view

    @staticmethod
    def _summary(row, taken: dict) -> dict:
        """taken 是执行端有没有收下，假是能证明从未收下，空是说不清。"""
        return {
            "request_id": row["request_id"], "run_id": row["run_id"], "position": row["position"], "state": row["state"],
            "predecessor": row["predecessor"], "reason": row["reason"], "attempts": row["attempts"], "taken": taken[row["request_id"]],
            "note": row["note"], "running": bool(row["running"]), "visibility": row["visibility"], "reserved": loads(row["need"]),
            "settled": loads(row["settled"]), "metered": loads(row["metered"]), "result": loads(row["result"]),
            "task_ref": row["task_ref"], "sent_ref": row["sent_ref"], "raw_ref": row["raw_ref"],
        }

    def _used(self, line: list, position: str, run_id: str, adopted: set) -> list:
        """这次运行看到这条的哪里为止。自己出过图的以自己最后一笔为准，否则以已经采用过的那张为准，都没有才看到最后。

        所以别的运行后来重出，不会换掉这里已经判断过的图。
        """
        own = [number for number, row in enumerate(line, 1) if row["run_id"] == run_id]
        known = [number for number, row in enumerate(line, 1) if self._pictured(row) and any(
            (f"{DRAWN}{position}", image["ref"][:16]) in adopted for image in loads(row["result"]).get("images", []) if "ref" in image)]
        for end in (own[-1:], known[-1:]):
            if end and any(map(self._pictured, line[:end[0]])):
                return line[:end[0]]
        return line

    def _position(self, position: str, line: list, barred: str | None, taken: dict, conditional: bool, run_id: str, adopted: set) -> dict:
        """采用哪些完整项：从最新一笔往前取。补缺放回前序所缺的位置，重出未得结果时仍用前序，
        送达不符或已按组包错误作废的原返不采用。lacking 是现在还缺几项。
        下一步需要派发而现在不能派发时，barred 写明原因，next 不再建议执行。
        同一张图由别的运行出过的，follow 写明可以接着哪一笔补缺，为空就是现在不能补或不用补。"""
        chain = self._used(line, position, run_id, adopted) if any(row["run_id"] != run_id for row in line) else line
        items, state = {}, chain[-1]["state"]
        for row in reversed(chain):
            if row["result"] and row["visibility"] != "mismatch" and row["state"] in ("received", "partial"):
                found = loads(row["result"])
                found["complete"] = [{"request_id": row["request_id"], **item} for item in found["complete"]]
                items = place(found, items)
            if row["reason"] == "packaging_error" or (items and row["reason"] != "fill_gap"):
                break
        latest = chain[-1]["request_id"]
        redo = f"以 {latest} 为前序再执行（{self._next_reason(chain[-1])}）"
        mismatch, task = chain[-1]["visibility"] == "mismatch", loads(self.store.fetch(chain[0]["task_ref"]))
        use = task["use"]
        if mismatch and state in ("received", "partial"):
            hint = f"执行端收到的内容与实发不符，原返保留但不采用，{redo}"
        else:
            hint = {
                "reserved": "尚未发出，resume 可继续",
                "sent": "执行中。若执行进程已中断，resume 会先对账",
                "partial": f"缺项可{redo}",
                "failed": f"可{redo}",
                "not_accepted": f"确认未受理，{'方案还在用时 ' if use == 'preview' else ''}resume 会沿用原身份重试",
                "unknown": "结果不明，resume 会先对账",
                "unresolved": "请用户决定：放弃，或接受可能重复扣费后再执行一次",
            }.get(state)
        if conditional:
            hint = UNTAKEN
        follow = None
        if (tip := line[-1])["run_id"] != run_id and not items:
            busy = next((row for row in line if row["running"] or row["state"] in IN_FLIGHT), None)
            reason = "packaging_error" if tip["visibility"] == "mismatch" else "fill_gap"
            follow = None if busy else {"predecessor": tip["request_id"], "reason": reason}
            hint = self._stuck(busy) if busy else f"运行 {tip['run_id']} 的 {tip['request_id']} 已停止，没有得到图，可以它为前序补一次"
            barred = None if busy else barred
        elif tip is not chain[-1]:
            hint = f"运行 {tip['run_id']} 后来重出过这张图，这里仍用原来的。要再改请以 {tip['request_id']} 为前序"
        elif state not in ("reserved", "partial", "failed", "not_accepted", "unresolved") and not (mismatch and state == "received"):
            barred = None
        if barred:
            hint = f"{'请用户决定是否放弃。' if state == 'unresolved' else ''}现在不能再执行：{barred}"
        return {
            "position": position, "use": use, "executor": task["executor"], "state": state, "conditional": conditional,
            "items": [items[slot] for slot in sorted(items)], "lacking": task["returns"]["items"] - len(items), "next": hint, "barred": barred,
            "running": [row["request_id"] for row in line if row["running"]],
            # 最新一笔自己收齐才算完成，沿用前序结果不算。
            "complete": state == "received" and not mismatch,
            "requests": [self._summary(row, taken) for row in line], "follow": follow,
        }
