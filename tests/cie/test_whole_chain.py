"""同样的约束和机会，四类方向走同一条链：做法相近的常规方向、有依据的联合方向、解除共同前提的方向、有潜力但待证的方向。

独立列出全部合法组合，按既定规则找出最好的，再看归并、备选截断、择优之后剩下的是不是一样好。拿掉专业依据，新奇本身不加分。"""

import itertools
import unittest

from support import direction, permutations, solve, vary

PLAIN, JOINT, FREED, HUNCH = "plain", "joint", "freed", "hunch"
HABIT = {"id": "habit", "text": "多数人都会这样做", "source": "template", "directions": [FREED]}
WAYS = [f"第{n}种" for n in range(6)]


def ways(**changes):
    """常规方向只有六种相近的写法，靠的是同一种机制。其余三类各一种，机制各不相同。changes 改其中一类的写法。"""
    made = {
        PLAIN: vary("照常规换一处", mechanism="遮", parameters={"viewpoint": WAYS}), JOINT: vary("几处一起变", mechanism="连", links=[f"r_{PLAIN}", f"r_{HUNCH}"]),
        FREED: {"op": "Relax", "text": "不再默认这样做", "scope": "整身", "opens": "habit", "mechanism": "放"}, HUNCH: vary("还没有人证实过", mechanism="翻")}
    return [direction(name, {**use, **changes.get(name, {})}) for name, use in made.items()]


def judged(answer):
    need, = solve(ways(), {}, defaults=[HABIT], opportunities=1).needs
    return [{"question_id": need.id, "answer": answer, "by": "主责", "basis": "看过委托"}]


def ran(count, room=12, answer="confirmed", order=None, seed=0, **changes):
    given = ways(**changes)
    return solve([given[n] for n in order] if order else given, {}, judged(answer), [HABIT], opportunities=count, max_candidates=room, seed=seed)


def worth(rows):
    """按既定规则，一组任务依次比什么：解除了几个已核实的前提、顾到几个方向、有几种机制。rows 是（方向，机制）。"""
    return FREED in {name for name, _ in rows}, len({name for name, _ in rows}), len({kind for _, kind in rows})


def picked(result):
    tasks = {task.id: task for task in result.plan.tasks}
    return [(tasks[row.task_id].direction, tasks[row.task_id].mechanism) for row in result.plan.rows]


class ChainTest(unittest.TestCase):
    ROWS = [*[(PLAIN, "遮")] * len(WAYS), (JOINT, "连"), (FREED, "放"), (HUNCH, "翻")]

    def test_nothing_better_is_lost_on_the_way(self):
        """每种机会数、每种备选上限、每种书写次序和几个种子：选出来的都与全部列出时最好的一样好。"""
        for count in (1, 2, 3, 4):
            best = max(worth(rows) for rows in itertools.combinations(self.ROWS, count))
            for room, seed in itertools.product((max(count, 4), 5, 12), range(2)):
                for order in permutations(range(4)):
                    with self.subTest(count=count, room=room, seed=seed, order=order):
                        self.assertEqual(worth(picked(ran(count, room, seed=seed, order=order))), best)

    def test_six_near_versions_do_not_buy_more_chances(self):
        """常规方向写得再多，也只算一个方向一种机制，挤不掉另外三类。同样的写法写六遍，备选里只留一个。"""
        self.assertEqual({name for name, _ in picked(ran(4))}, {PLAIN, JOINT, FREED, HUNCH})
        same = ran(4, **{PLAIN: {"parameters": {"viewpoint": [WAYS[0]] * 6}}}).plan
        self.assertEqual(sum(task.direction == PLAIN for task in same.tasks), 1)

    def test_what_is_cut_from_the_list_is_said(self):
        plan = ran(4, 5).plan
        self.assertEqual((len(plan.tasks), plan.truncated), (5, 4))
        self.assertEqual({task.direction for task in plan.tasks}, {PLAIN, JOINT, FREED, HUNCH}, "截掉的是相近的写法，不是唯一的那一类")

    def test_without_grounds_new_words_win_nothing(self):
        """主责没有核实的前提，不优先解除。待证方向换个新奇的说法，选中的次数不变。它没有机制依据时，也不因为写得不同就占先。"""
        for answer in ("rejected", "unknown"):
            self.assertNotIn(FREED, {name for name, _ in picked(ran(3, answer=answer))})

        def times(**changes):
            return sum(HUNCH in {name for name, _ in picked(ran(2, seed=seed, **changes))} for seed in range(12))
        usual = times()
        self.assertEqual(times(**{HUNCH: {"text": "前所未见的颠覆性突破"}}), usual)
        self.assertLessEqual(times(**{HUNCH: {"mechanism": None}}), usual)
        self.assertLess(usual, 12, "没有更高的依据，与别的方向轮流，不是次次都要")


if __name__ == "__main__":
    unittest.main()
