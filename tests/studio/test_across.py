"""同一份委托分几次补：新做几份、清单里实际是哪几份、还欠几份、算不算交齐、照提示做走不走得通，五样一起核。

预期照实施方案“一次欠额只承接一次”和“套数与创意数分开核”手算。合格的可以抵新做，没有交到的不抵实交。
"""

import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest import mock

from test_goal import GoalCase, Maker

from contracts.codec import parse
from contracts.review import Interchange
from contracts.search import Ask, Goal, together
from harness import Harness
from studio import Studio
from studio.carry import agreed


class AcrossCase(GoalCase):
    def start(self, count=10, **more):
        self.begin(count, text=f"恰好 {count} 套", **more)
        self.first = self.deliver()
        self.ids, self.sent = self.pool("r1"), self.got()
        self.assertEqual(len(self.ids), count)

    def got(self):
        return sum(bool(json.loads(path.read_text())["received"]) for path in (self.home / "controlled").glob("*.json"))

    def pool(self, run_id):
        return [item["id"] for item in self.now.harness.candidates(run_id)["candidates"]]

    def more(self, run_id, count, made, parent="r1", keep=None, status="OK", now=None, **options):
        """接续到一共 count 套，实际新收应是 made 份。"""
        done = (now or self.now).extend(run_id, parent, {**self.grant, "id": f"g-{run_id}"}, count=count, **({"candidates": keep} if keep else {}), **options)
        fresh, self.sent = self.got() - self.sent, self.got()
        self.assertEqual((done["status"], fresh), (status, made), done.get("reasons") or done.get("refused"))
        return done

    def settled(self, run_id, listed, short, fulfilled, elsewhere=(), **policy):
        """清单里恰好是 listed 这几份，还欠 short 套。elsewhere 是别处的：（运行，交过的，合格还没有交的）。"""
        done = self.deliver(run_id, **policy)
        goal = done["amounts"]["goal"]
        self.assertEqual({item["id"] for item in done["list"]}, {*listed})
        self.assertEqual((goal["short"], done["fulfilled"]), (short, fulfilled), done.get("lacking"))
        self.assertEqual([(item["run"], {*item["delivered"]}, {*item["waiting"]}) for item in goal.get("elsewhere", [])], [(run, {*gave}, {*wait}) for run, gave, wait in elsewhere])
        return done

    def fresh(self, run_id, *before):
        return {*self.pool(run_id)} - {*sum((self.pool(name) for name in before), [])}


