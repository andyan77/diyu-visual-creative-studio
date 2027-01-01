"""C05 认出候选的实际作用，C06 逐项关系比较。都只依据主责看过原件后的归类，不看计划标签，不比文字相似度。

需要看图的方案分三步：独立观察者只看图写下事实，主责对照商品原图和方案认作用、核画错，最后判合格。
缺必要的图或图有问题时停在相应的一步，列入 gaps。不凭文字判合格，也不凭文字淘汰。
"""

from __future__ import annotations

import re
from dataclasses import replace
from itertools import combinations

from cie.matrix import CanonicalMatrix, frozen
from cie.novel import NEW
from cie.questions import Answers, answered, question
from contracts.codec import ContractError, digest, parse
from contracts.review import (
    ABSENT, OBSERVER, UNKNOWN, Appraisal, CandidateVersion, CompareResult, Discovery, Doubt, Evidence, Feature, Found, Gap, Observation,
    ObserveResult, Preview, RelationAssessment, Trait, Verdict, Viewing,
)
from contracts.search import OPEN, UNSPECIFIED, Lock, Question, SearchSpec, TaskSpec


@answered(ObserveResult)
def observe(spec, matrix, tasks, candidates, observations=(), appraisals=(), viewings=(), previews=(), locks=(), brought=None) -> ObserveResult:
    """返回每个候选的实际特征和合格判断。还缺的判断列在 needs，还缺的图列在 gaps，已有的照常返回。

    先问看到了什么，再问是否合格。合格判断以看到的响应、全部作用、证据级别和所依据的图为前提，有更正就重新问。
    响应对照这一版方案实际派发的任务要求判断。以前没有给出要求时作的观察，只重核响应，重核之前不问是否合格。
    还没有看的图，以 previews 写明的 flaw 为准，已知的问题不会因为同案别的图换了就不见。
    locks 是用户锁定的局部决定。从锁定的那一版改出或接续出的新版，看清它的视图也成为必要视图，图里看不见锁定的作用或作用变了，就算这张图有问题。
    其中待复核的既不当成有效，也不当成没有：要守住它的方案列在 doubts，不问是否合格，等用户重新锁定或解除。别的方案不受影响。
    作者标明的成立条件放错了栏的，也列在 doubts，见 _strayed。
    brought 是接续带来的方案 → 它改自哪几项锁定的那一版（锁定编号），那一版没有一起带来也照样守。
    """
    spec = parse(SearchSpec, spec)
    rules = frozen(matrix, spec.matrix_ref)
    tasks = {task.id: task for task in parse(tuple[TaskSpec, ...], tasks, "任务")}
    looked = Answers(OBSERVER, parse(tuple[Viewing, ...], viewings, "独立观察"))
    seen = Answers(spec.lead, parse(tuple[Observation, ...], observations, "观察"))
    judged = Answers(spec.lead, parse(tuple[Appraisal, ...], appraisals, "评价"))
    features, verdicts, gaps, doubts, temporary, held = [], [], [], [], {}, {}
    given = {(item.candidate, item.view): item for item in parse(tuple[Preview, ...], previews, "预览图")}
    pool = {item.id: item for item in parse(tuple[CandidateVersion, ...], candidates, "候选")}
    locks = parse(tuple[Lock, ...], locks, "锁定")
    for _, item in sorted(pool.items()):
        task = tasks.get(item.task_id)
        if not task or digest(task) != item.task_ref:
            raise ContractError(f"候选 {item.id} 引用的任务或版本不在本次计划中")
        bound = [lock for lock in locks if _under(lock, item, task, pool, brought or {})]
        if bound:
            held[item.id] = tuple(lock.id for lock in bound)
        kept, doubtful = [lock for lock in bound if not lock.recheck], next((lock for lock in bound if lock.recheck), None)
        if doubtful:
            doubts.append(Doubt(item.id, f"要守住的锁定“{doubtful.text}”待复核：{doubtful.recheck}。请重新锁定或解除"))
        elif strayed := _strayed(item, pool):
            doubts.append(Doubt(item.id, strayed))
        # 锁定要看的视图按现在锁定着的算，待复核的也算在要花的里面。派发时带着、后来解除的不再要求。
        needed = tuple(view for view in rules.views if view in {
            *rules.own(task), *rules.views_of([rules.names[lock.relation] for lock in bound if lock.relation in rules.names])})
        mine = {view: picture for (name, view), picture in given.items() if name == item.id}
        # 只取关键关系用得到的视图，多补一张无关的细节图不会引起重问。
        pictures = tuple(mine[view] for view in rules.looked if view in mine and not mine[view].lost)
        feature = viewing = answer = None
        settled = True
        ready = all(view in mine and not mine[view].lost for view in needed)
        if ready:
            viewing = looked.get(_viewing(spec, rules, pictures)) if pictures else None
            if viewing or not pictures:
                answer, settled = _observed(seen, item, *_observation(spec, rules, task, item, pictures, viewing))
            feature = _feature(rules, item, task, answer, temporary, pictures, viewing) if answer else None
            for lock in kept if feature else ():
                feature = _kept(rules, feature, lock)
        waiting = _waiting(item, needed, mine, feature, ready)
        gaps += waiting
        if not feature:
            continue
        features.append(feature)
        if waiting or not settled or any(doubt.candidate == item.id for doubt in doubts):
            continue
        if answer := judged.get(question("appraisal", item.id, (
            f"按已认出的响应和实际作用，候选 {item.id} 对这份委托是否合格？qualified 合格，rejected 不合格，"
            "pending 关键依据不足。看整份合起来成不成立，不看写满了多少：各处分别都做到、合起来却互相争抢或自相矛盾的，不算合格。"
            "有意省去、写明不要的，不因为少就扣。真正要靠却没有写或没有做到的条件，指出是哪一条。少见还是常见，都不当成合格或不合格的理由。"
            "依据里分开写：哪些是方案自己做到的，哪些是人物、姿态、光线或风格说法衬出来的，后一种不算方案的功劳。"
            "值得深化的在 develop 写明还缺什么"), spec, item.id, premise(feature))):
            verdicts.append(Verdict(
                item.id, answer.verdict, answer.by, answer.stand_in, answer.basis, premise(feature), answer.develop, answer.model))
    needs = (*looked.needs, *seen.needs, *judged.needs)
    return ObserveResult(
        "NEEDS" if needs else "OK", tuple(features), tuple(verdicts), needs,
        used=(*looked.used, *seen.used, *judged.used), gaps=tuple(gaps), doubts=tuple(doubts),
        locks=locks, held=held)


