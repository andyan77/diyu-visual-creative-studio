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

    made, lock = {}, threading.Lock()

    def _answer(self, request, text, fault, pictures):
        found = super()._answer(request, text, fault, pictures)
        asked = " ".join(sorted(set(re.findall(r"第\d处第\d种", text))))
        with self.lock:
            self.made[asked] = number = self.made.get(asked, -1) + 1
        items = [{"proposal": f"{asked} 补{number}", "key_relations": ["靠组合"], "conditions": [], "note": "无"}]
        return Receipt("completed", json.dumps(items, ensure_ascii=False), received_digest=found.received_digest)


class GoalTest(StudioCase):
    case = "four-pick-three"

    def setUp(self):
        super().setUp()
        Maker.made, self.rejected, self.last = {}, (), None

    def rules(self, outputs=1):
        names = [f"v{n}" for n in range(PLACES)]
        kinds = [{"id": f"e{n}", "text": f"第{n}类"} for n in range(KINDS)]
        relations = [{"id": f"r{n}", "dimensions": [f"v{n}"], "observe": f"看第{n}处", "confirmed_by": "text", "effects": kinds} for n in range(PLACES)]
        relations += [{"id": "more", "dimensions": names, "observe": "看补充", "confirmed_by": "text", "effects": kinds}, {"id": "whole", "dimensions": names, "observe": "看整体"}]
        return {
            "schema": "matrix/2", "matrix": "goal", "revision": "1", "relations": relations,
            "dimensions": [{"id": name, "type": "open", "states": [{"id": f"{name}s{n}", "text": f"第{at}处第{n}种"} for n in range(KINDS)]} for at, name in enumerate(names)],
            "search_directions": [{"id": "d", "relation": "whole", "operators": [
                {"op": "Vary", "text": "换搭配", "scope": "整身", "varies": names, "links": ["whole"], **({"outputs": outputs} if outputs > 1 else {})}]}],
            "delivery_directions": [{"id": "all", "level": "L2", "relations": ["r0"]}]}

    def begin(self, count, rule="exact", outputs=1, calls=200, **more):
        Maker.made = {}
        self.commission = {
            "schema": "commission/1", "id": "goal", "version": "1", "project": self.commission["project"], "lead": "主责", "discovery": 0,
            "text": f"给我 {count} 套不同的搭配", "goal": {"count": count, "rule": rule, "quote": f"{count} 套"}, **more}
        self.matrix = self.rules(outputs)
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], Maker(self.home / "controlled")))
        self.now = Studio(self.sessions[-1])
        self.grant |= {"limits": {"calls": calls}, "uses": ["ideation"], "concurrency": 8}
        return self.now.run("r1", self.commission, self.matrix, self.grant)

    def answer(self, question):
        given, text = {"question_id": question.id, "by": question.answer_by, "stand_in": True}, self.texts
        if question.kind == "observation":
            found = dict(re.findall(r"第(\d)处第(\d)种", text[question.subject]))
            return Observation(response="full", basis="看过", effects={**{f"r{at}": f"e{kind}" for at, kind in found.items()}, "more": "e4" if question.subject == self.last else f"e{text[question.subject][-1]}"}, **given)
        if question.kind == "appraisal":
            return Appraisal(verdict="rejected" if question.subject in self.rejected else "qualified", basis="看过", **given)
        names = sorted(question.materials[2:], key=lambda name: name == self.last)
        return Ranking(order=tuple((name,) for name in names), reasons=dict.fromkeys(names, "可用"), **given)

    def deliver(self, **policy):
        self.texts = {item["id"]: item["proposal"] for item in self.now.harness.candidates("r1")["candidates"]}
        kinds, reviews = {"observation": "observations", "appraisal": "appraisals", "ranking": "rankings"}, {"schema": "reviews/1"}
        for _ in range(4):
            done = self.now.deliver("r1", policy, reviews)
            if done["status"] != "NEEDS":
                break
            asked = self.now.harness.recorded("r1", "question")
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


if __name__ == "__main__":
    unittest.main()
