"""C04 整程规划：机会多于一批能逐一比较的数目时，逐行产生不重样的命题，再定先后。

一次只造一行，不展开全部组合。有依据的关键联合（专业方在 links 里指明、又由这项操作一起变的几项）按对角次序轮，
走到哪里停下，各轴都是均衡的，联合也没有白重复。其余各轴取用得最少的，再看补得上多少没见过的两两搭配。
造不出新的就是到头了，不拿同一行换个编号凑数。先后次序在封存前与别的合法排法比过各个可停的位置。
"""

from __future__ import annotations

import itertools
import math
from collections import Counter
from dataclasses import dataclass, field, replace

from cie.matrix import Rules, number
from cie.spread import MOST_LISTED, Row, completer, held, match
from cie.tasks import axes, why_closed, written
from contracts.codec import canonical, digest
from contracts.search import Direction, OperatorUse, RequiredTask, SearchSpec, Stop, TaskSpec

# 一批几行。每批做完都可以停下来，所以每一批的末尾都是要核的位置。
STAGE = 16
# 关键联合的取法不多于这个数才逐一排次序，更多的只在取值时优先没见过的。
MOST_JOINT = 4096
# 逐行造不出新的时，组合不多于这个数的就逐一找余下的，找完才能说没有了。
MOST_SWEPT = 20_000
# 错位的圈数不多于这个数，才逐圈比先走哪一圈。
MOST_ROUNDS = 256
# 各种费用各排几行，最多比多少种配法。超过的只能说没有比完。
MOST_MIXES = 100_000


def _orbits(axes: list, values: dict) -> list[tuple]:
    """各轴取值的全部组合，排成走到哪里都均衡的次序：每一步各轴一起换到下一个值，走完一圈再换一种错位。"""
    sizes = [len(values[axis]) for axis in axes]
    length, seen, rounds = math.lcm(*sizes), set(), []
    for start in itertools.product(*map(range, sizes)):
        if start not in seen:
            made = [tuple((at + step) % size for at, size in zip(start, sizes)) for step in range(length)]
            seen.update(made)
            rounds.append((made, {pair for row in made for pair in itertools.combinations(enumerate(row), 2)}))
    met: set = set()
    if len(rounds) <= MOST_ROUNDS:
        # 圈与圈之间先走两两搭配新得多的。
        left, rounds = rounds, []
        while left:
            best = max(range(len(left)), key=lambda i: (len(left[i][1] - met), -i))
            rounds.append(left.pop(best))
            met |= rounds[-1][1]
    return [tuple((axis, values[axis][at]) for axis, at in zip(axes, row)) for made, _ in rounds for row in made]


