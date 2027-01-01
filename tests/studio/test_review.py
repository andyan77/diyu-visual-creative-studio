"""I2：两个隔离分支从原返、观察和主责判断走到文字清单。逐项注入反例，核动作、清单与原件。"""

import copy
import json
import time
import unittest
from dataclasses import replace

from support import StudioCase, load

import cie
from contracts.codec import parse
from contracts.search import Commission, RequiredTask
from studio import review

SWAP, CUFF = "对调衬衫与毛衣的主次", "改变袖口露出的数量与节奏"


def judged(asked):
    """对重新问到的合格判断，替主责答合格。"""
    return {"question_id": asked["question_id"], "by": asked["answer_by"], "stand_in": True, "verdict": "qualified", "basis": "看过"}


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
        """样例没有的问题：观察改过之后重新问的合格判断，和合格候选变少之后的排序。"""
        self.assertIn(question.kind, ("appraisal", "ranking"))
        if question.kind == "appraisal":
            return judged({"question_id": question.id, "answer_by": question.answer_by})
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
            self.assertEqual({key: item.get(key) for key in original}, {**original, "note": None}, "说明一栏只留在原返里")
        texts = [text for _, text in self.texts()]
        self.assertEqual([sum(fragment in text for text in texts) for fragment in (SWAP, CUFF)], [1, 1])
        self.assertFalse(any(SWAP in text and CUFF in text for text in texts))
        self.assertFalse(any("分界落到衬衫下摆" in text for text in texts), "归类用的作用说明不应发给创作者")

    def test_stand_in_judgments_and_text_only_evidence_are_marked(self):
        done = self.begin(notices=("执行端是模拟的",)).deliver("r1", None, self.reviews)
        self.assertEqual(done["notices"], [
            "执行端是模拟的", "凭画面才能确证的作用目前只有文字主张，没有看图核实", "6 条判断中有 6 条是替代数据，不代表专业质量",
            "合格的 2 份里，实质不同的至少 1 种，最多 2 种，待核：1 对的作用还没有都确证，还没法核能不能互换",
        ])
        self.assertTrue(all(p["stand_in"] for item in done["list"] for p in item["placements"]))
        self.assertTrue(all(item["observed"]["stand_in"] and item["verdict"]["stand_in"] for item in done["list"]))
        self.assertEqual({t["level"] for item in done["list"] for t in item["observed"]["effects"].values()}, {"claimed"})
        unmarked = copy.deepcopy(self.reviews)
        del unmarked["rankings"][0]["stand_in"]
        self.assertIn("缺少字段：stand_in", self.studio().deliver("r1", None, unmarked)["reasons"][0])

    def test_r1_text_list_sends_no_picture_request(self):
        """R1：普通文字任务交文字清单，不发任何新请求。授权没写预览就不能出图，制作用途一律拒绝。"""
        studio = self.begin()
        before = self.texts()
        studio.deliver("r1", None, self.reviews)
        studio.deliver("r1", {"top": 1}, None)
        self.assertEqual(self.texts(), before)
        view = studio.harness.query("r1")
        requests = [r["request_id"] for p in view["positions"] for r in p["requests"]]
        tasks = [studio.query("r1", request)["request"]["task"] for request in requests]
        self.assertEqual({item["use"] for item in tasks}, {"ideation"})
        for use, status in (("preview", "DENIED"), ("production", "UNSUPPORTED")):
            self.assertEqual(studio.harness.submit({**tasks[0], "use": use})["status"], status)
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
        self.assertIn("还有 1 个位置没有收齐。怎样接着做，执行命令 deliver，看输出里的 actions", done["notices"])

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
        self.assertIn(f"以 {request} 为前序再执行（fill_gap）", next(a["reason"] for a in done["actions"] if a["kind"] == "repair"))
        self.replies[SWAP] = ideas
        studio = self.studio(ask=self.lead())
        self.assertEqual(studio.redo("r1", request, "fill_gap")["status"], "OK")
        after = studio.deliver("r1")
        self.assertEqual((after["complete"], len(after["list"]), after["drafts"]), (True, 2, done["drafts"]))

    def test_a_reasoned_refusal_is_an_answer_not_a_missing_idea(self):
        """创作者写明这个方向做不成立：答复算收齐，不自动重做，也不冒充方案。没有写原因的仍是缺内容。"""
        self.replies[SWAP] = [{"proposal": "不成立：两件都没有可以露出的层次", "key_relations": [], "conditions": [], "note": "可以改看袖口"}]
        studio = self.begin(ask=self.lead())
        done = studio.deliver("r1")
        self.assertEqual((done["complete"], len(done["list"]), done["drafts"]), (True, 1, []))
        _, matrix, plan, _ = studio._saved("r1")
        asked = replace(parse(Commission, self.commission), required=(RequiredTask("layer_roles"), RequiredTask("cuff_rhythm")))
        owed, = [item for item in review.fulfilled(asked, matrix, plan, studio._followed("r1"), {"complete": True})["lacking"] if item["kind"] == "required"]
        self.assertIn("做不成立：两件都没有可以露出的层次", owed["why"])
        self.assertIn("declined", owed["next"])
        refused, = done["declined"]
        self.assertEqual((refused["why"], refused["item"]["note"]), ("两件都没有可以露出的层次", "可以改看袖口"))
        self.assertEqual(self.actions(done, "repair"), [])
        said, = [a["reason"] for a in done["actions"] if a["target"] == refused["position"]]
        self.assertIn("做不成立：两件都没有可以露出的层次", said)
        sent = len(studio.query("r1")["positions"])
        self.assertEqual((studio.resume("r1")["status"], len(studio.query("r1")["positions"])), ("OK", sent), "不循环重试")
        self.assertNotIn(refused["request_id"], [item["request_id"] for item in done["list"]])
        self.replies[SWAP], self.grant["id"] = [{"proposal": "不成立：", "key_relations": [], "conditions": [], "note": "无"}], "g-empty"
        empty = self.begin(run_id="r2", ask=self.lead()).deliver("r2")
        self.assertEqual((empty["complete"], len(empty["drafts"]), "declined" in empty), (False, 1, False))
        self.assertIn("没有写明原因", empty["drafts"][0]["reason"])

    def test_draft_before_a_complete_idea_does_not_take_its_place(self):
        """同一返回里草稿在前、完整方案在后：名额归完整方案，草稿照留，不建议重出。"""
        whole = self.replies[SWAP][0]
        for draft in ({**whole, "key_relations": []}, {**whole, "conditions": [""]}, {**whole, "proposal": ["不是文字"]}):
            with self.subTest(draft=draft):
                self.grant["id"] = run = json.dumps(draft)[:60] + str(len(json.dumps(draft)))
                self.replies[SWAP] = [draft, whole, {**whole, "proposal": "真正多出的一份"}]
                studio = self.begin(run_id=run)
                done = studio.deliver(run, None, self.reviews)
                self.assertEqual((done["complete"], len(done["list"])), (True, 2))
                mine = next(item for item in done["list"] if item["proposal"] == whole["proposal"])
                self.assertEqual((mine["index"], self.original(studio, mine, run)), (1, whole))
                self.assertEqual([item["item"] for item in done["drafts"]], [draft])
                self.assertEqual([item["item"]["proposal"] for item in done["surplus"]], ["真正多出的一份"])
                self.assertEqual(self.actions(done, "repair"), [])

    def test_no_advice_that_harness_would_refuse(self):
        """撤权（整次或只撤一个位置）、授权到期、余量不足时，不建议派发或再执行，写明 Harness 给出的原因。"""
        def revoke_one(studio, run, position):
            studio.revoke(run, "local-user", "只停这一处", position["request_id"])

        def revoke_all(studio, run, position):
            studio.revoke(run, "local-user", "全部停下")

        def expire(studio, run, position):
            self.sessions[-1].clock = lambda: time.time() + 10 ** 6

        cases = [(fault, stop) for fault in ("reject", "truncate", "partial", "fail") for stop in (revoke_one, revoke_all, expire)]
        for fault, stop in [*cases, ("reject", None), ("truncate", None)]:
            name = f"{fault}-{stop and stop.__name__}"
            with self.subTest(name):
                self.grant.update(id=name, limits={"calls": 4 if stop else 2})
                studio = self.begin({SWAP: fault}, run_id=name)
                broken = next(p for p in studio.query(name)["positions"] if p["next"])
                if stop:
                    stop(studio, name, broken)
                done = studio.deliver(name)
                (action,) = [a for a in done["actions"] if a["target"] == broken["position"]]
                self.assertEqual(action["kind"], "pause")
                self.assertRegex(action["reason"], "只停这一处|全部停下|授权已到期|余量不足")
                self.assertEqual(self.actions(done, "repair", "explore", "stop"), [])

    def test_unfinished_and_revoked_runs_are_not_reported_done(self):
        """结果不明先对账，它占满并发时未发项须等；撤权后停止派发，已有方案照常组织。"""
        self.grant["concurrency"] = 1
        studio = self.begin({SWAP: "blind"}, ask=self.lead())
        waiting = studio.deliver("r1")
        self.assertEqual((waiting["status"], waiting["complete"], waiting["list"]), ("OK", False, []))
        self.assertEqual([(kind, gap) for kind, _, gap in self.actions(waiting, "pause", "explore", "stop")],
                         [("pause", "unclear"), ("pause", "unsent")])
        self.assertIn("并发上限 1", next(a["reason"] for a in waiting["actions"] if a["gap"] == "unsent"))
        studio.revoke("r1", "local-user", "先停下")
        after = studio.deliver("r1")
        self.assertEqual([(kind, gap) for kind, _, gap in self.actions(after, "pause", "explore", "stop")],
                         [("pause", "unclear"), ("pause", "unsent")])
        self.assertIn("未确认停止", next(a["reason"] for a in after["actions"] if a["gap"] == "unclear"))
        self.assertEqual(len(self.texts()), 1)

    def test_planned_positions_are_dispatched_only_while_allowed(self):
        """只规划未派发：放行时建议按计划派发，撤权、到期或余量不足后改为暂停并写明原因。"""
        def kinds(studio, run):
            return {(a["kind"], a["reason"].split("。")[-1]) for a in studio.deliver(run)["actions"]}

        self.matrix["search_directions"][0]["operators"][0]["cost"] = {"fee": 1}
        go = ("explore", "按原计划派发")
        for name, calls, stop, after in (
            ("撤", 2, lambda s: s.revoke("撤", "local-user", "先停下"), {("pause", "已撤权：先停下")}),
            ("期", 2, lambda s: setattr(self.sessions[-1], "clock", lambda: time.time() + 10 ** 6), {("pause", "授权已到期")}),
            # 同一授权的另一次运行用掉两次和全部费用，只有需要费用的那一项派不出去。
            ("余", 3, lambda s: self.start(self.studio(), "另一次"), {("pause", "余量不足：fee 需要 1，可用 0"), go}),
        ):
            with self.subTest(name):
                self.grant.update(id=name, limits={"calls": calls, "fee": 1})
                studio = self.studio()
                self.start(studio, name, dispatch=False)
                self.assertEqual(kinds(studio, name), {go})
                stop(studio)
                self.assertEqual(kinds(studio, name), after)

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
        """逐轮作答：先观察，再合格，再排序。每轮只给新的，前面答过的都保留。"""
        self.begin()
        def give(name):
            return self.studio().deliver("r1", None, {"schema": "reviews/1", name: self.reviews[name]})

        after = give("observations")
        self.assertEqual({item["kind"] for item in after["needs"]}, {"appraisal"})
        self.assertTrue(all(item["observed"] for item in after["candidates"]))
        self.assertEqual({item["kind"] for item in give("appraisals")["needs"]}, {"ranking"})
        self.assertEqual(give("rankings")["status"], "OK")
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

    def test_correcting_an_effect_drops_the_verdict_and_every_ranking_it_supported(self):
        """只更正一个候选的整身分界：它的合格判断先重新问，随后两个方向的排序都重新问，包括不看分界的袖口方向。"""
        studio = self.begin()
        first = studio.deliver("r1", None, self.reviews)
        changed = copy.deepcopy(self.reviews)
        (seen,) = [item for item in changed["observations"] if item["effects"]["layer_boundary"] == "hem_line"]
        seen["effects"]["layer_boundary"] = "waist_line"
        moved = next(item["id"] for item in first["list"] if item["observed"]["effects"]["layer_boundary"]["effect"] == "hem_line")

        after = studio.deliver("r1", None, changed)
        self.assertEqual([(item["kind"], item["subject"]) for item in after["needs"]], [("appraisal", moved)])
        self.assertEqual({item["id"] for item in after["candidates"] if not item["verdict"]}, {moved})
        after = studio.deliver("r1", None, {"schema": "reviews/1", "appraisals": [judged(after["needs"][0])]})
        self.assertEqual(sorted((item["kind"], item["subject"]) for item in after["needs"]), [("ranking", "detail"), ("ranking", "form")])
        self.assertNotIn("list", after)

        names = [item["id"] for item in first["list"]]
        ranked = [{"question_id": item["question_id"], "by": item["answer_by"], "stand_in": True, "order": [names],
                   "reasons": {name: "重新排过" for name in names}} for item in after["needs"]]
        done = studio.deliver("r1", None, {"schema": "reviews/1", "rankings": ranked})
        self.assertEqual((done["status"], {p["reason"] for item in done["list"] for p in item["placements"]}), ("OK", {"重新排过"}))
        self.assertEqual(studio.query("r1", record=f"delivery/{first['delivery']}")["content"]["list"], first["list"])
        # 改回原来的观察就是原来的问题，旧答案照常有效。
        self.assertEqual(studio.deliver("r1", None, self.reviews)["delivery"], first["delivery"])
        self.assertEqual(len(self.texts()), 2)

    def test_old_answers_sent_again_do_not_replace_the_new_verdict(self):
        """更正作用并重新判断后，再交旧的合格判断：不采用，也不影响新判断。合格与不合格各验一遍。"""
        # 同一项目会沿用已答过的问题，所以两种情形各更正成不同的作用。
        for name, first, second, effect in (("旧合格", "qualified", "rejected", "even"), ("旧不合格", "rejected", "qualified", "not_applicable")):
            with self.subTest(name):
                self.grant["id"] = name
                studio, old = self.begin(run_id=name), copy.deepcopy(self.reviews)
                for item in old["appraisals"]:
                    item.update(verdict=first, basis="旧判断")
                studio.deliver(name, None, old)
                seen = copy.deepcopy(self.reviews["observations"])
                for item in seen:
                    item["effects"]["cuff_exposure"] = effect
                asked = studio.deliver(name, None, {"schema": "reviews/1", "observations": seen})["needs"]
                self.assertEqual([item["kind"] for item in asked], ["appraisal"] * 2)
                new = [{**judged(item), "verdict": second, "basis": "新判断"} for item in asked]
                again = {"schema": "reviews/1", "appraisals": old["appraisals"]}

                waiting = studio.deliver(name, None, again)
                self.assertEqual((waiting["status"], {item["verdict"] and 1 for item in waiting["candidates"]}), ("NEEDS", {None}))
                settled = studio.deliver(name, None, {"schema": "reviews/1", "appraisals": new})
                after = studio.deliver(name, None, again)
                self.assertEqual({**after, "unused_answers": []}, settled)
                self.assertEqual(sorted(after["unused_answers"]), sorted(item["question_id"] for item in old["appraisals"]))
                views = after.get("candidates") or [*after["list"], *after["not_listed"]]
                self.assertEqual([(v["verdict"]["verdict"], v["verdict"]["basis"]) for v in views], [(second, "新判断")] * 2)

    def test_following_a_real_run_ignores_verdicts_on_corrected_effects(self):
        """真实运行的计划、进展和判断：旧判断混在任何位置重放，状态都与只收新判断时相同。"""
        for first, second in (("qualified", "rejected"), ("rejected", "qualified")):
            with self.subTest(旧=first, 新=second):
                self.grant["id"] = run = f"{first}-first"
                studio = self.begin(run_id=run)
                spec, matrix, plan, _ = studio._saved(run)
                pool = studio.harness.candidates(run)
                places = review.progress(plan, pool, lambda task, slot: None)

                def look(verdict, **effects):
                    seen = [{**item, "effects": {**item["effects"], **effects}} for item in self.reviews["observations"]]
                    needs = cie.observe(spec, matrix, plan.tasks, pool["candidates"], seen).needs
                    given = [{**judged({"question_id": q.id, "answer_by": q.answer_by}), "verdict": verdict} for q in needs]
                    return cie.observe(spec, matrix, plan.tasks, pool["candidates"], seen, given)

                old, new = look(first), look(second, cuff_exposure="even")
                features = [*old.features, *new.features]
                expected = review.follow(plan, matrix, places, features, new.verdicts)
                self.assertEqual({item.verdict for item in expected.state.verdicts.values()}, {second})
                for verdicts in ([*old.verdicts, *new.verdicts], [*new.verdicts, *old.verdicts], [*old.verdicts, *new.verdicts, *old.verdicts]):
                    self.assertEqual(review.follow(plan, matrix, places, features, verdicts), expected)
                self.assertEqual(review.follow(plan, matrix, places, features, old.verdicts).state.verdicts, {})

    def test_what_the_verdict_rests_on_stays_out_of_the_users_view(self):
        """依据摘要只供程序核对，不进清单，也不进待答时的候选。"""
        studio, fields = self.begin(), {"verdict", "by", "stand_in", "basis", "develop"}
        waiting = studio.deliver("r1", None, {**self.reviews, "rankings": []})
        done = studio.deliver("r1", None, self.reviews)
        for views in (waiting["candidates"], done["list"]):
            self.assertEqual([set(view["verdict"]) for view in views], [fields] * 2)

    def test_the_lead_can_change_the_verdict_without_touching_the_observation(self):
        """观察没变，主责直接更正合格判断：不重问合格，按新判断重新组织。"""
        first = self.begin().deliver("r1", None, self.reviews)
        changed = copy.deepcopy(self.reviews["appraisals"])
        changed[0].update(verdict="rejected", basis="再看，条件不成立")
        done = self.studio(ask=self.lead()).deliver("r1", None, {"schema": "reviews/1", "appraisals": changed})
        self.assertEqual((done["status"], len(done["list"]), len(done["not_listed"])), ("OK", 1, 1))
        self.assertEqual({reason.split("：", 1)[1] for reason in done["not_listed"][0]["reasons"]}, {"未达底线：再看，条件不成立"})
        self.assertEqual({kind for kind, _ in self.asked}, {"ranking"})
        self.assertNotEqual(done["delivery"], first["delivery"])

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


