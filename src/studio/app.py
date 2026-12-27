"""应用入口指挥循环：保存输入 → CIE 规划 → 保存计划 → 表达并提交 Harness → 需要看图的补齐必要预览 → 汇总。
取回结果后：候选入档 → CIE 认作用、比较、更新状态 → 取得主责判断 → CIE 组织清单 → 保存快照。

每一步都先落盘再往下走，所以中断后只凭运行 ID 就能从已保存的位置继续。
"""

from __future__ import annotations

import copy
import functools
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, replace

import cie
from cie.observing import FLAWS
from cie.planning import ALGORITHM
from contracts.codec import ContractError, digest, dump, parse
from contracts.execution import Decision, ExecutionTask, Grant, ImageInput, ReturnContract, SearchSource
from contracts.review import (
    ABSENT, UNKNOWN, Appraisal, CandidateVersion, Choice, Confirmation, Continuation, DeliveryPolicy, Finding, Interchange, Locking,
    Observation, ObserveResult, ProbeResult, Ranking, ReassignResult, Reviews, Viewing,
)
from contracts.search import LOCK, Commission, Judgment, Lock, Matrix, PlanResult, SearchSpec, TaskPlan
from contracts.versions import loaded
from harness import Harness, Refused
from studio import review
from studio.carry import prepare, sent, uses
from studio.express import FIELDS, ISSUE, contrast, express, picture, segments, statements
from studio.intake import freeze
from studio.judge import ModelJudge
from studio.receive import CEA, Receiver, cea_id, dossier
from studio.shelf import retained, traced

# 问题种类 → 判断的记录种类和类型。
ANSWERS = {
    "shared_limit": ("judgment", Judgment), "observation": ("observation", Observation),
    "appraisal": ("appraisal", Appraisal), "interchange": ("interchange", Interchange), "ranking": ("ranking", Ranking),
    "viewing": ("viewing", Viewing), "finding": ("finding", Finding), "response": ("observation", Observation),
}
KIND_OF = {cls: kind for kind, cls in ANSWERS.values()}


def mode(kind: str, stand_in: bool) -> str:
    """用户的决定和据此组织的清单，演练时另存一处。正式的一方看不到也改不到演练，反过来演练也改不到正式。"""
    return f"rehearsal-{kind}" if stand_in else kind


def accepted(answer: dict) -> dict:
    """Harness 拒绝时原样转达状态和原因。"""
    if answer["status"] != "OK":
        raise Refused(answer["status"], answer["reason"])
    return answer


def pick(answers, cls) -> list:
    return [item for item in answers if isinstance(item, cls)]


def by_question(answers) -> dict:
    found = {}
    for item in answers:
        if found.setdefault(item.question_id, item) != item:
            raise ContractError(f"问题 {item.question_id} 给了两份不同的判断")
    return found


# 交给执行端之后没有下文的，接下来怎么办。
LOST = {
    "sent": "执行 resume 会先对账", "unknown": "执行 resume 会先对账",
    "unresolved": "到截止仍查不清，请用户决定放弃还是再执行一次", "abandoned": "用户已决定放弃"}


# 从未被收下、发不发有条件的，由哪个入口再决定。
# 锁定变了之后不再照旧发出的说法。
SHIFTED, REWORDED = "计划是按封存时的锁定做的，锁定后来变了", "要守的锁定刚变过"
AGAIN = {
    "review": "仍要问时由 deliver --judge 再发", "probe": "仍要做时由不带请求号的 resume 再发",
    "ideation": "接下来发哪一项，由不带请求号的 resume 按现在的依据决定"}


def parts(positions, place: str) -> list[dict]:
    """这个机会交出去过的每一笔。"""
    return [request for item in positions if item["position"].startswith(f"{place}/") for request in item["requests"]]


# 留下的机会没有换任务。
PLANNED = ("原计划",)


def aimed(change) -> tuple:
    return (change.task.id, change.finding, change.confirmation) if change else PLANNED


def number(place: str) -> str:
    """机会的编号，与网页上的方案编号一致。"""
    return place.rpartition("/")[2].lstrip("o")


@dataclass(frozen=True)
class Weighing:
    """反馈模式下，留下的机会该做什么所需的全部材料。

    sent 表示执行端可能已经收下它，不能再换，只核当初的依据还在不在。其中 sure 表示确有一份收下了，其余几份照做；
    unclear 不为空，是说不清到底收下没有、或收下之后没有下文，写明接下来怎么办。能证明从未收下的不算派发。
    rest 表示还有几份没有交出去。over 不为空，是没有一份确实收下、用户又放弃了说不清的一份，其余几份不发，写明到此为止还是等另一份查清。
    assigned 是已登记的替换。closed 是现在一律不能再派发的原因。left 是决定时的余量。
    late 表示过了 until 还没有派发：只认那之前存下的回答，不再问也不再等。
    """

    place: str | None
    compute: object
    kinds: dict
    left: dict
    sent: bool
    sure: bool
    unclear: str | None
    rest: bool
    over: str | None
    closed: str | None
    assigned: dict | None
    until: float
    late: bool

    @property
    def basis(self) -> dict | None:
        """现在这份替换的依据，没有换过就为空。"""
        return self.assigned["basis"] if self.assigned and self.assigned["task"] else None

    @property
    def doing(self) -> tuple:
        """现在登记着要做的：换成了哪一项、依据哪两份回答，或原计划。"""
        return (self.assigned["task"]["id"], self.basis["finding"], self.basis["confirmation"]) if self.basis else PLANNED

    def stale(self, change) -> bool:
        """登记过的替换，按现在的依据已经不成立。"""
        return self.doing not in (PLANNED, aimed(change))

    def aim(self, result: ReassignResult) -> tuple | None:
        """这个机会现在该做什么，与 doing 同样写法，为空表示先不发。已经派发的不再换，确有一份收下、或依据还在又没有放弃，就把其余几份做完。"""
        if self.sent:
            return self.doing if self.sure or not (self.over or self.stale(result.change)) else None
        return None if result.waiting else aimed(result.change)