@dataclass
class Lane:
    """一项操作的全部取法，一次取一行。total 是可行的组合数，没有逐一核过的为空。

    shared 是各项操作一共把每个取值用了几次。几个方向共用一个变量时，靠它错开，不会各自的头一行都从同一处开始。
    """

    values: dict
    rules: Rules
    seed: int
    joints: tuple[tuple, ...] = ()
    total: int | None = None
    made: set = field(default_factory=set)
    drained: bool = False
    shared: Counter = field(default_factory=Counter)

    def __post_init__(self):
        # 同一个轴的各个取值按种子排，与声明次序无关。
        self.values = {axis: sorted(set(found), key=lambda value: digest([self.seed, axis, value])) for axis, found in sorted(self.values.items())}
        self.size = math.prod(map(len, self.values.values()))
        if self.size <= MOST_LISTED:
            self.total = sum(1 for _ in self._sweep())
        self.used, self.pairs, self.tuples = Counter(), set(), set()
        self.joints = tuple(sorted({tuple(axis for axis in sorted(joint) if len(self.values.get(axis, ())) > 1) for joint in self.joints}, key=lambda joint: (-len(joint), joint)))
        self.joints = tuple(joint for joint in self.joints if len(joint) > 1)
        first = next((joint for joint in self.joints if math.prod(len(self.values[axis]) for axis in joint) <= MOST_JOINT), ())
        self.keys, self.turn = _orbits(list(first), self.values) if first else [()], 0
        self.complete, self.rest = completer(self.values, self.rules), None

    def _sweep(self):
        for made in itertools.product(*self.values.values()):
            row = tuple(zip(self.values, made))
            if not self.rules.broken(held(row)):
                yield row

    def _prefer(self, axis, row: dict) -> list:
        """这个轴先试哪个值：用得最少的在前，同样少的先补没见过的联合，再补没见过的两两搭配，然后让别的操作用得少的在前，最后错开。"""
        order = self.values[axis]
        shift = len(self.made) + len(self.made) // len(order)

        def worth(at: int) -> tuple:
            item = axis, order[at]
            fresh = sum(
                tuple((other, {**row, axis: order[at]}[other]) for other in joint) not in self.tuples
                for joint in self.joints if axis in joint and all(other == axis or other in row for other in joint))
            return self.used[item], -fresh, -sum(_pair(item, other) not in self.pairs for other in row.items()), self.shared[item], (at - shift) % len(order)
        return [order[at] for at in sorted(range(len(order)), key=worth)]

    def fits(self, asked) -> bool:
        """点名的状态有没有做得成的取法。只试，不取走。"""
        fixed = {("s", name): value for name, value in asked}
        return set(fixed) <= set(self.values) and self.complete(self._prefer, fixed) is not None

    def take(self, asked=()) -> Row | None:
        """再取一行没有取过的。asked 是点名的状态。取不出就为空。只给问题、不变任何变量的操作，取到的是一行空的，也算一行。"""
        fixed = {("s", name): value for name, value in asked}
        if not set(fixed) <= set(self.values):
            return None
        for step in range(2 * len(self.keys)) if not self.drained else ():
            turn, key = self.turn + step, self.keys[(self.turn + step) % len(self.keys)]
            # 头一轮里，点名的任务已经占去的那几种不再重复。
            if turn < len(self.keys) and key in self.tuples:
                continue
            key = dict(key)
            if any(key.get(axis, value) != value for axis, value in fixed.items()):
                continue
            if (row := self.complete(self._prefer, {**key, **fixed}, self.made)) is not None:
                self.turn += 0 if asked else step + 1
                return self._taken(row)
        self.drained = self.drained or not asked
        if self.size > MOST_SWEPT:
            return None
        if self.rest is None:
            self.rest = sorted(self._sweep(), key=lambda row: digest([self.seed, row]))
            self.total = len(self.rest)
        return next((self._taken(row) for row in self.rest if row not in self.made and set(asked) <= held(row)), None)

    def _taken(self, row: Row) -> Row:
        self.made.add(row)
        self.used.update(row)
        self.shared.update(row)
        self.pairs.update(itertools.combinations(row, 2))
        self.tuples |= marks(row, self.joints)
        return row


def _pair(one, two) -> tuple:
    return (one, two) if one < two else (two, one)


def marks(row: Row, joints) -> set[tuple]:
    """这一行做到的各种关键联合。"""
    have = dict(row)
    return {tuple((axis, have[axis]) for axis in joint) for joint in joints if all(axis in have for axis in joint)}


@dataclass(frozen=True)
class Mark:
    """排先后时一行只看这几样：哪项操作的、各轴取值、各种关键联合。取值和联合都带着是哪项操作的，各项操作各算各的。"""

    at: int
    lane: int
    values: frozenset
    joints: frozenset


def stops(rows: list[Mark], size: int = STAGE) -> tuple[Stop, ...]:
    """每个可以停下的位置累计做到多少。"""
    axes, lanes, pairs, joints, found = {}, Counter(), set(), set(), []
    for row in rows:
        lanes[row.lane] = 0
        for lane, (axis, value) in row.values:
            axes.setdefault((lane, axis), Counter())[value] = 0
    axes = {axis: used for axis, used in axes.items() if len(used) > 1}

    def apart(used) -> int:
        return max(used.values()) - min(used.values())
    for start in range(0, len(rows), size):
        before = len(joints)
        for row in rows[start:start + size]:
            lanes[row.lane] += 1
            for lane, (axis, value) in row.values:
                if (lane, axis) in axes:
                    axes[lane, axis][value] += 1
            pairs.update(itertools.combinations(sorted(row.values), 2))
            joints |= row.joints
        found.append(Stop(
            min(start + size, len(rows)), sum(1 for used in axes.values() for count in used.values() if count), len(pairs), len(joints), len(joints) - before,
            max(map(apart, axes.values()), default=0), apart(lanes)))
    return tuple(found)


