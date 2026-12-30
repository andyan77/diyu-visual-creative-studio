"""哪几份方案抵哪几项约定，和一批里最多有几份彼此不同。只此一处数，规划、查询、改派、清单和接续都从这里取。

能不能一起算两份，是一对一对的事，不传递：甲乙可以互换、乙丙可以互换，甲丙仍可能确证不同，这时甲和丙各算一份。
找到的分法都能逐份代回去核。找不到更好的，不等于没有：每个答案另给一个安全的上界（most），两者相等才是确数。
几千份也按同样的规则算，不递归，不逐一展开全部组合。
"""

from __future__ import annotations

import itertools
from collections import deque
from typing import NamedTuple

# 逐一比较时最多走几步。用尽了照样给出已经找到的和上界，不说做不到。
STEPS = 20000
# 逐份累加各种分法时，最多同时留几种。
WAYS = 4096


class Need(NamedTuple):
    """一项约定要几份、可以从哪几份里选。shared 是准许同一份也给别的、同样准许兼证的约定作证。"""

    count: int
    options: list
    shared: bool = False


class Split(NamedTuple):
    """given 是每一项各由哪几份抵。most 是合起来最多抵得上几项的安全上界，与 given 的合计相等时，given 就是最好的分法。"""

    given: list[list]
    most: int

    @property
    def total(self) -> int:
        return sum(map(len, self.given))


class Largest(NamedTuple):
    """members 是找到的一组，两两都能一起算。most 是安全上界。"""

    members: list
    most: int


# ---- 最多几份彼此不同 ----


def _parts(names, bars: dict) -> list[list]:
    """按不能一起算的关系连成的各块，块与块之间互不相干。"""
    seen, parts, within = set(), [], set(names)
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        part, queue = [], deque([name])
        while queue:
            part.append(one := queue.popleft())
            for other in bars.get(one, ()):
                if other in within and other not in seen:
                    seen.add(other)
                    queue.append(other)
        parts.append(part)
    return parts


def _covered(names, bars: dict) -> int:
    """分成几组、组内两两都不能一起算：每组最多取一份，所以组数就是上界。"""
    groups: list[set] = []
    for name in sorted(names, key=lambda name: -len(bars.get(name, ()))):
        home = next((group for group in groups if group <= bars.get(name, set())), None)
        if home is None:
            groups.append({name})
        else:
            home.add(name)
    return len(groups)


def _independent(part: list, bars: dict, budget: list[int]) -> tuple[list, int]:
    """一块里最多取几份。能证明的先定下，其余逐一试，步数用尽就给上界。"""
    place = {name: number for number, name in enumerate(part)}
    best, whole = [], True

    def simple(left: set, taken: list) -> None:
        """邻居之间本来也只能取一份的，取它总不吃亏。"""
        moved = True
        while moved and left:
            moved = False
            for name in sorted(left, key=lambda name: (len(bars[name] & left), place[name])):
                if name not in left:
                    continue
                near = bars[name] & left
                if len(near) < 2 or all(other in bars[one] for one, other in itertools.combinations(near, 2)):
                    taken.append(name)
                    left -= near | {name}
                    moved = True
    waiting = [({*part}, [])]
    while waiting:
        left, taken = waiting.pop()
        budget[0] -= len(left) + 1
        if budget[0] < 0:
            whole = False
            # 不再逐一试，照现在的样子取到底，至少给出一组能用的。
            waiting = waiting if best else []
            for name in sorted(left, key=lambda name: (len(bars[name] & left), place[name])):
                if name in left:
                    taken.append(name)
                    left -= bars[name] | {name}
            best = max(best, taken, key=len)
            break
        simple(left, taken)
        if not left:
            best = max(best, taken, key=len)
            continue
        if len(taken) + _covered(left, bars) <= len(best):
            continue
        name = max(left, key=lambda name: (len(bars[name] & left), -place[name]))
        waiting += [(left - {name}, [*taken]), (left - bars[name] - {name}, [*taken, name])]
    return best, len(best) if whole else max(_covered(part, bars), len(best))


