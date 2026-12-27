"""系统自己提出的消耗，发出前要仍有必要并给计划里的任务留够。"""

import unittest

from reassign import ROLES, FeedbackCase
from visual import Reader

PROBE = {"view": "full", "change": "去掉门襟上的扣子", "tells": "看分界"}


class SpendingTest(FeedbackCase):
    """系统自动发起的消耗，每次发出前都要仍有必要，并且给计划里的任务留够。"""

    def lead(self, question):
        if question.kind == "finding" and self.probing:
            self.finding = {"answer": "unknown", "probe": {**PROBE, "candidate": self.id_of(ROLES)}}
        return super().lead(question)

    probing = False

    def contrasts(self):
        return sum(PROBE["change"] in text for _, text in self.texts())

    def declined(self, calls):
        """对照图第一次没有被受理。"""
        self.probing, self.grant["limits"]["calls"] = True, calls
        self.begin()
        self.now = self.studio({PROBE["change"]: "reject"})
        self.now.resume("r1")
        place = next(item for item in self.now.query("r1")["positions"] if item["use"] == "probe")
        self.assertEqual((place["state"], self.contrasts()), ("not_accepted", 0))

    def test_a_declined_contrast_is_retried_only_with_room_to_spare(self):
        """重试还要一次调用。只够留给那个机会的，按未知处理，机会照常派发并有图。"""
        for calls, sent in ((8, 1), (7, 0)):
            with self.subTest(calls):
                self.setUp()
                self.declined(calls)
                self.now.resume("r1")
                self.assertEqual(self.contrasts(), sent)
                self.shift = 3601
                done = self.now.resume("r1")
                self.assertEqual((self.got(), done["complete"], self.contrasts()), ((1, 0), True, sent))

    def test_room_is_checked_again_when_the_contrast_is_sent(self):
        """核过余量之后、发出之前，同一授权下的另一个运行把次数用到只够留给那个机会：头一次和重试都不发。"""
        for retry in (False, True):
            with self.subTest(retry=retry):
                self.setUp()
                self.grant["uses"].append("text_task")
                if retry:
                    self.declined(12)
                else:
                    self.probing, self.grant["limits"]["calls"] = True, 12
                    self.begin()
                contrast = self.now._contrast

                def step(*given):
                    self.spend(2)
                    return contrast(*given)
                self.now._contrast = step
                refused, = self.now.resume("r1")["refused"]
                self.assertEqual((refused["status"], "另须留下 2" in refused["reason"], self.contrasts()), ("LIMIT", True, 0))
                self.now.resume("r1")
                self.assertEqual((self.got(), self.now.query("r1")["complete"], self.contrasts()), ((1, 0), True, 0))

    def test_one_found_undelivered_while_reconciling_is_not_resent_at_once(self):
        """发送方在交给执行端之前中断：同一次 resume 才查明从未送达，也要先看还需不需要，不能顺手重发。"""
        self.probing, self.grant["limits"]["calls"] = True, 40
        self.begin()

        def broken(*given):
            raise ConnectionError("还没有交给执行端")
        self.now.harness.executor.send = broken
        self.now.resume("r1")
        self.now = self.studio()
        self.correct(ROLES, effects={"layer_boundary": "hem_line", "cuff_exposure": "even"})
        self.now.resume("r1")
        place = next(item for item in self.now.query("r1")["positions"] if item["use"] == "probe")
        self.assertEqual((place["state"], self.contrasts(), self.got()), ("not_accepted", 0, (1, 0)))

    def test_a_declined_contrast_that_no_longer_matters_is_dropped(self):
        self.declined(40)
        self.correct(ROLES, effects={"layer_boundary": "hem_line", "cuff_exposure": "even"})
        self.now.resume("r1")
        self.assertEqual((self.contrasts(), self.got()), (0, (1, 0)))

    def test_a_contrast_interrupted_before_sending_is_decided_again(self):
        """登记后、发出前中断：不再需要的不发，占着的额度让出来。"""
        self.probing = True
        self.begin()
        before = self.now.query("r1")["balance"]
        self.now.harness._dispatch = lambda *given: (_ for _ in ()).throw(KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.now.resume("r1")
        self.now = self.studio()
        self.correct(ROLES, effects={"layer_boundary": "hem_line", "cuff_exposure": "even"})
        after = self.now.resume("r1")["balance"]
        self.assertEqual((self.contrasts(), self.got()), (0, (1, 0)))
        self.assertEqual({name: before[name] - after[name] for name in before}, {"calls": 2, "images": 1})

    def test_a_declined_model_judgment_waits_until_it_is_asked_again(self):
        """模型看图判断没有被受理：resume 不替它重发，再请模型判断时才发，而且先给留下的机会留够。"""
        for calls, state in ((40, "received"), (7, "not_accepted")):
            with self.subTest(calls):
                self.setUp()

                class Model(Reader):
                    names, seen, facts, works = self.names, [], self.facts, self.effects
                self.grant["limits"]["calls"] = calls
                self.now = self.studio({"只看这": "reject"}, ask=None, executor=Model)
                self.start(self.now)
                self.now.deliver("r1", judge=True)
                declined, = [item["position"] for item in self.now.query("r1")["positions"] if item["state"] == "not_accepted"]

                def now():
                    return next(item["state"] for item in self.now.query("r1")["positions"] if item["position"] == declined)
                before = len(Model.seen)
                self.now.resume("r1")
                self.assertEqual((now(), len(Model.seen)), ("not_accepted", before))
                self.now.deliver("r1", judge=True)
                self.assertEqual(now(), state)
                self.shift = 3601
                self.assertEqual((self.now.resume("r1")["complete"], self.got()), (True, (1, 0)))

    def test_judging_leaves_enough_for_pictures_still_owed(self):
        """那个机会的方案回来了、图还没有出时中断：模型判断仍不能用掉它出图的次数。"""
        class Model(Reader):
            names, seen, facts, works = self.names, [], self.facts, self.effects
        self.grant["limits"]["calls"] = 6
        self.now = self.studio(ask=None, executor=Model)
        self.start(self.now)
        self.shift = 3601
        self.now._draw = lambda run_id: []
        self.now.resume("r1")
        self.now = self.studio(ask=None, executor=Model)
        self.assertEqual((self.now.deliver("r1", judge=True)["status"], Model.seen), ("LIMIT", []))
        self.assertTrue(self.now.resume("r1")["complete"])

    def test_a_picture_for_a_replaced_scheme_is_not_drawn_again(self):
        """预览图没有被受理，之后方案重出成另一份：不再为旧方案出图。方案没换的照常重发。"""
        for replaced in (True, False):
            with self.subTest(replaced=replaced):
                self.setUp()
                self.now = self.studio({ROLES: "reject"})
                self.start(self.now)
                place = next(item for item in self.now.query("r1")["positions"] if item["use"] == "preview" and item["state"] == "not_accepted")
                if replaced:
                    source = next(item for item in self.now.query("r1")["positions"] if any(ROLES in found.get("proposal", "") for found in item["items"]))
                    self.replies = {"对调衬衫与毛衣的主次": self.replies["从委托里还没有被已列关系解释的"], **{
                        key: value for key, value in self.replies.items() if not key.startswith("对调")}}
                    self.now = self.studio()
                    self.assertEqual(self.now.redo("r1", source["request_id"], "user_request")["status"], "OK")
                self.now.resume("r1")
                self.assertEqual(sum(ROLES in text for _, text in self.texts()), 0 if replaced else 1)
                self.assertEqual(self.now.query("r1", place["request_id"])["request"]["state"], "not_accepted" if replaced else "received")

    def test_a_change_of_task_needs_room_for_its_picture_too(self):
        """余量刚好够构思加出图才提改派，差一点就写明缺什么，按原计划。"""
        for name, limits, offered in (
            ("刚好够", {"calls": 6, "images": 3}, True), ("差一次", {"calls": 5, "images": 3}, False), ("差一张", {"calls": 6, "images": 2}, False)):
            with self.subTest(name):
                self.setUp()
                self.grant["limits"] = limits
                found = self.begin()["feedback"]
                self.assertEqual(bool(found["offers"]), offered)
                if offered:
                    self.agree()
                else:
                    self.assertRegex(found["next"], "余量不够改派.*(calls|images) 需要")
                    self.assertIn("出不了图", found["next"])
                self.assertEqual((self.now.resume("r1")["complete"], self.got()), (offered, (0, 1) if offered else (1, 0)))


if __name__ == "__main__":
    unittest.main()
