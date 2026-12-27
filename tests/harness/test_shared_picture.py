"""跨运行的同一张预览图：只出一次，没有核实停止不补发，费用各归各的授权，项目张数共用。

不装 CIE。两次接续运行都从同一父运行带来同一版方案，各有自己的授权。
"""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from support import SearchCase, grant, task, until

from harness import Refused
from harness.controlled import ControlledExecutor

IDEAS = {"标题一": [{"proposal": "衬衫在外", "key_relations": ["连续外露"], "conditions": []}],
         "标题二": [{"proposal": "毛衣在外", "key_relations": ["分界在腰"], "conditions": []}]}
USES = ["ideation", "preview"]


class SharedCase(SearchCase):
    def setUp(self):
        super().setUp()
        self.parent = self.search(IDEAS, uses=USES, limits={"calls": 20, "images": 6})
        self.pool = self.parent.candidates("s1")
        self.item = self.pool["placed"]["b1/o1/s1"][0]

    def carry(self, parent="s1", names=None, resumed=()):
        """接续的输入和要带来的记录。"""
        places = {name: place for place, mine in self.pool["placed"].items() for name in mine}
        names = [self.item] if names is None else names
        brought = [{
            "candidate": name, "position": places[name], "task": self.rows[int(places[name][4]) - 1], "run": "s1",
            "request_id": self.requests[0], "executor": "controlled", "visible": True} for name in names]
        return ({"continuation": {"schema": "continuation/1", "parent": parent, "candidates": brought, "resumed": list(resumed)}},
                [("candidate", name) for name in names])

    def follow(self, run_id, faults=None, images=6, executor=None, **changes):
        """像另一次会话一样开一次接续运行。"""
        harness = self.attach(faults, executor=executor)
        inputs, copies = self.carry()
        harness.open_run(run_id, "search", grant(id=run_id, uses=USES, limits={"calls": 20, "images": images}, **changes), inputs, copies)
        return harness

    def shot(self, run_id, view="full", **changes):
        return task(self.item, f"出一张 {view} 图", run_id=run_id, grant_id=run_id, use="preview", version=self.item, slot=view,
                    returns={"items": 1, "fields": ["caption"], "images": 1}, cost={"images": 1}, **changes)

    def sent(self, view="full"):
        """执行端收下这个视图的次数。"""
        return sum(f"出一张 {view} 图" in text for entry in self.executor.ledger().values() for text in entry["received"])

    def seen(self, harness, run_id, view="full"):
        return next(item for item in harness.query(run_id)["positions"] if item["position"] == f"{self.item}/{view}")

    def again(self, request_id):
        return {"predecessor": request_id, "reason": "user_request"}


