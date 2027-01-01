"""H04、H05：图片占额按预留和实收里多的算；执行端暂时限流时先等再发。"""

import unittest

from support import HarnessCase, task, until
from test_codex import ONE, TWO, CodexCase, answer
from test_images import COAT, ImageCase

from contracts.execution import Capabilities, Receipt, ReturnedImage
from harness.controlled import ControlledExecutor


class Returning:
    """照给定的回执逐次返回。None 表示正常做完。"""

    name = "controlled"
    capabilities = Capabilities(idempotent=False, lookup=False, cancel=True)

    def __init__(self, *receipts):
        self.receipts, self.sent = list(receipts), []

    def send(self, request, timeout_s, accepting):
        self.sent.append(request.request_id)
        receipt = self.receipts.pop(0) if self.receipts else None
        if receipt and receipt.outcome == "not_accepted":
            return receipt
        with accepting():
            pass
        return receipt or Receipt("completed", '[{"title": "短"}]')

    def cancel(self, request_id):
        return None


BUSY = Receipt("not_accepted", reason="429 temporary rate limit", limited=True)


class PictureAccountTest(ImageCase):
    def used(self, harness):
        return {name: harness.query("r1")["project_images"][name] for name in ("used", "received")}

    def test_an_accepted_picture_is_never_given_back(self):
        """预留 2 张，少收、没报用量、照实报了 1 张，占的都是 2。实收另列，再补一张在发送之前就被拦下。"""
        for reported in (None, {"images": 0}, {"images": 1}, {"images": 2}):
            with self.subTest(reported):
                self.setUp()
                harness = self.studio(limits={"calls": 6, "images": 2}, faults={"各出一版": "no_image"}, usage=reported)
                done = harness.submit(self.picture_task(items=2))
                self.assertEqual((done["request"]["state"], len(done["request"]["result"]["images"])), ("partial", 1))
                self.assertEqual((self.used(harness), done["balance"]["images"]), ({"used": 2, "received": 1}, 0))
                more = harness.submit(self.picture_task(items=1), {"predecessor": done["request"]["request_id"], "reason": "fill_gap"})
                self.assertEqual((more["status"], self.received()), ("LIMIT", 1))
                other = self.studio("r2", id="g2", limits={"calls": 6, "images": 3}, admit=False)
                self.assertEqual(other.balance("r2")["images"], 1, "换一份授权，项目已占的不清零")

    def test_a_failure_after_acceptance_keeps_the_reservation(self):
        harness = self.studio(limits={"calls": 6, "images": 4}, faults={"各出一版": "fail"}, usage={"images": 0})
        self.assertEqual(harness.submit(self.picture_task(items=2))["request"]["settled"]["images"], 2)
        self.assertEqual(self.used(harness), {"used": 2, "received": 0})

    def test_what_was_never_accepted_or_cancelled_free_is_released(self):
        harness = self.studio(limits={"calls": 6, "images": 4}, faults={"各出一版": "reject"})
        harness.submit(self.picture_task(items=2))
        self.assertEqual(self.used(harness), {"used": 0, "received": 0})
        self.assertTrue(until(lambda: harness.resume("r1")["positions"][0]["state"] == "received"))
        self.assertEqual(self.used(harness), {"used": 2, "received": 2})
        harness.resume("r1")
        self.assertEqual(self.used(harness), {"used": 2, "received": 2}, "同一笔再对账，不重复记")


    def test_no_limit_written_is_not_zero_and_not_endless(self):
        """没有写图片上限：不派，写明是没有写、先问清，查询也不写成 0。写了 0 的按 0 拒。补写之后照常做。"""
        for limits, told, left in (({}, "没有写明可用几张", None), ({"images": 0}, "可用 0", 0)):
            with self.subTest(limits):
                self.setUp()
                harness = self.studio(limits={"calls": 6, **limits})
                done = harness.submit(self.picture_task(items=1))
                self.assertEqual((done["status"], self.received()), ("LIMIT", 0))
                self.assertIn(told, done["reason"])
                found = harness.query("r1")["project_images"]
                self.assertEqual((found["limit"], found["left"]), (left, left))
                self.assertEqual(harness.raise_limits("r1", "more", {"images": 1}, "me", "准许 1 张")["status"], "OK")
                self.assertEqual(harness.submit(self.picture_task(items=1))["request"]["state"], "received")

    def test_only_what_was_kept_counts_as_received(self):
        """报了两张、一张读不到：实收 1，占用照预留 2。报得再多、没有收到的也不加占用。"""
        class Partly(ControlledExecutor):
            def send(self, request, timeout_s, accepting):
                with accepting():
                    pass
                return self.reply
        for usage in ({"images": 2}, {"images": 5}):
            with self.subTest(usage):
                self.setUp()
                executor = Partly(self.home / "controlled")
                harness = self.studio(executor=executor, limits={"calls": 6, "images": 5})
                executor.reply = Receipt("completed", images=(ReturnedImage(str(self.file("一", COAT)), 0), ReturnedImage(str(self.home / "没有这张.png"), 1)), usage=usage)
                harness.submit(self.picture_task(items=2))
                self.assertEqual(self.used(harness), {"used": 2, "received": 1})


