"""C05 认出候选的实际作用，C06 逐项关系比较。都只依据主责看过原件后的归类，不看计划标签，不比文字相似度。"""

from __future__ import annotations

from itertools import combinations

from cie.matrix import CanonicalMatrix, frozen
from cie.questions import Answers, answered, question
from contracts.codec import ContractError, digest, parse
from contracts.review import (
    ABSENT, UNKNOWN, Appraisal, CandidateVersion, CompareResult, Feature, Observation, ObserveResult,
    RelationAssessment, Trait, Verdict,
)
from contracts.search import SearchSpec, TaskSpec


@answered(ObserveResult)
def observe(spec, matrix, tasks, candidates, observations=(), appraisals=()) -> ObserveResult:
    """返回每个候选的实际特征和合格判断。还缺的判断列在 needs，已有的照常返回。

    先问看到了什么，再问是否合格。合格判断以看到的响应、全部作用和证据级别为前提，三者有更正就重新问。
    """
    spec = parse(SearchSpec, spec)
    rules = frozen(matrix, spec.matrix_ref)
    tasks = {task.id: task for task in parse(tuple[TaskSpec, ...], tasks, "任务")}
    seen = Answers(spec, parse(tuple[Observation, ...], observations, "观察"))
    judged = Answers(spec, parse(tuple[Appraisal, ...], appraisals, "评价"))
    features, verdicts, temporary = [], [], {}
    pool = {item.id: item for item in parse(tuple[CandidateVersion, ...], candidates, "候选")}
    for _, item in sorted(pool.items()):
        task = tasks.get(item.task_id)
        if not task or digest(task) != item.task_ref:
            raise ContractError(f"候选 {item.id} 引用的任务或版本不在本次计划中")
        answer = seen.get(_observation(spec, rules, task, item))
        if not answer:
            continue
        feature = _feature(rules, item, answer, temporary)
        features.append(feature)
        if answer := judged.get(question("appraisal", item.id, (
            f"按已认出的响应和实际作用，候选 {item.id} 对这份委托是否合格？qualified 合格，rejected 不合格，"
            "pending 关键依据不足。值得深化的在 develop 写明还缺什么"), spec, item.id, premise(feature))):
            verdicts.append(Verdict(
                item.id, answer.verdict, answer.by, answer.stand_in, answer.basis, premise(feature), answer.develop))
    needs = (*seen.needs, *judged.needs)
    return ObserveResult(
        "NEEDS" if needs else "OK", tuple(features), tuple(verdicts), needs, used=(*seen.used, *judged.used))


def premise(feature: Feature) -> str:
    """合格判断的依据：响应、全部实际作用和证据级别。"""
    return digest([feature.response, feature.traits])


def fits(verdict: Verdict, feature: Feature | None) -> bool:
    """合格判断所依据的就是当前特征，才可以采用。"""
    return feature is not None and verdict.premise == premise(feature)


def _observation(spec, rules: CanonicalMatrix, task: TaskSpec, item: CandidateVersion):
    relations = rules.key_relations
    choices = "；".join(
        f"{key}（{relation.observe}）：" + "、".join(f"{effect.id}={effect.text}" for effect in relation.effects)
        for key, relation in relations.items()
    )
    text = (
        f"看候选 {item.id} 的原文。它对任务“{task.text}”的响应是 full、partial、none 还是 unknown？"
        f"在每项关系上起到哪一类作用？{choices}。看不清写 {UNKNOWN}，不涉及写 {ABSENT}，"
        "都不符合的在 temporary 立临时类"
    )
    basis = [[key, r.observe, r.effects, r.confirmed_by] for key, r in sorted(relations.items())]
    return question("observation", item.id, text, spec, item.id, basis)


def _feature(rules: CanonicalMatrix, item: CandidateVersion, answer: Observation, temporary: dict) -> Feature:
    where, relations = f"对候选 {item.id} 的观察", rules.key_relations
    if set(answer.effects) != set(relations):
        wrong = sorted(set(answer.effects) ^ set(relations))
        raise ContractError(f"{where}应恰好覆盖全部关键关系，看不清写 {UNKNOWN}。多出或漏掉：{'、'.join(wrong)}")
    own = {effect.id: effect.text for effect in answer.temporary}
    traits = {}
    for key, relation in sorted(relations.items()):
        effect, declared = answer.effects[key], {known.id: known.text for known in relation.effects}
        text = declared.get(effect)
        if effect not in (UNKNOWN, ABSENT) and text is None:
            text = own.get(effect)
            if text is None:
                raise ContractError(f"{where}写了 {key} 没有声明的作用 {effect}，新作用须先在 temporary 说明")
            if temporary.setdefault((key, effect), text) != text:
                raise ContractError(f"临时作用 {effect} 在 {key} 上有两种说明，无法判断是否同一类")
        traits[key] = Trait(effect, "confirmed" if relation.confirmed_by == "text" else "claimed", text)
    return Feature(item.id, item.task_id, answer.response, traits, answer.by, answer.stand_in, answer.basis)


@answered(CompareResult)
def compare(features) -> CompareResult:
    """逐对、逐项关系给出同、异或未知。"""
    features = sorted(parse(tuple[Feature, ...], features, "特征"), key=lambda item: item.candidate)
    if len({frozenset(item.traits) for item in features}) > 1:
        raise ContractError("各候选观察的关键关系不一致，不能比较")
    return CompareResult("OK", tuple(
        assess(a, b, relation) for a, b in combinations(features, 2) for relation in sorted(a.traits)
    ))


def assess(a: Feature, b: Feature, relation: str) -> RelationAssessment:
    one, two = a.traits[relation], b.traits[relation]
    unclear = [item.candidate for item in (a, b) if item.traits[relation].effect == UNKNOWN]
    if unclear:
        result, reason = "unknown", f"{'、'.join(unclear)} 看不清"
    elif one.effect == two.effect == ABSENT:
        result, reason = "not_applicable", "双方都不涉及"
    elif one.effect == two.effect:
        result, reason = "same", f"都是“{one.text}”"
    elif ABSENT in (one.effect, two.effect):
        result, reason = "different", f"只有 {(b if one.effect == ABSENT else a).candidate} 涉及这项关系"
    else:
        result, reason = "different", f"“{one.text}”与“{two.text}”"
    return RelationAssessment((a.candidate, b.candidate), relation, result, weakest(one.level, two.level), reason)


def weakest(*levels: str) -> str:
    """几个候选一起下结论时的证据级别：都确证才算确证。"""
    return "claimed" if "claimed" in levels else "confirmed"


def alike(a: Feature, b: Feature) -> bool:
    """同向成员：至少一项适用，且适用的关键关系全部确证相同。文字主张和未知都不算。"""
    found = [item for item in (assess(a, b, relation) for relation in a.traits) if item.result != "not_applicable"]
    return bool(found) and all(item.result == "same" and item.level == "confirmed" for item in found)
