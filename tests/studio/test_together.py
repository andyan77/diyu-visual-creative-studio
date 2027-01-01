"""几个判断同时问：每张图写明是哪一版，结果与先后无关，有一笔做不成时其余照样算数。"""

import os
import re
import threading
import time
import unittest
from concurrent.futures import wait
from contextlib import contextmanager
from unittest import mock

from visual import EFFECTS, ORDER, SEEN, Reader, VisualCase

INVERT, RHYTHM, FOLD = ORDER
LABEL = re.compile(r"随附第 (\d+) 张图：候选 (C-\w+) 的(\S+)预览图")


class Slow(Reader):
    """每笔看图判断固定多花一会儿，记下各自的起止。pause 按问题种类给出。"""

    pause, spans, room = 0.3, [], None

    def send(self, request, timeout, accepting):
        started = time.monotonic()
        receipt = super().send(request, timeout, accepting)
        if "字段如下" in request.text:
            time.sleep(self.pause)
            self.spans.append((started, time.monotonic()))
        return receipt


class TogetherCase(VisualCase):
    def prepare(self, faults=None, executor=Reader, broken=(), run_id="r1", **pauses):
        class Model(executor):
            names, seen, spans = {**self.names}, [], []
        Model.broken = list(broken)
        for name, value in pauses.items():
            setattr(Model, name, value)
        self.model, self.now = Model, self.studio(faults, executor=Model, ask=None)
        self.start(self.now, run_id)
        return self.now

    def judged(self):
        """看图判断的各个问题，执行端各收到几次。"""
        ledger, found = self.executor.ledger(), {}
        for place in self.now.harness.query("r1")["positions"]:
            if place["use"] == "review":
                found[place["position"]] = [len(ledger.get(row["request_id"], {}).get("received", ())) for row in place["requests"]]
        return found


class LabelTest(TogetherCase):
    def test_every_picture_says_which_scheme_it_shows(self):
        """排序和互换里有几版的同名视图。委托附不附商品图，每张都写明候选编号和视图，与实发的图逐张对上。"""
        works = {"invert": INVERT, "rhythm": RHYTHM, "fold": FOLD}
        for product in (True, False):
            with self.subTest(product=product):
                self.setUp()
                if not product:
                    self.commission = {key: value for key, value in self.commission.items() if key not in ("images", "shown")}
                self.assertEqual(self.prepare().deliver("r1", judge=True)["status"], "OK")
                kinds = [kind for kind, *_ in self.model.seen]
                self.assertEqual((kinds.count("ranking"), kinds.count("interchange")), (2, 2))
                for kind, text, names in self.model.seen:
                    found = LABEL.findall(text)
                    if kind == "viewing":
                        self.assertEqual(found, [])
                        continue
                    self.assertEqual([int(n) for n, *_ in found], list(range(1 + product, len(names) + 1)), kind)
                    for number, candidate, view in found:
                        work, _, shown = names[int(number) - 1].partition("-")
                        self.assertEqual((self.id_of(works[work]), {"full": "全身", "cuffs": "袖口"}[shown]), (candidate, view.removesuffix("近景")))

    def test_comparing_does_not_repeat_what_was_written_about_one_alone(self):
        """几版一起比较时不带单看时的观察依据和合格依据，那里的图号对不上。方案、作用照给。单独判合格时照旧给依据。"""
        class Wordy(Reader):
            def observation(self, text, fields, names):
                return {**super().observation(text, fields, names), "basis": "第 2 张图的下摆，标记观察"}

            def appraisal(self, text, fields, names):
                return {"verdict": "qualified", "basis": "第 2 张图成立，标记合格", "develop": "无"}
        self.assertEqual(self.prepare(executor=Wordy).deliver("r1", judge=True)["status"], "OK")
        for kind, text, _ in self.model.seen:
            self.assertEqual("标记观察" in text, kind == "appraisal", kind)
            self.assertNotIn("标记合格", text)
            if kind in ("ranking", "interchange"):
                self.assertGreaterEqual(text.count("做法："), 2)
                self.assertEqual(text.count("已认出·layer_boundary："), text.count("做法："))


