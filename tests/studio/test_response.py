"""主责判响应时收到的，就是创作方实际收到的任务要求。独立观察者收不到。以前没有给出要求的运行，打开后只重核响应。"""

import re
import tempfile
import unittest
from pathlib import Path

from reassign import DRAPE, LENGTH, NEW, OLD, ROLES, FeedbackCase
from support import StudioCase, load
from visual import ORDER, Reader, VisualCase

from contracts.codec import digest

INVERT, RHYTHM, _ = ORDER
CUFFS = "改变袖口露出的数量与节奏"
# 两份方案的观察问题在补上任务要求之前的编号，取自那时的样例文件。
GENUINE = {"Q-21b8ee048e281de0": "Q-5758d79f3bc3438b", "Q-d282eacd63c57a1a": "Q-86841f29b269749d"}


def older(question):
    """给出任务要求之前，同一个问题的编号：材料里没有最后那一项。"""
    return "Q-" + digest([question["kind"], question["subject"], question["materials"][:-1]])[:16]


def split(texts):
    """各份全文按行拆开，候选编号换成同一个，好逐行比较。"""
    return [re.sub("C-[0-9a-f]{16}", "候选编号", text).split("\n") for text in texts]


class SameTextTest(VisualCase):
    """任务正文、方案和图都相同，只有变化幅度不同，比较三方实际收到的全文。"""

    def received(self, value):
        """返回创作方、主责判响应、独立观察者各自收到的全文。"""
        self.setUp()
        operator = self.matrix["search_directions"][1]["operators"][0]
        self.assertTrue(operator["text"].startswith(CUFFS))
        operator["parameters"] = {"radicality": [value]} if value else {}
        Reader.names, Reader.broken, Reader.seen = {**self.names}, [], []
        studio = self.studio(executor=Reader, ask=None)
        self.start(studio)
        self.assertEqual(studio.deliver("r1", judge=True)["status"], "OK")
        creator, = [text for _, text in self.texts() if f"本次任务：{CUFFS}" in text and "返回一个 JSON 列表，每项写明 proposal" in text]
        lead, = [text for kind, text, _ in Reader.seen if kind == "observation" and RHYTHM in text]
        viewer, = [text for kind, text, names in Reader.seen if kind == "viewing" and "rhythm-full" in names]
        return creator, lead, viewer

    def test_radicality_reaches_the_creator_and_the_lead_but_not_the_viewer(self):
        mild, bold = self.received("轻微"), self.received("突破")
        for one, two in list(zip(mild, bold, strict=True))[:2]:
            one, two = split([one, two])
            self.assertEqual([(a, b) for a, b in zip(one, two, strict=True) if a != b], [("变化幅度：轻微", "变化幅度：突破")])
        self.assertEqual(mild[2], bold[2])
        for secret in ("变化幅度", "突破", "轻微", CUFFS, "作用范围"):
            self.assertNotIn(secret, bold[2])

    def test_the_lead_gets_the_same_lines_as_the_creator(self):
        creator, lead, _ = self.received("突破")
        lines = creator.split("\n")
        first, last = lines.index(next(line for line in lines if line.startswith("本次任务："))), lines.index("差别在这里观察：两侧袖口的露出量与节奏")
        self.assertIn("\n".join(lines[first:last + 1]), lead)
        for line in ("操作：变化", "作用范围：两侧袖口", "变化幅度：突破", "同时考虑：全身视图中的上下分界与覆盖位置"):
            self.assertIn(line, lines[first:last + 1])

    def test_a_radicality_that_was_not_given_is_not_made_up(self):
        for text in self.received(None):
            self.assertNotIn("变化幅度", text)

    def test_an_answer_given_without_the_whole_demand_is_not_used(self):
        """主责那一方只收到一半：回答不用，补问一次。"""
        self.matrix["search_directions"][1]["operators"][0]["parameters"] = {"radicality": ["突破"]}
        Reader.names, Reader.broken, Reader.seen = {**self.names}, [], []
        studio = self.studio({"对照这些要求": "truncate"}, executor=Reader, ask=None)
        self.start(studio)
        self.assertEqual(studio.deliver("r1", judge=True)["status"], "OK")
        again = [[r["visibility"] for r in p["requests"]] for p in studio.harness.query("r1")["positions"] if p["use"] == "review" and len(p["requests"]) > 1]
        self.assertEqual(again, [["mismatch", "confirmed"]])


