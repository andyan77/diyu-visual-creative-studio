"""I2：两个隔离分支从原返、观察和主责判断走到文字清单。逐项注入反例，核动作、清单与原件。"""

import copy
import json
import unittest

from support import StudioCase, load

SWAP, CUFF = "对调衬衫与毛衣的主次", "改变袖口露出的数量与节奏"


class ReviewCase(StudioCase):
    """只有主责的判断是替代数据，取自样例，按候选内容对应。"""

    def setUp(self):
        super().setUp()
        self.reviews = load(self.case, "reviews")

    def begin(self, faults=None, run_id="r1", **options):
        studio = self.studio(faults, **options)
        self.start(studio, run_id)
        return studio

    def actions(self, done, *kinds):
        return [(a["kind"], a["target"], a["gap"]) for a in done["actions"] if a["kind"] in kinds]

    def original(self, studio, item, run_id="r1"):
        """清单项 → 它引用的那份原返。"""
        request = studio.query(run_id, item["request_id"])["request"]
        self.assertEqual(request["raw_ref"], item["raw_ref"])
        return json.loads(request["raw"])[item["index"]]


class TwoBranchesTest(ReviewCase):
    case = "two-branches"

    def lead(self, **changes):
        """按方案文字作答的主责。changes 按任务片段改动观察或评价。"""
        self.asked = []
        answers = {item["question_id"]: item for name, items in self.reviews.items() if name != "schema" for item in items}

        def ask(question):
            self.asked.append((question.kind, question.subject))
            item = copy.deepcopy(answers.get(question.id)) or self.improvise(question)
            if question.kind in ("observation", "appraisal"):
                proposal = self.sessions[-1].recorded("r1", "candidate")[question.subject]["proposal"]
                for fragment, change in changes.items():
                    if fragment in proposal:
                        item.update({key: value for key, value in change.items() if key in item})
            return item
        return ask

    def improvise(self, question):
        self.assertEqual(question.kind, "ranking")
        names = question.materials[2:]
        return {"question_id": question.id, "by": "搭配主责", "stand_in": True, "order": [[n] for n in names],
                "reasons": {n: "理由" for n in names}}

    def test_two_branches_reach_the_list(self):
        """两份方案都归入两个方向，各只列一次，次序依主责，每项能回到自己的原返。"""
        studio = self.begin()
        done = studio.deliver("r1", None, self.reviews)
        self.assertEqual((done["status"], done["complete"], done["not_listed"], done["unused_answers"]), ("OK", True, [], []))
        self.assertEqual([(item["proposal"][:4], [(p["direction"], p["rank"]) for p in item["placements"]]) for item in done["list"]],
                         [("衬衫作为", [("form", 1), ("detail", 2)]), ("毛衣照常", [("detail", 1), ("form", 2)])])
        for item in done["list"]:
            original = self.original(studio, item)
            self.assertEqual({key: item[key] for key in original}, original)
        texts = [text for _, text in self.texts()]
        self.assertEqual([sum(fragment in text for text in texts) for fragment in (SWAP, CUFF)], [1, 1])
        self.assertFalse(any(SWAP in text and CUFF in text for text in texts))
        self.assertFalse(any("分界落到衬衫下摆" in text for text in texts), "归类用的作用说明不应发给创作者")

    def test_stand_in_judgments_and_text_only_evidence_are_marked(self):
        done = self.begin(notices=("执行端是模拟的",)).deliver("r1", None, self.reviews)
        self.assertEqual(done["notices"], [
            "执行端是模拟的", "凭画面才能确证的作用目前只有文字主张，没有看图核实", "6 条判断中有 6 条是替代数据，不代表专业质量",
        ])
        self.assertTrue(all(p["stand_in"] for item in done["list"] for p in item["placements"]))
        self.assertTrue(all(item["observed"]["stand_in"] and item["verdict"]["stand_in"] for item in done["list"]))
        self.assertEqual({t["level"] for item in done["list"] for t in item["observed"]["effects"].values()}, {"claimed"})
        unmarked = copy.deepcopy(self.reviews)
        del unmarked["rankings"][0]["stand_in"]
        self.assertIn("缺少字段：stand_in", self.studio().deliver("r1", None, unmarked)["reasons"][0])

    def test_r1_text_list_sends_no_picture_request(self):
        """R1：没有指定看图选稿，交文字清单，不发任何新请求。预览和制作用途照旧拒绝。"""
        studio = self.begin()
        before = self.texts()
        studio.deliver("r1", None, self.reviews)
        studio.deliver("r1", {"top": 1}, None)
        self.assertEqual(self.texts(), before)
        view = studio.harness.query("r1")
        requests = [r["request_id"] for p in view["positions"] for r in p["requests"]]
        tasks = [studio.query("r1", request)["request"]["task"] for request in requests]
        self.assertEqual({item["use"] for item in tasks}, {"ideation"})
        for use in ("preview", "production"):
            self.assertEqual(studio.harness.submit({**tasks[0], "use": use})["status"], "UNSUPPORTED")
        self.assertEqual((self.texts(), view["balance"]), (before, studio.harness.query("r1")["balance"]))

    def test_undelivered_branch_is_repaired_not_judged(self):
        """漏发：收到一半的那支不成候选、不判响应，建议修复送达。修好后进入清单，机会不加，成本照计。"""
        studio = self.begin({CUFF: "truncate"}, ask=self.lead())
        done = studio.deliver("r1")
        self.assertEqual((done["status"], done["complete"], len(done["list"]), done["not_listed"]), ("OK", False, 1, []))
        ((kind, position, gap),) = self.actions(done, "repair", "stop")
        self.assertEqual((kind, gap), ("repair", "undelivered"))
        broken = next(a["evidence"][0] for a in done["actions"] if a["target"] == position)
        self.assertIsNotNone(studio.query("r1", broken)["request"]["raw"])
        self.assertIn("还有 1 个位置没有收齐，见 actions", done["notices"])

        fixed = studio.redo("r1", broken, "packaging_error")
        self.assertEqual((fixed["complete"], fixed["balance"]), (True, {"calls": 1}))
        after = studio.deliver("r1")
        self.assertEqual((after["complete"], len(after["list"]), after["coverage"]["planned"]), (True, 2, 2))
        self.assertNotIn(broken, {item["request_id"] for item in after["list"]})

    def test_unknown_stays_unknown(self):
        """看不清：不猜归属，不进排序，照实列出并建议查原件，也不计入覆盖。"""
        lead = self.lead(**{"衬衫作为": {"effects": {"layer_boundary": "unknown", "cuff_exposure": "unknown"}, "response": "unknown"}})
        done = self.begin(ask=lead).deliver("r1")
        self.assertEqual([item["proposal"][:4] for item in done["list"]], ["毛衣照常"])
        (hidden,) = done["not_listed"]
        self.assertEqual(sorted(hidden["reasons"]), ["detail：归属待核：cuff_exposure 看不清", "form：归属待核：layer_boundary 看不清"])
        self.assertIn(("keep", hidden["id"], "evidence"), self.actions(done, "keep"))
        self.assertEqual({c["result"] for c in done["comparisons"]}, {"unknown"})
        self.assertEqual(done["coverage"]["effects"], {"confirmed": 0, "claimed": 2})
        self.assertEqual(self.original(self.studio(), hidden)["proposal"], hidden["proposal"])

    def test_all_rejected_is_delivered_as_an_empty_list(self):
        done = self.begin(ask=self.lead(**{"衬衫": {"verdict": "rejected", "basis": "不成立"}})).deliver("r1")
        self.assertEqual((done["status"], done["list"], len(done["not_listed"])), ("OK", [], 2))
        self.assertEqual({reason.split("：")[1] for item in done["not_listed"] for reason in item["reasons"]}, {"未达底线"})

    def test_draft_and_surplus_are_kept_aside(self):
        ideas = self.replies[SWAP]
        self.replies[SWAP] = [{**ideas[0], "key_relations": []}]
        self.replies[CUFF] = [*self.replies[CUFF], {**ideas[0], "proposal": "多出的一份"}]
        done = self.begin(ask=self.lead()).deliver("r1")
        self.assertEqual((done["complete"], len(done["list"]), len(done["drafts"]), len(done["surplus"])), (False, 1, 1, 1))
        self.assertEqual(self.actions(done, "repair", "stop"), [("repair", done["drafts"][0]["position"], "incomplete")])
        # 照建议去做，确实能补全。
        request = done["drafts"][0]["request_id"]
        self.assertIn(f"以 {request} 为前序重出（user_request）", next(a["reason"] for a in done["actions"] if a["kind"] == "repair"))
        self.replies[SWAP] = ideas
        studio = self.studio(ask=self.lead())
        self.assertEqual(studio.redo("r1", request, "user_request")["status"], "OK")
        self.assertEqual((len(studio.deliver("r1")["list"]), studio.deliver("r1")["drafts"]), (2, []))

    def test_unfinished_and_revoked_runs_are_not_reported_done(self):
        """结果不明先对账，未发项按计划继续；撤权后停止派发，已有方案照常组织。"""
        self.grant["concurrency"] = 1
        studio = self.begin({SWAP: "blind"}, ask=self.lead())
        waiting = studio.deliver("r1")
        self.assertEqual((waiting["status"], waiting["complete"], waiting["list"]), ("OK", False, []))
        self.assertEqual([(kind, gap) for kind, _, gap in self.actions(waiting, "pause", "explore", "stop")],
                         [("pause", "unclear"), ("explore", "unsent")])
        studio.revoke("r1", "local-user", "先停下")
        after = studio.deliver("r1")
        self.assertEqual([(kind, gap) for kind, _, gap in self.actions(after, "pause", "explore", "stop")],
                         [("pause", "unclear"), ("pause", "unsent")])
        self.assertEqual(len(self.texts()), 1)

    def test_reopening_gives_the_same_list_without_asking_or_generating(self):
        first = self.begin().deliver("r1", None, self.reviews)
        silent = self.studio(ask=lambda question: self.fail("不应再问"))
        smaller = silent.deliver("r1", {"total": 1})
        self.assertEqual((len(smaller["list"]), len(smaller["not_listed"])), (1, 1))
        self.assertEqual(silent.deliver("r1"), first)
        self.assertEqual(len(self.texts()), 2)
        self.assertIn(f"delivery/{first['delivery']}", silent.query("r1")["records"])
        saved = silent.query("r1", record=f"delivery/{first['delivery']}")
        self.assertEqual(saved["content"]["list"], first["list"])
        self.assertEqual(silent.query("r1", record="delivery/D-0")["status"], "NOT_FOUND")

    def test_same_question_is_asked_once_across_runs(self):
        """第 2.4 节第 4 条：同一问题、同一材料只问一次，未知也算回答，同项目其他运行沿用。"""
        lead = self.lead(**{"衬衫作为": {"response": "unknown"}})
        self.grant["limits"] = {"calls": 8}
        self.begin(ask=lead).deliver("r1")
        self.assertEqual(sorted(kind for kind, _ in self.asked), ["appraisal"] * 2 + ["observation"] * 2 + ["ranking"] * 2)
        second = self.begin(run_id="r2", ask=lambda question: self.fail("不应再问")).deliver("r2")
        self.assertEqual((second["status"], len(second["list"])), ("OK", 2))

    def test_answers_already_given_survive_an_interrupted_round(self):
        """问到第三个时断了：前两个答案已保存，第三个不再追问，补上其余判断即可继续。"""
        lead, calls = self.lead(), []

        def ask(question):
            calls.append(question.id)
            if len(calls) == 3:
                raise TimeoutError("没有等到回答")
            return lead(question)
        with self.assertRaises(TimeoutError):
            self.begin(ask=ask).deliver("r1")
        waiting = self.studio(ask=ask).deliver("r1")
        self.assertEqual((waiting["status"], len(waiting["needs"]), waiting["needs"][0]["question_id"]), ("NEEDS", 1, calls[2]))
        self.assertEqual(len(calls), 4)
        self.assertEqual(self.studio().deliver("r1", None, self.reviews)["status"], "OK")

    def test_partial_reviews_are_kept_and_the_rest_is_still_asked(self):
        self.begin()
        partial = {"schema": "reviews/1", "observations": self.reviews["observations"]}
        after = self.studio().deliver("r1", None, partial)
        self.assertEqual({item["kind"] for item in after["needs"]}, {"appraisal"})
        self.assertTrue(all(item["observed"] for item in after["candidates"]))
        self.assertEqual(self.studio().deliver("r1", None, self.reviews)["status"], "OK")

    def test_judgment_can_be_corrected_without_generating(self):
        """更正后按新判断重新组织，旧清单和旧判断仍可查。有误的更正不保存。"""
        studio = self.begin()
        first = studio.deliver("r1", None, self.reviews)
        wrong = copy.deepcopy(self.reviews)
        wrong["observations"][0]["effects"]["layer_boundary"] = "没有这一类"
        self.assertEqual(studio.deliver("r1", None, wrong)["status"], "INVALID_INPUT")
        twice = copy.deepcopy(self.reviews)
        twice["appraisals"].append({**twice["appraisals"][0], "verdict": "rejected"})
        self.assertIn("两份不同的判断", studio.deliver("r1", None, twice)["reasons"][0])
        stranger = copy.deepcopy(self.reviews)
        stranger["appraisals"][0]["by"] = "创作者"
        self.assertEqual(studio.deliver("r1", None, stranger)["status"], "INVALID_INPUT")
        self.assertEqual(studio.deliver("r1"), first)

        changed = copy.deepcopy(self.reviews)
        changed["rankings"][0]["order"].reverse()
        second = studio.deliver("r1", None, changed)
        self.assertNotEqual(second["delivery"], first["delivery"])
        self.assertEqual(self.studio().deliver("r1"), second)
        old = studio.query("r1", record=f"delivery/{first['delivery']}")["content"]
        self.assertEqual(old["list"], first["list"])
        question = changed["rankings"][0]["question_id"]
        kept = json.loads(studio.harness.store.fetch(old["judgments"][question]))
        self.assertEqual(kept["order"], self.reviews["rankings"][0]["order"])
        self.assertEqual(len(self.texts()), 2)

    def test_needs_a_plan_and_delivery_directions(self):
        studio = self.studio()
        self.assertEqual(studio.deliver("没有")["status"], "NOT_FOUND")
        del self.matrix["delivery_directions"]
        self.start(studio)
        refused = studio.deliver("r1")
        self.assertEqual((refused["status"], refused["reasons"]), ("INVALID_INPUT", ["矩阵没有声明交付方向，不能组织清单"]))

    def test_mistakes_are_answered_before_anything_is_asked(self):
        studio = self.begin(ask=lambda question: self.fail("不应先问"))
        for policy, reviews in (({"top": 0}, None), ({"level": "L9"}, None), ({"directions": ["没有"]}, None), ([], None), (None, [])):
            with self.subTest(policy=policy, reviews=reviews):
                self.assertEqual(studio.deliver("r1", policy, reviews)["status"], "INVALID_INPUT")
        self.assertFalse([name for name in studio.harness.query("r1")["records"] if name.startswith("question/")])