def _under(lock: Lock, item: CandidateVersion, task: TaskSpec, pool: dict[str, CandidateVersion], brought) -> bool:
    """这一版是不是要守住这项锁定：带着它派发的，或从锁定的那一版改出来的。锁定的那一版自己和无关的方案不受影响。

    从同一版改出来的，那一版后来改锁成别的作用，也跟着守新的。
    """
    source = lock.id.rpartition(":")[0] + ":"
    while item and item.id != lock.candidate:
        if lock.id in task.constraints or item.parent == lock.candidate or any(
                key.startswith(source) for key in brought.get(item.id, ())):
            return True
        item = pool.get(item.parent)
    return False


# 作者在别的栏里另起一行、自己标明是条件的那种写法。
MARKED = re.compile(r"\s*(?:成立)?条件\s*[:：]\s*(.+?)\s*")


def _strayed(item: CandidateVersion, pool: dict[str, CandidateVersion]) -> str | None:
    """作者自己标明的成立条件写进了别的栏，条件栏里却没有。看着没有少字，CEA、锁定和接续却都丢了它。

    只认写明了“成立条件：”的，不猜别的句子。不替作者搬，由主责改一版，已经改过的不再提。
    """
    lines = [found[1] for text in (item.proposal, *item.key_relations) for line in text.splitlines() if (found := MARKED.fullmatch(line))]
    if not (lost := [line for line in lines if line not in item.conditions]) or any(other.parent == item.id for other in pool.values()):
        return None
    return f"成立条件{'、'.join(f'“{line}”' for line in lost)}写在了别的栏，条件栏里没有。CEA、锁定和接续只认条件栏。请主责用 revise 改一版，把它放回 conditions"


def _kept(rules: CanonicalMatrix, feature: Feature, lock: Lock) -> Feature:
    """锁定的作用在图里还看得见就照旧，否则记在这项关系要用的图上。已经另有问题的图不重复记，等重出后一起复验。"""
    relation = rules.names.get(lock.relation, lock.relation)
    trait, views = feature.traits.get(relation), rules.views_of([relation])
    if not trait or (trait.effect, trait.text, trait.level) == (lock.effect, lock.text, "confirmed") or any(
            found.flaw for found in feature.evidence if found.view in views):
        return feature
    label = rules.relations[relation].label or rules.relations[relation].observe
    now = f"变成了“{trait.text}”" if trait.text else "看不清"
    flaw = f"已锁定的“{label}”在这张图里{now}，应为“{lock.text}”"
    return replace(
        feature, evidence=tuple(replace(found, flaw=flaw) if found.view in views else found for found in feature.evidence),
        traits={key: replace(item, level="claimed") if set(rules.relations[key].views) & set(views) else item for key, item in feature.traits.items()})


