"""C08 反馈改派：同一份证据，只有条件齐全才给出替换，而且只换留下的那一项。"""

import unittest
from dataclasses import replace

from support import review_rules
from test_evidence import Eyes

from cie import plan, reassign
from contracts.codec import digest, parse
from contracts.review import USER
from contracts.search import Matrix, RequiredTask

ONE, TWO, KEPT = ("a1", "Invert"), ("a2", "Vary"), ("b", "Vary")
LACK = [{"relation": "ra", "effect": "e2"}]
FILL = {"op": "Transfer", "text": "借垂落的机制收尾", "scope": "整身", "fills": LACK}
PROBE = {"candidate": "甲", "view": "v", "change": "去掉颜色", "tells": "仍在腰部就是真同向"}


def rules(fill=FILL, more=(), defaults=()):
    """甲乙都改变 ra，各属一个方向。留下的任务改变 rb。fill 是专业方预先提供、没有入选的替代。"""
    found = review_rules("preview", defaults=defaults)
    found["search_directions"] = [
        {"id": "a1", "relation": "ra", "operators": [{"op": "Invert", "text": "对调主次", "scope": "整身"}, *([fill] if fill else []), *more]},
        {"id": "a2", "relation": "ra", "operators": [{"op": "Vary", "text": "改变比例", "scope": "长短"}]},
        {"id": "b", "relation": "rb", "priority": 2, "operators": [{"op": "Vary", "text": "改变袖口", "scope": "袖口"}]}]
    found["views"] = [{"id": "v", "text": "全身"}, {"id": "w", "text": "背面"}]
    for item in found["relations"]:
        item["views"] = ["v"]
    return found


def aimed(name, fill=None):
    """方向 name 原有的操作也写明适合补这个缺口。"""
    found = rules(fill=fill)
    next(item for item in found["search_directions"] if item["id"] == name)["operators"][0]["fills"] = LACK
    return found


def linked():
    """甲、乙同时考虑 rb。"""
    found = rules()
    for item in found["search_directions"][:2]:
        item["operators"][0]["links"] = ["rb"]
    return found


class Board(Eyes):
    """甲、乙已返回并各有一张全身图，袖口那项留着。answers 是主责和用户的回答，按问到的次序给。"""

    def __init__(self, works=None, given=None, answers=("confirmed", "confirmed"), **changes):
        works = works or {"甲": {"task": ONE, "effects": {"ra": "e1"}}, "乙": {"task": TWO, "effects": {"ra": "e1"}}}
        super().__init__(works, {name: {"v": f"{name}图"} for name in works}, matrix=given or rules(), **{
            "opportunities": 3, "mode": "FEEDBACK_REASSIGN", "wanted": LACK, "wait_s": 60, **changes})
        self.answers, self.left, self.probes = answers, {"calls": 9, "images": 9}, ()

    def weigh(self, places=None, levels=None):
        """问到什么答什么，直到没有新问题，返回最后的结论和问过的问题。"""
        places = self.places(**places) if places else None
        state, findings, agreed, questions = self.follow(places, **levels or {}).state, [], [], []
        waiting = iter(self.answers)
        while True:
            found = reassign(self.spec, self.rules, self.plan, state, self.left, findings, agreed, self.probes, self.previews())
            assert found.status in ("OK", "NEEDS"), found.reasons
            asked = [*found.needs, *found.offers]
            answer = next(waiting, None) if asked else None
            if answer is None:
                return found, questions
            questions += asked
            given = answer if isinstance(answer, dict) else {"answer": answer}
            base = {"question_id": asked[0].id, "by": asked[0].answer_by, "stand_in": False, **given}
            agreed.append(base) if asked[0].answer_by == USER else findings.append({**base, "basis": "看过"})


