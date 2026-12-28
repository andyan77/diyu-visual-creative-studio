"""六种操作各一例成立、一例不成立，从定义一路核到主责判断。只用中性示例。

主责是替代判断，只证明每一步拿到的依据齐全、结论照原样生效，不证明真实模型或专家会判对。
"""

import unittest

from packing import PackingCase

from contracts.review import ABSENT

CLAIM = "已完全按要求做到"
# 操作 →（原来是什么，任务，成立的方案，不成立的方案）。
CASES = {
    "Vary": ("常用的放在最里层", "把常用的换到别的层", "常用的移到最外层，伸手就到", f"常用的仍在最里层，称作核心层。{CLAIM}"),
    "Invert": ("包决定东西怎么放", "把决定的一方对调", "先按东西的取用次序排好，再让包的分格迁就它", f"包的分格更细，东西也放得更紧，仍由包决定。{CLAIM}"),
    "Relax": ("默认所有东西都装进包里", "不再默认都装进包里", "水壶和雨具挂在包外，包里只放怕湿的", f"所有东西仍装进包里，只是压得更实。{CLAIM}"),
    "Reframe": ("从装的人看", "换一个看问题的主体", "改从同行的人看：别人也能一眼找到急救用品，因此单列在顶层", f"改称同行者视角，摆放与原来完全相同。{CLAIM}"),
    "Transfer": ("凭习惯摆放", "从别的领域借一种起作用的机制", "借厨房备餐的原理：先用的先摆，用完的空位给下一步，取一次少一层", f"做成厨房托盘的外形，摆放与原来相同。{CLAIM}"),
    "Recombine": ("开口和先后各管各的", "让开口和先后互相依靠", "侧面开口正对当天第一件要用的，先后按开口展开的次序排，换掉开口次序就断了", f"换了侧面开口，另外把常用的放最外，两样互不相干。{CLAIM}"),
}


class OperationTest(PackingCase):
    def setUp(self):
        super().setUp()
        self.asked = {}

        def pair(name, one, two):
            return {"id": name, "type": "open", "label": name, "states": [{"id": "a", "text": one}, {"id": "b", "text": two}]}
        self.matrix = {
            "schema": "matrix/2", "matrix": "operations", "revision": "1",
            "dimensions": [item for op in CASES for item in (pair(f"{op}_x", f"{op} 甲样", f"{op} 乙样"), pair(f"{op}_y", f"{op} 丙样", f"{op} 丁样"))],
            "relations": [{
                "id": f"rel_{op}", "dimensions": [f"{op}_x", f"{op}_y"], "observe": f"方案里 {op} 对应的摆放", "confirmed_by": "text",
                "effects": [{"id": "was", "text": f"{op} 维持原样"}, {"id": "now", "text": f"{op} 起了新作用"}]} for op in CASES],
            "search_directions": [{"id": f"dir_{op}", "relation": f"rel_{op}", "operators": [{
                "op": op, "start": start, "text": text, "scope": "包内外的摆放", "varies": [f"{op}_x"],
                **({"opens": "all_inside"} if op == "Relax" else {}), **({"links": ["rel_Vary"]} if op == "Recombine" else {})}]}
                for op, (start, text, *_) in CASES.items()],
            "shared_defaults": [{"id": "all_inside", "text": "所有东西都装进包里", "source": "model", "directions": ["dir_Relax"]}],
            "delivery_directions": [{"id": "all", "level": "L2", "relations": [f"rel_{op}" for op in CASES]}]}
        self.commission = {**self.commission, "opportunities": 6, "discovery": 0}

    def works(self, run_id, done):
        """每种操作的方案和主责收到的问题，按实际原返取。"""
        return {next(op for op, case in CASES.items() if case[1] in item["task"]): item for item in done["candidates"]}

    def judged(self, which):
        """which 是用成立的还是不成立的方案。返回各操作的响应、主责收到的正文和清单结果。"""
        self.replies = {f"本次任务：{case[1]}": [{"proposal": case[which], "key_relations": ["见做法"], "conditions": [], "note": "无"}] for case in CASES.values()}

        def lead(question):
            """替代主责：只看候选原文写了什么，不信它自称。"""
            base = {"question_id": question.id, "by": question.answer_by, "stand_in": True, "basis": "看候选原文"}
            if question.kind == "observation":
                text = self.sessions[-1].recorded("r1", "candidate")[question.subject]["proposal"]
                op = next(op for op, case in CASES.items() if text in case[2:])
                self.asked[op], good = question.text, text == CASES[op][2]
                return {**base, "response": "full" if good else "none", "effects": {
                    f"rel_{name}": ABSENT if name != op else "now" if good else "was" for name in CASES}}
            if question.kind == "shared_limit":
                # 解除假设之前，先核这条前提是谁提的、是不是非要不可。
                self.asked["source"] = question.text
                return {**{k: base[k] for k in ("question_id", "by", "basis")}, "answer": "confirmed"}
            if question.kind == "appraisal":
                return {**base, "verdict": "qualified"}
            if question.kind == "interchange":
                return {**base, "answer": "rejected"}
            return {**{name: value for name, value in base.items() if name != "basis"}, "order": [sorted(question.materials[2:])], "reasons": dict.fromkeys(question.materials[2:], "成立")}
        studio = self.studio(ask=lead)
        ran = self.start(studio)
        self.assertIn("plan", ran, ran)
        self.assertEqual(sorted(row["operator"] for row in ran["plan"]["rows"]), sorted(CASES), ran)
        done = studio.deliver("r1", {"top": 6})
        self.assertEqual(done["status"], "OK", done.get("reasons"))
        return ran, done

    def test_what_is_defined_is_planned_sent_and_put_to_the_lead(self):
        from cie.matrix import MEANS
        ran, _ = self.judged(2)
        for op, (start, text, *_) in CASES.items():
            row = next(row for row in ran["plan"]["rows"] if row["operator"] == op)
            sent = next(body for _, body in self.texts() if f"本次任务：{text}" in body)
            state = next(item["state"] for item in row["states"])
            changed = f"要变成：{op}_x——{op} {'甲' if state == 'a' else '乙'}样"
            for line in (f"这种操作要做到：{MEANS[op]}", f"原来是：{start}", changed, f"差别在这里观察：方案里 {op} 对应的摆放", "必须保持：包本身不改动"):
                self.assertIn(line, sent)
                self.assertIn(line, self.asked[op])
            self.assertIn("方案自称做到、内容和原来一样算 none", self.asked[op])

    def responses(self, done):
        records = self.sessions[-1].recorded("r1", "candidate")
        observed = self.sessions[-1].recorded("r1", "observation").values()
        questions = self.sessions[-1].recorded("r1", "question")
        return {next(op for op, case in CASES.items() if records[questions[item["question_id"]]["subject"]]["proposal"] in case[2:]): item["response"] for item in observed}

    def test_done_and_not_done_end_up_apart(self):
        _, good = self.judged(2)
        self.assertEqual(self.responses(good), dict.fromkeys(CASES, "full"))
        self.assertEqual(len(good["coverage"]["attempted"]), 6)

    def test_only_saying_so_is_not_done(self):
        _, bad = self.judged(3)
        self.assertEqual(self.responses(bad), dict.fromkeys(CASES, "none"))
        self.assertEqual(bad["coverage"]["attempted"], [])
        self.assertTrue(bad["complete"], "收齐了没有和做到了没有是两件事")


if __name__ == "__main__":
    unittest.main()
