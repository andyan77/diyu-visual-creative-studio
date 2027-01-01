"""约定几类作用各要一份，分几次接续补：别处补到的怎样算、怎样提示，不重复做，也走得到交齐。判断都是替代数据。"""

import itertools
import json
import unittest
from dataclasses import replace
from unittest import mock

from casting import SCHEMES, WANTED, CastingCase

from contracts.codec import parse
from contracts.search import Question
from harness.controlled import ControlledExecutor
from studio import Studio

STUDIO, STAGE, FIELD = ([item] for item in WANTED)


class KindsCase(CastingCase):
    def fill(self, run, parent, kinds, made, status="OK", **options):
        """从 parent 接续补这几类，核对真正新做了几份。"""
        before = self.got(use="idea")
        done = self.extend(run, parent, self.another(run, images=60), fill=kinds, **options)
        self.assertEqual((done["status"], self.got(use="idea") - before), (status, made), done)
        return done

    def told(self, run):
        """（交齐没有，还欠哪几类，第一条怎样做）。"""
        done = self.answer(run)
        lack = [item for item in done.get("lacking", []) if item["kind"] == "wanted"]
        return done["fulfilled"], [item["what"].partition("scene=")[2].rstrip("）") for item in lack], lack[0]["next"] if lack else ""


class KindsAcrossTest(KindsCase):
    def test_what_another_run_handed_over_counts(self):
        """两次接续各补了几类，合起来正好齐：两边都算交齐，写明在哪次运行。排不进那边前几个、写明没有列的也算，和自己手里的同一个口径。各清单自己列了什么照实写。"""
        self.begin()
        self.fill("r2", "r1", STUDIO + FIELD, 2)
        self.fill("r3", "r1", STAGE, 1)
        self.answer("r2")
        self.assertEqual(self.told("r3"), (True, [], ""))
        done = self.answer("r2")
        self.assertTrue(done["fulfilled"], done.get("lacking"))
        stage = next(item for item in done["due"] if item["effect"] == "stage")
        self.assertEqual((stage["have"], stage["short"], stage["owed"], stage["elsewhere"]), ([], 1, 0, {"r3": [self.of("stage", "r3")]}))

    def test_one_not_handed_over_yet_is_waited_for(self):
        """别处做了、还没有判也没有交：不算有，叫人先去那次运行，不叫人再补一份。去了就齐。"""
        self.begin()
        self.fill("r2", "r1", STUDIO + FIELD, 2)
        self.fill("r3", "r1", STAGE, 1)
        done, lack, step = self.told("r2")
        self.assertEqual((done, lack), (False, ["stage"]))
        self.assertIn("运行 r3", step)
        self.assertNotIn("--fill", step)
        self.answer("r3")
        self.assertEqual(self.told("r2"), (True, [], ""))

    def test_one_judged_away_elsewhere_is_owed_again(self):
        """别处补到的后来判了不合格：不再算有，提示再补，照做真的补得上。"""
        self.begin()
        self.fill("r2", "r1", STUDIO + FIELD, 2)
        self.verdicts["stage"] = "rejected"
        self.fill("r3", "r1", STAGE, 1)
        self.answer("r3")
        done, lack, step = self.told("r2")
        self.assertEqual((done, lack), (False, ["stage"]))
        self.assertIn("extend --fill scene=stage", step)
        self.fill("r4", "r2", STAGE, 1)

    def test_what_the_parent_made_after_branching_is_not_made_again(self):
        """父运行计划好、没有派发时就分出去了，后来父运行自己做了：那一份不在手里，也不再做，交了就算有。"""
        self.begin()
        self.fill("r2", "r1", STAGE + FIELD, 0, dispatch=False)
        self.fill("r3", "r2", STUDIO, 1)
        self.answer("r3")
        self.ok(self.now.resume("r2"))
        told = self.fill("r4", "r3", STAGE, 0, "CONFLICT")["reasons"][0]
        self.assertIn("运行 r2", told)
        self.answer("r2")
        self.assertEqual(self.told("r3"), (True, [], ""))


