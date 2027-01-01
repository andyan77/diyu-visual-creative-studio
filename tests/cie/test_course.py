"""整程规划：机会多于一批时排出的行、先后和停在哪里都做到多少。预期由用例独立数出来，不取程序自己报的数。"""

import itertools
import sys
import time
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cie import course, plan  # noqa: E402
from contracts.codec import dump  # noqa: E402
from support import direction, matrix, spec, vary  # noqa: E402

AXES = [f"v{i}" for i in range(10)]
KEY = tuple(AXES[:3])


def space(sizes: dict, links=True, key=KEY, **extra):
    """一个方向，一项操作，一起变这几个变量。key 是另一项关系说的、要一起成立的几个。"""
    dimensions = [{"id": name, "type": "open", "states": [{"id": f"{name}s{n}", "text": f"{name} 第 {n} 种"} for n in range(size)]} for name, size in sizes.items()]
    relations = [{"id": "r", "dimensions": list(sizes), "observe": "看整体"}, {"id": "joint", "dimensions": list(key), "observe": "看几处一起"}]
    use = vary(varies=list(sizes), **({"links": ["joint"]} if links else {}), **extra)
    return matrix([direction("d", use, relation="r")], relations=relations, dimensions=dimensions)


def solve(given, count, resources=None, **changes):
    return plan(spec(given, opportunities=count, **changes), given, {}, resources or {"calls": 10**6, "images": 10**6})


def rows(result):
    tasks = {task.id: task for task in result.plan.tasks}
    return [{item.dimension: item.state for item in tasks[row.task_id].states} for row in result.plan.rows]


def joined(made, key=KEY):
    """做到每一批末尾，一共见过几种关键联合。"""
    return [len({tuple(row[name] for name in key) for row in made[:end]}) for end in range(16, len(made) + 1, 16)]


def even(made, name):
    count = Counter(row[name] for row in made)
    return min(count.values()), max(count.values())