def _waiting(item: CandidateVersion, needed, mine: dict[str, Preview], feature: Feature | None, ready: bool) -> list[Gap]:
    """这一版还不能用的必要视图。看过的以看到的为准，没有看的以已知的问题为准。"""
    flaws = {found.view: found.flaw for found in feature.evidence} if feature else {view: p.flaw for view, p in mine.items()}
    found = []
    for view in needed:
        lost = view in mine and mine[view].lost
        if view not in mine or lost or flaws.get(view):
            found.append(Gap(item.id, view, flaws.get(view), lost=lost, unseen=ready and not feature))
    return found


def grounds(feature: Feature):
    """判断所依据的全部实际作用及证据级别。看过图的，连同每张图、其中的问题和所对照的独立观察。提出新关系的也算在内。"""
    found = [feature.traits, feature.evidence, feature.viewing] if feature.evidence else feature.traits
    return [found, feature.discovery] if feature.discovery else found


def premise(feature: Feature) -> str:
    """合格判断的依据：对任务的响应，加上 grounds。"""
    return digest([feature.response, grounds(feature)])


# 怎样算图有问题。标准变了，按旧标准作的观察不再沿用。
FLAWS = (
    "商品画错，或图没有照方案把该看的关系、该露出的部位画清楚的，在 flaws 写明是哪个视图、什么问题。"
    "方案有意盖住或不入画的部分不算问题"
)
# 只把上面的标准说清楚，不另立标准，所以不进问题的编号，以前的回答照用。
MINOR = (
    "。商品、展示规范、方案的关键关系和成立条件，才是该看的。做法里写到、图里样子略有出入，照图里这样方案照样成立的小处，写进依据，不写成问题"
)


def fits(verdict: Verdict, feature: Feature | None) -> bool:
    """合格判断所依据的就是当前特征，才可以采用。"""
    return feature is not None and verdict.premise == premise(feature)


def _viewing(spec, rules: CanonicalMatrix, pictures: tuple[Preview, ...]):
    """问题里只有图和要看的地方，不提是哪个候选、哪项任务，也不列作用类。"""
    views = "、".join(f"第 {n} 张是{rules.views[item.view].label or item.view}" for n, item in enumerate(pictures, 1))
    spots = {key: r.observe for key, r in sorted(rules.key_relations.items()) if set(r.views) <= {item.view for item in pictures}}
    text = (
        f"只看这 {len(pictures)} 张图（{views}），写下画面里实际看到的，不推测用意，看不清就写看不清。goods 写商品的款式、颜色和数得清的部件。"
        "seen 逐项写：" + "；".join(f"{key}（{spot}）" for key, spot in spots.items())
        + (f"。frame 逐张写画面的环境和取景：{rules.display.look}" if rules.display else ""))
    return question(
        "viewing", "、".join(f"{item.view}:{item.ref[:12]}" for item in pictures), text, spec,
        *(item.ref for item in pictures), spots, *([rules.display] if rules.display else []), by=OBSERVER)


def _observed(seen: Answers, item: CandidateVersion, asked: Question, before: Question, again: Question) -> tuple[Observation | None, bool]:
    """返回对候选的观察，和其中的响应有没有依据。

    只有以前没给任务要求时的回答（before）的，作用、图的问题和新关系照用，它们不靠任务要求认出。
    响应只认重核（again）的，没有重核就是未知。
    """
    old = None if asked.id in seen.known else seen.get(before) if before.id in seen.known else None
    if not old:
        return seen.get(asked), True
    new = seen.get(again)
    if not new:
        return replace(old, response=UNKNOWN), False
    if new.effects or new.temporary or new.flaws or new.discovery:
        raise ContractError(f"对候选 {item.id} 这次只重核响应，作用、图的问题和新关系请在原来的观察 {before.id} 里更正")
    return replace(
        old, response=new.response, basis=f"{old.basis.rstrip('。')}。重核响应：{new.basis}",
        stand_in=old.stand_in or new.stand_in, model=old.model or new.model), True