class TimeTest(TogetherCase):
    def test_a_stage_takes_as_long_as_its_longest(self):
        """13 笔各多花 0.4 秒。并发 3 时分 5 批做完，同时在做的不超过 3 笔。"""
        self.prepare(executor=Slow, pause=0.4)
        self.assertEqual(self.now.deliver("r1", judge=True)["status"], "OK")
        spans = sorted(self.model.spans)
        most = max(sum(begin <= at < end for begin, end in spans) for at, _ in spans)
        busy, until = 0, 0
        for begin, end in spans:
            busy, until = busy + max(0, end - max(begin, until)), max(until, end)
        self.assertEqual((len(spans), most), (13, 3))
        self.assertLess(busy, 13 * 0.4 * 0.7)

    def test_the_list_does_not_depend_on_how_many_run_at_once(self):
        found = []
        for concurrency in (1, 3):
            self.setUp()
            self.grant["concurrency"] = concurrency
            self.prepare(executor=Slow, pause=0.05)
            # 先问的后回来。
            send, turn = self.executor.send, iter(range(99))
            self.executor.send = lambda *given: (time.sleep(0.12 if next(turn) % 3 == 0 else 0), send(*given))[1]
            done = self.now.deliver("r1", judge=True)
            self.assertEqual(done["status"], "OK")
            found.append(({**done, "balance": None}, list(self.now.harness.recorded("r1", "observation"))))
        self.assertEqual(found[0], found[1])


