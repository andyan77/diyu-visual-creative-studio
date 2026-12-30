"""用户只给套数，从正常入口走到清单：安排几次由系统定，交几套、欠几套、多做的怎样处理，都如实写。"""

import json
import re
import threading
import unittest

from support import StudioCase

from contracts.codec import dump, parse
from contracts.execution import Receipt
from contracts.review import Appraisal, Observation, Ranking
from contracts.search import Question
from harness import Harness
from harness.controlled import ControlledExecutor
from studio import Studio

PLACES, KINDS = 3, 5


class Maker(ControlledExecutor):
    """照实收的逐行指定交方案。同一项任务要几份，彼此差在补充的那一处。"""

    made, lock, crossed = {}, threading.Lock(), False

    def _answer(self, request, text, fault, pictures):
        found = super()._answer(request, text, fault, pictures)
        asked = " ".join(sorted(set(re.findall(r"第\d处第\d种", text))))
        if self.crossed:
            # 交的是另一行要的东西。
            asked = re.sub(r"第([01])种", lambda found: f"第{1 - int(found[1])}种", asked)
        with self.lock:
            self.made[asked] = number = self.made.get(asked, -1) + 1
        items = [{"proposal": f"{asked} 补{number}", "key_relations": ["靠组合"], "conditions": [], "note": "无"}]
        return Receipt("completed", json.dumps(items, ensure_ascii=False), received_digest=found.received_digest)