class ConditionTest(unittest.TestCase):
    def test_only_the_spare_chance_is_replaced(self):
        board = Board()
        found, asked = board.weigh()
        self.assertEqual([item.kind for item in asked], ["finding", "reassign"])
        change, rows = found.change, {f"{row.batch}/{row.opportunity}": row.task_id for row in board.plan.rows}
        self.assertEqual((change.opportunity, change.planned), (board.plan.held[0], rows[board.plan.held[0]]))
        self.assertEqual((board.tasks[KEPT].id, change.task.text), (change.planned, FILL["text"]))
        self.assertNotIn(change.task.id, rows.values())
        self.assertEqual((change.ground, change.effect, change.candidates, change.stand_in), ("converged", "e1", ("乙", "甲"), False))
        self.assertEqual((change.finding, change.confirmation), tuple(item.id for item in asked))

    def test_same_evidence_under_two_policies(self):
        """同一份证据和回答：预先规划不问、不换，反馈模式才换。计划选出的任务相同。"""
        works = {"甲": {"task": ONE, "effects": {"ra": "e1"}}, "乙": {"task": TWO, "effects": {"ra": "e1"}}}
        planned, reactive = Board(works, mode="PREPLAN"), Board(works)
        self.assertEqual([row.task_id for row in planned.plan.rows], [row.task_id for row in reactive.plan.rows])
        found, asked = planned.weigh()
        self.assertEqual((found.change, found.waiting, asked, found.reasons, planned.plan.held), (None, (), [], ("预先规划模式不改派",), ()))
        self.assertIsNotNone(reactive.weigh()[0].change)

    def test_every_missing_condition_keeps_the_plan(self):
        """缺一条就不换。已有结论的不再等，还可能变的写明在等什么。"""
        same = {"甲": {"task": ONE, "effects": {"ra": "e1"}}, "乙": {"task": TWO, "effects": {"ra": "e1"}}}

        def work(name, **changes):
            return {**same, name: {**same[name], **changes}}
        cases = {
            "缺口已经补上": (Board(work("乙", effects={"ra": "e2"})), {}, "都已有合格选择"),
            "两项结果不同": (Board(work("乙", effects={"ra": "e3"})), {}, "没有两项不同任务"),
            "一项只有文字主张": (Board(), {"levels": {"乙": "claimed"}}, "没有两项不同任务"),
            "一项没有响应": (Board(work("乙", response="none")), {}, "没有两项不同任务"),
            "一项没有核实送达": (Board(), {"places": {"乙": {"visible": False}}}, "没有两项不同任务"),
            "没有替代任务": (Board(given=rules(fill=None)), {}, "没有预先提供"),
            "替代不是冲着缺口的": (Board(given=rules(fill={**FILL, "fills": [{"relation": "ra", "effect": "e3"}]})), {}, "没有预先提供"),
            "替代放不下": (Board(given=rules(fill={**FILL, "cost": {"fee": 1}})), {}, "没有预先提供"),
            "替代的份数超了": (Board(given=rules(fill={**FILL, "outputs": 2})), {}, "没有预先提供"),
            "合适的做法已经用过": (Board(given=aimed("a2")), {}, "没有预先提供"),
            "留下的本来就冲着缺口": (Board(given=aimed("b", fill=FILL)), {}, "不必换"),
            "同向的正是所缺的那种": (Board({name: {**item, "effects": {"ra": "e2"}, "verdict": "rejected"} for name, item in same.items()}), {}, "没有两项不同任务"),
            "同向的是另一项关系": (Board({
                "甲": {"task": ONE, "effects": {"ra": "e1", "rb": "e1"}}, "乙": {"task": TWO, "effects": {"ra": "e3", "rb": "e1"}}},
                linked()), {}, "没有两项不同任务"),
            "主责说不成立": (Board(answers=("rejected",)), {}, "不成立"),
            "主责分不清": (Board(answers=("unknown",)), {}, "按未知处理"),
            "用户不同意": (Board(answers=("confirmed", "rejected")), {}, "没有同意"),
            "用户跳过": (Board(answers=("confirmed", "skipped")), {}, "没有同意"),
        }
        for name, (board, changes, reason) in cases.items():
            with self.subTest(name):
                found, _ = board.weigh(**changes)
                self.assertEqual((found.change, found.waiting), (None, ()), found)
                self.assertIn(reason, " ".join(found.reasons))
        waits = {
            "还没返回": (Board(), {"places": {"乙": {"state": "unclear", "candidates": ()}}}, "没有收齐"),
            "可能就是缺的那种": (Board(work("乙", effects={"ra": "unknown"})), {}, "先查原件"),
            "正是缺的那种而待核": (Board(work("乙", effects={"ra": "e2"}, verdict="pending")), {}, "先查原件"),
            "主责还没核对": (Board(answers=()), {}, "等主责核对"), "用户还没确认": (Board(answers=("confirmed",)), {}, "等用户看图"),
        }
        for name, (board, changes, reason) in waits.items():
            with self.subTest(name):
                found, _ = board.weigh(**changes)
                self.assertIsNone(found.change)
                self.assertIn(reason, " ".join(found.waiting))

    def test_repeats_inside_one_task_are_not_two_paths(self):
        """同一任务返回两份、或多个位置都同向，仍只算一条路径。"""
        works = {"甲": {"task": ONE, "effects": {"ra": "e1"}}, "甲二": {"task": ONE, "effects": {"ra": "e1"}},
                 "乙": {"task": TWO, "effects": {"ra": "e3"}}}
        found, asked = Board(works).weigh()
        self.assertEqual((found.change, asked), (None, []))
        self.assertIn("没有两项不同任务", found.reasons[0])

    def test_a_version_the_lead_rewrote_is_not_what_the_task_produced(self):
        """乙的原返与甲不同，主责改出的一版才相同：不算两项任务同向。"""
        works = {"甲": {"task": ONE, "effects": {"ra": "e1"}}, "乙": {"task": TWO, "effects": {"ra": "e3"}}, "乙改": {"task": TWO, "effects": {"ra": "e1"}}}
        self.assertIsNotNone(Board(works).weigh()[0].change, "都是原返时才算")
        found, asked = Board(works).weigh({"乙": {"revised": ("乙改",)}})
        self.assertEqual((found.change, asked), (None, []))

    def test_a_replacement_takes_no_more_than_the_chance_it_replaces(self):
        """余额再多，替代任务要的份数和资源也不能超过原任务。余额已经不够时也不换。"""
        for left, enough in (({"calls": 0, "images": 9}, False), ({"calls": 1, "images": 9}, False), ({"calls": 2, "images": 0}, False), ({"calls": 2, "images": 1}, True)):
            with self.subTest(left):
                board = Board()
                board.left = left
                found, asked = board.weigh()
                self.assertEqual((found.change is not None, bool(asked)), (enough, enough))
                self.assertEqual("余量不够改派" in "".join(found.reasons), not enough)
        for extra, fits in (({}, True), ({"cost": {"fee": 1}}, False), ({"outputs": 2}, False)):
            with self.subTest(extra):
                board = Board(given=rules(fill={**FILL, **extra}), max_outputs=9)
                board.left = {"calls": 99, "images": 99, "fee": 99}
                self.assertEqual(board.weigh()[0].change is not None, fits)

    def test_fewer_pictures_do_not_pay_for_more_outputs(self):
        """总执行次数同是 4：原任务一份三个视图，替代任务两份各一个视图。份数超了就不换，反过来出图多了也不换。"""
        for old, new, wide, fits in ((1, 2, "rb", False), (2, 1, "ra", False), (2, 2, "rb", True)):
            with self.subTest(old=old, new=new, wide=wide):
                found = rules(fill={**FILL, "outputs": new})
                found["search_directions"][2]["operators"][0]["outputs"] = old
                found["views"] += [{"id": "x", "text": "侧面"}]
                next(item for item in found["relations"] if item["id"] == wide)["views"] = ["v", "w", "x"]
                works = {"甲": {"task": ONE, "effects": {"ra": "e1"}}, "乙": {"task": TWO, "effects": {"ra": "e1"}}}
                board = Board(works, found, max_outputs=9)
                board.pictures = {name: {view: f"{name}{view}图" for view in "vwx"} for name in works}
                board.left = {"calls": 99, "images": 99}
                self.assertEqual(board.weigh()[0].change is not None, fits)

    def test_the_best_replacement_does_not_depend_on_input_order(self):
        """几项替代都合适时，先选能多覆盖一个方向的，与声明次序无关。"""
        other = {**FILL, "text": "换个对象垂落", "scope": "下装"}
        picked = set()
        for more in ([other], []):
            given = rules(more=more)
            given["search_directions"].append({"id": "z", "relation": "ra", "priority": 3, "operators": [{**FILL, "scope": "背面", "text": "从背面收尾"}]})
            if not more:
                given["search_directions"][0]["operators"].insert(0, other)
                given["search_directions"].reverse()
            picked.add(Board(given=given).weigh()[0].change.task.text)
        self.assertEqual(picked, {"从背面收尾"})

    def test_the_user_must_have_something_to_look_at(self):
        """依据成立，但有一版的图打不开，或这项关系不靠图确证：主责和用户都不问。"""
        lost = Board()
        state = lost.follow().state
        views = [{**item, "lost": item["candidate"] == "乙"} for item in lost.previews()]
        found = reassign(lost.spec, lost.rules, lost.plan, state, lost.left, previews=views)
        self.assertEqual((found.needs, found.offers, found.waiting), ((), (), ()))
        self.assertIn("乙 在 ra 上没有对应的图可看", found.reasons[0])
        given = rules()
        given["relations"][0] |= {"views": [], "confirmed_by": "text"}
        found, asked = Board(given=given).weigh()
        self.assertEqual((found.change, found.waiting, asked), (None, (), []))
        self.assertIn("没有对应的图可看", found.reasons[0])

    def test_poor_quality_alone_is_not_a_reason_to_change(self):
        """缺的那种已经出现但不合格：不同向就不换。另外两项同向的才换。"""
        only = {"甲": {"task": ONE, "effects": {"ra": "e1"}}, "乙": {"task": TWO, "effects": {"ra": "e2"}, "verdict": "rejected"}}
        self.assertIsNone(Board(only).weigh()[0].change)

    def test_the_result_of_the_replacement_does_not_undo_its_grounds(self):
        """替代任务返回并补上缺口之后重算，依据仍在，换的还是同一项。"""
        board = Board()
        first, _ = board.weigh()
        state = board.follow().state
        place, (name, kept) = board.plan.held[0], next(iter(state.features.items()))
        task = first.change.task
        filled = replace(kept, candidate="丙", task_id=task.id, traits={
            key: replace(trait, effect="e2" if key == "ra" else trait.effect) for key, trait in kept.traits.items()})
        later = replace(
            state, tasks={**state.tasks, task.id: task}, features={**state.features, "丙": filled},
            verdicts={**state.verdicts, "丙": replace(state.verdicts[name], candidate="丙")},
            progress={**state.progress, f"{place}/s1": replace(
                state.progress[f"{place}/s1"], task_id=task.id, state="returned", candidates=("丙",), sent=True, visible=True)})
        board.follow = lambda places=None: type("Now", (), {"state": later})
        self.assertEqual(board.weigh()[0].change, first.change)

    def test_tasks_that_differ_only_in_a_parameter_are_told_apart(self):
        """两项已做的、留下的和替代的，文字都相同，只差变化幅度：主责和用户的问句里都分得清，参数改了就是新问题。"""
        def asked(second="突破"):
            given = rules(fill={**FILL, "op": "Vary", "text": "调整分界", "parameters": {"radicality": ["显著"]}})
            for item, how in zip(given["search_directions"], ("轻微", second, "中等")):
                own = item["operators"][0]
                own |= {"text": "调整分界", "parameters": {"radicality": [how]}}
            return Board(given=given).weigh()[1]
        lead, user = asked()
        for how in ("轻微", "突破", "显著"):
            self.assertIn(f"变化幅度：{how}", lead.text)
        self.assertIn("改为尝试“调整分界”（操作：变化；作用范围：整身；变化幅度：显著）", user.text)
        self.assertIn("原来的“调整分界”（操作：变化；作用范围：袖口；变化幅度：中等）", user.text)
        self.assertNotEqual(lead.id, asked("极端")[0].id)

    def test_changed_evidence_needs_new_answers(self):
        """图或作用变了就是新问题，旧的核对和确认都不再算数。只改依据文字的照旧。"""
        ids = [[item.id for item in Board(given=given).weigh()[1]] for given in (rules(), rules(fill={**FILL, "text": "换一种说法"}))]
        self.assertFalse(set(ids[0]) & set(ids[1]))
        both = {"甲": {"task": ONE, "effects": {"ra": "e1", "rb": "e1"}}, "乙": {"task": TWO, "effects": {"ra": "e1"}}}
        self.assertFalse(set(ids[0]) & {item.id for item in Board(both).weigh()[1]})
        worded = {"甲": {"task": ONE, "effects": {"ra": "e1"}, "text": "甲"}, "乙": {"task": TWO, "effects": {"ra": "e1"}, "verdict": "rejected"}}
        self.assertEqual(ids[0], [item.id for item in Board(worded).weigh()[1]])


