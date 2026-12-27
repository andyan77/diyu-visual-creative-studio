"""在决定和生效之间插进一个动作：各时点的埋法，和留下的机会要一份或两份时的底座。"""

import threading

from reassign import LENGTH, ROLES, FeedbackCase

# 决定前：还没有恢复。登记前：已经决定，请求还没有登记。登记后：已登记，还没有交出去。
# 送达时：已交给执行端，还没有收下。收下后：执行端收下了，还没有返回。
MOMENTS = ("决定前", "登记前", "登记后", "送达时", "收下后")


class EffectCase(FeedbackCase):
    parts = 1

    def setUp(self):
        super().setUp()
        self.of(self.parts, self.parts)

    def of(self, old, new):
        """原任务和替代任务各要几份。"""
        self.matrix["search_directions"][2]["operators"][0]["outputs"] = old
        self.matrix["search_directions"][0]["operators"][1]["outputs"] = new
        self.commission["max_outputs"], self.parts = 2 + max(old, new), old

    def during(self, moment, act, go=None):
        """恢复一次（或按 go 推进），在给定的时点由另一会话做一件事，只做一次。几份的都走到同一时点才做。返回做的结果。"""
        parts, said, go_on = self.parts, [], go or (lambda: self.now.resume("r1"))
        if moment == "决定前":
            said.append(act())
            self.done = go_on()
            return said[0]
        spot = {"登记前": (self.now, "_dispatch"), "登记后": (self.now.harness, "_dispatch"),
                "送达时": (self.now.harness.executor, "send"), "收下后": (self.now.harness.executor, "_answer")}[moment]
        # 可控端给出结果时占着账本，几份不会同时走到那里。
        work, wait = getattr(*spot), 1 if moment in ("登记前", "收下后") else parts
        arrived, lock, go = [], threading.Lock(), threading.Event()

        def step(*given, **options):
            with lock:
                arrived.append(1)
                last = len(arrived) == wait
            if last:
                try:
                    said.append(act())
                finally:
                    go.set()
            self.assertTrue(go.wait(20))
            return work(*given, **options)
        setattr(*spot, step)
        self.done = go_on()
        setattr(*spot, work)
        return said[0]

    def rechecking(self, act, nth):
        """第 nth 次重算之前做 act。一份任务每次发送重算两次：登记时和收下时，都在写事务里。"""
        weigh, seen = self.now._weigh, []

        def step(run_id, then=None):
            if then:
                seen.append(1)
                if len(seen) == nth:
                    act()
            return weigh(run_id, then)
        self.now._weigh = step

    def answered(self, answer):
        """用户已经答过，返回那个问题。之后换一个会话来推进，self.other 是用户那边的会话。"""
        question = self.offered()
        if answer:
            self.assertEqual(self.now.confirm("r1", question, answer)["status"], "OK")
        self.other = self.studio()
        self.now = self.studio()
        return question

    def finish(self, want):
        """再恢复、重启后再恢复、等到时限再恢复，执行端收到的都不变。"""
        for turn in ("再来一次", "重启后", "到时限"):
            self.shift = 3601 if turn == "到时限" else self.shift
            self.now.resume("r1")
            self.assertEqual(self.got(), want, turn)
            self.now = self.studio()
        self.assertGreaterEqual(min(self.now.query("r1")["balance"].values()), 0)

    def calls(self):
        return self.now.query("r1")["balance"]["calls"]

    def picture(self, name):
        return next(item["ref"] for item in self.now.harness.previews("r1")["previews"] if item["candidate"] == self.id_of(name))

    def improved(self):
        """主责把其中一案改成新的一版，沿用原来的图。"""
        return self.other.revise("r1", {
            "parent": self.id_of(LENGTH), "proposal": "毛衣向上收短一截，衬衫下摆放出来", "key_relations": ["分界落在衬衫下摆"],
            "conditions": [], "by": "搭配主责", "stand_in": True, "basis": "只改下摆", "keeps": {"full": "机位和毛衣不变"}})


class AlikeCase(EffectCase):
    """袖口也在全身图上看，所以两案全部关系都确证相同，主责又认为可以互换：另有一组合并要请用户确认。"""

    facts = {name: {"cuff_exposure": "两侧相同", **facts} for name, facts in EffectCase.facts.items()}

    def setUp(self):
        super().setUp()
        self.matrix["relations"][1]["views"] = ["full"]
        self.interchange = {"form": "confirmed", "detail": "confirmed"}

    def lead(self, question):
        answer = super().lead(question)
        if question.kind == "observation":
            boundary, cuff = self.effects[self.works(question.subject)]
            answer["effects"] = {"layer_boundary": boundary, "cuff_exposure": cuff}
        return answer

    def merging(self):
        """等用户确认的那一组合并。"""
        found = {key: item for key, item in self.now.harness.recorded("r1", "question").items() if item["kind"] == "merge"}
        key = sorted(found)[0]
        self.assertEqual(set(found[key]["materials"][2:]), {self.id_of(ROLES), self.id_of(LENGTH)})
        return key


__all__ = ["LENGTH", "MOMENTS", "ROLES", "AlikeCase", "EffectCase"]
