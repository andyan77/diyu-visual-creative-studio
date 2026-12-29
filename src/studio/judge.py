"""把看图、认作用、判合格、判互换和排序交给执行端的模型。

每个问题经 Harness 单独发一次，与创作和其他问题互不可见。请求身份由问题决定，重复询问不会重复发送。
独立观察只收到图和要看的地方，不知道方案、任务和委托。模型的回答一律写明 model，未经校准，不代表专业质量。
几版一起比较时，只给各版认出的作用和图，不给单看一版时写下的依据：那里提到的图不在这一次的次序里。
"""

from __future__ import annotations

import re

import cie
from contracts.codec import ContractError, digest, parse, text_digest
from contracts.execution import ExecutionTask, Grant, ImageInput, ReturnContract
from contracts.review import ABSENT, UNKNOWN, Appraisal, Clash, Echo, Flaw, Habit, Interchange, Observation, Origin, Ranking, Viewing
from contracts.search import Effect, Matrix, Question, SearchSpec
from harness import Harness, Refused
from studio.express import given, scheme, segments

NONE = "无"
# 已列关系之外的新关系，与契约 Discovery 的字段一一对应。哪种任务都问，不要求有。后两项有图才问。
NEW = {
    "relation": "靠已列关系之外的什么新关系成立，只是换了名字的不算", "subject": "新关系作用于什么",
    "effect": "相对已列的关系新在哪里", "where": "在图里哪个位置看到"}
PROVED = {
    "views": "这处新关系要在哪几个视图里才看得清，只写视图名，几个用顿号隔开。该看的视图这次没有图，也照写",
    "seen": "在这些视图的图里看清了没有：确实做到写 yes，看清了却没有做到写 no，看不清、被挡住、被裁掉或没有那张图写 unclear"}
# 逐件核对商品的结论。后两种不能证明作用，连同写明的问题由程序并进那个视图的问题，不让模型另写一遍。
SAME, HIDDEN, WRONG, UNSURE = "相符", "未入画", "不符", "待核"
GOODS = (
    "第 {n} 张图那件商品（{source}），只核它在预览图里露出来的部位。每个部位先写预览图里实际的形状、朝向、数目或颜色，"
    "再写商品原图里同一部位的，再比对，角度、长短、宽窄明显不同也算不同。被遮住、没有入画的部位和尺寸数字、成分不核，也不用写。整件没有露出来就写未入画")
RESULT = (
    "{view}图里这件商品的结论。露出来的部位都看清且相同，只写相符。整件没有露出来，只写未入画。有不同，写“不符：”加问题。"
    "露出来了却分辨不清是否相同，写“待核：”加问题。问题写明是哪个部位、现在画成什么样、应该是什么样，有几处都写上，重出时照它改")


# 对照展示规范的结论，写法 → 契约里的值。
NORMED = {"符合": "met", "不符": "broken", "看不清": "unclear"}
NORM = (
    "{view}图符不符合问题里的展示规范，逐条对照看到的背景、地面、画面里的东西和取景。每一条都做到，只写符合。有一条没做到，写“不符：”加是哪里。"
    "判断不了，写“看不清：”加是哪里。规范写明允许的不算不符")