class OwedOnceTest(AcrossCase):
    def test_raising_again_makes_only_what_is_still_short(self):
        """10 提到 16，再提到 16、20。"""
        self.start()
        self.more("r2", 16, 6)
        self.settled("r2", self.pool("r2"), 0, True)
        self.assertIn("r2", self.more("r3", 16, 0, status="CONFLICT")["reasons"][0])
        self.more("r4", 20, 4)
        new = self.fresh("r2", "r1")
        self.assertEqual(len(new), 6)
        self.settled("r4", self.pool("r4"), 0, True, [("r2", new, ())])

    def test_keeping_some_then_raising_from_the_first(self):
        """保留 6 补 4，再从原运行提高到 16：新做 2，另 4 套写明在哪里，拿得到。"""
        self.start()
        self.more("r2", 10, 4, keep=self.ids[:6])
        self.settled("r2", self.pool("r2"), 0, True)
        new = self.fresh("r2", "r1")
        self.more("r3", 16, 2)
        done = self.settled("r3", self.pool("r3"), 0, True, [("r2", new, ())])
        self.assertTrue(any("运行 r2" in line and "合起来够了" in line for line in done["notices"]))
        there = {item["id"]: item for item in self.deliver("r2")["list"]}
        self.assertTrue(all(there[name]["proposal"] for name in new), "照写明的运行去取，拿得到原件")

    def test_the_first_run_sees_what_was_filled_later(self):
        """原运行欠 2 套，接续补齐并交了。再打开原运行：不再叫人去补，写明那 2 套在哪里。"""
        self.begin(10, text="恰好 10 套")
        self.rejected = tuple(sorted(self.pool("r1"))[:2])
        self.sent, good = self.got(), {*self.pool("r1")} - {*self.rejected}
        done = self.settled("r1", good, 2, False)
        self.assertIn("extend --count 10", next(item["next"] for item in done["lacking"] if item["kind"] == "goal"))
        self.more("r2", 10, 2)
        done = self.settled("r1", good, 2, False)
        self.assertIn("运行 r2", next(item["next"] for item in done["lacking"] if item["kind"] == "goal"))
        self.deliver("r2")
        self.settled("r1", good, 0, True, [("r2", self.fresh("r2", "r1"), ())])

    def test_other_members_kept_still_counts_the_overlap(self):
        self.start()
        self.more("r2", 10, 4, keep=self.ids[:6])
        self.deliver("r2")
        new = self.fresh("r2", "r1")
        self.more("r3", 10, 1, keep=self.ids[5:])
        self.settled("r3", self.pool("r3"), 0, True, [("r2", new, ())])
        self.assertFalse({*self.pool("r3")} & {*self.ids[:5]}, "没有带的不会自己回来")
        self.more("r4", 10, 0, keep=self.ids[3:9], status="CONFLICT")

    def test_what_was_rejected_elsewhere_is_owed_again(self):
        self.start()
        self.more("r2", 16, 6)
        new = sorted(self.fresh("r2", "r1"))
        self.rejected = tuple(new[:2])
        self.deliver("r2")
        self.rejected = ()
        self.more("r3", 16, 2)
        self.settled("r3", self.pool("r3"), 0, True, [("r2", new[2:], ())])

    def test_planned_elsewhere_holds_until_it_lets_go(self):
        self.start()
        self.more("r2", 16, 0, dispatch=False)
        self.more("r3", 18, 2)
        self.settled("r3", self.pool("r3"), 6, False)
        self.now.revoke("r2", "local-user", "不补了")
        self.more("r4", 18, 6)
        self.settled("r4", self.pool("r4"), 0, True, [("r3", self.fresh("r3", "r1"), ())])

    def test_going_on_from_the_later_run_and_starting_over_are_free(self):
        self.start()
        self.more("r2", 10, 4, keep=self.ids[:6])
        self.deliver("r2")
        self.more("r3", 16, 6, parent="r2")
        self.settled("r3", self.pool("r3"), 0, True)
        self.assertEqual(self.now.run("n1", self.commission, self.matrix, {**self.grant, "id": "gn"})["status"], "OK")
        self.assertEqual(self.got() - self.sent, 10, "从头另做是另一次探索，照做")

    def test_two_sessions_raise_at_once(self):
        """同时提高：合计只做到较大的那个数，败的一方照提示重来，不多做。"""
        for counts, made in (((16, 16), 6), ((16, 20), 10)):
            with self.subTest(counts):
                self.setUp()
                self.start()
                gate = threading.Barrier(2)

                def go(at):
                    self.sessions.append(Harness(self.home, "local-user", self.grant["project"], Maker(self.home / "controlled")))
                    now = Studio(self.sessions[-1])
                    gate.wait()
                    return now.extend(f"r{at + 2}", "r1", {**self.grant, "id": f"g{at + 2}"}, count=counts[at])
                with ThreadPoolExecutor(2) as pool:
                    done = list(pool.map(go, (0, 1)))
                self.assertIn("OK", [item["status"] for item in done])
                for name in ("r2", "r3"):
                    if self.now.harness.recorded(name, "plan"):
                        self.deliver(name)
                last = self.now.extend("r9", "r1", {**self.grant, "id": "g9"}, count=max(counts))
                self.assertIn(last["status"], ("OK", "CONFLICT"))
                self.assertEqual(self.got() - self.sent, made)