def largest(names, bars: dict, must=()) -> Largest:
    """这些里最多有几份两两都能一起算。bars 是各份不能和哪几份一起算，双向都要写。must 是非在里面不可的几份，它们彼此冲突时一组也没有。"""
    names, must = list(dict.fromkeys(names)), list(dict.fromkeys(must))
    if not {*must} <= {*names} or any(other in bars.get(one, ()) for one, other in itertools.combinations(must, 2)):
        return Largest([], 0)
    gone = {*must} | {other for name in must for other in bars.get(name, ())}
    found, most, budget = [*must], len(must), [STEPS]
    for part in _parts([name for name in names if name not in gone], bars):
        inside = {name: bars.get(name, set()) & {*part} for name in part} if len(part) > 1 else {}
        mine, limit = _independent(part, inside, budget) if inside else (part, 1)
        found, most = found + mine, most + limit
    order = {name: number for number, name in enumerate(names)}
    return Largest(sorted(found, key=order.get), most)


# ---- 哪一份抵哪一项 ----


def allot(needs, bars: dict | None = None) -> Split:
    """每一项约定各由哪几份抵，合起来抵得最多。结论与次序无关。

    一份方案只有两种用法：单独抵一项要独占的，从此不再抵任何别的；或者给它做到的、准许兼证的各项一起作证。只有一方准许不够，另一方要独占的，这一份就归它一个。
    同一项要几份的，总是几份不同的方案。bars 给出哪几对不能在同一项里算两份。
    """
    needs = [Need(*need) for need in needs]
    names = list(dict.fromkeys(name for need in needs for name in need.options))
    bars = {name: {*bars[name]} & {*names} for name in names if bars.get(name)} if bars else {}
    if not any(need.shared for need in needs) and not bars:
        given = _matching(needs)
        return Split(given, sum(map(len, given)))
    if (given := _counted(needs, names, bars)) is not None:
        return Split(given, sum(map(len, given)))
    return _improved(needs, names, bars)


def _matching(needs, given: list[list] | None = None, only=None, spare=frozenset()) -> list[list]:
    """各项都要独占时，一份只抵一项，占着的能挪去别处的先挪。given 是从哪种分法接着配，only 限定只配哪几项，spare 是不许动用的几份。"""
    given = [[*mine] for mine in given] if given else [[] for _ in needs]
    holder = {name: number for number, mine in enumerate(given) for name in mine}
    start = [0] * len(needs)
    for number in range(len(needs)) if only is None else only:
        while len(given[number]) < needs[number].count:
            # 逐层找一份空着的：这一项能用的，或别的项让得出来的。
            origin, queue, found = {number: None}, deque([number]), None
            while queue and found is None:
                at = queue.popleft()
                options = needs[at].options
                while start[at] < len(options) and (options[start[at]] in holder or options[start[at]] in spare):
                    start[at] += 1
                for name in itertools.islice(options, start[at], None):
                    if name not in holder and name not in spare:
                        found = at, name
                        break
                if found:
                    break
                for name in options:
                    if (other := holder.get(name)) is not None and other not in origin and (only is None or other in only):
                        origin[other] = at, name
                        queue.append(other)
            if found is None:
                break
            at, name = found
            while at is not None:
                given[at].append(name)
                holder[name] = at
                step = origin[at]
                if step is None:
                    break
                before, moved = step
                given[at].remove(moved)
                at, name = before, moved
    return given


