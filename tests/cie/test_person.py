"""人物需求对照：改的是职业的叫法，还是他真要做的事。叫法不多计方向，真要做的事进得了构造、改得了选行，也送得到创作者手里。"""

import copy
import unittest

from cie import brief, plan
from contracts.codec import dump, parse
from contracts.search import Matrix
from support import direction, matrix, spec, vary

SIZES = {"shoe": 3, "bag": 3, "layer": 3, "collar": 3}
WALK, FORMAL = ("bag", "layer", "shoe"), ("bag", "collar", "layer")
NEEDS = {
    "walk": (WALK, "看走了两小时以后，鞋、包和外层还一起成立吗"),
    "formal": (FORMAL, "看坐下来谈正事时，领口、外层和包一起说明了什么身份")}


class PersonTest(unittest.TestCase):
    def space(self, need=None, jobs=(("editor", "图书编辑", None),)):
        """同一件商品，四处可以变。need 是委托里真要做的那件事，专业资料说它靠哪几处一起成立。jobs 是职业的几种叫法。"""
        dimensions = [{"id": name, "type": "open", "states": [{"id": f"{name}{n}", "text": f"{name} 第 {n} 种"} for n in range(size)]} for name, size in SIZES.items()]
        dimensions.append({"id": "job", "type": "open", "states": [{"id": key, "text": text, **({"same_as": same} if same else {})} for key, text, same in jobs]})
        relations = [{"id": "whole", "dimensions": [*SIZES, "job"], "observe": "看整体"}]
        relations += [{"id": key, "dimensions": list(names), "observe": text} for key, (names, text) in NEEDS.items()]
        use = vary(varies=[*SIZES, "job"], **({"links": [need]} if need else {}))
        return matrix([direction("look", use, relation="whole")], relations=relations, dimensions=dimensions)

    def made(self, given, count=27):
        found = plan(spec(given, opportunities=count), given, {}, {"calls": 1000, "images": 1000})
        self.assertEqual(found.status, "OK", found.reasons)
        tasks = {task.id: task for task in found.plan.tasks}
        self.tasks = [tasks[row.task_id] for row in found.plan.rows]
        return [{item.dimension: item.state for item in task.states} for task in self.tasks]

    def seen(self, rows, names):
        """这几处一起，前后一共试过几种。"""
        return len({tuple(row[name] for name in names) for row in rows})

    def test_another_name_for_the_same_job_is_not_another_direction(self):
        """要做的事一样，只是换了叫法：可行的命题一个也不多，逐行也没有因此重样。"""
        one, two = self.space(), self.space(jobs=(("editor", "图书编辑", None), ("publisher", "出版人", "editor")))
        first, again = self.made(one, 81), self.made(two, 81)
        self.assertEqual((len(first), len(again)), (81, 81))
        self.assertEqual({tuple(row[name] for name in SIZES) for row in again}, {tuple(row[name] for name in SIZES) for row in first})
        more = plan(spec(two, opportunities=82), two, {}, {"calls": 1000, "images": 1000})
        self.assertEqual(len(more.plan.rows), 81, "换个叫法凑不出第 82 个")

    def test_what_the_person_really_does_changes_what_is_tried_and_told(self):
        """职业没有变，要做的事不同：各按那件事牵涉的几处一起试全，选出的行不同，创作者读到的要求也不同。另一件事没有提，就不冒出来。"""
        rows, told = {}, {}
        for need, (names, text) in NEEDS.items():
            rows[need] = self.made(self.space(need))
            self.assertEqual(self.seen(rows[need], names), 27, "牵涉的三处，27 种一起的取法都试到")
            told[need] = ["\n".join(brief(self.space(need), task)) for task in self.tasks]
            self.assertTrue(all(text in line for line in told[need]))
            other, = (item for key, (_, item) in NEEDS.items() if key != need)
            self.assertFalse(any(other in line for line in told[need]))
        self.assertLess(self.seen(rows["walk"], FORMAL), 27, "没有提的那件事，不会白占")
        self.assertLess(self.seen(rows["formal"], WALK), 27)
        self.assertNotEqual([tuple(sorted(row.items())) for row in rows["walk"]], [tuple(sorted(row.items())) for row in rows["formal"]])

    def test_taking_the_need_back_opens_it_again(self):
        """撤掉那件事，回到原来开放的样子，一行不差。没有写明穿的人是谁，也不替用户补一个。"""
        before = self.space()
        kept = dump(parse(Matrix, copy.deepcopy(before)))
        rows = self.made(before)
        self.made(self.space("walk"))
        self.assertEqual(self.made(self.space()), rows)
        self.assertEqual(dump(parse(Matrix, before)), kept)
        for task in self.tasks:
            text = "\n".join(brief(before, task))
            for word in ("走了两小时", "谈正事", "岁", "年龄", "必须是"):
                self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