class TroubleTest(TogetherCase):
    def test_one_that_fails_does_not_undo_the_others(self):
        """三笔一起问，一笔没有受理、失败或回答不合要求：另两笔照样存下，再执行一次就做完，做成的不重问。"""
        class Vague(Reader):
            def observation(self, text, fields, names):
                return {name: "说不好" for name in fields} if INVERT in text else super().observation(text, fields, names)
        for name, faults, executor, saved in (("未受理", {"只看这 1 张图": "reject"}, Reader, 2), ("失败", {"只看这 1 张图": "fail"}, Reader, 3), ("回答不合要求", None, Vague, 2)):
            with self.subTest(name):
                self.setUp()
                self.prepare(faults, executor)
                done = self.now.deliver("r1", judge=True)
                self.assertEqual((done["status"], len(self.now.harness.recorded("r1", "observation"))), ("OK" if name == "失败" else "NEEDS", saved))
                if name == "未受理":
                    self.assertEqual([need["kind"] for need in done["needs"]], ["viewing"])
                elif name == "回答不合要求":
                    self.assertEqual([(need["kind"], need["subject"]) for need in done["needs"]], [("observation", self.id_of(INVERT))])
                before = self.judged()
                done = self.now.deliver("r1", judge=True)
                self.assertEqual(done["status"], "NEEDS" if name == "回答不合要求" else "OK")
                self.assertTrue(all(count <= 1 for counts in self.judged().values() for count in counts))
                self.assertEqual({key: found for key, found in self.judged().items() if key in before and before[key] != [0]},
                                 {key: found for key, found in before.items() if found != [0]}, "做成的没有重问，问过两次的也不再问")

    def test_a_refusal_keeps_what_was_already_done(self):
        """次数只够两笔：做完的两笔存下，写明为什么停。补额之后接着做，已经做成的不重问。"""
        self.grant["limits"]["calls"] = 10
        self.prepare()
        done = self.now.deliver("r1", judge=True)
        self.assertEqual((done["status"], len(self.now.harness.recorded("r1", "viewing"))), ("LIMIT", 2), done)
        self.assertIn("calls 需要 1", done["reasons"][0])
        self.assertEqual(self.now.query("r1")["balance"]["calls"], 0)
        self.now.raise_limits("r1", "补次数", {"calls": 20}, "local-user", "判断没做完")
        self.assertEqual(self.now.deliver("r1", judge=True)["status"], "OK")
        self.assertEqual({count for counts in self.judged().values() for count in counts}, {1})

    def occupied(self, taken, **options):
        """同一授权下，另一次运行有 taken 笔结果不明的旧请求占着名额。"""
        self.grant["uses"] = [*self.grant["uses"], "text_task"]
        self.prepare({f"改短 {n}": "blind" for n in range(taken)}, **options)
        harness = self.now.harness
        harness.open_run("other", "standalone", self.grant)
        for n in range(taken):
            stuck = harness.submit({
                "schema": "execution-task/1", "run_id": "other", "project": "demo", "operator": "local-user", "grant_id": self.grant["id"],
                "use": "text_task", "executor": "controlled", "task_id": f"t{n}", "version": "1", "slot": "s1",
                "segments": [{"source": "brief", "text": f"改短 {n}"}], "visible": ["brief"], "must_carry": [f"改短 {n}"],
                "returns": {"items": 1, "fields": ["title"]}})
            self.assertEqual(stuck["request"]["state"], "unknown", stuck)

    def test_the_last_free_slot_is_enough(self):
        """同一授权下，另一次运行有结果不明的旧请求占着名额：用剩下的名额做完，只剩一个也行。"""
        for taken in (1, 2):
            with self.subTest(taken=taken):
                self.setUp()
                self.occupied(taken, executor=Slow, pause=0.3)
                done = self.now.deliver("r1", judge=True)
                self.assertEqual((done["status"], len(done["list"])), ("OK", 3), done.get("reasons"))
                spans = self.model.spans
                self.assertEqual(max(sum(begin <= at < end for begin, end in spans) for at, _ in spans), 3 - taken)
                self.assertEqual({count for counts in self.judged().values() for count in counts}, {1})

    def test_a_slot_freed_before_the_refusal_is_read(self):
        """并发 2，一个名额被占。第二笔因第一笔在途被拒，等别的都做完、取走了，才轮到处理这次被拒：名额已经空出来，接着做完。"""
        self.grant["concurrency"] = 2
        self.occupied(1)
        submit, send, order = self.now.harness.submit, self.executor.send, iter(range(999))
        sending, refused, alone = threading.Event(), threading.Event(), threading.Event()

        def first_in_flight(*given):
            sending.set()
            self.assertTrue(refused.wait(20))
            return send(*given)

        def late(*given, **options):
            if next(order) == 1:
                self.assertTrue(sending.wait(20))
                result = submit(*given, **options)
                self.assertEqual(result["status"], "LIMIT")
                refused.set()
                self.assertTrue(alone.wait(20))
                return result
            return submit(*given, **options)

        def watched(futures, **options):
            if refused.is_set() and len(futures) == 1:
                alone.set()
            return wait(futures, **options)

        self.executor.send, self.now.harness.submit = first_in_flight, late
        with mock.patch("studio.app.wait", watched):
            done = self.now.deliver("r1", judge=True)
        self.assertEqual((done["status"], len(done.get("list", ()))), ("OK", 3), done.get("reasons"))
        self.assertEqual({count for counts in self.judged().values() for count in counts}, {1})

    def test_no_slot_at_all_stops_at_once(self):
        """名额全被占着，没有一笔做完过：写明原因停下，每个问题最多试一次。"""
        self.occupied(3)
        with mock.patch.object(self.now.harness, "submit", wraps=self.now.harness.submit) as tried:
            done = self.now.deliver("r1", judge=True)
        self.assertEqual(done["status"], "LIMIT", done)
        self.assertIn("并发上限 3", done["reasons"][0])
        self.assertLessEqual(tried.call_count, 3)
        self.assertEqual(self.judged(), {})

    def test_killed_with_three_under_way(self):
        """三笔都收下、都还没有结果时进程没了。resume 对账，再请模型判断就做完，没有哪一笔收下两次。"""
        self.prepare()
        self.settle()
        child = os.fork()
        if not child:
            gate, local, locked = threading.Barrier(3), threading.local(), self.executor._locked

            @contextmanager
            def dying(sending=False):
                local.turn = getattr(local, "turn", 0) + 1
                if local.turn % 2 == 0:
                    # 第二次取账本就是要写结果了。
                    gate.wait(10)
                    os._exit(9)
                with locked(sending):
                    yield
            self.executor._locked = dying
            self.now.deliver("r1", judge=True)
            os._exit(0)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), 9)
        states = [item["state"] for item in self.now.query("r1")["positions"] if item["use"] == "review"]
        self.assertEqual(states, ["sent"] * 3)
        self.now = self.studio(executor=self.model, ask=None)
        self.now.resume("r1")
        done = self.now.deliver("r1", judge=True)
        self.assertEqual((done["status"], len(done["list"]), done["complete"]), ("OK", 3, True), done.get("reasons"))
        counts = [tuple(found) for found in self.judged().values()]
        self.assertEqual((counts.count((1, 1)), set(counts)), (3, {(1,), (1, 1)}))