class SharedPictureTest(SharedCase):
    def test_two_runs_at_once_register_and_send_only_one(self):
        """两次接续同时补同一视图：登记、预留、收下各一次，另一次取回同一笔。费用只记在发出的一方，图两边都能用。"""
        for turn in range(6):
            with self.subTest(turn=turn):
                view, names = f"v{turn}", (f"a{turn}", f"b{turn}")
                sessions = {name: self.follow(name, images=20) for name in names}
                start = threading.Barrier(2)

                def ask(name):
                    start.wait()
                    return sessions[name].submit(self.shot(name, view))
                with ThreadPoolExecutor(2) as pool:
                    done = list(pool.map(ask, names))
                self.assertEqual([item["status"] for item in done], ["OK", "OK"], done)
                self.assertEqual(len({item["request"]["request_id"] for item in done}), 1)
                until(lambda: self.seen(sessions[names[0]], names[0], view)["state"] == "received")
                self.assertEqual(self.sent(view), 1)
                owner = done[0]["request"]["run_id"]
                spent = {name: 20 - sessions[name].balance(name)["calls"] for name in names}
                self.assertEqual(spent, {name: int(name == owner) for name in names})
                for name in names:
                    self.assertEqual([item["view"] for item in sessions[name].previews(name)["previews"]], [view] if turn == 0 else [f"v{n}" for n in range(turn + 1)])

    def test_the_picture_is_told_by_what_it_is_not_by_where_it_shows(self):
        """换运行、换授权还是同一张。委托不同就不是，各出各的。"""
        one = self.follow("s2")
        first = one.submit(self.shot("s2"))["request"]["request_id"]
        two = self.follow("s3")
        self.assertEqual(two.submit(self.shot("s3"))["request"]["request_id"], first)
        other = self.attach()
        inputs, copies = self.carry()
        other.open_run("s4", "search", grant(id="s4", uses=USES, limits={"calls": 9, "images": 9}), {**inputs, "commission": {"id": "另一份委托"}}, copies)
        self.assertNotEqual(other.submit(self.shot("s4"))["request"]["request_id"], first)
        self.assertEqual(self.sent(), 2)

    def test_a_lost_receipt_is_reconciled_before_anything_is_sent(self):
        """回执丢了：重启后另一次运行先查那一笔，查到有图就用，不另发。"""
        self.follow("s2", {"出一张 full 图": "lost"}).submit(self.shot("s2"))
        two = self.follow("s3")
        self.assertEqual(self.seen(two, "s3")["state"], "unknown")
        done = two.submit(self.shot("s3"))
        self.assertEqual((done["status"], done["request"]["state"], done["request"]["run_id"], self.sent()), ("OK", "received", "s2", 1))
        self.assertEqual(len(two.previews("s3")["previews"]), 1)

    def test_an_unclear_one_blocks_only_its_own_view(self):
        """查不清的那一张不补发，另一必要视图照常申请。"""
        self.follow("s2", {"出一张 full 图": "blind"}).submit(self.shot("s2"))
        two = self.follow("s3")
        held = two.submit(self.shot("s3"))
        self.assertEqual((held["request"]["state"], held["request"]["run_id"], held["position"]["follow"]), ("unknown", "s2", None))
        self.assertIn("还没有核实停止", held["position"]["next"])
        self.assertEqual(two.submit(self.shot("s3", "detail"))["request"]["state"], "received")
        self.assertEqual((self.sent(), self.sent("detail"), two.balance("s3")["calls"]), (1, 1, 19))

    def test_revoked_or_given_up_is_not_proof_that_it_stopped(self):
        """原运行撤权、放弃都不算停止。核实停止之后，另一次运行才接着补一次，旧费归旧授权，新费归新授权。"""
        for way in ("撤权", "放弃"):
            with self.subTest(way=way):
                self.setUp()
                one = self.follow("s2", {"出一张 full 图": "blind"}, reconcile_s=10)
                old = one.submit(self.shot("s2"))["request"]["request_id"]
                if way == "撤权":
                    one.revoke("s2", "me", "不做了")
                else:
                    self.clock.now += 11
                    one.resume("s2")
                    self.assertEqual(one.resume("s2", old, {"choice": "abandon", "by": "me", "basis": "不等了"})["status"], "OK")
                two = self.follow("s3")
                for again in (None, self.again(old)):
                    answer = two.submit(self.shot("s3"), again)
                    self.assertTrue(answer["status"] == "CONFLICT" or answer["request"]["request_id"] == old, answer)
                self.assertEqual((self.sent(), two.balance("s3")), (1, {"calls": 20, "images": 5}))
                # 执行端后来能证明它停了，没有图。
                entry = self.executor._load(old)
                self.executor._save(old, {**entry, "hidden": False, "dead": True})
                blocked = two.submit(self.shot("s3"))
                self.assertEqual((blocked["status"], self.sent()), ("CONFLICT", 1), "没有写明前序，不当成首发")
                self.assertEqual(self.seen(two, "s3")["follow"], {"predecessor": old, "reason": "user_request"})
                done = two.submit(self.shot("s3"), self.again(old))
                self.assertEqual((done["status"], done["request"]["run_id"], done["request"]["predecessor"], self.sent()), ("OK", "s3", old, 2), done)
                self.assertEqual((one.balance("s2")["calls"], two.balance("s3")["calls"]), (19, 19))
                # 停下的那张费用查不清，仍按预留上界占着项目张数。
                self.assertEqual(two.balance("s3")["images"], 4)

    def test_only_one_of_two_followers_gets_through(self):
        """两次运行同时要接着同一笔补：只有一次。"""
        old = self.follow("s2", {"出一张 full 图": "dead"}).submit(self.shot("s2"))["request"]["request_id"]
        sessions, start = {name: self.follow(name) for name in ("s3", "s4")}, threading.Barrier(2)

        def ask(name):
            sessions[name].resume(name)
            start.wait()
            return sessions[name].submit(self.shot(name), self.again(old))
        with ThreadPoolExecutor(2) as pool:
            done = list(pool.map(ask, sessions))
        until(lambda: self.seen(sessions["s3"], "s3")["state"] == "received")
        self.assertEqual(self.sent(), 2, done)
        self.assertEqual(sorted(20 - sessions[name].balance(name)["calls"] for name in sessions), [0, 1])
        self.assertTrue(all(item["status"] == "OK" or item["status"] == "CONFLICT" for item in done), done)

    def test_registered_but_never_sent_is_not_sent_twice(self):
        """登记了还没发就中断：另一次运行对账后接着补。原运行再 resume 也不会又发一次。"""
        one = self.follow("s2")
        one._dispatch = lambda *given: (_ for _ in ()).throw(KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            one.submit(self.shot("s2"))
        two = self.follow("s3")
        two.resume("s3")
        old = self.seen(two, "s3")
        self.assertEqual((old["state"], self.sent()), ("not_accepted", 0))
        self.assertEqual(two.submit(self.shot("s3"), old["follow"])["request"]["state"], "received")
        again = self.attach()
        again.resume("s2")
        self.assertEqual((self.sent(), len(again.previews("s2")["previews"]), again.balance("s2")["calls"]), (1, 1, 20))

    def test_a_run_still_at_work_is_left_alone(self):
        """那次运行正在推进时，不去查它，更不替它取消。"""
        class Slow(ControlledExecutor):
            def _answer(self, *given):
                gate.wait(5)
                return super()._answer(*given)
        gate = threading.Event()
        one = self.follow("s2", executor=Slow(self.home / "controlled"))
        worker = threading.Thread(target=one.submit, args=(self.shot("s2"),))
        worker.start()
        two = self.follow("s3")
        self.assertTrue(until(lambda: self.sent() == 1))
        held = two.submit(self.shot("s3"))
        self.assertEqual((held["request"]["state"], held["request"]["run_id"]), ("sent", "s2"))
        self.assertEqual(two.submit(self.shot("s3"), self.again(held["request"]["request_id"]))["status"], "CONFLICT")
        gate.set()
        worker.join()
        self.assertEqual((two.submit(self.shot("s3"))["request"]["state"], self.sent()), ("received", 1))

    def test_a_later_redraw_elsewhere_does_not_swap_what_was_judged(self):
        """接续运行重出之后，父运行仍用原来那张。"""
        first = self.parent.submit(self.shot("s1"))["request"]["request_id"]
        before = self.parent.previews("s1")["previews"]
        two = self.follow("s2")
        self.assertEqual(two.submit(self.shot("s2", segments=[{"source": "brief", "text": "出一张 full 图，改正"}], must_carry=["改正"]), self.again(first))["status"], "OK")
        self.assertEqual(self.parent.previews("s1")["previews"], before)
        self.assertNotEqual(two.previews("s2")["previews"][0]["request_id"], first)
        self.assertIn("后来重出过这张图", self.seen(self.parent, "s1")["next"])

    def test_the_project_total_is_shared_until_the_user_raises_it(self):
        """项目张数两次授权共用。用完之后换授权不能补，用户明确增额之后才可以。"""
        one = self.follow("s2", images=2)
        for view in ("full", "detail"):
            self.assertEqual(one.submit(self.shot("s2", view))["status"], "OK")
        two = self.follow("s3", images=2)
        self.assertEqual(two.balance("s3")["images"], 0)
        refused = two.submit(self.shot("s3", "back"))
        self.assertEqual((refused["status"], self.sent("back")), ("LIMIT", 0), refused)
        self.assertEqual(two.submit(self.shot("s3"))["status"], "OK", "已有的照样能用")
        self.assertEqual(two.raise_limits("s3", "再加一张", {"images": 1}, "别人", "想要")["status"], "DENIED")
        self.assertEqual(two.raise_limits("s3", "再加一张", {"images": 1}, "me", "补背面")["status"], "OK")
        self.assertEqual((two.submit(self.shot("s3", "back"))["status"], two.balance("s3")["images"]), ("OK", 0))

    def test_no_more_than_three_sends_for_one_picture_over_all_runs(self):
        """同一张图各次运行合计最多发三次，再多由用户决定。"""
        last = None
        for name in ("s2", "s3", "s4"):
            last = self.follow(name, {"出一张 full 图": "fail"}).submit(self.shot(name), last and self.again(last))["request"]["request_id"]
        five = self.follow("s5")
        self.assertEqual((five.submit(self.shot("s5"), self.again(last))["status"], self.sent()), ("LIMIT", 3))

    def test_giving_up_belongs_to_the_run_that_sent_it(self):
        one = self.follow("s2", {"出一张 full 图": "blind"}, reconcile_s=0)
        old = one.submit(self.shot("s2"))["request"]["request_id"]
        one.resume("s2")
        two = self.follow("s3")
        answer = two.resume("s3", old, {"choice": "abandon", "by": "me", "basis": "不等了"})
        self.assertEqual((answer["status"], self.seen(one, "s2")["state"]), ("DENIED", "unresolved"))


class CarryTest(SharedCase):
    def test_all_or_nothing(self):
        """要带来的有一条不在父运行里，整次接续都不登记。"""
        harness, (inputs, copies) = self.attach(), self.carry()
        for wrong in ([*copies, ("candidate", "C-没有")], []):
            with self.assertRaises(Refused):
                harness.open_run("s2", "search", grant(id="s2", uses=USES), inputs, wrong)
            self.assertEqual(harness.query("s2")["status"], "NOT_FOUND")

    def test_the_parent_is_not_touched(self):
        before = self.parent.query("s1")
        harness = self.follow("s2")
        harness.submit(self.shot("s2"))
        after = self.attach().query("s1")
        self.assertEqual((after["records"], after["revoked"]), (before["records"], before["revoked"]))
        self.assertEqual([p for p in after["positions"] if p["use"] == "ideation"], [p for p in before["positions"] if p["use"] == "ideation"])

    def test_another_project_cannot_be_continued(self):
        harness, (inputs, copies) = self.attach(project="q"), self.carry()
        with self.assertRaises(Refused) as refused:
            harness.open_run("s2", "search", grant(id="s2", project="q", uses=USES), inputs, copies)
        self.assertEqual(refused.exception.status, "NOT_FOUND")




if __name__ == "__main__":
    unittest.main()