def _counted(needs, names, bars) -> list[list] | None:
    """逐份累加各种分法，留下的就是最好的。种数太多时不算，返回空。"""
    size = 1
    for need in needs:
        size *= min(need.count, len(need.options)) + 1
        if size > WAYS or size * len(names) > STEPS * 10:
            return None
    mine = _held(needs)
    ways = {tuple(0 for _ in needs): ()}
    for part in _parts(names, bars):
        # 一块里的几份要一起定：不能算两份的，不能在同一项里都算。
        inside: dict = {(way, ()): trail for way, trail in ways.items()}
        for name in part:
            together = tuple(number for number in mine[name] if needs[number].shared)
            for (filled, used), trail in list(inside.items()):
                barred = {number for other, fit in used if other in bars.get(name, ()) for number in fit}
                # 与别的几份有冲突的，不一定替做得到的每一项都作证，有时让出一项，别的两份才进得来。
                shared = [use for size in range(1, len(together) + 1) for use in itertools.combinations(together, size)] if bars.get(name) else [together] if together else []
                for use in (*shared, *((number,) for number in mine[name] if not needs[number].shared)):
                    if fit := tuple(number for number in use if filled[number] < needs[number].count and number not in barred):
                        after = tuple(count + (number in fit) for number, count in enumerate(filled))
                        inside.setdefault((after, (*used, (name, fit)) if bars.get(name) else used), (*trail, (name, fit)))
            if len(inside) > WAYS * 4:
                return None
        ways = {}
        for (filled, _), trail in inside.items():
            ways.setdefault(filled, trail)
    best = max(ways.items(), key=lambda item: sum(item[0]))[1]
    return [[name for name, fit in best if number in fit] for number in range(len(needs))]


def _held(needs) -> dict:
    found: dict = {}
    for number, need in enumerate(needs):
        for name in need.options:
            found.setdefault(name, []).append(number)
    return found


def _improved(needs, names, bars) -> Split:
    """份数太多，不逐一列举：先配要独占的，再让腾得出来的去兼证，有得换就换。另算一个安全的上界。"""
    alone, together = ([number for number, need in enumerate(needs) if bool(need.shared) == kind] for kind in (False, True))
    able = {name: {*numbers} for name, numbers in _held(needs).items()}
    # 要独占的先用兼证用处少的。
    worth = {name: len(able[name] & {*together}) for name in names}
    place = {name: number for number, name in enumerate(names)}
    ordered = [need._replace(options=sorted(need.options, key=lambda name: (worth[name], place[name]))) for need in needs]

    def fits(name, mine) -> bool:
        return not bars.get(name) or bars[name].isdisjoint(mine)

    def proved(given) -> list[list]:
        """独占的定了以后，其余的都去兼证。同一项里不能算两份的只取一份。"""
        busy = {name for number in alone for name in given[number]}
        for number in together:
            free, mine = [name for name in needs[number].options if name not in busy], []
            if bars:
                free = largest(free, bars).members
            for name in free:
                if len(mine) == needs[number].count:
                    break
                mine.append(name)
            given[number] = mine
        return given

    def cleaned(given) -> list[list]:
        """同一项里不能算两份的，留一份，空出来的另找一份补，补的那份也要核。"""
        for number in alone:
            mine = []
            for name in given[number]:
                if fits(name, mine):
                    mine.append(name)
            given[number] = mine
        busy = {name for number in alone for name in given[number]}
        for number in alone if bars else ():
            for name in ordered[number].options:
                if len(given[number]) == needs[number].count:
                    break
                if name not in busy and fits(name, given[number]):
                    given[number].append(name)
                    busy.add(name)
        return given
    given = proved(cleaned(_matching(ordered, only=alone)))
    score, tries = sum(map(len, given)), STEPS // 20
    moved = True
    while moved and score < sum(need.count for need in needs):
        moved = False
        for number in together:
            if len(given[number]) >= needs[number].count:
                continue
            for name in needs[number].options:
                owner = next((other for other in alone if name in given[other]), None) if able[name] & {*alone} else None
                if owner is None or tries < 1:
                    continue
                tries -= 1
                # 把它从独占里换出来，看独占的还配不配得齐。
                other = [[*mine] if at in alone else [] for at, mine in enumerate(given)]
                other[owner].remove(name)
                kept = {*together} & able[name] and {name}
                other = proved(cleaned(_matching(ordered, other, alone, frozenset(kept))))
                if (now := sum(map(len, other))) > score:
                    given, score, moved = other, now, True
                    break
            if moved:
                break
    return Split(given, max(_limit(needs, alone, together, bars), score))


