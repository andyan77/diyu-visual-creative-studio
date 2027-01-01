"""任务可以只给问题：不编起点、不点名变量，也从正常的 prepare 和 run 走得通，创作者照样拿得到应有的专业原文。"""

import unittest

from packing import MATERIAL, PackingCase, Scribe

ASK = "单手取出和放回，怎样不妨碍下一次取用"
SAME = "只用一只手拿进拿出，怎么做到不耽误下一回"
OTHER = "两个人轮流用这只包，怎样互不打乱"
LINES = MATERIAL.splitlines()
# 按资料独立判定：格局用得到开口、分格和内袋条件，用不到先后和承重的展开。
K1, K2, K3, K4 = (LINES[number] for number in (6, 7, 8, 9))


class QuestionTest(PackingCase):
    def ask(self, *operators, change=None):
        """在“格局”方向上加几个只给问题的操作，其余照旧。"""
        def add(found):
            found["directions"][1]["operators"] += [{"scope": "包内格局", "links": [], "fills": [], "start": None, "varies": [], **item} for item in operators]
            if change:
                change(found)
        Scribe.script["usage"], Scribe.asked = [self.changed("usage", add)], []
        self.commission["opportunities"] = 20
        return self.made()

    def sent(self, text):
        """创作者实际收到的正文。看图判断和适配的不算。"""
        return [body for _, body in self.texts() if f"本次任务：{text}" in body and "交给创作方的任务要求" not in body]

    def test_a_question_alone_is_planned_and_sent_with_its_sources(self):
        """只给问题的重构视角和迁移都派得出去。原文、限制和条件都在，没有替他选好的开口，也没有编出来的起点。"""
        done = self.ask({"op": "Reframe", "text": ASK}, {"op": "Transfer", "text": "从厨房的取放方式借一种原理来组织包内"})
        self.assertEqual(self.steps().count("usage"), 1, "一次就通过，不用为格式返工")
        self.go(done)
        for text in (ASK, "从厨房的取放方式借一种原理来组织包内"):
            body, = self.sent(text)
            for line in (K1, K2, K4, "这次只在这个范围里可用：只在用到可拆内袋时起作用", "“分格——一只可拆内袋”要先有“开口——整片前翻打开”",
                         "没有指定改哪个变量", "围绕的关系：格局", "这种操作要做到：", "必须保持：包本身不改动", "差别在这里观察：方案里写明的开口和分格"):
                self.assertEqual(body.count(line), 1, line)
            for line in (K3, "要变成：", "原来是：", "开口——从顶部打开", "分格——一整格", "None"):
                self.assertNotIn(line, body)

    def test_what_is_really_required_comes_back_with_its_terms(self):
        """同一个问题，委托确实要整片前翻时照样点名：依赖、起点和原文都在，没有点名的一样不冒充已定。"""
        self.go(self.ask({"op": "Reframe", "text": ASK, "varies": ["opening", "cells"], "start": "顶部开口，一整格"}))
        bodies = self.sent(ASK)
        self.assertGreater(len(bodies), 1)
        for body in bodies:
            self.assertEqual((body.count("要变成：开口——"), body.count("要变成：分格——"), body.count("原来是：顶部开口，一整格")), (1, 1, 1))
            self.assertNotIn("没有指定改哪个变量", body)
        self.assertTrue(all("整片前翻打开" in body.split("要变成：开口——")[1].splitlines()[0] for body in bodies if "要变成：分格——一只可拆内袋" in body))
        self.setUp()
        with self.assertRaises(AssertionError):
            self.ask({"op": "Reframe", "text": ASK, "varies": ["cells"]})
        self.assertIn("opening 却没有写进这个操作的 varies", [text for step, text in Scribe.asked if step == "usage"][-1], "缺了前置条件照样指出")

    def rows(self, *operators, **options):
        """只给问题的几项里，实际派了哪几句。"""
        done = self.ask(*operators, **options)
        self.go(done)
        return [text for text in (ASK, SAME, OTHER) if self.sent(text)]

    def test_a_limit_nobody_asked_for_is_taken_out_and_the_path_is_back(self):
        """只给问题的任务里写进了唯一主角、固定成员和先后：独立的一方指出来，退回一次改掉，创作者不再收到。改不改有争议的列给主责。"""
        forced = f"以钥匙为唯一主角，先放水杯再放钥匙，回答：{ASK}"
        doubt = {"kind": "forced", "entry": "K1", "quote": K1[4:24], "table": forced, "text": "唯一主角和先后次序委托和资料都没有要求"}

        def table(text):
            return self.changed("usage", lambda found: found["directions"][1]["operators"].append(
                {"op": "Reframe", "text": text, "scope": "包内格局", "links": [], "fills": [], "start": None, "varies": []}))
        self.commission["opportunities"] = 20
        for run_id, text, changed, told in (("a1", ASK, True, 0), ("a2", forced, False, 1)):
            better = {**dict.fromkeys(self.good["usage"], "照旧"), "directions": table(text)["directions"],
                      "answers": [{"doubt": "D1", "changed": changed, "why": "去掉了没人要求的限制" if changed else "主角由品牌定"}]}
            Scribe.script |= {"usage": [table(forced), better], "space": [{"doubts": [doubt]}],
                              "again": [{"left": [] if changed else [{"doubt": "D1", "why": "委托没有这样写"}]}]}
            done = self.made(run_id=run_id)
            self.assertEqual(sum(line.startswith("主责请定") for line in done["notices"]), told)
            if changed:
                self.go(done)
                self.assertEqual((len(self.sent(ASK)), any("唯一主角" in body or "先放水杯" in body for _, body in self.texts() if "本次任务：" in body)), (1, False))

    def test_two_questions_of_one_kind_can_each_be_held(self):
        """同一方向、同一操作的两个问题各冲着约定的一类：没有人要的探索不把其中一项挤掉，写成必保时分得清是哪一项。机会真的不够才写还缺。"""
        aims = [{"relation": "layout", "effect": name} for name in ("apart", "open_flat")]

        def change(found):
            found["directions"][1]["operators"][0]["fills"] = []
            for item, aim in zip(found["requirements"], aims):
                item.update(fixed=False, required=[], wanted=[{**aim, "count": 1}])
        asks = [{"op": "Reframe", "text": text, "scope": scope, "fills": [aim]} for text, scope, aim in zip((ASK, OTHER), ("包内格局", "两人轮流时的格局"), aims)]
        made = self.ask(*asks, change=change)
        self.assertTrue(made["complete"])
        for run_id, most, told in (("a3", 3, False), ("a4", 1, True)):
            self.commission["opportunities"] = most
            done = self.adapt(run_id=run_id)
            self.assertEqual("要靠接续补" in str(done["notices"]), told)
        self.commission["opportunities"] = 3
        done = self.made(run_id="a3")
        self.go(done)
        self.assertEqual((len(self.sent(ASK)), len(self.sent(OTHER))), (1, 1))

    def test_another_wording_is_not_another_chance(self):
        self.assertEqual(self.rows({"op": "Reframe", "text": ASK}, {"op": "Reframe", "text": SAME}), [ASK])
        self.assertIn("写法不同", [text for step, text in Scribe.asked if step == "usage"][-1], "先退回一次，请它说清是不是同一个问题")

    def test_another_question_is_another_chance(self):
        """变量、关系和操作都一样，问的不是同一件事：写明差在哪里，两项都派，要求各不相同。"""
        found = self.rows({"op": "Reframe", "text": ASK, "parameters": {"viewpoint": ["一个人边走边取"]}},
                          {"op": "Reframe", "text": OTHER, "parameters": {"viewpoint": ["两个人轮流用"]}})
        self.assertEqual(found, [ASK, OTHER])
        (one,), (two,) = self.sent(ASK), self.sent(OTHER)
        self.assertIn("视角：一个人边走边取", one)
        self.assertNotIn("两个人", one)
        self.assertIn("视角：两个人轮流用", two)

    def test_a_changed_source_sends_the_question_back_to_be_checked(self):
        """只给问题的方向也用着这项关系的原文，原文变了照样要重新验证。"""
        def only(found):
            found["directions"][1]["operators"] = found["directions"][1]["operators"][1:]
        before = self.ask({"op": "Reframe", "text": ASK}, change=only)
        changed = {**self.material, "version": "2", "text": MATERIAL.replace("一整格、干湿两格", "一整格、干湿两格、上下两层")}
        after = self.adapt(run_id="a2", material=changed, before=before["files"]["usage"])
        self.assertEqual((after["status"], after["changes"]["recheck"]), ("OK", ["structure"]), after.get("reasons"))

    def test_links_bring_the_other_relation_along(self):
        """要一起考虑的另一项关系，原文也一起给，不只给一句观察。"""
        self.go(self.ask({"op": "Recombine", "text": ASK, "links": ["reach"]}))
        body, = self.sent(ASK)
        for line in (K1, K2, K3, K4, "“场合”是本次新发现的"):
            self.assertEqual(body.count(line), 1, line)


if __name__ == "__main__":
    unittest.main()