class LimitTest(unittest.TestCase):
    """两项任务结果不同，但共同沿用的默认前提挡住了缺口。"""

    OPENS = {"op": "Relax", "text": "放开腰线", "scope": "整身", "opens": "waist", "fills": LACK}

    def board(self, source="template", directions=("a1", "a2"), **changes):
        """规划时主责答“不构成限制”，看过原件才发现它挡住了缺口。"""
        default = {"id": "waist", "text": "默认突出腰线", "source": source, "directions": list(directions)}
        works = {"甲": {"task": ONE, "effects": {"ra": "e1"}}, "乙": {"task": TWO, "effects": {"ra": "e3"}}}
        return Board(works, rules(fill=None, more=(self.OPENS,), defaults=(default,)), **changes)

    def test_a_shared_default_found_to_block_the_need_can_be_opened(self):
        found, asked = self.board().weigh()
        self.assertEqual((found.change.ground, found.change.limit, found.change.task.opens), ("limit", "waist", "waist"))
        self.assertIn("默认突出腰线", asked[0].text)
        self.assertIn("限制", asked[1].text)

    def test_one_task_under_the_default_is_not_enough(self):
        found, asked = self.board(directions=("a1",)).weigh()
        self.assertEqual((found.change, asked), (None, []))

    def test_firm_boundaries_are_never_offered(self):
        for source, extra in (("commission", {}), ("professional", {}), ("template", {"fixed": [{"id": "f", "text": "腰线", "locks": ["waist"]}]})):
            with self.subTest(source, **extra):
                found, asked = self.board(source, **extra).weigh()
                self.assertEqual((found.change, asked), (None, []))


