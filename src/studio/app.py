"""应用入口指挥循环：保存输入 → CIE 规划 → 保存计划 → 表达并提交 Harness → 需要看图的补齐必要预览 → 汇总。
取回结果后：候选入档 → CIE 认作用、比较、更新状态 → 取得主责判断 → CIE 组织清单 → 保存快照。

每一步都先落盘再往下走，所以中断后只凭运行 ID 就能从已保存的位置继续。
"""

from __future__ import annotations

import copy
import functools
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from itertools import combinations

import cie
from cie.observing import FLAWS
from cie.planning import ALGORITHM
from contracts.codec import ContractError, canonical, digest, dump, parse
from contracts.execution import Decision, ExecutionTask, Grant, ImageInput, ReturnContract, SearchSource
from contracts.review import (
    ABSENT, UNKNOWN, Appraisal, CandidateVersion, Choice, Clash, Confirmation, Continuation, DeliveryPolicy, Echo, Finding, Habit, Interchange, Locking,
    Observation, ObserveResult, Origin, ProbeResult, Ranking, ReassignResult, Reviews, Viewing,
)
from contracts.search import LOCK, Aim, Commission, Judgment, Lock, Matrix, PlanResult, SearchSpec, TaskPlan
from contracts.versions import loaded
from harness import Harness, Moved, Refused
from harness.core import DRAWN
from studio import adapt, apart, experts, review
from studio import earlier as past
from studio.carry import STUCK, Known, Owing, Said, agreed, deadlocked, does, explored, line, omitted, others, owing, prepare, reached, uses
from studio.express import FIELDS, FRAME, ISSUE, NOTE, contrast, express, picture, returns, segments, statements
from studio.intake import freeze
from studio.judge import ModelJudge
from studio.receive import CEA, Receiver, cea_id, dossier
from studio.shelf import MADE, MET, SHIFTED, Barred, onward, refill, retained, stuck, traced

