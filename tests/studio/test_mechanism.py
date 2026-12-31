"""机制的可比分类从正常入口交到计算：适配方按专业原句分类，使用表、矩阵和选行一路照用，目标机制照旧只交给创作者。"""

import unittest

from packing import PackingCase, Scribe

ALIKE = "转开口与挪外袋都是缩短伸手的路，换哪个都是少走一段。"
APART = "加独立层是另一回事，靠隔开湿物，不靠省路。"
MATERIAL = f"""# 取用手册（样例）

F1 开口可以朝上，也可以转向身侧。
F2 外袋可以挂在正面，也可以挪到肩带。
F3 可以不分层，也可以加一个独立层。

{ALIKE}
{APART}
"""
# 方向 → 变量、两种状态、目标机制。
WAYS = {
    "turn": ("face", ("开口朝上", "开口转向身侧"), "把开口转到手边"), "shift": ("pocket", ("外袋在正面", "外袋在肩带"), "把常用的挪到手边"),
    "layer": ("layer", ("不分层", "加一个独立层"), "湿的单独待着")}
KINDS = [{"id": "nearer", "text": "缩短伸手的路", "quote": ALIKE}, {"id": "apart", "text": "隔开湿物", "quote": APART}]
RIGHT = {"turn": "nearer", "shift": "nearer", "layer": "apart"}


class MechanismCase(PackingCase):
    """三个同级方向各一项变化、两个状态。种子 1，两次机会，各出一份，不另留开放发现。"""

    def setUp(self):
        super().setUp()
        self.material = {"name": "取用手册", "version": "1", "text": MATERIAL}
        self.commission = {
            **self.commission, "text": "为一只双肩包给出两种不同的改法，不要另外购置配件。", "opportunities": 2, "max_outputs": 2, "max_candidates": 12, "discovery": 0, "seed": 1}
        Scribe.script.update(
            inventory=[{"entries": [{"id": f"F{n}", "name": name, "start": n + 2, "end": n + 2} for n, name in enumerate(("开口", "外袋", "独立层"), 1)]}],
            requirements=[{"requirements": [{"quote": "不要另外购置配件", "text": "不另外购置配件"}], "separate": "无", "unsure": []}], usage=[self.usage()])

    @staticmethod
    def usage(kinds=KINDS, given=RIGHT, goals=True):
        """使用表。given 是方向 → 归到哪一类，goals 为假时不写目标机制。"""
        return {
            "entries": [{"id": f"F{n}", "use": "open", "why": None} for n in (1, 2, 3)], "unused": [], "exclusive": [], "kinds": list(kinds),
            "variables": [
                {"id": name, "label": name, "basis": [f"F{n}"], "found": None, "states": [{"id": f"s{i}", "text": text} for i, text in enumerate(states)], "settled": None}
                for n, (name, states, _) in enumerate(WAYS.values(), 1)],
            "conflicts": [], "conditions": [], "views": [], "defaults": [],
            "relations": [{"id": f"r_{way}", "label": way, "dimensions": [name], "observe": f"方案里写明的{name}", "confirmed_by": "text", "views": [], "effects": [{"id": "kept", "text": "照原来的样子"}, {"id": "moved", "text": "换了位置或分层"}]}
                          for way, (name, _, _) in WAYS.items()],
            "directions": [{"id": way, "label": way, "relation": f"r_{way}", "priority": 1, "serves": [], "explore": "三处都值得试", "operators": [{
                "op": "Vary", "start": f"{name} 照原来", "varies": [name], "text": f"换一种 {name} 的安排", "scope": "包内外的位置", "links": [], "fills": [],
                **({"parameters": {"mechanism": [goal]}} if goals else {}), **({"mechanism": given[way]} if way in given else {})}]}
                for way, (name, _, goal) in WAYS.items()],
            "delivery": [{"id": "all", "label": "取用", "level": "L2", "relations": [f"r_{way}" for way in WAYS]}],
            "requirements": [{"id": "R1", "fixed": True, "required": [], "wanted": [], "open": None, "why": None}]}

    def ran(self, answer):
        """从 prepare 走到派发，产物一处不改。返回入选的方向和执行端实收的构思全文。"""
        Scribe.script["usage"] = [answer]
        done = self.made()
        ran = self.go(done)
        self.assertEqual(ran["status"], "OK", ran)
        ideas = [text for key, entry in self.executor.ledger().items() for text in entry["received"] if "每项写明 proposal" in text]
        return done, {row["direction"] for row in ran["plan"]["rows"]}, ideas


class MechanismTest(MechanismCase):
    def test_the_adapter_is_told_the_two_apart(self):
        """适配方实收的说明里，目标机制和可比分类各有各的用途和写法。"""
        self.made()
        text = next(text for step, text in Scribe.asked if step == "usage")
        self.assertIn('"mechanism" 目标机制', text)
        self.assertIn("kinds", text)
        self.assertIn("没有依据的不写", text)

    def test_the_class_reaches_the_choice_and_only_the_goal_reaches_the_creator(self):
        """两类各选一项。创作者只收到自己那项的目标机制，收不到分类。"""
        done, ways, ideas = self.ran(self.usage())
        self.assertIn("layer", ways)
        self.assertEqual(len(ways), 2)
        self.assertEqual({way["id"]: way["operators"][0]["mechanism"] for way in done["files"]["matrix"]["search_directions"]}, RIGHT)
        self.assertEqual(sorted(next(way for way, (_, _, goal) in WAYS.items() if goal in text) for text in ideas), sorted(ways))
        for text in ideas:
            self.assertFalse([word for word in ("nearer", "apart", "缩短伸手的路", "隔开湿物") if word in text])

    def test_without_a_class_nothing_is_made_up(self):
        """只写了目标机制，没有分类：照常排，不拿目标的字面去凑类别。"""
        _, ways, ideas = self.ran(self.usage((), {}))
        self.assertEqual((len(ways), len(ideas)), (2, 2))
        self.assertFalse(any(task["mechanism"] for task in self.sessions[-1].recorded("r1", "plan")["plan"]["tasks"] if task.get("mechanism")))

    def test_a_placeholder_or_an_unfounded_class_is_sent_back(self):
        """写“未知”占位、照抄目标当分类、引一句资料里没有的话，都退回再填一次，改对了才用。"""
        for name, bad in {
            "占位": self.usage(KINDS[:1], {**RIGHT, "layer": "未知"}), "照抄目标": self.usage((), {way: goal for way, (_, _, goal) in WAYS.items()}),
            "原文没有": self.usage([KINDS[0], {**KINDS[1], "quote": "独立层属于另一类"}]),
        }.items():
            with self.subTest(name):
                self.setUp()
                Scribe.script["usage"] = [bad, self.usage()]
                done = self.made()
                self.assertEqual(self.steps().count("usage"), 2)
                again = [text for step, text in Scribe.asked if step == "usage"][1]
                self.assertIn("可比分类", again.split("上一次的回答没有通过核对")[1])
                self.assertEqual({way["id"]: way["operators"][0]["mechanism"] for way in done["files"]["matrix"]["search_directions"]}, RIGHT)

    def test_the_other_side_checks_the_classes_too(self):
        """没有参与起草的一方也拿到分类和它引的原句，并且知道要查这一项。"""
        self.made()
        text = next(text for step, text in Scribe.asked if step == "space")
        self.assertIn(ALIKE, text.split("kinds：")[1].split("\n")[1])
        self.assertIn("归成一类", text)


if __name__ == "__main__":
    unittest.main()
