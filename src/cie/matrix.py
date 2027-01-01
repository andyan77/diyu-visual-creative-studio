"""C01 矩阵解析：把专业声明归一成规范关系和规范变量，等义拆列、合列、换序都得到同一结果。

本版不支持的部分和断掉的引用先在 set_aside 按影响范围隔离，写明原因，其余照常。之后的校验只看还能用的部分。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace

from contracts.codec import ContractError, digest, parse
from contracts.review import ABSENT, UNKNOWN
from contracts.search import (
    LOCK, OPEN, Basis, Chosen, DeliveryDirection, Direction, Display, FixedItem, Isolated, Lock, Matrix, OperatorUse, Relation, SharedDefault, Standing, TaskSpec, View,
)

DIMENSION_TYPES = {"open", "number", "interval", "ordinal", "category", "set"}
# 本版支持的操作和参数，以及写进任务要求时的说法。
OPERATORS = {
    "Vary": "变化", "Invert": "反转", "Relax": "解除假设",
    "Reframe": "重构视角", "Transfer": "机制迁移", "Recombine": "关系重组",
}
# 写明了原来是什么的任务，连同这种操作要做到什么一起送达。
MEANS = {
    "Vary": "改变取值、程度或配置，主次和因果的方向不变，只换说法不算", "Invert": "把原来的主次、因果或方向对调过来，原来的一方确实让位，只换程度不算",
    "Relax": "拿掉写明的那条前提，成果里不再出现它，再重新想办法。事实和必须保持的不能拿掉",
    "Reframe": "换观察的主体、尺度或问题的说法，方案因此不同，用户的目标不变，只换称呼不算",
    "Transfer": "从别的领域借一种起作用的机制，写明来源领域和原理，并让它在成果里起作用，只借外形或名词不算",
    "Recombine": "让几项关系同时改变并互相依靠，去掉一项，核心作用就不成立或明显变弱，并列堆放不算",
}
# 指定了状态的任务写明其余由谁定。没有指定的变量，专业资料照样送。
REST = "上面没有指定的，由你按委托和专业判断决定"
# 只给问题的任务：研究什么、动哪几处，都不替创作者选。
WIDE = "没有指定改哪个变量、变成什么样：从哪里入手、动哪几处、要不要换个问法，由你按委托和下面的资料决定"
LOOSE = "参考资料，没有指定状态"
OPEN_RULES = "没有指定、由你定的变量，定的时候要守住下面几条："
# 开放发现不照着已列的做法走，限制只在用到时才管。
IF_USED = "下面是已知做法的限制，只在方案里用到时才须守住，没有用到的不用管，也不是要你照着这些做："
PARAMETERS = {
    "viewpoint": "视角", "domain_distance": "领域距离", "abstraction": "抽象层级", "mechanism": "目标机制",
    "open_value": "开放项取值", "radicality": "变化幅度", "temporal_shift": "时间尺度", "system_boundary": "系统边界",
}


class Unsupported(Exception):
    """遇到本版不支持的必需能力。"""


# 规范变量名和规范状态名。
Held = tuple[str, str]


def reach(task: TaskSpec) -> tuple[str, ...]:
    """一项任务牵涉哪些关系：自己的，和写明要一起考虑的。视图、锁定、条件、观察和改派都从这里取。"""
    return task.relation, *task.links


def number(task: TaskSpec, parted: bool = False) -> str:
    """任务编号，只由含义算出。开放发现没有列明的关系，靠正文区分。

    parted 是用户分别点名、只有想要的作用不同的几项，作用也算进编号，见 tasks.propose。
    """
    meaning = {name: getattr(task, name) for name in ("relation", "operator", "parameters", "scope", "constraints", "keeps", "opens", "links")}
    # 后来才有的两项，没有用到就不写，旧任务的编号因此不变。
    meaning |= {name: value for name, value in (("states", task.states), ("start", task.start)) if value}
    apart = [task.text] if task.direction == OPEN else [sorted((aim.relation, aim.effect) for aim in task.fills)] if parted else []
    return "T-" + digest([meaning, *apart] if apart else meaning)[:12]


@dataclass(frozen=True)
class Variable:
    """一个专业变量，等义的维度和状态已经归并。states 是状态 → 说明，own 是状态 → 只属于它的专业原文。"""

    label: str
    states: dict[str, str]
    basis: tuple[Basis, ...]
    found: str | None
    own: dict[str, tuple[Basis, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Rules:
    """哪些状态不能同时成立，取了哪个状态须先有哪个。本次已经定下的状态也算在内。"""

    conflicts: tuple[tuple[frozenset[Held], str], ...] = ()
    conditions: tuple[tuple[Held, Held, str], ...] = ()
    settled: frozenset[Held] = frozenset()

    def broken(self, row) -> str | None:
        """取了这些状态，违反哪一条。可以成立就为空。"""
        held = self.settled | set(row)
        for states, reason in self.conflicts:
            if states <= held:
                if len(states) == 1:
                    return f"{'='.join(*states)} 不能取：{reason}"
                return f"{'、'.join(f'{name}={state}' for name, state in sorted(states))} 不能同时成立：{reason}"
        for (name, state), needs, reason in self.conditions:
            if (name, state) in held and needs not in held:
                return f"缺前置条件：取 {name}={state} 须先有 {needs[0]}={needs[1]}。{reason}"
        return None

    def implied(self, states) -> frozenset[Held] | None:
        """取了这些状态，连同已定的和它们依次要先有的，一共要取哪些。自相矛盾、怎么配都不成立的为空。"""
        have, waiting = {}, [*states, *self.settled]
        while waiting:
            name, state = waiting.pop()
            if have.setdefault(name, state) != state:
                return None
            waiting += [needs for held, needs, _ in self.conditions if held == (name, state) and have.get(needs[0]) != needs[1]]
        whole = frozenset(have.items())
        return None if any(conflict <= whole for conflict, _ in self.conflicts) else whole

    def barred(self, states, within) -> str | None:
        """单凭规则就说得定取不得的，说明为什么。within 是会一起变的变量，要先有的不在里面也取不得。说不定的为空。"""
        whole = self.implied(states)
        known = {*within, *(name for name, _ in (*states, *self.settled))}
        return self.broken(states) if whole is None or any(name not in known for name, _ in whole) else None


@dataclass
class Aside:
    """隔离了什么、为什么。parts 是写给人看的全部，其余各表供其他入口说明真实原因。"""

    parts: dict[str, str] = field(default_factory=dict)
    relations: dict[str, str] = field(default_factory=dict)
    directions: dict[str, str] = field(default_factory=dict)
    operators: dict[tuple[str, str], str] = field(default_factory=dict)
    delivery: dict[str, str] = field(default_factory=dict)
    unsupported: set[str] = field(default_factory=set)

    def error(self, reason: str, *names: str) -> Exception:
        """names 是起因所在的各处。都是本版不支持，才报不支持，有断掉的引用就是输入有误。"""
        return (Unsupported if names and set(names) <= self.unsupported else ContractError)(reason)


@dataclass(frozen=True)
class CanonicalMatrix:
    relations: dict[str, Relation]
    directions: tuple[Direction, ...]
    defaults: dict[str, SharedDefault]
    delivery: dict[str, DeliveryDirection]
    views: dict[str, View]
    discovery: tuple[OperatorUse, ...]
    names: dict[str, str]
    variables: dict[str, Variable]
    states: dict[Held, Held]
    rules: Rules
    aside: Aside
    levels: tuple[str, ...]
    display: Display | None = None
    # 每个专业条目在本案的身份。为空是以前的版本做的，没有记录。
    standings: dict[str, Standing] | None = None

    @property
    def isolated(self) -> tuple[Isolated, ...]:
        return tuple(Isolated(part, reason) for part, reason in self.aside.parts.items())

    def held(self, chosen) -> tuple[Held, ...]:
        """点名的状态换成规范名。引用不存在的抛出 ContractError。"""
        for item in chosen:
            if (item.dimension, item.state) not in self.states:
                raise ContractError(f"点名了不存在或已隔离的状态 {item.dimension}={item.state}")
        return tuple(sorted({self.states[item.dimension, item.state] for item in chosen}))

    def rules_for(self, use: OperatorUse) -> Rules:
        """这项操作取行时照的规则。要解除一条前提的，仍在保留它的状态也不能取。"""
        premise = self.defaults[use.opens] if use.opens else None
        kept = sorted({self.states[c.dimension, c.state] for c in (premise.states or ()) if (c.dimension, c.state) in self.states}) if premise else ()
        return replace(self.rules, conflicts=(
            *self.rules.conflicts, *((frozenset([item]), f"它仍保留要解除的前提“{premise.text}”") for item in kept))) if kept else self.rules

    @property
    def key_relations(self) -> dict[str, Relation]:
        """声明了作用类的关系，候选之间只比较这些。"""
        return {key: item for key, item in self.relations.items() if item.effects}

    def own(self, task: TaskSpec) -> tuple[str, ...]:
        """任务自己要看的视图，不算锁定。开放发现事先不知道该看哪里，要看全。展示规范必有的那张也在其中。"""
        mine = self.for_relations(task)
        return tuple(view for view in self.views if view in mine or self.display and view == self.display.full)

    def for_relations(self, task: TaskSpec) -> tuple[str, ...]:
        """看清这项任务的关系要哪些视图，不算展示规范的。"""
        return self.views_of(self.key_relations if task.direction == OPEN else reach(task))

    @property
    def looked(self) -> tuple[str, ...]:
        """看图时要看哪些视图：关键关系用得到的。有展示规范的，每一张都要核。"""
        return tuple(self.views) if self.display else self.views_of(self.key_relations)

    def needed(self, task: TaskSpec) -> tuple[str, ...]:
        """派发这项任务时，看清结果所必需的视图。带着锁定派发的，锁定的关系也要看得见。"""
        held = [key for key in self.key_relations if any(item.startswith(f"{LOCK}{key}:") for item in task.constraints)]
        return tuple(view for view in self.views if view in {*self.own(task), *self.views_of(held)})

    def holding(self, lock: Lock) -> FixedItem:
        """一项锁定写成交给新任务照做的固定项。"""
        relation = self.relations[self.names[lock.relation]]
        return FixedItem(lock.id, f"{relation.label or relation.observe}已由用户锁定为“{lock.text}”，不能改变")

    def touched(self, task: TaskSpec, locks) -> tuple[Lock, ...]:
        """这项任务会改动哪几项锁定的关系。改得动就不能接着做，要先解除。"""
        return tuple(lock for lock in locks if self.names.get(lock.relation) in reach(task))

    def sights(self) -> dict[str, list]:
        """每项关键关系要看哪些视图，各按什么要求看。显示名称不算。"""
        return {key: [[view, self.views[view].text] for view in item.views] for key, item in self.key_relations.items()}

    def meaning(self, relation: str, effect: str) -> str | None:
        """一项关系上的一类作用是什么意思：看什么、作用怎样定义、在哪些视图里按什么要求看。没有这项关键关系就为空。"""
        found = self.key_relations.get(self.names.get(relation))
        return found and digest([found.observe, {item.id: item.text for item in found.effects}.get(effect), self.sights()[found.id]])

    def brief(self, task: TaskSpec, quoted: bool = True) -> tuple[str, ...]:
        """这项任务要求做什么。创作方和判断响应的主责拿到的是同样几句，没有指定的参数不写。最后一句是在哪里观察。

        只写这一行自己的变量和状态，不列其他行的。quoted 为假时不附专业依据的原文，用在给用户看的问句里。
        指定了状态的，写明其余由创作者定，并附上同一关系里没有指定的变量的专业资料。只给问题的，写明没有指定，资料一样附上。
        留给创作者定的变量之间还可能犯的互斥和前置条件另列一段，见 _terms。
        """
        observe, wide = {key: item.observe for key, item in self.relations.items()}, not task.states and self.left(task)
        lines = [f"本次任务：{task.text}", f"操作：{OPERATORS.get(task.operator, '不指定，由你自己选')}"]
        if task.fills and task.id == number(task, parted=True):
            lines.append(f"这一项去试的作用：{'；'.join(effect.text for aim in task.fills for effect in self.relations[aim.relation].effects if effect.id == aim.effect)}")
        if task.start:
            relation = self.relations[task.relation]
            lines += [f"这种操作要做到：{MEANS[task.operator]}"] if task.operator in MEANS else []
            lines += [f"改的关系：{relation.label or relation.observe}", f"原来是：{task.start}"]
        elif wide:
            relation = self.relations[task.relation]
            lines += [f"这种操作要做到：{MEANS[task.operator]}", f"围绕的关系：{relation.label or relation.observe}"]
        lines += [f"要变成：{self._said(item)}" for item in task.states]
        lines += [REST] if task.states else [WIDE] if wide else []
        lines.append(f"作用范围：{task.scope}")
        lines += [f"{PARAMETERS[name]}：{value}" for name, value in sorted(task.parameters.items())]
        lines += [f"本次已定，不再改变：{self._said(Chosen(*item))}" for item in sorted(self.rules.settled)]
        bound, loose = self._terms(task)
        lines += [f"成立条件：{line}" for line in bound]
        lines += [*([IF_USED if task.direction == OPEN else OPEN_RULES] if loose else []), *(f"- {line}" for line in loose), *self._sources(task)] if quoted else []
        lines += [f"沿用默认前提：{self.defaults[name].text}" for name in task.keeps]
        if task.opens:
            lines.append(f"本任务开放：不再要求“{self.defaults[task.opens].text}”，可以改变它")
        lines += [f"同时考虑：{observe[name]}" for name in task.links]
        return (*lines, f"差别在这里观察：{task.observe}")

    def _said(self, item: Chosen) -> str:
        variable = self.variables[item.dimension]
        return f"{variable.label}——{variable.states[item.state]}"

    def left(self, task: TaskSpec) -> tuple[str, ...]:
        """同一关系里还有哪些变量没有指定、本次也没有定下，留给创作者定。只有原句、没有列出取值的也算，原文照送。只给问题的，要一起考虑的关系也算。开放发现不照着已列的走。"""
        if task.direction == OPEN:
            return ()
        taken = {item.dimension for item in task.states} | {name for name, _ in self.rules.settled}
        names = dict.fromkeys(name for key in ([task.relation] if task.states else reach(task)) for name in self.relations[key].dimensions)
        return tuple(name for name in names if (self.variables[name].states or self.variables[name].basis) and name not in taken)

    def _sources(self, task: TaskSpec) -> list[str]:
        """指定的变量的专业依据，和留给创作者定的变量的参考资料。同一段原文只附一次，写明是哪几条、用于哪几个变量。

        一段原文两种变量都用到的，分开写明哪几个是指定的、哪几个没有指定，不让创作者把后者也当成定好的。
        """
        named, loose, uses, told, lines = [item.dimension for item in task.states], self.left(task), {}, set(), []
        # 原文 → 引用它的条目编号，和用到它的变量。
        took = {item.dimension: self.variables[item.dimension].own.get(item.state, ()) for item in task.states}
        for name in (*named, *loose):
            for found in (*self.variables[name].basis, *took.get(name, ())):
                ids, names = uses.setdefault(found.text, ({}, {}))
                ids[found.id] = names[name] = None
        for name in (*named, *loose):
            variable, free = self.variables[name], name in loose
            for found in (*variable.basis, *took.get(name, ())):
                if found.text not in told:
                    told.add(found.text)
                    ids, names = uses[found.text]
                    asked, open_ = ("、".join(f"“{self.variables[item].label}”" for item in names if (item in loose) == other) for other in (False, True))
                    shared = f"，用于指定的{asked}；{open_}没有指定状态，只作参考资料" if asked and open_ else f"，用于{asked or open_}" if len(names) > 1 else ""
                    lines.append(f"{LOOSE if free else '专业依据'}（{'、'.join(ids)}{shared}）：{found.text}")
            lines += [f"{f'{LOOSE}：' if free else ''}“{variable.label}”是本次新发现的，依据：{variable.found}"] if variable.found else []
        return lines

    def _terms(self, task: TaskSpec) -> tuple[list[str], list[str]]:
        """这项任务要守的互斥和前置条件，分两段。前一段是指定的状态牵涉到的，没有指定的那一头由创作者定，所以要让他知道。

        后一段是创作者自己定的变量要守的，规划没有替他核过。只送涉及的变量都在这项任务范围里的：牵涉的各项关系里没有指定的，和已经指定或定下的。
        有一头在范围外的，他看不到，不送。已经不会犯的互斥不送。另一头已经定成别的，这个状态就取不得，直接写明。
        开放发现可以用任何一项已列的做法，范围是全部变量。
        """
        rules, mine = self.rules_for(task), {(item.dimension, item.state) for item in task.states}
        held = dict(self.rules.settled) | dict(mine)
        scope = self.variables if task.direction == OPEN else {name for key in reach(task) for name in self.relations[key].dimensions}
        free = {name for name in scope if self.variables[name].states and name not in held}
        bound, loose = [], []

        def named(items) -> str:
            return "、".join(f"“{self._said(Chosen(*item))}”" for item in sorted(items))
        for states, reason in rules.conflicts:
            own = {item for item in states if item[0] in free}
            if any(held.get(name, state) != state for name, state in states):
                continue
            if states & mine:
                bound.append(f"{named(states)}不能同时成立，{reason}")
            elif own and {name for name, _ in states} <= {*free, *held}:
                loose.append(f"{named(states)}不能同时成立，{reason}" if len(own) > 1 else f"{named(own)}这次不能取{f'，它与已定的{named(states - own)}不能同时成立' if states - own else ''}，{reason}")
        for state, needs, reason in rules.conditions:
            if state in mine:
                bound.append(f"{named([state])}要先有{named([needs])}，{reason}")
            elif state[0] in free and needs not in self.states.values():
                loose.append(f"{named([state])}这次不能取，它要先有的在资料里找不到，{reason}")
            elif needs[0] in free and (state[0] in free or state in self.rules.settled):
                loose.append(f"{named([state])}要先有{named([needs])}，{reason}")
            elif state[0] in free and held.get(needs[0], needs[1]) != needs[1]:
                loose.append(f"{named([state])}这次不能取，它要先有{named([needs])}，而这一项已经定成别的，{reason}")
        return bound, list(dict.fromkeys(loose))

    def views_of(self, relations) -> tuple[str, ...]:
        """看清这些关键关系要用的视图，按矩阵声明的次序。"""
        used = {view for key in relations if key in self.key_relations for view in self.relations[key].views}
        return tuple(key for key in self.views if key in used)


def _index(items, kind: str) -> dict:
    repeated = [key for key, count in Counter(item.id for item in items).items() if count > 1]
    if repeated:
        raise ContractError(f"{kind}标识重复：{'、'.join(repeated)}")
    return {item.id: item for item in items}


def _known(ids, table, where: str) -> None:
    missing = sorted(set(ids) - set(table))
    if missing:
        raise ContractError(f"{where} 引用了不存在的 {'、'.join(missing)}")


def frozen(matrix, ref: str) -> CanonicalMatrix:
    """各入口都从这里取矩阵，只认本次搜索冻结的那份。接连问同一个对象、同一个版本的，用上一次核过、整理好的。"""
    global _KEPT
    known, named, made = _KEPT
    if known is matrix and named == ref and isinstance(matrix, Matrix):
        return made
    found = parse(Matrix, matrix)
    if digest(found) != ref:
        raise ContractError("矩阵与本次搜索冻结的版本不一致")
    made = normalize(found)
    if isinstance(matrix, Matrix):
        _KEPT = matrix, ref, made
    return made


_LAST: tuple = (None, None)
_KEPT: tuple = (None, None, None)


def read(matrix) -> CanonicalMatrix:
    """整理好的矩阵。接连问同一份（同一个对象）时用上一次整理好的，内容不会变，结果相同。"""
    global _LAST
    known, made = _LAST
    if known is not matrix or matrix is None:
        made = normalize(parse(Matrix, matrix))
        if isinstance(matrix, Matrix):
            _LAST = matrix, made
    return made


def usable(matrix) -> Matrix:
    """去掉已隔离部分的矩阵，供展示和表达用。规划和核对版本仍用原来的那份。"""
    return set_aside(parse(Matrix, matrix))[0]


def _variables(matrix: Matrix) -> tuple[dict[str, Variable], dict[Held, Held], dict[str, str]]:
    """规范变量、（维度，状态）→ 规范名，和用不了的状态。名字不同又没有声明等义的，不猜。"""
    dimensions = _index(matrix.dimensions, "维度")
    for item in dimensions.values():
        if item.same_as and getattr(dimensions.get(item.same_as), "same_as", None):
            raise ContractError(f"维度 {item.id} 的 same_as 应直接指向规范维度")
    groups: dict[str, list] = {}
    # 规范维度排在它的等义列之前，说法以它的为准。
    for item in sorted(dimensions.values(), key=lambda item: (bool(item.same_as), item.id)):
        groups.setdefault(item.same_as or item.id, []).append(item)
    variables, names, notes = {}, {}, {}
    for name, members in groups.items():
        known = {state.id: state for item in reversed(members) for state in _index(item.states, f"维度 {item.id} 的状态").values()}
        texts: dict[str, str] = {}
        for item in members:
            for state in item.states:
                target = state.same_as or state.id
                if target not in known:
                    notes[f"状态 {item.id}={state.id}"] = f"状态 {item.id}={state.id} 声明与不存在的 {target} 等义，含义不明，不采用"
                    continue
                if state.same_as and known[target].same_as:
                    raise ContractError(f"状态 {item.id}={state.id} 的 same_as 应直接指向规范状态")
                names[item.id, state.id] = name, target
                if not state.same_as:
                    texts.setdefault(target, state.text)
        for item in members:
            # 只写在规范维度上的状态，用等义列的名字引用也认得。
            names.update({(item.id, state): (name, state) for state in texts if (item.id, state) not in names})
        first = members[0]
        variables[name] = Variable(
            first.label or name, dict(sorted(texts.items())), tuple(dict.fromkeys(basis for item in members for basis in item.basis)),
            next((item.found for item in members if item.found), None), {key: known[key].basis for key in texts if known[key].basis})
    return variables, names, notes


def _ladder(matrix: Matrix) -> dict[str, DeliveryDirection]:
    """交付方向的层级和上下级。上级不存在的由 set_aside 隔离。"""
    found = _index(matrix.delivery_directions, "交付方向")
    for item in found.values():
        where = f"交付方向 {item.id}"
        if len(item.level) != 2 or item.level[0] != "L" or not item.level[1].isdigit():
            raise ContractError(f"{where} 的层级应写作 L1、L2 等，实际是 {item.level}")
        if item.parent in found and found[item.parent].level >= item.level:
            raise ContractError(f"{where} 的层级应比上级 {item.parent} 更细")
    return found


def _shut(standings: dict[str, Standing], name: str) -> str | None:
    """这个条目本案能不能拿来构造。不适用和未知的不能，说明为什么。没有写身份的不拦。"""
    found = standings.get(name)
    return f"{name} 在本案{'不适用' if found.state == 'inapplicable' else '未知'}：{found.why or found.lacks or '没有写原因'}" if found and found.state in ("inapplicable", "unknown") else None


def set_aside(matrix: Matrix) -> tuple[Matrix, Aside]:
    """按影响范围隔离：只去掉用到坏处的操作、方向和引用。标识重复这类判断不了影响范围的，整份不收。

    交付方向里只有一部分关系用不了的，留下其余关系。一项都不剩，或上级不存在的，连同它的下级一起去掉。
    什么方向都不剩，或者原来有交付方向、现在一个也不剩，也整份不收。
    """
    dimensions, relations = _index(matrix.dimensions, "维度"), _index(matrix.relations, "关系")
    defaults, directions = _index(matrix.shared_defaults, "共同默认"), _index(matrix.search_directions, "搜索方向")
    views, delivery, aside, standings = _index(matrix.views, "视图"), _ladder(matrix), Aside(), _index(matrix.standings or (), "条目身份")
    variables, states, notes = _variables(matrix)
    for item in defaults.values():
        _known(item.directions, directions, f"共同默认 {item.id}")
    odd = {item.id: item.type for item in matrix.dimensions if item.type not in DIMENSION_TYPES}
    odd |= {item.id: odd[item.same_as] for item in matrix.dimensions if item.same_as in odd}

    def put(table: dict, key, part: str, reason: str, supported: bool = True) -> None:
        table[key] = aside.parts[part] = reason
        if not supported:
            aside.unsupported.add(part)

    def absent(where: str, names) -> str:
        return f"{where} 引用了不存在的 {'、'.join(sorted(names))}"

    for item in relations.values():
        where = f"关系 {item.id}"
        if gone := (set(item.dimensions) - set(dimensions)) | (set(item.views) - set(views)) | ({item.same_as} - {None} - set(relations)):
            put(aside.relations, item.id, where, absent(where, gone))
        elif bad := next((name for name in item.dimensions if name in odd), None):
            put(aside.relations, item.id, where, f"{where} 需要的维度类型 {odd[bad]} 本版不支持", False)
    while more := [item for item in relations.values() if item.same_as in aside.relations and item.id not in aside.relations]:
        for item in more:
            put(aside.relations, item.id, f"关系 {item.id}", aside.relations[item.same_as], f"关系 {item.same_as}" not in aside.unsupported)

    def unusable(use: OperatorUse, where: str) -> tuple[str, bool] | None:
        """这项操作为什么用不了，后一项为假表示本版不支持。"""
        if use.op not in OPERATORS:
            return f"{where} 不是本版支持的操作", False
        if unknown := sorted(set(use.parameters) - set(PARAMETERS)):
            return f"{where} 含本版不支持的参数：{'、'.join(unknown)}", False
        linked = {*use.links, *(aim.relation for aim in use.fills)}
        if gone := (linked - set(relations)) | ({use.opens} - {None} - set(defaults)) | (set(use.varies) - set(dimensions)):
            return absent(where, gone), True
        if lost := sorted(
                f"{c.dimension}={c.state}" for c in (defaults[use.opens].states or () if use.opens else ())
                if c.dimension in dimensions and (c.dimension, c.state) not in states and f"状态 {c.dimension}={c.state}" not in notes):
            return f"{where} 要解除的前提写明由 {'、'.join(lost)} 保留，这个状态不存在，说不清哪些状态不能取", True
        if bad := next((name for name in use.varies if name in odd), None):
            return f"{where} 要变化的 {bad} 类型是 {odd[bad]}，本版不支持", False
        if bad := next((name for name in use.varies if not variables[dimensions[name].same_as or name].states), None):
            return f"{where} 要变化的 {bad} 没有列出可用的状态", True
        if lost := sorted(linked & set(aside.relations)):
            return f"{where} 用到的 {lost[0]} 用不了：{aside.relations[lost[0]]}", f"关系 {lost[0]}" not in aside.unsupported
        return None

    for item in relations.values():
        if item.id not in aside.relations and (why := _shut(standings, item.id)):
            put(aside.relations, item.id, f"关系 {item.id}", why)

    kept = []
    for item in directions.values():
        where = f"搜索方向 {item.id}"
        if item.relation not in relations:
            put(aside.directions, item.id, where, absent(where, [item.relation]))
            continue
        if item.relation in aside.relations:
            put(aside.directions, item.id, where, aside.relations[item.relation], f"关系 {item.relation}" not in aside.unsupported)
            continue
        good, reasons = [], []
        for use in item.operators:
            if found := unusable(use, f"{where} 的 {use.op}"):
                reasons.append(found)
                put(aside.operators, (item.id, use.op), f"{where} 的 {use.op}", *found)
            else:
                good.append(use)
        if reasons and not good:
            put(aside.directions, item.id, where, "；".join(dict.fromkeys(reason for reason, _ in reasons)), any(supported for _, supported in reasons))
        else:
            kept.append(replace(item, operators=tuple(good)))
    ways = []
    for use in matrix.discovery:
        # 开放发现本来就不能写 opens，写了由后面的校验说明。
        if found := unusable(replace(use, opens=None), f"开放发现的 {use.op}"):
            put({}, use.op, f"开放发现的 {use.op}", *found)
        else:
            ways.append(use)

    left = {}
    for item in delivery.values():
        where, lost = f"交付方向 {item.id}", {}
        for name in item.relations:
            if name not in relations or name in aside.relations:
                lost[name] = aside.relations.get(name) or absent(where, [name])
        rest = tuple(name for name in item.relations if name not in lost)
        if item.parent and item.parent not in delivery:
            put(aside.delivery, item.id, where, absent(where, [item.parent]))
            continue
        supported = any(name not in relations or f"关系 {name}" not in aside.unsupported for name in lost)
        if lost and not rest:
            put(aside.delivery, item.id, where, "；".join(dict.fromkeys(lost.values())), supported)
        else:
            left[item.id] = replace(item, relations=rest)
            if lost:
                put({}, item.id, f"{where} 里的 {'、'.join(sorted(lost))}", f"{'；'.join(dict.fromkeys(lost.values()))}。{where} 只按其余关系组织", supported)
    while under := [item for item in left.values() if item.parent in aside.delivery]:
        for item in under:
            put(aside.delivery, item.id, f"交付方向 {item.id}", f"上级 {item.parent} 用不了：{aside.delivery[item.parent]}", f"交付方向 {item.parent}" not in aside.unsupported)
            del left[item.id]
    # 关系整个被停用、引用还留着的，也算受损，不当成委托写错了名字。
    cited = {name for item in directions.values() for name in (item.relation, *(link for use in item.operators for link in use.links))}
    for name in sorted((cited | {name for item in delivery.values() for name in item.relations}) - set(relations)):
        aside.relations[name] = f"关系 {name} 已不在矩阵里，还有地方引用它"
    if directions and not kept or delivery and not left:
        raise aside.error("；".join(dict.fromkeys(aside.parts.values())), *aside.parts)
    aside.parts |= notes
    alive = {item.id for item in kept}
    return replace(
        matrix, relations=tuple(item for item in matrix.relations if item.id not in aside.relations), search_directions=tuple(kept),
        shared_defaults=tuple(replace(item, directions=tuple(name for name in item.directions if name in alive)) for item in matrix.shared_defaults),
        delivery_directions=tuple(left.values()), discovery=tuple(ways),
    ) if aside.parts else matrix, aside


def _rules(matrix: Matrix, variables: dict[str, Variable], names: dict[Held, Held], aside: Aside) -> Rules:
    """互斥、前置条件和本次已定下的状态，都换成规范名。引用断掉的从严：说不清的那一头当作没有满足，不当成没有这条规则。"""
    dimensions, conflicts, conditions, settled = {item.id for item in matrix.dimensions}, {}, {}, {}
    for item in matrix.settled:
        if (item.dimension, item.state) not in names:
            raise ContractError(f"本次已定下的 {item.dimension}={item.state} 不存在，判断不了影响到哪里")
        settled[names[item.dimension, item.state]] = item
    for name in {name for name, _ in settled}:
        if len(mine := sorted(state for key, state in settled if key == name)) > 1:
            raise ContractError(f"本次已定下的状态互相矛盾：{name} 同时定成 {'、'.join(mine)}")
    for item in matrix.conflicts:
        if not item.states:
            raise ContractError(f"互斥规则“{item.reason}”没有写明状态")
        known = frozenset(names[c.dimension, c.state] for c in item.states if (c.dimension, c.state) in names)
        gone = [c for c in item.states if (c.dimension, c.state) not in names]
        if any(c.dimension not in dimensions for c in gone) or gone and not known:
            # 整个变量都不在，那一头取不到，这条互斥不会发生。
            aside.parts[f"互斥规则“{item.reason}”"] = f"引用了不存在的 {'、'.join(f'{c.dimension}={c.state}' for c in gone)}，这种组合不会出现"
            continue
        if gone:
            aside.parts[f"互斥规则“{item.reason}”"] = (
                f"引用了不存在的 {'、'.join(f'{c.dimension}={c.state}' for c in gone)}，说不清和什么互斥，含 {'、'.join(f'{a}={b}' for a, b in sorted(known))} 的组合先不采用")
        conflicts[known] = item.reason
    standings = {item.id: item for item in matrix.standings or ()}
    for item in matrix.dimensions if standings else ():
        for state in item.states:
            # 状态就是条目本身的，照条目的身份。已经另有互斥说明的不重复写。
            if (why := _shut(standings, state.id)) and any(basis.id == state.id for basis in state.basis) and (item.id, state.id) in names:
                conflicts.setdefault(frozenset([names[item.id, state.id]]), why)
    for item in matrix.conditions:
        state, needs = ((c.dimension, c.state) for c in (item.state, item.needs))
        if state not in names:
            aside.parts[f"前置条件“{item.reason}”"] = f"引用了不存在的 {state[0]}={state[1]}，用不到这一条"
            continue
        if needs not in names:
            aside.parts[f"前置条件“{item.reason}”"] = f"要先有的 {needs[0]}={needs[1]} 不存在，取 {state[0]}={state[1]} 的组合都不采用"
        conditions[names[state], names.get(needs, needs)] = item.reason
    found = Rules(tuple(sorted(conflicts.items(), key=lambda pair: sorted(pair[0]))), tuple((*pair, reason) for pair, reason in sorted(conditions.items())), frozenset(settled))
    # 已经定下的彼此就冲突，是硬约束冲突，哪一项任务都做不了。前置的那一头还没有定下的，留给取了它的任务去满足。
    fixed = {name for name, _ in settled}
    own = replace(found, conditions=tuple(item for item in found.conditions if item[1][0] in fixed))
    if reason := own.broken(()):
        raise ContractError(f"本次已定下的状态互相矛盾：{reason}")
    return found


def normalize(matrix: Matrix) -> CanonicalMatrix:
    # 层级按原来声明的算，某一层都隔离了，按那一层看也不出错。
    levels = tuple(sorted({item.level for item in matrix.delivery_directions}))
    matrix, aside = set_aside(matrix)
    variables, states, _ = _variables(matrix)
    dimensions = _index(matrix.dimensions, "维度")
    relations = _index(matrix.relations, "关系")
    defaults = _index(matrix.shared_defaults, "共同默认")
    directions = _index(matrix.search_directions, "搜索方向")
    views = _index(matrix.views, "视图")
    if not directions:
        raise ContractError("矩阵没有搜索方向")

    types: dict[str, set[str]] = {}
    for item in dimensions.values():
        types.setdefault(item.same_as or item.id, set()).add(item.type)

    canonical: dict[str, Relation] = {}
    for item in relations.values():
        if not item.dimensions:
            raise ContractError(f"关系 {item.id} 没有观察维度")
        merged = tuple(sorted({dimensions[d].same_as or d for d in item.dimensions}))
        for name in merged:
            if len(types[name]) > 1:
                raise ContractError(f"等义维度 {name} 的类型不一致：{'、'.join(sorted(types[name]))}")
        if item.views and (item.confirmed_by == "text" or not item.effects):
            raise ContractError(f"关系 {item.id} 写了 views，须同时声明作用类，并以画面确证")
        if views and item.effects and not item.views and item.confirmed_by != "text":
            raise ContractError(f"关系 {item.id} 要靠画面确证，却没有写明看清它要哪些 views。文字就能确证的，请写明 confirmed_by 为 text")
        canonical[item.id] = replace(item, dimensions=merged)
    for item in relations.values():
        if item.same_as:
            target = canonical[item.same_as]
            if target.same_as or target.dimensions != canonical[item.id].dimensions:
                raise ContractError(f"关系 {item.id} 与 {item.same_as} 的观察维度不同，不能声明等义")
            if item.effects:
                raise ContractError(f"关系 {item.id} 与 {item.same_as} 等义，作用类只在后者声明")
        if {effect.id for effect in item.effects} & {UNKNOWN, ABSENT}:
            raise ContractError(f"关系 {item.id} 的作用类不能叫 {UNKNOWN} 或 {ABSENT}")
        _index(item.effects, f"关系 {item.id} 的作用类")

    for direction in directions.values():
        if not direction.operators:
            raise ContractError(f"搜索方向 {direction.id} 没有允许的操作")
        for use in direction.operators:
            _check_operator(direction, use, defaults)

    names = {key: item.same_as or key for key, item in relations.items()}
    if matrix.discovery and OPEN in {*directions, *relations, *(item.id for item in matrix.delivery_directions)}:
        raise ContractError(f"{OPEN} 留给开放发现，方向和关系不能用这个名字")
    for use in matrix.discovery:
        _check_discovery(use)

    def name(relation: str) -> str:
        return names[relation]

    def tidy(use: OperatorUse, where: str) -> OperatorUse:
        """联动和适用的作用都换成规范关系，变化的变量换成规范变量。"""
        fills = tuple(replace(aim, relation=name(aim.relation)) for aim in use.fills)
        for aim in fills:
            check_effect(canonical, aim, where)
        return replace(
            use, links=tuple(sorted({name(link) for link in use.links})), fills=fills,
            varies=tuple(sorted({dimensions[item].same_as or item for item in use.varies})))

    return CanonicalMatrix(
        relations={key: value for key, value in canonical.items() if not value.same_as},
        directions=tuple(
            replace(
                direction,
                relation=name(direction.relation),
                operators=tuple(tidy(use, f"搜索方向 {direction.id} 的 {use.op}") for use in direction.operators),
            )
            for _, direction in sorted(directions.items())
        ),
        defaults=defaults,
        delivery=_delivery(matrix, canonical, name),
        views=views,
        discovery=tuple(tidy(use, f"开放发现的 {use.op}") for use in matrix.discovery),
        names=names,
        variables=variables,
        states=states,
        rules=_rules(matrix, variables, states, aside),
        aside=aside,
        levels=levels,
        display=_display(matrix),
        standings=None if matrix.standings is None else {item.id: item for item in matrix.standings},
    )


def _display(matrix: Matrix) -> Display | None:
    if matrix.display and (not matrix.display.text or matrix.views and matrix.display.full not in {item.id for item in matrix.views}):
        raise ContractError(f"展示规范没有写内容，或它要求的视图 {matrix.display.full} 不在矩阵里")
    return matrix.display


def check_effect(relations: dict[str, Relation], aim, where: str) -> None:
    """aim 的关系须已换成规范名。"""
    if aim.effect not in {effect.id for effect in relations[aim.relation].effects}:
        raise ContractError(f"{where} 写了 {aim.relation} 没有声明的作用 {aim.effect}")


def _delivery(matrix, canonical, name) -> dict[str, DeliveryDirection]:
    found = {item.id: item for item in matrix.delivery_directions}
    for item in found.values():
        bare = [key for key in item.relations if not canonical[name(key)].effects]
        if bare or not item.relations:
            raise ContractError(f"交付方向 {item.id} 引用的关系须声明作用类：{'、'.join(bare) or '没有引用关系'}")
    return {
        key: replace(item, relations=tuple(sorted({name(relation) for relation in item.relations})))
        for key, item in sorted(found.items())
    }


def _check_operator(direction, use, defaults) -> None:
    where = f"搜索方向 {direction.id} 的 {use.op}"
    _check_use(use, where)
    if use.observe:
        raise ContractError(f"{where}：在哪里观察由所属关系写明，observe 只用于开放发现")
    if (use.op == "Relax") != bool(use.opens):
        raise ContractError(f"{where}：Relax 必须写明 opens，其他操作不得写")
    if use.opens and direction.id not in defaults[use.opens].directions:
        raise ContractError(f"{where} 要打开的 {use.opens} 并不作用于该方向")


def _check_discovery(use) -> None:
    where = f"开放发现的 {use.op}"
    _check_use(use, where)
    if use.op == "Relax" or use.opens or use.fills:
        raise ContractError(f"{where} 不针对已列的前提或作用，不能用 Relax，也不写 opens 和 fills")
    if use.varies or use.start:
        raise ContractError(f"{where} 不针对已列的变量，不写 varies 和 start")
    if any(len(set(values)) > 1 for values in use.parameters.values()):
        raise ContractError(f"{where} 每个参数只写一个取值，多种做法请分开声明")
    if not use.observe:
        raise ContractError(f"{where} 须在 observe 写明到哪里观察差别")


def _check_use(use, where: str) -> None:
    if not all(use.parameters.values()):
        raise ContractError(f"{where} 有参数没有取值")
    if not use.outputs:
        raise ContractError(f"{where} 的 outputs 至少为 1")
    if "calls" in use.cost:
        raise ContractError(f"{where} 的 calls 由份数算出，不在 cost 中填写")
