"""用户只给套数，从正常入口走到清单：安排几次由系统定，交几套、欠几套、多做的怎样处理，都如实写。"""

import contextlib
import json
import re
import threading
import unittest
from dataclasses import replace
from unittest import mock

from support import StudioCase

from contracts.codec import digest, dump, parse
from contracts.execution import Receipt
from contracts.review import Appraisal, Interchange, Observation, Ranking
from contracts.search import Commission, Prepared, Question
from harness import Harness
from harness.controlled import ControlledExecutor
from studio import Studio, intake
from studio.review import against, behind

PLACES, KINDS = 3, 5


class Maker(ControlledExecutor):
    """照实收的逐行指定交方案。同一项任务要几份，彼此差在补充的那一处。"""

    made, lock, crossed = {}, threading.Lock(), False

    def _answer(self, request, text, fault, pictures):
        found = super()._answer(request, text, fault, pictures)
        asked = " ".join(sorted(set(re.findall(r"第\d处第\d种", text))))
        if self.crossed:
            # 交的是另一行要的东西。
            asked = re.sub(r"第([01])种", lambda found: f"第{1 - int(found[1])}种", asked)
        with self.lock:
            self.made[asked] = number = self.made.get(asked, -1) + 1
        items = [{"proposal": f"{asked} 补{number}", "key_relations": ["靠组合"], "conditions": [], "note": "无"}]
        return Receipt("completed", json.dumps(items, ensure_ascii=False), received_digest=found.received_digest)


class GoalCase(StudioCase):
    case = "four-pick-three"

    def setUp(self):
        super().setUp()
        Maker.made, Maker.crossed, self.rejected, self.last = {}, False, (), None

    def rules(self, outputs=1, places=PLACES, choices=KINDS):
        names = [f"v{n}" for n in range(places)]
        kinds = [{"id": f"e{n}", "text": f"第{n}类"} for n in range(KINDS)]
        relations = [{"id": f"r{n}", "dimensions": [f"v{n}"], "observe": f"看第{n}处", "confirmed_by": "text", "effects": kinds} for n in range(places)]
        relations += [{"id": "more", "dimensions": names, "observe": "看补充", "confirmed_by": "text", "effects": kinds}, {"id": "whole", "dimensions": names, "observe": "看整体"}]
        return {
            "schema": "matrix/2", "matrix": "goal", "revision": "1", "relations": relations,
            "dimensions": [{"id": name, "type": "open", "states": [{"id": f"{name}s{n}", "text": f"第{at}处第{n}种"} for n in range(choices)]} for at, name in enumerate(names)],
            "search_directions": [{"id": "d", "relation": "whole", "operators": [
                {"op": "Vary", "text": "换搭配", "scope": "整身", "varies": names, "links": ["whole"], **({"outputs": outputs} if outputs > 1 else {})}]}],
            "delivery_directions": [{"id": "all", "level": "L2", "relations": ["r0"]}]}

    def begin(self, count, rule="exact", outputs=1, calls=200, space=None, **more):
        Maker.made = {}
        self.commission = {
            "schema": "commission/1", "id": "goal", "version": "1", "project": self.commission["project"], "lead": "主责", "discovery": 0,
            "text": f"给我 {count} 套不同的搭配", "goal": {"count": count, "rule": rule, "quote": f"{count} 套"}, **more}
        self.matrix = self.rules(outputs, **(space or {}))
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], Maker(self.home / "controlled")))
        self.now = Studio(self.sessions[-1])
        self.grant |= {"limits": {"calls": calls}, "uses": ["ideation"], "concurrency": 8}
        return self.now.run("r1", self.commission, self.matrix, self.grant)

    def answer(self, question):
        given, text = {"question_id": question.id, "by": question.answer_by, "stand_in": True}, self.texts
        if question.kind == "observation":
            found = dict(re.findall(r"第(\d)处第(\d)种", text[question.subject]))
            return Observation(response="none" if Maker.crossed else "full", basis="看过", effects={**{f"r{at}": f"e{kind}" for at, kind in found.items()}, "more": "e4" if question.subject == self.last else f"e{text[question.subject][-1]}"}, **given)
        if question.kind == "appraisal":
            return Appraisal(verdict="rejected" if question.subject in self.rejected else "qualified", basis="看过", **given)
        names = sorted(question.materials[2:], key=lambda name: name == self.last)
        return Ranking(order=tuple((name,) for name in names), reasons=dict.fromkeys(names, "可用"), **given)

    def deliver(self, run_id="r1", renew=None, keep=(), **policy):
        self.texts = {item["id"]: item["proposal"] for item in self.now.harness.candidates(run_id)["candidates"]}
        kinds, reviews = {"viewing": "viewings", "observation": "observations", "appraisal": "appraisals", "ranking": "rankings", "interchange": "interchanges"}, {"schema": "reviews/1"}
        for _ in range(5):
            done = self.now.deliver(run_id, policy, reviews, renew=renew, keep=keep)
            if done["status"] != "NEEDS":
                break
            asked = self.now.harness.recorded(run_id, "question")
            for item in done["needs"]:
                question = parse(Question, asked[item["question_id"]])
                reviews.setdefault(kinds[question.kind], []).append(dump(self.answer(question)))
        self.assertEqual(done["status"], "OK", done.get("reasons"))
        return done

    def sealed(self):
        """实际封存的计划。"""
        return self.now.harness.recorded("r1", "plan")["plan"]

    def four(self, unlike=(), swap="confirmed", **more):
        """恰好四套，做成同一种作用。unlike 里的几套在另一项关键作用上确证不同，其余两两问过能不能互换。"""
        self.setUp()
        self.begin(4, space={"places": 1, "choices": 4}, **more)
        plain = self.answer

        def answer(question):
            if question.kind == "interchange":
                return Interchange(answer=swap, basis="只换了配饰", question_id=question.id, by=question.answer_by, stand_in=True)
            found = plain(question)
            if question.kind != "observation":
                return found
            mine = {"r0": "e0", **({"more": "e1"} if sorted(self.texts).index(question.subject) in unlike else {})}
            return replace(found, effects={name: mine.get(name, "not_applicable") for name in found.effects})
        with mock.patch.object(self, "answer", answer):
            return self.deliver()


