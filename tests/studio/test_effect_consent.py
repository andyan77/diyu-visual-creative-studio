"""首次同意只在保存的那一刻仍然成立才存下。拒绝和反悔随时可以存。"""

import shutil
import unittest

from effect import LENGTH, ROLES, AlikeCase, EffectCase
from support import StudioCase, load


class ConsentTest(EffectCase):
    def kept(self):
        return [item["answer"] for item in self.now.harness.recorded("r1", "rehearsal-reassign").values()]

    def saving(self, act):
        """另一会话在“核过之后、保存之前”做一件事。"""
        record = self.other.harness.record

        def step(run_id, kind, *given, **options):
            if kind.endswith("reassign"):
                act()
            return record(run_id, kind, *given, **options)
        self.other.harness.record = step

    def redraw(self):
        """另一会话重出了用户正在看的那张图。新图也打得开，但不是用户看的那一张。"""
        self.pictures = {"罩在毛衣外面 & 上一张图有问题": [str(self.shelf / "back-full.png")], **self.pictures}
        self.now = self.studio()
        self.assertEqual(self.now.redo("r1", self.request_of(ROLES, "full"), "user_request", "机位偏了")["status"], "OK")

    def test_consent_is_saved_only_while_it_holds(self):
        """同意之前或正要保存时，条件不再成立：不保存，说明原因，之后按现在的依据办。"""
        cases = {
            "图丢了": (lambda: self.lose(self.picture(ROLES)), "CONFLICT", (1, 0)),
            "图重出了": (self.redraw, "CONFLICT", (1, 0)),
            "改版": (self.improved, "CONFLICT", (1, 0)),
            "过了时限": (lambda: setattr(self, "shift", 3601), "DENIED", (1, 0)),
            "已派发原任务": (self.sent, "CONFLICT", (1, 0)),
            "已撤权": (lambda: self.now.revoke("r1", "local-user", "停"), "DENIED", (0, 0)),
            "授权到期": (lambda: setattr(self, "shift", self.grant["valid_s"] + 1), "DENIED", (0, 0)),
            "余量被别的运行用掉": (lambda: self.spend(1), "CONFLICT", (1, 0))}
        for name, (act, status, want) in cases.items():
            for when in ("提交前", "保存时"):
                with self.subTest(name, when=when):
                    self.setUp()
                    self.grant["uses"].append("text_task")
                    question = self.answered(None)
                    if when == "提交前":
                        act()
                    else:
                        self.saving(act)
                    said = self.other.confirm("r1", question, "confirmed")
                    self.assertEqual((said["status"], [item for item in self.kept() if item == "confirmed"]), (status, []), said)
                    self.assertTrue(said["reasons"][0])
                    self.shift = max(self.shift, 3601)
                    self.now.resume("r1")
                    self.assertEqual(self.got(), want)

    def sent(self):
        """另一会话按原计划派发了：用户先拒绝，推进之后再来同意。"""
        (question, _), = [(key, item) for key, item in self.now.harness.recorded("r1", "question").items() if item["kind"] == "reassign"]
        self.now.confirm("r1", question, "rejected")
        self.now.resume("r1")

    def test_a_lost_picture_found_again_needs_a_new_look(self):
        """图丢了时点的同意不算数。图找回来之后，要重新确认才改派。"""
        question = self.answered(None)
        place = self.now.harness.store.originals / self.picture(ROLES)
        shutil.copy(place, self.home / "aside")
        place.unlink()
        self.assertEqual(self.other.confirm("r1", question, "confirmed")["status"], "CONFLICT")
        shutil.copy(self.home / "aside", place)
        self.now.resume("r1")
        self.assertEqual((self.got(), [item["question_id"] for item in self.now.deliver("r1")["feedback"]["offers"]]), ((0, 0), [question]))
        self.assertEqual(self.other.confirm("r1", question, "confirmed")["status"], "OK")
        self.now.resume("r1")
        self.assertEqual(self.got(), (0, 1))

    def test_short_of_room_is_told_at_once(self):
        """余量已经不够构思加出图：当场说明，不先存下来。"""
        self.grant["uses"].append("text_task")
        question = self.answered(None)
        self.spend(1)
        said = self.other.confirm("r1", question, "confirmed")
        self.assertEqual((said["status"], "余量不够改派" in said["reasons"][0], self.kept()), ("CONFLICT", True, []), said)

    def test_the_same_consent_again_is_fine_at_any_time(self):
        """已经存下的同一份同意再交一次，不论后来怎样都返回成功。按它派发之后改口又改回，也照存。"""
        for name, act in {
                "图丢了": lambda: self.lose(self.picture(ROLES)), "过了时限": lambda: setattr(self, "shift", 3601),
                "已撤权": lambda: self.now.revoke("r1", "local-user", "停"), "派发后": lambda: self.now.resume("r1")}.items():
            with self.subTest(name):
                self.setUp()
                question = self.answered("confirmed")
                act()
                self.assertEqual((self.other.confirm("r1", question, "confirmed")["status"], self.kept()), ("OK", ["confirmed"]))
        self.assertEqual([self.other.confirm("r1", question, answer)["status"] for answer in ("rejected", "confirmed")], ["OK", "OK"])
        self.assertFalse(self.now.query("r1")["feedback"]["assigned"]["stale"])

    def test_no_and_second_thoughts_are_always_kept(self):
        for answer in ("rejected", "skipped"):
            for name, act in {
                    "图丢了": lambda: self.lose(self.picture(ROLES)), "过了时限": lambda: setattr(self, "shift", 3601),
                    "已撤权": lambda: self.now.revoke("r1", "local-user", "停"), "派发后": lambda: self.now.resume("r1")}.items():
                with self.subTest(name, answer=answer):
                    self.setUp()
                    question = self.answered("confirmed")
                    act()
                    self.assertEqual((self.other.confirm("r1", question, answer)["status"], self.kept()), ("OK", [answer]))