class DeliveredTest(AcrossCase):
    """合格、列出、交到，是三件事。"""

    def test_made_but_not_handed_over_is_still_owed(self):
        """4 提到 8，只交出 1 套；再从原运行提到 9：新做 1 套就够，但只交到的才算交了。照提示补交之后才算齐，不再新做。"""
        self.start(4)
        self.more("r2", 8, 4)
        new = self.fresh("r2", "r1")
        shown = {item["id"] for item in self.deliver("r2", top=1, total=1)["list"]}
        self.more("r3", 9, 1)
        done = self.settled("r3", self.pool("r3"), 4 - len(shown & new), False, [("r2", shown & new, new - shown)])
        self.assertFalse(any("合起来够了" in line for line in done["notices"]))
        lack = next(item for item in done["lacking"] if item["kind"] == "goal")
        self.assertIn("deliver", lack["next"])
        self.assertIn("r2", lack["next"])
        self.assertNotIn("extend", lack["next"], "已经做好的先补交，不再新做")
        self.settled("r2", self.pool("r2"), 0, True, [("r3", self.fresh("r3", "r1"), ())])
        self.settled("r3", self.pool("r3"), 0, True, [("r2", new, ())])
        self.assertEqual(self.got(), self.sent, "补交没有新做")

    def test_showing_a_few_is_not_handing_over_all(self):
        """一次运行里也一样：4 套都合格、只列了 1 套，还欠 3 套，不算交齐，照提示列全就齐。交过之后再只看 1 套，不重新变成欠交。"""
        self.begin(4, text="恰好 4 套")
        self.sent, names = self.got(), self.pool("r1")
        few = self.deliver(top=1, total=1)
        lack, = few["lacking"]
        self.assertEqual((few["amounts"]["goal"]["short"], few["fulfilled"], lack["kind"], lack["short"]), (3, False, "goal", 3))
        self.assertIn("执行 deliver", lack["next"])
        self.assertNotIn("extend", lack["next"])
        self.assertEqual(self.now.resume("r1")["fulfilled"], False)
        self.settled("r1", names, 0, True)
        again = self.deliver(top=1, total=1)
        self.assertEqual((self.now.resume("r1")["fulfilled"], again["fulfilled"], self.got()), (True, True, self.sent))
        self.assertFalse([told for told in again["notices"] if "欠" in told], "已经交齐，不能又说还欠")
        self.assertTrue([told for told in again["notices"] if "这份清单列了 1 套，比约定的少 3 套" in told])

    def test_never_listed_there_is_not_handed_over(self):
        self.start(4)
        self.more("r2", 8, 4)
        new = self.fresh("r2", "r1")
        self.assertEqual(self.more("r3", 9, 1, status="OK")["status"], "OK")
        done = self.deliver("r3")
        self.assertEqual((done["amounts"]["goal"]["short"], done["fulfilled"]), (4, False), "那边还没有判，不当成已经有")
        self.assertIn("运行 r2 还有 4 份没有结果", " ".join(done["notices"]))
        self.deliver("r2")
        self.settled("r3", self.pool("r3"), 0, True, [("r2", new, ())])


class StillTrueTest(AcrossCase):
    """清单存下的那一刻，别处的依据还作不作数。会话 B 都在会话 A 算完之后、存下之前动手。"""

    def setUp(self):
        super().setUp()
        self.start(4)
        self.more("r2", 5, 1)
        self.deliver("r2")
        self.there, = self.fresh("r2", "r1")
        self.more("r3", 6, 1)
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], Maker(self.home / "controlled")))
        self.beside = Studio(self.sessions[-1])

    def judge(self, verdict):
        """会话 B 更正 r2 新增那一套合不合格。"""
        harness = self.beside.harness
        key, = (key for key, item in harness.recorded("r2", "question").items() if item["kind"] == "appraisal" and item["subject"] == self.there)
        done = self.beside.deliver("r2", {}, {"schema": "reviews/1", "appraisals": [{**harness.recorded("r2", "appraisal")[key], "verdict": verdict, "basis": "主责复核"}]})
        self.assertEqual(done["status"], "OK", done)

    def between(self, *acts, give=None):
        """A 每次要存 r3 的清单，B 先做下一件事。"""
        put, left = self.now.harness.record, list(acts)

        def record(run_id, kind, *rest, **more):
            if run_id == "r3" and "delivery" in kind and left:
                left.pop(0)()
            return put(run_id, kind, *rest, **more)
        with mock.patch.object(self.now.harness, "record", record):
            return (give or self.deliver)("r3")

    def told(self, done):
        goal = done["amounts"]["goal"]
        return goal["short"], done["fulfilled"], [item["run"] for item in goal.get("elsewhere", [])]

    def lists(self):
        return {key: item["goal"]["short"] for key, item in self.now.deliveries("r3", False).items()}

    def test_rejected_in_between_is_not_counted(self):
        """头一份清单：不按过时的存，也不留下过时的那份。没有别的变化，再交一次还是同一份。"""
        done = self.between(lambda: self.judge("rejected"))
        self.assertEqual((self.told(done), self.lists()), ((1, False, []), {done["delivery"]: 1}))
        again = self.deliver("r3")
        self.assertEqual((again["delivery"], self.told(again)), (done["delivery"], (1, False, [])))

    def test_a_list_saved_before_is_not_taken_for_now(self):
        """以前存过内容相同的清单，这中间改判了：不把旧结论当成现在的，旧清单照留。"""
        old = self.deliver("r3")
        self.assertEqual(self.told(old), (0, True, ["r2"]))
        done = self.between(lambda: self.judge("rejected"))
        self.assertEqual((self.told(done), self.lists()), ((1, False, []), {old["delivery"]: 0, done["delivery"]: 1}))

    def test_qualified_in_between_is_counted(self):
        self.judge("rejected")
        done = self.between(lambda: self.judge("qualified"))
        self.assertEqual((self.told(done), self.lists()), ((0, True, ["r2"]), {done["delivery"]: 0}))

    def test_what_changes_nothing_here_is_saved_at_once(self):
        """别处动过，这份账没有变：照常存下，不重来。"""
        self.deliver("r3")
        with mock.patch.object(self.now, "_deliver", wraps=self.now._deliver) as made:
            done = self.between(lambda: self.beside.deliver("r2", {"top": 1}), give=lambda run_id: self.deliver(run_id, top=2))
        self.assertEqual((self.told(done)[1:], made.call_count), ((True, ["r2"]), 1))

    def test_what_never_settles_is_refused(self):
        """一直在变：不存，也不报交齐，请再执行一次。"""
        self.deliver("r3")
        before = self.lists()
        done = self.between(*(lambda verdict=verdict: self.judge(verdict) for verdict in ("rejected", "qualified") * 5), give=self.now.deliver)
        self.assertEqual((done["status"], "再执行一次" in done["reasons"][0], self.lists()), ("CONFLICT", True, before))


