"""C02 有界变量组合：从一项操作的可行组合里，先挑合起来最分散的一批，再补满备选。

组合不多时全部列出，剔除不可行的再挑。太多时按种子轮换取值，检查约束，定向补必保项和没见过的状态，不展开全部，
也不保证所有合法组合等概率。挑法是逐行贪心，两种次序交替试多次，留整批最好的，
不保证最优，换来的是不用求解器。结果只由变量名、状态名和种子决定，与声明次序无关。
"""

from __future__ import annotations

import itertools
import math
from collections import Counter
from dataclasses import dataclass

from cie.matrix import Held, Rules
from contracts.codec import digest

MOST_LISTED = 512
TRIES = 64
# 抽样时为补一个组合最多回头试几步。
STEPS = 4000
# 组合太多、只抽了一部分时，没有碰到的状态这样写。有限的步数里没有找到，说明不了它不成立。
UNSEEN = "组合太多，没有逐一核，这次没有找到能和它同时成立的组合，不等于做不成"

# 一行组合：（轴，取值），按轴排好。轴是 ("p", 方法参数) 或 ("s", 专业变量)。
Row = tuple[tuple[tuple[str, str], str], ...]


@dataclass(frozen=True)
class Spread:
    """rows 是挑出的各行，最分散的一批在前。total 是可行组合数，counted 为假时没有逐一核，是上界。

    reach 是至少有一个可行组合用得到的状态，pairs 是同样做得成的两两搭配。blocked 是做不成的原因 → 有几种组合，没有逐一核的只写原因。
    unseen 是没有找到、又说不定做不成的状态，也列在 blocked 里，写明是没有找到。
    """

    rows: tuple[Row, ...]
    total: int
    counted: bool
    reach: frozenset[Held]
    blocked: dict[str, int]
    pairs: frozenset[tuple[Held, Held]] = frozenset()
    unseen: frozenset[Held] = frozenset()


def held(row: Row) -> set[Held]:
    """这一行取的专业变量状态。"""
    return {(name, value) for (kind, name), value in row if kind == "s"}


def spread(values: dict, rules: Rules, count: int, keep: int, seed: int, named=()) -> Spread:
    """values 是各轴的取值。先挑 count 行，再补到 keep 行。named 是必保任务点名的状态，每一项都要有自己的一行。"""
    axes = {axis: sorted(set(found)) for axis, found in sorted(values.items())}
    size, blocked, unseen = math.prod(map(len, axes.values())), Counter(), set()
    if size <= MOST_LISTED:
        pool = []
        for made in itertools.product(*axes.values()):
            row = tuple(zip(axes, made))
            if reason := rules.broken(held(row)):
                blocked[reason] += 1
            else:
                pool.append(row)
        total = len(pool)
    else:
        pool, total = _sample(axes, rules, seed, named), size
        for state in sorted({(name, value) for (kind, name), found in axes.items() if kind == "s" for value in found} - {item for row in pool for item in held(row)}):
            reason = rules.barred([state], {name for kind, name in axes if kind == "s"})
            unseen |= set() if reason else {state}
            blocked[reason or f"{state[0]}={state[1]}：{UNSEEN}"] += 1
    reach = frozenset(item for row in pool for item in held(row))
    pairs = frozenset(pair for row in pool for pair in itertools.combinations(sorted(held(row)), 2))
    return Spread(tuple(_choose(pool, count, keep, seed, named)), total, size <= MOST_LISTED, reach, dict(blocked), pairs, frozenset(unseen))


def enough(values: dict, rules: Rules, seed: int, named, most: int) -> int:
    """要几行才能把做得成的状态都轮到，点名的各项也都有自己的一行。用真正的挑法试，不超过 most。"""
    count = max(1, len(named), *(len(set(found)) for (kind, _), found in values.items() if kind == "s"))
    while count < most:
        found = spread(values, rules, count, count, seed, named)
        if found.reach <= {item for row in found.rows for item in held(row)} or len(found.rows) < count:
            break
        count += 1
    return min(count, most)


def _sample(axes: dict, rules: Rules, seed: int, named) -> list[Row]:
    """各轴的取值轮流排在最前，凑成的组合违反规则就换别的取值补成可行的。点名的状态和还没有出现的状态单独再补。"""
    orders, complete = {}, completer(axes, rules)

    def wanted(turn: int) -> dict:
        found = {}
        for axis, values in axes.items():
            cycle, first = divmod(turn, len(values))
            if (axis, cycle) not in orders:
                orders[axis, cycle] = sorted(values, key=lambda value: digest([seed, cycle, axis, value]))
            order = orders[axis, cycle]
            found[axis] = order[first:] + order[:first]
        return found
    pool = {row for turn in range(MOST_LISTED) if (row := complete(wanted(turn), {}))}
    for asked in named:
        fixed = {("s", name): value for name, value in asked}
        if set(fixed) <= set(axes):
            pool |= {row for turn in range(32) if (row := complete(wanted(turn), fixed))}
    seen = {item for row in pool for item in row}
    for axis, values in axes.items():
        for turn, value in enumerate(values):
            if (axis, value) not in seen and (row := complete(wanted(turn), {axis: value})):
                pool.add(row)
                seen |= set(row)
    return sorted(pool)