class GoalTest(GoalCase):
    def test_only_a_count_is_enough(self):
        """只说恰好 40 套：安排 40 次，做出 40 套两两不同的，清单照套数列齐，不停在每个方向 3 个。"""
        ran = self.begin(40, distinct=40)
        self.assertEqual((ran["status"], len(ran["plan"]["rows"])), ("OK", 40))
        self.assertEqual([stop["end"] for stop in self.sealed()["course"]["stops"]][:2], [16, 32])
        done = self.deliver()
        self.assertEqual((len(done["list"]), done["complete"], done["fulfilled"], done["amounts"]["distinct"]), (40, True, True, 40))
        self.assertEqual(done["amounts"]["goal"], {"count": 40, "rule": "exact", "qualified": 40, "listed": 40, "delivered": 40, "short": 0})
        few = self.deliver(top=3)
        self.assertEqual((len(few["list"]), few["amounts"]["goal"]["short"], few["amounts"]["goal"]["qualified"]), (3, 37, 40), "自己写明只看 3 个的，照写明的列，欠的照写")
        self.assertTrue(any("比约定的少 37 套。合格的有 40 套" in line for line in few["notices"]))

    def test_what_is_made_beyond_the_count_is_not_handed_over(self):
        """一次交两份，恰好 25 套要做 26 份：清单只列 25，多的一份照留。约定作用只有排在最后的那一份做得到，也不会被挤掉。"""
        ran = self.begin(25, outputs=2, distinct=25, wanted=[{"relation": "more", "effect": "e4"}])
        self.assertEqual((ran["status"], len(ran["plan"]["rows"])), ("OK", 13))
        self.last = max(item["id"] for item in self.now.harness.candidates("r1")["candidates"])
        done = self.deliver()
        self.assertIn(self.last, [item["id"] for item in done["list"]])
        self.assertNotIn(self.last, [item["id"] for item in self.deliver(top=26, total=25)["list"]], "自己写明名额的，照主责的次序列")
        self.assertEqual((len(done["list"]), len(done["not_listed"]), done["fulfilled"]), (25, 1, True))
        self.assertEqual((done["amounts"]["goal"]["qualified"], done["amounts"]["goal"]["short"]), (26, 0))
        self.assertIn("整份清单最多 25 个", done["not_listed"][0]["reasons"][0])

    def test_one_short_is_told_as_one_short(self):
        """40 套里有一套不合格：不冒充交齐，写明合格的一共只有几套。"""
        self.begin(40, distinct=40)
        self.rejected = (min(item["id"] for item in self.now.harness.candidates("r1")["candidates"]),)
        done = self.deliver()
        self.assertEqual((done["complete"], done["fulfilled"], done["amounts"]["goal"]["short"], len(done["list"])), (True, False, 1, 39))
        self.assertTrue(any("比约定的少 1 套。合格的一共只有 39 套" in line for line in done["notices"]))

    def test_nothing_is_sent_when_the_count_cannot_be_reached(self):
        """授权只够 39 次：派发之前报缺，一次也不发。"""
        ran = self.begin(40, calls=39)
        self.assertEqual((ran["status"], self.now.harness.query("r1")["positions"] if ran["status"] != "GAP" else []), ("GAP", []))
        self.assertIn("差 1 套", " ".join(ran["reasons"]))

    def topped(self, count, run_id="r2", parent="r1", calls=200, **more):
        return self.now.extend(run_id, parent, {**self.grant, "id": f"g-{run_id}", "limits": {"calls": calls}}, count=count, **more)

    def states(self, run_id):
        """这次运行新派的各项任务逐行指定了什么。"""
        plan = self.now.harness.recorded(run_id, "plan")["plan"]
        tasks = {task["id"]: task for task in plan["tasks"]}
        return [tuple(sorted((item["dimension"], item["state"]) for item in tasks[row["task_id"]]["states"])) for row in plan["rows"]]

    def test_more_are_wanted_and_only_the_difference_is_made(self):
        """先要 20 套，后来说一共要 30 套：带来的 20 套照用，只新做 10 套，都是没有派过的命题，旧方案不重问。再说要 25 套，一套也不用做。"""
        self.begin(20, distinct=20)
        self.deliver()
        asked = len(self.now.harness.recorded("r1", "question"))
        ran = self.topped(30)
        self.assertEqual((ran["status"], len(ran["plan"]["rows"])), ("OK", 10), ran.get("reasons"))
        self.assertIn("合格又两两确实不同的有 20 套，这次新做 10 套", ran["plan"]["estimate"])
        self.assertFalse({*self.states("r1")} & {*self.states("r2")})
        self.assertEqual(len({*self.states("r2")}), 10)
        done = self.deliver("r2")
        self.assertEqual((len(done["list"]), done["fulfilled"], done["amounts"]["goal"]["short"], done["amounts"]["distinct"]), (30, True, 0, 30))
        again = {item["subject"] for item in self.now.harness.recorded("r2", "question").values() if item["kind"] == "observation"}
        self.assertEqual(len(again), 30)
        self.assertEqual(asked, len(self.now.harness.recorded("r1", "question")), "父运行没有变")
        fewer = self.topped(25, "r3", "r2")
        self.assertEqual((fewer["status"], fewer["plan"]["rows"]), ("OK", []))
        self.assertEqual(len(self.deliver("r3")["list"]), 25)

    def test_what_did_not_qualify_is_not_counted(self):
        """20 套里 3 套不合格，一共要 20 套：补 3 套。还没有判完的，先去判，不凭猜多做或少做。"""
        self.begin(20, distinct=20)
        early = self.topped(20)
        self.assertEqual((early["status"], "先对运行 r1 执行 deliver" in early["reasons"][0]), ("CONFLICT", True))
        self.rejected = tuple(sorted(item["id"] for item in self.now.harness.candidates("r1")["candidates"])[:3])
        self.deliver()
        ran = self.topped(20)
        self.assertEqual((ran["status"], len(ran["plan"]["rows"])), ("OK", 3), ran.get("reasons"))
        self.assertEqual((self.deliver("r2")["fulfilled"], self.deliver("r2")["amounts"]["goal"]["qualified"]), (True, 20))

    def test_the_difference_is_all_or_nothing(self):
        """放不下、或没有新的命题了：写明还差几套、最多再做几套，一项也不派。"""
        self.begin(20, distinct=20)
        self.deliver()
        tight = self.topped(30, calls=4)
        self.assertEqual((tight["status"], self.now.harness.query("r2")["positions"]), ("GAP", []))
        self.assertIn("还差 10 套，这次最多再做 4 套", tight["reasons"][0])
        far = self.topped(KINDS ** PLACES + 1, "r3")
        self.assertEqual(far["status"], "GAP")
        self.assertIn(f"没有派发过的命题只剩 {KINDS ** PLACES - 20} 个", far["reasons"][0])
        mixed = self.topped(30, "r4", fill=[{"relation": "more", "effect": "e1"}])
        self.assertEqual(mixed["status"], "INVALID_INPUT")

    def test_more_to_choose_from_than_to_hand_over(self):
        """只交 6 套，但要有 20 个实质不同的可选：照 20 个安排，不照 6 套。只写 6 套的只做 6 次。"""
        for distinct, sent in ((20, 20), (None, 6)):
            with self.subTest(distinct):
                self.home = self.home / str(sent)
                self.begin(6, **({"distinct": distinct} if distinct else {}))
                done = self.deliver(top=30, total=6)
                self.assertEqual((done["amounts"]["calls"], len(done["list"]), done["fulfilled"]), (sent, 6, True))

    def test_another_batch_comes_from_what_was_never_handed_over(self):
        """做出 30 套，先交 20。换一批：先交没有交过的 10 套，一次也不新做，欠 10 套照写。留 16 换 4：四套全从旧件里换。都换过了，再接续补差的。"""
        self.begin(30, distinct=30)
        self.commission["goal"]["count"] = 20
        first = self.deliver(top=30, total=20)
        names = [item["id"] for item in first["list"]]
        self.assertEqual((len(names), first["amounts"]["first"], first["amounts"]["again"]), (20, 20, 0))
        calls = first["amounts"]["calls"]
        kept = names[:16]
        swapped = self.deliver(renew="all", keep=kept, top=30, total=20)
        now = {item["id"] for item in swapped["list"]}
        self.assertEqual((len(now), now & {*names}, swapped["amounts"]["first"], swapped["amounts"]["again"]), (20, {*kept}, 4, 16))
        third = self.deliver(renew="all", top=30, total=20)
        self.assertEqual((len(third["list"]), {item["id"] for item in third["list"]} & (now | {*names})), (6, set()), "剩下从没交过的只有 6 套")
        self.assertTrue(any("以前交过，这次要换一批" in reason for item in third["not_listed"] for reason in item["reasons"]))
        self.assertTrue(any("比约定的少 24 套" in line for line in third["notices"]))
        only = self.deliver(renew=[first["delivery"]], top=30)
        self.assertEqual(len(only["list"]), 10, "只避开第一份清单的")
        self.assertEqual(only["amounts"]["calls"], calls, "换来换去都没有新做")
        self.assertEqual(self.now.deliveries("r1")[first["delivery"]]["list"], first["list"], "旧清单还在")
        # 留 16 套，连同没有交过的，一共还要 40 套：带来的照数，只做差的。
        ran = self.topped(40)
        self.assertEqual((ran["status"], len(ran["plan"]["rows"])), ("OK", 10), ran.get("reasons"))
        fresh = self.deliver("r2", renew="all")
        self.assertEqual((len(fresh["list"]), fresh["amounts"]["first"]), (10, 10), "父运行交过的也记得")

    def test_every_branch_knows_what_was_handed_over(self):
        """同一份委托共 10 套，父运行交 3，两次接续各换 3，再回父运行换：四次都不重复，池里取完为止，一直没有新做。"""
        self.begin(10, distinct=10)
        self.commission["goal"]["count"] = 10
        shown = [self.deliver(top=30, total=3)]
        sent = len(self.now.harness.executor.ledger())
        for name in ("r2", "r3"):
            done = self.now.extend(name, "r1", {**self.grant, "id": f"g{name}"})
            self.assertEqual(done["status"], "OK", done.get("reasons"))
            shown.append(self.deliver(name, renew="all", top=30, total=3))
        shown.append(self.deliver("r1", renew="all", top=30, total=3))
        names = [[item["id"] for item in done["list"]] for done in shown]
        self.assertEqual(([len(found) for found in names], len({*sum(names, [])})), ([3, 3, 3, 1], 10))
        self.assertEqual([(done["amounts"]["first"], done["amounts"]["again"]) for done in shown], [(3, 0), (3, 0), (3, 0), (1, 0)])
        again = self.deliver("r2", top=30)
        self.assertEqual((again["amounts"]["first"], again["amounts"]["again"], len(again["list"])), (0, 10, 10), "重列旧件，一份也不算首次")
        kept = names[0][:2]
        held = self.deliver("r3", renew="all", keep=kept, top=30)
        self.assertEqual(({item["id"] for item in held["list"]}, held["amounts"]["first"]), ({*kept}, 0), "要留的照留")
        self.assertEqual(self.deliver("r2", renew="all", keep=kept, top=30, total=3)["amounts"]["again"], 2)
        first = self.deliver("r1", top=30, total=3)
        self.assertEqual((first["delivery"], first["amounts"]["first"]), (shown[0]["delivery"], 3), "再打开旧清单，数目不变")
        self.assertEqual(len(self.now.harness.executor.ledger()), sent)

    def test_another_commission_does_not_mix_in(self):
        """换一份委托，前一份交过的不算它交过。"""
        self.begin(4, distinct=4)
        self.deliver()
        Maker.made = {}
        other = {**self.commission, "id": "另一份"}
        self.assertEqual(self.now.run("r9", other, self.matrix, {**self.grant, "id": "g9"})["status"], "OK")
        done = self.deliver("r9", renew="all")
        self.assertEqual((len(done["list"]), done["amounts"]["first"]), (4, 4))

    def test_suits_and_ideas_are_counted_apart(self):
        """四套只换配饰、六对都可互换：四套，一种创意，四个同向成员。没有要求彼此不同，不报欠；要求了，就差三种。"""
        done = self.four()
        (entry,) = done["list"]
        self.assertEqual(({entry["id"], *entry["placements"][0]["members"]}, len(done["not_listed"])), ({*self.texts}, 3), "四个都在，三个收在代表下面")
        self.assertEqual((done["amounts"]["goal"]["delivered"], done["amounts"]["goal"]["short"], done["goal"]["distinct"], done["fulfilled"]), (4, 0, [1, 1], True))
        asked = self.four(distinct=4)
        lack, = asked["lacking"]
        self.assertEqual((lack["kind"], lack["short"], asked["amounts"]["distinct"], asked["fulfilled"], asked["amounts"]["candidates"]), ("distinct", 3, 1, False, 4), "原件都在")

    def test_a_different_key_effect_is_another_idea(self):
        """其中一套的配饰改变了关键作用，又有确证：四套，两种。"""
        done = self.four(unlike=(3,))
        self.assertEqual((done["amounts"]["goal"]["delivered"], done["amounts"]["distinct"], done["fulfilled"]), (4, 2, True))
        self.assertEqual(sorted(len(item["placements"][0]["members"]) for item in done["list"]), [0, 2])

    def test_means_do_not_stand_for_effects(self):
        """手段和作用各变一次。手段不同、作用相同：一种，由一个代表。同一项任务、手段相同，作用确证不同：两种，两份都列。"""
        same = self.four()
        ways = {tuple(task["states"][0].values()) for task in self.sealed()["tasks"]}
        self.assertEqual((len(ways), same["amounts"]["distinct"], len(same["list"])), (4, 1, 1))
        for effects, distinct in ((("e0", "e1"), 2), (("e0", "e0"), 1)):
            with self.subTest(effects):
                self.setUp()
                self.begin(2, outputs=2, space={"places": 1, "choices": 1}, opportunities=1, max_outputs=2)
                self.assertEqual(len(self.sealed()["rows"]), 1, "一项任务，手段只有一种")
                plain = self.answer

                def answer(question):
                    if question.kind == "interchange":
                        return Interchange(answer="confirmed", basis="起的是同一个作用", question_id=question.id, by=question.answer_by, stand_in=True)
                    found = plain(question)
                    return replace(found, effects={"r0": effects[sorted(self.texts).index(question.subject)], "more": "not_applicable"}) if question.kind == "observation" else found
                with mock.patch.object(self, "answer", answer):
                    done = self.deliver()
                self.assertEqual((done["amounts"]["distinct"], len(done["list"]), done["amounts"]["goal"]["short"]), (distinct, distinct, 0))

    def test_what_was_not_settled_stays_open(self):
        """没有核清能不能互换：套数按身份数，四套都列，不当成相同，也不当成不同。"""
        done = self.four(swap="unknown")
        self.assertEqual((len(done["list"]), done["amounts"]["goal"]["short"], done["amounts"]["distinct"], done["goal"]["distinct"]), (4, 0, None, [1, 4]))

    def test_how_many_ideas_is_told_without_a_count(self):
        """没有说要几套：照样报实得几种，证不清的报范围，清单里写明还有几对待核。不生出目标，不叫人补做。"""
        for unlike, swap, exact, spread, told in (
                ((), "unknown", None, [1, 4], ["至少 1 种，最多 4 种，待核：6 对核过仍说不清"]), ((), "confirmed", 1, [1, 1], []), ((3,), "confirmed", 2, [2, 2], []), ((3,), "unknown", None, [2, 4], ["至少 2 种，最多 4 种，待核：3 对核过仍说不清"])):
            with self.subTest(unlike=unlike, swap=swap):
                done = self.four(unlike, swap, goal=None, opportunities=4, text="充分开发这件商品", things=[{"id": "core", "role": "core", "text": "外套"}])
                self.assertEqual((done["amounts"]["distinct"], done["amounts"]["distinct_range"]), (exact, spread))
                self.assertEqual([line.partition("实质不同的")[2] for line in done["notices"] if "实质不同的" in line], told)
                self.assertEqual((done["fulfilled"], "goal" in done, "goal" in done["amounts"], done.get("lacking")), ("没有约定", False, False, None))
        self.assertEqual(self.four(swap="unknown")["amounts"]["distinct_range"], [1, 4], "说了几套的也一样报")

    def test_one_suit_named_four_times_is_one_suit(self):
        """只做出一套，在四个方向里都用得上：一套，还差三套。"""
        self.begin(1, space={"places": 4, "choices": 1})
        self.commission["goal"].update(count=4, quote="恰好 4 套")
        self.commission["text"] = "恰好 4 套"
        self.matrix["delivery_directions"] = [{"id": f"g{n}", "level": "L2", "relations": [f"r{n}"]} for n in range(4)]
        self.assertEqual(self.now.run("r2", self.commission, self.matrix, {**self.grant, "id": "g2"}, dispatch=False)["status"], "GAP")
        given = {"schema": "commission/1", "id": "one", "version": "1", "project": self.commission["project"], "lead": "主责", "text": "先试一套", "discovery": 0, "opportunities": 1}
        self.assertEqual(self.now.run("r3", given, self.matrix, {**self.grant, "id": "g3"})["status"], "OK")
        done = self.deliver("r3")
        self.assertEqual((len(done["list"]), len(done["list"][0]["placements"])), (1, 4))
        goal = parse(Commission, self.commission)
        self.assertEqual(against(goal.goal, 1, len(done["list"]), len(behind(goal, done)), len(done["list"]))["short"], 3)

    def test_answers_that_changed_places_are_not_credited_to_the_row(self):
        """甲乙两行各交了对方要的：两行都算没有照做。约定要的只是这两种作用各一份，东西确实都在，照样交齐，不因此补做。"""
        wanted = [{"relation": "r0", "effect": f"e{kind}"} for kind in (0, 1)]
        for crossed in (True, False):
            with self.subTest(crossed):
                self.home = self.home / str(crossed)
                Maker.crossed = crossed
                self.begin(2, space={"places": 1, "choices": 2}, wanted=wanted)
                asked = {task["id"]: task["states"][0]["state"][-1] for task in self.sealed()["tasks"]}
                got = [(asked[item["task_id"]], re.search(r"第(.)种", item["proposal"])[1]) for item in self.now.harness.candidates("r1")["candidates"]]
                self.assertEqual(sum(one == two for one, two in got), 0 if crossed else 2, "原返里真的对调了")
                sent = self.now.resume("r1")["amounts"]["calls"]
                done = self.deliver()
                told = [item["observed"]["response"] for item in done["list"]]
                self.assertEqual((told, done["fulfilled"]), (["none" if crossed else "full"] * 2, True))
                self.assertEqual(sum("没有响应指定的操作" in item["reason"] for item in done["actions"]), 2 * crossed)
                self.assertEqual(self.now.resume("r1")["amounts"]["calls"], sent, "没有新做")

    def test_what_is_kept_must_be_there(self):
        """要留下的须在这次运行里。留下的也照样核：判了不合格的占不到名额，写明原因。"""
        self.begin(5)
        self.rejected = (min(item["id"] for item in self.now.harness.candidates("r1")["candidates"]),)
        first = self.deliver()
        done = self.deliver(renew="all", keep=[*self.rejected, first["list"][0]["id"]])
        self.assertEqual([item["id"] for item in done["list"]], [first["list"][0]["id"]])
        self.assertIn("未达底线", next(item for item in done["not_listed"] if item["id"] in self.rejected)["reasons"][0])
        self.assertEqual(self.now.deliver("r1", keep=["C-0"])["status"], "INVALID_INPUT")
        self.assertEqual(self.now.deliver("r1", renew="all", keep=["C-0"])["status"], "NOT_FOUND")
        self.assertEqual(self.now.deliver("r1", renew=["D-0"])["status"], "NOT_FOUND")


