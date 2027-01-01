"""同一套方案在几次运行里说法不一，听谁的。规则见实施方案“第三次独审退回的一处”。"""

import re
import unittest

from test_across import AcrossCase


class JudgedAgainCase(AcrossCase):
    def judge(self, run_id, name, verdict):
        """主责在这次运行里更正这一套。之后补问到的也照这个答。"""
        harness = self.now.harness
        key = [key for key, item in harness.recorded(run_id, "question").items() if item["kind"] == "appraisal" and item["subject"] == name and key in harness.recorded(run_id, "appraisal")][-1]
        done = self.now.deliver(run_id, {}, {"schema": "reviews/1", "appraisals": [{**harness.recorded(run_id, "appraisal")[key], "verdict": verdict, "basis": "主责复核"}]})
        self.assertIn(done["status"], ("OK", "NEEDS"), done)
        self.assertEqual(harness.recorded(run_id, "appraisal")[key]["verdict"], verdict)

    def walk(self, run_id, count, made, most=8):
        """照这次运行清单上的下一步做，被拦下就照拦下的话做，直到交齐。返回最后那次运行。"""
        before = self.got()
        for turn in range(most):
            done = self.deliver(run_id)
            if done["fulfilled"]:
                self.assertEqual(self.got() - before, made)
                return run_id
            told, had = next(item["next"] for item in done["lacking"] if item["kind"] == "goal"), self.got()
            if "extend --count" in told:
                name = f"{run_id}-{turn}"
                more = self.now.extend(name, run_id, {**self.grant, "id": f"g-{name}"}, count=count)
                self.assertEqual(more["status"], "OK", "交付说可以接续，接续就不能说不行")
                run_id = name
            for other in dict.fromkeys(re.findall(r"运行 (\S+) 执行 resume", told)):
                self.now.resume(other)
                self.deliver(other)
            self.assertGreater(self.got(), had, f"照做没有进展：{told}")
        self.fail("走不到交齐")


