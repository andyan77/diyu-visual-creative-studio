"""反馈改派走到底：从原任务的实发，到改派决定、修改后的实发、新返回和交付清单。连同不该改派的各种情形。"""

import copy
import json
import unittest

from reassign import DRAPE, LENGTH, PLACE, ROLES, FeedbackCase
from visual import Reader

from contracts.codec import digest, parse
from contracts.search import Question, TaskSpec

OLD, NEW = "改变袖口露出的数量与节奏", "借用幕布垂落的机制"


class ReassignTest(FeedbackCase):
    def feedback(self, stand_in=True):
        return self.now.deliver("r1", stand_in=stand_in)["feedback"]

    def test_the_whole_chain_can_be_traced(self):
        listed = self.begin()
        self.assertEqual((self.received(OLD), self.received(NEW), listed["complete"]), (0, 0, False))
        held = next(item for item in listed["actions"] if item["target"] == f"{PLACE}/s1")
        self.assertEqual((held["kind"], "留作反馈改派" in held["reason"]), ("keep", True))
        before = self.now.query("r1")["balance"]
        self.agree()
        self.assertEqual(self.received(NEW), 0, "确认本身不派发")
        done = self.now.resume("r1")
        self.assertEqual((done["complete"], self.received(OLD), self.received(NEW), len(done["plan"]["rows"])), (True, 0, 1, 3))
        self.assertEqual({key: before[key] - done["balance"][key] for key in before}, {"calls": 2, "images": 1})
        self.assertNotIn(done["plan"]["rows"][2]["task_id"], [item["task_id"] for item in done["plan"]["unselected"]], "换上的不再列为落选")

        final = self.now.deliver("r1", stand_in=True)
        item = final["list"][0]
        self.assertIn(DRAPE, item["proposal"])
        record = self.now.query("r1", record=f"assignment/{PLACE}")["content"]
        sealed = self.now.harness.recorded("r1", "plan")["plan"]
        request = self.now.query("r1", item["request_id"])["request"]
        # 原任务 → 依据的候选 → 主责与用户的回答 → 换成的任务 → 实发 → 原返 → 清单。
        self.assertEqual(record["basis"]["planned"], sealed["rows"][2]["task_id"])
        self.assertEqual(set(record["basis"]["candidates"]), {self.id_of(ROLES), self.id_of(LENGTH)})
        self.assertEqual(self.now.harness.recorded("r1", "finding")[record["basis"]["finding"]]["answer"], "confirmed")
        self.assertEqual(self.now.harness.recorded("r1", "rehearsal-reassign")[record["basis"]["confirmation"]]["answer"], "confirmed")
        self.assertEqual(request["task"]["version"], digest(parse(TaskSpec, record["task"])))
        self.assertEqual((request["position"], item["proposal"] in request["raw"]), (f"{PLACE}/s1", True))
        self.assertEqual([(entry["task_id"], entry["stale"]) for entry in final["reassigned"]], [(record["task"]["id"], False)])
        self.assertTrue(any("替代数据，不是用户的决定" in line for line in final["notices"]))

    def test_the_new_task_carries_nothing_from_other_branches(self):
        """新任务的全文与从一开始就计划它时逐字相同，不含别的方案、评价或换题的原因。"""
        self.begin()
        self.agree()
        self.now.resume("r1")
        changed, = {text for _, text in self.texts() if f"本次任务：{NEW}" in text}
        for leak in (ROLES, LENGTH, "趋同", "同向", "改派", "分界停在腰部", self.id_of(ROLES), OLD):
            self.assertNotIn(leak, changed)
        matrix = copy.deepcopy(self.matrix)
        for direction in matrix["search_directions"]:
            direction["operators"] = [use for use in direction["operators"] if use["op"] != "Invert"]
        self.now.run("direct", {**self.commission, "mode": "PREPLAN"}, matrix, self.grant, paths=self.paths)
        texts = [text for _, text in self.texts() if f"本次任务：{NEW}" in text]
        self.assertEqual((len(texts), len(set(texts))), (2, 1))

    def test_preplanned_runs_never_ask_or_change(self):
        self.commission["mode"] = "PREPLAN"
        listed = self.begin()
        self.assertEqual((listed["complete"], self.received(OLD), "feedback" in listed), (True, 1, False))
        self.assertNotIn("finding", [kind for kind, _ in self.asked])
        self.assertEqual([item["kind"] for item in listed["convergence"] and listed["actions"] if "确证同向" in item["reason"]], ["keep"])
        self.assertIn("预先规划模式不改派", json.dumps(listed["actions"], ensure_ascii=False))

    def test_a_models_hint_is_not_enough(self):
        """作用由模型认出、主责没有核对：不请用户确认，也不改派。到时按原计划派发。"""
        class Model(Reader):
            names, seen, facts, works = self.names, [], self.facts, self.effects
        self.now = self.studio(ask=None, executor=Model)
        self.start(self.now)
        self.assertEqual(self.now.deliver("r1", judge=True, stand_in=True)["status"], "OK")
        self.assertNotIn("finding", [kind for kind, *_ in Model.seen])
        found = self.feedback()
        self.assertEqual((len(found["needs"]), found["offers"], found["waiting"]), (1, [], ["等主责核对改派依据"]))
        self.assertEqual(found["needs"][0]["answer_by"], "搭配主责")
        self.now.resume("r1")
        self.assertEqual((self.received(OLD), self.received(NEW)), (0, 0))
        self.shift = 3601
        self.now.resume("r1")
        self.assertEqual((self.received(OLD), self.received(NEW)), (1, 0))

    def test_a_replacement_that_needs_more_pictures_is_not_offered(self):
        """原任务只用出一张图。替代任务要看两个视图，会多占图片额度，不提。"""
        for use in self.matrix["search_directions"][0]["operators"]:
            use["links"] = ["cuff_exposure"]
        self.pictures = {"罩在毛衣外面 & 视图：两侧袖口": [str(self.shelf / "rhythm-cuffs.png")], **self.pictures}
        listed = self.begin()
        self.assertEqual((listed["feedback"]["offers"], listed["feedback"]["waiting"]), ([], []))
        self.assertIn("放得下的替代任务", listed["feedback"]["next"])

    def test_model_judgments_leave_enough_for_the_spare_chance(self):
        """两次构思、两张图之后只剩三次：一次能用来看图，另两次留给还没派发的机会。同一问题重来不受影响。"""
        class Model(Reader):
            names, seen, facts, works = self.names, [], self.facts, self.effects
        self.grant["limits"]["calls"] = 7
        self.now = self.studio(ask=None, executor=Model)
        self.start(self.now)
        for _ in range(2):
            done = self.now.deliver("r1", judge=True)
            self.assertEqual((done["status"], "留够次数" in done["reasons"][0], len(Model.seen)), ("LIMIT", True, 1))
        self.shift = 3601
        self.now.resume("r1")
        view = self.now.query("r1")
        self.assertEqual((self.received(OLD), self.drawn(), view["complete"], view["balance"]["calls"]), (1, 3, True, 0))

    def test_the_lead_answers_through_reviews(self):
        """不接主动询问，全部判断经 reviews 送达，与命令行相同。"""
        self.now = self.studio(ask=None)
        self.start(self.now)
        while (listed := self.now.deliver("r1", stand_in=True))["status"] == "NEEDS":
            given = {}
            for need in listed["needs"]:
                question = parse(Question, self.now.harness.recorded("r1", "question")[need["question_id"]])
                given.setdefault(question.kind + "s", []).append(self.lead(question))
            self.now.deliver("r1", None, {"schema": "reviews/1", **given}, stand_in=True)
        self.assertEqual((listed["status"], len(listed["list"])), ("OK", 2), "清单照常给出")
        need, = listed["feedback"]["needs"]
        answer = {"question_id": need["question_id"], "answer": "confirmed", "by": "搭配主责", "stand_in": True, "basis": "意图不同"}
        stray = {**answer, "question_id": "Q-没有这个问题"}
        done = self.now.deliver("r1", None, {"schema": "reviews/1", "findings": [answer, stray]}, stand_in=True)
        self.assertEqual((len(done["feedback"]["offers"]), done["unused_answers"]), (1, [stray["question_id"]]))
        wrong = self.now.deliver("r1", None, {"schema": "reviews/1", "findings": [{**answer, "by": "别人"}]}, stand_in=True)
        self.assertEqual(wrong["status"], "INVALID_INPUT")

    def test_a_rehearsal_changes_nothing_in_a_formal_run(self):
        """正式运行不收演练的改派确认：计划、派发、额度和记录都不变，只有用户本人的确认算数。"""
        self.rehearse = False
        self.begin()
        offer, = self.feedback()["offers"]
        before = self.now.query("r1")
        refused = self.now.confirm("r1", offer["question_id"], "confirmed", stand_in=True)
        self.assertEqual((refused["status"], "run 时加 --rehearse" in refused["reasons"][0]), ("DENIED", True))
        self.now.resume("r1")
        self.assertEqual(self.now.query("r1"), before)
        self.assertEqual((self.now.harness.recorded("r1", "rehearsal-reassign"), self.now.harness.recorded("r1", "assignment")), ({}, {}))
        self.agree(stand_in=False)
        self.now.resume("r1")
        self.assertEqual((self.received(OLD), self.received(NEW)), (0, 1))
        self.assertTrue(self.now.harness.recorded("r1", "assignment")[PLACE]["basis"]["stand_in"], "主责的核对仍是替代数据，照实标明")

    def test_everything_in_a_rehearsal_run_is_marked_as_stand_in(self):
        """演练运行里不必逐条命令注明，也不会留下正式的确认、选定和清单。同一运行不能改换性质。"""
        listed = self.begin()
        self.agree(stand_in=False)
        self.now.resume("r1")
        final = self.now.deliver("r1")
        self.assertTrue(self.now.choose("r1", final["delivery"], final["list"][0]["id"])["choices"][0]["stand_in"])
        for kind in ("reassign", "choice", "delivery"):
            self.assertEqual(self.now.harness.recorded("r1", kind), {})
            self.assertTrue(self.now.harness.recorded("r1", f"rehearsal-{kind}"))
        self.assertEqual((listed["complete"], self.now.query("r1")["rehearsal"]), (False, True))
        self.assertEqual(self.start(self.now, rehearse=False)["status"], "CONFLICT")

    def test_other_work_goes_on_while_waiting(self):
        """等确认时其他任务都已派发、出图、进清单。清单不会因为没有确认而缺失。"""
        listed = self.begin()
        self.assertEqual((listed["status"], len(listed["list"]), self.drawn()), ("OK", 2, 2))
        self.now.resume("r1")
        self.assertEqual((self.received(OLD), self.received(NEW), self.drawn()), (0, 0, 2))

    def test_stale_grounds_are_marked_after_dispatch(self):
        """派发之后，图重出过：结果保留并照常参评，清单写明依据变了。"""
        self.begin()
        self.agree()
        self.now.resume("r1")
        self.assertFalse(self.now.deliver("r1", stand_in=True)["reassigned"][0]["stale"])
        self.pictures = {"罩在毛衣外面 & 上一张图有问题": [str(self.shelf / "roles-contrast.png")], **self.pictures}
        self.facts = {**self.facts, "roles-contrast": self.facts["roles-full"]}
        self.now = self.studio()
        self.assertEqual(self.now.redo("r1", self.request_of(ROLES, "full"), "user_request", "扣子数量不对")["status"], "OK")
        done = self.now.deliver("r1", stand_in=True)
        self.assertEqual((done["reassigned"][0]["stale"], len(done["list"]), self.received(NEW)), (True, 3, 1))
        self.assertTrue(any("依据后来变了，已经派发的结果照常保留" in line for line in done["notices"]))

    def test_a_replacement_that_cannot_be_sent_is_reconsidered(self):
        """换了任务却因并发占满没有发出：留在原处，下次按那时的依据重新决定。"""
        self.begin()
        self.agree()
        submit, self.now.harness.submit = self.now.harness.submit, lambda *given, **more: {"status": "LIMIT", "reason": "占满"}
        self.assertEqual(self.now.resume("r1")["refused"][0]["reason"], "占满")
        self.now.harness.submit = submit
        self.assertTrue(self.tasks()["o3"].startswith(NEW))
        question = self.now.harness.recorded("r1", "assignment")[PLACE]["basis"]["confirmation"]
        self.now.confirm("r1", question, "skipped")
        self.now.resume("r1")
        self.assertEqual((self.received(OLD), self.received(NEW), self.tasks()["o3"].startswith(OLD)), (1, 0, True))

    def test_a_withdrawn_replacement_can_come_back(self):
        """登记后用户改口又改回来：撤回一次，再登记一次，最后只派发替代任务。每次都查得到。"""
        self.begin()
        self.agree()
        submit, self.now.harness.submit = self.now.harness.submit, lambda *given, **more: {"status": "LIMIT", "reason": "占满"}
        self.now.resume("r1")
        question = self.now.harness.recorded("r1", "assignment")[PLACE]["basis"]["confirmation"]
        self.now.resume("r1")
        for answer, name in (("rejected", OLD), ("confirmed", NEW)):
            self.now.confirm("r1", question, answer)
            self.now.resume("r1")
            self.assertTrue(self.tasks()["o3"].startswith(name))
        self.now.harness.submit = submit
        self.now.resume("r1")
        self.assertEqual((self.received(OLD), self.received(NEW), self.now.query("r1")["complete"]), (0, 1, True))
        with self.now.harness.store.read() as db:
            seen = [row["kind"] for row in db.execute("SELECT kind FROM events WHERE body LIKE '%\"assignment\"%' ORDER BY seq")]
        self.assertEqual(seen, ["recorded", "revised", "revised"], "重复执行不多记")

    def test_a_default_that_blocks_the_need_is_opened_for_the_spare_chance(self):
        """两项结果不同，但都沿用同一个默认前提。主责看过原件认定它挡住了缺口，用户确认后换成放开它的任务。"""
        roles = self.matrix["search_directions"][0]
        roles["operators"][1] = {
            "op": "Relax", "text": "放开腰线，让分界可以落到别处", "scope": "整身", "opens": "waist",
            "fills": [{"relation": "layer_boundary", "effect": "hem_line"}]}
        self.replies = {"放开腰线": self.replies[NEW], **self.replies}
        self.effects = {**self.effects, LENGTH: ("other", "even")}
        answered = self.lead

        def lead(question):
            given = answered(question)
            if question.kind == "shared_limit":
                return {"question_id": question.id, "by": question.answer_by, "answer": "rejected", "basis": "规划时看不出"}
            if question.kind == "observation" and self.works(question.subject) == LENGTH:
                given["temporary"] = [{"id": "other", "text": "没有清楚的分界"}]
            return given
        self.lead = lead
        self.begin(ask=lead)
        self.agree()
        self.now.resume("r1")
        basis = self.now.harness.recorded("r1", "assignment")[PLACE]["basis"]
        self.assertEqual((basis["ground"], basis["limit"], basis["effect"]), ("limit", "waist", None))
        text = next(text for _, text in self.texts() if "本次任务：放开腰线" in text)
        self.assertIn("本任务开放：不再要求“默认突出腰线”", text)
        self.assertNotIn("沿用默认前提", text)

    def test_what_feedback_cannot_work_with_is_refused_first(self):
        studio = self.studio()
        plain = {key: value for key, value in self.matrix.items() if key != "views"}
        plain["relations"] = [{key: value for key, value in item.items() if key != "views"} for item in self.matrix["relations"]]
        self.assertEqual(studio.run("a", self.commission, plain, self.grant, paths=self.paths)["status"], "UNSUPPORTED")
        found = studio.run("b", {**self.commission, "wanted": []}, self.matrix, self.grant, paths=self.paths)
        self.assertEqual(found["status"], "INVALID_INPUT")
        self.assertIn("缺 wanted：请写明需要哪类作用，每条写 relation 和 effect。可用的关系：layer_boundary、cuff_exposure", found["reasons"][0])
        self.assertEqual(self.texts(), [])


if __name__ == "__main__":
    unittest.main()
