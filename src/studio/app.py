"""应用入口指挥循环：保存输入 → CIE 规划 → 保存计划 → 表达并提交 Harness → 汇总。
取回结果后：候选入档 → CIE 认作用、比较、更新状态 → 取得主责判断 → CIE 组织清单 → 保存快照。

每一步都先落盘再往下走，所以中断后只凭运行 ID 就能从已保存的位置继续。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import cie
from contracts.codec import ContractError, digest, dump, parse
from contracts.execution import ExecutionTask, Grant, ReturnContract, SearchSource
from contracts.review import (
    Appraisal, CandidateVersion, DeliveryPolicy, Interchange, Observation, Ranking, Reviews,
)
from contracts.search import Commission, Judgment, Matrix, PlanResult, SearchSpec, TaskPlan
from harness import Harness, Refused
from studio import review
from studio.express import FIELDS, express, statements
from studio.intake import freeze

# 问题种类 → 判断的记录种类和类型。
ANSWERS = {
    "shared_limit": ("judgment", Judgment), "observation": ("observation", Observation),
    "appraisal": ("appraisal", Appraisal), "interchange": ("interchange", Interchange), "ranking": ("ranking", Ranking),
}
KIND_OF = {cls: kind for kind, cls in ANSWERS.values()}


def accepted(answer: dict) -> dict:
    """Harness 拒绝时原样转达状态和原因。"""
    if answer["status"] != "OK":
        raise Refused(answer["status"], answer["reason"])
    return answer


def by_question(answers) -> dict:
    found = {}
    for item in answers:
        if found.setdefault(item.question_id, item) != item:
            raise ContractError(f"问题 {item.question_id} 给了两份不同的判断")
    return found


class Studio:
    """ask 是可选的主动询问方式，接收 Question，返回对应的判断。同一问题只会调用一次。

    notices 是接入方已知、须写进每份清单的限制，例如执行端是模拟的。
    """

    def __init__(self, harness: Harness, ask=None, express=express, notices=()):
        self.harness, self.ask, self.express, self.notices = harness, ask, express, tuple(notices)

    def run(self, run_id: str, commission, matrix, grant, judgments=(), dispatch: bool = True) -> dict:
        """从委托和矩阵走到取回结果。相同输入重复执行只会续上，不会重发。"""
        def work():
            asked, rules = parse(Commission, commission), parse(Matrix, matrix)
            if asked.project != self.harness.project:
                raise Refused("DENIED", "委托不属于当前项目")
            inputs = {"commission": asked, "matrix": rules, "spec": freeze(asked, rules), "grant": parse(Grant, grant)}
            answers = parse(tuple[Judgment, ...], judgments, "判断")
            with self.harness.lead(run_id, inputs["grant"].request_timeout_s):
                self.harness.open_run(run_id, "search", grant, inputs)
                return self._advance(run_id, answers, dispatch)
        return self._guard(run_id, work)

    def deliver(self, run_id: str, policy=None, reviews=None) -> dict:
        """从已取回的方案走到候选清单，不触发任何生成。缺主责判断时返回要问的问题。

        判断可以更正，更正后重新组织，旧判断和旧清单都保留。
        """
        def work():
            wanted = parse(DeliveryPolicy, {} if policy is None else policy)
            given = parse(Reviews, {"schema": "reviews/1"} if reviews is None else reviews)
            supplied = [*given.observations, *given.appraisals, *given.interchanges, *given.rankings]
            with self.harness.lead(run_id):
                return self._deliver(run_id, wanted, by_question(supplied))
        return self._guard(run_id, work)

    def query(self, run_id: str, request_id: str | None = None, record: str | None = None) -> dict:
        if record:
            return self._guard(run_id, lambda: self._record(run_id, record))
        if request_id:
            return self._guard(run_id, lambda: accepted(self.harness.query(run_id, request_id)))
        return self._guard(run_id, lambda: self._report(run_id, []))

    def resume(self, run_id: str, request_id: str | None = None, decision=None) -> dict:
        """只凭运行 ID 恢复：先对账和安全重试，再提交计划中尚未提交的行。"""
        def work():
            with self.harness.lead(run_id):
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
            result = self._plan(run_id, by_question(judgments))
            if result.status != "OK":
                return {"status": result.status, "run_id": run_id, "reasons": list(result.reasons), "needs": self._needs(result)}
            self.harness.record(run_id, "plan", "plan", result.plan)
        else:
            saved = self.harness.recorded(run_id, "judgment")
            if any(saved.get(item.question_id) != dump(item) for item in judgments):
                raise Refused("CONFLICT", "计划已封存，不同的判断须另开运行")
        return self._report(run_id, [*refused, *(self._dispatch(run_id) if dispatch else [])])

    def _plan(self, run_id: str, supplied: dict[str, Judgment]) -> PlanResult:
        inputs = self.harness.recorded(run_id, "input")

        def compute(answers):
            left = {name: max(amount, 0) for name, amount in self.harness.balance(run_id).items()}
            return cie.plan(inputs["spec"], inputs["matrix"], {}, left, answers)
        return self._resolve(run_id, ("shared_limit",), compute, supplied)[0]

    @staticmethod
    def _needs(result) -> list[dict]:
        return [
            {"question_id": q.id, "kind": q.kind, "subject": q.subject, "text": q.text, "answer_by": q.answer_by}
            for q in result.needs
        ]

    def _resolve(self, run_id: str, kinds, compute, supplied: dict) -> tuple:
        """反复计算，缺判断时取得一个再算，返回最后的结果和手上的判断。

        本次给出的判断优先，其次沿用本项目对同一问题、同一材料已有的答案。只有首次登记问题的一方可以询问，
        “未知”照常作为答案。只保存计算实际用到并接受的判断，有误的和没用到的都不会留下。
        """
        saved = {}
        for name, cls in (ANSWERS[kind] for kind in kinds):
            saved.update({key: parse(cls, body) for key, body in self.harness.recorded(run_id, name).items()})
        answers, tried = {**saved, **{key: item for key, item in supplied.items() if key in saved}}, set()
        while True:
            result = compute(tuple(answers.values()))
            if result.status in ("INVALID_INPUT", "UNSUPPORTED"):
                return result, answers
            for key in result.used:
                item = answers[key]
                if saved.get(key) != item:
                    # 计划封存前的判断决定了派发什么，不能更正。
                    self.harness.record(run_id, KIND_OF[type(item)], key, item, revise=not isinstance(item, Judgment))
                    saved[key] = item
            question = next((item for item in result.needs if item.id not in tried), None)
            if question is None:
                return result, answers
            tried.add(question.id)
            name, cls = ANSWERS[question.kind]
            known = self.harness.recall(name, question.id)
            first = self.harness.record(run_id, "question", question.id, question)
            answer = supplied.get(question.id) or (known and parse(cls, known))
            if answer is None and first and self.ask:
                answer = parse(cls, self.ask(question))
            if answer is None:
                continue
            if not isinstance(answer, cls) or answer.question_id != question.id or answer.by != question.answer_by:
                raise Refused("INVALID_INPUT", f"判断 {question.id} 须由主责 {question.answer_by} 针对该问题作出")
            answers[question.id] = answer

    def _deliver(self, run_id: str, policy: DeliveryPolicy, supplied: dict) -> dict:
        if not self.harness.recorded(run_id, "plan"):
            raise Refused("CONFLICT", "这次运行还没有计划，请先执行 run")
        spec, matrix, plan, _ = self._saved(run_id)
        # 展示策略和矩阵先核一遍，有误就直接说明，不让主责白答一轮。
        checked = cie.deliver(spec, matrix, (), (), policy=policy)
        if checked.status != "OK":
            return {"status": checked.status, "run_id": run_id, "reasons": list(checked.reasons)}
        pool = accepted(self.harness.candidates(run_id))
        candidates = parse(tuple[CandidateVersion, ...], pool["candidates"], "候选")

        def observe(answers):
            return cie.observe(spec, matrix, plan.tasks, candidates, *(
                [item for item in answers if isinstance(item, cls)] for cls in (Observation, Appraisal)))

        def compute(answers):
            seen = observe(answers)
            if seen.status != "OK":
                return seen
            found = cie.deliver(spec, matrix, seen.features, seen.verdicts, *(
                [item for item in answers if isinstance(item, cls)] for cls in (Interchange, Ranking)), policy)
            return replace(found, used=(*seen.used, *found.used))

        result, answers = self._resolve(run_id, ("observation", "appraisal", "interchange", "ranking"), compute, supplied)
        if result.status in ("INVALID_INPUT", "UNSUPPORTED"):
            return {"status": result.status, "run_id": run_id, "reasons": list(result.reasons)}
        seen, places = observe(tuple(answers.values())), review.progress(
            plan, pool, lambda task, slot: self.harness.barred(run_id, self._share(task, slot)))
        found = review.follow(plan, matrix, places, seen.features, seen.verdicts)
        if found.status != "OK":
            raise ContractError(f"搜索状态与记录不一致：{found.reasons[0]}")
        tasks = {task.id: task for task in plan.tasks}
        features, verdicts = ({item.candidate: item for item in items} for items in (seen.features, seen.verdicts))
        views = {item.id: review.candidate_view(item, places, tasks, features, verdicts) for item in candidates}
        common = {
            "coverage": dump(found.coverage), "cells": dump(found.cells), "convergence": dump(found.convergence),
            "actions": dump(found.actions), "drafts": pool["drafts"], "surplus": pool["surplus"],
        }
        report = {
            "status": result.status, "run_id": run_id, "complete": all(place.state == "returned" for place in places),
            "unused_answers": sorted(set(supplied) - set(result.used)),
        }
        if result.status == "NEEDS":
            return {**report, "needs": self._needs(result), "candidates": list(views.values()), **common}
        used = [answers[key] for key in result.used]
        content = {
            **review.arrange(result.delivery, views), "comparisons": dump(cie.compare(seen.features).assessments), **common,
            "notices": [*self.notices, *review.notices(seen.features, used, places)],
            # 问题 ID → 所依据的判断原件。更正之后，旧清单仍能查到当时的判断。
            "judgments": {item.question_id: digest(item) for item in used},
        }
        key = review.snapshot_id(content)
        self.harness.record(run_id, "delivery", key, content)
        return {**report, "delivery": key, **content}

    def _record(self, run_id: str, name: str) -> dict:
        kind, _, key = name.partition("/")
        found = self.harness.recorded(run_id, kind)
        if key not in found:
            raise Refused("NOT_FOUND", f"运行 {run_id} 没有记录 {name}")
        return {"status": "OK", "run_id": run_id, "record": name, "content": found[key]}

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
            return []
        tasks = [self._task(run_id, spec, matrix, plan, plan_ref, row, slot) for _, row, slot in waiting]
        workers = self.harness.recorded(run_id, "input")["grant"]["concurrency"]
        with ThreadPoolExecutor(max_workers=min(workers, len(tasks))) as pool:
            answers = list(pool.map(self.harness.submit, tasks))
        return [
            {"position": position, "status": answer["status"], "reason": answer["reason"]}
            for (position, _, _), answer in zip(waiting, answers) if answer["status"] != "OK"
        ]

    def _report(self, run_id: str, refused: list[dict]) -> dict:
        view = accepted(self.harness.query(run_id))
        report = {"status": "OK", "run_id": run_id, "complete": False, "plan": None}
        if "plan/plan" in view["records"]:
            saved = self.harness.recorded(run_id, "plan")["plan"]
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
             "note": p["requests"][-1]["note"], "running": p["running"],
             "settled": [r["settled"] for r in p["requests"]], "requests": [r["request_id"] for r in p["requests"]]}
            for p in view["positions"]
        ]
        # 可用 query --record 调阅的候选和清单。
        kept = sorted(name for name in view["records"] if name.startswith(("candidate/", "delivery/")))
        return {**report, "refused": list(refused), "revoked": view["revoked"], "balance": view["balance"], "records": kept}
