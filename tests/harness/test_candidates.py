"""H10 候选部分：只有送达无误、内容齐全的返回才成为候选，每个候选都能回到请求和原返。"""

import json
import unittest

from support import HarnessCase, grant, task

from contracts.codec import digest, parse
from contracts.search import TaskSpec

FIELDS = ["proposal", "key_relations", "conditions"]
IDEA = {"proposal": "衬衫在外", "key_relations": ["连续外露"], "conditions": []}


def row(name, text):
    return {
        "id": name, "direction": "d", "relation": "r", "operator": "Vary", "parameters": {}, "scope": "整身", "constraints": [],
        "keeps": [], "opens": None, "opens_priority": None, "links": [], "text": text, "observe": "看", "mechanism": None,
        "outputs": 1, "cost": {}, "priority": 1,
    }


class CandidateTest(HarnessCase):
    def search(self, replies=None, faults=None, run_id="s1"):
        """登记一个两行计划的搜索运行并派发。不经过 CIE，只用契约。"""
        self.rows = [row("T-1", "标题一"), row("T-2", "标题二")]
        self.refs = [digest(parse(TaskSpec, item)) for item in self.rows]
        plan = {
            "schema": "task-plan/1", "spec_ref": "s", "matrix_ref": "m", "algorithm": "a", "direction_order": ["d"],
            "rows": [{"batch": "b1", "opportunity": f"o{i}", "task_id": item["id"], "task_ref": self.refs[i - 1]}
                     for i, item in enumerate(self.rows, 1)],
            "tasks": self.rows, "unselected": [], "excluded": [], "unresolved_limits": [], "truncated": 0, "resources": {},
        }
        harness = self.attach(faults)
        self.executor.replies = replies or {}
        harness.open_run(run_id, "search", grant(id=run_id, uses=["ideation"], limits={"calls": 9}))
        harness.record(run_id, "plan", "plan", plan)
        self.ref = harness.query(run_id)["records"]["plan/plan"]
        self.requests = [harness.submit(self.task(i, run_id))["request"]["request_id"] for i in (0, 1)]
        return harness

    def task(self, i, run_id="s1"):
        return task(
            self.rows[i]["id"], self.rows[i]["text"], run_id=run_id, grant_id=run_id, use="ideation", returns={"items": 1, "fields": FIELDS},
            source={"plan_ref": self.ref, "batch": "b1", "opportunity": f"o{i + 1}", "task_ref": self.refs[i]},
        )

    def test_each_candidate_leads_back_to_its_original(self):
        harness = self.search({"标题一": [IDEA]})
        found = harness.candidates("s1")
        self.assertEqual({key: len(names) for key, names in found["placed"].items()}, {"b1/o1/s1": 1, "b1/o2/s1": 1})
        mine = next(item for item in found["candidates"] if item["proposal"] == "衬衫在外")
        self.assertEqual((mine["task_id"], mine["task_ref"], mine["request_id"]), ("T-1", self.refs[0], self.requests[0]))
        raw = harness.query("s1", mine["request_id"])["request"]
        self.assertEqual((raw["raw_ref"], json.loads(raw["raw"])[mine["index"]]), (mine["raw_ref"], IDEA))

    def test_calling_again_or_after_a_restart_adds_nothing(self):
        first = self.search().candidates("s1")
        self.assertEqual(self.attach().candidates("s1"), first)
        saved = self.attach().recorded("s1", "candidate")
        self.assertEqual((sorted(saved), self.received()), ([item["id"] for item in first["candidates"]], 2))

    def test_misdelivered_return_is_kept_but_never_a_candidate(self):
        harness = self.search(faults={"标题一": "truncate"})
        found = harness.candidates("s1")
        self.assertEqual((found["placed"]["b1/o1/s1"], found["drafts"], len(found["candidates"])), ([], [], 1))
        self.assertIsNotNone(harness.query("s1", self.requests[0])["request"]["raw"])
        voided = self.search({"标": [{"proposal": "只有做法"}]}, {"标题一": "truncate"}, "s2").candidates("s2")
        self.assertEqual([item["position"] for item in voided["drafts"]], ["b1/o2/s1"])

    def test_incomplete_content_stays_a_draft(self):
        """缺字段、没写靠什么成立、内容不是文字，都只作草稿。多出的一份单列。"""
        for idea, reason in (
            ({**IDEA, "key_relations": []}, "没有写明靠什么关系成立"), ({**IDEA, "proposal": {"怎么做": 1}}, "proposal 应为非空文本"),
            ({**IDEA, "conditions": [""]}, "conditions[0] 应为非空文本"), ({**IDEA, "conditions": None}, "缺少 conditions"),
        ):
            with self.subTest(reason):
                harness = self.search({"标题一": [idea]}, run_id=reason[:4])
                found = harness.candidates(reason[:4])
                self.assertEqual(found["placed"]["b1/o1/s1"], [])
                (draft,) = found["drafts"]
                self.assertIn(reason, draft["reason"])
                self.assertEqual(draft["request_id"], self.requests[0])
        extra = self.search({"标题一": [IDEA, {**IDEA, "proposal": "多出的一份"}]}, run_id="多")
        found = extra.candidates("多")
        self.assertEqual((len(found["placed"]["b1/o1/s1"]), found["surplus"][0]["item"]["proposal"]), (1, "多出的一份"))

    def test_draft_leaves_the_place_to_a_later_complete_item(self):
        """草稿不占名额。只有草稿时算缺项，能以它为前序补缺。独用任务只核约定的字段。"""
        draft = {**IDEA, "key_relations": []}
        harness = self.search({"标题一": [draft, IDEA, {**IDEA, "proposal": "多出的一份"}], "标题二": [draft]})
        found = harness.candidates("s1")
        (mine,) = found["candidates"]
        self.assertEqual((mine["index"], mine["proposal"]), (1, "衬衫在外"))
        self.assertEqual([(item["position"], item["index"]) for item in found["drafts"]], [("b1/o1/s1", 0), ("b1/o2/s1", 0)])
        self.assertEqual([item["index"] for item in found["surplus"]], [2])
        self.assertEqual([place["state"] for place in found["positions"]], ["received", "partial"])
        self.executor.replies = {"标题二": [IDEA]}
        harness.submit(self.task(1), {"predecessor": self.requests[1], "reason": "fill_gap"})
        self.assertEqual({key: len(names) for key, names in harness.candidates("s1")["placed"].items()}, {"b1/o1/s1": 1, "b1/o2/s1": 1})
        alone = self.open()
        self.executor.replies = {"独用": [{"key_relations": []}]}
        done = alone.submit(task(text="独用", returns={"items": 1, "fields": ["key_relations"]}))
        self.assertEqual(done["request"]["state"], "received")

    def test_same_content_returned_again_is_the_same_candidate(self):
        harness = self.search({"标题一": [IDEA]})
        before = harness.candidates("s1")["placed"]["b1/o1/s1"]
        harness.submit(self.task(0), {"predecessor": self.requests[0], "reason": "user_request"})
        self.assertEqual(harness.candidates("s1")["placed"]["b1/o1/s1"], before)
        self.executor.replies = {"标题一": [{**IDEA, "proposal": "换了一份"}]}
        last = harness.query("s1")["positions"][0]["requests"][-1]["request_id"]
        harness.submit(self.task(0), {"predecessor": last, "reason": "user_request"})
        after = harness.candidates("s1")
        self.assertNotEqual(after["placed"]["b1/o1/s1"], before)
        self.assertIn(before[0], harness.recorded("s1", "candidate"))

    def test_other_runs_and_projects_have_no_candidates_here(self):
        self.search()
        harness = self.open()
        self.assertEqual(harness.candidates("r1")["status"], "UNSUPPORTED")
        self.assertEqual(self.attach(project="另一个").candidates("s1")["status"], "NOT_FOUND")

    def test_revised_record_keeps_what_it_replaced(self):
        harness = self.open()
        harness.record("r1", "observation", "Q", {"说": "旧"})
        with self.assertRaisesRegex(Exception, "已登记过不同内容"):
            harness.record("r1", "observation", "Q", {"说": "新"})
        harness.record("r1", "observation", "Q", {"说": "新"}, revise=True)
        self.assertEqual(harness.recorded("r1", "observation"), {"Q": {"说": "新"}})
        self.assertEqual(json.loads(harness.store.fetch(digest({"说": "旧"}))), {"说": "旧"})


if __name__ == "__main__":
    unittest.main()