def _limit(needs, alone, together, bars) -> int:
    """合起来最多抵得上几项的安全上界：要独占的用掉几份，准许兼证的每一项就少几份可用。"""
    each = {number: min(need.count, largest(need.options, bars).most if bars else len({*need.options})) for number, need in enumerate(needs)}
    most = min(sum(map(len, _matching(needs, only=alone))), sum(each[number] for number in alone))
    # 某一项兼证的连同全部独占的，合起来也只能各用各的。
    beside = {number: sum(map(len, _matching([need._replace(shared=False) for need in needs], only=[*alone, number]))) for number in together}
    return max(used + sum(min(each[number], beside[number] - used) for number in together) for used in range(most + 1))


# ---- 由同一组来抵 ----


class Group(NamedTuple):
    """members 是两两都能一起算的一组，given 是各项由其中哪几份抵。sure 为假是没有找到、但也没有证明没有。"""

    members: list | None
    given: list[list] | None
    sure: bool


def together(names, needs, bars: dict, must=(), least: int = 0) -> Group:
    """能不能由同一组方案把各项都凑够，这一组两两都能一起算，含 must 里的每一份，且不少于 least 份。凑得出就给出这一组和各项由谁抵。

    多带一份能一起算的总不吃亏，所以只在互相冲突的几份之间挑。
    """
    names, needs = list(dict.fromkeys(names)), [Need(*need) for need in needs]
    if not {*must} <= {*names} or any(other in bars.get(one, ()) for one, other in itertools.combinations(must, 2)):
        return Group(None, None, True)
    gone, wanted = {*must} | {other for name in must for other in bars.get(name, ())}, sum(need.count for need in needs)
    parts = _parts([name for name in names if name not in gone], bars)
    sure, base, choices = True, [*must, *(part[0] for part in parts if len(part) == 1)], []
    budget = [STEPS]
    for part in (part for part in parts if len(part) > 1):
        inside = {name: bars[name] & {*part} for name in part}
        sets = _maximal(part, inside, budget)
        if sets is None:
            sure, sets = False, [_independent(part, inside, [STEPS])[0]]
        choices.append(sorted(sets, key=len, reverse=True))
    limit = largest(names, bars, must)
    if limit.most < least:
        return Group(None, None, True)
    order = {name: number for number, name in enumerate(names)}
    for turn, chosen in enumerate(itertools.product(*choices)):
        if turn * max(len(names), 1) > STEPS * 20:
            sure = False
            break
        group = sorted([*base, *itertools.chain(*chosen)], key=order.get)
        if len(group) < least:
            continue
        within = {*group}
        split = allot([need._replace(options=[name for name in need.options if name in within]) for need in needs])
        if split.total == wanted:
            return Group(group, split.given, True)
        sure = sure and split.most < wanted
    return Group(None, None, sure)


def _maximal(part: list, bars: dict, budget: list[int]) -> list[list] | None:
    """一块里全部取满了的取法：再添哪一份都有冲突。步数用尽返回空。"""
    found, waiting = [], [(frozenset(), {*part}, set())]
    while waiting:
        taken, able, done = waiting.pop()
        budget[0] -= len(able) + 1
        if budget[0] < 0:
            return None
        if not able:
            if not done:
                found.append([name for name in part if name in taken])
            continue
        # 选冲突最多的那一份作准：它自己，或与它冲突的至少有一份要进来。
        pivot = max(able | done, key=lambda name: len(able - bars[name] - {name}))
        for name in [name for name in part if name in able and (name == pivot or name in bars[pivot])]:
            waiting.append((taken | {name}, able - bars[name] - {name}, done - bars[name] - {name}))
            able = able - {name}
            done = done | {name}
    return found