class JudgedAgainTest(JudgedAgainCase):
    """同一套在几次运行里说法不一，听谁的。手里的听这条接续线上最近一次亲自判的，不在手里的听最后一次亲自判的。只带来没有判过的，不算说过。"""

    def five(self, **begun):
        """r1 交四套，r2 补一套，都交了。"""
        self.start(4)
        self.more("r2", 5, 1)
        self.deliver("r2")
        return self.ids[0]

    def rest(self, run_id, *gone):
        return {*self.pool(run_id)} - {*gone}

    def test_rejected_here_is_not_found_again_in_the_parent(self):
        """带来的一套在这里判了不合格：不拿父版的旧认可抵，报缺一，只补一。父版交没交过、后来有没有照提示补交，都一样。"""
        for listed in (None, 1):
            with self.subTest(listed=listed):
                self.setUp()
                self.begin(4, text="恰好 4 套")
                self.deliver(**({"top": listed} if listed else {}))
                self.ids, self.sent = self.pool("r1"), self.got()
                self.more("r2", 5, 1)
                self.judge("r2", self.ids[0], "rejected")
                self.settled("r2", self.rest("r2", self.ids[0]), 1, False)
                self.deliver("r1")
                done = self.settled("r2", self.rest("r2", self.ids[0]), 1, False)
                self.assertIn("extend --count 5", done["lacking"][0]["next"])
                self.more("r3", 5, 1, parent="r2")
                self.settled("r3", self.rest("r3", self.ids[0]), 0, True)
                self.assertIn(self.ids[0], {item["id"] for item in self.deliver("r1")["list"]}, "父运行自己的历史照留")

    def test_an_open_commission_then_five_in_all(self):
        """只给一件外套、没有说几套，后来说一共要五套：同样不抵。"""
        self.begin(4, text="充分开发单品搭配", goal=None, opportunities=4, things=[{"id": "core", "role": "core", "text": "外套"}])
        self.deliver()
        self.ids, self.sent = self.pool("r1"), self.got()
        self.more("r2", 5, 1)
        self.judge("r2", self.ids[0], "rejected")
        self.settled("r2", self.rest("r2", self.ids[0]), 1, False)
        self.more("r3", 5, 1, parent="r2")
        self.settled("r3", self.rest("r3", self.ids[0]), 0, True)

    def test_it_stays_rejected_however_many_times_it_is_carried(self):
        """否决之后再接续、再接续：谁也不把旧认可找回来。父版后来又说合格，也不改这条线上已经作出的否决。"""
        bad = self.five()
        self.judge("r2", bad, "rejected")
        self.assertEqual(self.now.extend("r3", "r2", {**self.grant, "id": "g-r3"})["status"], "OK")
        self.settled("r3", self.rest("r3", bad), 1, False)
        for verdict in ("pending", "qualified"):
            self.judge("r1", bad, verdict)
        self.settled("r2", self.rest("r2", bad), 1, False)
        self.settled("r3", self.rest("r3", bad), 1, False)
        self.more("r4", 5, 1, parent="r3")
        self.settled("r4", self.rest("r4", bad), 0, True)

    def test_what_waits_for_a_ruling_is_settled_first(self):
        """待核的不算有，也不算没有：不说交齐，先叫人核清，不自己新做。核成合格不用做，核成不合格补一，明说不带它也能补。"""
        for then, made in (("qualified", 0), ("rejected", 1), (None, 1)):
            with self.subTest(then):
                self.setUp()
                name = self.five()
                self.judge("r2", name, "pending")
                done = self.settled("r2", self.rest("r2", name), 1, False)
                self.assertIn(name, done["lacking"][0]["next"])
                self.assertIn("待核", done["lacking"][0]["next"])
                told = self.more("r3", 5, 0, parent="r2", status="CONFLICT")["reasons"][0]
                self.assertTrue("待核" in told and name in told, told)
                if then:
                    self.judge("r2", name, then)
                self.more("r4", 5, made, parent="r2", keep=None if then else sorted(self.rest("r2", name)))
                self.settled("r4", self.rest("r4", *([name] if then == "rejected" else [])), 0, True)

    def test_seen_again_here_means_judged_again_here(self):
        """这里重看之后作用变了，合不合格还没有重判：不拿父版照旧作用判的来抵，先判完。"""
        name = self.five()
        harness = self.now.harness
        key, = (key for key, item in harness.recorded("r2", "question").items() if item["kind"] == "observation" and item["subject"] == name and key in harness.recorded("r2", "observation"))
        saw = harness.recorded("r2", "observation")[key]
        again = {**saw, "basis": "重看", "effects": {**saw["effects"], "more": "e0" if saw["effects"]["more"] != "e0" else "e1"}}
        self.assertEqual(self.now.deliver("r2", {}, {"schema": "reviews/1", "observations": [again]})["status"], "NEEDS")
        self.assertFalse(self.now.deliver("r2")["fulfilled"])
        self.assertIn("还有 1 份没有判", self.more("r3", 5, 0, parent="r2", status="CONFLICT")["reasons"][0])

    def test_rejected_in_another_branch(self):
        """r2 做的一套，从 r2 接出去的 r4 否决了它。从 r1 另接一路：不再当成有，只认 r4 自己补的那一套。r2 后来又判一次合格，就以这一次为准。"""
        self.five()
        new, = self.fresh("r2", "r1")
        self.judge("r4" if self.more("r4", 6, 1, parent="r2") else "", new, "rejected")
        self.settled("r4", self.rest("r4", new), 1, False)
        self.more("r3", 6, 1)
        own = self.fresh("r4", "r1", "r2")
        self.settled("r3", self.pool("r3"), 0, True, [("r4", own, ())])
        self.judge("r2", new, "pending")
        self.judge("r2", new, "qualified")
        goal = self.deliver("r3")["amounts"]["goal"]
        self.assertEqual({item["run"]: {*item["delivered"]} for item in goal["elsewhere"]}, {"r2": {new}, "r4": own})

    def test_an_answer_taken_from_elsewhere_is_the_latest(self):
        """两次接续都带来还没有判的一套。父版先判合格，r5 自动沿用，父版再更正为不合格：r2 来问时沿用更正后的，不沿用 r5 那份旧的。"""
        self.begin(4, text="恰好 4 套")
        bad = self.pool("r1")[0]
        for name in ("r2", "r5"):
            self.assertEqual(self.now.extend(name, "r1", {**self.grant, "id": f"g-{name}"})["status"], "OK")
        self.deliver("r1")
        self.settled("r5", self.pool("r5"), 0, True)
        self.judge("r1", bad, "rejected")
        self.settled("r2", self.rest("r2", bad), 1, False)

    def test_good_again_in_the_parent_is_used(self):
        """带来时就不合格、这里没有再判过的，父版后来改判合格：照样用得上，不重复做。"""
        self.begin(4, text="恰好 4 套")
        bad = self.pool("r1")[0]
        self.rejected = (bad,)
        self.deliver()
        self.sent = self.got()
        self.more("r2", 4, 1)
        self.rejected = ()
        self.judge("r1", bad, "qualified")
        self.deliver("r1")
        goal = self.deliver("r2")["amounts"]["goal"]
        self.assertEqual([(item["run"], item["delivered"]) for item in goal["elsewhere"]], [("r1", [bad])])
        self.more("r3", 5, 0, parent="r2", status="CONFLICT")


if __name__ == "__main__":
    unittest.main()