def better(one: tuple[Stop, ...], two: tuple[Stop, ...]) -> bool:
    """one 的次序比 two 的好：各项操作之间不更偏，关键联合在每个可停的位置都不少，至少一处更多。

    联合处处一样的，再看单项取值和均衡：都不差、至少一处更好才算。
    """
    if any(a.apart > b.apart or a.joints < b.joints for a, b in zip(one, two)):
        return False
    if any(a.joints > b.joints for a, b in zip(one, two)):
        return True
    even = [pair for a, b in zip(one, two) for pair in ((a.values, b.values), (-a.uneven, -b.uneven))]
    return all(a >= b for a, b in even) and any(a > b for a, b in even)


def rearranged(rows: list[Mark], first: int = 0) -> list[Mark]:
    """只换先后，不换内容：开头 first 行不动。其余各项操作轮着来，每一步先挑补得上新联合的，再挑用得最少的取值。"""
    fresh, used, holders = [len(row.joints) for row in rows], [0] * len(rows), {}
    lanes, left = Counter(dict.fromkeys(sorted({row.lane for row in rows}), 0)), {}
    for at, row in enumerate(rows):
        for item in (*row.values, *(("joint", joint) for joint in row.joints)):
            holders.setdefault(item, []).append(at)
        left.setdefault(row.lane, {})[at] = None
    whole, seen, out = {lane: len(mine) for lane, mine in left.items()}, set(), []
    while any(left.values()):
        if len(out) < first:
            at = len(out)
        else:
            lane = min((lane for lane, mine in left.items() if mine), key=lambda lane: (lanes[lane], -whole[lane], lane))
            at = min(left[lane], key=lambda at: (-fresh[at], used[at], at))
        row = rows[at]
        del left[row.lane][at]
        out.append(row)
        lanes[row.lane] += 1
        # 只改受影响的各行，不必每一步把余下的重算一遍。
        for item in row.values:
            for other in holders[item]:
                used[other] += 1
        for joint in row.joints - seen:
            for other in holders["joint", joint]:
                fresh[other] -= 1
        seen |= row.joints
    return out


def settle(proposed: list[Mark], first: int = 0) -> tuple[list[Mark], str]:
    """打算用的次序和照同一批行重排的次序，在每个可停的位置比一遍，重排的确实更好才换。返回次序和怎样来的。"""
    other = rearranged(proposed, first)
    mine, theirs = stops(proposed), stops(other)
    if not better(theirs, mine):
        return proposed, f"各项操作轮流，关键联合按错位轮换。和同一批行的重排次序在 {len(mine)} 个可停位置逐一比过，没有更好，照用"
    where = next(a.end for a, b in zip(theirs, mine) if (a.joints, a.values, -a.uneven) != (b.joints, b.values, -b.uneven))
    return other, f"原来的次序从第 {where} 行起有可避免的重复或偏斜，封存前已换成重排的次序，任务一项没有换"


# ---- 用矩阵排出整程的行 ----


@dataclass
class Way:
    """一项可以派发的操作，和它的取法。"""

    direction: Direction
    use: OperatorUse
    lane: Lane


@dataclass(frozen=True)
class Laid:
    """tasks 按封存的先后排好，first 是开头有几行必保。unmet 是没有一行能算数的必保任务。possible 是可行的不同命题有几个，没有逐一核过的为空。

    lanes 是各项操作的样子和各有几种取法，次序与 marks 里的 lane 相同，只用来看一行要用多少、还能排几行。
    """

    tasks: tuple[TaskSpec, ...]
    marks: dict[str, Mark]
    first: int
    unmet: tuple[RequiredTask, ...]
    joints: tuple[str, ...]
    possible: int | None
    order: str
    lanes: tuple[tuple[TaskSpec, int | None], ...] = ()

    def reached(self, tasks) -> tuple[Stop, ...]:
        """只做这几项时，每个可停的位置做到多少。开放发现的不计。"""
        return stops([self.marks[task.id] for task in tasks if task.id in self.marks])


