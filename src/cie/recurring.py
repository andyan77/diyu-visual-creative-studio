"""横着看一批成果：哪里反复出现，哪几份不能同时采用。

反复分四种：单项反复、搭配反复、机制集中，和委托没有提出却共同采用的前提。都从做出来的成果算，不从计划和标签算。只给线索，不改派、不写回矩阵，也不凭次数断定是固着：
每一处都先问主责它从哪来、是不是必要、有没有挡住用户要的选择。说不清的只留记录。
"""

from __future__ import annotations

from itertools import combinations

from cie.matrix import frozen, reach
from cie.questions import Answers, answered, question
from cie.state import own_work
from contracts.codec import ContractError, digest, parse
from contracts.review import ABSENT, OBSERVER, UNKNOWN, CandidateVersion, Clash, Habit, Origin, Preview, RecurResult, Repeat, SearchState
from contracts.search import SearchSpec

# 来自委托、事实和专业资料的，是约定的一部分。
GIVEN = {"commission": "委托的要求", "fact": "商品事实", "professional": "专业资料的要求"}
CHOSEN = {"template": "模板的默认写法", "model": "模型自己想到的"}


@answered(RecurResult)
def recur(spec, matrix, state, candidates, previews=(), habits=(), origins=(), clashes=()) -> RecurResult:
    """state 是现在的搜索状态，candidates 是各版方案，previews 是各版现在的预览图。habits、origins 和 clashes 是已有的回答。"""
    spec, state = parse(SearchSpec, spec), parse(SearchState, state)
    rules, pool = frozen(matrix, spec.matrix_ref), {item.id: item for item in parse(tuple[CandidateVersion, ...], candidates, "候选")}
    looked, asked, weighed = (Answers(by, parse(tuple[cls, ...], given, name)) for by, cls, given, name in (
        (OBSERVER, Habit, habits, "归纳"), (spec.lead, Origin, origins, "来源核对"), (spec.lead, Clash, clashes, "能否同时采用的核对")))
    clash = _clash(spec, state, pool, weighed)
    made = own_work(state).features
    if len({item.task_id for item in made.values()}) < 2:
        return RecurResult("NEEDS" if weighed.needs else "OK", clash=clash, needs=weighed.needs, used=weighed.used, reasons=("做出成果的不同任务不到两项，还看不出共同点",))
    reached, mechanisms, shown = _reached(state, made), {}, {}
    singles = _singles(rules, made, reached)
    # 单项已经集中的，搭配自然也固定，不再说一遍。
    found = [*singles.values(), *_pairings(rules, made, {key: effects for key, effects in reached.items() if key not in singles})]
    for item in parse(tuple[Preview, ...], previews, "预览图"):
        if item.candidate in made and not item.lost:
            shown.setdefault(item.candidate, []).append(item.ref)
    if told := looked.get(_habit(spec, {name: pool[name] for name in sorted(made)}, shown)):
        mechanisms = _kinds(told, made)
        # 作用本来就一样的，已经列在单项反复里，这里只报作用不同、靠的却是同一种。
        found += [_repeat("mechanism", f"做出来的作用不同，靠的却多是“{text}”", names, made) for text, names in sorted(mechanisms.items())
                  if _most(made, names, made) and len({_effects(made[name]) for name in names}) > 1]
        found += [_repeat("premise", text, made, made) for text in dict.fromkeys(line.strip().rstrip("。") for line in told.shared if line.strip())]
    found = tuple(_ruled(item, asked.get(_origin(spec, item, made))) for item in found)
    needs = (*looked.needs, *asked.needs, *weighed.needs)
    return RecurResult(
        "NEEDS" if needs else "OK", found, {text: tuple(names) for text, names in sorted(mechanisms.items())}, clash, needs,
        (*looked.used, *asked.used, *weighed.used))