class ReadingOrderTest(ReviewCase):
    """换一个专业：作用凭文字即可确证。内核不改。"""

    case = "reading-order"

    def setUp(self):
        super().setUp()
        self.begin()
        self.done = self.studio().deliver("r1", None, self.reviews)
        self.name = {item["id"]: item["proposal"][:4] for item in [*self.done["list"], *self.done["not_listed"]]}

    def placed(self, done):
        return {
            self.name[item["id"]]: {p["direction"]: (p["rank"], sorted(self.name[m] for m in p["members"])) for p in item["placements"]}
            for item in done["list"]
        }

    def test_non_transitive_and_transitive_groups_side_by_side(self):
        """R5：阅读先后上首尾不可互换，三份都不合并；证据呈现上两两可互换，才共用一个代表。"""
        self.assertEqual(self.placed(self.done), {
            "先列面料": {"reading": (1, []), "trust": (1, [])},
            "开头写雨": {"reading": (2, []), "trust": (2, ["从旧外套", "先写出门"])},
            "从旧外套": {"reading": (3, [])},
        })
        (hidden,) = self.done["not_listed"]
        self.assertEqual(self.name[hidden["id"]], "先写出门")
        self.assertEqual(len(hidden["reasons"]), 2)
        self.assertEqual(self.original(self.studio(), hidden)["proposal"], hidden["proposal"])
        wider = self.studio().deliver("r1", {"top": 4})
        self.assertEqual((len(wider["list"]), wider["not_listed"]), (4, []))

    def test_same_direction_keeps_the_plan_and_names_the_shared_premise(self):
        """同向：两项有响应的任务确证同向，没响应的那份不算一条路径。只提示查前提，不改派、不加跑。"""
        (found,) = self.done["convergence"]
        self.assertEqual((found["effect"], found["level"], found["shared_defaults"]), ("scene_first", "confirmed", ["open_with_scene"]))
        self.assertEqual(sorted(self.name[key] for key in found["candidates"]), ["从旧外套", "开头写雨"])
        (action,) = [a for a in self.done["actions"] if a["target"] == "reading_order=scene_first"]
        self.assertEqual((action["kind"], sorted(action["evidence"])), ("keep", sorted(found["candidates"])))
        self.assertEqual(len(self.texts()), 4)
        self.assertIn(("keep", next(k for k, v in self.name.items() if v == "先写出门"), "unresponsive"), self.actions(self.done, "keep"))

    def test_level_and_limits_come_from_the_same_pool(self):
        studio = self.studio()
        deep = studio.deliver("r1", {"level": "L3"}, self.reviews)
        self.assertEqual({d["direction"]: d["level"] for d in deep["directions"]}, {"opening": "L3", "trust": "L2"})
        self.assertEqual(list(self.placed(studio.deliver("r1", {"top": 1}))), ["先列面料"])
        two = studio.deliver("r1", {"total": 2, "directions": ["trust", "reading"]})
        self.assertEqual(list(self.placed(two)), ["先列面料", "开头写雨"])
        self.assertEqual(studio.deliver("r1"), {**self.done, "unused_answers": []})
        self.assertEqual(len(self.done["unused_answers"]), 4)
        for item in (deep, two):
            self.assertEqual((item["coverage"], item["cells"]), (self.done["coverage"], self.done["cells"]))
        self.assertEqual(len(self.texts()), 4)

    def test_correction_not_used_this_time_is_not_saved(self):
        """看 L2 时顺手改了 L3 的排序：这次没有用到、无从核对，不保存，并列在 unused_answers。"""
        studio = self.studio()
        deep = studio.deliver("r1", {"level": "L3"}, self.reviews)
        broken = copy.deepcopy(self.reviews)
        target = next(item for item in broken["rankings"] if item["question_id"] not in self.done["judgments"])
        target["order"] = [["C-不存在"]]
        self.assertIn(target["question_id"], studio.deliver("r1", None, broken)["unused_answers"])
        self.assertEqual(studio.deliver("r1", {"level": "L3"}), {**deep, "unused_answers": []})


if __name__ == "__main__":
    unittest.main()