def ways(spec: SearchSpec, matrix, answers, order, kept=frozenset()) -> list[Way]:
    """这次可以派发的各项操作。要先解除前提、前提还没有确认的不在其中，会改动 kept 里已锁定关系的也不在。"""
    found, shared = [], Counter()
    for direction in sorted(matrix.directions, key=lambda item: (item.priority, order.index(item.id))):
        for use in sorted(direction.operators, key=canonical):
            if use.opens and why_closed(spec, matrix.defaults[use.opens], answers) or kept & {direction.relation, *use.links}:
                continue
            mine = {("s", name) for name in use.varies}
            joints = tuple(joint for link in use.links if len(joint := tuple(axis for axis in sorted(mine) if axis[1] in matrix.relations[link].dimensions)) > 1)
            found.append(Way(direction, use, Lane(axes(matrix, use), matrix.rules_for(use), spec.seed, joints, shared=shared)))
    return found


def lay(spec: SearchSpec, matrix, answers, order, opens=(), kept=frozenset(), quota: tuple[int, ...] | None = None, avoid=frozenset()) -> Laid:
    """排出整程的行：必保任务各占一行在最前，其余各方向轮流、方向内各项操作轮流，直到够数或造不出新的。开放发现放在第一批末尾。

    avoid 是做过的和别处占着的，照样轮到，但不占一行，新的接着往后排。kept 是已锁定的关系，会改动它们的操作不用。
    quota 写明必保以外各项操作各排几行，见 mixed。没有写就轮着来，不看费用。
    """
    able, found, marks_ = ways(spec, matrix, answers, order, kept), {}, {}

    def take(at: int, asked=(), aim=None) -> bool:
        way = able[at]
        while (row := way.lane.take(asked)) is not None:
            task = written(spec, matrix, way.direction, way.use, row)
            if task.id in avoid:
                continue
            if task.id in found and aim and aim not in found[task.id].fills:
                # 分别点名、想要的作用不同，做法相同的，各算一项，各有编号。
                task = replace(task, id=number(task, parted=True))
            if task.id not in found:
                found[task.id] = task
                marks_[task.id] = Mark(len(marks_), at, frozenset((at, item) for item in row if len(way.lane.values[item[0]]) > 1), frozenset((at, item) for item in marks(row, way.lane.joints)))
                return True
        return False
    named = {i: tuple((c.dimension, c.state) for c in item.states) for i, item in enumerate(spec.required)}
    fit = [[at for at, way in enumerate(able) if way.direction.id == item.direction and item.operator in (None, way.use.op) and (item.aim is None or item.aim in way.use.fills)
            and way.lane.fits(named[i])] for i, item in enumerate(spec.required)]
    # 先给各项配好由哪项操作做，取法少的操作不会被别的占掉。点名状态多的先取。
    given = match([[(at, turn) for turn in range(len(spec.required)) for at in options if able[at].lane.total is None or turn < able[at].lane.total] for options in fit])
    whose = {i: at for (at, _), i in given.items()}
    unmet = [item for i, item in enumerate(spec.required) if i not in whose]
    for i in sorted(whose, key=lambda i: (-len(named[i]), i)):
        if not take(whose[i], named[i], spec.required[i].aim) and not any(take(at, named[i], spec.required[i].aim) for at in fit[i]):
            unmet.append(spec.required[i])
    first, whole = len(found), max(spec.opportunities - len(opens), 0)
    groups, owing = [[at for at, _ in mine] for _, mine in itertools.groupby(enumerate(able), key=lambda item: item[1].direction.id)], list(quota or ())
    while groups and len(found) < whole:
        for mine in list(groups):
            while mine and len(found) < whole:
                if (quota is None or owing[mine[0]] > 0) and take(mine[0]):
                    if quota is not None:
                        owing[mine[0]] -= 1
                    mine.append(mine.pop(0))
                    break
                mine.pop(0)
        groups = [mine for mine in groups if mine]
    tasks = list(found.values())
    ranked, why = settle(list(marks_.values()), first)
    tasks = [tasks[mark.at] for mark in ranked]
    at = max(min(STAGE - len(opens), len(tasks)), first)
    totals = [way.lane.total for way in able]
    return Laid(
        (*tasks[:at], *opens, *tasks[at:]), marks_, first, tuple(unmet),
        tuple(f"{way.direction.id} 的 {way.use.op}：{'、'.join(name for _, name in joint)}" for way in able for joint in way.lane.joints),
        None if None in totals else sum(totals), why, tuple((written(spec, matrix, way.direction, way.use, ()), way.lane.total) for way in able))