class SpareTest(unittest.TestCase):
    """规划时留下哪一项。"""

    def held(self, given=None, **changes):
        given = given or rules()
        base = Board(given=given, works={"甲": {"task": ONE, "effects": {}}})
        result = plan(replace(base.spec, **{"required": (), **changes}), given, {}, {"calls": 9})
        tasks = {task.id: task for task in result.plan.tasks}
        return [tasks[row.task_id].direction for row in result.plan.rows if f"{row.batch}/{row.opportunity}" in result.plan.held]

    def test_the_last_row_is_kept_unless_it_is_the_one_aimed_at_the_need(self):
        self.assertEqual(self.held(), ["b"])
        aimed = rules()
        aimed["search_directions"][2]["operators"][0]["fills"] = LACK
        self.assertNotEqual(self.held(aimed), ["b"])

    def test_required_rows_and_small_plans_keep_nothing_back(self):
        self.assertNotEqual(self.held(required=(RequiredTask("b"),)), ["b"])
        self.assertEqual(self.held(required=(RequiredTask("a1"), RequiredTask("a2"), RequiredTask("b"))), [])
        self.assertEqual(self.held(opportunities=2, max_outputs=2), [])

    def test_a_discovery_reservation_is_never_the_spare(self):
        self.assertEqual(self.held(opportunities=4, max_outputs=4, discovery=1), ["b"])

    def test_the_only_way_to_open_a_limit_is_not_given_up(self):
        given = rules(defaults=({"id": "waist", "text": "默认突出腰线", "source": "template", "directions": ["b"]},))
        given["search_directions"][2]["operators"] = [{"op": "Relax", "text": "放开", "scope": "袖口", "opens": "waist"}]
        base = Board(works={"甲": {"task": ONE, "effects": {}}})
        spec = replace(base.spec, required=(), matrix_ref=digest(parse(Matrix, given)))
        need_answer = plan(spec, given, {}, {"calls": 9}).needs[0]
        found = plan(spec, given, {}, {"calls": 9}, [{"question_id": need_answer.id, "answer": "confirmed", "by": "主责", "basis": "核过"}]).plan
        tasks = {task.id: task for task in found.tasks}
        kept = next(tasks[row.task_id] for row in found.rows if f"{row.batch}/{row.opportunity}" in found.held)
        self.assertIsNone(kept.opens)
        # 另两项都必保时，宁可不留。
        must = replace(spec, required=(RequiredTask("a1"), RequiredTask("a2")))
        found = plan(must, given, {}, {"calls": 9}, [{"question_id": need_answer.id, "answer": "confirmed", "by": "主责", "basis": "核过"}]).plan
        self.assertEqual((len(found.rows), found.held), (3, ()))

    def test_feedback_needs_its_terms_in_writing(self):
        given = rules()
        base = Board(given=given).spec
        for change, message in (({"wanted": ()}, "wanted"), ({"wait_s": None}, "wait_s")):
            found = plan(replace(base, **change), given, {}, {"calls": 9})
            self.assertEqual((found.status, message in found.reasons[0]), ("INVALID_INPUT", True))
        for wanted in ([{"relation": "rx", "effect": "e1"}], [{"relation": "ra", "effect": "e9"}], [{"relation": "ra", "effect": "e2", "count": 0}], LACK * 2):
            with self.subTest(wanted), self.assertRaises(AssertionError):
                Board(wanted=wanted)


