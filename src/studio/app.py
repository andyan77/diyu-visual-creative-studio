"""应用入口指挥循环：保存输入 → CIE 规划 → 保存计划 → 表达并提交 Harness → 汇总。

每一步都先落盘再往下走，所以中断后只凭运行 ID 就能从已保存的位置继续。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import cie
from contracts.codec import ContractError, dump, parse
from contracts.execution import ExecutionTask, Grant, ReturnContract, SearchSource
from contracts.search import Commission, Judgment, Matrix, PlanResult, SearchSpec, TaskPlan
from harness import Harness, Refused
from studio.express import FIELDS, express, statements
from studio.intake import freeze


def accepted(answer: dict) -> dict:
    """Harness 拒绝时原样转达状态和原因。"""
    if answer["status"] != "OK":
        raise Refused(answer["status"], answer["reason"])
    return answer


class Studio:
    """ask 是可选的主动询问方式，接收 Question，返回 Judgment。同一问题只会调用一次。"""

    def __init__(self, harness: Harness, ask=None, express=express):
        self.harness, self.ask, self.express = harness, ask, express

    def run(self, run_id: str, commission, matrix, grant, judgments=(), dispatch: bool = True) -> dict:
        """从委托和矩阵走到取回结果。相同输入重复执行只会续上，不会重发。"""
        def work():
            asked, rules = parse(Commission, commission), parse(Matrix, matrix)
            if asked.project != self.harness.project:
                raise Refused("DENIED", "委托不属于当前项目")
            inputs = {"commission": asked, "matrix": rules, "spec": freeze(asked, rules), "grant": parse(Grant, grant)}
            self.harness.open_run(run_id, "search", grant, inputs)
            return self._advance(run_id, parse(tuple[Judgment, ...], judgments, "判断"), dispatch)
        return self._guard(run_id, work)

    def query(self, run_id: str, request_id: str | None = None) -> dict:
        if request_id:
            return self._guard(run_id, lambda: accepted(self.harness.query(run_id, request_id)))
        return self._guard(run_id, lambda: self._report(run_id, []))

    def resume(self, run_id: str, request_id: str | None = None, decision=None) -> dict:
        """只凭运行 ID 恢复：先对账和安全重试，再提交计划中尚未提交的行。"""
        def work():
            refused = accepted(self.harness.resume(run_id, request_id, decision)).get("refused", [])
            return self._report(run_id, refused) if request_id else self._advance(run_id, (), True, refused)
        return self._guard(run_id, work)

    def redo(self, run_id: str, request_id: str, reason: str) -> dict:
        """以 request_id 为前序再执行：补缺项、修正组包或用户要求重出。"""
        def work():
            task = self.harness.follow_up(run_id, request_id, reason)
            if reason == "packaging_error":
                spec, matrix, plan, plan_ref = self._saved(run_id)
                row = next(r for r in plan.rows if r.opportunity == task.source.opportunity)
                task = self._task(run_id, spec, matrix, plan, plan_ref, row, task.slot)
            accepted(self.harness.submit(task, {"predecessor": request_id, "reason": reason}))
            return self._report(run_id, [])
        return self._guard(run_id, work)

    def revoke(self, run_id: str, by: str, basis: str, request_id: str | None = None) -> dict:
        def work():
            accepted(self.harness.revoke(run_id, by, basis, request_id))
            return self._report(run_id, [])
        return self._guard(run_id, work)

    # ---- 循环内部 ----

    @staticmethod
    def _guard(run_id: str, work) -> dict:
        try:
            return work()
        except Refused as refusal:
            return {"status": refusal.status, "run_id": run_id, "reasons": [refusal.reason]}
        except ContractError as error:
            return {"status": "INVALID_INPUT", "run_id": run_id, "reasons": [str(error)]}

    def _advance(self, run_id: str, judgments, dispatch: bool, refused=()) -> dict:
        if not self.harness.recorded(run_id, "plan"):
            result = self._plan(run_id, {item.question_id: item for item in judgments})
            if result.status == "OK":
                self._seal(run_id, result.plan)
            elif not self.harness.recorded(run_id, "plan"):
                needs = [{"question_id": q.id, "text": q.text, "answer_by": q.answer_by} for q in result.needs]
                return {"status": result.status, "run_id": run_id, "reasons": list(result.reasons), "needs": needs}
        else:
            saved = self.harness.recorded(run_id, "judgment")
            if any(saved.get(item.question_id) != dump(item) for item in judgments):
                raise Refused("CONFLICT", "计划已封存，不同的判断须另开运行")
        return self._report(run_id, [*refused, *(self._dispatch(run_id) if dispatch else [])])

    def _seal(self, run_id: str, plan: TaskPlan) -> None:
        """封存计划。另一会话已先封存时沿用那一份。"""
        try:
            self.harness.record(run_id, "plan", "plan", plan)
        except Refused:
            if not self.harness.recorded(run_id, "plan"):
                raise

    def _plan(self, run_id: str, supplied: dict[str, Judgment]) -> PlanResult:
        """缺判断时取得判断再规划。只有首次登记问题的一方可以询问，“未知”照常作为答案。"""
        inputs = self.harness.recorded(run_id, "input")
        lead = inputs["spec"]["lead"]
        while True:
            answers = self.harness.recorded(run_id, "judgment")
            left = {name: max(amount, 0) for name, amount in self.harness.balance(run_id).items()}
            result = cie.plan(inputs["spec"], inputs["matrix"], {}, left, list(answers.values()))
            if result.status != "NEEDS":
                return result
            waiting = []
            for question in result.needs:
                # 本次给出的判断优先，其次沿用本项目对同一问题、同一材料已有的答案。
                answer = supplied.get(question.id) or parse(Judgment | None, self.harness.recall("judgment", question.id))
                first = self.harness.record(run_id, "question", question.id, question)
                if answer is None and first and self.ask:
                    answer = parse(Judgment, self.ask(question))
                if answer is None:
                    waiting.append(question)
                    continue
                if answer.question_id != question.id or answer.by != lead:
                    raise Refused("INVALID_INPUT", f"判断 {question.id} 须由主责 {lead} 针对该问题作出")
                self.harness.record(run_id, "judgment", question.id, answer)
            if waiting:
                return PlanResult("NEEDS", needs=tuple(waiting))

    def _saved(self, run_id: str) -> tuple[SearchSpec, Matrix, TaskPlan, str]:
        inputs, plan = self.harness.recorded(run_id, "input"), self.harness.recorded(run_id, "plan")["plan"]
        ref = self.harness.query(run_id)["records"]["plan/plan"]
        return parse(SearchSpec, inputs["spec"]), parse(Matrix, inputs["matrix"]), parse(TaskPlan, plan), ref

    def _task(self, run_id, spec, matrix, plan, plan_ref, row, slot) -> ExecutionTask:
        grant = parse(Grant, self.harness.recorded(run_id, "input")["grant"])
        chosen = next(task for task in plan.tasks if task.id == row.task_id)
        wanted = statements(spec, matrix, chosen)
        return ExecutionTask(
            schema="execution-task/1", run_id=run_id, project=spec.project, operator=self.harness.operator,
            grant_id=grant.id, use="ideation", executor=self.harness.executor.name,
            task_id=row.task_id, version=row.task_ref, slot=slot,
            segments=self.express(spec, matrix, chosen),
            visible=tuple(wanted), must_carry=tuple(line for lines in wanted.values() for line in lines),
            returns=ReturnContract(1, FIELDS), cost=self._share(chosen, slot),
            source=SearchSource(plan_ref, row.batch, row.opportunity, row.task_ref),
        )

    @staticmethod
    def _share(task, slot: str) -> dict[str, int]:
        """TaskSpec 的资源估计是整行的，逐份执行时按份分摊，余数记在第一份。"""
        first = slot == "s1"
        return {name: amount // task.outputs + (amount % task.outputs if first else 0) for name, amount in task.cost.items()}

    def _dispatch(self, run_id: str) -> list[dict]:
        """提交计划中还没有登记过请求的位置。并发由授权限定，返回未被受理的项。"""
        spec, matrix, plan, plan_ref = self._saved(run_id)
        started = {item["position"] for item in self.harness.query(run_id)["positions"]}
        outputs = {task.id: task.outputs for task in plan.tasks}
        waiting = [
            (f"{row.batch}/{row.opportunity}/s{i}", row, f"s{i}")
            for row in plan.rows for i in range(1, outputs[row.task_id] + 1)
            if f"{row.batch}/{row.opportunity}/s{i}" not in started
        ]
        if not waiting:
            self.harness.wait(run_id)
            return []
        tasks = [self._task(run_id, spec, matrix, plan, plan_ref, row, slot) for _, row, slot in waiting]
        workers = self.harness.recorded(run_id, "input")["grant"]["concurrency"]
        with ThreadPoolExecutor(max_workers=min(workers, len(tasks))) as pool:
            answers = list(pool.map(self.harness.submit, tasks))
        self.harness.wait(run_id)
        return [
            {"position": position, "status": answer["status"], "reason": answer["reason"]}
            for (position, _, _), answer in zip(waiting, answers) if answer["status"] != "OK"
        ]

    def _report(self, run_id: str, refused: list[dict]) -> dict:
        view = accepted(self.harness.query(run_id))
        report = {"status": "OK", "run_id": run_id, "complete": False, "plan": None}
        saved = self.harness.recorded(run_id, "plan").get("plan")
        if saved:
            tasks = {task["id"]: task for task in saved["tasks"]}
            brief = ("direction", "operator", "parameters", "opens", "text")
            report["plan"] = {
                "rows": [
                    {"opportunity": row["opportunity"], "task_id": row["task_id"],
                     **{name: tasks[row["task_id"]][name] for name in brief}} for row in saved["rows"]
                ],
                "unselected": [
                    {**item, **{name: tasks[item["task_id"]][name] for name in brief}} for item in saved["unselected"]
                ],
                "excluded": saved["excluded"], "unresolved_limits": saved["unresolved_limits"],
                "truncated": saved["truncated"], "ref": view["records"]["plan/plan"],
            }
            expected = sum(tasks[row["task_id"]]["outputs"] for row in saved["rows"])
            report["complete"] = sum(p["complete"] for p in view["positions"]) == expected
        report["positions"] = [
            {"position": p["position"], "state": p["state"], "request_id": p["requests"][-1]["request_id"],
             "items": [item["item"] for item in p["items"]], "next": p["next"],
             "settled": [r["settled"] for r in p["requests"]], "requests": [r["request_id"] for r in p["requests"]]}
            for p in view["positions"]
        ]
        return {**report, "refused": list(refused), "revoked": view["revoked"], "balance": view["balance"]}