@dataclass(frozen=True)
class Kind:
    """费用和份数都一样的几项操作。cost 按同一次序写各样资源，room 是最多还能排几行，least 是为了每个方向都有，至少几行，usual 是不看费用时排了几行。"""

    cost: tuple[int, ...]
    worth: int
    outputs: int
    room: int
    least: int = 0
    usual: int = 0


def mixed(kinds: list[Kind], rows: int, left: tuple[int, ...], outputs: int, enough: int | None) -> tuple[tuple[int, ...] | None, bool]:
    """各类各排几行：先求做得最多（够 enough 就行），再求离不看费用时的配法最近。返回（各类几行，是不是全都比过）。凑不出一种守得住 least 的，为空。

    kinds 至少两类。先算出至少要空几行，从那里往上找。最后两类不逐一试，由各样限额直接算出能取的一段，所以只有两三种费用时，几千行也一次算清。
    """
    limits, use = (*left, outputs), [(*kind.cost, kind.outputs) for kind in kinds]
    best, tried, a, b = None, 0, len(kinds) - 2, len(kinds) - 1

    def score(made: tuple[int, ...]) -> tuple:
        done = sum(count * kind.worth for count, kind in zip(made, kinds))
        return done if enough is None else min(done, enough), -sum(abs(count - kind.usual) for count, kind in zip(made, kinds)), made

    def cheapest(at: int) -> int:
        """只看一样限额、从最省的排起，最多排得下几行。"""
        room, count = limits[at], 0
        for cost, kind in sorted(zip((one[at] for one in use), kinds), key=lambda item: item[0]):
            more = min(kind.room, room // cost) if cost else kind.room
            room, count = room - more * cost, count + more
        return count

    def ends(head: tuple[int, ...], rest: int):
        """前面几类定了，最后两类能取的一段里值得比的几处：最好的不是在两头，就在够数或等于原来配法的那一处。"""
        low, high = max(kinds[a].least, rest - kinds[b].room), min(kinds[a].room, rest - kinds[b].least)
        for at, limit in enumerate(limits):
            free, slope = limit - sum(count * cost[at] for count, cost in zip(head, use)) - rest * use[b][at], use[a][at] - use[b][at]
            if slope > 0:
                high = min(high, free // slope)
            elif slope < 0:
                low = max(low, -(free // -slope))
            elif free < 0:
                return
        if low > high:
            return
        spots = {low, high, kinds[a].usual, rest - kinds[b].usual}
        if enough is not None and (gain := kinds[a].worth - kinds[b].worth):
            need = enough - sum(count * kind.worth for count, kind in zip(head, kinds)) - rest * kinds[b].worth
            spots |= {need // gain, -(-need // gain)}
        yield from ((*head, x, rest - x) for x in {min(max(spot, low), high) for spot in spots})

    def heads(at: int, count: int):
        if at == a:
            yield ()
            return
        for n in range(kinds[at].least, min(kinds[at].room, count) + 1):
            yield from ((n, *more) for more in heads(at + 1, count - n))
    for full in range(min(rows, *map(cheapest, range(len(limits)))), -1, -1):
        if best and (enough is not None and best[0] >= enough or full * max(kind.worth for kind in kinds) <= best[0]):
            break
        for head in heads(0, full):
            tried += 1
            if tried > MOST_MIXES:
                return best and best[2], False
            for made in ends(head, full - sum(head)):
                best = max(filter(None, (best, score(made))))
    return best and best[2], True