class GoodsTest(TogetherCase):
    """逐件核对商品，几种结论各有去处。商品的问题只写一遍，由程序并进那个视图的问题。"""

    def ask_about(self, work=INVERT, **answer):
        """这一案的图上，写明的几栏按 answer 回答，其余相符。"""
        class Careful(Reader):
            def observation(self, text, fields, names):
                return {**super().observation(text, fields, names), **(answer if work in text else {})}
        return self.prepare(executor=Careful).deliver("r1", judge=True)

    def redrawn(self, work, view, issue=None):
        """重出这一张，返回实际发出的全文。缺省不另写问题，用看图时记下的。"""
        find = lambda: next(item for item in self.now.query("r1")["positions"] if item["position"] == f"{self.id_of(work)}/{view}")["request_id"]
        self.assertEqual(self.now.redo("r1", find(), "user_request", issue)["status"], "OK")
        return self.executor.ledger()[find()]["received"][-1]

    def test_what_is_wrong_with_the_goods_reaches_the_redraw(self):
        """问题栏写的是别的、写无，或重复写了一遍，商品的问题都进待修原因和重出要求。这张图不进排序，其余照常。"""
        issue = "领尖画成水平，应向外上方挑起"
        for result in ("不符", "待核"):
            for other in ("裤线不清楚", "无", issue):
                with self.subTest(result=result, other=other):
                    self.setUp()
                    done = self.ask_about(result_1_full=f"{result}：{issue}", flaw_full=other)
                    self.assertEqual((done["status"], len(done["list"]), done["complete"]), ("OK", 2, False))
                    left, = done["not_listed"]
                    self.assertEqual(left["id"], self.id_of(INVERT))
                    self.assertIn("商品:衬衫与毛衣 " + result, left["observed"]["basis"])
                    self.assertTrue(any(step["kind"] == "repair" for step in done["actions"]), done["actions"])
                    self.assertFalse([text for kind, text, _ in self.model.seen if kind in ("appraisal", "ranking", "interchange") and INVERT in text])
                    for told in ("".join(left["reasons"]), self.redrawn(INVERT, "full")):
                        self.assertIn(f"商品:衬衫与毛衣 {result}：{issue}", told)
                        self.assertEqual("裤线不清楚" in told, other == "裤线不清楚")

    def test_every_wrong_product_in_every_view_is_told(self):
        """两件商品、两个视图，各处的问题各归各的视图，一处也不少。"""
        self.commission["images"] = [*self.commission["images"], {**self.commission["images"][0], "source": "商品:手提包"}]
        self.paths = {**self.paths, "商品:手提包": next(iter(self.paths.values()))}
        done = self.ask_about(RHYTHM, result_1_full="不符：扣子少两粒", result_2_full="待核：提手看不清", result_1_cuffs="不符：袖口颜色偏深", result_2_cuffs="未入画",
                              flaw_cuffs="左手被裁掉")
        self.assertEqual(done["status"], "OK", done)
        full, cuffs = self.redrawn(RHYTHM, "full"), self.redrawn(RHYTHM, "cuffs")
        self.assertIn("商品:衬衫与毛衣 不符：扣子少两粒；商品:手提包 待核：提手看不清", full)
        self.assertIn("商品:衬衫与毛衣 不符：袖口颜色偏深；左手被裁掉", cuffs)
        self.assertFalse("袖口颜色偏深" in full or "扣子少两粒" in cuffs)

    def test_same_or_out_of_the_picture_goes_on(self):
        for result in ("相符", "未入画", "相符。"):
            with self.subTest(result):
                self.setUp()
                done = self.ask_about(result_1_full=result)
                self.assertEqual((done["status"], len(done["list"]), done["complete"]), ("OK", 3, True))
                self.assertIn("商品细节以你本人对照商品原图为准，模型判相符的也可能看漏", done["notices"])

    def test_an_unclear_result_is_asked_again_then_left_to_a_person(self):
        """判了不符或待核却没有写明问题，或没有照给定的几种写：回答不用，再问一次，仍不行就留给人。"""
        for result in ("不符", "待核：", "待核：无", "不符：无", "待核：无。", "差不多", "不符:full", "相符：但扣子少两粒"):
            with self.subTest(result):
                self.setUp()
                done = self.ask_about(result_1_full=result, flaw_full="裤线不清楚")
                self.assertEqual((done["status"], [need["subject"] for need in done["needs"]]), ("NEEDS", [self.id_of(INVERT)]))
                self.assertEqual(sum(kind == "observation" and INVERT in text for kind, text, _ in self.model.seen), 2)
                self.assertEqual(len(self.now.harness.recorded("r1", "observation")), 2)
                self.assertNotIn("商品:衬衫与毛衣 ", self.redrawn(INVERT, "full", "裤线不清楚").split("上一张图有问题：")[1].split("\n")[0])

    def test_the_check_comes_last_and_the_rest_reads_as_before(self):
        """逐件核对排在最后，前面几栏与没有核对时逐字相同。只有带着上一次问题的图，才多一句已改正的写在哪里。"""
        self.ask_about(result_1_full="不符：扣子少两粒")
        asked = lambda: [text.split("每个都要写：\n")[1].split("\n") for kind, text, _ in self.model.seen if kind == "observation" and INVERT in text][-1]
        again, first = "。原来的问题已经改正的写进 basis，不写在这里", asked()
        names = [line.split("：")[0] for line in first if line]
        self.assertEqual(names[-2:], ["goods_1", "result_1_full"])
        self.assertEqual([name for name in names[:-2] if not name.startswith("new_")][-2:], ["flaw_full", "basis"])
        self.assertEqual(names[-8:-2], [f"new_{name}" for name in ("relation", "subject", "effect", "where", "views", "seen")])
        self.assertIn("flaw_full：全身图的问题，没有就写无", first)
        self.redrawn(INVERT, "full")
        self.now.deliver("r1", judge=True)
        self.assertEqual(asked(), [line + again if line.startswith("flaw_full：") else line for line in first])

    def test_only_products_are_checked(self):
        """参考图不核。没有商品图就没有这几栏。"""
        self.commission["images"] = [{**self.commission["images"][0], "role": "reference"}]
        self.assertEqual(self.prepare().deliver("r1", judge=True)["status"], "OK")
        self.assertFalse([text for _, text, _ in self.model.seen if "result_1" in text])