class CodexAccountTest(CodexCase):
    def test_a_failed_drawing_costs_no_picture(self):
        """两张都收到，另有一次出图失败：占 2 张，失败单独计量，余下一张照样能出。"""
        self.plan(images=[ONE, TWO], error="image", text=answer({"title": "甲", "images": ["call_1.png"]}, {"title": "乙", "images": ["call_2.png"]}))
        harness = self.start(limits={"calls": 5, "images": 3})
        done = harness.submit(self.picture_task(harness))
        found = harness.query("r1")["project_images"]
        self.assertEqual((found["used"], found["received"], found["left"], done["request"]["events"][-1]["metered"]["failed_images"]), (2, 2, 1, 1))
        self.plan(images=[ONE], text=answer({"title": "丙", "images": ["call_1.png"]}))
        self.assertEqual(harness.submit(self.picture_task(harness, name="extra", items=1))["status"], "OK")

    def test_the_adapter_reports_what_came_and_the_reservation_stands(self):
        """实收 0、1、2、3 张，中断后留下 1 张：不少于预留，超收按实收。"""
        items = [{"title": "正面", "images": ["call_1.png"]}, {"title": "细节", "images": ["call_2.png"]}]
        for stop, images, held in (("completed", [], 2), ("completed", [ONE], 2), ("completed", [ONE, TWO], 2), ("completed", [ONE, TWO, ONE], 3), ("interrupted", [ONE], 2)):
            with self.subTest((stop, len(images))):
                self.setUp()
                self.plan(images=images, status=stop, text=answer(*items))
                harness = self.start(limits={"calls": 6, "images": 5})
                harness.submit(self.picture_task(harness, items=2))
                found = harness.query("r1")["project_images"]
                self.assertEqual((found["used"], found["received"], found["left"]), (held, len(images), 5 - held))


    def test_overload_is_told_by_its_code(self):
        """Codex 没有开始会话：报过载代码的先等，别的代码马上可以再发，与说的什么话无关。"""
        for code, told, state, status in ((-32001, "稍后再来", "not_accepted", "LIMIT"), (-32600, "429 参数不对", "failed", None)):
            with self.subTest(code):
                self.setUp()
                self.plan(reject=told, code=code)
                harness = self.start(limits={"calls": 5, "images": 3})
                self.assertEqual(harness.submit(self.picture_task(harness))["request"]["state"], state)
                self.plan(images=[ONE], text=answer({"title": "甲", "images": ["call_1.png"]}))
                refused = harness.resume("r1")["refused"]
                self.assertEqual(refused[0]["status"] if refused else None, status)
                if status:
                    self.assertEqual((harness.query("r1")["project_images"]["used"], len(self.turns())), (0, 1), "等待中不发，也不占图")
                    self.clock.now += 60
                    harness.resume("r1")
                    self.assertEqual((harness.query("r1")["project_images"]["received"], len(self.turns())), (1, 2))


