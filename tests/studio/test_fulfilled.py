"""做没做完（complete）和约定交齐没有（fulfilled）是两回事。资料受损时，能分开交的先交，缺的一直算缺。"""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from casting import WANTED, CastingCase
from visual import VisualCase

from contracts.codec import parse
from contracts.search import Chosen, Commission, RequiredTask
from studio import review
from studio.desk import Desk
from studio.receive import cea_id


class AgreedTest(CastingCase):
    def lines(self, done):
        return [(item["kind"], item["short"], item["next"].partition(" 补，")[0]) for item in done["lacking"]]

    def test_two_sent_five_promised_is_done_but_not_delivered(self):
        """两项必保、五项约定作用、两次机会。派完就算做完，还缺的三项如实报，补齐才算交齐。"""
        done = self.begin()
        self.assertEqual((done["complete"], done["fulfilled"]), (True, False))
        self.assertEqual(self.lines(done), [("wanted", 1, f"用 extend --fill scene={name}") for name in ("studio", "stage", "field")])
        self.assertEqual({(name, self.now.query("r1")[name]) for name in ("complete", "fulfilled")}, {("complete", True), ("fulfilled", False)})
        self.assertEqual(self.now.resume("r1")["lacking"], done["lacking"])
        page = Desk(self.now, "r1", stand_in=True).state({})
        self.assertEqual((page["complete"], page["fulfilled"], page["lacking"]), (True, False, done["lacking"]))
        self.assertEqual(self.extend(fill=WANTED)["status"], "OK")
        filled = self.now.deliver("r2")
        self.assertEqual((filled["complete"], filled["fulfilled"], "lacking" in filled), (True, True, False))
        self.assertEqual(self.got(use="idea"), 5, "一共只做五份构思，没有多派")

    def test_what_no_task_was_planned_for_is_told_before_sending(self):
        """五项约定作用只有两次机会：还没有派发，就写明哪三项没有排到任务。"""
        self.studio()
        planned = self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True, dispatch=False))
        told = {item["what"].partition("（scene=")[2].rstrip("）"): "没有排到专做它的任务" in item["why"] for item in planned["lacking"] if item["kind"] == "wanted"}
        self.assertEqual((told, self.got()), ({"home": False, "street": False, "studio": True, "stage": True, "field": True}, 0))

    def test_not_found_is_not_sent_to_mend_the_material(self):
        """必保的一项没有找到能成立的组合：资料没有坏，下一步是换种子再找。真做不了的才叫人去修资料。"""
        self.begin()
        _, matrix, plan, _ = self.now._saved("r1")
        way = matrix.search_directions[0]
        asked = replace(parse(Commission, self.commission), required=(RequiredTask(way.id, None, (Chosen("place", "没有这样的状态"),)),), wanted=())
        for why, step in (("这次没有排上：place=x，没有找到", "seed"), ("做不了：缺一项", "资料修好")):
            told = review.fulfilled(asked, matrix, replace(plan, unplanned=(f"必保任务 {way.id} {why}",)), self.now._followed("r1"), {"complete": True})
            self.assertFalse(told["fulfilled"])
            self.assertIn(why, told["lacking"][0]["why"])
            self.assertIn(step, told["lacking"][0]["next"])

    def test_everything_done_yet_all_of_one_kind(self):
        """计划都执行完，成果却落在同一种用途上：不能报交齐。"""
        self.studio()
        lead = self.lead
        self.now.ask = lambda question: {**lead(question), "effects": {"scene": "home", "cast": "calm"}} if question.kind == "observation" else lead(question)
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True))
        done = self.now.deliver("r1")
        self.assertEqual((done["complete"], done["fulfilled"]), (True, False))
        self.assertEqual([item["what"].partition("（scene=")[2].rstrip("）") for item in done["lacking"]], ["street", "studio", "stage", "field"])
        self.assertIn("现在合格的有 0 个", done["lacking"][0]["why"])
        short = self.extend(grant=self.another("little", calls=1, images=1), fill=[{"relation": "scene", "effect": "street"}])
        self.assertEqual(short["status"], "GAP")
        self.assertIn("需要", " ".join(short["reasons"]))

    def test_each_good_and_different_yet_a_use_is_missing(self):
        """两份都合格、彼此也不同，却漏了约定的一项用途：报缺。换进一份合格的，同一份清单里的版本、图和 CEA 都对得上，缺口才消。"""
        self.commission["wanted"] = [{"relation": "scene", "effect": name} for name in ("home", "studio")]
        done = self.begin()
        self.assertEqual((len(done["list"]), self.now.across("r1")["pairs"][0]["relation"]), (2, "complementary"))
        self.assertEqual((done["complete"], done["fulfilled"], [item["short"] for item in done["due"]]), (True, False, [0, 1]))
        self.ok(self.extend(fill=[{"relation": "scene", "effect": "studio"}], grant=self.another()))
        done = self.now.deliver("r2")
        self.assertEqual((done["fulfilled"], [item["short"] for item in done["due"]]), (True, [0, 0]))
        group = {name for item in done["due"] for name in item["have"]}
        listed = {item["id"]: item for item in done["list"]}
        self.assertEqual({self.scheme(name) for name in group}, {"home", "studio"})
        dossiers = self.now._look("r2")[2]
        for name in group:
            self.assertTrue(listed[name]["images"])
            self.assertEqual(listed[name]["images"], self.shown(name))
            self.assertEqual(listed[name]["cea"], cea_id(dossiers[name]))

    def told(self, run_id="r1"):
        """各入口现在怎样回答这两个问题，必须一样。返回（做完没有，交齐没有，还缺的种类）。"""
        done = self.now.deliver(run_id)
        page = [Desk(self.now, run_id, stand_in=True).state({})] if self.matrix.get("views") else []
        for told in (self.now.query(run_id), *page):
            self.assertEqual({name: told.get(name) or None for name in ("complete", "fulfilled", "lacking")}, {name: done.get(name) or None for name in ("complete", "fulfilled", "lacking")})
        return done["complete"], done["fulfilled"], [item["kind"] for item in done.get("lacking", ())]

    def three(self, faults=(), count=3, **agreed):
        """count 项任务、一样多的机会，依次是家里、街头、影棚、舞台、田野。faults 写哪几项做不成。"""
        self.commission = {**{name: value for name, value in self.commission.items() if name not in ("required", "wanted")}, "opportunities": count, **agreed}
        ways = self.matrix["search_directions"][0]["operators"] = self.matrix["search_directions"][0]["operators"][:count]
        return self.begin(faults={ways[number]["text"]: "fail" for number in faults})

    def place(self, operator):
        """做这项操作的是哪个机会。"""
        return next(f"b1/{row['opportunity']}" for row in self.now.query("r1")["plan"]["rows"] if row["operator"] == operator)

    def again(self):
        """把做不成的那一项再做一次。"""
        self.studio()
        failed, = [item for item in self.now.query("r1")["positions"] if item["state"] == "failed"]
        self.ok(self.now.redo("r1", failed["request_id"], "user_request"))
        return self.ok(self.now.resume("r1"))

    def test_the_two_questions_are_answered_apart(self):
        """做没做完、交没交齐，四种组合都有。约定两类用途，第三项是额外探索。"""
        wanted = [{"relation": "scene", "effect": name} for name in ("home", "street")]
        for faults, expected in (((), (True, True, [])), ((2,), (False, True, [])), ((0,), (False, False, ["wanted"]))):
            with self.subTest(faults):
                self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
                self.three(faults, wanted=wanted)
                self.assertEqual(self.told(), expected)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.verdicts["street"] = "rejected"
        self.three((), wanted=wanted)
        self.assertEqual(self.told(), (True, False, ["wanted"]))

    def test_the_rest_goes_on_after_the_agreed_is_there(self):
        """约定的都有了，不会因此停下或放弃没做完的那一项，也不多派：照常接着做，做完两样都成立。"""
        self.three((2,), wanted=[{"relation": "scene", "effect": name} for name in ("home", "street")])
        self.assertEqual(self.told(), (False, True, []))
        place, = [item for item in self.now.query("r1")["positions"] if item["state"] == "failed"]
        self.assertTrue(place["next"], "没做完的写在它自己的位置上")
        self.assertIn(place["position"], [item["target"] for item in self.now.deliver("r1")["actions"] if item["kind"] == "repair"])
        sent = self.got(use="idea")
        self.again()
        self.assertEqual((self.told(), self.got(use="idea")), ((True, True, []), sent + 1))

    def test_more_or_less_exploring_does_not_change_the_answer(self):
        """只多一项或少一项不是约定的探索，做成做不成，交齐没有都不变。"""
        ways = self.matrix["search_directions"][0]["operators"]
        for count, faults in ((2, ()), (3, ()), (3, (2,)), (5, ()), (5, (2, 3, 4))):
            with self.subTest(count=count, faults=faults):
                self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
                self.three(faults, count, wanted=[{"relation": "scene", "effect": name} for name in ("home", "street")])
                self.assertEqual(self.told(), (not faults, True, []))
                self.matrix["search_directions"][0]["operators"] = ways

    def test_a_must_that_is_not_ready_is_still_owed(self):
        """必保的一项没有收到、缺图、图有问题，都还算欠着，写明是哪一样。别的都做完也一样。"""
        for case, why in (("没有收到", "还没有完整方案"), ("缺图", "待补图"), ("图有问题", "待复验")):
            with self.subTest(case):
                self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
                self.wrong = {"home-full": "方扣画没了"} if case == "图有问题" else {}
                self.grant["limits"]["images"] = 1 if case == "缺图" else 18
                self.three((0,) if case == "没有收到" else (), required=[{"direction": "scene_play", "operator": "Vary"}])
                self.assertEqual(self.told(), (False, False, ["required"]))
                self.assertIn(why, self.now.query("r1")["lacking"][0]["why"])

    def test_a_must_is_there_while_another_is_not_ready(self):
        """缺图、做不成的是额外探索的那一项：必保的已经齐了，不算欠交，没做完的照写。"""
        for case in ("没有收到", "图有问题"):
            with self.subTest(case):
                self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
                self.wrong = {"studio-full": "方扣画没了"} if case == "图有问题" else {}
                self.three((2,) if case == "没有收到" else (), required=[{"direction": "scene_play", "operator": "Vary"}])
                self.assertEqual(self.told(), (False, True, []))

    def test_pictures_nobody_has_looked_at_are_not_enough(self):
        """图都收到了、还没有看过：能不能用不知道，先不报交齐。看过没有问题才算。"""
        self.commission = {name: value for name, value in self.commission.items() if name != "wanted"}
        self.studio()
        ran = self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True))
        self.assertEqual((ran["complete"], ran["fulfilled"]), (True, False))
        self.assertEqual(len(ran["lacking"]), 2)
        for item in ran["lacking"]:
            self.assertIn("还没有看过", item["why"])
            self.assertIn("deliver", item["next"])
        self.now.deliver("r1")
        self.assertEqual(self.told(), (True, True, []))

    def test_a_chance_carried_over_is_not_a_promise(self):
        """接续只为把没派出去的探索接着做：额度不够、还没有排进计划时，约定的仍然都有。答应补的缺项没有排进去，才算欠着。"""
        self.three(wanted=[{"relation": "scene", "effect": name} for name in ("home", "street")])
        extra, self.home = self.place("Reframe"), Path(self.enterContext(tempfile.TemporaryDirectory()))
        dispatch = self.studio()._dispatch
        self.now._dispatch = lambda run_id, kept, *rest, **more: dispatch(run_id, kept | {extra}, *rest, **more)
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True))
        self.assertEqual(self.told(), (False, True, []))
        self.studio()
        for run_id, asked, owed in (("r2", {"resumed": [extra]}, []), ("r3", {"fill": [{"relation": "scene", "effect": "studio"}]}, ["required"])):
            short = self.extend(run_id, grant=self.another(run_id, calls=1), **asked)
            self.assertEqual(short["status"], "GAP", short)
            told = self.now.query(run_id)
            self.assertEqual((told["complete"], told["fulfilled"], [item["kind"] for item in told.get("lacking", ())]), (False, not owed, owed), told.get("lacking"))
        self.ok(self.extend("r4", grant=self.another("r4"), resumed=[extra]))
        self.assertEqual(self.told("r4"), (True, True, []))

    def test_what_is_on_its_way_is_not_sent_twice(self):
        """专做某一类的那一项还没做完：先叫人把它做完，不直接叫人再占一次机会。做完仍不够，才说接续。"""
        self.three((0,), wanted=[{"relation": "scene", "effect": name} for name in ("home", "street")])
        self.assertTrue(self.now.query("r1")["lacking"][0]["next"].startswith("先照各位置的 next"))
        self.verdicts["home"] = "rejected"
        self.again()
        self.now.deliver("r1")
        self.assertTrue(self.now.query("r1")["lacking"][0]["next"].startswith("用 extend --fill scene=home"))

    def test_the_version_in_use_still_counts_while_another_is_made(self):
        """要求重出、还没有得到结果：用的仍是前一版。约定作用照它算，必保的那一项自己没做完，仍欠着。"""
        for agreed, expected in (({"wanted": [{"relation": "scene", "effect": "home"}]}, (False, True, [])),
                                 ({"required": [{"direction": "scene_play", "operator": "Vary"}]}, (False, False, ["required"]))):
            with self.subTest(agreed):
                self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
                self.three(**agreed)
                self.assertEqual(self.told(), (True, True, []))
                first = next(item for item in self.now.query("r1")["positions"] if item["position"] == f"{self.place('Vary')}/s1")["request_id"]
                self.studio({"": "fail"})
                self.now.redo("r1", first, "user_request")
                self.assertEqual(self.told(), expected)

    def test_words_alone_are_answered_the_same_everywhere(self):
        """不出图、只约定至少两个不同的：查询和交付数的是同一批，不能一边说一个也没有。"""
        self.matrix = {name: value for name, value in self.matrix.items() if name != "views"}
        for item in (*self.matrix["relations"], *self.matrix.get("delivery_directions", ())):
            item.pop("views", None)
        self.commission = {name: value for name, value in self.commission.items() if name not in ("required", "wanted", "images", "shown")} | {"distinct": 2}
        lead, self.paths = self.lead, None
        self.lead = lambda question: {
            "question_id": question.id, "by": question.answer_by, "stand_in": True, "response": "full", "basis": "看文字",
            "effects": {"scene": self.scheme(question.subject), "cast": "calm"}} if question.kind == "observation" else lead(question)
        self.begin()
        self.assertEqual(self.told()[2], ["distinct"])
        self.assertIn("还说不清", self.now.query("r1")["lacking"][0]["why"])

    def test_nothing_agreed_is_not_called_delivered(self):
        self.commission = {name: value for name, value in self.commission.items() if name not in ("required", "wanted")}
        done = self.begin()
        self.assertEqual((done["complete"], done["fulfilled"], "lacking" in done), (True, "没有约定", False))


