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

    def test_all_agreed_is_there_yet_the_run_is_not_done(self):
        """约定的两项都有合格方案了，第三次机会还没有做完：仍不算交齐，写明是运行没有做完。做完了才算。"""
        self.commission.update(opportunities=3, wanted=[{"relation": "scene", "effect": name} for name in ("home", "street")])
        ways = self.matrix["search_directions"][0]["operators"] = self.matrix["search_directions"][0]["operators"][:3]
        extra = ways[2]["text"]
        done = self.begin(faults={extra: "fail"})
        self.assertEqual([item["short"] for item in done["due"]], [0, 0], "约定的都有了")
        self.assertEqual((done["complete"], done["fulfilled"], [item["kind"] for item in done["lacking"]]), (False, False, ["run"]))
        self.assertEqual({(name, self.now.query("r1")[name]) for name in ("complete", "fulfilled")}, {("complete", False), ("fulfilled", False)})
        self.studio()
        failed, = [item for item in self.now.query("r1")["positions"] if item["state"] == "failed"]
        self.ok(self.now.redo("r1", failed["request_id"], "user_request"))
        self.ok(self.now.resume("r1"))
        done = self.now.deliver("r1")
        self.assertEqual((done["complete"], done["fulfilled"], "lacking" in done), (True, True, False))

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
        (lack,) = ran["lacking"]
        self.assertEqual((lack["kind"], lack["what"]), ("required", "必保任务 cuff_rhythm"))
        self.assertIn("cuff_exposure", lack["why"])
        sent = len(self.texts())
        for _ in range(3):
            again = studio.resume("r1")
            self.assertEqual((again["complete"], again["fulfilled"], len(self.texts())), (True, False, sent), "再执行也不会重复派发")
        done = studio.deliver("r1", {"directions": ["form", "detail"]})
        self.assertEqual((done["status"], done["fulfilled"], [item["direction"] for item in done["directions"]]), ("OK", False, ["form"]))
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