class LimitedTest(HarnessCase):
    def test_a_limited_request_waits_before_it_goes_again(self):
        """等待期内再恢复几次、按号恢复、重启、直接再提交，都不发、不占次数。到时候才发，用的还是原来的身份。"""
        executor = Returning(BUSY, BUSY)
        harness = self.open(executor=executor)
        rid = harness.submit(task())["request"]["request_id"]
        for at, most in ((1, 5), (2, 10)):
            for one in (harness, self.attach(executor=executor)):
                self.assertEqual(one.resume("r1")["refused"][0]["status"], "LIMIT")
                told = one.resume("r1", rid)
                self.assertIn("暂时限流", told["refused"][0]["reason"])
                self.assertIn("暂时限流", told["position"]["barred"])
                self.assertEqual(one.submit(task(), resend=True)["status"], "LIMIT")
            self.assertEqual((executor.sent, harness.balance("r1")), ([rid] * at, {"calls": 5 - at}))
            self.clock.now += most
            harness = self.attach(executor=executor)
            harness.resume("r1")
        self.assertEqual((executor.sent, harness.query("r1", rid)["request"]["state"]), ([rid] * 3, "received"))

    def test_the_wait_is_bounded_spread_and_ends_at_three(self):
        waits = set()
        for name in ("a", "b", "c"):
            self.setUp()
            executor = Returning(*[BUSY] * 9)
            harness = self.open(executor=executor)
            rid = harness.submit(task(name))["request"]["request_id"]
            waits.add(harness.query("r1", rid)["request"]["events"][-1]["until"] - self.clock())
            for _ in range(6):
                self.clock.now += 60
                last = harness.resume("r1", rid)
            self.assertEqual(len(executor.sent), 3)
            self.assertIn("已执行 3 次", last["refused"][0]["reason"])
        self.assertEqual(len(waits), 3, "各自错开")
        self.assertTrue(all(2.5 <= wait <= 5 for wait in waits), waits)

    def test_revoked_or_expired_while_waiting_never_goes(self):
        for stop in ("revoke", "expire"):
            with self.subTest(stop):
                self.setUp()
                executor = Returning(BUSY)
                harness = self.open(executor=executor)
                harness.submit(task())
                if stop == "revoke":
                    harness.revoke("r1", "me", "不做了")
                self.clock.now += 60 if stop == "revoke" else 4000
                self.assertEqual(harness.resume("r1")["refused"][0]["status"], "DENIED")
                self.assertEqual(len(executor.sent), 1)

    def test_other_refusals_are_not_held_back(self):
        """限没限流只看执行端给的状态，不看文字里有没有 429。普通的没有受理照旧马上可以恢复。说不清有没有受理的先对账，写着限流也不当成没受理。"""
        for reason, limited, sent in (("没有开始会话", False, 2), ("请求 429 缺少输入", False, 2), ("临时429，请稍后重试", True, 1), ("稍后再来", True, 1)):
            with self.subTest(reason):
                self.setUp()
                executor = Returning(Receipt("not_accepted", reason=reason, limited=limited))
                harness = self.open(executor=executor)
                harness.submit(task())
                self.assertEqual((len(harness.resume("r1")["refused"]), len(executor.sent)), (int(limited), sent))
        self.setUp()

        class Unclear(Returning):
            def send(self, request, timeout_s, accepting):
                self.sent.append(request.request_id)
                with accepting():
                    pass
                raise ConnectionError("429 rate limit")
        executor = Unclear()
        harness = self.open(executor=executor)
        self.assertEqual(harness.submit(task())["request"]["state"], "unknown")
        self.clock.now += 30
        harness.resume("r1")
        self.assertEqual(len(executor.sent), 1)

    def test_the_controlled_end_can_rehearse_it(self):
        harness = self.open(faults={"标题": "busy"})
        harness.submit(task())
        harness.resume("r1")
        self.assertEqual(self.received(), 0)
        self.clock.now += 5
        self.assertEqual((harness.resume("r1")["positions"][0]["state"], self.received()), ("received", 1))


if __name__ == "__main__":
    unittest.main()