class RankingTest(TogetherCase):
    def test_none_recommended_is_an_answer(self):
        """一个都不推荐写无：照样收下，不再问，那个方向列为没有推荐的。"""
        class Strict(Reader):
            def ranking(self, text, fields, names):
                return {**super().ranking(text, fields, names), "order": "无"}
        done = self.prepare(executor=Strict).deliver("r1", judge=True)
        self.assertEqual((done["status"], done["list"]), ("OK", []))
        self.assertEqual({times for asked in self.judged().values() for times in map(tuple, [asked])}, {(1,)})
        self.assertTrue(self.now.harness.recorded("r1", "ranking"))
        self.assertTrue([text for kind, text, _ in self.model.seen if kind == "ranking" and "一个都不推荐就写无" in text])


class NoteTest(TogetherCase):
    def test_the_note_stays_in_the_original_return(self):
        """说明一栏只留在原返里：出图和判断一处也没有。画面的真实约束逐字送到。"""
        mark, limit = "未生成实际图片，选稿图由后面的步骤出", "左右袖口须同时可见，不得裁掉左手"
        for key, items in self.replies.items():
            self.replies[key] = [{**item, "note": mark, "conditions": [limit]} for item in items]
        done = self.prepare().deliver("r1", judge=True)
        self.assertEqual(done["status"], "OK")
        ideas = {row["request_id"] for place in self.now.harness.query("r1")["positions"] if place["use"] == "ideation" for row in place["requests"]}
        later = [text for key, text in self.texts() if key not in ideas]
        self.assertEqual((len(later), [text for text in later if mark in text]), (18, []))
        self.assertEqual(sum(f"成立条件：{limit}" in text for text in later), 15, "五张图和十笔判断都带着，独立观察看不到方案")
        for item in done["list"]:
            self.assertNotIn("note", item)
            self.assertIn(mark, self.now.query("r1", item["request_id"])["request"]["raw"])


__all__ = ["EFFECTS", "SEEN"]

if __name__ == "__main__":
    unittest.main()