def _observation(
    spec, rules: CanonicalMatrix, task: TaskSpec, item: CandidateVersion, pictures, viewing: Viewing | None
) -> tuple[Question, Question, Question]:
    """依次是现在要问的观察，以前没有给出任务要求时的同一个问题，和只重核响应的问题。

    任务要求既写进正文，也算进材料，所以没有给出要求的旧回答不会被当成现在的。
    """
    demand = (*rules.brief(task), *(f"必须保持：{fixed.text}" for fixed in spec.bound(task.constraints).fixed))
    response = (
        "交给创作方的任务要求原样如下，没有写出的操作和参数就是没有指定，不要自行补上：\n" + "\n".join(demand)
        + "\n对照这些要求，它的响应是 full、partial、none 还是 unknown？依据不足、判断不了就写 unknown。"
        + ("要对照“原来是”的样子看成果本身有没有变成指定的样子：看得出变了才算 full，只变了一部分算 partial，"
           "方案自称做到、内容和原来一样算 none。" if task.start else ""))
    relations = rules.key_relations
    choices = "；".join(
        f"{key}（{relation.observe}）：" + "、".join(f"{effect.id}={effect.text}" for effect in relation.effects)
        for key, relation in relations.items()
    )
    text = (
        f"看候选 {item.id} 的原文。{response}"
        f"在每项关系上起到哪一类作用？只按原件认，不按任务要求推断。{choices}。看不清写 {UNKNOWN}，不涉及写 {ABSENT}，"
        "都不符合的在 temporary 立临时类"
    )
    # 哪一种任务都可能带出新关系，不只问开放发现。编号不含提问文字，以前没有这样问过的回答照用，漏报的由 echo 一起核。
    text += (
        "。若它还靠已列关系之外的新关系起作用，在 discovery 写明，连同要在哪几个视图里才看得清、看清了没有。"
        "已列关系上的新作用写在 temporary，不算新关系，只是换了名字的也不算。没有就不写，没有不是缺点")
    only = f"只重核候选 {item.id} 的响应，已认出的作用照旧，不用再答。{response}"
    known = [item.id, [[key, r.observe, r.effects, r.confirmed_by] for key, r in sorted(relations.items())]]
    if pictures:
        names = "、".join(f"{picture.view}={rules.views[picture.view].label or picture.view}" for picture in pictures)
        look = f"以图为准，对照独立观察、商品原图和商品事实逐张核对（{names}）。"
        issues = ((picture.view, picture.flaw or picture.issue) for picture in pictures)
        again = "".join(f"。{view} 先复验原来的问题“{issue}”是否已改正" for view, issue in issues if issue)
        text, only = f"{text}。{look}{FLAWS}{MINOR}{again}", only + look
        known += [[[picture.view, picture.ref, picture.issue] for picture in pictures], digest(viewing), FLAWS]
        if rules.display:
            text += (
                "。再逐张对照展示规范，在 display 按视图写 met 符合、broken 不符或 unclear 看不清，后两种写明是哪里：\n" + "\n".join(rules.display.text)
                + f"\n每份方案必有的是 {rules.display.full}（{rules.views[rules.display.full].label or rules.display.full}）这一张，规范对取景的要求它必须做到。其余各张是补充，只拍局部不算不符。")
            known.append(rules.display)
    before = question("observation", item.id, text, spec, *known)
    return (
        question("observation", item.id, text, spec, *known, demand), before,
        question("response", item.id, only, spec, before.id, demand))


def _feature(rules: CanonicalMatrix, item: CandidateVersion, task: TaskSpec, answer: Observation, temporary: dict, pictures, viewing) -> Feature:
    where, relations = f"对候选 {item.id} 的观察", rules.key_relations
    flaws = {flaw.view: flaw.text for flaw in answer.flaws}
    if len(flaws) != len(answer.flaws) or not set(flaws) <= {picture.view for picture in pictures}:
        raise ContractError(f"{where}在 flaws 里重复写了视图，或写了没有图的视图")
    if rules.display and pictures:
        flaws = _displayed(where, answer, viewing, pictures, flaws)
    evidence = tuple(Evidence(picture.view, picture.ref, flaws.get(picture.view)) for picture in pictures)
    sound = {found.view for found in evidence if not found.flaw}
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
        proven = relation.confirmed_by == "text" or (relation.views and set(relation.views) <= sound)
        traits[key] = Trait(effect, "confirmed" if proven else "claimed", text)
    return Feature(
        item.id, item.task_id, answer.response, traits, answer.by, answer.stand_in, answer.basis, evidence,
        digest(viewing) if viewing else None, answer.model, _found(rules, item.id, task, answer.discovery, evidence))