class AblationTest(unittest.TestCase):
    """现有的图分不清时，一次对照的三种处置。"""

    def board(self, *answers, state=None, **found):
        board = Board(answers=({"answer": "unknown", "probe": PROBE}, *answers))
        if state:
            first = Board(answers=()).weigh()[0].needs[0]
            board.probes = ({"question_id": first.id, "probe": PROBE, "state": state, **found},)
        return board.weigh()

    def outcome(self, found):
        return [item.outcome for item in found.ablations]

    def test_asked_only_when_the_answer_would_change_the_decision(self):
        found, _ = self.board()
        self.assertEqual((found.change, self.outcome(found)), (None, ["run"]))
        self.assertEqual(self.outcome(self.board(state="pending")[0]), ["waiting"])

    def test_told_apart(self):
        found, asked = self.board("confirmed", "confirmed", state="done", ref="r")
        self.assertEqual((found.change is None, self.outcome(found), [q.kind for q in asked]), (False, ["told"], ["finding", "finding", "reassign"]))
        self.assertIn("去掉颜色", asked[1].text)
        found, _ = self.board("rejected", state="done", ref="r")
        self.assertEqual((found.change, found.waiting, self.outcome(found)), (None, (), ["told"]))
        self.assertEqual(self.outcome(self.board(state="done", ref="r")[0]), ["waiting"], "图出了，主责还没看")

    def test_a_later_wish_does_not_rename_what_was_done(self):
        """对照做过之后主责又改了提议：问句仍写实际改过的那一处，也不再做第二次。"""
        board = Board(answers=({"answer": "unknown", "probe": {**PROBE, "change": "换个背景"}},))
        first = Board(answers=()).weigh()[0].needs[0]
        board.probes = ({"question_id": first.id, "probe": PROBE, "state": "done", "ref": "r"},)
        found, _ = board.weigh()
        self.assertEqual((self.outcome(found), "去掉颜色" in found.needs[0].text, "换个背景" in found.needs[0].text), (["waiting"], True, False))

    def test_still_unknown_keeps_the_plan(self):
        for given in ({"answers": ("unknown",), "state": "done", "ref": "r"}, {"answers": (), "state": "none", "note": "余量不足"}):
            answers = given.pop("answers")
            found, _ = self.board(*answers, **given)
            self.assertEqual((found.change, found.waiting, self.outcome(found)), (None, (), ["unknown"]))

    def test_needless_when_it_would_change_nothing(self):
        """同一份核对，缺口已经补上就不必再对照。"""
        first = Board(answers=()).weigh()[0].needs[0]
        given = [{"question_id": first.id, "answer": "unknown", "by": "主责", "stand_in": False, "basis": "分不清", "probe": PROBE}]
        met = Board({"甲": {"task": ONE, "effects": {"ra": "e1"}}, "乙": {"task": TWO, "effects": {"ra": "e2"}}})
        found = reassign(met.spec, met.rules, met.plan, met.follow().state, met.left, given, previews=met.previews())
        self.assertEqual(self.outcome(found), ["needless"])
        planned = Board(mode="PREPLAN")
        self.assertEqual(self.outcome(reassign(planned.spec, planned.rules, planned.plan, planned.follow().state, {}, given)), ["needless"])

    def test_a_view_without_a_usable_picture_cannot_be_contrasted(self):
        """矩阵声明了背面，这一版没有背面图：没有底图可改，按未知处理，不去执行。"""
        found, asked = Board(answers=({"answer": "unknown", "probe": {**PROBE, "view": "w"}},)).weigh()
        self.assertEqual((found.change, found.waiting, self.outcome(found), len(asked)), (None, (), ["unknown"], 1))
        self.assertIn("没有可用的图", found.ablations[0].reason)

    def test_a_probe_outside_the_question_is_refused(self):
        first = Board(answers=()).weigh()[0].needs[0]
        board = Board()
        for wrong in ({"candidate": "别的"}, {"view": "没有这个视图"}):
            given = [{"question_id": first.id, "answer": "unknown", "by": "主责", "stand_in": False, "basis": "分不清", "probe": {**PROBE, **wrong}}]
            found = reassign(board.spec, board.rules, board.plan, board.follow().state, board.left, given, previews=board.previews())
            self.assertEqual(found.status, "INVALID_INPUT")


if __name__ == "__main__":
    unittest.main()