class GoalTest(StudioCase):
    case = "four-pick-three"

    def setUp(self):
        super().setUp()
        Maker.made, Maker.crossed, self.rejected, self.last = {}, False, (), None

    def rules(self, outputs=1, places=PLACES, choices=KINDS):
        names = [f"v{n}" for n in range(places)]
        kinds = [{"id": f"e{n}", "text": f"第{n}类"} for n in range(KINDS)]
        relations = [{"id": f"r{n}", "dimensions": [f"v{n}"], "observe": f"看第{n}处", "confirmed_by": "text", "effects": kinds} for n in range(places)]
        relations += [{"id": "more", "dimensions": names, "observe": "看补充", "confirmed_by": "text", "effects": kinds}, {"id": "whole", "dimensions": names, "observe": "看整体"}]
        return {
            "schema": "matrix/2", "matrix": "goal", "revision": "1", "relations": relations,
            "dimensions": [{"id": name, "type": "open", "states": [{"id": f"{name}s{n}", "text": f"第{at}处第{n}种"} for n in range(choices)]} for at, name in enumerate(names)],
            "search_directions": [{"id": "d", "relation": "whole", "operators": [
                {"op": "Vary", "text": "换搭配", "scope": "整身", "varies": names, "links": ["whole"], **({"outputs": outputs} if outputs > 1 else {})}]}],
            "delivery_directions": [{"id": "all", "level": "L2", "relations": ["r0"]}]}

    def begin(self, count, rule="exact", outputs=1, calls=200, space=None, **more):
        Maker.made = {}
        self.commission = {
            "schema": "commission/1", "id": "goal", "version": "1", "project": self.commission["project"], "lead": "主责", "discovery": 0,
            "text": f"给我 {count} 套不同的搭配", "goal": {"count": count, "rule": rule, "quote": f"{count} 套"}, **more}
        self.matrix = self.rules(outputs, **(space or {}))
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], Maker(self.home / "controlled")))
        self.now = Studio(self.sessions[-1])
        self.grant |= {"limits": {"calls": calls}, "uses": ["ideation"], "concurrency": 8}
        return self.now.run("r1", self.commission, self.matrix, self.grant)

    def answer(self, question):
        given, text = {"question_id": question.id, "by": question.answer_by, "stand_in": True}, self.texts
        if question.kind == "observation":
            found = dict(re.findall(r"第(\d)处第(\d)种", text[question.subject]))
            return Observation(response="none" if Maker.crossed else "full", basis="看过", effects={**{f"r{at}": f"e{kind}" for at, kind in found.items()}, "more": "e4" if question.subject == self.last else f"e{text[question.subject][-1]}"}, **given)
        if question.kind == "appraisal":
            return Appraisal(verdict="rejected" if question.subject in self.rejected else "qualified", basis="看过", **given)
        names = sorted(question.materials[2:], key=lambda name: name == self.last)
        return Ranking(order=tuple((name,) for name in names), reasons=dict.fromkeys(names, "可用"), **given)

    def deliver(self, run_id="r1", renew=None, keep=(), **policy):
        self.texts = {item["id"]: item["proposal"] for item in self.now.harness.candidates(run_id)["candidates"]}
        kinds, reviews = {"observation": "observations", "appraisal": "appraisals", "ranking": "rankings"}, {"schema": "reviews/1"}
        for _ in range(4):
            done = self.now.deliver(run_id, policy, reviews, renew=renew, keep=keep)
            if done["status"] != "NEEDS":
                break
            asked = self.now.harness.recorded(run_id, "question")
            for item in done["needs"]:
                question = parse(Question, asked[item["question_id"]])
                reviews.setdefault(kinds[question.kind], []).append(dump(self.answer(question)))
        self.assertEqual(done["status"], "OK", done.get("reasons"))
        return done

    def sealed(self):
        """实际封存的计划。"""
        return self.now.harness.recorded("r1", "plan")["plan"]

    def test_only_a_count_is_enough(self):
        """只说恰好 40 套：安排 40 次，做出 40 套两两不同的，清单照套数列齐，不停在每个方向 3 个。"""
        ran = self.begin(40, distinct=40)
        self.assertEqual((ran["status"], len(ran["plan"]["rows"])), ("OK", 40))
        self.assertEqual([stop["end"] for stop in self.sealed()["course"]["stops"]][:2], [16, 32])
        done = self.deliver()
        self.assertEqual((len(done["list"]), done["complete"], done["fulfilled"], done["amounts"]["distinct"]), (40, True, True, 40))
        self.assertEqual(done["amounts"]["goal"], {"count": 40, "rule": "exact", "qualified": 40, "listed": 40, "delivered": 40, "short": 0})
        few = self.deliver(top=3)
        self.assertEqual((len(few["list"]), few["amounts"]["goal"]["short"], few["amounts"]["goal"]["qualified"]), (3, 37, 40), "自己写明只看 3 个的，照写明的列，欠的照写")
        self.assertTrue(any("还欠 37 套。合格的有 40 套" in line for line in few["notices"]))

    def test_what_is_made_beyond_the_count_is_not_handed_over(self):
        """一次交两份，恰好 25 套要做 26 份：清单只列 25，多的一份照留。约定作用只有排在最后的那一份做得到，也不会被挤掉。"""
        ran = self.begin(25, outputs=2, distinct=25, wanted=[{"relation": "more", "effect": "e4"}])
        self.assertEqual((ran["status"], len(ran["plan"]["rows"])), ("OK", 13))
        self.last = max(item["id"] for item in self.now.harness.candidates("r1")["candidates"])
        done = self.deliver()
        self.assertIn(self.last, [item["id"] for item in done["list"]])
        self.assertNotIn(self.last, [item["id"] for item in self.deliver(top=26, total=25)["list"]], "自己写明名额的，照主责的次序列")
        self.assertEqual((len(done["list"]), len(done["not_listed"]), done["fulfilled"]), (25, 1, True))
        self.assertEqual((done["amounts"]["goal"]["qualified"], done["amounts"]["goal"]["short"]), (26, 0))
        self.assertIn("整份清单最多 25 个", done["not_listed"][0]["reasons"][0])

    def test_one_short_is_told_as_one_short(self):
        """40 套里有一套不合格：不冒充交齐，写明合格的一共只有几套。"""
        self.begin(40, distinct=40)
        self.rejected = (min(item["id"] for item in self.now.harness.candidates("r1")["candidates"]),)
        done = self.deliver()
        self.assertEqual((done["complete"], done["fulfilled"], done["amounts"]["goal"]["short"], len(done["list"])), (True, False, 1, 39))
        self.assertTrue(any("还欠 1 套。合格的一共只有 39 套" in line for line in done["notices"]))

    def test_nothing_is_sent_when_the_count_cannot_be_reached(self):
        """授权只够 39 次：派发之前报缺，一次也不发。"""
        ran = self.begin(40, calls=39)
        self.assertEqual((ran["status"], self.now.harness.query("r1")["positions"] if ran["status"] != "GAP" else []), ("GAP", []))
        self.assertIn("差 1 套", " ".join(ran["reasons"]))

    def topped(self, count, run_id="r2", parent="r1", calls=200, **more):
        return self.now.extend(run_id, parent, {**self.grant, "id": f"g-{run_id}", "limits": {"calls": calls}}, count=count, **more)

    def states(self, run_id):
        """这次运行新派的各项任务逐行指定了什么。"""
        plan = self.now.harness.recorded(run_id, "plan")["plan"]
        tasks = {task["id"]: task for task in plan["tasks"]}
        return [tuple(sorted((item["dimension"], item["state"]) for item in tasks[row["task_id"]]["states"])) for row in plan["rows"]]

    def test_more_are_wanted_and_only_the_difference_is_made(self):
        """先要 20 套，后来说一共要 30 套：带来的 20 套照用，只新做 10 套，都是没有派过的命题，旧方案不重问。再说要 25 套，一套也不用做。"""
        self.begin(20, distinct=20)
        self.deliver()
        asked = len(self.now.harness.recorded("r1", "question"))
        ran = self.topped(30)
        self.assertEqual((ran["status"], len(ran["plan"]["rows"])), ("OK", 10), ran.get("reasons"))
        self.assertIn("合格又两两确实不同的有 20 套，这次新做 10 套", ran["plan"]["estimate"])
        self.assertFalse({*self.states("r1")} & {*self.states("r2")})
        self.assertEqual(len({*self.states("r2")}), 10)
        done = self.deliver("r2")
        self.assertEqual((len(done["list"]), done["fulfilled"], done["amounts"]["goal"]["short"], done["amounts"]["distinct"]), (30, True, 0, 30))
        again = {item["subject"] for item in self.now.harness.recorded("r2", "question").values() if item["kind"] == "observation"}
        self.assertEqual(len(again), 30)
        self.assertEqual(asked, len(self.now.harness.recorded("r1", "question")), "父运行没有变")
        fewer = self.topped(25, "r3", "r2")
        self.assertEqual((fewer["status"], fewer["plan"]["rows"]), ("OK", []))
        self.assertEqual(len(self.deliver("r3")["list"]), 25)

    def test_what_did_not_qualify_is_not_counted(self):
        """20 套里 3 套不合格，一共要 20 套：补 3 套。还没有判完的，先去判，不凭猜多做或少做。"""
        self.begin(20, distinct=20)
        early = self.topped(20)
        self.assertEqual((early["status"], "先对运行 r1 执行 deliver" in early["reasons"][0]), ("CONFLICT", True))
        self.rejected = tuple(sorted(item["id"] for item in self.now.harness.candidates("r1")["candidates"])[:3])
        self.deliver()
        ran = self.topped(20)
        self.assertEqual((ran["status"], len(ran["plan"]["rows"])), ("OK", 3), ran.get("reasons"))
        self.assertEqual((self.deliver("r2")["fulfilled"], self.deliver("r2")["amounts"]["goal"]["qualified"]), (True, 20))

    def test_the_difference_is_all_or_nothing(self):
        """放不下、或没有新的命题了：写明还差几套、最多再做几套，一项也不派。"""
        self.begin(20, distinct=20)
        self.deliver()
        tight = self.topped(30, calls=4)
        self.assertEqual((tight["status"], self.now.harness.query("r2")["positions"]), ("GAP", []))
        self.assertIn("还差 10 套，这次最多再做 4 套", tight["reasons"][0])
        far = self.topped(KINDS ** PLACES + 1, "r3")
        self.assertEqual(far["status"], "GAP")
        self.assertIn(f"没有派发过的命题只剩 {KINDS ** PLACES - 20} 个", far["reasons"][0])
        mixed = self.topped(30, "r4", fill=[{"relation": "more", "effect": "e1"}])
        self.assertEqual(mixed["status"], "INVALID_INPUT")

    def test_more_to_choose_from_than_to_hand_over(self):
        """只交 6 套，但要有 20 个实质不同的可选：照 20 个安排，不照 6 套。只写 6 套的只做 6 次。"""
        for distinct, sent in ((20, 20), (None, 6)):
            with self.subTest(distinct):
                self.home = self.home / str(sent)
                self.begin(6, **({"distinct": distinct} if distinct else {}))
                done = self.deliver(top=30, total=6)
                self.assertEqual((done["amounts"]["calls"], len(done["list"]), done["fulfilled"]), (sent, 6, True))

    def test_another_batch_comes_from_what_was_never_handed_over(self):
        """做出 30 套，先交 20。换一批：先交没有交过的 10 套，一次也不新做，欠 10 套照写。留 16 换 4：四套全从旧件里换。都换过了，再接续补差的。"""
        self.begin(30, distinct=30)
        self.commission["goal"]["count"] = 20
        first = self.deliver(top=30, total=20)
        names = [item["id"] for item in first["list"]]
        self.assertEqual((len(names), first["amounts"]["first"], first["amounts"]["again"]), (20, 20, 0))
        calls = first["amounts"]["calls"]
        kept = names[:16]
        swapped = self.deliver(renew="all", keep=kept, top=30, total=20)
        now = {item["id"] for item in swapped["list"]}
        self.assertEqual((len(now), now & {*names}, swapped["amounts"]["first"], swapped["amounts"]["again"]), (20, {*kept}, 4, 16))
        third = self.deliver(renew="all", top=30, total=20)
        self.assertEqual((len(third["list"]), {item["id"] for item in third["list"]} & (now | {*names})), (6, set()), "剩下从没交过的只有 6 套")
        self.assertTrue(any("以前交过，这次要换一批" in reason for item in third["not_listed"] for reason in item["reasons"]))
        self.assertTrue(any("还欠 24 套" in line for line in third["notices"]))
        only = self.deliver(renew=[first["delivery"]], top=30)
        self.assertEqual(len(only["list"]), 10, "只避开第一份清单的")
        self.assertEqual(only["amounts"]["calls"], calls, "换来换去都没有新做")
        self.assertEqual(self.now.deliveries("r1")[first["delivery"]]["list"], first["list"], "旧清单还在")
        # 留 16 套，连同没有交过的，一共还要 40 套：带来的照数，只做差的。
        ran = self.topped(40)
        self.assertEqual((ran["status"], len(ran["plan"]["rows"])), ("OK", 10), ran.get("reasons"))
        fresh = self.deliver("r2", renew="all")
        self.assertEqual((len(fresh["list"]), fresh["amounts"]["first"]), (10, 10), "父运行交过的也记得")

    def test_answers_that_changed_places_are_not_credited_to_the_row(self):
        """甲乙两行各交了对方要的：两行都算没有照做。约定要的只是这两种作用各一份，东西确实都在，照样交齐，不因此补做。"""
        wanted = [{"relation": "r0", "effect": f"e{kind}"} for kind in (0, 1)]
        for crossed in (True, False):
            with self.subTest(crossed):
                self.home = self.home / str(crossed)
                Maker.crossed = crossed
                self.begin(2, space={"places": 1, "choices": 2}, wanted=wanted)
                asked = {task["id"]: task["states"][0]["state"][-1] for task in self.sealed()["tasks"]}
                got = [(asked[item["task_id"]], re.search(r"第(.)种", item["proposal"])[1]) for item in self.now.harness.candidates("r1")["candidates"]]
                self.assertEqual(sum(one == two for one, two in got), 0 if crossed else 2, "原返里真的对调了")
                sent = self.now.resume("r1")["amounts"]["calls"]
                done = self.deliver()
                told = [item["observed"]["response"] for item in done["list"]]
                self.assertEqual((told, done["fulfilled"]), (["none" if crossed else "full"] * 2, True))
                self.assertEqual(sum("没有响应指定的操作" in item["reason"] for item in done["actions"]), 2 * crossed)
                self.assertEqual(self.now.resume("r1")["amounts"]["calls"], sent, "没有新做")

    def test_what_is_kept_must_be_there(self):
        """要留下的须在这次运行里。留下的也照样核：判了不合格的占不到名额，写明原因。"""
        self.begin(5)
        self.rejected = (min(item["id"] for item in self.now.harness.candidates("r1")["candidates"]),)
        first = self.deliver()
        done = self.deliver(renew="all", keep=[*self.rejected, first["list"][0]["id"]])
        self.assertEqual([item["id"] for item in done["list"]], [first["list"][0]["id"]])
        self.assertIn("未达底线", next(item for item in done["not_listed"] if item["id"] in self.rejected)["reasons"][0])
        self.assertEqual(self.now.deliver("r1", keep=["C-0"])["status"], "INVALID_INPUT")
        self.assertEqual(self.now.deliver("r1", renew="all", keep=["C-0"])["status"], "NOT_FOUND")
        self.assertEqual(self.now.deliver("r1", renew=["D-0"])["status"], "NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
