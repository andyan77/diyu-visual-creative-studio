"""跨运行的同一张预览图：只出一次，没有核实停止不补发，费用各归各的授权，项目张数共用。

不装 CIE。两次接续运行都从同一父运行带来同一版方案，各有自己的授权。
"""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from support import SearchCase, grant, task, until

from harness import Harness, Refused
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

    def follow(self, run_id, faults=None, images=6, executor=None, commission=None, **changes):
        """像另一次会话一样开一次接续运行。"""
        harness = self.attach(faults, executor=executor)
        inputs, copies = self.carry()
        inputs |= {"commission": commission} if commission else {}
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

    def mine(self, run_id):
        with self.sessions[-1].store.read() as db:
            return [row["request_id"] for row in db.execute("SELECT request_id FROM requests WHERE run_id = ? AND position LIKE 'C-%'", (run_id,))]

    def again(self, request_id):
        return {"predecessor": request_id, "reason": "user_request"}


class SharedPictureTest(SharedCase):
    def test_two_runs_at_once_register_and_send_only_one(self):
        """两次接续同时首发同一视图：登记、预留、收下各一次，另一次取回同一笔。费用只记在发出的一方，图两边都能用。

        首发没有前序，数据库的唯一约束管不到，全靠登记的写事务里查。两边委托不同时也一样。
        """
        for turn in range(6):
            with self.subTest(turn=turn):
                view, names = f"v{turn}", (f"a{turn}", f"b{turn}")
                sessions = {name: self.follow(name, images=20, commission={"id": name} if turn % 2 else None) for name in names}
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
        """换运行、换授权、换委托、待发内容不同，都还是同一张，不另起首发。"""
        one = self.follow("s2")
        first = one.submit(self.shot("s2"))["request"]["request_id"]
        two = self.follow("s3")
        self.assertEqual(two.submit(self.shot("s3"))["request"]["request_id"], first)
        other = self.follow("s4", commission={"id": "另一份委托"})
        changed = self.shot("s4", segments=[{"source": "brief", "text": "出一张 full 图，换个说法"}], must_carry=["换个说法"])
        for given in (self.shot("s4"), changed):
            self.assertEqual(other.submit(given)["request"]["request_id"], first)
        self.assertEqual((self.sent(), other.balance("s4")["calls"]), (1, 20))

    def test_the_same_words_from_an_unrelated_run_are_not_the_same_version(self):
        """另一次运行自己写出同样的文字，不是同一版方案：看不到这边的图，各出各的。"""
        first = self.follow("s2").submit(self.shot("s2"))["request"]["request_id"]
        other = self.attach()
        other.open_run("s9", "search", grant(id="s9", uses=USES, limits={"calls": 9, "images": 9}))
        other.record("s9", "candidate", self.item, self.parent.recorded("s1", "candidate")[self.item])
        self.assertEqual((other.previews("s9")["previews"], other.query("s9", first)["status"]), ([], "NOT_FOUND"))
        self.assertNotEqual(other.submit(self.shot("s9"))["request"]["request_id"], first)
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
                self.assertEqual(self.seen(two, "s3")["follow"], {"predecessor": old, "reason": "fill_gap"})
                done = two.submit(self.shot("s3"), self.seen(two, "s3")["follow"])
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

    def test_a_follower_cut_off_at_registering_never_makes_two(self):
        """原运行登记了还没发就中断，接续的一方又在登记前或登记后中断：两边先后恢复，合计只收一笔。"""
        def cut(*given):
            raise KeyboardInterrupt
        for when in ("登记之前", "登记之后"):
            for order in (("s2", "s3"), ("s3", "s2")):
                with self.subTest(when=when, order=order):
                    self.setUp()
                    one = self.follow("s2")
                    one._dispatch = cut
                    with self.assertRaises(KeyboardInterrupt):
                        one.submit(self.shot("s2"))
                    # 还没有核实没发出之前，不能接在它后面。
                    two = self.follow("s3")
                    settle, two._settle_others = two._settle_others, lambda *given: None
                    old = self.mine("s2")[0]
                    self.assertEqual(two.submit(self.shot("s3"), self.again(old))["status"], "CONFLICT")
                    two._settle_others = settle
                    two.resume("s3")
                    setattr(two, "_may_follow" if when == "登记之前" else "_dispatch", cut)
                    with self.assertRaises(KeyboardInterrupt):
                        two.submit(self.shot("s3"), self.seen(two, "s3")["follow"])
                    self.assertEqual((self.sent(), len(self.mine("s3"))), (0, int(when == "登记之后")))
                    for name in (*order, *order):
                        self.attach().resume(name)
                    self.assertEqual(self.sent(), 1)
                    self.assertEqual([len(self.attach().previews(name)["previews"]) for name in order], [1, 1])

    def test_filling_in_on_stale_news_takes_the_picture_that_came_meanwhile(self):
        """看到没有图、正要接着补的时候，原运行恢复并出完了图：取回那张，不再补。用户明确要求重出的不受影响。"""
        one = self.follow("s2")
        one._dispatch = lambda *given: (_ for _ in ()).throw(KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            one.submit(self.shot("s2"))
        two, three = self.follow("s3"), self.follow("s4")
        two.resume("s3")
        follow = self.seen(two, "s3")["follow"]
        self.attach().resume("s2")
        done = two.submit(self.shot("s3"), follow)
        self.assertEqual((done["status"], done["request"]["run_id"], self.sent(), two.balance("s3")["calls"]), ("OK", "s2", 1, 20))
        # 中间又被别人重出过的，也取有图的那张。
        redone = three.submit(self.shot("s4"), self.again(follow["predecessor"]))["request"]["request_id"]
        self.assertEqual((two.submit(self.shot("s3"), follow)["request"]["request_id"], self.sent()), (redone, 2))

    def test_the_first_one_wakes_up_while_the_other_follows(self):
        """原运行恢复重发，和另一运行接着它补，同时发生：只收一笔。"""
        for turn in range(6):
            with self.subTest(turn=turn):
                view, names = f"v{turn}", (f"a{turn}", f"b{turn}")
                one = self.follow(names[0], images=20)
                one._dispatch = lambda *given: (_ for _ in ()).throw(KeyboardInterrupt)
                with self.assertRaises(KeyboardInterrupt):
                    one.submit(self.shot(names[0], view))
                one, two = self.attach(), self.follow(names[1], images=20)
                two.resume(names[1])
                follow, start = self.seen(two, names[1], view)["follow"], threading.Barrier(2)

                def go(work):
                    start.wait()
                    return work()
                with ThreadPoolExecutor(2) as pool:
                    list(pool.map(go, (lambda: one.resume(names[0]), lambda: two.submit(self.shot(names[1], view), follow))))
                until(lambda: self.seen(two, names[1], view)["state"] == "received")
                self.assertEqual(self.sent(view), 1)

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

    def test_a_larger_new_grant_only_adds_the_difference(self):
        """新授权由用户写了更大的上限：只多出差额，累计没有清零，也写得明白。"""
        one = self.follow("s2", images=2)
        for view in ("full", "detail"):
            one.submit(self.shot("s2", view))
        two = self.follow("s3", images=3)
        self.assertEqual(two.query("s3")["project_images"], {"used": 2, "received": 2, "limit": 3, "left": 1})
        self.assertEqual([two.submit(self.shot("s3", view))["status"] for view in ("back", "side")], ["OK", "LIMIT"])
        self.assertEqual(one.query("s2")["project_images"], {"used": 3, "received": 3, "limit": 2, "left": 0})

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

    def test_a_copy_remembers_which_saving_it_came_from(self):
        """带来的记录记下来源是哪一次存下的。父运行之后改过又改回，追到的仍是带来时的那一次。"""
        harness, (inputs, copies) = self.attach(), self.carry()
        harness.describe({"x": "1"}, {})
        harness.record("s1", "note", "n", {"text": "原话"})
        harness.open_run("s2", "search", grant(id="s2", uses=USES), inputs, [*copies, ("note", "n")])
        first = harness.trace("s2")["records"]["note/n"]
        harness.describe({"x": "2"}, {})
        for text in ("改过", "原话"):
            harness.record("s1", "note", "n", {"text": text}, revise=True)
        self.assertEqual(harness.trace("s2")["records"]["note/n"], first)
        old, _, back = harness.trace("s1")["records"]["note/n"]
        self.assertEqual((first[0]["runtime"], old["ref"]), (old["runtime"], back["ref"]))
        self.assertNotEqual(old["runtime"], back["runtime"])

    def test_taking_a_chance_over_needs_the_right_to_do_it(self):
        """接的一方没有用途、撤了权或余量不够：写事务里拒绝，父运行的机会不动。"""
        self.search(IDEAS, {"标题一": "reject", "标题二": "reject"}, run_id="p", uses=USES, limits={"calls": 20, "images": 6})
        for name, changes, status in (
                ("n1", {"uses": ["preview"]}, "DENIED"), ("n2", {"limits": {"calls": 0, "images": 6}}, "LIMIT"), ("n3", {}, "DENIED")):
            with self.subTest(name):
                harness = self.attach()
                inputs, copies = self.carry("p", [], ["b1/o1"])
                harness.open_run(name, "search", grant(**{"id": name, "uses": USES, **changes}), inputs, copies)
                if name == "n3":
                    harness.revoke(name, "me", "不做了")
                with self.assertRaises(Refused) as refused:
                    harness.record(name, "plan", "plan", {"any": 1}, still=lambda: harness.take_over(name))
                self.assertEqual((refused.exception.status, harness.query("p")["continued"], harness.recorded(name, "plan")), (status, [], {}))

    def test_the_parent_is_not_touched(self):
        before = self.parent.query("s1")
        harness = self.follow("s2")
        harness.submit(self.shot("s2"))
        after = self.attach().query("s1")
        self.assertEqual((after["records"], after["revoked"]), (before["records"], before["revoked"]))
        self.assertEqual([p for p in after["positions"] if p["use"] == "ideation"], [p for p in before["positions"] if p["use"] == "ideation"])

    def test_another_project_or_operator_cannot_continue_it(self):
        """别的项目和操作者接续不了这次运行，也就不会替它的图另起一张。"""
        self.sessions.append(Harness(self.home, "you", "p", ControlledExecutor(self.home / "controlled"), self.clock))
        for harness, changes in ((self.attach(project="q"), {"project": "q"}), (self.sessions[-2], {"operator": "you"})):
            inputs, copies = self.carry()
            with self.assertRaises(Refused) as refused:
                harness.open_run("s2", "search", grant(id="s2", uses=USES, **changes), inputs, copies)
            self.assertEqual((refused.exception.status, harness.query("s2")["status"]), ("NOT_FOUND", "NOT_FOUND"))




if __name__ == "__main__":
    unittest.main()