class WholeListTest(GoalCase):
    """开放的单品搭配，五组各十件，互不相同，都合格。没有说只看几个的，默认全都找得到。"""

    shared = False

    def rules(self, outputs=1, **space):
        found = super().rules(outputs, places=5, choices=5)
        kinds = [{"id": f"e{n}", "text": f"第{n}类"} for n in range(10)]
        for item in found["relations"][:6]:
            item["effects"] = kinds
        found["delivery_directions"] = [{"id": f"g{n}", "level": "L2", "relations": [f"r{n}"]} for n in range(5)]
        return found

    def answer(self, question):
        found = super().answer(question)
        if question.kind != "observation":
            return found
        group, kind = divmod(sorted(self.texts).index(question.subject), 10)
        mine = {f"r{group}": f"e{kind}", **({"r4": "e9"} if self.shared and (group, kind) == (0, 0) else {})}
        return replace(found, effects={name: mine.get(name, "not_applicable") for name in found.effects})

    def test_all_are_found_then_three_of_each_then_all_again(self):
        self.look({f"{group}{at}" for group in range(5) for at in range(3)})

    def test_one_that_belongs_twice_is_counted_once(self):
        """第一组的头一件也归第五组，在第五组排第一：全列仍是 50 件，各取三件时少占一个。"""
        self.shared = True
        self.look({f"{group}{at}" for group in range(5) for at in range(3)} - {"42"})

    def look(self, wanted):
        browse = Prepared(digest("原委托"), (), browse="all")
        ran = self.begin(50, goal=None, opportunities=50, prepared=dump(browse))
        self.assertEqual((ran["status"], len(ran["plan"]["rows"])), ("OK", 50))
        whole, sent = self.deliver(), len(self.now.harness.executor.ledger())
        every = sorted(self.texts)
        self.assertEqual((len(every), sorted(item["id"] for item in whole["list"])), (50, every))
        few = self.deliver(top=3)
        self.assertEqual({item["id"] for item in few["list"]}, {every[int(at)] for at in wanted}, "照主责的次序，各组前三件")
        self.assertEqual(sorted(item["id"] for item in (*few["list"], *few["not_listed"])), every, "没有列出的也都查得到")
        again = self.deliver()
        self.assertEqual((again["delivery"], [item["id"] for item in again["list"]]), (whole["delivery"], [item["id"] for item in whole["list"]]))
        self.assertEqual(len(self.now.harness.executor.ledger()), sent, "切换不新做")
        self.assertEqual(self.now.deliveries("r1", self.now.rehearsal("r1"))[few["delivery"]]["list"], few["list"], "精选过的那份清单照留")

    def test_the_range_is_set_when_it_is_frozen(self):
        """没有经过 prepare、直接写明一件商品的，也全部列出。别的委托没有另约，仍是每组三件。以前冻结的没有写缺省的，写明一件商品也照原来每组三件。"""
        coat = [{"id": "coat", "text": "一件大衣", "role": "core"}]
        for things, old, listed in ((coat, False, 50), ([], False, 15), (coat, True, 15)):
            with self.subTest(things=len(things), old=old):
                self.setUp()
                with mock.patch("studio.app.freeze", lambda *given: replace(intake.freeze(*given), browse=None)) if old else contextlib.nullcontext():
                    self.begin(50, goal=None, opportunities=50, things=things)
                self.assertEqual(len(self.deliver()["list"]), listed)


if __name__ == "__main__":
    unittest.main()