class OtherwiseCase(KindsCase):
    """首次运行排街头、田野、摄影棚三项，街头没有收下。约定五类各一个，没有用户点名必做的。"""

    def setUp(self):
        super().setUp()
        self.commission.update(required=[], opportunities=3)
        self.grant.update(limits={"calls": 40, "images": 60})

    def start(self, deny=("street",), **made):
        """首次运行。made 是把哪一类做成了哪一类。"""
        self.studio()
        self.keys = {kind: key for key, items in self.replies.items() for text, kind in SCHEMES.items() if text in items[0]["proposal"]}
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True, dispatch=False))
        self.executor.faults.update({self.keys[kind]: "reject" for kind in deny})
        with self.making(**made):
            self.ok(self.now.resume("r1"))
        self.executor.faults.clear()
        self.answer("r1")

    def making(self, **made):
        return mock.patch.dict(self.executor.replies, {self.keys[kind]: self.replies[self.keys[other]] for kind, other in made.items()})

    def filled(self, run, *kinds, parent="r1", made=None, status="OK", new=None, **options):
        with self.making(**(made or {})):
            self.fill(run, parent, [{"relation": "scene", "effect": kind} for kind in kinds], len(kinds) if new is None else new, status, **options)
        if status == "OK" and options.get("dispatch", True):
            self.answer(run)

    def resumed(self, run, ideas, images):
        """换一个新会话恢复两次，一共新收几份构思、几张图。"""
        before = self.got(use="idea"), self.got(use="image")
        for _ in range(2):
            self.now = Studio(self.now.harness, ask=self.lead)
            self.ok(self.now.resume(run))
        self.assertEqual((self.got(use="idea") - before[0], self.got(use="image") - before[1]), (ideas, images))


class MadeOtherwiseTest(OtherwiseCase):
    """专家合理偏离，做成了约定里的另一类：清单按实际做到的算，派发、恢复、接续和占用也按同一份算，不按原计划算。"""

    def test_all_met_then_resuming_the_first_makes_nothing(self):
        """补窗边的做成了街头，窗边另补：整单已经交齐，恢复首次运行不再做街头。"""
        self.start()
        self.filled("r2", "home", "stage", made={"home": "street"})
        self.assertEqual(self.told("r1")[:2], (False, ["home"]))
        self.filled("r3", "home")
        self.assertEqual(self.told("r1"), (True, [], ""))
        self.resumed("r1", 0, 0)
        self.assertTrue(self.answer("r1")["fulfilled"])

    def test_one_still_owed_does_not_bring_back_what_is_met(self):
        """街头补到了、窗边还欠：恢复不再做街头，窗边照样补得上。"""
        self.start()
        self.filled("r2", "home", "stage", made={"home": "street"})
        self.resumed("r1", 0, 0)
        self.filled("again", "street", status="CONFLICT", new=0)
        self.filled("r3", "home")
        self.assertTrue(self.answer("r1")["fulfilled"])

    def test_what_was_not_made_is_still_made(self):
        """照旧：如约做的，街头确实还缺，恢复照做。做成街头的那一份后来判了不合格，也一样照做。"""
        for made in ({}, {"home": "street"}):
            with self.subTest(made=made):
                self.setUp()
                self.start()
                self.verdicts["street"] = "rejected" if made else "qualified"
                self.filled("r2", "home", "stage", made=made)
                self.verdicts.clear()
                self.resumed("r1", 1, 2)
                self.assertEqual(self.told("r1")[1], ["home"] if made else [])

    def test_a_sealed_plan_and_a_late_one_see_what_was_made(self):
        """另一支排的是摄影棚，做成了舞台。先封存好的舞台计划不再做，事后再来补舞台的也不收。没有做成的摄影棚仍欠，补得上。"""
        self.start(("studio",))
        self.filled("plan", "stage", dispatch=False, new=0)
        self.filled("other", "home", made={"home": "stage"})
        self.assertEqual(self.told("plan")[1], ["home", "studio"])
        self.resumed("plan", 0, 0)
        self.filled("late", "stage", status="CONFLICT", new=0)
        self.filled("more", "home")
        self.resumed("r1", 1, 1)
        self.answer("r1")
        self.assertEqual(self.told("plan"), (True, [], ""))

    def test_one_not_settled_holds_what_it_was_seen_to_be(self):
        """做成街头、判断还待定的：不当成有，也不重复做。判了不合格就放开。"""
        self.start()
        self.verdicts["street"] = "pending"
        self.filled("r2", "home", "stage", made={"home": "street"})
        done, lack, step = self.told("r1")
        self.assertEqual((done, lack), (False, ["home", "street"]))
        self.resumed("r1", 0, 0)
        self.filled("r3", "street", status="CONFLICT", new=0)
        name = self.of("street", "r2")
        asked = next(item for item in map(lambda item: parse(Question, item), self.now.harness.recorded("r2", "question").values()) if item.kind == "appraisal" and item.subject == name)
        self.verdicts["street"] = "rejected"
        self.now.deliver("r2", None, {"schema": "reviews/1", "appraisals": [self.lead(asked)]})
        self.verdicts.clear()
        self.resumed("r1", 1, 2)

    def test_what_the_first_run_made_itself_counts_too(self):
        """首次运行自己把田野做成了街头，别处补齐了其余四类：恢复不再做街头。"""
        self.start(field="street")
        self.filled("r2", "home", "stage", "field")
        self.assertEqual(self.told("r1"), (True, [], ""))
        self.resumed("r1", 0, 0)