def _displayed(where: str, answer: Observation, viewing: Viewing, pictures, flaws: dict[str, str]) -> dict[str, str]:
    """不符合展示规范的、看不清符不符合的，都算这张图有问题，不能用。"""
    if not viewing.frame:
        raise ContractError(f"独立观察 {viewing.question_id} 没有在 frame 写明画面的环境和取景")
    shown = {item.view: item for item in answer.display}
    if len(shown) != len(answer.display) or set(shown) != {picture.view for picture in pictures}:
        raise ContractError(f"{where}在 display 里没有恰好逐张写明符不符合展示规范")
    told = {"broken": "不符合展示规范", "unclear": "看不清是否符合展示规范"}
    for view, item in shown.items():
        if item.result == "met":
            continue
        if not item.text:
            raise ContractError(f"{where}判 {view} {told[item.result]}，却没有写明是哪里")
        flaws = {**flaws, view: "；".join([*([flaws[view]] if view in flaws else []), f"{told[item.result]}：{item.text}"])}
    return flaws


def _found(rules: CanonicalMatrix, name: str, task: TaskSpec, new: Discovery | None, evidence) -> Found | None:
    """新关系的临时编号、来源和证据级别。矩阵全凭文字确证的看原文即可，否则要看得清它的那几个视图都有合格的图，而且看清了确实做到。"""
    if not new:
        return None
    source = "natural" if task.direction != OPEN else "free" if task.operator == UNSPECIFIED else "reserved"
    textual = all(relation.confirmed_by == "text" for relation in rules.key_relations.values())
    lack = None if textual and not new.views or not rules.views else _unproven(rules, name, new, evidence)
    return Found(
        NEW + digest([new.relation, new.subject, new.effect, new.where])[:8], new.relation, new.subject, new.effect, new.where, source,
        "confirmed" if (textual or evidence) and not lack else "claimed", lack)


def _unproven(rules: CanonicalMatrix, name: str, new: Discovery, evidence) -> str | None:
    """图为什么还证明不了这处新关系。别的视图再合格也不能代替。"""
    if not evidence:
        return "只有文字主张，还没有图"
    if not new.views or not new.seen:
        return "没有写明要在哪个视图里看、看清了没有"
    flaws = {item.view: item.flaw for item in evidence}
    if absent := [view for view in new.views if view not in rules.looked]:
        return f"要看{'、'.join(absent)}才看得清，这次选稿没有这个视图"
    label = {view: rules.views[view].label or view for view in new.views}
    if missing := [view for view in new.views if view not in flaws]:
        return (f"要看{'、'.join(label[view] for view in missing)}图才看得清，这一版没有出。要核清它，用 resume "
                + " ".join(f"--picture {name}/{view}" for view in missing) + " 另出，不会自动补")
    if flawed := [view for view in new.views if flaws[view]]:
        return f"要看{'、'.join(label[view] for view in flawed)}图，这张图有问题"
    return {"no": "在图里看清了，没有做到", "unclear": "在图里看不清"}.get(new.seen)


@answered(CompareResult)
def compare(features) -> CompareResult:
    """逐对、逐项关系给出同、异或未知。"""
    features = sorted(parse(tuple[Feature, ...], features, "特征"), key=lambda item: item.candidate)
    if len({frozenset(item.traits) for item in features}) > 1:
        raise ContractError("各候选观察的关键关系不一致，不能比较")
    return CompareResult("OK", tuple(
        assess(a, b, relation) for a, b in combinations(features, 2) for relation in sorted(a.traits)
    ))


def unlike(features, minor=()) -> dict[str, set[str]]:
    """每一份与哪几份至少在一项关系上确证不同，与逐对的 compare 说法一致。minor 是委托写明不同也不算数的几项关系。先按作用归类再对，几千份也不逐对展开各项关系。"""
    kinds: dict[str, dict[str, set[str]]] = {}
    for item in features:
        for relation, trait in item.traits.items():
            if relation not in minor and trait.effect != UNKNOWN and trait.level == "confirmed":
                kinds.setdefault(relation, {}).setdefault(trait.effect, set()).add(item.candidate)
    found = {item.candidate: set() for item in features}
    for effects in kinds.values():
        every = set().union(*effects.values())
        for mine in effects.values():
            others = every - mine
            for name in mine:
                found[name] |= others
    return found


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


def alike(a: Feature, b: Feature, new: str | None = None, minor=()) -> bool:
    """同向成员：至少一项适用，且适用的关键关系全部确证相同。minor 里的几项不看，委托写明只在这些上不同不算不同。文字主张和未知都不算。new 是双方在已列关系之外的比较，有一处只有一方做到或说不清的不算同向。"""
    if new not in (None, "same"):
        return False
    found = [item for item in (assess(a, b, relation) for relation in a.traits if relation not in minor) if item.result != "not_applicable"]
    return bool(found or new) and all(item.result == "same" and item.level == "confirmed" for item in found)