# 问题种类 → 判断的记录种类和类型。
ANSWERS = {
    "shared_limit": ("judgment", Judgment), "observation": ("observation", Observation),
    "appraisal": ("appraisal", Appraisal), "interchange": ("interchange", Interchange), "ranking": ("ranking", Ranking),
    "viewing": ("viewing", Viewing), "finding": ("finding", Finding), "response": ("observation", Observation),
    "habit": ("habit", Habit), "origin": ("origin", Origin), "clash": ("clash", Clash),
    "echo": ("echo", Echo),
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
TAKEN = "约定还缺的作用（{}），已经由运行 {} 在补或补到了，再补用不上。没有派发。请从那次运行接续，或先撤掉它没有做完的"
UNASKED = "这次接续没有获准补这张图。要补请另开接续，用 --view 写明它"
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


def _aim(row, task, agreed) -> Aim | None:
    """这一行冲着约定的哪一类作用去。补缺的照写明的，首次运行和补套数的看任务。一份方案先按一类算，不把一份当成两份。"""
    return row.fills or next((aim for aim in task.fills if (aim.relation, aim.effect) in agreed), None)


@dataclass(frozen=True)
class Weighing:
    """反馈模式下，留下的机会该做什么所需的全部材料。

    sent 表示执行端可能已经收下它，不能再换，只核当初的依据还在不在。其中 sure 表示确有一份收下了，其余几份照做；
    unclear 不为空，是说不清到底收下没有、或收下之后没有下文，写明接下来怎么办。能证明从未收下的不算派发。
    rest 表示还有几份没有交出去。over 不为空，是没有一份确实收下、用户又放弃了说不清的一份，其余几份不发，写明到此为止还是等另一份查清。
    assigned 是已登记的替换。closed 是现在一律不能再派发的原因，其中 moved 是已经转交给别的运行。left 是决定时的余量。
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
    moved: bool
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


def _asked(task: dict) -> dict:
    """出图的要求，去掉程序写的固定说法：重出时的最后一句，和以展示规范为准的那一段。

    问题、方案、视图、图和返回约定都相同就是同一笔，固定说法换过字、后来才有的，也认得出以前登记的。
    """
    fixed = {part["text"].rpartition("\n")[2] for part in task["segments"] if part["source"] in (ISSUE, FRAME)}
    return {**task, "visible": [name for name in task["visible"] if name != FRAME], "must_carry": [line for line in task["must_carry"] if line not in fixed],
            "segments": [{**part, "text": part["text"].rpartition("\n")[0]} if part["source"] == ISSUE else part for part in task["segments"] if part["source"] != FRAME]}


class Studio:
    """ask 是可选的主动询问方式，接收 Question，返回对应的判断。同一问题只会调用一次。

    notices 是接入方已知、须写进每份清单的限制。写成“执行端名称 → 限制”时，只在这次运行实际用到该执行端时写入。
    """

    def __init__(self, harness: Harness, ask=None, express=express, notices=()):
        self.harness, self.ask, self.express, self.notices = harness, ask, express, notices
        harness.describe({name: loaded(name) for name in ("cie", "studio")}, {
            "planning": ALGORITHM, "delivery": dump(DeliveryPolicy()), "image_standard": digest(FLAWS), "cea": CEA})
        # 每次运行现在不该再花的几份。同一份委托的各次运行都没有新事件，就照用。
        self._spared: dict = {}
        # 上一次读好的矩阵和它存着的样子。
        self._read: tuple = (None, None)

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
            answers, known = parse(tuple[Judgment, ...], judgments, "判断"), self._frozen(run_id)
            if not known:
                experts.check(rules)
            with self.harness.lead(run_id, inputs["grant"].request_timeout_s):
                self.harness.open_run(run_id, "search", grant, inputs)
                self._admit(run_id, asked.images, paths or {})
                return self._advance(run_id, answers, dispatch)
        return self._guard(run_id, work)

    def extend(
        self, run_id: str, parent: str, grant, candidates=None, fill=(), resumed=(), views=(), matrix=None, judgments=(), dispatch: bool = True,
        basis: str | None = None, count: int | None = None,
    ) -> dict:
        """从父运行接续：开一次新运行，原样带来指定的方案和它们的图、判断、选定与锁定，只补获准的缺项。父运行的记录不改。

        candidates 是从哪几版接着做，不写就是父运行现在的全部方案。fill 是要补的缺项，每条写 relation 和 effect，占一次机会。
        resumed 是续做的机会，写父运行里的位置（如 b1/o3），只能是从未被收下的。views 是带来的方案获准补的图，写“方案/视图”，None 表示缺的都补。
        count 是连同带来的一共要几套：合格又两两确实不同的先算进去，只新做差的那几套，以前派发过的不重做。与 fill、resumed 分开用。
        委托沿用父运行的。matrix 不写就沿用，写了新版的，带来的任务在新版里的要求须逐字相同。grant 可以是原授权，也可以是新的。
        相同输入重复执行只会续上。资源放不下时返回 GAP 并写明差多少，不减少要补的数量，也不派发。
        basis 是为什么先接着做这几版，留下来供以后查。
        封存计划时就把续做的机会从父运行接过来，dispatch 为假也一样。接的是原计划的任务，用户已同意改派的不能接。
        """
        def work():
            asked = dump({
                "parent": parent, "candidates": None if candidates is None else tuple(candidates), "fill": tuple(fill), "resumed": tuple(resumed),
                "views": None if views is None else tuple(views), "matrix": None if matrix is None else digest(parse(Matrix, matrix)),
                **({"basis": basis} if basis else {}), **({} if count is None else {"count": count})})
            if count is not None and (type(count) is not int or count < 1):
                raise Refused("INVALID_INPUT", "一共要几套（count）须是正整数")
            answers, given = parse(tuple[Judgment, ...], judgments, "判断"), parse(Grant, grant)
            try:
                saved = self.harness.recorded(run_id, "input")
            except Refused:
                saved = None
            if saved and saved.get("asked") != asked:
                raise Refused("CONFLICT", f"运行 {run_id} 已按不同的范围登记，另一次接续请换运行 ID")
            with self.harness.lead(run_id, given.request_timeout_s, alone=True):
                for _ in range(5):
                    # 带来的全部取自父运行的同一时刻：准备期间它又变了，就重新准备。已登记过的沿用当时带来的。
                    mark = None if saved else self.harness.mark(parent)
                    inputs, copies = (saved, ()) if saved else prepare(self, parent, asked, matrix)
                    if not saved:
                        experts.check(inputs["matrix"])
                    if reason := self.harness.unfit(given, uses(inputs)):
                        raise Refused("DENIED", f"{reason}，不能这样接续。没有登记，父运行也没有变")
                    try:
                        self.harness.open_run(run_id, "search", grant, {**inputs, "grant": given}, copies, mark)
                        break
                    except Moved:
                        continue
                else:
                    raise Refused("CONFLICT", f"父运行 {parent} 的判断或决定一直在变，没有登记。请等它停下来再接续")
                return self._advance(run_id, answers, dispatch)
        return self._guard(run_id, work)

    def prepare(
        self, run_id: str, commission, material: dict, grant, expert: str, inventory=None, adjust=(), before=None, paths=None,
        confirm: str | None = None, stand_in: bool = False, declared=None, intake: bool = False,
    ) -> dict:
        """读委托和专业资料，写出使用表、生效委托和矩阵，放在返回的 files 里，后两样直接交给 run。用法见 adapt。

        material 写明 name、version 和 text。重复执行相同的命令只取回，不重发。
        confirm 是用户或主责看过清单和委托原文之后的一句确认，演练时须写明 stand_in。
        declared 是这版资料的专业声明。写了就由程序逐案求值，只有声明里没有的才请模型看，见 declared.py。
        intake 为真时只做委托接收，写出 intake 就停，见 accept.py。之后不带它再执行一次，接着往下做。
        """
        def work():
            with self.harness.lead(run_id, parse(Grant, grant).request_timeout_s):
                adapt.start(
                    self.harness, run_id, commission, material, grant, expert, inventory, adjust, before,
                    lambda images: self._admit(run_id, images, paths or {}), declared)
                if confirm is not None:
                    adapt.confirm(self.harness, run_id, self.harness.operator, confirm, stand_in)
                try:
                    one = adapt.Adapter(self.harness, run_id)
                    return {"run_id": run_id, **(one.accept() if intake else one.run())}
                except adapt.Waiting as reason:
                    return {"status": "OK", "run_id": run_id, "complete": False, "next": [str(reason)], "files": {}}
        return self._guard(run_id, work)

    def deliver(self, run_id: str, policy=None, reviews=None, judge: bool = False, stand_in: bool = False, renew=None, keep=()) -> dict:
        """从已取回的方案走到候选清单，不触发任何生成。缺主责判断时返回要问的问题。

        没有写每个方向最多几个（top）的，委托约定了要几套就照套数列，没有约定的每个方向 3 个。新的开放单品搭配全部列出，写了才精选，去掉就恢复全部。
        renew 是换一批：写 all 就不再列同一份委托以前交过的，不论是哪次运行交的，写清单编号就只避开那几份清单的。keep 是其中要留下的几版。
        先从已经做好的里面换，不够的如实写欠几套，要新做再接续。原来的清单都还在，随时能再打开。
        判断可以更正，更正后重新组织，旧判断和旧清单都保留。judge 为真时，缺的判断交给执行端的模型作，会消耗授权里的调用次数。
        stand_in 为真时按演练中的确认和选定组织，不读也不改用户的正式决定。演练运行总是如此。
        """
        def work():
            asked = {name: value for name, value in policy.items() if value is not None} if isinstance(policy, dict) else {} if policy is None else policy
            wanted, whole = parse(DeliveryPolicy, asked), isinstance(asked, dict) and "top" not in asked
            given = parse(Reviews, {"schema": "reviews/1"} if reviews is None else reviews)
            supplied = [
                *given.viewings, *given.observations, *given.appraisals, *given.interchanges, *given.rankings, *given.echoes, *given.findings]
            with self.harness.lead(run_id, alone=True):
                return self._deliver(run_id, wanted, by_question(supplied), judge, stand_in or self.rehearsal(run_id), whole, renew, tuple(keep))
        return self._guard(run_id, work)

    def across(self, run_id: str, reviews=None, judge: bool = False, earlier: bool = False) -> dict:
        """横着看一批成果：哪里反复出现，合格的几份两两之间是什么关系。不派发、不改派。

        反复只是线索，要核它从哪来、是不是必要、有没有挡住选择。单项和搭配的反复直接从实际作用算，机制集中和共同前提由没有看过矩阵的一方归纳一次。
        judge 为真时，缺的归纳和核对请执行端的模型作，会消耗调用次数。
        earlier 为真时，再与同一项目以前各次的成果对照，看这一次新增了什么。只在这里回看，不进创作和看图的正文。
        """
        def work():
            given = parse(Reviews, {"schema": "reviews/1"} if reviews is None else reviews)
            with self.harness.lead(run_id, alone=True):
                return self._across(run_id, by_question([*given.habits, *given.origins, *given.clashes]), judge, earlier)
        return self._guard(run_id, work)

    def query(self, run_id: str, request_id: str | None = None, record: str | None = None) -> dict:
        if record:
            return self._guard(run_id, lambda: self._record(run_id, record))
        if request_id:
            return self._guard(run_id, lambda: accepted(self.harness.query(run_id, request_id)))
        return self._guard(run_id, lambda: self._report(run_id, []))

    def resume(self, run_id: str, request_id: str | None = None, decision=None, pictures=()) -> dict:
        """只凭运行 ID 恢复：先对账和安全重试，再提交计划中尚未提交的行。

        反馈模式下，留下的机会也由它处理：依据齐全就换任务再派发，已有结论或等到时限就按原计划派发。
        指明请求号时只处理那一笔：先对账，没有条件的照常重试，发不发有条件的留给不带请求号的 resume 和 deliver --judge 决定。
        pictures 是用户另要的图，写“方案/视图”，用来看清必要视图里看不到的新关系。只出这几张，照常占额度。
        """
        def work():
            with self.harness.lead(run_id, alone=True):
                if pictures:
                    return self._report(run_id, self._submit(run_id, self._extra(run_id, pictures)))
                if not request_id:
                    # 还没有对账和重试之前就拒绝，不留下做了一半的。指明请求号的只处理那一笔，两种运行都行。
                    self.inputs(run_id)
                again = request_id and decision is not None and parse(Decision, decision).choice == "reexecute"
                held, decided = self._again(run_id, request_id) if again else None, self._decided(run_id)
                # 执行层自己重发的，和这里新派的，发出之前核的是同一件事：这一份现在还用不用得上。
                claim = self._claiming(run_id, self._saved(run_id)[2]) if self.harness.recorded(run_id, "plan") else lambda place: None

                def still(position: str) -> None:
                    if held:
                        held()
                    claim(position)
                refused = accepted(self.harness.resume(run_id, request_id, decision, still, resend=not decided)).get("refused", [])
                if not request_id:
                    return self._advance(run_id, (), True, refused, True)
                return self._report(run_id, [*refused, *(self._retry(run_id, request_id) if decided and decision is None else ())])
        return self._guard(run_id, work)

    def redo(self, run_id: str, request_id: str, reason: str, issue: str | None = None, candidate: str | None = None) -> dict:
        """以 request_id 为前序再执行：补缺项、修正组包或用户要求重出。

        重出预览图须接续这一版这个视图的最后一笔。还没有复验的问题自动带上，issue 是另外要改的。
        接续的图和全部要求都相同才算重复提交，取回原来那一笔，其余的拒绝并写明现在应接续哪一笔。
        上一张图随请求附上，照它改。返回的 base 写明附的是哪一笔的图，没有附的写明原因。
        这张图还被改版沿用时，须用 candidate 写明要改哪一版。改的是沿用的一方，就在它自己的位置上出图，上一版不动。
        """
        def work():
            with self.harness.lead(run_id, alone=True):
                return send(self._again(run_id, request_id, True))

        def send(still):
            task, again, told = self.harness.follow_up(run_id, request_id, reason), {"predecessor": request_id, "reason": reason}, {}
            if task.use == "preview":
                task, again, told = self._redraw(run_id, task, again, issue, candidate)
                if not task:
                    return {**self._report(run_id, []), **told}
            elif task.use == "ideation" and reason == "packaging_error":
                spec, matrix, plan, plan_ref = self._saved(run_id)
                row = next(r for r in plan.rows if r.opportunity == task.source.opportunity)
                task = self._task(run_id, spec, matrix, plan, plan_ref, row, task.slot, task.returns)
            accepted(self.harness.submit(task, again, still=still))
            return {**self._report(run_id, []), **told}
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

        只有看图确证的作用才能锁定。同一项关系只有最近一次锁定有效。它不等于选定整个方案。
        锁定会影响之后派发什么，所以正式运行不收演练的锁定，正在派发时也要等它结束。
        """
        def work():
            with self.harness.lead(run_id, alone=True):
                return change()

        def change():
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

            self.harness.record(
                run_id, mode("lock", rehearsal), relation, Locking(found[0], found[1], locked, self.harness.operator, rehearsal, found[2]), revise=True)
            told = stuck(self._onward(run_id))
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
            view["positions"] = self._told(run_id, view["positions"])
            return {
                "status": "OK", "run_id": run_id, **({"parent": carry["parent"]} if carry else {}), "chosen": [item["candidate"] for item in chosen],
                **retained(
                    spec, matrix, plan, parse(TaskPlan, saved) if saved else plan, pool, view, self._onward(run_id),
                    self.deliveries(run_id, rehearsed), {item["candidate"] for item in chosen}, seen.verdicts, self._first(run_id, matrix, seen.locks),
                    self._prospects(run_id, matrix, plan, seen))}
        return self._guard(run_id, work)

    def trace(self, run_id: str) -> dict:
        """这次运行当时实际用的矩阵、策略和程序版本，每项任务、每次发送和每份判断各是哪一版。没有留下的写在 unknown，不用现在的版本补。"""
        def work():
            inputs, sealed = self.inputs(run_id), self.harness.recorded(run_id, "plan")
            deliveries = self.deliveries(run_id, True)
            return {"status": "OK", **traced(
                accepted(self.harness.trace(run_id)), inputs, self.harness.current_plan(run_id)[0] if sealed else None, deliveries.__getitem__)}
        return self._guard(run_id, work)

    def deliveries(self, run_id: str, stand_in: bool = False) -> dict[str, dict]:
        """看过的清单。演练时也能打开正式的，正式的只有正式的。"""
        found = self.harness.recorded(run_id, "delivery")
        return {**found, **self.harness.recorded(run_id, mode("delivery", True))} if stand_in else found

    def inputs(self, run_id: str) -> dict:
        """创意搜索的运行登记时的全部输入。单独用 Harness 做的运行没有委托、矩阵和规范，用到它们的命令都在这里拒绝。"""
        found = self.harness.recorded(run_id, "input")
        if "spec" not in found:
            raise Refused("UNSUPPORTED", f"{run_id} 是单独用 Harness 做的运行，不是创意搜索，没有方案和计划可用。用 query 查看，接着做请用 Harness 自己的接口")
        return found

    def rehearsal(self, run_id: str) -> bool:
        """这次运行开始时就定为演练。"""
        return "rehearsal" in self.harness.recorded(run_id, "input")

    # ---- 循环内部 ----

    def _pool(self, run_id: str) -> dict:
        pool = accepted(self.harness.candidates(run_id))
        return {**pool, "positions": self._told(run_id, pool["positions"])}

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
            return None if (trait.effect, trait.text, trait.level) == (lock.effect, lock.text, "confirmed") else "锁定的那一版，看图的结论后来变了"
        return tuple(replace(lock, recheck=why(lock, item)) for lock, item in ((parse(Lock, item["lock"]), item) for item in active))

    def _shifted(self, run_id: str) -> bool:
        """接续的计划封存之后，锁定变了：换过、解除、新增，或有一项待复核。首次运行的任务不带锁定，不受影响。

        锁定和更正都要先取得推进权，派发期间不会变，所以开始派发之前核一次就够。
        """
        spec, _, plan, ref = self._saved(run_id)
        return spec.round > 1 and bool(ref) and set(self._look(run_id)[0].locks) != set(plan.locks)

    def _onward(self, run_id: str) -> dict[str, dict]:
        """还没有派发的机会，为什么没有派发、怎样接着做。锁定的提示、查询、清单和留存都取这里。

        能不能做与执行时用同一个判断：原运行派不派得了问 Harness，会不会改动锁定问 CIE，同没同意改派看 _kept，还该不该发看 _refusals。
        """
        if not self.harness.recorded(run_id, "plan"):
            return {}
        view, (_, matrix, plan, _), kept = accepted(self.harness.query(run_id)), self._saved(run_id), self._kept(run_id)
        locks, sealed = self._look(run_id)[0].locks if self._active(run_id) else (), parse(TaskPlan, self.harness.recorded(run_id, "plan")["plan"])
        tasks = {task.id: task for task in sealed.tasks}
        first = {place: self._first(run_id, matrix, locks, tasks[row.task_id], bool(kept and kept[0] == place and kept[2]))
                 for row in sealed.rows for place in (f"{row.batch}/{row.opportunity}",)}
        return onward(run_id, plan, view, self._moved(run_id, view), self._shifted(run_id), self.harness.barred(run_id, {}, "ideation"), kept, first, self._whole(plan, self._refusals(run_id, plan)))

    def _first(self, run_id: str, matrix, locks, task=None, agreed: bool = False) -> tuple[str, ...]:
        """从这次运行接续之前先要做的：撤回同意，解除任务会改动的锁定，处理待复核的。那一版现在锁定不了的，只写解除。"""
        changed = cie.touched(matrix, task, locks) if task else ()

        def anew(lock: Lock) -> str:
            command = f"lock --run {run_id} --candidate {lock.candidate} --relation {lock.relation}"
            try:
                self._lockable(run_id, lock.candidate, lock.relation)
            except Refused:
                return f"解除待复核的“{lock.text}”（{command} --release，那一版现在不能重新锁定）"
            return f"重新锁定待复核的“{lock.text}”（{command}），或加 --release 解除"
        return (
            *(["在选稿网页上撤回对这次改派的同意"] if agreed else []),
            *(f"解除它会改动的锁定“{lock.text}”（lock --run {run_id} --candidate {lock.candidate} --relation {lock.relation} --release）" for lock in changed),
            *(anew(lock) for lock in locks if lock.recheck and lock not in changed))

    def _told(self, run_id: str, positions: list[dict]) -> list[dict]:
        """各位置的下一步。Harness 只按执行情况写，这里换成按现在的计划和锁定走得通的。"""
        waiting, closed = {place: item for place, item in self._onward(run_id).items() if item["reason"].startswith(SHIFTED)}, self.harness.barred(run_id, {})

        def told(place: dict) -> dict:
            last = place["requests"][-1]
            if found := waiting.get(place["position"].rpartition("/")[0]):
                return {"next": found["next"], "barred": found["next"]}
            if place["conditional"] and not place["barred"]:
                return {"next": f"{place['next']}。{AGAIN[place['use']]}"}
            if not place["next"] or closed or place["state"] in ("reserved", "sent", "unknown") or last["run_id"] != run_id:
                return {}
            request = self.harness.query(run_id, last["request_id"])["request"]
            stale = self._stale(run_id, request, bool(place["barred"]) or place["state"] == "unresolved")
            return {"next": stale, "barred": stale} if stale else {}
        return [{**place, **told(place)} for place in positions]

    def _advised(self, run_id: str, seen: ObserveResult, positions: list[dict] | None = None) -> tuple:
        """还不能用的图各怎样接着做。查询的 gaps 和清单的建议都取这里，positions 是 _told 换过说法的，已经算过就直接给。"""
        if not seen.gaps:
            return ()
        positions = self._told(run_id, accepted(self.harness.query(run_id))["positions"]) if positions is None else positions
        doubts, told = {item.candidate: item.reason for item in seen.doubts}, {place["position"]: place["next"] for place in positions}
        permitted = self._permitted(run_id)
        return tuple(replace(gap, next=doubts.get(gap.candidate) or told.get(f"{gap.candidate}/{gap.view}") or (
            None if gap.request_id or permitted(gap) else UNASKED)) for gap in seen.gaps)

    def _stale(self, run_id: str, request: dict, same: bool) -> str | None:
        """这一笔按现在的锁定不能照旧再发：为什么，怎样才能再做。能发就为空。same 表示只能照原来的内容发，不能按现在的锁定重写。"""
        if not self._decided(run_id):
            return None
        if request["task"]["source"] and self._shifted(run_id):
            _, matrix, plan, _ = self._saved(run_id)
            row = next(row for row in plan.rows if row.opportunity == request["task"]["source"]["opportunity"])
            task = next(task for task in plan.tasks if task.id == row.task_id)
            return (f"{SHIFTED}，请求 {request['request_id']} 不照旧发。锁定回到封存时那样，才能在原运行再做。否则"
                    f"{refill(run_id, row.fills, task, self._first(run_id, matrix, self._look(run_id)[0].locks, task))}")
        if request["task"]["use"] != "preview":
            return None
        try:
            if _asked(self._redone(run_id, request)) == _asked(request["task"]) or not same:
                return None
        except Refused as refusal:
            return refusal.reason
        return f"请求 {request['request_id']} 是按以前的锁定写的，不照旧发。锁定改回写它时那样，才能由用户决定再执行一次"

    def _decided(self, run_id: str) -> bool:
        """有过锁定的运行，没有被收下的构思和预览图发不发、发什么都按现在的锁定决定，不照存着的重发。"""
        return bool(self.harness.recorded(run_id, mode("lock", self.rehearsal(run_id))))

    def _lockable(self, run_id: str, candidate: str, relation: str) -> tuple[Lock, dict[str, str], str]:
        """要锁定的作用，确证它的图，和它在矩阵里的含义。"""
        _, matrix, *_ = self._saved(run_id)
        feature = next((item for item in self._look(run_id)[0].features if item.candidate == candidate), None)
        trait = feature and feature.traits.get(relation)
        views = next((item.views for item in cie.usable(matrix).relations if item.id == relation), ())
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
            {"relation": item.relation, "effect": item.effect, "text": texts.get((item.relation, item.effect), item.effect), "count": item.count,
             "have": list(item.candidates), "short": item.short, **({"shared": True} if item.shared else {})} for item in due]

    def _account(self, run_id: str, matrix: Matrix, plan: TaskPlan, found, afar: review.Afar | None, locks=(), shown=(), look=None) -> dict:
        """两个独立的判断，各入口只照写：complete 是这次派出去的收齐了没有，由 CIE 算出，含义不变。fulfilled 是用户约定要的现在都有了没有，不以前者为条件。

        due 是委托约定的，promised 是这次接续答应补的。shown 是正要存下的这份清单交的。afar 见 _afar。
        """
        look = look or Known(self, {run_id: found})
        due, promised = self._owing(matrix, found.due), self._owing(matrix, found.promised)
        account = {"complete": found.complete, **({"due": due} if due else {}), **({"promised": promised} if promised else {})}
        commission, counted, group = agreed(self.harness.recorded(run_id, "input")), None, None
        if commission and (commission.ideas or commission.suits or any(item["count"] > 1 for item in due)):
            counted = self._apart(run_id, matrix, found.state.features, found.state.verdicts)
            group = apart.recount(due, counted, found.state, bool(commission.ideas))
        self._beyond(run_id, matrix, found.state, commission, due, promised, look)
        clash = self._clashing(run_id, found.state.verdicts)

        def first(relation: str, effect: str) -> tuple[str, ...]:
            """补这一类之前要先做的。只要有一项办法不碰锁定，就不用。"""
            ways = [self._first(run_id, matrix, locks, task) for task in plan.tasks if cie.satisfies(task, Aim(relation, effect))] if locks else []
            return min(ways, key=len, default=())
        # 恢复也不会再发的、用户已经放弃的，不算还在路上：下一步不叫人把它做完，照现在还差的写。complete 照旧。
        idle = {key for key, goes in self._ahead(run_id, look).items() if goes is False}
        state = replace(found.state, progress={key: replace(place, state="stopped") if key in idle else place for key, place in found.state.progress.items()})
        stage, dead = look.stage(run_id), deadlocked(look, run_id)
        going = {key for key, how in stage.items() if how in ("unsent", "blank", "held") and key not in idle}
        over = not ([gap for gap in state.gaps.values() if gap.candidate not in dead] or state.doubts or state.unplanned) and all(place.state in ("returned", "stopped", "abandoned") for place in state.progress.values())
        return {**account, **({"group": group} if group else {}), **({"clash": clash} if clash else {}), **review.fulfilled(commission, matrix, plan, replace(found, state=state), {**account, "complete": found.complete or over}, counted, first, self._saved(run_id)[0].resumed, afar, {*shown, *self._handed(run_id, self.rehearsal(run_id))} if commission and commission.suits else (), self._beside_done(run_id, matrix, look) if commission and commission.required else ((), {}), dead, going)}

    def _beyond(self, run_id: str, matrix: Matrix, state, commission, due: list[dict], promised: list[dict], look) -> None:
        """这一次还缺的作用，同一份委托在别的运行里补到的。没有结果的、合格而那边还没有出过清单的，先等先交，不新做。

        算不算有，和这一次自己的同一个口径：合格，那边的清单里写着，列出来的和写明没有列的都算。short 照旧只说这一次。elsewhere 写是哪次运行的哪几份，owed 是连同它们还缺几个，waiting 是要先去哪几次运行。没有的不写。
        """
        if not commission or not any(item["short"] or "unclear" in item for item in (*due, *promised)) or len(self.harness.akin(run_id, "commission")) < 2:
            return
        mine = {item["id"] for item in accepted(self.harness.candidates(run_id))["candidates"]}
        got = reached(self, run_id, matrix, mine, (), True, run_id, look)
        taken = self._taken(run_id, True, got.ready, look)
        handed = {item["id"] for run in got.ready for content in self.deliveries(run, self.rehearsal(run_id)).values() for item in (*content["list"], *content["not_listed"])}
        whole = got._replace(**{kind: {name: item for name, item in getattr(got, kind).items() if name in mine or name in handed} for kind in ("features", "verdicts")}).joined(state)
        for items, wanted in ((due, state.wanted), (promised, state.promised)):
            every = self._owing(matrix, cie.owing(whole, wanted))
            if commission.ideas or commission.suits or any(item["count"] > 1 for item in every):
                apart.recount(every, self._joined(run_id, matrix, whole.features, whole.verdicts, mine)[0], whole, bool(commission.ideas))
            for item, now in zip(items, every):
                if not (item["short"] or "unclear" in item):
                    continue
                aim = (item["relation"], item["effect"])
                able = {run: [name for name in names if aim in does(got, name)] for run, names in got.ready.items()}
                there = {run: found for run, names in able.items() if (found := [name for name in names if name in handed])}
                if not item["short"]:
                    # 手里的几份说不清，连同别处的已经凑得够，就是够了。凑不够的，照旧先把手里的说清。
                    if there and not now["short"] and "unclear" not in now:
                        del item["unclear"]
                        item |= {"elsewhere": there, "owed": 0}
                    continue
                wait = {run for run, names in able.items() if {*names} - handed} | {run for run, kinds in taken if aim in kinds}
                # 合起来说不清彼此同不同的，不算够，也不新做：先去那次运行说清。
                left = now["short"] or (item["short"] if "unclear" in now else 0)
                wait |= set() if now["short"] else {*there}
                item |= {**({"elsewhere": there, "owed": left} if there else {}), **({"waiting": sorted(wait)} if wait and left else {})}

    def _afar(self, run_id: str, look=None) -> review.Afar | None:
        """约定了要几套的，同一份委托在别的运行里已经补出来的。做好的能抵新做，交过的才算交了，两样分开。没有的为空。"""
        given = self.harness.recorded(run_id, "input")
        if not agreed(given).suits or len(self.harness.akin(run_id, "commission")) < 2 or not self.harness.recorded(run_id, "plan"):
            return None
        mine = {item["id"] for item in accepted(self.harness.candidates(run_id))["candidates"]}
        owe, handed = owing(self, run_id, self._saved(run_id)[1], agreed(given), mine, skip=run_id, know=look), self._handed(run_id, self.rehearsal(run_id))
        ready = {run: ([name for name in names if name in handed], [name for name in names if name not in handed]) for run, names in owe.ready.items()}
        if not (ready or owe.held or owe.unsure):
            return None
        # 彼此不同的，和这一次的合起来数，只数交过的。
        there = mine | {name for gave, _ in ready.values() for name in gave}
        group, alike = self._joined(run_id, self._saved(run_id)[1], *({name: item for name, item in found.items() if name in there} for found in owe.given), mine)
        return review.Afar(ready, owe.held, owe.unsure, group, alike, agreed(given).goal.count)

    def _joined(self, run_id: str, matrix: Matrix, features: dict, verdicts: dict, mine: set[str]) -> tuple[apart.Apart, list[tuple[str, str]]]:
        """几次运行的合起来，哪些实质不同。mine 是这一次手里的。

        这一次没有核过、别处核过能不能互换的，沿用那边的结论。还说不清的一对，有一次运行同时拿着这两份的，照旧是说不清，去那里说清。
        哪一次都没有同时拿着的，没有谁能核：先不算两种，另外返回是哪几对。派发和清单都从这里取。
        """
        kin = others(self, run_id, line(self.harness.runs(), run_id), run_id)
        group = self._apart(run_id, matrix, features, verdicts, kin)
        pools = [mine, *({item["id"] for item in accepted(self.harness.candidates(run))["candidates"]} for run in kin)] if any(not {*pair} <= mine for pair in group.unsure) else []
        alike = [pair for pair in group.unsure if not {*pair} <= mine and not any({*pair} <= pool for pool in pools)]
        for a, b in (each for pair in alike for each in (pair, pair[::-1])):
            group.vague[a].discard(b)
            group.swap[a].add(b)
        return group, alike

    def _clashing(self, run_id: str, verdicts: dict) -> list[dict]:
        """核过不能同时采用的几对。现在这一批核过的以它为准，还没有核的沿用以前各批的。"""
        saved = self.harness.recorded(run_id, "clash")
        if not saved:
            return []
        names, asked = sorted(name for name, item in verdicts.items() if item.verdict == "qualified"), self.harness.recorded(run_id, "question")
        now, pairs = [item for key, item in saved.items() if asked[key]["subject"] == "、".join(names)], {}
        for item in now or saved.values():
            pairs |= item["pairs"]
        return [{"pair": key.split("、"), "why": why} for key, why in sorted(pairs.items()) if set(key.split("、")) <= set(names)]

    def _apart(self, run_id: str, matrix: Matrix, features: dict, verdicts: dict, kin=()) -> apart.Apart:
        """合格的方案里哪些实质不同。互换判断按现在的特征重新对一遍，过时的不用，与清单按哪一层、看哪几个方向无关。kin 是这一次没有核过时，还看哪几次运行核过，几处不一样的听最后说的。"""
        spec, saved = self._saved(run_id)[0], self.harness.recorded(run_id, "interchange")
        judged, answers, asked, waiting = [features[name] for name in verdicts], {}, {}, set()
        echoes = parse(tuple[Echo, ...], tuple(self.harness.recorded(run_id, "echo").values()), "新关系的核对")
        novel = cie.Novel(spec, {item.candidate: item for item in judged}, verdicts, echoes)

        def told(key: str) -> dict | None:
            return saved.get(key) or max(((self.harness.own(run, ("interchange",)).get(key, 0), n, found) for n, run in enumerate(kin) if (found := self.harness.recorded(run, "interchange").get(key))), default=(None,))[-1]
        for level in sorted({item.level for item in matrix.delivery_directions}):
            for question in cie.deliver(spec, matrix, judged, tuple(verdicts.values()), policy={"level": level}, echoes=echoes).needs:
                if question.kind != "interchange":
                    continue
                pair = tuple(sorted(question.materials[-2:]))
                if found := told(question.id):
                    answers.setdefault(pair, {})[question.id] = found["answer"]
                else:
                    waiting.add(pair)
        asked = {pair: tuple(found) for pair, found in answers.items()}
        # 有没有同一处新关系还没核的，要先答那一问。核过还说不清的，更正的也是那一问。
        for pair in combinations(sorted(name for name, item in verdicts.items() if item.verdict == "qualified"), 2):
            if novel.pair(*pair) == "unknown" and novel.asked:
                waiting |= {pair} if novel.pending else set()
                asked |= {} if novel.pending else {pair: (novel.asked,)}
        return apart.Apart(judged, verdicts.values(), apart.Swaps(
            {pair: tuple(found.values()) for pair, found in answers.items()}, asked, frozenset(waiting - set(answers))), novel, spec.minor)

    def _agreed(self, run_id: str) -> dict:
        """还没有计划时的两个判断，连同要求有没有确认列全。"""
        commission = agreed(self.harness.recorded(run_id, "input"))
        return {"complete": False, **review.unstarted(commission), **self._listed(commission)}

    @staticmethod
    def _listed(commission: Commission) -> dict:
        told = review.unlisted(commission)
        return {"requirements": told} if told else {}

    def _frozen(self, run_id: str) -> SearchSpec | None:
        """已登记的运行沿用当时冻结的规范，以后改了缺省值也能用原来的输入续跑。输入是否相同由 open_run 核对。"""
        try:
            return parse(SearchSpec, self.inputs(run_id)["spec"])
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
            carry = self.harness.recorded(run_id, "input").get("continuation")
            doubtful = [lock for lock in self._look(run_id)[0].locks if lock.recheck] if carry else []
            result = self._plan(run_id, by_question(judgments))
            if doubtful or result.status != "OK":
                # 锁定待复核时不封存计划。全部获准的都放得下，才先补不受它约束的图。
                drawn = self._draw(run_id) if doubtful and dispatch and result.status == "OK" else []
                return self._unplanned(run_id, result, doubtful, [*refused, *drawn], bool(carry))

            def still():
                for place in carry["resumed"]:
                    self.unagreed(carry["parent"], place)
                if carry["resumed"]:
                    self.harness.take_over(run_id)
                self._unclaimed(run_id, result.plan)
            self.harness.record(run_id, "plan", "plan", result.plan, still=still if carry else None)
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
        return self._report(run_id, [*refused, *trouble, *unsent, *self._draw(run_id, resend)])

    def _taken(self, run_id: str, planned: bool, ready: dict, know) -> list[tuple[str, frozenset]]:
        """同一份委托的别的运行里，还没有结论、先占着缺额的，逐份能抵哪几类（carry.does）。planned 为真时，计划好、现在去执行还会发的也算，见 coming。别处首次计划和为凑套数排的也算。

        已经做成的不在这里，见 carry.reached，ready 就是它给出的那几份。没有做成、判了不合格、撤权的，算放开。几次运行说法不一的听谁的，见 carry.Said。
        同一份委托指委托原文、用途（正式或演练）都相同，不论是不是从同一次运行分出来的。各自从头做的一次搜索是另一次探索，不算补。
        不同起点的，作用的说法相同才是同一类。自己接续自的各次做出来的，接续那时已经有的由带来的范围决定，之后才做出来的照算。know 见 carry.owing。
        """
        mine, matrix, taken = line(self.harness.runs(), run_id), self._saved(run_id)[1], []
        # 手里有的、点名没有带的、已经算作做成的，都不再算。同一份方案在几处都有的只算一次。
        seen = {item["id"] for item in accepted(self.harness.candidates(run_id))["candidates"]} | omitted(self, mine) | {name for names in ready.values() for name in names}
        said = Said(self, {other: know(other).state for other in others(self, run_id, mine, run_id)})
        agreed, runs = {(want.relation, want.effect) for want in know(run_id).state.wanted}, self.harness.runs()
        for other, state in said.states.items():
            _, rules, plan, _ = self._saved(other)
            tasks = {task.id: task for task in plan.tasks}
            near, coming = line(runs, other)[-1] == mine[-1], know.coming(other) if planned else ()
            for row in plan.rows:
                aim = _aim(row, tasks[row.task_id], agreed)
                for key, place in state.progress.items():
                    if not key.startswith(f"{row.batch}/{row.opportunity}/"):
                        continue
                    if place.state == "unclear" or key in coming and not place.candidates:
                        kinds = {(aim.relation, aim.effect)} if aim else ()
                    elif place.state == "returned" and (key in coming or know.stage(other)[key] not in STUCK):
                        kinds = next((found for name in place.candidates if name not in seen and said.last(name)[1] != "rejected" and (found := does(state, name, aim))), ())
                        seen |= {*place.candidates}
                    else:
                        continue
                    if kinds := frozenset(kind for kind in kinds if near or cie.meaning(rules, *kind) == cie.meaning(matrix, *kind)):
                        taken.append((other, kinds))
        return taken

    def _stages(self, run_id: str, state) -> dict[str, str]:
        """每一份现在到哪一步，只在这里判一次。派发、占用、清单和提示都从这里取，不各自从请求状态再推。

        unsent 构思没有交出去，还能交。blank 构思有了，缺必要的图，还能出。held 已经交出去在等结果，或都齐了在等看、等判。good 判了合格。
        over 判了不合格，或没有做成。shut 不会自己再往下走：撤了权、转交了，试满了次数要用户决定，图没有准这次出，或出坏了要用户决定重出。
        只有 unsent 和 blank 能再花，只有 held 和 good 占着缺额。执行过什么、花了多少照记录，不因为撤权改变。
        """
        view = accepted(self.harness.query(run_id))
        gone, permitted = {item["position"] for item in (*view["revoked"], *view["continued"])}, self._permitted(run_id)
        places, gaps = {item["position"]: item for item in view["positions"]}, {}
        # 这次运行还能做，只有这个位置不能做的，才是它自己走不下去。余量、并发、到期管的是整次运行，处理好还会发。
        idle = {use: not self.harness.barred(run_id, cost, use) for use, cost in (("ideation", {}), ("preview", {"images": 1})) if any(item["barred"] and item["use"] == use for item in places.values())}

        def ended(key: str) -> bool:
            return bool(gone & {key, "整个运行"}) or key in places and bool(places[key]["barred"]) and idle[places[key]["use"]]
        for gap in state.gaps.values():
            gaps.setdefault(gap.candidate, []).append(gap)

        def drawn(gap) -> str:
            """这张图现在怎样。"""
            key = f"{gap.candidate}/{gap.view}"
            if (place := places.get(key)) and review.STATES[place["requests"][-1]["state"]] == "unclear":
                return "held"
            if ended(key):
                return "shut"
            if not place:
                return "blank" if permitted(gap) else "shut"
            last = place["requests"][-1]
            if last["taken"] is False and last["run_id"] == run_id or place["follow"] and permitted(gap):
                return "blank"
            return "held" if gap.unseen else "shut"

        def stage(key: str, place) -> str:
            if place.state == "unsent":
                return "shut" if ended(key) else "unsent"
            if place.state == "unclear":
                return "held"
            ruled = {name: state.verdicts[name].verdict if name in state.verdicts else None for name in place.candidates}
            if "qualified" in ruled.values():
                return "good"
            left = [name for name, verdict in ruled.items() if verdict != "rejected"]
            found = [min((drawn(gap) for gap in gaps.get(name, ())), key=("shut", "blank", "held").index, default="held") for name in left]
            return next((how for how in ("held", "blank", "shut") if how in found), "over")
        return {key: stage(key, place) for key, place in state.progress.items()}

    def _ahead(self, run_id: str, know=None) -> dict[str, bool | None]:
        """还没有派发的位置，现在恢复这次运行会怎样。真：会发。假：不会再发，撤了权、转交了，或不该再发（_refusals）。空：现在发不了，处理好或等到了还会发。

        占不占着缺额（coming）和还算不算在路上（_account）都只看这里，所以叫人先去恢复哪一次，就会有进展。
        """
        state = (know or self._followed)(run_id).state
        unsent = {key: place for key, place in state.progress.items() if place.state == "unsent"}
        if not unsent:
            return {}
        refused = self._refusals(run_id, self._saved(run_id)[2], know=know)
        stage, closed = self._stages(run_id, state), self.harness.barred(run_id, {}) or self._shifted(run_id)

        def will(key: str, place) -> bool | None:
            slot = key.rpartition("/")[2]
            if stage[key] == "shut" or key in refused:
                return False
            return None if closed or self.harness.barred(run_id, self._share(state.tasks[place.task_id], slot)) else True
        return {key: will(key, place) for key, place in unsent.items()}

    def coming(self, run_id: str, know) -> set[str]:
        """别的运行算缺额和排新任务时，这次运行占着的位置：计划好、还没有派发，或只差必要的图，现在恢复就会发的。

        留着等用户决定改不改派的那个机会仍占着，到时限会照原计划发，等什么在那次运行的清单里写明。
        占用只在当下有效，不记下来。以后又该发了，收下的那一刻照样再核，不会重复。know 见 carry.owing。
        """
        found, state, stage = {key for key, goes in self._ahead(run_id, know).items() if goes}, know(run_id).state, know.stage(run_id)
        if "blank" not in stage.values() or self.harness.barred(run_id, {"images": 1}, "preview"):
            return found
        refused, doubtful = self._refusals(run_id, self._saved(run_id)[2], know=know), {item.candidate for item in state.doubts.values()}
        return found | {key for key, how in stage.items() if how == "blank" and any(name not in state.verdicts and name not in refused and name not in doubtful for name in state.progress[key].candidates)}

    def _unclaimed(self, run_id: str, plan: TaskPlan) -> None:
        """封存接续的计划时，在同一个写事务里再核一遍：同一份委托的别处，是不是已经在补、补到了，或做过同样的任务。和派发前是同一处核对，只是别处计划着的也算。"""
        refused = self._whole(plan, self._refusals(run_id, plan, True))
        if not refused:
            return
        kinds = [row.fills for row in plan.rows if row.fills and f"{row.batch}/{row.opportunity}" in refused]
        runs = next((item.runs for item in refused.values() if item.runs), "")
        if not kinds or not runs:
            raise Refused("CONFLICT", f"准备好之后，别处又有了进展：{next(iter(refused.values())).why}，请换一个运行 ID 重新接续，只补还差的")
        raise Refused("CONFLICT", TAKEN.format("、".join(dict.fromkeys(f"{aim.relation}={aim.effect}" for aim in kinds)), runs) + (
            "。其余几项没有动，去掉它，换一个运行 ID 再接续就能补" if len(kinds) < sum(bool(row.fills) for row in plan.rows) else ""))

    def _short(self, run_id: str, plan: TaskPlan, planned: bool, know) -> Owing | None:
        """这次运行自己计划的都不算，照约定的套数还差几份。没有约定套数的为空。

        接续的照接续时写的一共几套。首次运行的照委托，为了挑选而多排的照它自己排的。
        """
        given = self.harness.recorded(run_id, "input")
        carry, commission = given.get("continuation") or {}, agreed(given)
        if carry and not (carry.get("goal") and any(not row.fills and not row.origin for row in plan.rows)) or not commission or not commission.suits:
            return None
        names, own = {item["candidate"] for item in carry.get("candidates", ())}, {item["id"] for item in accepted(self.harness.candidates(run_id))["candidates"]}
        if not carry:
            outputs = {task.id: task.outputs for task in plan.tasks}
            commission = replace(commission, goal=replace(commission.goal, count=max(commission.goal.count, sum(outputs[row.task_id] for row in plan.rows))))
        return owing(self, run_id, self._saved(run_id)[1], commission, names, own - names, planned, run_id, know)

    def _refusals(self, run_id: str, plan: TaskPlan, planned: bool = False, know=None) -> dict[str, Barred]:
        """这份计划里，哪一份或哪个方案现在不该再花 → 原因。封存、派发、恢复、占不占着和下一步的提示都只问这里。

        不另写规矩：把手上还能做的都当作做成，照完成判定数一遍，少了谁也不少，就不做谁（cie.worth）。看哪几次运行见 carry.others。
        别处真的做过同一种做法的，再做一份算不上新的，只对用户点名必做的还有用。用户点名要补的作用、点名续做的机会，要的就是它。
        planned 为真时，别处计划着、恢复就会发的也算，封存时用。真正派发时不算，谁先交出去算谁的。方案已经收下、还没有判的，它的图也照这样看。
        """
        key = tuple(self.harness.akin(run_id, "commission").items())
        if not planned and (kept := self._spared.get(run_id)) and kept[:2] == (key, digest(plan)):
            return kept[2]
        found = self._weighed(run_id, plan, planned, know or Known(self))
        if not planned:
            self._spared[run_id] = key, digest(plan), found
        return found

    def _weighed(self, run_id: str, plan: TaskPlan, planned: bool, look) -> dict[str, Barred]:
        first = "continuation" not in self.harness.recorded(run_id, "input")
        kin = others(self, run_id, line(self.harness.runs(), run_id), run_id) if plan.rows else []
        if not kin:
            return {}
        state, tasks = look(run_id).state, {task.id: task for task in plan.tasks}
        asked, seeks = {(want.relation, want.effect) for want in state.wanted}, lambda row: first or not row.fills and not row.origin

        # 没有资格再做的先去掉，不拿它抵别人的缺额。已经占着的在前，再是只差图的，再是各项任务的第一份、第二份。排在后面的先让。
        stage, order = look.stage(run_id) if state.progress else {}, ("held", "good", "blank", "unsent")
        going = sorted(((how, n, key, row) for row in plan.rows for n in range(1, tasks[row.task_id].outputs + 1) for key in (f"{row.batch}/{row.opportunity}/s{n}",)
                        if (how := stage.get(key, "unsent")) in order), key=lambda item: (order.index(item[0]), item[1]))
        if not any(how in ("blank", "unsent") for how, *_ in going):
            return {}
        made = {task: f"运行 {run} 已经做过" for task, run in explored(kin, look).items()} if any(map(seeks, plan.rows)) else {}
        for run in kin if planned else ():
            for key in look.coming(run):
                made.setdefault(look(run).state.progress[key].task_id, f"运行 {run} 已经排进计划，恢复就会派发")
        owe, theirs, whole, runs, bars = self._short(run_id, plan, planned, look), [], state, "", None
        aims = {id(row): aim for row in plan.rows if (aim := _aim(row, tasks[row.task_id], asked) if first else row.fills) and (aim.relation, aim.effect) in asked}
        if aims:
            # 别处做成的，按实际做到的算，和清单同一个来源。还没有结论的先占着。
            names = {item["id"] for item in accepted(self.harness.candidates(run_id))["candidates"]}
            matrix = self._saved(run_id)[1]
            got = reached(self, run_id, matrix, names, (), planned, run_id, look)
            whole, theirs = got.joined(state), [(name, kinds & asked) for name, kinds in self._taken(run_id, planned, got.ready, look) if kinds & asked]
            if any(want.count > 1 for want in state.wanted):
                bars = self._joined(run_id, matrix, whole.features, whole.verdicts, names)[0].swap
            runs = "、".join(sorted({name for name, _ in theirs} | {run for run, found in got.ready.items() if any(does(got, name) & asked for name in found)}))
        serves, done, bare = {}, [], replace(state, features={}, verdicts={})
        alive = {place.task_id for run in kin for key, place in look.own(run).items() if look.stage(run)[key] in ("held", "good", "blank")}
        if musts := self._musts(run_id):
            matrix = self._saved(run_id)[1]
            serves = cie.serving(matrix, musts, tasks.values())
            past = {task.id: task for run in (run_id, *kin) for task in self._done(run, matrix, look, planned and run != run_id, run != run_id)}
            done = list(cie.serving(matrix, musts, past.values()).items())
        offers, mine = [], []
        for how, _, key, row in going:
            again, aim = how == "unsent" and seeks(row) and row.task_id in made, aims.get(id(row))
            # 已经有构思的，照它看清了的算。做成了别的，就不再当它在补原来那一类。
            kinds = next((does(state, name, aim) for name in state.progress[key].candidates), frozenset()) if how != "unsent" else does(state, "", aim)
            # 首次运行没有约定套数的，照计划探索是它自己要的：不冲着缺口去的、自己为那一类排的已经够了的，都不因为别处补了就不做。排来做什么看计划，约定够没够看实际。
            own = (first and not owe or not first and not seeks(row)) and not again and (not aim or first and not cie.gain(bare, state.wanted, [*mine, aim]) > cie.gain(bare, state.wanted, mine))
            mine += [aim] * bool(aim and not again and (aim.relation, aim.effect) in kinds)
            # 同一种做法别处已经有构思的，缺图去那边补，不重新构思。
            serve = frozenset() if how == "good" or again and row.task_id in alive else serves.get(row.task_id, frozenset())
            offers.append(cie.Offer(row.task_id, bool(owe and seeks(row) and not again), frozenset() if again or own or how == "good" else kinds & asked, serve, how in ("held", "good"), own))
        kept, found = cie.worth(whole, offers, owe and owe.least, [kinds for _, kinds in theirs], done, bars), {}
        for (how, _, key, row), stays in zip(going, kept):
            if stays:
                continue
            aim = aims.get(id(row))
            why = (f"同一种做法，{made[row.task_id]}，不再做第二遍。没有派发" if how == "unsent" and seeks(row) and row.task_id in made else
                   TAKEN.format(f"{aim.relation}={aim.effect}", runs) if aim and runs else f"约定还缺的作用（{aim.relation}={aim.effect}）现在已经够了，没有派发" if aim else
                   f"还差的套数已经够了：{owe.told}。这一项没有派发" if owe else "必做的这一项已经有了。没有派发")
            if how == "unsent":
                found[key] = Barred(MADE if row.task_id in made and seeks(row) else MET, why, runs if aim else "")
            else:
                found |= dict.fromkeys((name for name in state.progress[key].candidates if name not in state.verdicts), Barred(MET, f"{why}。它的图先不画，仍想看，另开接续，用 --candidate 和 --view 点名要"))
        return found

    def _musts(self, run_id: str) -> tuple:
        """用户自己写明必做的几项。程序写成必保的只保证排得上，不算。"""
        commission = agreed(self.harness.recorded(run_id, "input"))
        return tuple(item for item in commission.required if not commission.prepared or item not in commission.prepared.pinned) if commission else ()

    def _done(self, run: str, matrix, look, planned: bool = False, own: bool = True) -> list:
        """那次运行里做成的、在等结果的任务，planned 为真时连同恢复就会派发的。做没做成与清单同一个判断。

        专业资料换过版的，只算要求没有变的。own 为假是核自己：带来的也算，它缺的图恢复时照出。
        """
        state, stage, before = look(run).state, look.stage(run), self._saved(run)[1]
        ready, same, coming = review._ready(before, state), {*state.tasks} if before == matrix else cie.unchanged(before, matrix, state.tasks.values()), look.coming(run) if planned else ()
        return [state.tasks[item.task_id] for key, item in (look.own(run) if own else state.progress).items() if item.task_id in same and (
            not ready[item.task_id] or stage[key] == "held" or key in coming or not own and stage[key] == "blank" and key in look.brought(run))]

    def _beside_done(self, run_id: str, matrix, look) -> tuple[list, dict[str, list]]:
        """别处做成的任务，和别处排着、正在做的。看哪几次运行与派发时同一个范围。"""
        done, waits = [], {}
        for run in others(self, run_id, line(self.harness.runs(), run_id), run_id):
            ready, going = review._ready(self._saved(run)[1], look(run).state), {task.id: task for task in self._done(run, matrix, look, True)}
            done += [task for name, task in going.items() if not ready[name]]
            if left := [task for name, task in going.items() if ready[name]]:
                waits[run] = left
        return done, waits

    @staticmethod
    def _whole(plan: TaskPlan, refused: dict) -> dict:
        """整个机会一份都不用再发的。"""
        outputs = {task.id: task.outputs for task in plan.tasks}
        return {place: refused[f"{place}/s1"] for row in plan.rows for place in (f"{row.batch}/{row.opportunity}",) if all(f"{place}/s{n}" in refused for n in range(1, outputs[row.task_id] + 1))}

    def _claiming(self, run_id: str, plan: TaskPlan):
        """真正交出去之前再核一次，给出 (机会或方案) → 核对，不该发就抛出 Refused。核什么见 _refusals。别处没有变过就沿用上次的结论，不每一项都重算。"""
        known = {}

        def check(place: str) -> None:
            mark = self._beside(run_id)
            if known.get("mark") != mark:
                known.update(mark=mark, told=self._refusals(run_id, plan))
            if found := known["told"].get(place) or known["told"].get(place.rpartition("/")[0]):
                raise Refused("CONFLICT", found.why)
        return check

    def _unplanned(self, run_id: str, result: PlanResult, doubtful, refused, carried: bool) -> dict:
        """计划没有封存：缺判断、放不下，或锁定待复核。接续的连同现在还缺什么一起说明。"""
        told = self._agreed(run_id)
        if carried:
            _, matrix, plan, _ = self._saved(run_id)
            seen, view = self._look(run_id)[0], accepted(self.harness.query(run_id))
            told = {**told, **self._account(run_id, matrix, plan, self._followed(run_id, seen), self._afar(run_id), seen.locks), "gaps": dump(self._advised(run_id, seen)), "balance": view["balance"],
                    "project_images": view["project_images"], **({"locks": held} if (held := self.locks(run_id, seen)) else {}), "refused": refused}
        reasons = [
            f"已锁定的“{lock.text}”（{lock.candidate} 的 {lock.relation}）待复核：{lock.recheck}。先不规划也不派发，请重新锁定或解除，再执行 resume"
            for lock in doubtful]
        return {
            "status": "CONFLICT" if doubtful else result.status, "run_id": run_id, "reasons": [*reasons, *result.reasons],
            "needs": self._needs(result), **told}

    def _history(self, run_id: str) -> dict[str, list[str]]:
        """接续时要让开的任务，分两样当场取：explored 是真的做过的，reserved 是此刻别处计划着、恢复就会派发的。后一样只管这一次，不留下来。"""
        know, kin = Known(self), others(self, run_id, line(self.harness.runs(), run_id), run_id)
        return {"explored": sorted(explored(kin, know)), "reserved": sorted({know(run).state.progress[key].task_id for run in kin for key in know.coming(run)})}

    def _plan(self, run_id: str, supplied: dict[str, Judgment]) -> PlanResult:
        inputs = self.harness.recorded(run_id, "input")
        # 先记余量再看图：别的运行正好在这中间出了那张图，也只会少算要出的，不会误报缺额。
        left, state, more = {name: max(amount, 0) for name, amount in self.harness.balance(run_id).items()}, {}, {}
        if inputs["spec"].get("round", 1) > 1:
            seen, *_ = self._look(run_id)
            if seen.needs and (inputs["spec"].get("fill") or inputs["spec"].get("goal")):
                # 带来的方案还没判完，就说不清现在到底缺什么。
                for question in seen.needs:
                    self.harness.record(run_id, "question", question.id, question, revise=True)
                return PlanResult("NEEDS", needs=seen.needs, reasons=("带来的方案还有没判完的，先用 deliver 交回答，再继续",))
            # 获准补的图与新任务合在一起核。已经有图和别处正在出的取回就行，不另算。待复核的锁定按还要守来估，只用来核够不够。
            pictures = len(self._drawable(run_id, seen.gaps))
            state, more = self._followed(run_id, seen).state, {
                "locks": tuple(replace(lock, recheck=None) for lock in seen.locks if cie.meaning(inputs["matrix"], lock.relation, lock.effect)), "beside": {"calls": pictures, "images": pictures} if pictures else {}, **self._history(run_id)}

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
        """反复计算，缺判断时取得了再算，返回最后的结果和手上的判断。kinds 是可用的记录种类和类型。

        本次给出的判断优先，其次沿用本项目对同一问题、同一材料已有的答案，这两种手上有几个就一起用。只有首次登记问题的一方可以询问，问人的一次一个。
        judge 是请模型作判断，当前还缺的一起问（_judged）。它的请求身份由问题决定，重复询问不会重发，所以不限于首次登记的一方。
        “未知”照常作为答案。只保存计算实际用到并接受的判断，有误的和没用到的都不会留下。
        """
        saved = {}
        for name, cls in kinds.items():
            saved.update({key: parse(cls, body) for key, body in self.harness.recorded(run_id, name).items()})
        answers, tried, failure, first = {**saved, **{key: item for key, item in supplied.items() if key in saved}}, set(), None, {}
        told: dict[str, Question] = {}

        def note(questions) -> None:
            """登记问题。同一问题的说明文字会带上目前已知的问题，以最近一次为准。"""
            first.update({key: new for key, new in zip((item.id for item in questions), self.harness.record_all(
                run_id, [("question", item.id, item, True) for item in questions])) if key not in first})
            told.update({item.id: item for item in questions})

        def take(question, answer) -> None:
            cls = ANSWERS[question.kind][1]
            if not isinstance(answer, cls) or answer.question_id != question.id or answer.by != question.answer_by:
                raise Refused("INVALID_INPUT", f"判断 {question.id} 须由 {question.answer_by} 针对该问题作出")
            answers[question.id] = answer
        left = []
        while True:
            result = compute(tuple(answers.values()))
            if result.status in ("INVALID_INPUT", "UNSUPPORTED"):
                return result, answers
            if fresh := {key: answers[key] for key in result.used if saved.get(key) != answers[key]}:
                # 计划封存前的判断决定了派发什么，不能更正。
                self.harness.record_all(run_id, [(KIND_OF[type(item)], key, item, not isinstance(item, Judgment)) for key, item in fresh.items()])
                saved |= fresh
            if failure:
                # 有一笔没有发出，或给出的不合约。同时做完的已经在上面存下，再说明原因。
                raise failure
            new, ready = [item for item in result.needs if item.id not in tried and told.get(item.id) != item], 0
            if new:
                known = self.harness.recall_all([(ANSWERS[item.kind][0], item.id) for item in new])
                # 要逐个问人的，轮到时才登记：登记过就算问过，中途断了不能把没问的也算进去。
                note([item for item, before in zip(new, known) if not self.ask or before or item.id in supplied])
                for question, before in zip(new, known):
                    if answer := supplied.get(question.id) or (before and parse(ANSWERS[question.kind][1], before)):
                        tried.add(question.id)
                        try:
                            take(question, answer)
                        except Refused as error:
                            if not ready:
                                raise
                            failure = error
                            break
                        ready += 1
            if ready:
                continue
            for question in (item for item in result.needs if item.id not in tried):
                tried.add(question.id)
                if told.get(question.id) != question:
                    note([question])
                if first[question.id] and self.ask:
                    take(question, parse(ANSWERS[question.kind][1], self.ask(question)))
                    break
                left.append(question.id)
            else:
                asked, left = [item for item in result.needs if item.id in left] if judge else [], []
                if not asked:
                    return result, answers
                found, failure = self._judged(run_id, judge, asked)
                for question, answer in found:
                    take(question, answer)
                if not found and not failure:
                    return result, answers

    def _judged(self, run_id: str, judge, questions: list) -> tuple[list[tuple], Exception | None]:
        """把当前缺的判断一起交给模型，最多同时做授权准许的笔数。返回取得的判断，按提问的先后，和没能发出的原因。

        能不能发只由 Harness 决定。名额被别的请求占着时，用剩下的名额接着做。还有别的在做，或提交之后有别的做完过，
        名额就可能空出来，再试；都没有的才算发不出去。
        发不出去就不再发新的，已经在做的等它做完。
        """
        room, waiting, going, found, failed = self.harness.recorded(run_id, "input")["grant"]["concurrency"], list(questions), {}, {}, {}
        ended = 0
        with ThreadPoolExecutor(max_workers=room) as pool:
            while going or waiting and not failed:
                while waiting and len(going) < room and not failed:
                    question = waiting.pop(0)
                    going[pool.submit(judge, question)] = question, ended
                for done in wait(going, return_when=FIRST_COMPLETED).done:
                    (question, before), error = going.pop(done), done.exception()
                    if isinstance(error, Refused) and error.status == "LIMIT" and (going or ended > before):
                        room = max(1, len(going))
                        waiting.insert(0, question)
                        continue
                    ended += 1
                    if error:
                        failed[question.id] = error
                    elif done.result() is not None:
                        found[question.id] = done.result()
        return ([(item, found[item.id]) for item in questions if item.id in found],
                next((failed[item.id] for item in questions if item.id in failed), None))

    def _deliver(self, run_id: str, policy: DeliveryPolicy, supplied: dict, judge: bool, stand_in: bool, whole: bool = False, renew=None, keep: tuple[str, ...] = (), again: int = 0) -> dict:
        """whole 是没有写每个方向最多几个，委托约定了要几套的就照套数列。again 是存下之前别处的依据变了，重算到第几次。"""
        asked = policy
        inputs = self.inputs(run_id)
        commission = agreed(inputs)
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
        # 先记下交过哪几份清单，再读内容：存这一份之前还是这几份，才没有漏看别处刚交的。
        lists = self._lists(run_id)
        before = self._handed(run_id, stand_in)
        if whole and spec.browse == "all":
            policy = replace(policy, top=None)
        if keep and not renew:
            raise Refused("INVALID_INPUT", "要留下的几版（keep）只在换一批（renew）时写")
        if renew:
            if absent := sorted({*keep} - {item.id for item in candidates}):
                raise Refused("NOT_FOUND", f"运行 {run_id} 没有要留下的 {'、'.join(absent)}")
            if renew != "all" and (absent := sorted({*renew} - {key for keys in before.values() for _, key in keys})):
                raise Refused("NOT_FOUND", f"没有清单 {'、'.join(absent)}，或那份清单一份也没有交齐")
            gone = {name for name, keys in before.items() if renew == "all" or {*renew} & {key for _, key in keys}} - {*keep}
            policy = replace(policy, first=keep, keep=keep, skip=tuple(sorted(gone & {item.id for item in candidates})))
        plain = spec.bound([item.id for item in spec.fixed if not item.id.startswith(LOCK)])
        checks = {item.id: told for item in candidates if (told := review.unsaid(item, pool["positions"]))}
        model = ModelJudge(self.harness, run_id, plain, matrix, candidates, places.usable(), self._owed(run_id), checks) if judge else None

        def observe(answers):
            return self._observe(run_id, spec, matrix, plan, candidates, places, answers)

        def compute(answers):
            seen = observe(answers)
            if model:
                model.features = {item.candidate: item for item in seen.features}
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
                *(pick(answers, cls) for cls in (Interchange, Ranking)), policy, pick(answers, Confirmation), pick(answers, Echo))
            return replace(found, used=(*seen.used, *found.used))

        saved = dict(places.looks)
        kinds = {name: cls for name, cls in ANSWERS.values() if cls not in (Judgment, Finding, Habit, Origin, Clash)}
        if goal := whole and commission.goal:
            policy = replace(policy, top=max(goal.count, len(candidates)), total=policy.total or (goal.count if goal.rule in ("exact", "most") else None))
        result, answers = self._resolve(run_id, {**kinds, mode("merge", stand_in): Confirmation}, compute, supplied, model)
        if result.status in ("INVALID_INPUT", "UNSUPPORTED"):
            return {"status": result.status, "run_id": run_id, "reasons": list(result.reasons)}
        # 这次交回的更正可能让锁定待复核，所以存下之后再取各位置的下一步。
        onwards, pool = self._onward(run_id), self._pool(run_id)
        held, met = stuck(onwards), {place: item["next"] for place, item in onwards.items() if item["reason"] in (MET, MADE)}
        part = {key: f"{item.why}。现在不用做。仍想多要，接续时把一共要几套写大，或用 --fill 写明要补的作用" for key, item in self._refusals(run_id, plan).items()}
        seen, progress = observe(tuple(answers.values())), review.progress(
            plan, pool, lambda task, slot: held or self.harness.barred(run_id, self._share(task, slot)))
        progress = [replace(item, barred=told, note=told) if item.state == "unsent" and not item.barred and (told := met.get(item.position.rpartition("/")[0]) or part.get(item.position)) else item for item in progress]
        barred = self.harness.barred(run_id, {"images": 1}, "preview") if seen.gaps else None
        gaps, pictures = [gap if gap.unseen else replace(gap, barred=barred) for gap in self._advised(run_id, seen)], places.usable()
        found = review.follow(plan, matrix, progress, seen.features, seen.verdicts, gaps, seen.doubts)
        if found.status != "OK":
            raise ContractError(f"搜索状态与记录不一致：{found.reasons[0]}")
        tasks = {task.id: task for task in plan.tasks}
        features, verdicts = ({item.candidate: item for item in items} for items in (seen.features, seen.verdicts))
        views, lacking = {}, review.waiting(matrix, gaps, seen.doubts)
        ceas = self._dossiers(spec, matrix, plan, candidates, pictures, seen) if matrix.views else {}
        for item in candidates:
            views[item.id] = view = review.candidate_view(item, progress, tasks, features, verdicts, checks.get(item.id))
            if cea := ceas.get(item.id):
                self.harness.record(run_id, "cea", cea_id(cea), cea)
                view |= {"images": {found["view"]: found["ref"] for found in cea["images"]}, "cea": cea_id(cea)}
        feedback, checked, changed = self._feedback(run_id, supplied)
        common = {
            "coverage": dump(found.coverage), "cells": dump(found.cells), "convergence": dump(found.convergence),
            "actions": dump(found.actions), "drafts": pool["drafts"], "surplus": pool["surplus"], **({"declined": pool["declined"]} if pool["declined"] else {}),
        }
        mark, look = self._beside(run_id), Known(self, {run_id: found})
        afar = self._afar(run_id, look)
        account, locks = self._account(run_id, matrix, plan, found, afar, seen.locks, look=look), self.locks(run_id, seen)
        report = {
            "status": result.status, "run_id": run_id, **account, **({"locks": locks} if locks else {}),
            **self._listed(commission), "unused_answers": sorted(set(supplied) - {*result.used, *checked}), **({"feedback": feedback} if feedback else {}),
        }
        if result.status == "NEEDS":
            return {**report, "needs": self._needs(result), "candidates": list(views.values()), **common}
        counted, good = self._apart(run_id, matrix, features, verdicts), sum(item.verdict == "qualified" for item in seen.verdicts)
        if goal and policy.total and len(result.delivery.entries) >= policy.total < good:
            # 多做出来的装不下：先列抵约定作用的，和彼此确实不同的。
            policy = replace(policy, first=tuple(apart.leading(account.get("due", []), counted, found.state, policy.total, keep, policy.skip)))
            result = compute(tuple(answers.values()))
        used = [answers[key] for key in result.used]
        arranged = review.arrange(result.delivery, views, lacking)
        beside, receiver, shown = review.behind(commission, arranged), Receiver(self.harness, run_id), ()
        if commission.suits:
            # 这份清单一存下就算交了，所以连同它一起看交齐没有。图或 CEA 打不开的不算。
            shown = [item["id"] for item in (*arranged["list"], *arranged["not_listed"]) if (item["id"] in beside or item in arranged["list"]) and not (matrix.views and receiver.problems(item))]
            report, account = {name: item for name, item in report.items() if name not in account}, self._account(run_id, matrix, plan, found, afar, seen.locks, shown, look)
            report |= account
        content = {
            **arranged, **review.compared(seen.features), **common,
            "notices": [
                *self._known_limits(pool["executors"]), *review.notices(seen.features, used, progress, pictures, gaps),
                *(review.reassigned(item) for item in changed), *review.owed(account), *(review.unmet(commission.goal, good, len(arranged["list"]), len(beside), afar) if commission.goal else ()), *review.unlisted_proof(account, {item["id"] for item in arranged["list"]}), *([held] if held else []),
                *counted.told(), *review.isolated(plan), *review.unlisted(commission)],
            **({"reassigned": changed} if changed else {}),
            # 约定的套数对这份清单，和彼此确实不同的至少、至多几套。
            **({"goal": {**review.against(commission.goal, good, len(arranged["list"]), len(beside), len(arranged["list"]) + len(beside), afar), "distinct": [len(counted.least()), counted.most()]}} if commission.goal else {}),
            # 问题 ID → 所依据的判断原件。更正之后，旧清单仍能查到当时的判断。
            "judgments": {item.question_id: digest(item) for item in used},
        }
        key = review.snapshot_id(content)
        behind = sure = False

        def latest() -> None:
            """存下的那一刻，从别处读来的还是不是这样。别处没有动过就不必重算。动过的按现在的重算一遍账，只认结果变没变。"""
            nonlocal behind, sure
            behind = renew == "all" and self._lists(run_id) != lists
            if not behind and self._beside(run_id) != mark:
                now = self._afar(run_id)
                behind = (now and now.grounds, self._account(run_id, matrix, plan, found, now, seen.locks, shown)) != (afar and afar.grounds, account)
            if behind:
                raise Refused("CONFLICT", "同一份委托在别处刚交了新的清单，或改了判断，这一份的依据已经变了。没有存下，请再执行一次")
            sure = True
        try:
            self.harness.record(run_id, mode("delivery", stand_in), key, content, still=latest)
            if not sure:
                # 内容与以前存过的相同，保存时不会核。这里照样核，不把旧结论当成现在的。
                latest()
        except Refused:
            if not behind or again >= 5:
                raise
            return self._deliver(run_id, asked, supplied, judge, stand_in, whole, renew, keep, again + 1)
        if matrix.views:
            for offer in result.offers:
                self.harness.record(run_id, "question", offer.id, offer)
            report |= {
                "receipt": receiver.check(content), "choices": self.choices(run_id, stand_in, ceas),
                "offers": [{"question_id": q.id, "direction": q.subject.partition(":")[0], "text": q.text, "members": list(q.materials[2:])}
                           for q in result.offers]}
        report["amounts"] = review.tally(
            plan, accepted(self.harness.query(run_id))["positions"], pool, run_id,
            counted, len(content["list"]),
            review.against(
                commission.goal, good, len(content["list"]), len(beside), report["receipt"]["delivered"] + sum(
                    item["id"] in beside and not receiver.problems(item) for item in content["not_listed"]) if "receipt" in report else len(content["list"]) + len(beside), afar) if commission.goal else None)
        # 列出的里，有几份是第一次交，几份在同一份委托更早的清单里交过。再打开同一份清单，数目不变。第一次交的旧作也不是新做出来的，做没做看 calls。
        shown, before = self._lists(run_id), self._handed(run_id, stand_in)
        earlier = {*shown[:shown.index((run_id, key))]}
        old = sum(bool(earlier & {*before.get(item["id"], ())}) for item in content["list"])
        report["amounts"] |= {"first": len(content["list"]) - old, "again": old}
        return {**report, "delivery": key, **content}

    def _beside(self, run_id: str) -> dict[str, int]:
        """同一份委托的别的运行各变到了哪里。没有变，从那里读来的就都还作数。"""
        return {name: seq for name, seq in self.harness.akin(run_id, "commission").items() if name != run_id}

    def _lists(self, run_id: str) -> list[tuple[str, str]]:
        """同一份委托存过的清单，按存入的先后，写作（运行，清单）。"""
        return self.harness.sequence(self.harness.akin(run_id, "commission"), ("delivery", mode("delivery", True)))

    def _handed(self, run_id: str, stand_in: bool) -> dict[str, list[tuple[str, str]]]:
        """同一份委托以前交过的，不论是哪次运行交的：方案 → 哪几份清单，按存入的先后，写作（运行，清单）。收在代表下面、当时也算了套数的同样算交过。列了却没有交齐的（图或 CEA 打不开）不算交过。"""
        runs = self.harness.akin(run_id, "commission")
        # 先读次序再读内容。清单只增不改，别处这时又存下一份，也只是内容多一份，不会有次序却没有内容。
        order = self.harness.sequence(runs, ("delivery", *([mode("delivery", True)] if stand_in else [])))
        saved, receivers, found = {name: self.deliveries(name, stand_in) for name in runs}, {}, {}
        for name, key in order:
            content, broken = saved[name][key], ()
            if any("cea" in item for item in content["list"]):
                receiver = receivers.setdefault(name, Receiver(self.harness, name))
                broken = {item["candidate"] for item in receiver.check(content)["short"]}
            for item in review.handed(content):
                if item not in broken:
                    found.setdefault(item, []).append((name, key))
        return found

    def _across(self, run_id: str, supplied: dict, judge: bool, earlier: bool) -> dict:
        spec, matrix, plan, _ = self._saved(run_id)
        seen, places, _ = self._look(run_id)
        candidates, state = parse(tuple[CandidateVersion, ...], accepted(self.harness.candidates(run_id))["candidates"], "候选"), self._followed(run_id, seen).state
        plain, pictures = spec.bound([item.id for item in spec.fixed if not item.id.startswith(LOCK)]), places.usable()
        model = ModelJudge(self.harness, run_id, plain, matrix, candidates, pictures, self._owed(run_id), {}) if judge else None
        result, _ = self._resolve(run_id, {"habit": Habit, "origin": Origin, "clash": Clash}, lambda answers: cie.recur(
            spec, matrix, state, candidates, pictures, *(pick(answers, cls) for cls in (Habit, Origin, Clash))), supplied, model)
        if result.status in ("INVALID_INPUT", "UNSUPPORTED"):
            return {"status": result.status, "run_id": run_id, "reasons": list(result.reasons)}
        texts, needs = {task.id: task.text for task in plan.tasks}, self._needs(result)
        compared, more = self._earlier(run_id, plain, matrix, state, supplied, judge) if earlier else (None, [])
        needs, counted = [*needs, *more], self._apart(run_id, matrix, state.features, state.verdicts)
        due = self._owing(matrix, self._followed(run_id, seen).due)
        return {
            "status": "NEEDS" if needs else result.status, "run_id": run_id, "repeats": [{
                **dump(item), "tasks": [texts[key] for key in item.tasks], **({"next": self._elsewhere(run_id, matrix, plan)} if item.ruling == "open" else {})}
                for item in result.repeats],
            "mechanisms": [{"text": text, "candidates": list(names)} for text, names in result.mechanisms.items()],
            "pairs": apart.between(counted, state.features.values(), result.clash),
            "standing": apart.standing(state.features, state.verdicts, counted.novel, due, tuple(compared["with"]) if compared else ()),
            **({"earlier": compared} if compared else {}), **({"needs": needs} if needs else {}), **({"reasons": list(result.reasons)} if result.reasons else {})}

    def _earlier(self, run_id: str, spec, matrix, state, supplied: dict, judge: bool) -> tuple[dict, list[dict]]:
        """与同一项目以前各次的成果对照，和还缺的归类。没有拿来比的、只能比机制的、还没有判完的，都写明是哪几次。"""
        runs, before, partial, pool, pictures = list(self.harness.runs()), {}, [], {}, []
        for other in runs[:runs.index(run_id)]:
            if not self.harness.recorded(other, "plan"):
                continue
            try:
                (old, rules, *_), (seen, places, _) = self._saved(other), self._look(other)
            except (Refused, ContractError) as error:
                partial.append({"run": other, "why": f"没有比，那次的记录现在读不出来：{error}"})
                continue
            if old.text != spec.text:
                partial.append({"run": other, "why": "没有比，委托不同"})
                continue
            found = self._made(other, seen.features, seen.verdicts, pool)
            before[other] = {**found, "alike": past.frame(rules) == past.frame(matrix)}
            if not before[other]["alike"]:
                partial.append({"run": other, "why": "只比了靠什么起作用。看的关系或作用写法不同，作用没法放在一起比"})
            if left := len(found["parents"]) - len(found["verdicts"]):
                partial.append({"run": other, "why": f"有 {left} 份还没有判过合不合格，没有算进来"})
            pictures += places.usable()
        now = self._made(run_id, state.features.values(), state.verdicts.values(), pool)
        pictures += self._look(run_id)[1].usable()
        good = sorted({name for found in (now, *before.values()) for name, verdict in found["verdicts"].items() if verdict == "qualified"})
        kinds, needs = {}, []
        if before and len(good) > 1:
            mine, shown = [pool[name] for name in good], list({(item.candidate, item.view): item for item in pictures if item.candidate in good}.values())
            model = ModelJudge(self.harness, run_id, spec, matrix, mine, shown, self._owed(run_id), {}) if judge else None
            told, _ = self._resolve(run_id, {"habit": Habit}, lambda answers: cie.sorted_by_mechanism(spec, mine, shown, pick(answers, Habit)), supplied, model)
            if told.status in ("INVALID_INPUT", "UNSUPPORTED"):
                raise ContractError(told.reasons[0])
            kinds, needs = told.mechanisms, self._needs(told)
        found, spent = past.added(now, before, kinds), Counter()
        for place in accepted(self.harness.query(run_id))["positions"]:
            for row in place["requests"]:
                if row["run_id"] == run_id:
                    spent.update({"calls": row["attempts"], **({"images": row["attempts"]} if place["use"] == "preview" else {})})
        count = len(found["choices"])
        return {"with": list(before), "partial": partial, **found, "spent": dict(spent),
                "each": {name: round(amount / count, 1) for name, amount in spent.items()} if count else None}, needs

    def _made(self, run_id: str, features, verdicts, pool: dict) -> dict:
        """一次运行判过的成果，方案原文并进 pool。"""
        mine = {item.id: item for item in parse(tuple[CandidateVersion, ...], accepted(self.harness.candidates(run_id))["candidates"], "候选")}
        pool |= mine
        return {"features": {item.candidate: item for item in features}, "verdicts": {item.candidate: item.verdict for item in verdicts},
                "parents": {name: item.parent for name, item in mine.items()}}

    def _prospects(self, run_id: str, matrix, plan, seen) -> dict[str, dict]:
        """值得深化的各份：现在做得怎样、放弃它会少什么、再做一次最多要多少、放不放得下、已经被哪次接续带走或暂缓。"""
        features, verdicts = ({item.candidate: item for item in items} for items in (seen.features, seen.verdicts))
        wanted, tasks = [name for name, item in verdicts.items() if item.develop], {task.id: task for task in plan.tasks}
        if not wanted:
            return {}
        counted, owed = self._apart(run_id, matrix, features, verdicts), self._owed(run_id)
        left = {name: amount - owed.get(name, 0) for name, amount in self.harness.balance(run_id).items()}
        heirs = {name: carry for name, carry in self.harness.runs().items() if carry and carry["parent"] == run_id and carry["candidates"]}
        found = {}
        for name in wanted:
            views = len(cie.needed(matrix, tasks[features[name].task_id]))
            # 改版由主责作出，不占构思。每张图出一次、看一次，认作用和判合格各一次。
            cost = {"calls": 2 * views + 2, **({"images": views} if views else {})}
            short = {key: amount - left.get(key, 0) for key, amount in cost.items() if left.get(key, 0) < amount}
            brought = {run: [item["candidate"] for item in carry["candidates"]] for run, carry in heirs.items()}
            taken = [{"run": run, "basis": heirs[run].get("basis")} for run, names in brought.items() if name in names]
            passed = [{"run": run, "instead": names, "basis": heirs[run].get("basis")} for run, names in brought.items() if name not in names]
            found[name] = {
                "verdict": verdicts[name].verdict, "basis": verdicts[name].basis, "only": apart.alone(name, features, verdicts, counted.novel), "cost": cost,
                **({"short": short} if short else {}), **({"taken": taken} if taken else {}), **({"passed": passed} if passed else {})}
        return found

    def _elsewhere(self, run_id: str, matrix: Matrix, plan: TaskPlan) -> str:
        """核清以后怎样去试别的。这次运行不自动加派，写明备选里还有没有放得下的。"""
        left, sent = self.harness.balance(run_id), {row.task_id for row in (*plan.rows, *plan.carried)}

        def fits(task) -> bool:
            pictures = len(cie.needed(matrix, task)) * task.outputs
            return all(left.get(name, 0) >= amount for name, amount in {**task.cost, "calls": task.outputs + pictures, **({"images": pictures} if pictures else {})}.items())
        spare = Counter(task.text.rstrip("。；") for task in plan.tasks if task.id not in sent and fits(task))
        return ("把它列成可以变的一项再去试：下次 prepare 用 --adjust 加一条（change 写 add），或直接写进矩阵的变量。这次运行不自动加派。" + (
            f"备选里还有 {spare.total()} 项没有派发、按现在的余量放得下：{'；'.join(f'{text}（{count} 项）' if count > 1 else text for text, count in spare.items())}。要试就另开运行" if spare else "这次的备选里没有余量放得下的另一项，要试须另开运行"))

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
        return Weighing(place, compute, kinds, left, sent, sure, unclear, rest, over, closed, bool(taken), assigned, until, late)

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
            basis, old = result.change and {
                **{name: value for name, value in dump(result.change).items() if name != "task"}, "resources": found.left}, found.basis
            same = old and basis and {**old, "resources": None} == {**basis, "resources": None}
            # 依据变了先撤回旧的，再登记新的。在两步之间中断，就是原来的任务，下次照样重算。
            for given in () if same else (*([(None,)] if old else []), *([(result.change.task, basis)] if basis else [])):
                done = self.harness.assign(run_id, found.place, *given)
                if done["status"] != "OK":
                    return {found.place}, None, [*refused, {"position": found.place, "status": done["status"], "reason": done["reason"]}]
        aim = found.aim(result)
        return (set() if aim else {found.place}), aim and self._still(run_id, found, aim), refused

    def _kept(self, run_id: str) -> tuple[str, str, bool] | None:
        """留着等改派、还没有派发的机会：哪一个，接下来怎样，用户是不是已经同意改派。与 _settle 用同一个决定，只看不登记。"""
        found = self._weigh(run_id)
        if not found or not found.place or found.sent:
            return None
        result = self._amended(run_id, found, {})[0]
        return found.place, self._next(run_id, found, result), bool(result.change)

    def unagreed(self, run_id: str, place: str) -> None:
        """别的运行要接过这个机会原来的任务：用户已经同意改派、还没有派发的不能接。"""
        if (kept := self._kept(run_id)) and kept[0] == place and kept[2]:
            raise Refused("CONFLICT", f"运行 {run_id} 的机会 {place} 已经同意改派，还没有派发，不能转交原来的任务。{self._onward(run_id)[place]['next']}")

    def _still(self, run_id: str, found: Weighing, aim: tuple):
        """发出时再核：把同一个决定再算一次，结果不同就不放行。只看结果，不影响结果的变化不拦。

        确有一份收下了，其余几份跟着做。到了时限才按原计划的，之后怎样都不再改派，不必再核。
        """
        def still():
            now = self._weigh(run_id, found)
            if not now.sure and now.aim(self._amended(run_id, now, {})[0]) != aim:
                raise Refused("CONFLICT", f"机会 {number(found.place)} 的依据刚变过，须重新决定")
        return None if found.sure or (found.late and aim == PLANNED) else still

    def _again(self, run_id: str, request_id: str, redo: bool = False):
        """用户指明再执行一次的这一笔，属于留下的机会、又还没有派发的，须正是现在该做的那一项。返回发出时再核一次的办法，不属于的返回空。

        有过锁定的运行里，存着的内容须合现在的锁定。redo 表示重出：预览图按现在的锁定重写，不核旧内容，锁定待复核的由 _bound 拦。
        """
        request = accepted(self.harness.query(run_id, request_id))["request"]
        if not (redo and request["task"]["use"] == "preview") and (told := self._stale(run_id, request, True)):
            raise Refused("CONFLICT", told)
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
        offers 是等用户回答的，decided 是用户答过、现在还能改口的：派发或转交之后就没有了，撤权之后仍可撤回。能不能存下只由 confirm 判断。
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

        def shown(asked, members, relation: str) -> dict:
            return {"question_id": asked.id, "text": asked.text, "members": list(members), "relation": relation}
        return {
            "opportunity": found.place, "sent": found.sent, "until": found.until if open_ else None, "next": self._next(run_id, found, result),
            "assigned": changed[0] if changed else None,
            "waiting": list(result.waiting) if open_ else [], "reasons": list(result.reasons) if open_ else [],
            "needs": self._needs(result) if open_ else [],
            "offers": [shown(item, result.members, result.relation) for item in result.offers] if open_ else [],
            "decided": [
                {**shown(item.question, item.members, item.relation), "answer": item.answer} for item in result.decided] if open_ and not found.moved else [],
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
        task = ExecutionTask(
            schema="execution-task/1", run_id=run_id, project=spec.project, operator=self.harness.operator,
            grant_id=self.harness.recorded(run_id, "input")["grant"]["id"], use="probe", executor=self.harness.executor.name,
            task_id=key, version=digest(content), slot=probe.view, segments=segments(wanted),
            visible=(*wanted, *(image.source for image in images)), must_carry=tuple(line for lines in wanted.values() for line in lines),
            returns=ReturnContract(1, ("caption",), 1), cost={"images": 1}, images=images)
        # 上次没有被受理的，现在仍要做，沿用原身份再发。只差程序的固定说法的，照登记时的正文发。
        place = f"{key}/{probe.view}"
        known = next((self.harness.query(run_id, item["requests"][-1]["request_id"])["request"]["task"] for item in self.harness.query(run_id)["positions"] if item["position"] == place), None)
        if known and _asked(known) == _asked(dump(task)):
            task = parse(ExecutionTask, known)
        return self._submit(run_id, [task], {place: {"leave": self._owed(run_id), "resend": True}})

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
            item.id: {**dossier(
                review.binding(spec, matrix, item, tasks[item.task_id], seen), item, review.candidate_view(item, (), tasks, features, verdicts),
                [found for found in pictures if found.candidate == item.id], lacking.get(item.id, ())),
                # 以后的商业制作从同版 CEA 带出同一份规范。
                **({"display": {"expert": matrix.expert, **dump(matrix.display)}} if matrix.display else {})}
            for item in candidates}

    def _draw(self, run_id: str, resend: bool = False) -> list[dict]:
        """补齐从来没有出过、也没有沿用的必要视图，返回没有被受理的项。出过的不自动重画，由用户用 redo 明确要求。

        别的运行为同一张图发过、已停止又没有图的，接着它补一次。还没有核实停止的不补，写明在等哪一笔。
        resend 表示有过锁定的运行里，登记过而从未被收下的也按现在的锁定再发。要守的锁定待复核的，先不出图。
        """
        spec, matrix, plan, _ = self._saved(run_id)
        if not matrix.views:
            return []
        seen = self._look(run_id)[0]
        gaps, doubtful = seen.gaps, {item.candidate for item in seen.doubts}
        wanted, places = [item for item in self._drawable(run_id, gaps) if item[0].candidate not in doubtful], {item["position"]: item for item in self.harness.query(run_id)["positions"]}
        others = [
            {"position": key, "status": "CONFLICT", "reason": places[key]["next"]} for key in (f"{gap.candidate}/{gap.view}" for gap in gaps)
            if key in places and places[key]["requests"][-1]["run_id"] != run_id and not places[key]["items"] and not places[key]["follow"]]
        permitted = self._permitted(run_id)
        others += [
            {"position": f"{gap.candidate}/{gap.view}", "status": "DENIED", "reason": UNASKED}
            for gap in gaps if not gap.request_id and not permitted(gap)]
        tasks, how = [], {}
        claim = self._claiming(run_id, plan)
        for gap, follow in wanted:
            try:
                claim(gap.candidate)
            except Refused as refusal:
                others.append({"position": f"{gap.candidate}/{gap.view}", "status": refusal.status, "reason": refusal.reason})
                continue
            tasks.append(self._preview(run_id, spec, matrix, gap.candidate, gap.view))
            how[f"{gap.candidate}/{gap.view}"] = {"again": follow}
        others += self._retry(run_id) if resend and self._decided(run_id) else []
        return others + self._submit(run_id, tasks, how)

    def _extra(self, run_id: str, pictures) -> list[ExecutionTask]:
        """用户另要的几张图。已经出过的改用 redo，没有关系用得到的视图出了也没有人看。"""
        spec, matrix, *_ = self._saved(run_id)
        (seen, places, _), views = self._look(run_id), cie.looked(matrix)
        wanted = [tuple(key.partition("/")[::2]) for key in dict.fromkeys(pictures)]
        for name, view in wanted:
            if name not in places.parents or view not in views:
                raise Refused("NOT_FOUND", f"没有 {name}/{view} 这张图可出。写成 方案/视图，这次看图用得到的视图是 {'、'.join(views)}")
            if places.chain(name, view):
                raise Refused("CONFLICT", f"{name}/{view} 已经出过，要重出用 redo")
        return [self._preview(run_id, spec, matrix, name, view) for name, view in wanted]

    def _redone(self, run_id: str, request: dict) -> dict:
        """同一张图按现在的锁定写出来是什么样。要改正的问题和照着改的那张图照旧。"""
        (spec, matrix, *_), task = self._saved(run_id), request["task"]
        return dump(self._preview(run_id, spec, matrix, task["task_id"], task["slot"], self._issue(task), self._attached(spec, task)))

    def _retry(self, run_id: str, request_id: str | None = None) -> list[dict]:
        """有过锁定的运行里，再发从未被收下的：指名的那一笔，不指名就是全部预览图。

        内容没变沿用原来的身份，锁定变了的预览图以它为前序按现在的发。现在用不到的、要守的锁定待复核的都不发。
        """
        seen, places, _ = self._look(run_id)
        needed = {f"{gap.candidate}/{gap.view}" for gap in seen.gaps} | {"/".join(key) for key in places.now}
        doubtful, tasks, how, refused = {item.candidate for item in seen.doubts}, [], {}, []
        for place in self.harness.query(run_id)["positions"]:
            row, key = place["requests"][-1], place["position"]
            if row["taken"] is not False or row["run_id"] != run_id or request_id not in (None, row["request_id"]):
                continue
            if place["use"] == "ideation" and request_id:
                return self._dispatch(run_id, set(), None, True, key)
            if place["use"] != "preview":
                continue
            if key not in needed or key.partition("/")[0] in doubtful:
                refused += [{"position": key, "status": "CONFLICT", "reason": "按现在的锁定用不到这张图，或它要守的锁定待复核，没有再发"}] if request_id else []
                continue
            request = self.harness.query(run_id, row["request_id"])["request"]
            now = self._redone(run_id, request)
            # 只差程序的固定说法，就还是登记过的那一笔，照登记时的正文发。
            now = request["task"] if _asked(now) == _asked(request["task"]) else now
            before = {"predecessor": request["predecessor"], "reason": request["reason"]} if request["predecessor"] else None
            tasks.append(parse(ExecutionTask, now))
            how[key] = {"again": before, "resend": True} if now == request["task"] else {"again": {"predecessor": row["request_id"], "reason": "changed"}}
        return refused + self._submit(run_id, tasks, how)

    def _drawable(self, run_id: str, gaps) -> list[tuple]:
        """现在该由这次运行自动补的图，和要接着哪一笔。能不能接着补由 Harness 给出（follow）。

        自己出过又没有得到图的不自动再补，由用户决定。接续时，带来的方案只补获准的视图。
        """
        permitted, places = self._permitted(run_id), {
            item["position"]: item["follow"] for item in self.harness.query(run_id)["positions"]
            if item["use"] == "preview" and all(row["run_id"] != run_id for row in item["requests"])}
        found = [(gap, places.get(f"{gap.candidate}/{gap.view}")) for gap in gaps if permitted(gap)]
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

    @staticmethod
    def _attached(spec: SearchSpec, task: dict) -> ImageInput | None:
        """登记这一笔重出时附的上一张图，排在委托的图片之后。没有附就为空。"""
        return next((parse(ImageInput, image) for image in task.get("images", ())[len(spec.images):]), None)

    def _base(self, run_id: str, spec: SearchSpec, places: review.Places, owner: str, view: str, request_id: str) -> tuple[ImageInput | None, str]:
        """接续这一笔重出时照哪张图改：它自己，或它之前最近得到的那一张。那一张用不了就不附，不改用更早的，免得把后来改对的又改回去。"""
        position, row = places.last(owner, view, request_id) or (None, None)
        if not row:
            return None, "前面没有得到过图"
        image = next(item for item in row["result"]["images"] if item["ref"] == row["result"]["complete"][0]["images"][0])
        found = ImageInput(f"{DRAWN}{position}", image["ref"][:16], "reference", image["media_type"], image["ref"])
        limits = self.harness.executor.capabilities.images
        most = limits.references if limits else 0
        if not self.harness.recall("image", canonical([found.source, found.version])) or not self.harness.intact(found.ref):
            return None, f"{row['request_id']} 的图打不开"
        if len(spec.images) + 1 > most:
            return None, f"加上它会超过执行端一次最多 {most} 张图"
        return found, row["request_id"]

    def _preview(
        self, run_id: str, spec, matrix, candidate: str, view: str, issue: str | None = None, base: ImageInput | None = None,
    ) -> ExecutionTask:
        """按候选版本和视图确定位置，换行列或名次都不会变成另一张图。base 是重出时照着改的上一张图。"""
        item = parse(CandidateVersion, self.harness.recorded(run_id, "candidate")[candidate])
        wanted = picture(
            self._bound(run_id, spec, matrix, item), matrix, item, next(known for known in matrix.views if known.id == view), issue,
            base and base.source.removeprefix(DRAWN).partition("/")[0])
        images = (*spec.images, *([base] if base else ()))
        return ExecutionTask(
            schema="execution-task/1", run_id=run_id, project=spec.project, operator=self.harness.operator,
            grant_id=self.harness.recorded(run_id, "input")["grant"]["id"], use="preview", executor=self.harness.executor.name,
            task_id=candidate, version=candidate, slot=view, segments=segments(wanted),
            visible=(*wanted, *(image.source for image in images)),
            must_carry=tuple(line for lines in wanted.values() for line in lines),
            returns=ReturnContract(1, ("caption",), 1), cost={"images": 1}, images=images)

    def _redraw(self, run_id: str, task: ExecutionTask, again: dict, issue: str | None, candidate: str | None) -> tuple:
        """返回重出的任务、它接续的前序，和附没附上一张图。沿用上一版图的改版，在自己的位置上头一次出图，没有前序。

        同样的要求已经登记过的，任务为空，直接取回那一笔。照着改的那张图只在头一次登记时选，之后以那一笔记着的为准，丢了也不影响取回。
        """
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
        # 没有被收下、又因锁定变了另起的，实际发出的是它后面那一笔。
        changed = {row["request_id"] for row in places.rows.get(f"{owner}/{view}", ()) if row["reason"] == "changed"}
        while then + 1 < len(chain) and chain[then + 1] in changed:
            then += 1
        if then < len(chain):
            known = self.harness.query(run_id, chain[then])["request"]["task"]
            base = self._attached(spec, known)
            if _asked(known) != _asked(dump(self._preview(run_id, spec, matrix, owner, view, wanted, base))):
                raise Refused("CONFLICT", f"请求 {request_id} 已经按别的要求重出过，再要改请以 {chain[-1]} 为前序")
            return None, None, {"base": f"{chain[then]} 已按同样的要求登记过，取回它，没有另发。{'它附了上一张图' if base else '它没有附上一张图'}"}
        base, why = self._base(run_id, spec, places, owner, view, request_id)
        if base and not wanted:
            base, why = None, "没有写明要改哪里"
        return self._preview(run_id, spec, matrix, owner, view, wanted, base), again if task.task_id == owner else None, {
            "base": f"附了 {why} 的图，照它改" if base else f"没有附上一张图：{why}。这次按方案重出，没有要求改的地方也可能变"}

    def _record(self, run_id: str, name: str) -> dict:
        kind, _, key = name.partition("/")
        found = self.harness.recorded(run_id, kind)
        if key not in found:
            raise Refused("NOT_FOUND", f"运行 {run_id} 没有记录 {name}")
        return {"status": "OK", "run_id": run_id, "record": name, "content": found[key]}

    def _matrix(self, saved: dict) -> Matrix:
        """存着的矩阵。一条命令里反复取的都是同一份，内容逐项相同才沿用上一次读好的，不再重读一遍。"""
        known, made = self._read
        if known != saved:
            made = parse(Matrix, saved)
            self._read = saved, made
        return made

    def _saved(self, run_id: str) -> tuple[SearchSpec, Matrix, TaskPlan, str]:
        """规范、矩阵、现行计划和封存计划的引用。改派过的机会，现行计划里就是换过的任务。

        规范里连同计划封存时的锁定要求，用来读懂带着它们派发的任务。
        """
        inputs = self.inputs(run_id)
        spec, matrix = parse(SearchSpec, inputs["spec"]), self._matrix(inputs["matrix"])
        if "continuation" in inputs and not self.harness.recorded(run_id, "plan"):
            # 接续还没有封存计划时，先按带来的方案看。
            return spec, matrix, self._begun(spec, matrix, parse(Continuation, inputs["continuation"])), None
        plan, ref = self.harness.current_plan(run_id)
        return replace(spec, past=(*spec.past, *(cie.holding(matrix, lock) for lock in plan.locks))), matrix, plan, ref

    def _begun(self, spec: SearchSpec, matrix: Matrix, carry: Continuation) -> TaskPlan:
        before = self.harness.recorded(carry.parent, "input")["matrix"]
        places = {item.position: item.task for item in carry.candidates}
        found = cie.inherit(spec, matrix, before, sorted(places.items()), {image.view for item in carry.candidates for image in item.previews})
        if found.status != "OK":
            raise Refused(found.status, found.reasons[0])
        return found.plan

    def _task(self, run_id, spec, matrix, plan, plan_ref, row, slot, before: ReturnContract | None = None) -> ExecutionTask:
        """before 是这个位置最初的返回约定，再执行须与它相同。1.0.0 登记过的没有说明一栏，要求也照当时的写。"""
        grant = parse(Grant, self.harness.recorded(run_id, "input")["grant"])
        chosen = next(task for task in plan.tasks if task.id == row.task_id)
        spec = spec.bound(chosen.constraints)
        wanted, parts, asked = statements(spec, matrix, chosen), self.express(spec, matrix, chosen), before or ReturnContract(1, (*FIELDS, NOTE))
        if NOTE not in asked.fields:
            wanted["returns"] = [returns(False)]
            parts = tuple(replace(part, text=part.text.replace(returns(), returns(False))) for part in parts)
        return ExecutionTask(
            schema="execution-task/1", run_id=run_id, project=spec.project, operator=self.harness.operator,
            grant_id=grant.id, use="ideation", executor=self.harness.executor.name,
            task_id=row.task_id, version=row.task_ref, slot=slot,
            segments=parts, images=spec.images,
            visible=(*wanted, *(image.source for image in spec.images)), must_carry=tuple(line for lines in wanted.values() for line in lines),
            returns=asked, cost=self._share(chosen, slot),
            source=SearchSource(plan_ref, row.batch, row.opportunity, row.task_ref),
        )

    @staticmethod
    def _share(task, slot: str) -> dict[str, int]:
        """TaskSpec 的资源估计是整行的，逐份执行时按份分摊，余数记在第一份。"""
        first = slot == "s1"
        return {name: amount // task.outputs + (amount % task.outputs if first else 0) for name, amount in task.cost.items()}

    def _dispatch(self, run_id: str, kept: set[str], still, resend: bool = False, only: str | None = None) -> list[dict]:
        """提交现行计划中还没有交出去的位置，kept 里的机会先留着，only 是只处理哪一个位置。并发由授权限定，返回未被受理的项。

        换了任务的位置，以从未被收下的那一笔为前序接着发。任务没换的沿用原来的身份，其中留下的机会由 resend 决定是否再发，其余的 Harness 已经重试过。
        留下的机会发出时用 still 再核一次。接续的任务带着封存时的锁定，锁定后来变了就不发。
        """
        spec, matrix, plan, plan_ref = self._saved(run_id)
        if self._shifted(run_id):
            waiting = {place: item["next"] for place, item in self._onward(run_id).items() if item["reason"].startswith(SHIFTED)}
            # 一项任务要交几份、只收下了一部分的，其余几份也不照旧发。
            waiting |= {item["position"]: item["next"] for item in self._told(run_id, self.harness.query(run_id)["positions"])
                        if item["use"] == "ideation" and item["requests"][-1]["taken"] is False and item["position"].rpartition("/")[0] not in waiting}
            return [{"position": place, "status": "DENIED", "reason": told} for place, told in waiting.items()]
        decided = self._decided(run_id)
        places = {item["position"]: item for item in self.harness.query(run_id)["positions"]}
        outputs = {task.id: task.outputs for task in plan.tasks}
        fresh, how, claim = [], {}, self._claiming(run_id, plan)

        def checked(place: str, position: str):
            def both() -> None:
                if still and place in plan.held:
                    still()
                claim(position)
            return both
        for row in plan.rows:
            place = f"{row.batch}/{row.opportunity}"
            for position, slot in ((f"{place}/s{i}", f"s{i}") for i in range(1, outputs[row.task_id] + 1) if place not in kept):
                if only and (position != only or place in plan.held):
                    continue
                known = places.get(position)
                before = known and known["requests"][-1]
                if before and before["taken"] is not False:
                    continue
                saved = before and self.harness.query(run_id, before["request_id"])["request"]["task"]
                same = before and saved["task_id"] == row.task_id
                if same and not (resend and (known["conditional"] or decided)):
                    continue
                follows, reason = (before["predecessor"], before["reason"]) if same else (before and before["request_id"], "user_request")
                how[position] = {
                    "again": {"predecessor": follows, "reason": reason} if follows else None,
                    "still": checked(place, position), "resend": resend}
                # 沿用原来身份的，内容也用登记时的那一份。
                fresh.append(parse(ExecutionTask, saved) if same else self._task(
                    run_id, spec, matrix, plan, plan_ref, row, slot,
                    self.harness.follow_up(run_id, follows, reason).returns if follows else None))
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
            # 不看图、又没有约定过什么的，完成与否只看有没有收齐，不必认特征，也不存候选。有约定的都要认，否则与清单答得不一样。
            spec, matrix, plan, _ = self._saved(run_id)
            given = agreed(inputs)
            keep = bool(matrix.views or spec.wanted or "continuation" in inputs or given and review.agreed(given))
            seen = self._look(run_id)[0] if keep else ObserveResult("OK")
            # 一次操作里各处共用一份读数，用完就丢。
            look = Known(self, {run_id: (found := self._followed(run_id, seen, keep))})
            account = self._account(run_id, matrix, plan, found, self._afar(run_id, look), seen.locks, look=look)
        view = accepted(self.harness.query(run_id))
        positions = self._told(run_id, view["positions"])
        if "plan/plan" in view["records"]:
            saved = dump(self.harness.current_plan(run_id)[0])
            tasks = {task["id"]: task for task in saved["tasks"]}
            brief = ("direction", "operator", "parameters", "opens", "text")

            def shown(key: str) -> dict:
                """后来才有的两项，任务里有才列。"""
                return {name: tasks[key][name] for name in (*brief, "start", "states") if name in brief or name in tasks[key]}
            report["plan"] = {
                "rows": [
                    {"opportunity": row["opportunity"], "task_id": row["task_id"], **{name: row[name] for name in ("replaces", "origin") if name in row},
                     **shown(row["task_id"])} for row in saved["rows"]
                ],
                "unselected": [
                    {**item, **shown(item["task_id"])} for item in saved["unselected"]
                ],
                "excluded": saved["excluded"], "unresolved_limits": saved["unresolved_limits"],
                "truncated": saved["truncated"], "ref": view["records"]["plan/plan"],
                **({"isolated": saved["isolated"]} if "isolated" in saved else {}),
                **({"estimate": inputs["spec"]["estimate"]} if "estimate" in inputs["spec"] else {}),
            }
            report["amounts"] = review.tally(parse(TaskPlan, saved), view["positions"], accepted(self.harness.candidates(run_id, keep)), run_id)
        if "spec" in inputs:
            report |= self._listed(agreed(inputs)) if seen else self._agreed(run_id)
        if seen:
            report |= account
            if matrix.views:
                report["gaps"] = dump(self._advised(run_id, seen, positions))
            if held := self.locks(run_id, seen):
                report["locks"] = held
            if held := stuck(self._onward(run_id)):
                report["next"] = held
        if report["plan"]:
            if feedback := self._feedback(run_id, None)[0]:
                report["feedback"] = feedback
        report["positions"] = [
            {"position": p["position"], "use": p["use"], "state": p["state"], "request_id": p["requests"][-1]["request_id"],
             "items": [item["item"] for item in p["items"]],
             "next": p["next"], "note": p["requests"][-1]["note"], "running": p["running"],
             # 别的运行为同一张图花的，不算在这次运行里。
             "settled": [r["settled"] for r in p["requests"] if r["run_id"] == run_id], "requests": [r["request_id"] for r in p["requests"]]}
            for p in positions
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
