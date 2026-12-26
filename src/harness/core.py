"""Harness 的四个入口：submit、query、resume、revoke，以及登记运行和来源记录。

每次外部调用都走同一条路：核输入与授权 → 同一事务内查重、核余额、预留、登记意图
→ 发送前再核一次授权 → 发送 → 原返先存成文件，再登记回执并结算。
"""

from __future__ import annotations

import functools
import threading
import time
from dataclasses import replace

from contracts.codec import ContractError, canonical, digest, dump, parse
from contracts.execution import (
    Decision, ExecutionTask, Executor, Grant, Outbound, Receipt, Reexecution,
)
from contracts.search import TaskPlan
from harness.packing import assemble
from harness.returns import split
from harness.store import Store, event, loads

# 本版支持的用途：构思、普通文字任务。预览、正式制作和发布一律返回 UNSUPPORTED。
USES = {"ideation", "text_task"}
IN_FLIGHT = ("reserved", "sent", "unknown")
# 同一位置首发之后，技术重试与再执行合计最多 2 次，再多由用户决定。
MOST_SENDS = 3


class Refused(Exception):
    """按契约拒绝。拒绝不产生新的派发。"""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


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

    return call


class Harness:
    """绑定一个操作者和一个项目。其他项目或操作者的运行一律查不到。"""

    def __init__(self, home, operator: str, project: str, executor: Executor, clock=time.time):
        self.operator, self.project, self.executor, self.clock = operator, project, executor, clock
        self.store = Store(home)

    def close(self) -> None:
        self.store.close()

    # ---- 登记运行与来源 ----

    def open_run(self, run_id: str, kind: str, grant) -> None:
        """登记运行及其授权。限额按授权 ID 累计，换运行 ID 不会得到新的额度。"""
        grant, run_id = parse(Grant, grant), parse(str, run_id, "运行 ID")
        if (grant.operator, grant.project) != (self.operator, self.project):
            raise Refused("DENIED", "授权不属于当前操作者和项目")
        if kind not in ("search", "standalone"):
            raise Refused("UNSUPPORTED", f"不支持的运行类型 {kind}")
        if "calls" not in grant.limits:
            raise Refused("INVALID_INPUT", "授权没有写明执行次数上限 calls")
        if not (grant.concurrency and grant.request_timeout_s and grant.valid_s):
            raise Refused("INVALID_INPUT", "授权的并发、单次时长和有效期都至少为 1")
        body = canonical(grant)
        with self.store.write() as db:
            old = db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if old:
                if (old["project"], old["operator"], old["kind"], old["grant_body"]) != (
                    self.project, self.operator, kind, body
                ):
                    raise Refused("CONFLICT", f"运行 {run_id} 已按不同的项目、类型或授权登记")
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
            event(db, run_id, None, "run_opened", {"kind": kind, "grant": grant.id}, now)

    def record(self, run_id: str, kind: str, key: str, content) -> str:
        """保存一份来源记录（委托、矩阵、判断、计划等）。同一键只写一次。"""
        self._run(run_id)
        ref = self.store.keep(canonical(content))
        with self.store.write() as db:
            old = db.execute(
                "SELECT ref FROM records WHERE run_id = ? AND kind = ? AND key = ?", (run_id, kind, key)
            ).fetchone()
            if old and old["ref"] != ref:
                raise Refused("CONFLICT", f"运行 {run_id} 已登记过不同内容的 {kind}/{key}")
            if not old:
                db.execute("INSERT INTO records VALUES (?, ?, ?, ?)", (run_id, kind, key, ref))
                event(db, run_id, None, "recorded", {"kind": kind, "key": key, "ref": ref}, self.clock())
        return ref

    def recorded(self, run_id: str, kind: str) -> dict:
        self._run(run_id)
        with self.store.read() as db:
            rows = db.execute("SELECT key, ref FROM records WHERE run_id = ? AND kind = ?", (run_id, kind)).fetchall()
        return {row["key"]: loads(self.store.fetch(row["ref"])) for row in rows}

    def balance(self, run_id: str) -> dict[str, int]:
        """授权范围内各项资源的可用余量。"""
        run = self._run(run_id)
        with self.store.read() as db:
            return self._balance(db, run)

    # ---- 四个入口 ----

    @entry
    def submit(self, task, again=None) -> dict:
        """执行一项任务，等到完成或超时才返回。重复提交返回原记录。

        补缺、修正组包和用户要求重出都经此入口，again 写明前序请求 ID。
        """
        task = parse(ExecutionTask, task)
        again = None if again is None else parse(Reexecution, again)
        run = self._run(task.run_id)
        self._bind(run, task)
        return self._execute(run, task, again, None)

    @entry
    def query(self, run_id: str, request_id: str | None = None) -> dict:
        """按运行 ID 查询，可选请求 ID 查看实发全文、原返和事件。不触发任何生成。"""
        return self._view(self._run(run_id), request_id)

    @entry
    def resume(self, run_id: str, request_id: str | None = None, decision=None) -> dict:
        """对账结果不明项，安全重试确认未受理项，继续已登记未发项。

        结果不明到截止仍查不清、或执行次数已用尽的位置，凭用户 decision 放弃或再执行一次。
        """
        run = self._run(run_id)
        if decision is not None:
            if request_id is None:
                raise Refused("INVALID_INPUT", "用户决定须指明请求 ID")
            return self._decide(run, request_id, parse(Decision, decision))
        refused = []
        for row in self._rows(run, request_id):
            try:
                self._recover(run, row)
            except Refused as refusal:
                refused.append({"request_id": row["request_id"], "status": refusal.status, "reason": refusal.reason})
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
            fresh = db.execute(
                "INSERT OR IGNORE INTO revocations VALUES (?, ?, ?, ?)", (run_id, position, by, basis)
            ).rowcount
            if fresh:
                event(db, run_id, request_id, "revoked", {"by": by, "basis": basis, "position": position}, self.clock())
                db.execute(
                    "UPDATE requests SET state = 'cancelled', hold = '{}', settled = '{}', note = '撤权时尚未发出'"
                    " WHERE run_id = ? AND state = 'reserved' AND ? IN ('', position)", (run_id, position),
                )
        for row in self._rows(run, None):
            if row["state"] in ("sent", "unknown") and position in ("", row["position"]):
                self._cancel(row)
        return self._view(run, None)

    def follow_up(self, run_id: str, request_id: str, reason: str) -> ExecutionTask:
        """取回原任务，供以它为前序再执行。补缺只要求所缺项数，其他原因要求该位置原定的全部项数。"""
        run = self._run(run_id)
        row = self._rows(run, request_id)[0]
        first = next(r for r in self._rows(run, None) if r["position"] == row["position"])
        task, original = (parse(ExecutionTask, loads(self.store.fetch(r["task_ref"]))) for r in (row, first))
        items = original.returns.items
        if reason == "fill_gap":
            items = loads(row["result"])["missing"] if row["state"] == "partial" else task.returns.items
        return replace(task, returns=replace(task.returns, items=items))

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
            raise Refused("NOT_FOUND", f"运行 {run['run_id']} 下没有请求 {request_id}")
        return rows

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
        if "/" in task.task_id + task.slot:
            raise Refused("INVALID_INPUT", "任务 ID 和输出位置不能含 /")
        if run["kind"] == "standalone":
            if task.source:
                raise Refused("INVALID_INPUT", "独用运行的任务不应带搜索关联")
            return
        if not task.source:
            raise Refused("INVALID_INPUT", "搜索运行的任务缺少计划关联，不能改按独用受理")
        with self.store.read() as db:
            saved = db.execute(
                "SELECT ref FROM records WHERE run_id = ? AND kind = 'plan'", (run["run_id"],)
            ).fetchone()
        if not saved or saved["ref"] != task.source.plan_ref:
            raise Refused("INVALID_INPUT", "任务引用的计划不是本次运行已保存的计划")
        plan = parse(TaskPlan, loads(self.store.fetch(saved["ref"])))
        wanted = (task.source.batch, task.source.opportunity, task.task_id, task.source.task_ref)
        if wanted not in {(r.batch, r.opportunity, r.task_id, r.task_ref) for r in plan.rows}:
            raise Refused("INVALID_INPUT", "任务与计划中该机会的 TaskSpec 或版本不一致")
        outputs = next(t.outputs for t in plan.tasks if t.id == task.task_id)
        if task.slot not in {f"s{i}" for i in range(1, outputs + 1)}:
            raise Refused("INVALID_INPUT", f"输出位置 {task.slot} 超出该行的 {outputs} 份上限")

    def _authorize(self, db, run, position: str) -> None:
        """H02：撤权优先于一切快照，授权到期即失效。"""
        revoked = db.execute(
            "SELECT basis FROM revocations WHERE run_id = ? AND position IN ('', ?)", (run["run_id"], position)
        ).fetchone()
        if revoked:
            raise Refused("DENIED", f"已撤权：{revoked['basis']}")
        if self._remaining(db, run) <= 0:
            raise Refused("DENIED", "授权已到期")

    def _remaining(self, db, run) -> float:
        """授权剩余秒数，从该授权首次登记起算。"""
        since = db.execute(
            "SELECT MIN(opened_at) FROM runs WHERE project = ? AND grant_id = ?", (run["project"], run["grant_id"])
        ).fetchone()[0]
        return since + loads(run["grant_body"])["valid_s"] - self.clock()

    def _granted(self, db, run) -> list:
        """同一授权下全部运行的请求。"""
        return db.execute(
            "SELECT q.state, q.hold FROM requests q JOIN runs r USING (run_id) WHERE r.project = ? AND r.grant_id = ?",
            (run["project"], run["grant_id"]),
        ).fetchall()

    def _balance(self, db, run) -> dict[str, int]:
        left = dict(loads(run["grant_body"])["limits"])
        for row in self._granted(db, run):
            for name, amount in loads(row["hold"]).items():
                left[name] = left.get(name, 0) - amount
        return left

    def _afford(self, db, run, need: dict[str, int]) -> None:
        """H05：次数、各项资源和并发都够才放行。"""
        left = self._balance(db, run)
        short = [f"{name} 需要 {amount}，可用 {left.get(name, 0)}" for name, amount in need.items() if amount > left.get(name, 0)]
        if short:
            raise Refused("LIMIT", "余量不足：" + "；".join(short))
        busy = sum(row["state"] in IN_FLIGHT for row in self._granted(db, run))
        most = loads(run["grant_body"])["concurrency"]
        if busy >= most:
            raise Refused("LIMIT", f"在途或结果不明的请求已达并发上限 {most}，先完成或对账")

    # ---- 登记与发送 ----

    def _execute(self, run, task: ExecutionTask, again: Reexecution | None, decision: Decision | None) -> dict:
        text = assemble(task)
        task_ref, sent_ref = self.store.keep(canonical(task)), self.store.keep(text)
        place = f"{task.source.batch}/{task.source.opportunity}" if task.source else task.task_id
        position = f"{place}/{task.slot}"
        predecessor = again.predecessor if again else None
        request_id = "R-" + digest([self.project, task.run_id, position, predecessor])[:24]
        need = {"calls": 1, **task.cost}
        with self.store.write() as db:
            old = db.execute("SELECT task_ref FROM requests WHERE request_id = ?", (request_id,)).fetchone()
            if old and old["task_ref"] != task_ref:
                raise Refused("CONFLICT", f"请求 {request_id} 已登记过不同的内容或版本")
            if not old:
                self._authorize(db, run, position)
                if again:
                    self._may_follow(db, run, position, again, decision)
                self._afford(db, run, need)
                db.execute(
                    "INSERT INTO requests (request_id, run_id, position, predecessor, reason, task_ref, sent_ref,"
                    " state, instance, need, hold) VALUES (?, ?, ?, ?, ?, ?, ?, 'reserved', ?, ?, ?)",
                    (request_id, run["run_id"], position, predecessor, again and again.reason, task_ref, sent_ref,
                     self.store.instance, canonical(need), canonical(need)),
                )
                if decision:
                    event(db, run["run_id"], predecessor, "decision", decision, self.clock())
                event(db, run["run_id"], request_id, "reserved",
                      {"position": position, "again": again, "task": task_ref, "need": need}, self.clock())
        if not old:
            self._dispatch(run, request_id)
        return self._view(run, request_id)

    def _may_follow(self, db, run, position: str, again: Reexecution, decision: Decision | None) -> None:
        """H09：再执行须以同一位置上已结束的一笔为前序，且每笔只能被接续一次。"""
        last = db.execute(
            "SELECT * FROM requests WHERE request_id = ? AND run_id = ?", (again.predecessor, run["run_id"])
        ).fetchone()
        if not last or last["position"] != position:
            raise Refused("INVALID_INPUT", "前序请求不在同一运行的同一位置")
        if last["state"] in IN_FLIGHT:
            raise Refused("CONFLICT", "前序结果不明或仍在途，先用 resume 对账")
        if last["state"] in ("not_accepted", "cancelled", "abandoned"):
            raise Refused("CONFLICT", f"前序状态为 {last['state']}，不能再执行")
        if again.reason == "fill_gap" and last["visibility"] == "mismatch":
            raise Refused("CONFLICT", "前序送达不符，原返已作废，应按 packaging_error 整份再执行")
        if again.reason == "fill_gap" and last["state"] == "received":
            raise Refused("CONFLICT", "前序没有缺项")
        if decision:
            return
        if last["state"] == "unresolved":
            raise Refused("LIMIT", "结果不明已到截止，须由用户决定放弃，或接受可能重复扣费后再执行一次")
        if self._sends(db, run, position) >= MOST_SENDS:
            raise Refused("LIMIT", f"该位置已执行 {MOST_SENDS} 次，再要执行须由用户决定")

    def _sends(self, db, run, position: str) -> int:
        return db.execute(
            "SELECT SUM(attempts) FROM requests WHERE run_id = ? AND position = ?", (run["run_id"], position)
        ).fetchone()[0] or 0

    def _dispatch(self, run, request_id: str) -> None:
        """发送前在事务内再核一次授权，再把状态改为已发出。只有改成功的一方可以发送。"""
        row = self._rows(run, request_id)[0]
        task = parse(ExecutionTask, loads(self.store.fetch(row["task_ref"])))
        outbound = Outbound(request_id, self.store.fetch(row["sent_ref"]), task.returns)
        with self.store.write() as db:
            state = db.execute("SELECT state FROM requests WHERE request_id = ?", (request_id,)).fetchone()["state"]
            if state != "reserved":
                return
            try:
                self._authorize(db, run, row["position"])
            except Refused as refusal:
                self._set(db, row, "cancelled", refusal.reason, hold="{}", settled="{}")
                return
            timeout = min(loads(run["grant_body"])["request_timeout_s"], self._remaining(db, run))
            db.execute(
                "UPDATE requests SET attempts = attempts + 1, instance = ? WHERE request_id = ?",
                (self.store.instance, request_id),
            )
            self._set(db, row, "sent", None, sent_ref=row["sent_ref"], capabilities=self.executor.capabilities)

        failure: list[Exception] = []

        def work():
            try:
                self._receive(run, request_id, self.executor.send(outbound, timeout))
            except Exception as error:
                failure.append(error)

        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(timeout)
        if failure:
            self._unknown(run, row, f"没有取得可确认的回执：{failure[0]}")
        elif worker.is_alive():
            self._unknown(run, row, f"等待超过 {timeout:g} 秒")

    # ---- 回执、对账与结算 ----

    def _set(self, db, row, state: str, note: str | None, hold=None, settled=None, **detail) -> None:
        db.execute(
            "UPDATE requests SET state = ?, note = ?, hold = COALESCE(?, hold), settled = COALESCE(?, settled)"
            " WHERE request_id = ?", (state, note, hold, settled, row["request_id"]),
        )
        event(db, row["run_id"], row["request_id"], state, {"note": note, **dump(detail)}, self.clock())

    def _unknown(self, run, row, why: str) -> None:
        with self.store.write() as db:
            changed = db.execute(
                "UPDATE requests SET reconcile_by = ? WHERE request_id = ? AND state = 'sent'",
                (self.clock() + loads(run["grant_body"])["reconcile_s"], row["request_id"]),
            ).rowcount
            if changed:
                self._set(db, row, "unknown", why)

    def _receive(self, run, request_id: str, receipt: Receipt) -> None:
        """先存原返再拆分和结算。已撤销、已放弃或已被再执行接替的，只留证据并更正费用。"""
        receipt = parse(Receipt, dump(receipt))
        raw_ref = None if receipt.raw is None else self.store.keep(receipt.raw)
        row = self._rows(run, request_id)[0]
        task = parse(ExecutionTask, loads(self.store.fetch(row["task_ref"])))
        need = loads(row["need"])
        accepted = receipt.outcome != "not_accepted"
        # 没有报告的资源按预留上界结算，执行次数固定按一次计。
        actual = {**need, **(receipt.usage or {}), "calls": 1} if accepted else {}
        with self.store.write() as db:
            row = db.execute("SELECT * FROM requests WHERE request_id = ?", (request_id,)).fetchone()
            if row["state"] in ("reserved", "received", "partial", "failed", "not_accepted"):
                return
            followed = db.execute("SELECT 1 FROM requests WHERE predecessor = ?", (request_id,)).fetchone()
            late = bool(followed) or row["state"] in ("cancelled", "abandoned")
            settled = canonical(actual)
            if not accepted:
                self._set(db, row, row["state"] if late else "not_accepted", receipt.reason, settled, settled)
                return
            result = split(receipt.raw if receipt.outcome == "completed" else None, task.returns)
            state = "failed" if receipt.outcome == "failed" else "partial" if result["missing"] else "received"
            visibility = "unknown"
            if receipt.received_digest:
                visibility = "confirmed" if receipt.received_digest == row["sent_ref"] else "mismatch"
            db.execute(
                "UPDATE requests SET raw_ref = ?, visibility = ?, result = ?, metered = ? WHERE request_id = ?",
                (raw_ref, visibility, canonical(result), canonical(receipt.metered or {}), request_id),
            )
            over = {name: amount for name, amount in actual.items() if amount > need.get(name, 0)}
            self._set(
                db, row, row["state"] if late else state,
                "迟到结果只留作对账，不采用" if late else receipt.reason, settled, settled,
                raw=raw_ref, visibility=visibility, usage=receipt.usage, metered=receipt.metered, over=over,
            )

    def _lookup(self, run, row) -> None:
        if not self.executor.capabilities.lookup:
            return
        try:
            receipt = self.executor.lookup(row["request_id"])
        except Exception:
            return
        if receipt:
            self._receive(run, row["request_id"], receipt)

    def _recover(self, run, row) -> None:
        """H08：按已提交状态恢复一笔请求。"""
        request_id = row["request_id"]
        if row["state"] in ("reserved", "sent") and self.store.alive(row["instance"]):
            return
        if row["state"] == "reserved":
            self._dispatch(run, request_id)
            return
        if row["state"] == "sent":
            self._unknown(run, row, "执行进程已中断，没有回执")
            row = self._rows(run, request_id)[0]
        if row["state"] in ("unknown", "unresolved"):
            self._lookup(run, row)
            moment = self.clock()
            with self.store.write() as db:
                row = db.execute("SELECT * FROM requests WHERE request_id = ?", (request_id,)).fetchone()
                if row["state"] == "unknown" and moment >= row["reconcile_by"]:
                    self._set(db, row, "unresolved", "到截止仍查不清，按预留上界计费，等用户决定", settled=row["need"])
                    return
        if row["state"] == "not_accepted":
            with self.store.write() as db:
                fresh = db.execute("SELECT state FROM requests WHERE request_id = ?", (request_id,)).fetchone()
                if fresh["state"] != "not_accepted":
                    return
                self._authorize(db, run, row["position"])
                if self._sends(db, run, row["position"]) >= MOST_SENDS:
                    raise Refused("LIMIT", f"该位置已执行 {MOST_SENDS} 次，不再自动重试")
                self._afford(db, run, loads(row["need"]))
                self._set(db, row, "reserved", "确认未受理，沿用原身份重试", hold=row["need"])
            self._dispatch(run, request_id)

    def _decide(self, run, request_id: str, decision: Decision) -> dict:
        self._user_only(run, decision.by)
        row = self._rows(run, request_id)[0]
        if decision.choice == "abandon":
            with self.store.write() as db:
                state = db.execute("SELECT state FROM requests WHERE request_id = ?", (request_id,)).fetchone()["state"]
                if state == "unresolved":
                    event(db, run["run_id"], request_id, "decision", decision, self.clock())
                    self._set(db, row, "abandoned", decision.basis)
                elif state != "abandoned":
                    raise Refused("CONFLICT", f"请求状态为 {state}，只有结果不明已到截止的位置才需要决定放弃")
            return self._view(run, request_id)
        reason = "user_request"
        if row["visibility"] == "mismatch":
            reason = "packaging_error"
        elif row["state"] == "partial":
            reason = "fill_gap"
        task = self.follow_up(run["run_id"], request_id, reason)
        return self._execute(run, task, Reexecution(request_id, reason), decision)

    def _cancel(self, row) -> None:
        try:
            stopped = self.executor.capabilities.cancel and self.executor.cancel(row["request_id"])
        except Exception:
            stopped = False
        with self.store.write() as db:
            fresh = db.execute("SELECT * FROM requests WHERE request_id = ?", (row["request_id"],)).fetchone()
            if fresh["state"] in ("sent", "unknown"):
                if stopped:
                    self._set(db, fresh, "cancelled", "执行端确认已取消", "{}", "{}")
                else:
                    self._set(db, fresh, fresh["state"], "已撤权，执行端未确认停止")

    # ---- 查询 ----

    def _view(self, run, request_id: str | None) -> dict:
        rows = self._rows(run, None)
        with self.store.read() as db:
            balance = self._balance(db, run)
            records = db.execute("SELECT kind, key, ref FROM records WHERE run_id = ?", (run["run_id"],)).fetchall()
            revoked = db.execute(
                "SELECT position, decided_by, basis FROM revocations WHERE run_id = ?", (run["run_id"],)
            ).fetchall()
            events = db.execute(
                "SELECT kind, body, at FROM events WHERE run_id = ? AND request_id = ? ORDER BY seq",
                (run["run_id"], request_id),
            ).fetchall()
        chains: dict[str, list] = {}
        for row in rows:
            chains.setdefault(row["position"], []).append(row)
        view = {
            "run_id": run["run_id"], "project": run["project"], "kind": run["kind"], "balance": balance,
            "revoked": [{"position": r["position"] or "整个运行", "by": r["decided_by"], "basis": r["basis"]} for r in revoked],
        }
        if request_id is None:
            view["records"] = {f"{r['kind']}/{r['key']}": r["ref"] for r in records}
            view["positions"] = [self._position(position, chain) for position, chain in sorted(chains.items())]
            return view
        row = next(r for r in rows if r["request_id"] == request_id)
        view["request"] = {
            **self._summary(row),
            "task": loads(self.store.fetch(row["task_ref"])),
            "sent_text": self.store.fetch(row["sent_ref"]),
            "raw": row["raw_ref"] and self.store.fetch(row["raw_ref"]),
            "events": [{"kind": e["kind"], "at": e["at"], **loads(e["body"])} for e in events],
        }
        view["position"] = self._position(row["position"], chains[row["position"]])
        return view

    @staticmethod
    def _summary(row) -> dict:
        return {
            "request_id": row["request_id"], "position": row["position"], "state": row["state"],
            "predecessor": row["predecessor"], "reason": row["reason"], "attempts": row["attempts"],
            "note": row["note"], "visibility": row["visibility"], "reserved": loads(row["need"]),
            "settled": loads(row["settled"]), "metered": loads(row["metered"]), "result": loads(row["result"]),
            "task_ref": row["task_ref"], "sent_ref": row["sent_ref"], "raw_ref": row["raw_ref"],
        }

    def _position(self, position: str, chain: list) -> dict:
        """采用哪些完整项：从最新一笔往前取。补缺并入前序的完整项，重出未得结果时仍用前序，
        送达不符或已按组包错误作废的原返不采用。"""
        items, state = [], chain[-1]["state"]
        for row in reversed(chain):
            if row["result"] and row["visibility"] != "mismatch" and row["state"] in ("received", "partial"):
                found = loads(row["result"])["complete"]
                items = [{"request_id": row["request_id"], **item} for item in found] + items
            if row["reason"] == "packaging_error" or (items and row["reason"] != "fill_gap"):
                break
        latest = chain[-1]["request_id"]
        redo = f"以 {latest} 为前序再执行"
        if chain[-1]["visibility"] == "mismatch" and state in ("received", "partial"):
            hint = f"执行端收到的内容与实发不符，原返保留但不采用，{redo}（packaging_error）"
        else:
            hint = {
                "reserved": "尚未发出，resume 可继续",
                "sent": "执行中。若执行进程已中断，resume 会先对账",
                "partial": f"缺项可{redo}（fill_gap）",
                "failed": f"可{redo}（user_request）",
                "not_accepted": "确认未受理，resume 会沿用原身份重试",
                "unknown": "结果不明，resume 会先对账",
                "unresolved": "请用户决定：放弃，或接受可能重复扣费后再执行一次",
            }.get(state)
        return {
            "position": position, "state": state, "items": items, "next": hint,
            "requests": [self._summary(row) for row in chain],
        }