def completer(axes: dict, rules: Rules):
    """按各轴的先后偏好取值，违反规则就回头换。fixed 的轴只取写明的值。步数用尽仍凑不成就返回空。

    取了一个状态，它依次要先有的随即一起定下，与已经定下的矛盾就不再往下试。
    偏好也可以是一个函数，按这一行已经取了什么现排。made 是已经有的各行，凑出来又是它们的继续往下试。
    """
    needs, clashes, varied = {}, {}, {name for kind, name in axes if kind == "s"}
    for state, needed, _ in rules.conditions:
        needs.setdefault(state, []).append(needed)
    for states, _ in rules.conflicts:
        for state in states:
            clashes.setdefault(state, []).append(states)
    bound = {name for states in (*clashes, *needs, *(item for items in needs.values() for item in items)) for name in states[:1]}

    def more(have: dict, added) -> dict | None:
        """已经定下的再加上 added，连同它们要先有的。做不成就为空。"""
        have, waiting = dict(have), list(added)
        while waiting:
            name, state = item = waiting.pop()
            if name in have:
                if have[name] != state:
                    return None
                continue
            have[name] = state
            if any(all(have.get(key) == value for key, value in states) for states in clashes.get(item, ())):
                return None
            waiting += needs.get(item, ())
        return have if have.keys() <= varied | {name for name, _ in rules.settled} else None
    settled = more({}, rules.settled)

    def complete(wanted, fixed: dict, made=()) -> Row | None:
        # 受约束的轴先定，才不会到最后才发现不行。
        prefer = wanted if callable(wanted) else lambda axis, row: wanted[axis]
        order, left = sorted(axes, key=lambda axis: (axis not in fixed, axis[0] != "s" or axis[1] not in bound, axis)), [STEPS]

        def go(depth: int, row: dict, have: dict):
            if depth == len(order):
                return None if (found := tuple(sorted(row.items()))) in made else found
            axis = order[depth]
            for value in [fixed[axis]] if axis in fixed else prefer(axis, row):
                left[0] -= 1
                if left[0] < 0:
                    return None
                then = more(have, [(axis[1], value)]) if axis[0] == "s" else have
                if then is not None and (found := go(depth + 1, {**row, axis: value}, then)):
                    return found
            return None
        return go(0, {}, settled) if settled is not None else None
    return complete


def match(options: list[list]) -> dict:
    """给每一项各配一个不同的，尽量用排在前面的，配得上的最多。返回 配到的 → 第几项。"""
    given: dict = {}

    def place(number: int, seen: set) -> bool:
        for key in options[number]:
            if key not in seen:
                seen.add(key)
                if key not in given or place(given[key], seen):
                    given[key] = number
                    return True
        return False
    for number in range(len(options)):
        place(number, set())
    return given


def _choose(pool: list[Row], count: int, keep: int, seed: int, named) -> list[Row]:
    """整批合起来的状态数、搭配数最多的 count 行，后面接其余各行。只有一种取值的轴不参加比较。"""
    if len(pool) < 2:
        return pool
    several = {axis for axis, found in _values(pool).items() if len(found) > 1}
    states, pairs, codes = [], [], {}
    for row in pool:
        mine = [item for item in row if item[0] in several]
        states.append(sum(1 << codes.setdefault(item, len(codes)) for item in mine))
        pairs.append(mine)
    links: dict = {}
    pairs = [sum(1 << links.setdefault(pair, len(links)) for pair in itertools.combinations(mine, 2)) for mine in pairs]
    # 可选的行少的先挑。点名的内容有宽有窄，仍可能把窄的那项唯一的行占掉，这时先配好再挑其余的。
    owners = sorted(([i for i, row in enumerate(pool) if set(asked) <= held(row)] for asked in named), key=len)
    owners = [options for options in owners if options]
    alone = [[i] for i in match(owners)]
    count = min(max(count, len(alone)), len(pool))
    full = len(codes), min(len(links), count * math.comb(len(several), 2))
    best = None
    for turn in range(TRIES):
        rank = {i: place for place, i in enumerate(sorted(range(len(pool)), key=lambda i: digest([seed, turn, pool[i]])))}
        got = met = 0
        left, out = set(rank), []
        for step in range(count):
            able = [i for i in owners[step] if i in left] if step < len(owners) else left
            if not able:
                break

            def worth(i: int) -> tuple:
                fresh = (pairs[i] & ~met).bit_count()
                return (fresh, -rank[i]) if turn % 2 else ((states[i] & ~got).bit_count(), fresh, -rank[i])
            pick = max(able, key=worth)
            out.append(pick)
            left.discard(pick)
            got, met = got | states[pick], met | pairs[pick]
        if len(out) < count:
            owners = alone
            continue
        reached = got.bit_count(), met.bit_count()
        if best is None or reached > best[0]:
            best = reached, out
        if reached == full:
            break
    rest = sorted(set(range(len(pool))) - set(best[1]), key=lambda i: digest([seed, pool[i]]))
    return [pool[i] for i in (*best[1], *rest)][:max(keep, count)]


def _values(rows) -> dict:
    found: dict = {}
    for row in rows:
        for axis, value in row:
            found.setdefault(axis, set()).add(value)
    return found