class ReassignedTest(FeedbackCase):
    def test_after_a_reassignment_the_lead_judges_the_task_that_was_sent(self):
        """换过任务的机会，主责收到的是替代任务的要求，不是原计划的。"""
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        self.now.resume("r1")
        self.now.deliver("r1")
        self.assertEqual(self.got(), (0, 1))
        asked = [item["text"] for item in self.now.harness.recorded("r1", "question").values()
                 if item["kind"] == "observation" and item["subject"] == self.id_of(DRAPE)]
        self.assertEqual(len(asked), 1)
        sent, = [text for _, text in self.texts() if f"本次任务：{NEW}" in text]
        for line in ("操作：机制迁移", "作用范围：整身", "目标机制：垂落收尾"):
            self.assertIn(line, asked[0].split("\n"))
            self.assertIn(line, sent.split("\n"))
        for line in (OLD, "变化幅度", "操作：变化"):
            self.assertNotIn(line, asked[0])


class Aged:
    """把答完的一次运行变成补上任务要求之前的样子：同样的方案、图和回答，观察记在旧编号下。"""

    KINDS = ("viewing", "observation", "appraisal", "interchange", "ranking", "finding", "rehearsal-merge", "rehearsal-reassign")

    def age(self, **options):
        """在另一个目录里先答完，再搬到现在的运行。返回旧观察。"""
        home, sessions = self.home, self.sessions
        with tempfile.TemporaryDirectory() as twin:
            self.home = Path(twin)
            studio = self.studio()
            self.start(studio)
            self.first = studio.deliver("r1", **options)
            self.prepare_twin(studio)
            questions = studio.harness.recorded("r1", "question")
            saved = {kind: studio.harness.recorded("r1", kind) for kind in self.KINDS}
            self.settle()
        self.home, self.sessions = home, sessions
        self.now = self.studio()
        self.start(self.now)
        old = {}
        for kind, answers in saved.items():
            for key, body in answers.items():
                question = questions[key]
                if kind == "observation":
                    key = older(question)
                    old[key] = body = {**body, "question_id": key}
                self.now.harness.record("r1", "question", key, {**question, "id": key}, revise=True)
                self.now.harness.record("r1", kind, key, body)
        self.asked.clear()
        return old

    def prepare_twin(self, studio):
        """搬走之前还要在旧运行里做的事。"""

    def lead(self, question):
        if question.kind == "response":
            self.asked.append((question.kind, question.subject))
            return {"question_id": question.id, "by": question.answer_by, "stand_in": True, "response": self.response, "effects": {}, "basis": "对照过要求"}
        return super().lead(question)

    response = "full"