def _kinds(told: Habit, names) -> dict[str, list[str]]:
    """最后靠什么起作用 → 是哪几份。写成同一句的是同一种。"""
    if set(told.works) != set(names):
        raise ContractError("归纳须恰好逐份写明各方案靠什么起作用")
    found: dict[str, list[str]] = {}
    for name, text in sorted(told.works.items()):
        found.setdefault(text.strip().rstrip("。"), []).append(name)
    return found


@answered(RecurResult)
def sorted_by_mechanism(spec, candidates, previews=(), habits=()) -> RecurResult:
    """只把这几份按最后靠什么起作用归类，不分出自哪次运行。用来看新的一批有没有带来新的机制。"""
    spec, pool = parse(SearchSpec, spec), {item.id: item for item in parse(tuple[CandidateVersion, ...], candidates, "候选")}
    looked, shown = Answers(OBSERVER, parse(tuple[Habit, ...], habits, "归纳")), {}
    for item in parse(tuple[Preview, ...], previews, "预览图"):
        if item.candidate in pool and not item.lost:
            shown.setdefault(item.candidate, []).append(item.ref)
    told = looked.get(_habit(spec, {name: pool[name] for name in sorted(pool)}, shown)) if len(pool) > 1 else None
    kinds = {text: tuple(names) for text, names in sorted(_kinds(told, pool).items())} if told else {}
    return RecurResult("NEEDS" if looked.needs else "OK", (), kinds, None, looked.needs, looked.used)


def _clash(spec: SearchSpec, state: SearchState, pool, weighed: Answers) -> Clash | None:
    """合格的几份里哪几对不能同时采用。一批只问一次，不逐对问。"""
    names = sorted(name for name, item in state.verdicts.items() if item.verdict == "qualified")
    if len(names) < 2:
        return None
    text = (
        f"下面 {len(names)} 份方案都合格。假如都采用，按委托的用法各用各的，例如分在不同的时候、场合或位置，哪几对仍然互相妨碍，采用一份就只能放弃另一份。"
        "例如委托要它们同时出现，却要用同一件东西的两种状态，或一份成立要求另一份不存在。同一件东西在两份里样子不同，却不必同时用的，不算。只是作用、做法或风格不同的也不算。"
        "pairs 写不能同时采用的几对和原因，unsure 写说不清的几对，其余的就是可以同时采用")
    told = weighed.get(question("clash", "、".join(names), text, spec, {name: [pool[name].proposal, pool[name].conditions] for name in names}))
    if told and not {*told.pairs, *told.unsure} <= {"、".join(pair) for pair in combinations(names, 2)}:
        raise ContractError("不能同时采用的须写成这一批里两份方案的编号，编号小的在前，用顿号隔开")
    return told


def _repeat(kind: str, text: str, names, made) -> Repeat:
    return Repeat(kind, text, tuple(sorted({made[name].task_id for name in names})), tuple(sorted(names)))


def _effects(item) -> tuple:
    """确证的各项作用。"""
    return tuple(sorted((key, trait.effect) for key, trait in item.traits.items() if trait.level == "confirmed" and trait.effect not in (UNKNOWN, ABSENT)))


def _reached(state, made) -> dict[str, dict[str, list[str]]]:
    """关系 → 确证做到的作用 → 方案。只看任务本来就要改的关系，没有打算改的不变，不算反复。"""
    found: dict[str, dict[str, list[str]]] = {}
    for name, item in sorted(made.items()):
        aimed = set(reach(state.tasks[item.task_id]))
        for key, effect in _effects(item):
            if key in aimed:
                found.setdefault(key, {}).setdefault(effect, []).append(name)
    return found


def _most(made, names, among) -> bool:
    """这几份来自不止一项任务，并且过半的任务都这样。"""
    mine, whole = ({made[name].task_id for name in group} for group in (names, among))
    return len(mine) > 1 and 2 * len(mine) > len(whole)