class ApartTest(VisualCase):
    """整身与袖口都必保，袖口关系停用、引用留着不删。"""

    both = [{"direction": "layer_roles"}, {"direction": "cuff_rhythm"}]

    def setUp(self):
        super().setUp()
        self.matrix["relations"] = [item for item in self.matrix["relations"] if item["id"] != "cuff_exposure"]
        lead = self.lead
        self.answered = lambda question: (lambda given: {**given, "effects": {"layer_boundary": given["effects"]["layer_boundary"]}} if "effects" in given else {
            **given, "seen": {name: text for name, text in given["seen"].items() if name == "layer_boundary"}} if "seen" in given else given)(lead(question))

    def go(self, **changes):
        self.commission = {**self.commission, **changes}
        studio = self.studio(ask=self.answered)
        return studio, self.start(studio)

    def test_what_is_not_required_goes_on_around_the_break(self):
        studio, ran = self.go()
        self.assertEqual((ran["status"], ran["complete"], ran["fulfilled"]), ("OK", True, "没有约定"))
        done = studio.deliver("r1")
        self.assertEqual([item["direction"] for item in done["directions"]], ["form"])
        self.assertTrue(done["list"] and done["receipt"]["delivered"] == done["receipt"]["listed"])
        told = " ".join(done["notices"])
        for part in ("搜索方向 cuff_rhythm 这次用不了", "交付方向 detail 这次用不了"):
            self.assertIn(part, told)

    def test_apart_delivers_the_good_half_and_keeps_the_gap(self):
        studio, ran = self.go(required=self.both, separate=True)
        self.assertEqual((ran["status"], ran["complete"], ran["fulfilled"]), ("OK", True, False))
        self.assertEqual([item["what"] for item in ran["lacking"]], ["必保任务 layer_roles", "必保任务 cuff_rhythm"])
        self.assertIn("还没有看过", ran["lacking"][0]["why"])
        sent = len(self.texts())
        for _ in range(3):
            again = studio.resume("r1")
            self.assertEqual((again["complete"], again["fulfilled"], len(self.texts())), (True, False, sent), "再执行也不会重复派发")
        done = studio.deliver("r1", {"directions": ["form", "detail"]})
        self.assertEqual((done["status"], done["fulfilled"], [item["direction"] for item in done["directions"]]), ("OK", False, ["form"]))
        (lack,) = done["lacking"]
        self.assertEqual((lack["kind"], lack["what"]), ("required", "必保任务 cuff_rhythm"))
        self.assertIn("cuff_exposure", lack["why"])
        self.assertEqual(done["receipt"]["delivered"], len(done["list"]))
        self.assertGreater(len(done["list"]), 0)
        self.assertIn("交付方向 detail 这次用不了", " ".join(done["notices"]))

    def test_together_or_unsaid_stops_the_whole(self):
        for separate, told in ((False, "须一起成立"), (None, "没有写明各项能不能分开交")):
            with self.subTest(separate):
                studio, ran = self.go(required=self.both, separate=separate)
                self.assertEqual(ran["status"], "INVALID_INPUT")
                self.assertIn("cuff_exposure", ran["reasons"][0])
                self.assertIn(told, ran["reasons"][0])
                self.assertEqual(self.texts(), [])
                self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_a_promised_effect_lost_with_the_relation_is_told(self):
        studio, ran = self.go(wanted=[{"relation": "layer_boundary", "effect": "hem_line"}, {"relation": "cuff_exposure", "effect": "uneven"}])
        self.assertEqual((ran["status"], ran["complete"]), ("OK", True))
        done = studio.deliver("r1")
        self.assertEqual((done["complete"], done["fulfilled"]), (True, False))
        (lack,) = done["lacking"]
        self.assertEqual((lack["kind"], lack["short"], lack["next"]), ("wanted", 1, "先修好资料，再补这一项"))


if __name__ == "__main__":
    unittest.main()
