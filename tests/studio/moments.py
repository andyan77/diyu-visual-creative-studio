"""留下的机会：一个动作放在哪个时点，各有什么结果。"""

from opportunities import Combination
from reassign import ROLES


class Moments(Combination):
    """同一个动作放在三个时点。派发前，依据不再成立的不换；派发后，做过什么就是什么，只标明依据失效。"""

    moments = {}

    def setUp(self):
        super().setUp()
        self.grant["uses"].append("text_task")
        self.grant["limits"] = {"calls": 7, "images": 4}

    def walk_moments(self):
        def answer(*given):
            for item in given:
                self.now.confirm("r1", (self.ready / "question").read_text(encoding="utf-8"), item)

        def lose():
            self.lose(next(item["ref"] for item in self.now.harness.previews("r1")["previews"] if item["candidate"] == self.id_of(ROLES)))
        # 动作 →（怎样做，派发前应有的结果）。换：照样改派。不换：按原计划。等：先不派发，到时按原计划。
        acts = {
            "没有变化": (lambda: None, "换"), "改口": (lambda: answer("rejected"), "不换"),
            "改口又改回": (lambda: answer("rejected", "confirmed"), "换"),
            "跳过": (lambda: answer("skipped"), "不换"), "主责更正": (lambda: self.amend("rejected"), "不换"),
            "依据的图丢了": (lose, "等"), "到了时限": (lambda: setattr(self, "shift", 3601), "换"),
            "额度刚好够": (lambda: self.spend(2), "换"), "额度差一": (lambda: self.spend(1), "不换")}
        for moment, state in self.moments.items():
            for name, (act, expected) in acts.items():
                with self.subTest(moment=moment, act=name):
                    self.prepare(state)
                    if moment == "登记前":
                        self.support("齐全")
                    act()
                    self.now.resume("r1")
                    if moment == "派发后":
                        want, stale = (0, 1), expected != "换" and name != "额度差一"
                    else:
                        want, stale = {"换": (0, 1), "不换": (1, 0), "等": (0, 0)}[expected], False
                    view = self.now.query("r1")
                    self.assertEqual((self.got(), bool((view["feedback"]["assigned"] or {}).get("stale"))), (want, stale), view["feedback"])
                    self.shift = 3601
                    self.now.resume("r1")
                    self.assertEqual(self.got(), (1, 0) if want == (0, 0) else want, "再来一次")
                    self.assertGreaterEqual(min(self.now.query("r1")["balance"].values()), 0)