def _said(rules, made, key: str, effect: str) -> str:
    relation = rules.relations[key]
    text = next(item.traits[key].text for item in made.values() if key in item.traits and item.traits[key].effect == effect)
    return f"{relation.label or relation.observe}：{text or effect}"


def _singles(rules, made, reached) -> dict[str, Repeat]:
    """关系 → 过半的任务都落在上面的那一种作用。"""
    return {
        key: _repeat("single", f"不同任务做出来的多是“{_said(rules, made, key, effect)}”", names, made)
        for key, effects in reached.items() for effect, names in effects.items() if _most(made, names, [name for some in effects.values() for name in some])}


def _pairings(rules, made, reached) -> list[Repeat]:
    """两项关系各自都分散，搭配却固定：有这一种就一定有那一种，反过来也是，并且不止一项任务这样搭。"""
    found = []
    for one, two in combinations(sorted(key for key, effects in reached.items() if len(effects) > 1), 2):
        both = {name: (dict(_effects(item)).get(one), dict(_effects(item)).get(two)) for name, item in made.items()}
        both = {name: pair for name, pair in both.items() if None not in pair}
        mates = sorted(set(both.values()))
        if len(mates) < 2 or any(len({pair[side] for pair in mates}) < len(mates) for side in (0, 1)):
            continue
        again = [pair for pair in mates if len({made[name].task_id for name, mine in both.items() if mine == pair}) > 1]
        if again:
            found.append(_repeat("pairing", "搭配总是固定的：" + "；".join(
                f"“{_said(rules, made, one, a)}”每次都配“{_said(rules, made, two, b)}”" for a, b in mates), both, made))
    return found


def _habit(spec: SearchSpec, pool: dict[str, CandidateVersion], shown: dict[str, list[str]]):
    text = (
        f"下面是同一份委托的 {len(pool)} 份方案。只看方案和图，不推测当初怎样分的工。works 逐份写它最后靠什么起作用：靠的是同一种就写同一句话，只换了说法、物件或位置的算同一种。"
        "shared 写这几份都采用了、委托、商品事实和必须保持的里却没有提出的做法或前提，一条一句，写清在成果里哪里看得出来，没有就写空列表")
    return question("habit", "、".join(pool), text, spec, {
        name: [item.proposal, item.key_relations, item.conditions, sorted(shown.get(name, ()))] for name, item in pool.items()}, by=OBSERVER)


def _origin(spec: SearchSpec, item: Repeat, made):
    text = (
        f"{len(item.tasks)} 项不同任务的成果有一处共同：{item.text}。出现在 {'、'.join(item.candidates)}。它从哪来：commission 委托要求，fact 商品事实，professional 专业资料要求，"
        "template 模板默认，model 模型自己想到，unknown 说不清。needed 写去掉或换掉它，这几份方案还能不能成立：yes 不能，no 能，unknown 说不清。"
        "limits 写它有没有挡住用户要的选择：yes、no 或 unknown。只按原件答，次数多不等于有问题")
    return question("origin", digest([item.kind, item.text])[:16], text, spec, [item.kind, item.text, {name: made[name].traits for name in item.candidates}])


def _ruled(item: Repeat, found: Origin | None) -> Repeat:
    if not found:
        return item
    basis = found.basis.rstrip("。")
    if found.source in GIVEN or found.needed == "yes":
        ruling, why = "necessary", f"必要的共同点，不算固着：{GIVEN.get(found.source, '去掉它方案就不成立')}。{basis}"
    elif found.source in CHOSEN and (found.needed, found.limits) == ("no", "yes"):
        ruling, why = "open", f"{CHOSEN[found.source]}，去掉它方案照样成立，又挡住了用户要的选择。{basis}"
    else:
        ruling, why = "noted", f"来源、必要性或影响还说不清，或没有挡住选择，只留记录，不写成默认前提。{basis}"
    return Repeat(item.kind, item.text, item.tasks, item.candidates, ruling, why)