class WholeTest(unittest.TestCase):
    """十个变量各八种，前三个有依据要一起看。"""

    def assert_whole(self, made, count):
        self.assertEqual(len({tuple(sorted(row.items())) for row in made}), count, "没有重样的")
        for name in AXES:
            self.assertEqual(even(made, name), (count // 8, count // 8), name)
        self.assertEqual(len({pair for row in made for pair in itertools.combinations(sorted(row.items()), 2)}), 45 * 64)
        triples = Counter(tuple(row[name] for name in KEY) for row in made)
        self.assertEqual((len(triples), min(triples.values()), max(triples.values())), (512, count // 512, -(-count // 512)))

    def assert_prefixes(self, made):
        seen = joined(made)
        self.assertEqual(seen, [min(16 * n, 512) for n in range(1, len(seen) + 1)])
        for start in range(0, len(made) - 15, 16):
            for name in AXES:
                self.assertEqual(even(made[start:start + 16], name), (2, 2), (start, name))

    def test_a_thousand_and_two_thousand(self):
        for count in (1000, 2000):
            with self.subTest(count):
                begun = time.perf_counter()
                result = solve(space(dict.fromkeys(AXES, 8)), count)
                self.assertLess(time.perf_counter() - begun, 20)
                made = rows(result)
                self.assert_whole(made, count)
                self.assert_prefixes(made)
                stops = result.plan.course.stops
                self.assertEqual([item.joints for item in stops[: count // 16]], joined(made), "报的数和数出来的一样")
                self.assertEqual([item.end for item in stops], [*range(16, count, 16), count])

    def test_bad_orders_of_the_same_rows_are_mended_before_sealing(self):
        """同一批行，几种能走通却会白重复或偏斜的先后：交给封存前的那一步，每个可停的位置都要恢复。"""
        def blocks(count):
            starts = {1000: (1, 513, 65, 577), 2000: (1, 513, 1025, 1537)}[count]
            head = [at for start in starts for at in range(start - 1, start + 63)]
            return [*head, *(at for at in range(count) if at not in set(head))]

        def bunched(marks):
            return sorted(range(len(marks)), key=lambda at: (min(item for _, item in marks[at].values), at))

        def repeated(marks):
            """前几批反复用同样的关键联合。"""
            groups = {}
            for at, mark in enumerate(marks):
                groups.setdefault(mark.joints, []).append(at)
            return [at for mine in groups.values() for at in mine]
        real = course.settle
        for count, name, order in (
                (1000, "中段停滞", lambda marks: blocks(1000)), (2000, "中段停滞", lambda marks: blocks(2000)), (1000, "按第一个变量聚在一起", bunched),
                (2000, "同样的联合排在一起", repeated)):
            with self.subTest(count=count, order=name):
                bad = []

                def shuffled(marks, first=0, order=order, bad=bad):
                    bad += [marks[at] for at in order(marks)]
                    return real(bad, first)
                with mock.patch.object(course, "settle", shuffled):
                    result = solve(space(dict.fromkeys(AXES, 8)), count)
                self.assertNotEqual([item.joints for item in course.stops(bad)], [min(16 * n, 512) for n in range(1, -(-count // 16) + 1)] if name != "按第一个变量聚在一起" else None)
                made = rows(result)
                self.assert_whole(made, count)
                self.assert_prefixes(made)
                self.assertIn("封存前已换成重排的次序", result.plan.course.order)

    def test_a_tied_axis_shows_in_the_count(self):
        """第三个变量跟着前两个走：单项、两两都齐，三个一起只有 64 种。要数得出来，不能只看前两样。"""
        made = [course.Mark(at, 0, frozenset((0, (("s", KEY[n]), str(value))) for n, value in enumerate(row)), frozenset([(0, row)]))
                for at, row in enumerate((a, b, (a + b) % 8) for a in range(8) for b in range(8))]
        found = course.stops(made)[-1]
        self.assertEqual((found.values, found.pairs, found.joints), (24, 3 * 64, 64))

    def test_never_fewer_joints_than_a_plain_rotation(self):
        """取值个数参差时，每个可停的位置见过的关键联合不少于最简单的轮换。"""
        sizes = {name: size for name, size in zip(AXES, (3, 4, 5, 2, 6, 3, 2, 4, 5, 3))}
        made = rows(solve(space(sizes), 200))
        plain = [{name: f"{name}s{at % size}" for name, size in sizes.items()} for at in range(200)]
        for mine, theirs in zip(joined(made), joined(plain)):
            self.assertGreaterEqual(mine, theirs)
        self.assertEqual(joined(made)[3], 60, "三个变量一共 60 种，60 行以内就都见过")
        for name in sizes:
            low, high = even(made, name)
            self.assertLessEqual(high - low, 1, name)

    def test_the_same_whatever_the_order_of_writing(self):
        given = space(dict.fromkeys(AXES[:5], 4))
        turned = {**given, "dimensions": [{**item, "states": item["states"][::-1]} for item in given["dimensions"][::-1]]}
        one, two = rows(solve(given, 100)), rows(solve(turned, 100))
        self.assertEqual(one, two)
        self.assertEqual(dump(solve(given, 100)), dump(solve(given, 100)))


class LimitTest(unittest.TestCase):
    """小到能逐一数的，和独立数出来的真值比。"""

    def tight(self):
        given = space({"a": 3, "b": 3, "c": 4}, key=("a", "b"))
        given["conflicts"] = [{"states": [{"dimension": "a", "state": "as0"}, {"dimension": "b", "state": "bs1"}], "reason": "实物做不到"}]
        given["conditions"] = [{"state": {"dimension": "c", "state": "cs3"}, "needs": {"dimension": "a", "state": "as2"}, "reason": "先要有它"}]
        real = {(a, b, c) for a in range(3) for b in range(3) for c in range(4) if not (a == 0 and b == 1) and not (c == 3 and a != 2)}
        return given, {(f"as{a}", f"bs{b}", f"cs{c}") for a, b, c in real}

    def test_every_workable_one_is_found_and_no_more_is_claimed(self):
        given, real = self.tight()
        result = solve(given, len(real))
        self.assertEqual({(row["a"], row["b"], row["c"]) for row in rows(result)}, real)
        self.assertEqual(result.plan.course.possible, len(real))
        more = solve(given, len(real) + 5)
        self.assertEqual(len(more.plan.rows), len(real))
        self.assertIn(f"差 5 项：可行的不同命题一共 {len(real)} 个", more.plan.unplanned[0])

    def test_every_joint_that_can_stand_is_met_first(self):
        given, real = self.tight()
        made = rows(solve(given, 17))
        self.assertEqual(len({(row["a"], row["b"]) for row in made[:16]}), 8, "九种里有一种做不到，其余八种第一批都见过")

    def test_required_ones_come_first_each_with_its_own_row(self):
        given, _ = self.tight()
        need = [{"direction": "d", "operator": None, "states": [{"dimension": "c", "state": "cs3"}, {"dimension": "b", "state": f"bs{n}"}]} for n in range(3)]
        made = rows(solve(given, 20, required=need))
        self.assertEqual([(row["a"], row["c"]) for row in made[:3]], [("as2", "cs3")] * 3)
        self.assertEqual({row["b"] for row in made[:3]}, {"bs0", "bs1", "bs2"})

    def test_a_required_one_that_cannot_stand_stops_or_is_told(self):
        given, _ = self.tight()
        need = [{"direction": "d", "operator": None, "states": [{"dimension": "a", "state": "as0"}, {"dimension": "b", "state": "bs1"}]}]
        self.assertEqual(solve(given, 20, required=need).status, "GAP")
        found = solve(given, 20, required=need, separate=True)
        self.assertEqual((found.status, len(found.plan.rows)), ("OK", 20))
        self.assertIn("实物做不到", found.plan.unplanned[0])

    def test_directions_take_turns(self):
        """一个方向取法很少，另一个很多：少的先做完，不重样凑数，机会全给还有得做的。"""
        dimensions = [{"id": name, "type": "open", "states": [{"id": f"{name}{n}", "text": f"{name} {n}"} for n in range(size)]} for name, size in (("few", 3), ("many", 90))]
        given = matrix(
            [direction("x", vary(varies=["few"])), direction("y", vary(varies=["many"]))], dimensions=dimensions,
            relations=[{"id": "r_x", "dimensions": ["few"], "observe": "看"}, {"id": "r_y", "dimensions": ["many"], "observe": "看"}])
        found = solve(given, 60)
        kinds = [next(iter(row)) for row in rows(found)]
        self.assertEqual((kinds[:6].count("few"), kinds.count("few"), len(kinds)), (3, 3, 60))
        self.assertEqual(found.plan.course.possible, 93)

    def test_a_shared_variable_is_not_started_from_the_same_place(self):
        """十二个方向共用一个变量，各自还有一个自己的：先走的一轮不能都从同一个取值开始，方向之内也仍然均衡。"""
        dimensions = [{"id": name, "type": "open", "states": [{"id": f"{name}-{n}", "text": f"{name} {n}"} for n in range(size)]} for name, size in (("way_in", 6), *((f"own{i}", 2) for i in range(12)))]
        given = matrix(
            [direction(f"d{i}", vary(varies=["way_in", f"own{i}"])) for i in range(12)], dimensions=dimensions,
            relations=[{"id": f"r_d{i}", "dimensions": ["way_in", f"own{i}"], "observe": "看"} for i in range(12)])
        made = rows(solve(given, 48))
        self.assertEqual(even(made[:12], "way_in"), (2, 2))
        self.assertEqual(even(made, "way_in"), (8, 8))
        for i in range(12):
            mine = [row for row in made if f"own{i}" in row]
            self.assertEqual((len(mine), len({row["way_in"] for row in mine}), even(mine, f"own{i}")), (4, 4, (2, 2)))

    def test_a_bare_question_gets_its_one_row(self):
        """只给问题、不变任何变量的操作也派得出去，正好一行，不因没有变量被漏掉，也不重复占机会。"""
        given = space(dict.fromkeys(AXES[:4], 5))
        given["search_directions"][0]["operators"].append({"op": "Reframe", "text": "换个角度看", "scope": "整身"})
        found = solve(given, 40)
        tasks = {task.id: task.operator for task in found.plan.tasks}
        self.assertEqual(Counter(tasks[row.task_id] for row in found.plan.rows), {"Vary": 39, "Reframe": 1})
        self.assertIn("Reframe", [tasks[row.task_id] for row in found.plan.rows[:2]])

    def test_open_discovery_ends_the_first_batch(self):
        given = space(dict.fromkeys(AXES[:4], 5))
        found = solve(given, 40, discovery=1)
        self.assertEqual([row.opportunity for row in found.plan.rows if next(task for task in found.plan.tasks if task.id == row.task_id).direction == "open"], ["o16"])
        self.assertEqual(len(found.plan.rows), 40)


class GoalTest(unittest.TestCase):
    """用户只说要交付几套。"""

    def ask(self, count, rule, chances, resources=None, sizes=None, **changes):
        given = space(sizes or dict.fromkeys(AXES, 8))
        return solve(given, chances, resources, goal={"count": count, "rule": rule, "quote": None}, **changes)

    def test_the_count_changes_the_whole_plan(self):
        for count in (100, 1000, 2000):
            for rule in ("exact", "least", "most"):
                self.assertEqual(len(self.ask(count, rule, count).plan.rows), count)

    def test_short_of_an_exact_count_nothing_is_planned_unless_allowed(self):
        for rule in ("exact", "least"):
            found = self.ask(1000, rule, 1000, {"calls": 999})
            self.assertEqual((found.status, found.plan), ("GAP", None))
            self.assertIn("这次最多凑得出 999 套，差 1 套：calls 需要 1000，可用 999", found.reasons[0])
            self.assertIn("先不派发，不花额度", found.reasons[1])
            part = self.ask(1000, rule, 1000, {"calls": 999}, separate=True)
            self.assertEqual(len(part.plan.rows), 999)
            self.assertIn("差 1 套", part.plan.unplanned[0])

    def test_a_space_too_small_says_how_many_there_are(self):
        found = self.ask(100, "exact", 100, sizes={"v0": 3, "v1": 4, "v2": 5})
        self.assertIn("最多凑得出 60 套，差 40 套：可行的不同命题一共 60 个", found.reasons[0])

    def test_about_takes_whole_batches_and_most_never_goes_over(self):
        self.assertEqual(len(self.ask(1000, "about", 1008).plan.rows), 1008)
        self.assertEqual(len(self.ask(1000, "about", 1008, {"calls": 1003}).plan.rows), 992, "紧挨着的下面一档")
        self.assertEqual(self.ask(1000, "about", 1008, {"calls": 900}).status, "GAP")
        self.assertEqual(len(self.ask(1000, "most", 1008, {"calls": 900}).plan.rows), 900)
        self.assertEqual(len(self.ask(1000, "most", 1008).plan.rows), 1000)

    def test_a_small_count_is_checked_too(self):
        found = self.ask(9, "exact", 8, sizes={"v0": 3, "v1": 4, "v2": 5})
        self.assertEqual(found.status, "GAP")
        self.assertIn("差 1 套", found.reasons[0])
        self.assertEqual(self.ask(8, "exact", 8, sizes={"v0": 3, "v1": 4, "v2": 5}).status, "OK")

    def test_reassigning_is_refused_beyond_one_batch(self):
        found = self.ask(20, "exact", 20, mode="FEEDBACK_REASSIGN", wanted=[], wait_s=9)
        self.assertEqual(found.status, "INVALID_INPUT")


if __name__ == "__main__":
    unittest.main()