class Studio:
    """ask 是可选的主动询问方式，接收 Question，返回对应的判断。同一问题只会调用一次。

    notices 是接入方已知、须写进每份清单的限制。写成“执行端名称 → 限制”时，只在这次运行实际用到该执行端时写入。
    """

    def __init__(self, harness: Harness, ask=None, express=express, notices=()):
        self.harness, self.ask, self.express, self.notices = harness, ask, express, notices
        harness.describe({name: loaded(name) for name in ("cie", "studio")}, {
            "planning": ALGORITHM, "delivery": dump(DeliveryPolicy()), "image_standard": digest(FLAWS), "cea": CEA})

    def run(self, run_id: str, commission, matrix, grant, judgments=(), dispatch: bool = True, paths=None, rehearse: bool = False) -> dict:
        """从委托和矩阵走到取回结果，矩阵声明了视图的连同必要预览图。相同输入重复执行只会续上，不会重发。

        paths 是委托中各图片来源在本机的路径，首次运行时须给出。
        rehearse 把整次运行定为演练：之后的确认和选定都是替代数据，也只有这样的运行才能用替代的确认改派。它照常计入授权和项目的用量。
        """
        def work():
            asked, rules = parse(Commission, commission), parse(Matrix, matrix)
            if asked.project != self.harness.project:
                raise Refused("DENIED", "委托不属于当前项目")
            inputs = {"commission": asked, "matrix": rules, "spec": self._frozen(run_id) or freeze(asked, rules), "grant": parse(Grant, grant)}
            if rehearse:
                inputs["rehearsal"] = True
            if asked.mode != "PREPLAN" and not rules.views:
                raise Refused("UNSUPPORTED", "反馈改派要用户看图确认，这份矩阵没有声明视图，没有图可看")
            answers = parse(tuple[Judgment, ...], judgments, "判断")
            with self.harness.lead(run_id, inputs["grant"].request_timeout_s):
                self.harness.open_run(run_id, "search", grant, inputs)
                self._admit(run_id, asked.images, paths or {})
                return self._advance(run_id, answers, dispatch)
        return self._guard(run_id, work)

    def extend(
        self, run_id: str, parent: str, grant, candidates=None, fill=(), resumed=(), views=(), matrix=None, judgments=(), dispatch: bool = True,
    ) -> dict:
        """从父运行接续：开一次新运行，原样带来指定的方案和它们的图、判断、选定与锁定，只补获准的缺项。父运行的记录不改。

        candidates 是从哪几版接着做，不写就是父运行现在的全部方案。fill 是要补的缺项，每条写 relation 和 effect，占一次机会。
        resumed 是续做的机会，写父运行里的位置（如 b1/o3），只能是从未被收下的。views 是带来的方案获准补的图，写“方案/视图”，None 表示缺的都补。
        委托沿用父运行的。matrix 不写就沿用，写了新版的，带来的任务在新版里的要求须逐字相同。grant 可以是原授权，也可以是新的。
        相同输入重复执行只会续上。资源放不下时返回 GAP 并写明差多少，不减少要补的数量，也不派发。
        封存计划时就把续做的机会从父运行接过来，dispatch 为假也一样。
        """
        def work():
            asked = dump({
                "parent": parent, "candidates": None if candidates is None else tuple(candidates), "fill": tuple(fill), "resumed": tuple(resumed),
                "views": None if views is None else tuple(views), "matrix": None if matrix is None else digest(parse(Matrix, matrix))})
            answers, given = parse(tuple[Judgment, ...], judgments, "判断"), parse(Grant, grant)
            try:
                saved = self.harness.recorded(run_id, "input")
            except Refused:
                saved = None
            if saved and saved.get("asked") != asked:
                raise Refused("CONFLICT", f"运行 {run_id} 已按不同的范围登记，另一次接续请换运行 ID")
            # 已登记过的沿用当时带来的，父运行后来变了也不换。
            inputs, copies = (saved, ()) if saved else prepare(self, parent, asked, matrix)
            if reason := self.harness.unfit(given, uses(inputs)):
                raise Refused("DENIED", f"{reason}，不能这样接续。没有登记，父运行也没有变")
            with self.harness.lead(run_id, given.request_timeout_s):
                self.harness.open_run(run_id, "search", grant, {**inputs, "grant": given}, copies)
                return self._advance(run_id, answers, dispatch)
        return self._guard(run_id, work)

    def deliver(self, run_id: str, policy=None, reviews=None, judge: bool = False, stand_in: bool = False) -> dict:
        """从已取回的方案走到候选清单，不触发任何生成。缺主责判断时返回要问的问题。

        判断可以更正，更正后重新组织，旧判断和旧清单都保留。judge 为真时，缺的判断交给执行端的模型作，会消耗授权里的调用次数。
        stand_in 为真时按演练中的确认和选定组织，不读也不改用户的正式决定。演练运行总是如此。
        """
        def work():
            wanted = parse(DeliveryPolicy, {} if policy is None else policy)
            given = parse(Reviews, {"schema": "reviews/1"} if reviews is None else reviews)
            supplied = [
                *given.viewings, *given.observations, *given.appraisals, *given.interchanges, *given.rankings, *given.findings]
            with self.harness.lead(run_id):
                return self._deliver(run_id, wanted, by_question(supplied), judge, stand_in or self.rehearsal(run_id))
        return self._guard(run_id, work)

    def query(self, run_id: str, request_id: str | None = None, record: str | None = None) -> dict:
        if record:
            return self._guard(run_id, lambda: self._record(run_id, record))
        if request_id:
            return self._guard(run_id, lambda: accepted(self.harness.query(run_id, request_id)))
        return self._guard(run_id, lambda: self._report(run_id, []))

    def resume(self, run_id: str, request_id: str | None = None, decision=None) -> dict:
        """只凭运行 ID 恢复：先对账和安全重试，再提交计划中尚未提交的行。

        反馈模式下，留下的机会也由它处理：依据齐全就换任务再派发，已有结论或等到时限就按原计划派发。
        指明请求号时只处理那一笔：先对账，没有条件的照常重试，发不发有条件的留给不带请求号的 resume 和 deliver --judge 决定。
        """
        def work():
            with self.harness.lead(run_id):
                again = request_id and decision is not None and parse(Decision, decision).choice == "reexecute"
                still = self._again(run_id, request_id) if again else None
                refused = accepted(self.harness.resume(run_id, request_id, decision, still, self._guards(run_id))).get("refused", [])
                return self._report(run_id, refused) if request_id else self._advance(run_id, (), True, refused, True)
        return self._guard(run_id, work)

    def redo(self, run_id: str, request_id: str, reason: str, issue: str | None = None, candidate: str | None = None) -> dict:
        """以 request_id 为前序再执行：补缺项、修正组包或用户要求重出。

        重出预览图须接续这一版这个视图的最后一笔。还没有复验的问题自动带上，issue 是另外要改的。
        接续的图和全部要求都相同才算重复提交，取回原来那一笔，其余的拒绝并写明现在应接续哪一笔。
        这张图还被改版沿用时，须用 candidate 写明要改哪一版。改的是沿用的一方，就在它自己的位置上出图，上一版不动。
        """
        def work():
            with self.harness.lead(run_id):
                return send(self._again(run_id, request_id))

        def send(still):
            task, again = self.harness.follow_up(run_id, request_id, reason), {"predecessor": request_id, "reason": reason}
            if task.use == "preview":
                task, again = self._redraw(run_id, task, again, issue, candidate)
                still = self._steady(run_id, task)
            elif task.use == "ideation" and reason == "packaging_error":
                spec, matrix, plan, plan_ref = self._saved(run_id)
                row = next(r for r in plan.rows if r.opportunity == task.source.opportunity)
                task = self._task(run_id, spec, matrix, plan, plan_ref, row, task.slot)
            accepted(self.harness.submit(task, again, still=still))
            return self._report(run_id, [])
        return self._guard(run_id, work)

    def revoke(self, run_id: str, by: str, basis: str, request_id: str | None = None) -> dict:
        def work():
            accepted(self.harness.revoke(run_id, by, basis, request_id))
            return self._report(run_id, [])
        return self._guard(run_id, work)

    def raise_limits(self, run_id: str, key: str, add: dict[str, int], by: str, basis: str) -> dict:
        return self._guard(run_id, lambda: accepted(self.harness.raise_limits(run_id, key, add, by, basis)))

    def revise(self, run_id: str, revision) -> dict:
        """收下主责改出的新版。沿用的图不重出，其余必要视图由 resume 补齐。"""
        def work():
            spec, *_ = self._saved(run_id)
            if revision["by"] != spec.lead:
                raise Refused("DENIED", f"改版须由主责 {spec.lead} 作出")
            return accepted(self.harness.revise(run_id, revision))
        return self._guard(run_id, work)

    def confirm(self, run_id: str, question_id: str, answer: str, stand_in: bool = False) -> dict:
        """收下用户对一组合并或一次改派的看图决定。只应由用户本人的操作触发，演练时须写明 stand_in。

        同意改派之后，由 resume 换任务并派发。执行端收下之前改口的，照改口后的执行，已经收下和说不清的在 next 写明。
        首次同意只有在保存的那一刻仍然成立才存下，否则写明原因。拒绝、跳过和反悔随时可以存。
        改派会花掉真实的机会，所以正式运行不收演练的改派确认。
        """
        def work():
            rehearsal = self.rehearsal(run_id)
            asked = self.harness.recorded(run_id, "question").get(question_id)
            if not asked or asked["kind"] not in ("merge", "reassign"):
                raise Refused("NOT_FOUND", f"没有等用户确认的问题 {question_id}")
            given = parse(Confirmation, {"question_id": question_id, "answer": answer, "by": self.harness.operator, "stand_in": stand_in or rehearsal})
            if asked["kind"] == "reassign" and given.stand_in and not rehearsal:
                raise Refused("DENIED", "这是正式运行，不能用演练的确认改派。要演练请另开一次运行，执行 run 时加 --rehearse")

            def still():
                self._mergeable(run_id, asked) if asked["kind"] == "merge" else self._agreeable(run_id, given)
            self.harness.record(
                run_id, mode(asked["kind"], given.stand_in), question_id, given, revise=True, still=still if given.answer == "confirmed" else None)
            told = {"next": self._feedback(run_id, None)[0]["next"]} if asked["kind"] == "reassign" else {}
            return {"status": "OK", "run_id": run_id, "confirmation": dump(given), **told}
        return self._guard(run_id, work)

    def choose(self, run_id: str, delivery: str, candidate: str, chosen: bool = True, stand_in: bool = False) -> dict:
        """用户从某份清单里选定或撤回一版。旧清单里的，图和判断都没有变过才能选。没有交齐或不合格的不能选。

        选定不等于批准制作。
        """
        def work():
            rehearsed = stand_in or self.rehearsal(run_id)
            content = self.deliveries(run_id, rehearsed).get(delivery)
            item = content and next((i for i in (*content["list"], *content["not_listed"]) if i["id"] == candidate), None)
            if not item or "cea" not in item:
                raise Refused("NOT_FOUND", f"清单 {delivery} 里没有可选的 {candidate}")
            problems = Receiver(self.harness, run_id).problems(item)
            if cea_id(self._look(run_id)[2].get(candidate)) != item["cea"]:
                problems.append("它的图或判断后来变了，请回到现在的清单再选")
            elif (item["verdict"] or {}).get("verdict") != "qualified":
                problems.append("没有合格判断")
            if chosen and problems:
                raise Refused("CONFLICT", f"{candidate} 现在不能选定：{'；'.join(problems)}")
            found = Choice(candidate, delivery, item["cea"], item["images"], chosen, self.harness.operator, rehearsed)
            self.harness.record(run_id, mode("choice", rehearsed), candidate, found, revise=True)
            return {"status": "OK", "run_id": run_id, "choices": self.choices(run_id, rehearsed)}
        return self._guard(run_id, work)

    def choices(self, run_id: str, stand_in: bool = False, current: dict | None = None) -> list[dict]:
        """目前选定的各版。recheck 表示选定之后图或判断变了，复核之前不能往下传。"""
        found = [item for item in self.harness.recorded(run_id, mode("choice", stand_in)).values() if item["chosen"]]
        if found and current is None:
            current = self._look(run_id)[2]
        return [{**item, "recheck": cea_id(current.get(item["candidate"])) != item["cea"]} for item in found]

    def lock(self, run_id: str, candidate: str, relation: str, locked: bool = True, stand_in: bool = False) -> dict:
        """用户锁定某一版在一项关系上的作用，或解除。锁定后，从它改出或接续出的新版都要在图里看得见同样的作用，看不见的只暂停那一版并复验。

        只有看图确证的作用才能锁定，保存的那一刻再核一次。同一项关系只有最近一次锁定有效。它不等于选定整个方案。
        锁定会影响之后派发什么，所以正式运行不收演练的锁定。
        """
        def work():
            rehearsal = self.rehearsal(run_id)
            if stand_in and not rehearsal:
                raise Refused("DENIED", "这是正式运行，不能用演练的锁定。要演练请另开一次运行，执行 run 时加 --rehearse")
            saved = self.harness.recorded(run_id, mode("lock", rehearsal)).get(relation)
            if locked:
                found = self._lockable(run_id, candidate, relation)
            elif saved and saved["locked"] and saved["lock"]["candidate"] == candidate:
                found = parse(Lock, saved["lock"]), saved["images"], saved["meaning"]
            else:
                raise Refused("NOT_FOUND", f"{candidate} 的 {relation} 现在没有锁定")

            def still():
                if self._lockable(run_id, candidate, relation) != found:
                    raise Refused("CONFLICT", f"没有锁定：{candidate} 的图或判断刚变过，请看过现在的再决定")
            self.harness.record(
                run_id, mode("lock", rehearsal), relation, Locking(found[0], found[1], locked, self.harness.operator, rehearsal, found[2]), revise=True, still=still if locked else None)
            told = self._parted(run_id)
            return {"status": "OK", "run_id": run_id, "locks": self.locks(run_id), **({"next": told} if told else {})}
        return self._guard(run_id, work)

    def locks(self, run_id: str, seen=None) -> list[dict]:
        """用户现在锁定着的。recheck 表示待复核，不当成有效，why 写明原因。seen 是刚看过的结果，已经算过就直接给。"""
        if seen is None:
            seen = self._look(run_id)[0] if self._active(run_id) else None
        return [
            {**{name: getattr(lock, name) for name in ("relation", "candidate", "effect", "text")}, "recheck": bool(lock.recheck), "why": lock.recheck}
            for lock in (seen.locks if seen else ())]

    def shelf(self, run_id: str, stand_in: bool = False) -> dict:
        """找回四类留存：已交未选、因名额没有展示、草稿和值得深化的、没有派发的计划，连同成立条件和怎样接着做。只读，不生成也不派发。"""
        def work():
            rehearsed, (spec, matrix, plan, _) = stand_in or self.rehearsal(run_id), self._saved(run_id)
            saved = self.harness.recorded(run_id, "plan").get("plan")
            pool, seen = self._pool(run_id), self._look(run_id)[0]
            chosen = self.choices(run_id, rehearsed)
            carry, view = self.harness.recorded(run_id, "input").get("continuation"), accepted(self.harness.query(run_id))
            return {
                "status": "OK", "run_id": run_id, **({"parent": carry["parent"]} if carry else {}), "chosen": [item["candidate"] for item in chosen],
                **retained(
                    spec, matrix, plan, parse(TaskPlan, saved) if saved else plan, pool, view, self._moved(run_id, view),
                    self.deliveries(run_id, rehearsed), {item["candidate"] for item in chosen}, seen.verdicts)}
        return self._guard(run_id, work)

    def trace(self, run_id: str) -> dict:
        """这次运行当时实际用的矩阵、策略和程序版本，每项任务、每次发送和每份判断各是哪一版。没有留下的写在 unknown，不用现在的版本补。"""
        def work():
            inputs, sealed = self.harness.recorded(run_id, "input"), self.harness.recorded(run_id, "plan")
            deliveries = self.deliveries(run_id, True)
            return {"status": "OK", **traced(
                accepted(self.harness.trace(run_id)), inputs, self.harness.current_plan(run_id)[0] if sealed else None, deliveries.__getitem__)}
        return self._guard(run_id, work)

    def deliveries(self, run_id: str, stand_in: bool = False) -> dict[str, dict]:
        """看过的清单。演练时也能打开正式的，正式的只有正式的。"""
        found = self.harness.recorded(run_id, "delivery")
        return {**found, **self.harness.recorded(run_id, mode("delivery", True))} if stand_in else found

    def rehearsal(self, run_id: str) -> bool:
        """这次运行开始时就定为演练。"""
        return "rehearsal" in self.harness.recorded(run_id, "input")

    # ---- 循环内部 ----

    def _pool(self, run_id: str) -> dict:
        return accepted(self.harness.candidates(run_id))

    # ---- 局部锁定 ----

    def _active(self, run_id: str) -> list[dict]:
        """用户现在锁定着的记录，还没有核有没有效。"""
        found = self.harness.recorded(run_id, mode("lock", self.rehearsal(run_id)))
        return [item for _, item in sorted(found.items()) if item["locked"]]

    def _standing(self, run_id: str, matrix: Matrix, active: list[dict], candidates, features) -> tuple[Lock, ...]:
        """每项锁定现在有没有效，只在这里决定。规划、派发、必要视图、合格判断和显示都取它的结果。

        有效须同时满足：矩阵里这项关系和作用还是锁定时的意思，依据的图还是锁定时那几张、打得开，这些图上仍确证同样的作用。
        缺一条就是待复核。features 是不计任何锁定时认出的特征。锁定的那一版没有带来的，沿用接续那一刻在父运行的结论。
        """
        features, current = {item.candidate: item for item in features}, {item.id for item in candidates}
        known, carry = self.harness.recorded(run_id, "candidate"), self.harness.recorded(run_id, "input").get("continuation") or {}

        def why(lock: Lock, item: dict) -> str | None:
            if item["meaning"] != cie.meaning(matrix, lock.relation, lock.effect):
                return "现在的矩阵里，这项关系或作用的说法与锁定时不同"
            if lost := [view for view, ref in item["images"].items() if not self.harness.intact(ref)]:
                return f"锁定时依据的 {'、'.join(lost)} 图打不开"
            if lock.candidate not in current:
                if lock.candidate in known:
                    return "锁定的那一版已经被重出的方案替换"
                return carry.get("unsure", {}).get(lock.relation)
            feature = features.get(lock.candidate)
            if not feature or {found.view: found.ref for found in feature.evidence if found.view in item["images"]} != item["images"]:
                return "锁定的那一版换过图，或现在的图还没有看过"
            trait = feature.traits[lock.relation]
            return None if (trait.effect, trait.level) == (lock.effect, "confirmed") else "锁定的那一版，看图的结论后来变了"
        return tuple(replace(lock, recheck=why(lock, item)) for lock, item in ((parse(Lock, item["lock"]), item) for item in active))

    def _valid(self, run_id: str) -> tuple[Lock, ...]:
        return tuple(lock for lock in self._look(run_id)[0].locks if not lock.recheck) if self._active(run_id) else ()

    def _shifted(self, run_id: str) -> bool:
        """接续的计划封存之后，现在有效的锁定与计划里的已经不同。首次运行的任务不带锁定，不受影响。"""
        spec, _, plan, ref = self._saved(run_id)
        return spec.round > 1 and bool(ref) and set(self._valid(run_id)) != set(plan.locks)

    def _parted(self, run_id: str) -> str | None:
        """锁定在封存之后变了的，写明哪些任务不再发出、怎样接着做。没有变，或都已经发出了，就为空。已经收下的来不及改。"""
        if not self._shifted(run_id):
            return None
        plan, view = self._saved(run_id)[2], self.harness.query(run_id)
        gone = {item["position"].rpartition("/")[0] for item in view["continued"]}
        left = [place for place in (f"{row.batch}/{row.opportunity}" for row in plan.rows) if not sent(view["positions"], place) and place not in gone]
        if not left:
            return None
        return (
            f"{SHIFTED}，{'、'.join(left)} 不再发出，已经发出的照旧。要按现在的锁定做，请从这次运行再接续："
            f"extend --run 新的运行 --from {run_id} --grant 授权文件 {' '.join(f'--resume {place}' for place in left)}")

    def _unparted(self, run_id: str) -> None:
        """登记和执行端收下时各核一次。正在发的这一笔还没有收下，也要核。"""
        if self._shifted(run_id):
            raise Refused("CONFLICT", f"{SHIFTED}，这一笔不再发出。照原来的重新锁定才会接着发，否则请从这次运行再接续")

    def _guards(self, run_id: str) -> dict:
        """有过锁定的运行里，重试一笔时要另核什么：接续的构思须仍合封存时的锁定，预览图的内容须合现在的锁定。"""
        if not self.harness.recorded(run_id, mode("lock", self.rehearsal(run_id))):
            return {}
        later, found = self._saved(run_id)[0].round > 1, {}
        for place in self.harness.query(run_id)["positions"]:
            row = place["requests"][-1]
            if row["taken"] is not True and row["run_id"] == run_id:
                if place["use"] == "preview":
                    found[row["request_id"]] = self._steady(run_id, parse(ExecutionTask, self.harness.query(run_id, row["request_id"])["request"]["task"]))
                elif place["use"] == "ideation" and later:
                    found[row["request_id"]] = lambda: self._unparted(run_id)
        return found

    def _steady(self, run_id: str, task: ExecutionTask):
        """预览图登记和收下时各核一次：待发内容里的锁定与现在有效的一致。没有锁定过的不必核。"""
        def held(given: ExecutionTask) -> list:
            return [part for part in given.segments if part.source.startswith(f"fixed:{LOCK}")]

        def still():
            spec, matrix, *_ = self._saved(run_id)
            if held(self._preview(run_id, spec, matrix, task.task_id, task.slot)) != held(task):
                raise Refused("CONFLICT", f"{task.task_id} {REWORDED}，这张图不按原来的内容发出。不指明请求再执行一次 resume，就按现在的重新决定")
        return still if self.harness.recorded(run_id, mode("lock", self.rehearsal(run_id))) else None

    def _lockable(self, run_id: str, candidate: str, relation: str) -> tuple[Lock, dict[str, str], str]:
        """要锁定的作用，确证它的图，和它在矩阵里的含义。"""
        _, matrix, *_ = self._saved(run_id)
        feature = next((item for item in self._look(run_id)[0].features if item.candidate == candidate), None)
        trait = feature and feature.traits.get(relation)
        views = next((item.views for item in matrix.relations if item.id == relation), ())
        if not trait:
            raise Refused("NOT_FOUND", f"{candidate} 还没有看过图，或没有 {relation} 这项关系可以锁定")
        if trait.effect in (UNKNOWN, ABSENT) or trait.level != "confirmed" or not views:
            raise Refused("CONFLICT", f"{candidate} 的 {relation} 还没有看图确证，不能锁定")
        return (
            Lock(relation, candidate, trait.effect, trait.text), {item.view: item.ref for item in feature.evidence if item.view in views},
            cie.meaning(matrix, relation, trait.effect))

    # ---- 约定、承诺和完成 ----

    @staticmethod
    def _owing(matrix: Matrix, due) -> list[dict]:
        """各类作用要几个、现在交得出哪几个、还缺几个。"""
        texts = {(item.id, effect.id): effect.text for item in matrix.relations for effect in item.effects}
        return [
            {"relation": item.relation, "effect": item.effect, "text": texts[item.relation, item.effect], "count": item.count,
             "have": list(item.candidates), "short": item.short} for item in due]

    def _account(self, matrix: Matrix, found) -> dict:
        """due 是委托约定的，promised 是这次接续答应补的，complete 是答应的都做到了没有。都由 CIE 一处算出，各入口只照写。"""
        due, promised = self._owing(matrix, found.due), self._owing(matrix, found.promised)
        return {"complete": found.complete, **({"due": due} if due else {}), **({"promised": promised} if promised else {})}

    def _frozen(self, run_id: str) -> SearchSpec | None:
        """已登记的运行沿用当时冻结的规范，以后改了缺省值也能用原来的输入续跑。输入是否相同由 open_run 核对。"""
        try:
            return parse(SearchSpec, self.harness.recorded(run_id, "input")["spec"])
        except Refused:
            return None

    @staticmethod
    def _guard(run_id: str, work) -> dict:
        try:
            return work()
        except Refused as refusal:
            return {"status": refusal.status, "run_id": run_id, "reasons": [refusal.reason]}
        except ContractError as error:
            return {"status": "INVALID_INPUT", "run_id": run_id, "reasons": [str(error)]}

    def _advance(self, run_id: str, judgments, dispatch: bool, refused=(), resend: bool = False) -> dict:
        """resend 表示由 resume 推进：上次没有被受理的，仍该做就再发。"""
        if not self.harness.recorded(run_id, "plan"):
            inputs = self.harness.recorded(run_id, "input")
            doubtful = [lock for lock in self._look(run_id)[0].locks if lock.recheck] if inputs["spec"].get("round", 1) > 1 and self._active(run_id) else []
            if doubtful and (inputs["spec"].get("fill") or inputs["spec"].get("resumed")):
                return self._stalled(run_id, doubtful, dispatch, refused)
            result = self._plan(run_id, by_question(judgments))
            if result.status != "OK":
                told = {}
                if "continuation" in inputs:
                    _, matrix, *_ = self._saved(run_id)
                    seen = self._look(run_id)[0]
                    told = {**self._account(matrix, self._followed(run_id, seen)), "gaps": dump(seen.gaps), "balance": self.harness.balance(run_id),
                            "project_images": accepted(self.harness.query(run_id))["project_images"]}
                return {"status": result.status, "run_id": run_id, "reasons": list(result.reasons), "needs": self._needs(result), **told}
            self._seal(run_id, result.plan)
        else:
            saved = self.harness.recorded(run_id, "judgment")
            if any(saved.get(item.question_id) != dump(item) for item in judgments):
                raise Refused("CONFLICT", "计划已封存，不同的判断须另开运行")
        if not dispatch:
            return self._report(run_id, refused)
        for _ in range(3):
            kept, still, trouble = self._settle(run_id)
            unsent = self._dispatch(run_id, kept, still, resend)
            # 决定之后、收下之前，依据又变了：Harness 不放行，这里按现在的依据重新决定。
            if not any(item["status"] == "CONFLICT" for item in unsent):
                break
        drawn, parted = self._draw(run_id, resend), self._parted(run_id)
        # 重试时因为锁定变了没有放行的：构思在 parted 里统一说明，预览图刚按现在的内容重新决定过。
        refused = [item for item in refused if not (REWORDED in item["reason"] or parted and SHIFTED in item["reason"])]
        return self._report(run_id, [*refused, *trouble, *unsent, *drawn])

    def _stalled(self, run_id: str, doubtful, dispatch: bool, refused) -> dict:
        """锁定待复核：带着它的新任务先不规划也不派发，等用户重新锁定或解除。不受它约束的补图照常。"""
        _, matrix, *_ = self._saved(run_id)
        drawn = self._draw(run_id) if dispatch and not self._short(run_id) else []
        view = accepted(self.harness.query(run_id))
        return {
            "status": "CONFLICT", "run_id": run_id, "reasons": [
                f"已锁定的“{lock.text}”（{lock.candidate} 的 {lock.relation}）待复核：{lock.recheck}。新任务先不派发，请重新锁定或解除，再执行 resume" for lock in doubtful],
            **self._account(matrix, self._followed(run_id, seen := self._look(run_id)[0])), "gaps": dump(seen.gaps),
            "locks": self.locks(run_id, seen), "refused": [*refused, *drawn],
            "balance": view["balance"], "project_images": view["project_images"]}

    def _short(self, run_id: str) -> bool:
        """获准补的图现在的余量不够出齐。"""
        left, need = self.harness.balance(run_id), len(self._drawable(run_id, self._look(run_id)[0].gaps))
        return any(need > left.get(name, 0) for name in ("calls", "images"))

    def _seal(self, run_id: str, plan: TaskPlan) -> None:
        """封存计划。锁定刚变过、续做的机会现在该做的已经不是带来的那一项，或接的一方没有资格的，计划不存，父运行也不变。"""
        carry = self.harness.recorded(run_id, "input").get("continuation")
        if not carry:
            self.harness.record(run_id, "plan", "plan", plan)
            return
        spec, *_ = self._saved(run_id)

        def still():
            if set(self._valid(run_id)) != set(plan.locks):
                raise Refused("CONFLICT", "锁定刚变过，请再执行一次")
            for place, item in zip(carry["resumed"], spec.resumed):
                task, found, result = self.facing(carry["parent"], place)
                if task != item.task:
                    raise Refused("CONFLICT", f"运行 {carry['parent']} 的机会 {place} 现在该做的任务刚变过，请换运行 ID 重新接续")
                if found and (refusal := self._enlist(carry["parent"], found, result)):
                    raise Refused(refusal["status"], refusal["reason"])
            self.harness.take_over(run_id)
        # 留作改派的机会要连同登记的替换一起改，须先取得父运行的推进权。
        with self.harness.lead(carry["parent"]) if any(self.facing(carry["parent"], place)[1] for place in carry["resumed"]) else nullcontext():
            self.harness.record(run_id, "plan", "plan", plan, still=still)

    def _plan(self, run_id: str, supplied: dict[str, Judgment]) -> PlanResult:
        inputs = self.harness.recorded(run_id, "input")
        # 先记余量再看图：别的运行正好在这中间出了那张图，也只会少算要出的，不会误报缺额。
        left, state, more = {name: max(amount, 0) for name, amount in self.harness.balance(run_id).items()}, {}, {}
        if inputs["spec"].get("round", 1) > 1:
            seen, *_ = self._look(run_id)
            if seen.needs and inputs["spec"].get("fill"):
                # 带来的方案还没判完，就说不清现在到底缺什么。
                for question in seen.needs:
                    self.harness.record(run_id, "question", question.id, question, revise=True)
                return PlanResult("NEEDS", needs=seen.needs, reasons=("带来的方案还有没判完的，先用 deliver 交回答，再继续",))
            # 获准补的图与新任务合在一起核。已经有图和别处正在出的取回就行，不另算。
            pictures = len(self._drawable(run_id, seen.gaps))
            state, more = self._followed(run_id, seen).state, {
                "locks": self._valid(run_id), "beside": {"calls": pictures, "images": pictures} if pictures else {}}

        def compute(answers):
            return cie.plan(inputs["spec"], inputs["matrix"], state, left, answers, **more)
        return self._resolve(run_id, {"judgment": Judgment}, compute, supplied)[0]

    def _followed(self, run_id: str, seen=None, keep: bool = True):
        """只凭已保存的判断算出的搜索状态。seen 是刚看过的结果，已经算过就直接给。"""
        _, matrix, plan, _ = self._saved(run_id)
        seen = seen or self._look(run_id)[0]
        progress = review.progress(plan, accepted(self.harness.candidates(run_id, keep)), lambda task, slot: None)
        found = review.follow(plan, matrix, progress, seen.features, seen.verdicts, seen.gaps, seen.doubts)
        if found.status != "OK":
            raise ContractError(f"搜索状态与记录不一致：{found.reasons[0]}")
        return found

    @staticmethod
    def _needs(result) -> list[dict]:
        return [
            {"question_id": q.id, "kind": q.kind, "subject": q.subject, "text": q.text, "answer_by": q.answer_by}
            for q in result.needs
        ]

    def _resolve(self, run_id: str, kinds: dict, compute, supplied: dict, judge=None) -> tuple:
        """反复计算，缺判断时取得一个再算，返回最后的结果和手上的判断。kinds 是可用的记录种类和类型。

        judge 的请求身份由问题决定，重复询问不会重发，所以不限于首次登记的一方。

        本次给出的判断优先，其次沿用本项目对同一问题、同一材料已有的答案。只有首次登记问题的一方可以询问，
        “未知”照常作为答案。只保存计算实际用到并接受的判断，有误的和没用到的都不会留下。
        """
        saved = {}
        for name, cls in kinds.items():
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
            # 同一问题的说明文字会带上目前已知的问题，以最近一次为准。
            first = self.harness.record(run_id, "question", question.id, question, revise=True)
            answer = supplied.get(question.id) or (known and parse(cls, known))
            if answer is None and first and self.ask:
                answer = parse(cls, self.ask(question))
            if answer is None and judge:
                answer = judge(question)
            if answer is None:
                continue
            if not isinstance(answer, cls) or answer.question_id != question.id or answer.by != question.answer_by:
                raise Refused("INVALID_INPUT", f"判断 {question.id} 须由 {question.answer_by} 针对该问题作出")
            answers[question.id] = answer

    def _deliver(self, run_id: str, policy: DeliveryPolicy, supplied: dict, judge: bool, stand_in: bool) -> dict:
        inputs = self.harness.recorded(run_id, "input")
        if not self.harness.recorded(run_id, "plan") and "continuation" not in inputs:
            raise Refused("CONFLICT", "这次运行还没有计划，请先执行 run")
        spec, matrix, plan, _ = self._saved(run_id)
        # 展示策略和矩阵先核一遍，有误就直接说明，不让主责白答一轮。
        checked = cie.deliver(spec, matrix, (), (), policy=policy)
        if checked.status != "OK":
            return {"status": checked.status, "run_id": run_id, "reasons": list(checked.reasons)}
        pool = accepted(self.harness.candidates(run_id))
        candidates = parse(tuple[CandidateVersion, ...], pool["candidates"], "候选")
        places = self._places(run_id, matrix, candidates)
        plain = spec.bound([item.id for item in spec.fixed if not item.id.startswith(LOCK)])
        model = ModelJudge(self.harness, run_id, plain, matrix, plan.tasks, candidates, places.usable(), self._owed(run_id)) if judge else None

        def observe(answers):
            return self._observe(run_id, spec, matrix, plan, candidates, places, answers)

        def compute(answers):
            seen = observe(answers)
            if model:
                model.features = {item.candidate: item for item in seen.features}
                model.verdicts = {item.candidate: item for item in seen.verdicts}
            if seen.status in ("OK", "NEEDS"):
                # 先记图上的问题，再由 _resolve 保存判断。中途中断也不会只剩判断而丢了问题。
                for key, look in places.looks.items():
                    if saved.get(key) != look:
                        self.harness.record(run_id, "look", key, look, revise=True)
                        saved[key] = look
            if seen.status != "OK":
                return seen
            judged = {item.candidate for item in seen.verdicts}
            found = cie.deliver(
                spec, matrix, [item for item in seen.features if item.candidate in judged], seen.verdicts,
                *(pick(answers, cls) for cls in (Interchange, Ranking)), policy, pick(answers, Confirmation))
            return replace(found, used=(*seen.used, *found.used))

        saved = dict(places.looks)
        kinds = {name: cls for name, cls in ANSWERS.values() if cls not in (Judgment, Finding)}
        result, answers = self._resolve(run_id, {**kinds, mode("merge", stand_in): Confirmation}, compute, supplied, model)
        if result.status in ("INVALID_INPUT", "UNSUPPORTED"):
            return {"status": result.status, "run_id": run_id, "reasons": list(result.reasons)}
        seen, progress = observe(tuple(answers.values())), review.progress(
            plan, pool, lambda task, slot: self.harness.barred(run_id, self._share(task, slot)))
        barred = self.harness.barred(run_id, {"images": 1}, "preview") if seen.gaps else None
        gaps, pictures = [gap if gap.unseen else replace(gap, barred=barred) for gap in seen.gaps], places.usable()
        found = review.follow(plan, matrix, progress, seen.features, seen.verdicts, gaps, seen.doubts)
        if found.status != "OK":
            raise ContractError(f"搜索状态与记录不一致：{found.reasons[0]}")
        tasks = {task.id: task for task in plan.tasks}
        features, verdicts = ({item.candidate: item for item in items} for items in (seen.features, seen.verdicts))
        views, lacking = {}, review.waiting(matrix, gaps, seen.doubts)
        ceas = self._dossiers(spec, matrix, plan, candidates, pictures, seen) if matrix.views else {}
        for item in candidates:
            views[item.id] = view = review.candidate_view(item, progress, tasks, features, verdicts)
            if cea := ceas.get(item.id):
                self.harness.record(run_id, "cea", cea_id(cea), cea)
                view |= {"images": {found["view"]: found["ref"] for found in cea["images"]}, "cea": cea_id(cea)}
        feedback, checked, changed = self._feedback(run_id, supplied)
        common = {
            "coverage": dump(found.coverage), "cells": dump(found.cells), "convergence": dump(found.convergence),
            "actions": dump(found.actions), "drafts": pool["drafts"], "surplus": pool["surplus"],
        }
        account, parted = self._account(matrix, found), self._parted(run_id)
        report = {
            "status": result.status, "run_id": run_id, **account, **({"locks": held} if (held := self.locks(run_id, seen)) else {}),
            "unused_answers": sorted(set(supplied) - {*result.used, *checked}), **({"feedback": feedback} if feedback else {}),
        }
        if result.status == "NEEDS":
            return {**report, "needs": self._needs(result), "candidates": list(views.values()), **common}
        used = [answers[key] for key in result.used]
        content = {
            **review.arrange(result.delivery, views, lacking), "comparisons": dump(cie.compare(seen.features).assessments), **common,
            "notices": [
                *self._known_limits(pool["executors"]), *review.notices(seen.features, used, progress, pictures, gaps),
                *(review.reassigned(item) for item in changed), *review.owed(account), *([parted] if parted else [])],
            **({"reassigned": changed} if changed else {}),
            # 问题 ID → 所依据的判断原件。更正之后，旧清单仍能查到当时的判断。
            "judgments": {item.question_id: digest(item) for item in used},
        }
        key = review.snapshot_id(content)
        self.harness.record(run_id, mode("delivery", stand_in), key, content)
        if matrix.views:
            for offer in result.offers:
                self.harness.record(run_id, "question", offer.id, offer)
            report |= {
                "receipt": Receiver(self.harness, run_id).check(content), "choices": self.choices(run_id, stand_in, ceas),
                "offers": [{"question_id": q.id, "direction": q.subject.partition(":")[0], "text": q.text, "members": list(q.materials[2:])}
                           for q in result.offers]}
        return {**report, "delivery": key, **content}

    def _known_limits(self, executors) -> tuple[str, ...]:
        if isinstance(self.notices, dict):
            return tuple(self.notices[name] for name in executors if name in self.notices)
        return tuple(self.notices)

    # ---- 反馈改派 ----

    def _weigh(self, run_id: str, then: Weighing | None = None) -> Weighing | None:
        """预先规划模式返回 None。then 是刚作出决定时的情况：再核时只看依据变没变，自己正在发的这几份和它们占去的余量不算变化。"""
        spec, matrix, plan, _ = self._saved(run_id)
        if plan.mode == "PREPLAN":
            return None
        sealed = parse(TaskPlan, self.harness.recorded(run_id, "plan")["plan"])
        view, place = accepted(self.harness.query(run_id)), next(iter(plan.held), None)
        mine = parts(view["positions"], place)
        went = [request for request in mine if request["taken"] is not False]
        sent, unclear = then.sent if then else bool(went), None
        if went and all(request["taken"] is None or request["state"] in LOST and request["state"] != "sent" for request in went):
            unclear = LOST.get(went[-1]["state"], "它已经停止，没有结果")
        revoked = any(item["position"] == "整个运行" or item["position"].startswith(f"{place}/") for item in view["revoked"])
        taken = next((item["run"] for item in view["continued"] if item["position"].startswith(f"{place}/")), None)
        closed = f"已由运行 {taken} 接续" if taken else "已撤权" if revoked else "授权已到期" if self.harness.clock() >= view["expires_at"] else None
        assigned = self.harness.recorded(run_id, "assignment").get(place)
        # 登记了还没发的，占用随时可以让出，不算用掉。
        held = sum((Counter(request["reserved"]) for request in mine if request["state"] == "reserved"), Counter())
        left = {name: max(amount + held[name], 0) for name, amount in view["balance"].items()}
        if then:
            left = then.left
        elif sent and assigned and assigned["task"]:
            # 已经派发的，按当初的余量重算，看依据还在不在。
            left = assigned["basis"]["resources"]
        row = next((row for row in plan.rows if f"{row.batch}/{row.opportunity}" == place), None)
        rest = bool(row) and len({request["position"] for request in went}) < next(task.outputs for task in plan.tasks if task.id == row.task_id)
        seen, places, _ = self._look(run_id)
        progress = review.progress(plan, accepted(self.harness.candidates(run_id)), lambda task, slot: None)
        followed = review.follow(plan, matrix, progress, seen.features, seen.verdicts, seen.gaps, seen.doubts)
        if followed.status != "OK":
            raise ContractError(f"搜索状态与记录不一致：{followed.reasons[0]}")
        probes, pictures = self._contrasts(run_id, view["positions"], places, seen.gaps), places.pictures()
        begun = self.harness.clock() if view["started_at"] is None else view["started_at"]
        # 留下的任务还要构思和出图两步，授权到期前得给它们留出时间，否则等到最后反而派发不了。
        last = view["expires_at"] - 2 * self.harness.recorded(run_id, "input")["grant"]["request_timeout_s"]
        until, kinds = min(begun + spec.wait_s, last), {"finding": Finding, mode("reassign", self.rehearsal(run_id)): Confirmation}
        late = bool(place) and not sent and self.harness.clock() >= until
        timely = {key: body for name in kinds for key, body in self.harness.recorded(run_id, name, before=until).items()} if late else {}

        def compute(answers) -> ReassignResult:
            """生效的条件都在这里核：依据现在还成立，图还打得开，余量还够，回答是在时限之前作出的。"""
            result = cie.reassign(
                spec, matrix, sealed, followed.state, left, pick(answers, Finding), pick(answers, Confirmation), probes, pictures)
            if result.status in ("INVALID_INPUT", "UNSUPPORTED") or not (sent or late):
                return result
            idle = tuple(
                replace(step, outcome="needless", reason="这个机会已经派发，不再执行" if sent else "等到时限，不再执行")
                if step.outcome in ("run", "waiting") else step for step in result.ablations)
            change = result.change
            given = {item.question_id: dump(item) for item in answers if isinstance(item, tuple(kinds.values()))}
            if sent or (change and all(timely.get(key) == given[key] for key in (change.finding, change.confirmation))):
                return replace(result, ablations=idle)
            return replace(
                result, status="OK", change=None, waiting=(), needs=(), offers=(), members=(), relation=None, ablations=idle,
                reasons=(*result.reasons, "等到时限，改派的依据还没有齐全") if change or result.waiting else result.reasons)
        sure = any(request["taken"] for request in went)
        over = None
        if not sure and any(request["state"] == "abandoned" for request in went):
            # 停位之后才到的结果只用于对账，不会再算成收下，所以只等还没有停位的。
            waiting = any(request["state"] in ("sent", "unknown") for request in went)
            over = "用户已放弃说不清的一份，" + (
                f"{'其余几份先不发。对账查明另一份已经收下，才会做完其余的；' if rest else '另一份还在对账，'}没有收下或到截止仍查不清，就到此为止。"
                if waiting else f"{'其余几份不再发出，' if rest else ''}这个机会到此为止。")
        return Weighing(place, compute, kinds, left, sent, sure, unclear, rest, over, closed, assigned, until, late)

    def _settle(self, run_id: str) -> tuple[set[str], object, list[dict]]:
        """留下的机会该做什么，只在这里决定：依据齐全就登记替换，依据没了就换回原来的任务，还在等就先留着。

        返回这次仍要留着的机会、发出时再核一次的办法，和没有被受理的项。
        """
        found, refused = self._weigh(run_id), []
        if not found or not found.place:
            return set(), None, []
        if found.sent:
            result = self._amended(run_id, found, {})[0]
        else:
            result = self._ask(run_id, found, {})
            for step in result.ablations:
                if step.outcome == "run":
                    refused += self._contrast(run_id, step)
            if refusal := self._enlist(run_id, found, result):
                return {found.place}, None, [*refused, refusal]
        aim = found.aim(result)
        return (set() if aim else {found.place}), aim and self._still(run_id, found, aim), refused

    def _enlist(self, run_id: str, found: Weighing, result: ReassignResult) -> dict | None:
        """让登记的替换与现在的决定一致：依据齐全就登记，依据没了就撤回。登记不上时返回原因。"""
        basis, old = result.change and {
            **{name: value for name, value in dump(result.change).items() if name != "task"}, "resources": found.left}, found.basis
        same = old and basis and {**old, "resources": None} == {**basis, "resources": None}
        # 依据变了先撤回旧的，再登记新的。在两步之间中断，就是原来的任务，下次照样重算。
        for given in () if same else (*([(None,)] if old else []), *([(result.change.task, basis)] if basis else [])):
            done = self.harness.assign(run_id, found.place, *given)
            if done["status"] != "OK":
                return {"position": found.place, "status": done["status"], "reason": done["reason"]}
        return None

    def facing(self, run_id: str, place: str) -> tuple:
        """这个还没有派发的机会，别的运行要接过去时该做哪一项任务。留作改派的，与 _settle 用同一个决定，只看不登记。

        用户明确要续做，就不再等：依据齐全的接替代任务，其余的都接原计划的任务。
        一并返回据以决定的情况，不是留作改派的为空。
        """
        sealed = parse(TaskPlan, self.harness.recorded(run_id, "plan")["plan"])
        row = next(row for row in sealed.rows if f"{row.batch}/{row.opportunity}" == place)
        task = next(task for task in sealed.tasks if task.id == row.task_id)
        found = self._weigh(run_id)
        if not found or found.place != place or found.sent:
            return task, None, None
        result = self._amended(run_id, found, {})[0]
        return (result.change.task if result.change else task), found, result

    def _still(self, run_id: str, found: Weighing, aim: tuple):
        """发出时再核：把同一个决定再算一次，结果不同就不放行。只看结果，不影响结果的变化不拦。

        确有一份收下了，其余几份跟着做。到了时限才按原计划的，之后怎样都不再改派，不必再核。
        """
        def still():
            now = self._weigh(run_id, found)
            if not now.sure and now.aim(self._amended(run_id, now, {})[0]) != aim:
                raise Refused("CONFLICT", f"机会 {number(found.place)} 的依据刚变过，须重新决定")
        return None if found.sure or (found.late and aim == PLANNED) else still

    def _again(self, run_id: str, request_id: str):
        """用户指明再执行一次的这一笔，属于留下的机会、又还没有派发的，须正是现在该做的那一项。返回发出时再核一次的办法，不属于的返回空。

        接续的构思须仍合封存时的锁定，预览图的待发内容须合现在的锁定。
        """
        request = accepted(self.harness.query(run_id, request_id))["request"]
        if request["task"]["use"] == "preview":
            return self._steady(run_id, parse(ExecutionTask, request["task"]))
        if request["task"]["source"] and self._saved(run_id)[0].round > 1:
            self._unparted(run_id)
            return lambda: self._unparted(run_id)
        found = self._weigh(run_id) if request["task"]["source"] and request["taken"] is False else None
        if not found or request["position"].rpartition("/")[0] != found.place:
            return None
        result = self._amended(run_id, found, {})[0]
        if found.aim(result) != found.doing or request["task"]["task_id"] not in {row.task_id for row in self._saved(run_id)[2].rows}:
            raise Refused("CONFLICT", f"请求 {request_id} 从未被收下，按现在的依据不再发出。{self._next(run_id, found, result)}")
        return self._still(run_id, found, found.doing)

    def _agreeable(self, run_id: str, given: Confirmation) -> None:
        """首次同意改派能不能存下：执行端还没有收下过，没过时限，授权有效，而且把它算进去，正好据此改派。"""
        found = self._weigh(run_id)
        name = f"机会 {number(found.place)}"
        if found.sent:
            if found.doing[-1] == given.question_id:
                return
            raise Refused("CONFLICT", f"{name} " + (
                "已经交给执行端，还说不清是否收下，不能再改派" if found.unclear else "已经派发，来不及改派"))
        if found.closed:
            raise Refused("DENIED", f"{name} 没有派发，{found.closed}，不会再派发")
        if found.late:
            raise Refused("DENIED", f"等用户确认的时限已过，{name} 按原计划执行")
        result = self._amended(run_id, found, {given.question_id: given})[0]
        if aimed(result.change)[-1] != given.question_id:
            raise Refused("CONFLICT", f"这次同意没有存下，按现在的图、判断和余量还不能据此改派：{'；'.join([*result.waiting, *result.reasons])}")

    def _mergeable(self, run_id: str, asked: dict) -> None:
        """首次同意合并能不能存下：依据的图都还打得开，就是问的时候那几张。没有视图、只靠文字的不用核。"""
        spec, matrix, *_ = self._saved(run_id)
        if matrix.views and not cie.merging(spec, matrix, asked, self._look(run_id)[0].features):
            raise Refused("CONFLICT", "这次同意没有存下：这一组依据的图打不开，或者图和判断后来变了，请回到现在的清单再确认")

    def _ask(self, run_id: str, found: Weighing, supplied: dict) -> ReassignResult:
        """核对一遍，登记要问的问题，存下实际采用的回答。这一问不交给模型。"""
        result, _ = self._resolve(run_id, found.kinds, found.compute, supplied)
        if result.status in ("INVALID_INPUT", "UNSUPPORTED"):
            raise ContractError(result.reasons[0])
        for offer in result.offers:
            self.harness.record(run_id, "question", offer.id, offer)
        return result

    def _amended(self, run_id: str, found: Weighing, supplied: dict) -> tuple[ReassignResult, list[str]]:
        """只按已有的回答重算，不提问。主责对已经答过的问题作出更正的，存下来。用户的同意只算进去，由 confirm 去存。"""
        saved = {key: parse(cls, body) for kind, cls in found.kinds.items() for key, body in self.harness.recorded(run_id, kind).items()}
        fixed = {key: item for key, item in supplied.items() if isinstance(item, Finding) and key in saved}
        agreed = {key: item for key, item in supplied.items() if isinstance(item, Confirmation)}
        result = found.compute(tuple({**saved, **fixed, **agreed}.values()))
        if result.status in ("INVALID_INPUT", "UNSUPPORTED"):
            raise ContractError(result.reasons[0])
        for key, item in fixed.items():
            self.harness.record(run_id, "finding", key, item, revise=True)
        return result, list(fixed)

    def _feedback(self, run_id: str, supplied: dict | None) -> tuple[dict | None, tuple, list[dict]]:
        """留下的机会现在是什么情况，用到了哪些回答，以及换过的任务。

        supplied 为 None 时只查看，不登记问题。已经派发的也不再提问，只看当初的依据还在不在，主责仍可更正。
        """
        found = self._weigh(run_id)
        if not found:
            return None, (), []
        if supplied is None or found.sent:
            result, amended = self._amended(run_id, found, supplied or {})
        else:
            result, amended = self._ask(run_id, found, supplied), []
        changed, stale, basis = [], found.stale(result.change), found.basis
        if basis:
            task = found.assigned["task"]
            changed.append({
                **{name: basis[name] for name in ("opportunity", "planned", "ground", "want", "candidates", "finding", "confirmation", "stand_in")},
                "task_id": task["id"], "text": task["text"], "sent": found.sent, "stale": stale})
        open_ = not found.sent
        return {
            "opportunity": found.place, "sent": found.sent, "until": found.until if open_ else None, "next": self._next(run_id, found, result),
            "assigned": changed[0] if changed else None,
            "waiting": list(result.waiting) if open_ else [], "reasons": list(result.reasons) if open_ else [],
            "needs": self._needs(result) if open_ else [],
            "offers": [{"question_id": q.id, "text": q.text, "members": list(result.members), "relation": result.relation} for q in result.offers] if open_ else [],
            "ablations": dump(result.ablations),
        }, (*result.used, *amended), changed

    def _owed(self, run_id: str, only: str | None = None, gaps=None) -> dict[str, int]:
        """计划里的任务从现在到出齐图还要用多少，only 时只算那一个机会。系统自己提出的对照图和模型判断要先给它们留够。

        留下的机会还没派发时按原任务从头算，替代任务不会比它多。结果还没回来的算上它要出的图，确认未受理的还要重发一次。gaps 是现在还缺的图，已经算过就直接给。
        """
        _, matrix, plan, _ = self._saved(run_id)
        tasks, found = {task.id: task for task in plan.tasks}, Counter()
        positions = self.harness.query(run_id)["positions"]
        places = {item["position"]: item for item in positions}
        for row in plan.rows:
            name = f"{row.batch}/{row.opportunity}"
            if only and name != only:
                continue
            fixed = name not in plan.held or any(request["taken"] is not False for request in parts(positions, name))
            task = tasks[row.task_id if fixed or not row.replaces else row.replaces]
            pictures = len(cie.needed(matrix, task))
            for slot in (f"s{i}" for i in range(1, task.outputs + 1)):
                place = places.get(f"{name}/{slot}") if fixed else None
                if not place or place["state"] == "not_accepted":
                    found.update({**self._share(task, slot), "calls": 1})
                if not place or place["state"] in ("reserved", "sent", "unknown", "not_accepted"):
                    found.update({"calls": pictures, "images": pictures})
        if not only:
            using = {item["id"] for item in accepted(self.harness.candidates(run_id))["candidates"]}
            for name, place in places.items():
                if place["state"] == "not_accepted" and place["requests"][-1]["run_id"] == run_id and name.partition("/")[0] in using:
                    found.update(place["requests"][-1]["reserved"])
            missing = len(self._drawable(run_id, self._look(run_id)[0].gaps if gaps is None else gaps))
            found.update({"calls": missing, "images": missing})
        return dict(found)

    def _next(self, run_id: str, found: Weighing, result: ReassignResult) -> str:
        """用一句话说明留下的机会接下来怎样。没有后台进程，不执行 resume 就不会派发。"""
        if not found.place:
            return f"这次运行不会改派，全部任务照常派发：{'；'.join(result.reasons)}"
        name = f"机会 {number(found.place)}"
        doing, stale = f"{'改派后' if found.basis else '原计划'}的任务", found.stale(result.change)
        if found.unclear:
            rest, lapsed = found.rest and not found.sure, ""
            if found.over:
                lapsed = found.over
            elif stale:
                lapsed = "改派的依据后来变了：还没收下的不会再收下，对账查明后按现在的依据重新决定；已经收下的来不及换回。" + (
                    "其余几份先不发，等这一份查清。" if rest else "")
            return f"{name} 的请求已经交给执行端，说不清是否收下、有没有结果，按可能已经收下处理，不换任务。交出去的是{doing}。{lapsed}{found.unclear}"
        if found.sent:
            lapsed = "。改派的依据后来变了，已经来不及换回，成果照常保留" if stale else ""
            return f"{name} 已经派发，执行的是{doing}{lapsed}"
        if found.closed:
            return f"{name} 没有派发，{found.closed}，不会再派发"
        if result.change:
            return f"{name} 的改派依据已经齐全，执行 resume 就会换任务并派发"
        if not result.waiting:
            left = self.harness.balance(run_id)
            short = [key for key, amount in self._owed(run_id, found.place).items() if amount > left.get(key, 0)]
            return f"{name} 不改派：{'；'.join(result.reasons)}。执行 resume 就会按原计划派发" + (
                f"，不过 {'、'.join(short)} 的余量不够做完，原任务也可能派发不了或出不了图" if short else "")
        until = time.strftime("%Y-%m-%d %H:%M", time.localtime(found.until))
        return f"{name} 留着没有派发：{'；'.join(result.waiting)}。最晚等到 {until}，到时须执行 resume 才会按原计划派发，不会自动执行"

    def _contrasts(self, run_id: str, positions, places: review.Places, gaps) -> tuple[ProbeResult, ...]:
        """各次对照目前的结果。现在出不了图的，记为没有得到，不一直等。没有被受理的等于还没做，仍有必要才重发。"""
        found, records = [], self.harness.recorded(run_id, "probe")
        for place in positions:
            if place["use"] != "probe":
                continue
            last = place["requests"][-1]
            key = place["position"].partition("/")[0]
            record = records[key]
            if last["state"] in ("sent", "unknown"):
                state = {"state": "pending"}
            elif last["state"] in ("reserved", "not_accepted"):
                if not place["barred"]:
                    continue
                state = {"state": "none", "note": place["barred"]}
            elif key in places.contrasts:
                state = {"state": "done", "ref": places.contrasts[key]}
            else:
                state = {"state": "none", "note": last["note"] or "对照图的原件打不开，或不能证明送达"}
            found.append(parse(ProbeResult, {"question_id": record["question_id"], "probe": record["probe"], **state}))
        done, barred = {item.question_id for item in found}, self.harness.barred(run_id, {"images": 1}, "probe", self._owed(run_id, gaps=gaps))
        if barred:
            found += [
                parse(ProbeResult, {"question_id": key, "probe": item["probe"], "state": "none", "note": barred})
                for key, item in self.harness.recorded(run_id, "finding").items() if item["probe"] and key not in done]
        return tuple(found)

    def _contrast(self, run_id: str, step) -> list[dict]:
        """出一张对照图：以这一版现在的图为底，只改一处。它不是新方案，不参加择优。"""
        spec, matrix, _, _ = self._saved(run_id)
        probe = step.probe
        base = next(item for item in self._look(run_id)[1].usable() if (item.candidate, item.view) == (probe.candidate, probe.view))
        item = parse(CandidateVersion, self.harness.recorded(run_id, "candidate")[probe.candidate])
        wanted = contrast(self._bound(run_id, spec, matrix, item), matrix, item, next(view for view in matrix.views if view.id == probe.view), probe.change)
        images = (*spec.images, ImageInput(base.source, base.version, "reference", base.media_type, base.ref))
        content = {"question_id": step.question_id, "probe": dump(probe), "base": base.ref}
        key = "P-" + digest(content)[:16]
        self.harness.record(run_id, "probe", key, content)
        # 上次没有被受理的，现在仍要做，沿用原身份再发。
        return self._submit(run_id, [ExecutionTask(
            schema="execution-task/1", run_id=run_id, project=spec.project, operator=self.harness.operator,
            grant_id=self.harness.recorded(run_id, "input")["grant"]["id"], use="probe", executor=self.harness.executor.name,
            task_id=key, version=digest(content), slot=probe.view, segments=segments(wanted),
            visible=(*wanted, *(image.source for image in images)), must_carry=tuple(line for lines in wanted.values() for line in lines),
            returns=ReturnContract(1, ("caption",), 1), cost={"images": 1}, images=images)], {f"{key}/{probe.view}": {"leave": self._owed(run_id), "resend": True}})

    # ---- 预览图 ----

    def _admit(self, run_id: str, images, paths: dict) -> None:
        """登记委托里的图片，核对就是委托写明的那一份。"""
        known = {item["ref"] for item in self.harness.recorded(run_id, "image").values()}
        for image in images:
            if image.ref in known:
                continue
            if image.source not in paths:
                raise Refused("INVALID_INPUT", f"图片 {image.source} 还没有登记，须给出它在本机的路径")
            found = accepted(self.harness.admit_image(run_id, paths[image.source], image.source, image.version))["image"]
            if (found["ref"], found["media_type"]) != (image.ref, image.media_type):
                raise Refused("INVALID_INPUT", f"图片 {image.source} 与委托写明的不是同一份文件")

    def _places(self, run_id: str, matrix: Matrix, candidates) -> review.Places:
        if not matrix.views:
            return review.Places((), (), {}, candidates, {}, None)
        drawn = accepted(self.harness.previews(run_id))
        return review.Places(
            drawn["previews"], accepted(self.harness.query(run_id))["positions"],
            self.harness.recorded(run_id, "revision"), candidates, self.harness.recorded(run_id, "look"),
            functools.cache(lambda key: self._issue(self.harness.query(run_id, key)["request"]["task"])), drawn["contrasts"],
            (self.harness.recorded(run_id, "input").get("continuation") or {"candidates": ()})["candidates"],
            run_id, lambda keys: self.harness.elsewhere(run_id, "look", keys))

    def _observe(self, run_id: str, spec, matrix, plan, candidates, places: review.Places, answers):
        """按给定的判断认出特征、合格判断和还不能用的图，连同每项锁定现在有没有效。

        看图的结论随即记回图位，直到没有变化，改版因此接到上一版刚看出的问题。
        """
        given, carry = [pick(answers, cls) for cls in (Observation, Appraisal, Viewing)], self.harness.recorded(run_id, "input").get("continuation")
        brought = {item["candidate"]: item["held"] for item in carry["candidates"]} if carry else {}

        def look(places: review.Places, locks):
            while True:
                seen = cie.observe(spec, matrix, plan.tasks, candidates, *given, places.pictures(), locks, brought)
                if not places.learn(seen.features):
                    return seen
        locks, active = (), self._active(run_id)
        if active:
            locks = self._standing(run_id, matrix, active, candidates, look(copy.copy(places), ()).features)
        seen = look(places, locks)
        return replace(seen, gaps=tuple(
            replace(gap, request_id=next(iter(places.chain(gap.candidate, gap.view)[-1:]), None)) for gap in seen.gaps))

    @staticmethod
    def _issue(task: dict) -> str | None:
        """重出这张图时写明要改正的问题。"""
        text = next((part["text"] for part in task["segments"] if part["source"] == ISSUE), None)
        return text and text.partition("：")[2].rpartition("\n")[0]

    def _look(self, run_id: str) -> tuple:
        """只凭已保存的判断认出目前的特征、合格判断和还不能用的图，不提问。连同图位和各方案现在的 CEA 一起返回。"""
        spec, matrix, plan, _ = self._saved(run_id)
        candidates = parse(tuple[CandidateVersion, ...], accepted(self.harness.candidates(run_id))["candidates"], "候选")
        places = self._places(run_id, matrix, candidates)
        answers = [parse(cls, body) for name, cls in (ANSWERS[kind] for kind in ("observation", "appraisal", "viewing"))
                   for body in self.harness.recorded(run_id, name).values()]
        found = self._observe(run_id, spec, matrix, plan, candidates, places, answers)
        if found.status not in ("OK", "NEEDS"):
            raise ContractError(f"已保存的判断与记录不一致：{found.reasons[0]}")
        return found, places, self._dossiers(spec, matrix, plan, candidates, places.usable(), found)

    @staticmethod
    def _dossiers(spec, matrix, plan, candidates, pictures, seen) -> dict[str, dict]:
        """各方案现在的 CEA。图、观察、评价有任何一处变了，它就是另一份，选定和复核都以此为准。"""
        tasks, lacking = {task.id: task for task in plan.tasks}, review.waiting(matrix, seen.gaps)
        features, verdicts = ({item.candidate: item for item in items} for items in (seen.features, seen.verdicts))
        return {
            item.id: dossier(
                review.binding(spec, matrix, item, tasks[item.task_id], seen), item, review.candidate_view(item, (), tasks, features, verdicts),
                [found for found in pictures if found.candidate == item.id], lacking.get(item.id, ()))
            for item in candidates}

    def _draw(self, run_id: str, resend: bool = False) -> list[dict]:
        """补齐从来没有出过、也没有沿用的必要视图，返回没有被受理的项。出过的不自动重画，由用户用 redo 明确要求。

        别的运行为同一张图发过、已停止又没有图的，接着它补一次。还没有核实停止的不补，写明在等哪一笔。
        resend 表示登记过而从未被收下、锁定又变了的，改按现在的内容发。内容没变的 Harness 已经重试过。
        """
        spec, matrix, plan, _ = self._saved(run_id)
        if not matrix.views:
            return []
        gaps = self._look(run_id)[0].gaps
        wanted, places = self._drawable(run_id, gaps), {item["position"]: item for item in self.harness.query(run_id)["positions"]}
        others = [
            {"position": key, "status": "CONFLICT", "reason": places[key]["next"]} for key in (f"{gap.candidate}/{gap.view}" for gap in gaps)
            if key in places and places[key]["requests"][-1]["run_id"] != run_id and not places[key]["items"] and not places[key]["follow"]]
        permitted = self._permitted(run_id)
        others += [
            {"position": f"{gap.candidate}/{gap.view}", "status": "DENIED", "reason": "这次接续没有获准补这张图。要补请另开接续，用 --view 写明它"}
            for gap in gaps if not gap.request_id and not permitted(gap)]
        tasks, how = [], {}
        for gap, follow in wanted:
            tasks.append(self._preview(run_id, spec, matrix, gap.candidate, gap.view))
            how[f"{gap.candidate}/{gap.view}"] = {"again": follow}
        for key in self._guards(run_id) if resend else ():
            row = self.harness.query(run_id, key)["request"]
            name, _, view = row["position"].partition("/")
            if row["taken"] is not False or row["task"]["use"] != "preview" or not any((gap.candidate, gap.view) == (name, view) for gap in gaps):
                continue
            try:
                task = self._preview(run_id, spec, matrix, name, view, self._issue(row["task"]))
            except Refused as refusal:
                others.append({"position": row["position"], "status": refusal.status, "reason": refusal.reason})
                continue
            if dump(task) != row["task"]:
                tasks.append(task)
                how[row["position"]] = {"again": {"predecessor": key, "reason": "changed"}}
        for task in tasks:
            how[f"{task.task_id}/{task.slot}"]["still"] = self._steady(run_id, task)
        return others + self._submit(run_id, tasks, how)

    def _drawable(self, run_id: str, gaps) -> list[tuple]:
        """现在该由这次运行自动补的图，和要接着哪一笔。能不能接着补由 Harness 给出（follow）。

        自己出过又没有得到图的不自动再补，由用户决定。接续时，带来的方案只补获准的视图。要守的锁定待复核的，先不补。
        """
        doubtful = {item.candidate for item in self._look(run_id)[0].doubts} if gaps and self._active(run_id) else set()
        permitted, places = self._permitted(run_id), {
            item["position"]: item["follow"] for item in self.harness.query(run_id)["positions"]
            if item["use"] == "preview" and all(row["run_id"] != run_id for row in item["requests"])}
        found = [(gap, places.get(f"{gap.candidate}/{gap.view}")) for gap in gaps if permitted(gap) and gap.candidate not in doubtful]
        return [(gap, follow) for gap, follow in found if not gap.request_id or follow]

    def _permitted(self, run_id: str):
        """这张图准不准由这次运行自动补。自己做出的方案都准，接续带来的只准写明的。"""
        carry = self.harness.recorded(run_id, "input").get("continuation") or {"candidates": (), "views": None}
        brought, allowed = {item["candidate"] for item in carry["candidates"]}, carry["views"]
        return lambda gap: allowed is None or gap.candidate not in brought or f"{gap.candidate}/{gap.view}" in allowed

    def _bound(self, run_id: str, spec, matrix, item: CandidateVersion):
        """只带这一版现在要守的固定项：所属任务的，加上现在有效、它又要守的锁定。锁定待复核的，先不出图。"""
        task = next(task for task in self._saved(run_id)[2].tasks if task.id == item.task_id)
        seen = self._look(run_id)[0] if self._active(run_id) else ObserveResult("OK")
        if doubt := next((found for found in seen.doubts if found.candidate == item.id), None):
            raise Refused("CONFLICT", doubt.reason)
        return review.binding(spec, matrix, item, task, seen)

    def _preview(self, run_id: str, spec, matrix, candidate: str, view: str, issue: str | None = None) -> ExecutionTask:
        """按候选版本和视图确定位置，换行列或名次都不会变成另一张图。"""
        item = parse(CandidateVersion, self.harness.recorded(run_id, "candidate")[candidate])
        wanted = picture(self._bound(run_id, spec, matrix, item), matrix, item, next(known for known in matrix.views if known.id == view), issue)
        return ExecutionTask(
            schema="execution-task/1", run_id=run_id, project=spec.project, operator=self.harness.operator,
            grant_id=self.harness.recorded(run_id, "input")["grant"]["id"], use="preview", executor=self.harness.executor.name,
            task_id=candidate, version=candidate, slot=view, segments=segments(wanted),
            visible=(*wanted, *(image.source for image in spec.images)),
            must_carry=tuple(line for lines in wanted.values() for line in lines),
            returns=ReturnContract(1, ("caption",), 1), cost={"images": 1}, images=spec.images)

    def _redraw(self, run_id: str, task: ExecutionTask, again: dict, issue: str | None, candidate: str | None) -> tuple:
        """返回重出的任务和它接续的前序。沿用上一版图的改版，在自己的位置上头一次出图，没有前序。"""
        spec, matrix, _, _ = self._saved(run_id)
        places, view, request_id = self._look(run_id)[1], task.slot, again["predecessor"]
        sharing = places.sharing(task.task_id, request_id)
        if sharing and not candidate:
            raise Refused("INVALID_INPUT", f"这张图由 {'、'.join([task.task_id, *sharing])} 共用，请用 candidate 写明要改哪一版")
        owner = candidate or task.task_id
        chain = places.chain(owner, view)
        if request_id not in chain:
            way = f"现在应接续 {chain[-1]}" if chain else "它还没有出过图，用 resume 补齐"
            raise Refused("INVALID_INPUT", f"请求 {request_id} 不是 {owner} 的 {view} 图所用的，{way}")
        wanted, now, then = places.wanted(owner, view, request_id, issue), places.now.get((owner, view)), chain.index(request_id) + 1
        # 沿用的图对上一版已经交齐，没有缺项或组包可补，改版要自己另出就是要求重出。
        asked = again["reason"] == "user_request" or owner != task.task_id
        if asked and not wanted and now and now["request_id"] == request_id and not now.get("lost"):
            raise Refused("INVALID_INPUT", "重出预览图须写明原来的图有什么问题")
        found = self._preview(run_id, spec, matrix, owner, view, wanted)
        if then < len(chain) and self.harness.query(run_id, chain[then])["request"]["task"] != dump(found):
            raise Refused("CONFLICT", f"请求 {request_id} 已经按别的要求重出过，再要改请以 {chain[-1]} 为前序")
        return found, again if task.task_id == owner else None

    def _record(self, run_id: str, name: str) -> dict:
        kind, _, key = name.partition("/")
        found = self.harness.recorded(run_id, kind)
        if key not in found:
            raise Refused("NOT_FOUND", f"运行 {run_id} 没有记录 {name}")
        return {"status": "OK", "run_id": run_id, "record": name, "content": found[key]}

    def _saved(self, run_id: str) -> tuple[SearchSpec, Matrix, TaskPlan, str]:
        """规范、矩阵、现行计划和封存计划的引用。改派过的机会，现行计划里就是换过的任务。

        规范里连同计划封存时的锁定要求，用来读懂带着它们派发的任务。
        """
        inputs = self.harness.recorded(run_id, "input")
        spec, matrix = parse(SearchSpec, inputs["spec"]), parse(Matrix, inputs["matrix"])
        if "continuation" in inputs and not self.harness.recorded(run_id, "plan"):
            # 接续还没有封存计划时，先按带来的方案看。
            return spec, matrix, self._begun(spec, matrix, parse(Continuation, inputs["continuation"])), None
        plan, ref = self.harness.current_plan(run_id)
        return replace(spec, past=(*spec.past, *(cie.holding(matrix, lock) for lock in plan.locks))), matrix, plan, ref

    def _begun(self, spec: SearchSpec, matrix: Matrix, carry: Continuation) -> TaskPlan:
        before = self.harness.recorded(carry.parent, "input")["matrix"]
        places = {item.position: item.task for item in carry.candidates}
        found = cie.inherit(spec, matrix, before, sorted(places.items()))
        if found.status != "OK":
            raise Refused(found.status, found.reasons[0])
        return found.plan

    def _task(self, run_id, spec, matrix, plan, plan_ref, row, slot) -> ExecutionTask:
        grant = parse(Grant, self.harness.recorded(run_id, "input")["grant"])
        chosen = next(task for task in plan.tasks if task.id == row.task_id)
        spec = spec.bound(chosen.constraints)
        wanted = statements(spec, matrix, chosen)
        return ExecutionTask(
            schema="execution-task/1", run_id=run_id, project=spec.project, operator=self.harness.operator,
            grant_id=grant.id, use="ideation", executor=self.harness.executor.name,
            task_id=row.task_id, version=row.task_ref, slot=slot,
            segments=self.express(spec, matrix, chosen), images=spec.images,
            visible=(*wanted, *(image.source for image in spec.images)), must_carry=tuple(line for lines in wanted.values() for line in lines),
            returns=ReturnContract(1, FIELDS), cost=self._share(chosen, slot),
            source=SearchSource(plan_ref, row.batch, row.opportunity, row.task_ref),
        )

    @staticmethod
    def _share(task, slot: str) -> dict[str, int]:
        """TaskSpec 的资源估计是整行的，逐份执行时按份分摊，余数记在第一份。"""
        first = slot == "s1"
        return {name: amount // task.outputs + (amount % task.outputs if first else 0) for name, amount in task.cost.items()}

    def _dispatch(self, run_id: str, kept: set[str], still, resend: bool = False) -> list[dict]:
        """提交现行计划中还没有交出去的位置，kept 里的机会先留着。并发由授权限定，返回未被受理的项。

        换了任务的位置，以从未被收下的那一笔为前序接着发。任务没换的沿用原来的身份，其中留下的机会由 resend 决定是否再发，其余的 Harness 已经重试过。
        留下的机会发出时用 still 再核一次。接续的任务带着封存时的锁定，锁定后来变了就不发，登记和收下时各核一次。
        """
        spec, matrix, plan, plan_ref = self._saved(run_id)
        if reason := self._parted(run_id):
            return [{"position": f"{plan.rows[0].batch}/{plan.rows[0].opportunity}", "status": "DENIED", "reason": reason}]
        places = {item["position"]: item for item in self.harness.query(run_id)["positions"]}
        outputs = {task.id: task.outputs for task in plan.tasks}
        fresh, how = [], {}
        for row in plan.rows:
            place = f"{row.batch}/{row.opportunity}"
            for position, slot in ((f"{place}/s{i}", f"s{i}") for i in range(1, outputs[row.task_id] + 1) if place not in kept):
                known = places.get(position)
                before = known and known["requests"][-1]
                if before and before["taken"] is not False:
                    continue
                same = before and self.harness.query(run_id, before["request_id"])["request"]["task"]["task_id"] == row.task_id
                if same and not (resend and known["conditional"]):
                    continue
                follows, reason = (before["predecessor"], before["reason"]) if same else (before and before["request_id"], "user_request")
                how[position] = {
                    "again": {"predecessor": follows, "reason": reason} if follows else None,
                    "still": still if place in plan.held else (lambda: self._unparted(run_id)) if spec.round > 1 else None, "resend": resend}
                fresh.append(self._task(run_id, spec, matrix, plan, plan_ref, row, slot))
        return self._submit(run_id, fresh, how)

    def _submit(self, run_id: str, tasks: list[ExecutionTask], how: dict[str, dict] | None = None) -> list[dict]:
        """在授权的并发内提交，返回没有被受理的项。how 是各位置提交时另给 Harness 的条件。"""
        if not tasks:
            return []
        workers = self.harness.recorded(run_id, "input")["grant"]["concurrency"]
        named = [(f"{f'{task.source.batch}/{task.source.opportunity}' if task.source else task.task_id}/{task.slot}", task) for task in tasks]
        with ThreadPoolExecutor(max_workers=min(workers, len(tasks))) as pool:
            answers = list(pool.map(lambda item: self.harness.submit(item[1], **(how or {}).get(item[0], {})), named))
        return [
            {"position": position, "status": answer["status"], "reason": answer["reason"]}
            for (position, _), answer in zip(named, answers) if answer["status"] != "OK"]

    def _report(self, run_id: str, refused: list[dict]) -> dict:
        inputs, seen = self.harness.recorded(run_id, "input"), None
        report = {"status": "OK", "run_id": run_id, **({"rehearsal": True} if self.rehearsal(run_id) else {}), "complete": False, "plan": None}
        if self.harness.recorded(run_id, "plan") or "continuation" in inputs:
            # 不看图、又没有约定要补什么的，完成与否只看有没有收齐，不必认特征，也不存候选。
            spec, matrix, *_ = self._saved(run_id)
            keep = bool(matrix.views or spec.wanted or "continuation" in inputs)
            seen = self._look(run_id)[0] if keep else ObserveResult("OK")
            account = self._account(matrix, self._followed(run_id, seen, keep))
        view = accepted(self.harness.query(run_id))
        if "plan/plan" in view["records"]:
            saved = dump(self.harness.current_plan(run_id)[0])
            tasks = {task["id"]: task for task in saved["tasks"]}
            brief = ("direction", "operator", "parameters", "opens", "text")
            report["plan"] = {
                "rows": [
                    {"opportunity": row["opportunity"], "task_id": row["task_id"], **{name: row[name] for name in ("replaces", "origin") if name in row},
                     **{name: tasks[row["task_id"]][name] for name in brief}} for row in saved["rows"]
                ],
                "unselected": [
                    {**item, **{name: tasks[item["task_id"]][name] for name in brief}} for item in saved["unselected"]
                ],
                "excluded": saved["excluded"], "unresolved_limits": saved["unresolved_limits"],
                "truncated": saved["truncated"], "ref": view["records"]["plan/plan"],
            }
        if seen:
            report |= account
            if matrix.views:
                report["gaps"] = dump(seen.gaps)
            if held := self.locks(run_id, seen):
                report["locks"] = held
            if parted := self._parted(run_id):
                report["next"] = parted
        if report["plan"]:
            if feedback := self._feedback(run_id, None)[0]:
                report["feedback"] = feedback
        report["positions"] = [
            {"position": p["position"], "use": p["use"], "state": p["state"], "request_id": p["requests"][-1]["request_id"],
             "items": [item["item"] for item in p["items"]],
             "next": f"{p['next']}。{AGAIN[p['use']]}" if p["conditional"] and not p["barred"] else p["next"],
             "note": p["requests"][-1]["note"], "running": p["running"],
             # 别的运行为同一张图花的，不算在这次运行里。
             "settled": [r["settled"] for r in p["requests"] if r["run_id"] == run_id], "requests": [r["request_id"] for r in p["requests"]]}
            for p in view["positions"]
        ]
        # 可用 query --record 调阅的候选和清单。
        kept = sorted(name for name in view["records"] if name.startswith(("candidate/", "delivery/", "cea/", "choice/", "rehearsal-", "assignment/", "probe/")))
        moved = [{"opportunity": place, **item} for place, item in self._moved(run_id, view).items()]
        return {
            **report, "refused": list(refused), "revoked": view["revoked"], **({"continued": moved} if moved else {}),
            "balance": view["balance"], "project_images": view["project_images"], "records": kept}

    def _moved(self, run_id: str, view: dict) -> dict[str, dict]:
        """已由接续运行接过去的机会：哪次运行，在那边是哪个机会。"""
        found = {}
        for item in view["continued"]:
            place = item["position"].rpartition("/")[0]
            row = next(row for row in self.harness.current_plan(item["run"])[0].rows if row.origin == f"{run_id}/{place}")
            found[place] = {"run": item["run"], "as": f"{row.batch}/{row.opportunity}"}
        return found