class TwoOfAKindTest(OtherwiseCase):
    """街头要两个，分在两次运行里各做了一个：是不是两个，清单、派发和接续的答案一样，写出的下一步走得通。"""

    def setUp(self):
        super().setUp()
        self.commission["wanted"] = [{**want, "count": 2 if want["effect"] == "street" else 1} for want in self.commission["wanted"] if want["effect"] in ("street", "field", "studio")]
        self.swap, self.told_apart = "rejected", True
        serial, plain = itertools.count(1), ControlledExecutor._answer

        def answer(*given):
            found = plain(*given)
            items = json.loads(found.raw) if self.told_apart and found.raw and found.raw.startswith("[") else []
            return replace(found, raw=json.dumps([{**item, "proposal": f"{item['proposal']}（第{next(serial)}稿）"} for item in items], ensure_ascii=False)) if items and "proposal" in items[0] else found
        patched = mock.patch.object(ControlledExecutor, "_answer", answer)
        patched.start()
        self.addCleanup(patched.stop)

    def lead(self, question):
        found = super().lead(question)
        return {**found, "answer": self.swap} if question.kind == "interchange" else found

    def owed(self, run):
        street = next(item for item in self.answer(run)["due"] if item["effect"] == "street")
        return street.get("owed", street["short"])

    def test_two_found_different_elsewhere_are_two(self):
        """那次运行核过不能互换：首次运行的清单也算两个，不再叫人补。"""
        self.start(())
        self.filled("r2", "street")
        self.assertEqual((self.owed("r1"), self.told("r1")), (0, (True, [], "")))
        self.filled("r3", "street", status="CONFLICT", new=0)

    def test_two_found_alike_are_one_and_another_can_be_made(self):
        """核过可以互换：只算一个，清单叫人补，照做补得上。"""
        self.swap = "confirmed"
        self.start(())
        self.filled("r2", "street")
        self.assertEqual(self.owed("r1"), 1)
        self.assertIn("extend --fill scene=street", self.told("r1")[2])
        self.swap = "rejected"
        self.filled("r3", "street")
        self.assertEqual((self.owed("r3"), self.owed("r1")), (0, 0))

    def test_two_not_told_apart_are_settled_first(self):
        """核过说不清：不算够，也不新做，叫人去那次运行说清。说清了就齐。"""
        self.swap = "unknown"
        self.start(())
        self.filled("r2", "street")
        done, lack, step = self.told("r1")
        self.assertEqual((done, lack), (False, ["street"]))
        self.assertIn("运行 r2", step)
        self.assertNotIn("--fill", step)
        self.filled("r3", "street", status="CONFLICT", new=0)
        self.assertIn("更正互换判断", self.told("r2")[2])
        self.swap = "rejected"
        asked = [item for item in map(lambda item: parse(Question, item), self.now.harness.recorded("r2", "question").values()) if item.kind == "interchange"]
        self.now.deliver("r2", None, {"schema": "reviews/1", "interchanges": [self.lead(item) for item in asked]})
        self.assertEqual(self.told("r1"), (True, [], ""))

    def test_two_of_mine_not_told_apart_and_a_third_elsewhere(self):
        """手里两个说不清是不是两个，别处又做了一个，核过和其中一个不同：已经有两个，两边的清单都不再叫人说清。"""
        self.commission["wanted"] = [{"relation": "scene", "effect": "home", "count": 1}, *self.commission["wanted"]]
        self.start((), field="street")
        self.assertEqual(self.told("r1")[1], ["home", "street", "field"])
        # 田野那一项只出全身图，人物没有看清，和街头那一项核不了。窗边那一项两张图都有，核得了。
        self.filled("r2", "home", made={"home": "street"})
        self.assertEqual([self.told(run)[1] for run in ("r1", "r2")], [["home", "field"]] * 2)
        self.filled("r3", "street", status="INVALID_INPUT", new=0)

    def test_the_same_one_again_is_not_another(self):
        """别处交回的和手里的是同一份原文：仍是一个，清单不叫人等它，照提示再补得上。"""
        self.told_apart = False
        self.start(())
        self.filled("r2", "street")
        step = self.told("r1")[2]
        self.assertIn("extend --fill scene=street", step)
        self.told_apart = True
        self.filled("r3", "street")
        self.assertEqual(self.owed("r1"), 0)


if __name__ == "__main__":
    unittest.main()