class VersionTest(AcrossCase):
    """专业资料换了版，做好的还算不算，看要求变没变，不看版本号。"""

    def changed(self, change):
        self.matrix = json.loads(json.dumps(self.matrix))
        self.matrix["revision"] = "2"
        change(self.matrix)
        return self.matrix

    def filled(self):
        self.start(4)
        self.more("r2", 5, 1)
        self.deliver("r2")
        return self.fresh("r2", "r1")

    def test_only_the_number_changed(self):
        self.filled()
        self.assertIn("r2", self.more("r3", 5, 0, status="CONFLICT", matrix=self.changed(lambda matrix: None))["reasons"][0])
        self.more("r4", 6, 1, matrix=self.matrix)
        self.settled("r4", self.pool("r4"), 0, True, [("r2", self.fresh("r2", "r1"), ())])

    def test_something_unrelated_changed(self):
        """只多一个这几项任务都用不到的状态。"""
        self.filled()
        def extra(matrix):
            matrix["dimensions"].append({"id": "other", "type": "open", "states": [{"id": "o1", "text": "无关的一种"}]})
        self.more("r3", 5, 0, status="CONFLICT", matrix=self.changed(extra))

    def test_what_it_asked_for_changed(self):
        """要看的关系改了说法：那一套不能照旧算有，也不能当没有，写明待核，不自己再做一份。"""
        self.start(4)
        self.more("r2", 5, 1)
        self.deliver("r2")
        # 改第二次做的那一项用到的一个状态。原来四套里没有用到它的照样带得来，用到的这次不带。
        tasks = {task["id"]: {(item["dimension"], item["state"]) for item in task["states"]} for task in self.now.harness.recorded("r2", "plan")["plan"]["tasks"]}
        mine = tasks[self.now.harness.recorded("r2", "plan")["plan"]["rows"][0]["task_id"]]
        first = {task["id"]: {(item["dimension"], item["state"]) for item in task["states"]} for task in self.sealed()["tasks"]}
        rows = {item["id"]: first[item["task_id"]] for item in self.now.harness.candidates("r1")["candidates"]}
        at, state = max(sorted(mine), key=lambda one: sum(one not in used for used in rows.values()))
        keep = [name for name, used in rows.items() if (at, state) not in used]
        self.assertTrue(keep)

        def reword(matrix):
            for item in matrix["dimensions"]:
                for each in item["states"]:
                    if (item["id"], each["id"]) == (at, state):
                        each["text"] += "，改成另一种要求"
        told = self.more("r3", len(keep) + 1, 0, keep=keep, status="CONFLICT", matrix=self.changed(reword))["reasons"][0]
        self.assertIn("待核", told)
        self.assertIn("r2", told)
        self.assertEqual(self.now.run("n1", self.commission, self.matrix, {**self.grant, "id": "gn"})["status"], "OK", "明说从头另做的，照新授权做")