class ModelJudge:
    """features 是目前的特征，由 Studio 在每次提问前更新。leave 是计划里的任务还没花、要先给它们留够的。

    checks 是单看某一版之前要先知道的事，如条件栏空着。
    """

    def __init__(self, harness: Harness, run_id: str, spec: SearchSpec, matrix: Matrix, candidates, pictures, leave: dict[str, int], checks: dict[str, str]):
        self.harness, self.run_id, self.spec, self.leave = harness, run_id, spec, leave
        self.candidates = {item.id: item for item in candidates}
        self.relations = {item.id: item for item in cie.usable(matrix).relations if item.effects}
        self.display, self.quotes = matrix.display, tuple(dict.fromkeys(basis.text for item in cie.usable(matrix).dimensions for basis in item.basis))
        used = {view.id for view in matrix.views} if self.display else {view for item in self.relations.values() for view in item.views}
        self.views = {view.id: view.label or view.id for view in matrix.views if view.id in used}
        self.pictures = {
            name: [item for view in self.views for item in pictures if (item.candidate, item.view) == (name, view)]
            for name in self.candidates}
        self.features, self.checks = {}, checks
        self.grant = parse(Grant, harness.recorded(run_id, "input")["grant"]).id

    def __call__(self, question: Question):
        """返回对应的判断。回答不合要求时再问一次，仍不合或结果不明就返回 None，留给人回答。可以几个问题同时问。

        这次运行已经问过的，照登记时的正文和返回约定接着做，不按现在的写法另写，所以换了版本也接得上，收下过的不会再发。
        """
        parts, pictures, fields, read = getattr(self, f"_{question.kind}")(question)
        shown = [] if question.kind == "viewing" else list(self.spec.images)
        images = [*shown, *(ImageInput(item.source, item.version, "reference", item.media_type, item.ref) for item in pictures)]
        limits = self.harness.executor.capabilities.images
        if images and (not limits or len(images) > limits.inputs):
            return None
        if question.kind != "viewing":
            parts = {**given(self.spec), **parts}
            if pictures:
                parts["pictures"] = [
                    *(f"随附第 {n} 张图：候选 {item.candidate} 的{self.views[item.view]}预览图" for n, item in enumerate(pictures, len(shown) + 1)),
                    "回答里提到预览图时写候选编号加视图名，提到商品图时写商品名，不写第几张。",
                    *([f"图多放不下，每份只附了一张。没有附上的：{left}。要靠它们才看得出的，写说不清，不要当成没有。"] if (left := self._left(pictures)) else [])]
        parts["question"] = [question.text]
        parts["returns"] = ["返回一个 JSON 列表，共 1 项，字段如下，每个都要写：", *(f"{name}：{text}" for name, text in fields.items())]
        task, asked, again = self._task(question, {key: lines for key, lines in parts.items() if lines}, images, tuple(fields)), 1, None
        if known := self._known(question):
            last, asked = known[-1], len(known)
            task = parse(ExecutionTask, self.harness.query(self.run_id, last["request_id"])["request"]["task"])
            again = {"predecessor": last["predecessor"], "reason": last["reason"]} if last["predecessor"] else None
        while True:
            request, answer = self._send(task, again)
            try:
                if answer:
                    return read({name: _plain(answer[name]) for name in task.returns.fields}, question)
            except ContractError:
                pass
            if asked > 1 or request["state"] not in ("received", "partial", "failed"):
                return None
            asked, again = asked + 1, {"predecessor": request["request_id"], "reason": "user_request" if answer else self._reason(request)}

    def _known(self, question: Question) -> list[dict]:
        """这个问题在这次运行里登记过的各笔，按先后。"""
        return next((place["requests"] for place in self.harness.query(self.run_id)["positions"] if place["position"] == f"{question.id}/a1"), [])

    @staticmethod
    def _reason(request: dict) -> str:
        if request["visibility"] == "mismatch":
            return "packaging_error"
        return "fill_gap" if request["state"] == "partial" else "user_request"

    def _task(self, question: Question, parts: dict, images: list, fields: tuple[str, ...]) -> ExecutionTask:
        return ExecutionTask(
            schema="execution-task/1", run_id=self.run_id, project=self.spec.project, operator=self.harness.operator,
            grant_id=self.grant, use="review", executor=self.harness.executor.name, task_id=question.id, version=digest(question),
            slot="a1", segments=segments(parts), visible=tuple(dict.fromkeys([*parts, *(image.source for image in images)])),
            must_carry=tuple(line for lines in parts.values() for line in lines), returns=ReturnContract(1, fields), images=tuple(images))

    def _send(self, task: ExecutionTask, again) -> tuple[dict, dict | None]:
        """问一次。上次没有被受理的，现在仍要问，就沿用原身份再发。"""
        done = self.harness.submit(task, again, self.leave, resend=True)
        if done["status"] != "OK":
            room = "，要先给计划里还没做完的任务留够次数" if self.leave.get("calls") else ""
            raise Refused(done["status"], f"看图判断没有发出{room}：{done['reason']}")
        # 不能证明看到了全部图和文字的回答不用。
        items = done["position"]["items"] if done["request"]["visibility"] == "confirmed" else []
        return done["request"], items[0]["item"] if items else None

    def _signed(self, question: Question) -> dict:
        return {"question_id": question.id, "by": question.answer_by, "stand_in": False, "model": self.harness.executor.name}

    # 每种问题：材料、随附的预览图、要返回的字段、怎样读成判断。

    def _viewing(self, question: Question):
        known = {item.ref: item for items in self.pictures.values() for item in items}
        pictures = [known[ref] for ref in question.materials if ref in known]
        seen = {f"seen_{key}": item for key, item in self.relations.items() if set(item.views) <= {p.view for p in pictures}}
        fields = {"goods": "画面里商品的款式、颜色和数得清的部件", **{name: item.observe for name, item in seen.items()}}
        if self.display:
            fields["frame"] = f"逐张写画面的环境和取景：{self.display.look}"

        def read(answer, q):
            return parse(Viewing, {
                "goods": answer["goods"], "seen": {name.removeprefix("seen_"): answer[name] for name in seen},
                **({"frame": answer["frame"]} if "frame" in answer else {}), **self._signed(q)})
        return {}, pictures, fields, read

    def _observation(self, question: Question):
        pictures = self.pictures[question.subject]
        fields = {"response": "full、partial、none 或 unknown"}
        for key, item in self.relations.items():
            fields[f"effect_{key}"] = (
                "只写一个标识：" + "、".join([*(effect.id for effect in item.effects), UNKNOWN, ABSENT]) + "。都不符合的写 new:加一句话说明")
        fields |= {
            f"flaw_{item.view}": f"{self.views[item.view]}图的问题，没有就写{NONE}" + (
                "。原来的问题已经改正的写进 basis，不写在这里" if item.flaw or item.issue else "")
            for item in pictures}
        fields["basis"] = "依据，写明在图里哪个位置看到"
        new = {**NEW, **(PROVED if pictures else {})}
        fields |= {f"new_{name}": f"{text}。没有新关系就写{NONE}" for name, text in new.items()}
        # 逐件核对放在最后。先核对再问图的问题，模型会接着去挑与任务无关的细节，好图也要重出。次序就是返回字段的次序。
        fields |= self._goods(pictures)
        if self.display:
            fields |= {f"display_{item.view}": NORM.format(view=self.views[item.view]) for item in pictures}

        def read(answer, q):
            checked, wrong = self._checked(answer, pictures)
            effects, temporary = {}, []
            for key, item in self.relations.items():
                name = answer[f"effect_{key}"]
                if name.startswith("new:") and name[4:].strip():
                    temporary.append(Effect("T-" + text_digest(name[4:].strip())[:8], name[4:].strip()))
                    name = temporary[-1].id
                elif name not in {UNKNOWN, ABSENT, *(effect.id for effect in item.effects)}:
                    raise ContractError(f"没有声明的作用 {name}")
                effects[key] = name
            flaws = []
            for item in pictures:
                other = answer[f"flaw_{item.view}"]
                if issues := [*wrong[item.view], *([other] if other != NONE else [])]:
                    flaws.append(Flaw(item.view, "；".join(text.rstrip("。；") for text in issues)))
            found = {name: answer[f"new_{name}"] for name in new if f"new_{name}" in answer}
            if NONE in found.values() and set(found.values()) != {NONE}:
                raise ContractError("新关系的各项须一起写明")
            found = {} if NONE in found.values() else {**found, **({"views": [self._view(name) for name in split(found["views"])]} if "views" in found else {})}
            shown = [self._shown(item.view, answer[f"display_{item.view}"]) for item in pictures if f"display_{item.view}" in answer]
            return parse(Observation, {
                **({"display": shown} if shown else {}), "response": answer["response"], "effects": effects, "temporary": temporary, "flaws": flaws,
                "basis": "。".join([answer["basis"].rstrip("。"), *checked]), "discovery": found or None, **self._signed(q)})
        return {**self._alone(question.subject), **self._seen(pictures)}, pictures, fields, read

    def _view(self, said: str) -> str:
        """回答里写的视图名对应哪个视图。少写或多写几个字、只对得上一个的也认，对不上的原样留着。"""
        exact = [view for view, label in self.views.items() if said in (view, label)]
        near = [view for view, label in self.views.items() if said.removesuffix("图") in label or label in said]
        return exact[0] if exact else near[0] if len(near) == 1 else said

    @staticmethod
    def _shown(view: str, said: str) -> dict:
        """一张图对照展示规范的结论。写了不符或看不清却没说是哪里的，回答不用。"""
        word = next((word for word in NORMED if said.startswith(word)), None)
        issue = said.removeprefix(word or "").strip(" ：:，,。；;")
        if not word or bool(issue) == (NORMED[word] == "met"):
            raise ContractError(f"没有写明 {view} 图符不符合展示规范，或没有说是哪里")
        return {"view": view, "result": NORMED[word], **({"text": issue} if issue else {})}

    def _goods(self, pictures) -> dict[str, str]:
        """每件商品先写露出来的部位各是什么样，再逐个视图写结论。"""
        return {
            name: text for n, image in enumerate(self.spec.images, 1) if pictures and image.role == "product" for name, text in (
                (f"goods_{n}", GOODS.format(n=n, source=image.source)),
                *((f"result_{n}_{item.view}", RESULT.format(view=self.views[item.view])) for item in pictures))}

    def _checked(self, answer: dict, pictures) -> tuple[list[str], dict[str, list[str]]]:
        """逐件核对的结论：写进依据的一句，和各视图里不符、待核的商品问题。判了不符或待核却没有写明问题的，回答不用。

        登记时还没有这几栏的，照旧不核。只写了结论和视图的旧写法，问题取它的逐项比对，两张图都算上。
        """
        lines, wrong = [], {item.view: [] for item in pictures}
        for n, image in enumerate(self.spec.images, 1):
            for item in pictures:
                said, spare = answer.get(f"result_{n}_{item.view}"), ""
                if said is None:
                    said, spare = answer.get(f"result_{n}"), answer.get(f"goods_{n}", "")
                if said is None:
                    continue
                result = next((known for known in (SAME, HIDDEN, WRONG, UNSURE) if said.startswith(known)), "")
                issue = said.removeprefix(result).strip(" ：:，,。；;")
                if issue in (NONE, *self.views):
                    issue = ""
                bad = result in (WRONG, UNSURE)
                if not result or (not (issue or spare) if bad else issue):
                    raise ContractError(f"没有写明 {image.source} 的核对结论和问题")
                if bad:
                    wrong[item.view].append(f"{image.source} {result}：{issue or spare}")
                lines.append(f"{image.source} {result}" if len(pictures) == 1 else f"{image.source} {self.views[item.view]}图{result}")
        return [f"商品逐件核对，只核露出来的部位：{'，'.join(lines)}"] if lines else [], wrong

    def _response(self, question: Question):
        """只重核响应。不带已认出的响应和依据，免得照抄。"""
        pictures = self.pictures[question.subject]
        fields = {"response": "full、partial、none 或 unknown", "basis": "依据，写明对照哪条要求、在原文或图里哪个位置看到"}

        def read(answer, q):
            return parse(Observation, {**answer, "effects": {}, **self._signed(q)})
        return {**self._alone(question.subject), **self._seen(pictures)}, pictures, fields, read

    def _appraisal(self, question: Question):
        name = question.subject
        fields = {"verdict": "qualified、rejected 或 pending", "basis": "依据", "develop": f"值得深化时还缺什么，没有就写{NONE}"}

        def read(answer, q):
            develop = None if answer["develop"] == NONE else answer["develop"]
            return parse(Appraisal, {"verdict": answer["verdict"], "basis": answer["basis"], "develop": develop, **self._signed(q)})
        return {**self._alone(name), **self._seen(self.pictures[name]), **self._found(name, True)}, self.pictures[name], fields, read

    def _interchange(self, question: Question):
        pair = question.materials[-2:]

        def read(answer, q):
            return parse(Interchange, {**answer, **self._signed(q)})
        return *self._several(pair), {"answer": "confirmed 可互换，rejected 不可互换，unknown 判断不了", "basis": "依据"}, read

    def _ranking(self, question: Question):
        names = question.materials[2:]
        fields = {"order": f"从最推荐到最不推荐的候选编号，用逗号隔开，并列的用等号连接。不推荐的不写，一个都不推荐就写{NONE}"}
        fields |= {f"reason_{n}": f"推荐或不推荐 {name} 的理由" for n, name in enumerate(names, 1)}

        def read(answer, q):
            order = tuple(
                tuple(name.strip() for name in tier.split("="))
                for tier in answer["order"].replace("，", ",").replace("；", ",").split(",") if tier.strip() not in ("", NONE))
            listed = [name for tier in order for name in tier]
            if len(set(listed)) != len(listed) or not set(listed) <= set(names):
                raise ContractError("次序里有重复或不在范围内的候选")
            reasons = {name: answer[f"reason_{n}"] for n, name in enumerate(names, 1)}
            return parse(Ranking, {"order": order, "reasons": reasons, **self._signed(q)})
        return *self._several(names), fields, read

    def _habit(self, question: Question):
        """只给委托、方案和每份一张图。没有任务、作用和矩阵，免得照着分工去归纳。"""
        names = question.subject.split("、")
        fields = {f"work_{n}": f"{name} 最后靠什么起作用，一句话。与别的几份是同一种的，写同一句" for n, name in enumerate(names, 1)}
        fields["shared"] = f"共同采用、委托却没有提出的做法或前提，一条一句，用分号隔开，没有就写{NONE}"

        def read(answer, q):
            shared = [] if answer["shared"] == NONE else [line.strip() for line in answer["shared"].replace(";", "；").split("；") if line.strip()]
            return parse(Habit, {"works": {name: answer[f"work_{n}"] for n, name in enumerate(names, 1)}, "shared": shared, **self._signed(q)})
        return {key: lines for name in names for key, lines in self._scheme(name).items()}, self._pictured(names), fields, read

    def _origin(self, question: Question):
        """主责核一处共同点的来源。给出现它的几份方案，和这次用到的专业原文。"""
        names = [name for name in self.candidates if name in question.text]
        fields = {
            "source": "commission、fact、professional、template、model 或 unknown", "needed": "yes、no 或 unknown", "limits": "yes、no 或 unknown",
            "basis": "依据，写明在委托、事实、专业原文或哪份方案里看到"}

        def read(answer, q):
            return parse(Origin, {**answer, **self._signed(q)})
        return {
            **{key: lines for name in names for key, lines in self._scheme(name).items()},
            "material": [f"专业原文：{text}" for text in self.quotes]}, self._pictured(names), fields, read

    def _echo(self, question: Question):
        """逐处新关系核别的几份有没有也做到。各份的方案、认出的作用和图都给。"""
        names = question.subject.split("、")
        owners = [name for name in names if (new := self.features[name].discovery) and not new.lack]
        fields = {}
        for n, name in enumerate(owners, 1):
            fields[f"also_{n}"] = f"{name} 的这一处，别的哪几份也做到了。写编号，用顿号隔开，没有就写{NONE}"
            fields[f"unsure_{n}"] = f"{name} 的这一处，别的哪几份有没有做到说不清。写编号，用顿号隔开，没有就写{NONE}"
        fields["basis"] = "依据，逐处写明在哪份方案、哪张图里看到或没有看到"

        def read(answer, q):
            said = {kind: {name: split(answer[f"{kind}_{n}"]) for n, name in enumerate(owners, 1) if answer[f"{kind}_{n}"] != NONE} for kind in ("also", "unsure")}
            if wrong := {other for told in said.values() for others in told.values() for other in others} - set(names):
                raise ContractError(f"写了这一批之外的编号 {'、'.join(sorted(wrong))}")
            return parse(Echo, {**said, "basis": answer["basis"], **self._signed(q)})
        return *self._several(names), fields, read

    def _clash(self, question: Question):
        """只看方案和成立条件，不带预览图。"""
        names = question.subject.split("、")
        fields = {
            "pairs": f"不能同时采用的，每对写成 编号 & 编号=原因，几对之间用分号隔开，没有就写{NONE}",
            "unsure": f"说不清能不能同时采用的，每对写成 编号 & 编号，用分号隔开，没有就写{NONE}"}

        one = "|".join(map(re.escape, names))

        def pairs(text: str) -> dict[str, str]:
            """按编号认出每一对，到下一对为止都是它的原因。不按标点切，原因里也会用分号。"""
            found = list(re.finditer(rf"({one})\s*&\s*({one})", text))
            if not found and text != NONE:
                raise ContractError("没有写明是哪几对")
            ends = [*(item.start() for item in found[1:]), len(text)]
            return {"、".join(sorted(item.groups())): text[item.end():end].strip(" =＝：:；;，,\n") for item, end in zip(found, ends)}

        def read(answer, q):
            clashing = pairs(answer["pairs"])
            if not all(clashing.values()):
                raise ContractError("不能同时采用的要写原因")
            return parse(Clash, {"pairs": clashing, "unsure": list(pairs(answer["unsure"])), **self._signed(q)})
        return {key: lines for name in names for key, lines in self._scheme(name).items()}, [], fields, read

    # 材料

    def _scheme(self, name: str) -> dict[str, list[str]]:
        return {f"candidate:{name}": [f"候选 {name}", *scheme(self.candidates[name])]}

    def _alone(self, name: str) -> dict[str, list[str]]:
        """单看这一版：方案全文，加上判断之前要先知道的事。"""
        return {**self._scheme(name), **({f"check:{name}": [f"先核一处：{self.checks[name]}"]} if name in self.checks else {})}

    def _seen(self, pictures) -> dict[str, list[str]]:
        """独立观察者对这几张图写下的事实。"""
        wanted = {f"{item.view}:{item.ref[:12]}" for item in pictures}
        asked = self.harness.recorded(self.run_id, "question")
        for key, item in self.harness.recorded(self.run_id, "viewing").items():
            if wanted and set(asked[key]["subject"].split("、")) == wanted:
                return {"viewing": [
                    f"独立观察·商品：{item['goods']}", *(f"独立观察·{k}：{text}" for k, text in item["seen"].items()),
                    *([f"独立观察·环境和取景：{item['frame']}"] if item.get("frame") else [])]}
        return {}

    def _found(self, name: str, alone: bool = False) -> dict[str, list[str]]:
        """这一版认出的响应、作用和新关系。alone 表示只看这一版，看的就是当初那组图，才连同观察的依据一起给。"""
        feature = self.features[name]
        lines = [f"已认出·对任务的响应：{feature.response}"]
        lines += [f"已认出·{key}：{trait.text or trait.effect}" for key, trait in feature.traits.items()]
        if feature.discovery:
            lack = f"（还没有图证：{feature.discovery.lack}）" if feature.discovery.lack else ""
            lines.append(f"已认出·已列关系之外：{feature.discovery.relation}，{feature.discovery.effect}{lack}")
        return {f"found:{name}": [*lines, *([f"已认出·依据：{feature.basis}"] if alone else [])]}

    def _left(self, pictures) -> str:
        """附了图的几份里，没有附上的是哪几张。"""
        given = {(item.candidate, item.view) for item in pictures}
        return "、".join(f"{name} 的{self.views[item.view]}图" for name in dict.fromkeys(item.candidate for item in pictures)
                        for item in self.pictures[name] if (name, item.view) not in given)

    def _pictured(self, names) -> list:
        """这几份的全部图。装不下时每份只给一张，并写明没有附上的不能当作没有。"""
        every = [item for name in names for item in self.pictures[name]]
        limits = self.harness.executor.capabilities.images
        if not limits or len(every) + len(self.spec.images) <= limits.inputs:
            return every
        return [self.pictures[name][0] for name in names if self.pictures[name]]

    def _several(self, names) -> tuple[dict, list]:
        parts = {}
        for name in names:
            parts |= {**self._scheme(name), **self._found(name)}
        return parts, [item for name in names for item in self.pictures[name]]


def split(text: str) -> list[str]:
    """一栏里写了几个编号或名字，按常见的分隔符分开，去掉重复。"""
    return list(dict.fromkeys(part.strip() for part in re.split("[、，,；;]", text) if part.strip()))


def _plain(value) -> str:
    """执行端可能把一段话分成几条返回。没有内容写成“无。”的，与约定的写法一样读。"""
    text = parse(str, "；".join(value) if isinstance(value, list) else value, "回答").strip()
    return NONE if text.rstrip("。") == NONE else text