class TextOnlyTest(StudioCase):
    """没有视图的运行只看文字。"""

    case = "four-pick-three"

    def test_merging_without_pictures_needs_no_pictures(self):
        """依据里本来就没有图的合并照常可以确认，与能不能打开图无关。"""
        studio = self.studio()
        self.start(studio, judgments=load(self.case, "judgments"))
        names = sorted(studio.harness.recorded("r1", "candidate"))[:2]
        studio.harness.record("r1", "question", "Q-text", {
            "id": "Q-text", "kind": "merge", "subject": f"form:{'+'.join(names)}", "text": "是否合并", "answer_by": "用户", "materials": ["c", "d", *names]})
        self.assertEqual(studio.confirm("r1", "Q-text", "confirmed", stand_in=True)["status"], "OK")
        self.assertEqual([item["answer"] for item in studio.harness.recorded("r1", "rehearsal-merge").values()], ["confirmed"])


class MergeTest(AlikeCase):
    def test_merging_needs_the_pictures_it_rests_on(self):
        """合并的一组里有图打不开：不保存同意，拒绝照存。找回来之后可以同意。"""
        self.answered(None)
        key = self.merging()
        place = self.now.harness.store.originals / self.picture(LENGTH)
        shutil.copy(place, self.home / "aside")
        place.unlink()
        said = self.other.confirm("r1", key, "confirmed")
        self.assertEqual((said["status"], "打不开" in said["reasons"][0], self.now.harness.recorded("r1", "rehearsal-merge")), ("CONFLICT", True, {}))
        self.assertEqual(self.other.confirm("r1", key, "rejected")["status"], "OK")
        shutil.copy(self.home / "aside", place)
        self.assertEqual(self.other.confirm("r1", key, "confirmed")["status"], "OK")


if __name__ == "__main__":
    unittest.main()