class IdeasTest(AcrossCase):
    """套数和几种不同，各算各的。"""

    def test_asking_for_fewer_suits_keeps_the_ideas_owed(self):
        """要 2 套、4 种可选，4 份里 2 份不合格。接续仍写 2 套：4 种的要求还在，补 2 种。"""
        self.begin(2, text="恰好 2 套，另要 4 种实质不同的可选", distinct=4)
        self.sent = self.got()
        self.rejected = tuple(sorted(self.pool("r1"))[:2])
        done = self.deliver(total=2)
        self.assertEqual((done["amounts"]["goal"]["short"], done["fulfilled"], [item["kind"] for item in done["lacking"]]), (0, False, ["distinct"]))
        self.more("r2", 2, 2)
        done = self.deliver("r2")
        self.assertEqual((done["amounts"]["goal"]["short"], done["amounts"]["distinct"], done["fulfilled"]), (0, 4, True))

    def test_ideas_given_in_two_runs_add_up(self):
        """要十套、十种。一次带 6 补 4，另一次带 5 补 1，两份清单合起来正好十种：交过的合起来算。另一处还没有交时，先补交，不叫人去补一份又被拒。"""
        self.start(10, distinct=10)
        self.more("r2", 10, 4, keep=self.ids[:6])
        new = self.fresh("r2", "r1")
        shown = {item["id"] for item in self.deliver("r2", top=1, total=1)["list"]}
        self.more("r3", 10, 1, keep=self.ids[5:])
        done = self.settled("r3", self.pool("r3"), 4 - len(shown & new), False, [("r2", shown & new, new - shown)])
        for lack in done["lacking"]:
            self.assertEqual((lack["short"], "r2" in lack["next"], "extend" in lack["next"]), (4 - len(shown & new), True, False), lack)
        self.assertEqual({item["kind"] for item in done["lacking"]}, {"goal", "distinct"})
        self.deliver("r2")
        self.settled("r3", self.pool("r3"), 0, True, [("r2", new, ())])

    def test_two_alike_in_two_runs_are_not_two_ideas(self):
        """两次运行各补出的一份，看出的作用完全相同，没有一处能核它们能不能互换：不算两种，也不说已经互换，照提示再补一种就齐了。"""
        self.start(10, distinct=10)
        self.more("r2", 10, 4, keep=self.ids[:6])
        self.deliver("r2")
        twin = min(self.fresh("r2", "r1"))
        saw = {item["id"]: {key: found["effect"] for key, found in item["observed"]["effects"].items()} for item in self.deliver("r2")["list"]}[twin]
        self.more("r3", 10, 1, keep=self.ids[5:])
        new, plain = self.fresh("r3", "r1"), self.answer

        def answer(question):
            found = plain(question)
            return replace(found, effects=saw) if question.kind == "observation" and question.subject in new else found
        with mock.patch.object(self, "answer", answer):
            done = self.deliver("r3")
            lack, = done["lacking"]
            self.assertEqual((lack["kind"], lack["short"], done["amounts"]["goal"]["short"]), ("distinct", 1, 0))
            self.assertIn("没有核过能不能互换", lack["why"])
            self.assertIn("extend --count 10", lack["next"])
            self.more("r4", 10, 1, parent="r3")
            self.assertTrue(self.deliver("r4")["fulfilled"])

    def ideas(self, text, asks=(), rule="exact", **more):
        """四套都可以互换，实得一种。text 是说套数的那一句。"""
        return self.four(goal={"count": 4, "rule": rule, "quote": text}, text=f"{text}。{'。'.join(item['quote'] for item in asks if item['quote'] != text)}", asks=list(asks), **more)

    def test_only_what_says_so_asks_for_different_ones(self):
        """约定几种、履约、缺什么，看说的是哪一件事，不看有没有“不同”两个字。实得几种始终报。"""
        minor = {"id": "a1", "quote": "只换格局不算不同", "text": "只换格局不算", "force": "differ", "minor": ["more"]}
        pair = {"id": "a1", "quote": "其中一对两样都要不同", "text": "有一对两样都变", "force": "differ", "between": ["r0", "more"]}
        about, exact = ({"id": "a1", "quote": text, "text": "四套彼此不同", "force": "differ"} for text in ("给我四套明显不同的", "恰好四套明显不同的"))
        for text, asks, rule, more, fulfilled, lacking in (
                ("恰好四套", (), "exact", {}, True, []), ("恰好四套", (minor,), "exact", {}, True, []),
                ("恰好四套明显不同的", (exact,), "exact", {"distinct": 4}, False, [("distinct", 3)]),
                ("给我四套明显不同的", (about,), "about", {}, False, [("distinct", None)])):
            with self.subTest(text, asks=len(asks)):
                done = self.ideas(text, asks, rule, **more)
                self.assertEqual((done["amounts"]["goal"]["short"], done["amounts"]["distinct"], done["fulfilled"]), (0, 1, fulfilled))
                self.assertEqual([(item["kind"], item.get("short")) for item in done.get("lacking", [])], lacking)
        self.assertIn("1", done["lacking"][0]["why"])
        whole = "恰好四套，只换格局不算不同，其中一对两样都要不同"
        for ask in (minor, pair):
            self.assertFalse(together(Goal(4, "exact", whole), [parse(Ask, ask)]), "夹在同一句里也不是四套都要不同")

    def test_changing_the_suits_leaves_the_ideas(self):
        """恰好四套、彼此不同，改成一共三套：仍要四种，欠三种，不跟着套数缩成欠两种。"""
        text = "恰好四套明显不同的"
        self.ideas(text, ({"id": "a1", "quote": text, "text": "四套彼此不同", "force": "differ"},), distinct=4)
        self.sent = self.got()
        told = self.now.extend("r2", "r1", {**self.grant, "id": "g2"}, count=3)
        self.assertNotEqual(told["status"], "OK", "没有别的做法可补，如实报缺，不拿套数够了当交齐")
        self.assertIn("还差 3 套", " ".join(told["reasons"]))

    def test_more_suits_do_not_ask_for_more_ideas(self):
        """四套四种，提到一共六套：仍要四种。补来的两套可以互换，六套五种就是交齐，再接续不新做。同一句说和分开说，结果一样。"""
        for text, more in (("恰好四套彼此不同", {"asks": [{"id": "a1", "quote": "恰好四套彼此不同", "text": "四套彼此不同", "force": "differ"}]}), ("恰好四套", {"asks": []})):
            with self.subTest(text):
                self.setUp()
                self.begin(4, goal={"count": 4, "rule": "exact", "quote": text}, text=f"{text}，要四种创意", distinct=4, **more)
                self.assertTrue(self.deliver()["fulfilled"])
                self.sent, old, plain = self.got(), self.pool("r1"), self.answer

                def answer(question):
                    if question.kind == "interchange":
                        return Interchange(answer="confirmed", basis="可以互换", question_id=question.id, by=question.answer_by, stand_in=True)
                    found = plain(question)
                    return replace(found, effects=dict.fromkeys(found.effects, "e0")) if question.kind == "observation" and question.subject not in old else found
                with mock.patch.object(self, "answer", answer):
                    self.more("r2", 6, 2)
                    done = self.deliver("r2")
                    self.assertEqual((done["amounts"]["goal"]["short"], done["amounts"]["distinct"], done["fulfilled"]), (0, 5, True), done.get("lacking"))
                    self.more("r3", 6, 0, parent="r2")
                    self.assertTrue(self.deliver("r3")["fulfilled"])

    def test_about_so_many_keeps_its_own_number(self):
        """大概四套、彼此不同，提到更多套：要几种仍是大概四种，不跟着变多。"""
        text = "给我四套明显不同的"
        self.begin(4, goal={"count": 4, "rule": "about", "quote": text}, text=text, asks=[{"id": "a1", "quote": text, "text": "四套彼此不同", "force": "differ"}])
        self.deliver()
        self.assertEqual(self.now.extend("r2", "r1", {**self.grant, "id": "g2"}, count=len(self.pool("r1")) + 2)["status"], "OK")
        ideas = agreed(self.now.inputs("r2")).ideas
        self.assertEqual((ideas.count, ideas.rule, ideas.loose), (4, "about", True))

    def test_more_ideas_than_suits_are_still_owed(self):
        """明写的创意数比套数多：套数再怎么改，种数照样欠、照样补。"""
        self.begin(4, text="恰好 4 套，另要 6 种实质不同的可选", distinct=6)
        self.sent = self.got()
        self.rejected = tuple(sorted(self.pool("r1"))[:2])
        lack, = self.deliver()["lacking"]
        self.assertEqual((lack["kind"], lack["count"], lack["short"]), ("distinct", 6, 2))
        self.more("r2", 5, 2)
        self.assertTrue(self.deliver("r2")["fulfilled"])