class OlderRunTest(Aged, VisualCase):
    def test_opening_it_keeps_everything_but_the_response(self):
        """没有重核之前：能打开，作用和图都在，响应未知，不排清单，也不找模型和执行端。"""
        self.age()
        before = len(self.texts())
        silent = self.studio(ask=None)
        waiting = silent.deliver("r1")
        self.assertEqual((waiting["status"], {item["kind"] for item in waiting["needs"]}, len(waiting["needs"])), ("NEEDS", {"response"}, 3))
        self.assertEqual({item["observed"]["response"] for item in waiting["candidates"]}, {"unknown"})
        self.assertEqual(
            {item["id"]: item["observed"]["effects"] for item in waiting["candidates"]},
            {item["id"]: item["observed"]["effects"] for item in self.first["list"]})
        self.assertEqual((waiting["coverage"]["attempted"], waiting["coverage"]["effects"]), ([], self.first["coverage"]["effects"]))
        self.assertEqual(silent.query("r1")["status"], "OK")
        self.assertEqual(len(self.texts()), before)

    def test_only_the_responses_are_asked_and_the_rest_comes_back(self):
        """重核后响应没变：合格、互换和排序都不重问，清单次序相同，不重画，旧回答原样留着。"""
        old = self.age()
        before = len(self.texts())
        done = self.now.deliver("r1")
        self.assertEqual((done["status"], sorted({kind for kind, _ in self.asked}), len(self.asked)), ("OK", ["response"], 3))
        self.assertEqual(self.ranks(done), self.ranks(self.first))
        self.assertEqual({item["observed"]["response"] for item in done["list"]}, {"full"})
        saved = self.now.harness.recorded("r1", "observation")
        self.assertEqual({key: saved[key] for key in old}, old)
        self.asked.clear()
        self.assertEqual((self.studio().deliver("r1")["delivery"], self.asked, len(self.texts())), (done["delivery"], [], before))

    def test_a_changed_response_asks_only_whether_it_still_qualifies(self):
        self.age()
        self.response = "partial"
        self.assertEqual(self.now.deliver("r1")["status"], "OK")
        self.assertEqual(sorted({kind for kind, _ in self.asked}), ["appraisal", "response"])

    def test_the_model_checks_the_response_against_the_demand_only(self):
        """交给模型重核：看得到任务要求、方案、图和独立观察，看不到以前认出的响应和依据，也不再答作用。"""
        self.age()
        Reader.names, Reader.broken, Reader.seen = {**self.names}, [], []
        done = self.studio(executor=Reader, ask=None).deliver("r1", judge=True)
        self.assertEqual((done["status"], len(Reader.seen)), ("OK", 3))
        for _, text, names in Reader.seen:
            self.assertIn("本次任务：", text)
            self.assertIn("独立观察·商品", text)
            self.assertEqual(names[0], "product")
            for past in ("已认出·", "effect_"):
                self.assertNotIn(past, text)
        self.assertEqual({item["observed"]["model"] for item in done["list"]}, {"controlled"})


class OlderReassignmentTest(Aged, FeedbackCase):
    def prepare_twin(self, studio):
        offer, = studio.deliver("r1")["feedback"]["offers"]
        self.assertEqual(studio.confirm("r1", offer["question_id"], "confirmed")["status"], "OK")

    def test_the_finding_and_the_consent_are_used_again(self):
        """重核之前改派先等着，不按没有依据的响应换任务。重核后，主责的核对和用户的同意都不用再答。"""
        self.age()
        waiting = self.now.query("r1")["feedback"]
        self.assertFalse(waiting["sent"])
        self.assertIn("2 个方案等补图或等判断", waiting["next"])
        self.studio(ask=None).resume("r1")
        self.assertEqual(self.got(), (0, 0))
        self.now.deliver("r1")
        self.assertEqual({kind for kind, _ in self.asked}, {"response"})
        self.now.resume("r1")
        self.assertEqual(self.got(), (0, 1))
        self.assertEqual({self.id_of(ROLES), self.id_of(LENGTH)}, {name for _, name in self.asked})


class GenuineIdTest(StudioCase):
    case = "two-branches"

    def test_answers_saved_under_the_real_old_numbers_are_found(self):
        """旧编号取自当时的样例，不是按现在的写法算出来的。"""
        studio, reviews = self.studio(), load(self.case, "reviews")
        self.start(studio)
        for item in reviews["observations"]:
            key = GENUINE[item["question_id"]]
            studio.harness.record("r1", "observation", key, {**item, "question_id": key})
        self.assertEqual([item["kind"] for item in studio.deliver("r1")["needs"]], ["response"] * 2)


if __name__ == "__main__":
    unittest.main()