class PremiseTest(ReviewCase):
    """更正作用之后，以旧作用为前提的合格判断、互换判断和排序都不再沿用。"""

    case = "reading-order"

    def test_correcting_a_shared_effect_reopens_what_relied_on_it(self):
        self.begin()
        studio = self.studio()
        first = studio.deliver("r1", None, self.reviews)
        changed = {"schema": "reviews/1", "observations": copy.deepcopy(self.reviews["observations"])}
        for item in changed["observations"]:
            if item["effects"]["proof_place"] == "at_end":
                item["effects"]["proof_place"] = "beside"
        after = studio.deliver("r1", None, changed)
        self.assertEqual((after["status"], [item["kind"] for item in after["needs"]]), ("NEEDS", ["appraisal"] * 3))
        after = studio.deliver("r1", None, {"schema": "reviews/1", "appraisals": [judged(item) for item in after["needs"]]})
        self.assertEqual(after["status"], "NEEDS")
        kinds = [(item["kind"], item["subject"].split(":")[0]) for item in after["needs"]]
        # 互换以全部关键关系同向为前提，排序以全部实际作用为前提，两个方向都要重答，包括不看证据位置的阅读先后。
        self.assertEqual({kind: kinds.count(kind) for kind in set(kinds)}, {
            ("interchange", "reading"): 3, ("interchange", "trust"): 3, ("ranking", "reading"): 1, ("ranking", "trust"): 1,
        })
        self.assertEqual(studio.query("r1", record=f"delivery/{first['delivery']}")["content"]["list"], first["list"])
        # 改回原来的观察就是原来的问题，旧答案照常有效。
        self.assertEqual(studio.deliver("r1", None, self.reviews)["delivery"], first["delivery"])

    def test_correcting_only_the_evidence_reopens_nothing(self):
        self.begin()
        studio = self.studio()
        studio.deliver("r1", None, self.reviews)
        self.reviews["observations"][0]["basis"] = "换一处引文"
        self.assertEqual(studio.deliver("r1", None, self.reviews)["status"], "OK")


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
        self.assertEqual((found["effect"], found["shared_defaults"]), ("scene_first", ["open_with_scene"]))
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