class RenewTest(AcrossCase):
    """换一批照存下那一刻的历史挑，点名留下的一定留下。"""

    def test_two_sessions_renew_at_once(self):
        """十套先交三套，两处同时换三套：六套不重样，各报首次三套，再换只剩一套。"""
        self.begin(10, distinct=10)
        shown = [self.deliver(top=30, total=3)]
        for name in ("r2", "r3"):
            self.assertEqual(self.now.extend(name, "r1", {**self.grant, "id": f"g{name}"})["status"], "OK")
        gate = threading.Barrier(2)

        def go(name):
            self.sessions.append(Harness(self.home, "local-user", self.grant["project"], Maker(self.home / "controlled")))
            now, read, first = Studio(self.sessions[-1]), Studio._handed, [True]

            def handed(*given):
                found = read(now, *given)
                if first:
                    first.clear()
                    gate.wait(20)
                return found
            now._handed = handed
            one = copy.copy(self)
            one.now = now
            return one.deliver(name, renew="all", top=30, total=3)
        with ThreadPoolExecutor(2) as pool:
            shown += pool.map(go, ("r2", "r3"))
        shown.append(self.deliver("r1", renew="all", top=30))
        names = [[item["id"] for item in done["list"]] for done in shown]
        self.assertEqual(([len(found) for found in names], len({*sum(names, [])})), ([3, 3, 3, 1], 10))
        self.assertEqual([(done["amounts"]["first"], done["amounts"]["again"]) for done in shown], [(3, 0), (3, 0), (3, 0), (1, 0)])

    def test_a_list_saved_while_the_history_is_read(self):
        """正在翻以前交过的清单，别处刚好存下一份新的：不报错，照新的历史重挑，两边不重样。"""
        self.begin(10, distinct=10)
        shown = [self.deliver(top=30, total=3)]
        for name in ("r2", "r3"):
            self.assertEqual(self.now.extend(name, "r1", {**self.grant, "id": f"g{name}"})["status"], "OK")
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], Maker(self.home / "controlled")))
        now, other = Studio(self.sessions[-1]), copy.copy(self)
        read = now.deliveries

        def deliveries(run, *given):
            found = read(run, *given)
            if run == "r3" and len(shown) == 1:
                shown.append(None)
                shown[1] = other.deliver("r3", renew="all", top=30, total=3)
            return found
        now.deliveries = deliveries
        one = copy.copy(self)
        one.now = now
        shown.append(one.deliver("r2", renew="all", top=30, total=3))
        names = [[item["id"] for item in done["list"]] for done in shown]
        self.assertEqual(([len(found) for found in names], len({*sum(names, [])})), ([3, 3, 3], 9))

    def test_the_version_named_stays_whoever_stands_for_it(self):
        """四套可以互换，都算交过。换一批时留下代表，或留下它下面的一套、两套，留下的就是那几套。"""
        for pick in (lambda one, rest: [one], lambda one, rest: rest[:1], lambda one, rest: rest[:2]):
            first = self.four()
            entry, = first["list"]
            keep = pick(entry["id"], entry["placements"][0]["members"])
            with mock.patch.object(self, "answer", side_effect=AssertionError("判过的不再问")):
                done = self.deliver(renew="all", keep=keep)
            self.assertEqual({item["id"] for item in done["list"]}, {*keep})
            self.assertEqual((done["amounts"]["first"], done["amounts"]["again"], done["amounts"]["goal"]["short"]), (0, len(keep), 4 - len(keep)))
