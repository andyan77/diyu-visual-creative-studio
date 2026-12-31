"""委托接收（M1）：原话里说的都有去向，说不清的照列，不替用户补，也不串到别的委托。

各份样例的预期照委托原文手写，放在 tests/cases/intake，由不引用本程序的 check.py 核。模型的列举是预设的，只证程序怎样处理读到的内容，不证模型读得懂原话。
"""

import copy
import json
import runpy
import unittest
from unittest import mock

from support import CASES, StudioCase

from contracts.codec import digest, parse
from contracts.execution import Receipt
from contracts.search import Commission, Matrix, SearchSpec
from harness import Harness
from harness.controlled import ControlledExecutor
from studio import Studio, adapt
from studio.accept import unplaced
from studio.express import given
from studio.intake import freeze

HERE, HAND = CASES / "intake", CASES / "exchange"
check = runpy.run_path(str(HERE / "check.py"))["check"]
KNOWN = json.loads((HERE / "known.json").read_text(encoding="utf-8"))


def held(name, run, grant, former=None):
    """核对要的原件：委托、授权、资料，和上一版。"""
    return {"commission": load(HERE, name), "grant": grant, "material": {"name": "摆设手册", "version": "1", "text": (HAND / "material.md").read_text(encoding="utf-8")}, "run": run,
            "former": former and {"commission": load(HERE, former[0]), "want": load(HERE, f"{former[0]}.expected"), "requirements": former[1]["requirements"], "ref": former[1]["commission_ref"]}}


def odd(name, got, grant, former=None):
    """对着手写的预期核一遍，去掉已经登记的缺陷，返回剩下的不符，说不准的也算。登记见 known.json。"""
    booked = [(item["finding"]["field"], item["finding"]["object"], item["finding"].get("got")) for item in KNOWN if item.get("finding") and name in (item["finding"]["case"], *item.get("also", ()))]
    return [item["say"] for item in check(load(HERE, f"{name}.expected"), got, held(name, got["run"], grant, former)) if (item["field"], item["object"], item["got"]) not in booked]


def load(folder, name):
    return json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))


class Reader(ControlledExecutor):
    """列举照原话里的片段取预设的回答。turns 写了就依次给，不看片段。局部求助只记下问了什么，照 fates 答。"""

    turns, asked, fates = [], [], {}

    def _answer(self, request, text, fault, pictures):
        usual = super()._answer(request, text, None, pictures)
        self.asked.append(text)
        if "程序照专业声明算完以后还定不了的" in text:
            fields = {"answers": [{"id": "memberPolicy", "quote": "旁边放什么、给谁用，都由你们决定", "why": "交给创作者", "value": "open"}], "limits": [], "requirements": list(self.fates.values())}
            return Receipt("completed", json.dumps([{name: json.dumps(value, ensure_ascii=False) for name, value in fields.items()}], ensure_ascii=False), received_digest=usual.received_digest)
        if self.turns:
            found = self.turns.pop(0)
            return found and Receipt("completed", json.dumps(found, ensure_ascii=False), received_digest=usual.received_digest) or Receipt("failed", "", received_digest=usual.received_digest, note="没有做成")
        return usual


class IntakeCase(StudioCase):
    case = "exchange"

    def setUp(self):
        super().setUp()
        self.lists = load(HERE, "replies")
        Reader.turns, Reader.asked, Reader.fates, self.count = [], [], {}, 0
        self.sessions.append(Harness(self.home, "local-user", "demo", Reader(self.home / "controlled", replies=self.lists)))
        self.now = Studio(self.sessions[-1])

    def adapt(self, commission, run_id=None, intake=True, **options):
        self.count += 1
        return self.now.prepare(
            run_id or f"m{self.count}", commission, {"name": "摆设手册", "version": "1", "text": (HAND / "material.md").read_text(encoding="utf-8")}, options.pop("grant", self.grant),
            "搭配专家", declared=load(HAND, "declarations"), inventory=load(HAND, "inventory"), intake=intake, **options)

    def got(self, commission, **options):
        done = self.adapt(commission, **options)
        self.assertEqual(done["status"], "OK", done)
        return json.loads(json.dumps(done["files"]["intake"], ensure_ascii=False))

    def told(self, got, *kinds):
        return [item["text"] for item in got["points"] if item["kind"] in kinds]

    def said(self, name="raw", **change):
        return {**load(HERE, name), **change}

    def kinds(self, got):
        return [item["kind"] for item in got["points"]]


class ReadTest(IntakeCase):
    def test_each_way_in_is_read_as_the_words_say(self):
        first = self.got(self.said())
        for name, options in (("raw", {}), ("full", {}), ("vague", {}), ("linked", {}), ("short", {}), ("noted", {}), ("revised", {"before": first})):
            with self.subTest(name=name):
                self.assertEqual(odd(name, self.got(self.said(name), **options), self.grant, ("raw", first) if options else None), [])

    def test_written_as_fields_asks_nobody(self):
        self.got(self.said("full"))
        self.assertEqual(Reader.asked, [])

    def test_words_and_fields_mean_the_same(self):
        words, fields = self.got(self.said()), self.got(self.said("full"))
        for name in ("goal", "distinct"):
            self.assertEqual({key: value for key, value in words[name].items() if key != "quote"} if name == "goal" else words[name],
                             {key: value for key, value in fields[name].items() if key != "quote"} if name == "goal" else fields[name])
        self.assertEqual(sorted(item["force"] for item in words["requirements"]), sorted(item["force"] for item in fields["requirements"]))

    def test_a_word_with_no_place_is_told(self):
        """写成字段时漏了“做好一套可以先交一套”，不能悄悄过去。"""
        commission = self.said("full")
        del commission["separate"]
        got = self.got(commission)
        self.assertIn("做好一套可以先交一套", [item["quote"] for item in got["points"] if item["kind"] == "loose"])
        self.assertEqual({item["field"]: item["by"] for item in got["origins"]}["separate"], "none", "没有写成字段就是没有写，不替用户猜")

    def test_every_place_a_quote_covers_is_taken(self):
        self.assertEqual(unplaced("要甲，不要乙。甲要大；丙", ["要甲", "甲要"]), ["不要乙", "丙"])

    def test_the_checker_is_not_fooled(self):
        """把对的结果改坏一处，核对都要认得出来，且指得出是哪一栏、哪个对象。没有改坏的不多报。"""
        want, good = load(HERE, "raw.expected"), self.got(self.said())
        given_ = held("raw", good["run"], self.grant)
        usual = check(want, good, given_)

        def row(got, word):
            return next(item for item in got["requirements"] if word in item["text"])
        for field, name, change in (
            ("requirement", "只换颜色不算不同", lambda got: got["requirements"].remove(row(got, "颜色"))),
            ("requirement.extra", "核心商品只有它", lambda got: got["requirements"].append({"id": "R99", "quote": "核心商品只有它", "text": "只给上班的人用", "force": "must", "each": True})),
            ("requirement.force", "木桌照片只作参考", lambda got: row(got, "参考").update(force="must")),
            ("requirement.each", "最好有一套适合窗边", lambda got: row(got, "窗边").update(each=True)),
            ("requirement.relation", "瓶身不许贴", lambda got: row(got, "瓶身").update(text="瓶身可以贴东西")),
            ("requirement.count", "每套一张正面图", lambda got: row(got, "正面").update(text="每套摆法至少配一张正面图")),
            ("goal.rule", "这个数怎么算", lambda got: got["goal"].update(rule="exact")),
            ("separate", "能不能分开交", lambda got: got.update(separate=None)),
            ("facts", "事实 vase", lambda got: got["commission"]["facts"][0].update(text="陶瓶高 40 厘米")),
            ("origins", "opportunities", lambda got: next(item for item in got["origins"] if item["field"] == "opportunities").update(by="user")),
            ("commission.text", "委托原文", lambda got: got["commission"].update(text=load(HERE, "revised")["text"])),
            ("points.loose", "没有归入要求的原话", lambda got: got.update(points=[])),
            ("changes", "事实 vase", lambda got: got.update(changes=[{"what": "事实 vase", "kind": "changed"}])),
        ):
            with self.subTest(field=field, name=name):
                bad = copy.deepcopy(good)
                change(bad)
                fresh = [item for item in check(want, bad, given_) if item not in usual]
                self.assertEqual((fresh[0]["field"], fresh[0]["object"], fresh[0]["sure"]), (field, name, True))


class DoubtTest(IntakeCase):
    def turned(self, change):
        """两次列举只有第二次不同。"""
        one = copy.deepcopy(self.lists["做好一套可以先交一套"])
        two = copy.deepcopy(one)
        rows = json.loads(two[0]["requirements"])
        two[0]["separate"] = change(rows) or two[0]["separate"]
        two[0]["requirements"] = json.dumps(rows, ensure_ascii=False)
        Reader.turns = [one, two]
        return self.got(self.said(), grant={**self.grant, "concurrency": 1})

    def test_two_readings_of_strength_are_not_settled_by_the_program(self):
        got = self.turned(lambda rows: next(item for item in rows if "窗边" in item["quote"]).update(force="must"))
        found = next(item for item in got["requirements"] if "窗边" in item["quote"])
        self.assertNotIn("force", found)
        self.assertIn("force", self.kinds(got))

    def test_a_requirement_seen_once_is_kept_and_told(self):
        got = self.turned(lambda rows: rows.remove(next(item for item in rows if "贴" in item["quote"])))
        self.assertTrue(next(item for item in got["requirements"] if "贴" in item["quote"])["alone"])
        self.assertIn("once", self.kinds(got))

    def test_parting_read_two_ways_is_left_open(self):
        got = self.turned(lambda rows: "无")
        self.assertIsNone(got["separate"])
        self.assertIn("separate", self.kinds(got))

    def test_a_number_read_two_ways_is_left_open(self):
        got = self.turned(lambda rows: next(item for item in rows if item.get("distinct")).pop("distinct") and None)
        self.assertEqual((got["goal"], "count" in self.kinds(got)), (None, True))

    def test_what_the_user_wrote_stands_and_the_difference_is_told(self):
        got = self.got(self.said(goal={"count": 4, "rule": "exact"}, separate=False))
        self.assertEqual((got["goal"]["count"], got["separate"], self.kinds(got).count("clash")), (4, None, 2))

    def test_fields_that_do_not_match_their_words_stop_here(self):
        full = self.said("full")
        for change in ({"goal": {"count": 5, "rule": "about", "quote": "给我 3 套明显不同的摆法"}}, {"goal": {"count": 3, "rule": "about", "quote": "来 3 套"}},
                       {"asks": [*full["asks"], full["asks"][0]]}, {"asks": [{**full["asks"][0], "quote": "核心商品就是它"}]}):
            with self.subTest(change=str(change)[:60]):
                done = self.adapt({**full, **change})
                self.assertEqual((done["status"], done["files"], Reader.asked), ("GAP", {}, []))

    def test_two_facts_under_one_name_both_arrive(self):
        """同一个编号写了两条不同的，后一条不能悄悄盖掉前一条。"""
        done = self.adapt(self.said("vague"), intake=False)
        self.assertTrue(any("写了不止一次" in line for line in done["notices"]), done["notices"])
        told = "\n".join(given(parse(SearchSpec, {
            "schema": "search-spec/1", "commission_ref": "c", "matrix_ref": "m", "project": "demo", "lead": "主责", "text": "话", "facts": self.said("vague")["facts"], "fixed": [], "open": [],
            "required": [], "mode": "PREPLAN", "opportunities": 1, "max_outputs": 1, "max_candidates": 1, "discovery": 0, "seed": 0}))["fact:vase"])
        self.assertTrue("30 厘米" in told and "40 厘米" in told)


def heard(asks=(), permits=(), unsure=()):
    """一次列举的返回。asks 每条是（原话，强度，另写的几栏），permits 是（原话，种类），unsure 是（类别，各处原话）。"""
    return [{"requirements": json.dumps([{"quote": quote, "text": quote, "force": force, "each": False, **more} for quote, force, more in asks], ensure_ascii=False),
             "separate": json.dumps([{"quote": quote, "kind": kind} for quote, kind in permits], ensure_ascii=False),
             "unsure": json.dumps([{"kind": kind, "quotes": quotes, "why": "两处对不上"} for kind, quotes in unsure], ensure_ascii=False)}]


class MeaningTest(IntakeCase):
    """说没说清、说了多少、准不准先交，照原话记，不多不少。单件商品只改一句。"""

    def read(self, text, one, two=None, **changes):
        Reader.turns = [one, two or copy.deepcopy(one)]
        return self.got({**self.said("single"), "text": text, **changes}, grant={**self.grant, "concurrency": 1})

    def test_what_is_not_clear_is_told_with_both_places(self):
        vague, noted = self.got(self.said("vague")), self.got(self.said("noted"))
        for got, kind, words in ((vague, "clash", ("“可以垫木托”（正文）", "“木头的东西都不要”（正文）")), (vague, "count", ("“两三套就行”（正文）",)),
                                 (noted, "clash", ("“放在哪里由你们决定”（事实 place）", "“只能放在照片里那张木桌上”（正文）"))):
            with self.subTest(words=words):
                self.assertEqual(len([text for text in self.told(got, kind) if all(word in text for word in words) and "只有一次" not in text]), 1)
        self.assertEqual((vague["goal"], vague["distinct"]), (None, None), "没说死的不替用户选一个数")

    def test_what_is_clear_is_not_doubted(self):
        for name in ("single", "raw", "full", "linked", "basket", "revised", "released"):
            with self.subTest(name=name):
                self.assertEqual(self.told(self.got(self.said(name)), "clash", "count", "separate"), [])

    def test_seen_once_is_told_as_once(self):
        text = "可以用皮带，皮的都不要，两三套。"
        plain = (("可以用皮带", "open", {}), ("皮的都不要", "forbid", {}))
        got = self.read(text, heard(plain, unsure=(("clash", ["可以用皮带", "皮的都不要"]), ("count", ["两三套"]))), heard(plain))
        self.assertEqual(["只有一次" in line for line in self.told(got, "clash", "count")], [True, True])
        both = (("约 20 套", "must", {"distinct": 20, "rule": "about"}),)
        got = self.read("约 20 套。", heard(both, unsure=(("count", ["约 20 套"]),)), heard(both))
        self.assertEqual((got["goal"]["count"], ["没有采用" in line for line in self.told(got, "count")]), (20, [False]), "数目采用了，提示不能说没有采用")

    def test_a_doubt_that_quotes_nothing_real_never_stops_the_rest(self):
        """引文对不上先请它改一次，再不改就照样收下别的，并写明没有采用。"""
        bad = heard((("要长款", "must", {}),), unsure=(("clash", ["要长款", "要短款"]),))
        Reader.turns = [bad, copy.deepcopy(bad), copy.deepcopy(bad), copy.deepcopy(bad)]
        got = self.got({**self.said("single"), "text": "要长款。"}, grant={**self.grant, "concurrency": 1, "limits": {"calls": 9}})
        self.assertEqual((len(Reader.asked), len(got["requirements"])), (4, 1))
        self.assertIn("没有采用", self.told(got, "clash")[0])

    def test_a_number_is_kept_as_it_was_said(self):
        for text, rule, least in (("给我 20 套。", "about", None), ("约 20 套。", "about", None), ("恰好 20 套。", "exact", 20), ("至少 20 套。", "least", 20), ("最多 20 套。", "most", None)):
            with self.subTest(text=text):
                got = self.read(text, heard(((text[:-1], "must", {"distinct": 20, "rule": rule}),)))
                self.assertEqual((got["goal"], got["distinct"]), ({"count": 20, "rule": rule, "quote": text[:-1]}, least))
                wrote = self.got({**self.said("single"), "text": text, "asks": [], "goal": {"count": 20, "rule": rule, "quote": text[:-1]}}, grant={**self.grant, "concurrency": 1})
                self.assertEqual((wrote["goal"], wrote["distinct"]), (got["goal"], least), "写成字段的和原话说的一样")
        for text, unsure in (("请充分开发。", ()), ("把能搭的都做出来。", ()), ("3 到 5 套。", (("count", ["3 到 5 套"]),))):
            with self.subTest(text=text):
                # 就算模型给没说死的挑了一个数，也不采用。
                got = self.read(text, heard(((text[:-1], "must", {"distinct": 3, "rule": "least"} if unsure else {}),), unsure=unsure))
                self.assertEqual((got["goal"], got["distinct"], len(self.told(got, "count"))), (None, None, len(unsure)))
                self.assertEqual({item["by"] for item in got["origins"]}, {"none"})

    def test_a_target_read_two_ways_is_no_floor(self):
        ask = lambda rule: heard((("20 套", "must", {"distinct": 20, "rule": rule}),))
        self.assertEqual([self.read("20 套。", ask(one), ask(two))["distinct"] for one, two in (("about", "exact"), ("least", "exact"))], [None, 20])

    def test_ways_of_handing_over_are_kept_apart(self):
        text = "至少 20 套。做好一套先交一套。只准每满 5 套交一批。穷尽后不少于 17 套也可以结清。齐了一起交。"
        said = {"early": "做好一套先交一套", "batch": "只准每满 5 套交一批", "short": "穷尽后不少于 17 套也可以结清", "together": "齐了一起交"}
        ask = (("至少 20 套", "must", {"distinct": 20, "rule": "least"}),)
        for kinds, apart in ((("early",), True), (("batch",), True), (("short",), None), (("together",), False), (("batch", "short"), True), (("together", "short"), False), (("early", "together"), None)):
            with self.subTest(kinds=kinds):
                got = self.read(text, heard(ask, [(said[kind], kind) for kind in kinds]))
                self.assertEqual([(item["kind"], item["quote"]) for item in got["permits"]], [(kind, said[kind]) for kind in kinds])
                self.assertEqual((got["separate"] and got["separate"]["apart"], got["goal"]["count"], got["distinct"]), (apart, 20, 20), "准许怎样交不改变要几套")
                self.assertEqual(len(self.told(got, "clash")), int(kinds == ("early", "together")))
        self.assertEqual([item["kind"] for item in self.got(self.said("short"), grant={**self.grant, "concurrency": 1})["permits"]], ["early", "short"])

    def test_what_two_readings_share_is_kept_whichever_comes_first(self):
        """两次读的谁先谁后不影响结果：条件不丢，共有的意思照留，分歧写明各读成什么。"""
        text = "至少 20 套。穷尽后不少于 17 套也可以结清。每满 5 套交一批。齐了一起交。"
        whole, part, batch, late = "穷尽后不少于 17 套也可以结清", "不少于 17 套也可以结清", "每满 5 套交一批", "齐了一起交"
        ask = (("至少 20 套", "must", {"distinct": 20, "rule": "least"}),)
        for one, two, kept, words in (
                ([(whole, "short")], [(part, "short")], [("short", whole)], ()), ([("每满 5 套", "batch")], [("满 5 套交一批", "batch")], [("batch", batch)], ()),
                ([(batch, "early")], [(batch, "batch")], [("apart", batch)], ("两次都说可以分开交", "凑够约定的一批才交", "做好的可以先交")),
                ([(batch, "short")], [(batch, "batch")], [], ("一次读成", "没有采用")), ([(whole, "short")], [], [], ("只有一次", "没有采用")),
                ([(late, "together")], [(late, "early")], [], ("须一起交", "没有采用"))):
            for first, second in ((one, two), (two, one)):
                for wrote in (None, True):
                    with self.subTest(first=first, second=second, wrote=wrote):
                        got = self.read(text, heard(ask, first), heard(ask, second), **({} if wrote is None else {"separate": wrote}))
                        told = self.told(got, "separate")
                        self.assertEqual([(item["kind"], item["quote"]) for item in got["permits"]], kept)
                        # 字段写明了的，只有分批和缺额的分歧还要说。
                        self.assertEqual(len(told), int(bool(words) and not (wrote and one[0][0] == late)))
                        self.assertTrue(all(word in line for line in told for word in words))

        long, short = ("可以用皮带", "真皮的东西一概不要"), ("用皮带", "皮的东西一概不要")
        for first, second in ((long, short), (short, long)):
            with self.subTest(first=first):
                got = self.read("可以用皮带，真皮的东西一概不要。", *(heard((("可以用皮带", "open", {}),), unsure=(("clash", list(quotes)),)) for quotes in (first, second)))
                self.assertEqual([all(f"“{quote}”" in line for quote in long) for line in self.told(got, "clash")], [True])

    def test_a_number_with_no_strength_read_is_not_made_a_floor(self):
        for one, two in (({}, {}), ({}, {"rule": "exact"}), ({"rule": "exact"}, {})):
            with self.subTest(one=one, two=two):
                got = self.read("给我 20 套。", *(heard((("给我 20 套", "must", {"distinct": 20, **rule}),)) for rule in (one, two)))
                self.assertEqual((got["goal"], got["distinct"], len(self.told(got, "count"))), (None, None, 1))

    def test_a_clash_inside_one_fact_is_told(self):
        """写在同一条事实里的两处相反，程序没有另外列出，不能当成说过了。"""
        one, two = "下面穿什么由你们决定", "下身只能用深灰西裤"
        doubt = heard((("请做搭配", "must", {}),), unsure=(("clash", [one, two]),))
        got = self.read("请做搭配。", doubt, facts=[{"id": "policy", "text": f"{one}，{two}。"}])
        self.assertEqual(len([line for line in self.told(got, "clash") if one in line and two in line]), 1)
        got = self.read("请做搭配。", doubt, facts=[{"id": "policy", "text": one}, {"id": "policy", "text": two}])
        self.assertEqual(len(self.told(got, "clash")), 1, "两条同名的已经列过，不重复说")

    def test_only_what_the_user_changed_is_a_change(self):
        """换引法、换读法、换版本都不算用户改了委托。真改了条件，哪怕还是同一种，也要看得见。"""
        ask = lambda number, rule="about": (("给我 3 套", "must", {"distinct": number, "rule": rule}),)

        def turn(text, reading, before=None, **changes):
            Reader.turns = [reading, copy.deepcopy(reading)]
            return self.got({**self.said("single"), "text": text, "version": "2" if before else "1", **changes}, before=before, grant={**self.grant, "concurrency": 1})
        named = lambda got: sorted((item["kind"], item["what"]) for item in got["changes"])
        one, two, batch = "做好一套可以先交一套", "做好两套可以先交两套", "每满 5 套交一批"
        was = turn(f"给我 3 套。{one}。{batch}。", heard(ask(3), [(one, "early"), (batch, "batch")]))
        self.assertEqual(named(turn(f"给我 3 套。{one}。{batch}。", heard(ask(3, "least"), [(one, "apart"), (batch + "。", "batch")]), was)), [])
        self.assertEqual(named(turn(f"给我 3 套。{two}。{batch}。", heard(ask(3), [(two, "early"), (batch, "batch")]), was)),
                         [("added", f"做好的可以先交“{two}”"), ("removed", f"做好的可以先交“{one}”")])
        self.assertEqual(named(turn(f"给我 3 套。不要{one}。{batch}。", heard(ask(3), [(batch, "batch")]), was)), [("removed", f"做好的可以先交“{one}”")], "同几个字换了意思，也是改了")
        self.assertEqual([item[1] for item in named(turn(f"给我 3 套。{one}。{batch}。", heard(ask(3), [(one, "early"), (batch, "batch")]), was, goal={"count": 5, "rule": "exact"}))],
                         ["至少几个不同的", "交付套数"], "写成字段的照值对")
        # 换版之前存下的：没有 permits，“给我 3 套”当时另记了至少 3 套。
        former = {**{name: value for name, value in was.items() if name != "permits"}, "distinct": 3,
                  "origins": [{**item, "by": "words"} if item["field"] == "distinct" else item for item in was["origins"]]}
        self.assertEqual(named(turn(f"给我 3 套。{one}。{batch}。", heard(ask(3), [(one, "early"), (batch, "batch")]), former)), [])

    def test_a_handover_the_user_wrote_down_is_not_asked_again(self):
        """用户写明了能不能分开交，原话读得不一样也不再问。分批的条件字段写不出，仍要问。"""
        text, ask = "做好一套先交一套。齐了一起交。每满 5 套交一批。", (("做好一套", "must", {}),)
        early, together, batch = ("做好一套先交一套", "early"), ("齐了一起交", "together"), ("每满 5 套交一批", "batch")
        for one, two, asked in (((early,), (), 0), ((early, together), (early, together), 0), ((batch,), (), 1)):
            with self.subTest(one=one, two=two):
                got = self.read(text, heard(ask, one), heard(ask, two), separate=True)
                self.assertEqual((got["commission"]["separate"], len([line for line in self.told(got, "separate", "clash") if "没有采用" in line])), (True, asked))

    def test_a_permit_taken_back_leaves_nothing(self):
        text, ask = "至少 20 套。不少于 17 套也可以结清。", (("至少 20 套", "must", {"distinct": 20, "rule": "least"}),)
        was = self.read(text, heard(ask, [("不少于 17 套也可以结清", "short")]))
        now = self.read("至少 20 套。", heard(ask), version="2")
        self.assertEqual(now["permits"], [])
        Reader.turns = [heard(ask), heard(ask)]
        now = self.got({**self.said("single"), "text": "至少 20 套。", "version": "2"}, before=was, grant={**self.grant, "concurrency": 1})
        self.assertEqual([(item["what"], item["kind"]) for item in now["changes"]], [("最后不够也可以结清“不少于 17 套也可以结清”", "removed")])

    def test_words_the_fields_cannot_hold_are_told(self):
        """写成字段的委托只能写能不能分开交。分批的条件和准许缺额写不进去，要提示，不能悄悄丢掉。"""
        full = self.said("full")
        got = self.got({**full, "text": full["text"] + "每满 2 套交一批。最后不够 3 套也算完成。"})
        self.assertLessEqual({"每满 2 套交一批", "最后不够 3 套也算完成"}, {item["quote"] for item in got["points"] if item["kind"] == "loose"})

    def test_what_does_not_count_is_not_what_is_banned(self):
        got = self.read("只换颜色不算另一套。不许换颜色。务必试一次反穿。", heard((
            ("只换颜色不算另一套", "differ", {}), ("不许换颜色", "forbid", {}), ("务必试一次反穿", "must", {}))))
        self.assertEqual([(item["force"], item["text"]) for item in got["requirements"]], [("differ", "只换颜色不算另一套"), ("forbid", "不许换颜色"), ("must", "务必试一次反穿")])

    def test_a_limit_lifted_leaves_nothing(self):
        """同一只陶瓶：木桌先只作参考，再限定只能用它，再解除。"""
        first = self.got(self.said())
        second = self.got(self.said("revised"), before=first)
        third = self.got(self.said("released"), before=second)
        self.assertEqual([next(item["force"] for item in got["requirements"] if "木桌" in item["quote"]) for got in (first, second, third)], ["reference", "must", "reference"])
        self.assertEqual((third["permits"], third["goal"], third["distinct"]), (first["permits"], first["goal"], None))
        self.assertEqual(odd("released", third, self.grant, ("revised", second)), [])


class VersionTest(IntakeCase):
    def test_a_listing_asked_the_earlier_way_is_finished_as_it_was_asked(self):
        """换版之前发出的列举：没有“没说清”那一栏，怎样交只问了能不能分开。停在半路的照当时的正文做完，收下过的不重发。"""
        old = [{"requirements": self.lists["做好一套可以先交一套"][0]["requirements"], "separate": json.dumps({"quote": "做好一套可以先交一套", "apart": True}, ensure_ascii=False)}]
        ask, grant = adapt.Adapter._ask, {**self.grant, "concurrency": 1}

        def earlier(this, name, wanted, fields, read, *rest):
            wanted = {**wanted, "question": [line for line in wanted["question"] if "unsure" not in line]}
            return ask(this, name, wanted, {"requirements": fields["requirements"], "separate": '写 {"quote":"原话","apart":true 或 false}，没有说就写 无'}, read, *rest)
        Reader.turns = [old, None]
        with mock.patch.object(adapt.Adapter, "_ask", earlier):
            self.assertFalse(self.adapt(self.said(), run_id="old", grant=grant)["complete"])
        Reader.turns = [copy.deepcopy(old)]
        got = self.got(self.said(), run_id="old", grant=grant)
        self.assertEqual((len(Reader.asked), "unsure" in "".join(Reader.asked)), (3, False))
        self.assertEqual((got["separate"], got["permits"]), ({"quote": "做好一套可以先交一套", "apart": True}, [{"quote": "做好一套可以先交一套", "kind": "apart"}]))
        # 只有第一份是换版之前发的，第二份照新格式问。两份都说可以分开交，就照留。
        Reader.turns = [old, copy.deepcopy(self.lists["做好一套可以先交一套"])]
        with mock.patch.object(adapt.Adapter, "_ask", lambda this, name, *rest: (earlier if name.endswith("1") else ask)(this, name, *rest)):
            mixed = self.got(self.said(), run_id="mixed", grant=grant)
        self.assertEqual((mixed["separate"]["apart"], [item["kind"] for item in mixed["permits"]], len(self.told(mixed, "separate"))), (True, ["apart"], 1))

    def test_a_change_touches_only_what_changed(self):
        was = self.got(self.said())
        now = self.got(self.said(version="2", facts=[{"id": "vase", "text": "陶瓶高 32 厘米，口窄，底平"}]), before=was)
        self.assertEqual([(item["what"], item["kind"]) for item in now["changes"]], [("事实 vase", "changed")])
        self.assertEqual((now["parent"], now["requirements"]), (was["commission_ref"], was["requirements"]))
        back = self.got(self.said(version="3"), before=now)
        self.assertEqual([(item["what"], item["now"]) for item in back["changes"]], [("事实 vase", "text=陶瓶高 30 厘米，口窄，底平")])

    def test_the_same_version_with_other_words_is_told(self):
        was = self.got(self.said())
        self.assertIn("version", self.kinds(self.got(self.said(open=["鲜花"]), before=was)))

    def test_another_commission_is_never_the_former_one(self):
        got = self.got(self.said(), before=self.got(self.said("vague")))
        self.assertEqual((got["parent"], got["changes"], "version" in self.kinds(got)), (None, [], True))

    def test_pictures_are_told_apart_by_content_and_order(self):
        """同名不同图、换了次序，都算变了。"""
        def picture(name, ref):
            return {"source": name, "version": "1", "role": "product", "media_type": "image/png", "ref": ref * 64}
        from studio.accept import accepted, misfit
        from contracts.execution import Grant
        from contracts.search import Commission, Material

        def made(*pictures, before=None):
            return accepted("r", parse(Commission, self.said("full", images=list(pictures))), Material("手册", "1", "0" * 64), parse(Grant, self.grant), before=before)
        first = json.loads(json.dumps(__import__("contracts.codec", fromlist=["dump"]).dump(made(picture("正面", "a"), picture("侧面", "b")))))
        swapped = made(picture("侧面", "b"), picture("正面", "a"), before=first)
        self.assertEqual(sorted(item.what for item in swapped.changes), ["图片 侧面", "图片 正面"])
        other = made(picture("正面", "c"), picture("侧面", "b"), before=first)
        self.assertEqual([item.what for item in other.changes], ["图片 正面"])
        self.assertTrue(misfit(parse(Commission, self.said("full", images=[picture("正面", "a"), picture("正面", "c")]))))

    def test_nothing_crosses_from_another_commission(self):
        alone = self.got(self.said())
        self.got(self.said("revised"))
        again = self.got(self.said())
        self.assertEqual({**again, "run": ""}, {**alone, "run": ""})

    def test_doing_it_again_takes_back_what_is_there(self):
        first = self.got(self.said(), run_id="same")
        asked = len(Reader.asked)
        self.assertEqual((self.got(self.said(), run_id="same"), len(Reader.asked)), (first, asked))
        self.assertEqual(self.now.query("same", None, "intake/intake")["content"], first)

    def test_a_broken_reading_is_asked_again_not_made_up(self):
        one = self.lists["做好一套可以先交一套"]
        Reader.turns = [one, None]
        grant = {**self.grant, "concurrency": 1}
        stopped = self.adapt(self.said(), run_id="cut", grant=grant)
        self.assertEqual((stopped["complete"], stopped["files"]), (False, {}))
        self.assertEqual(odd("raw", self.got(self.said(), run_id="cut", grant=grant), grant), [])
        self.assertEqual(len(Reader.asked), 3, "只补没有做成的那一次")


class ContextTest(IntakeCase):
    def test_only_what_is_needed_is_sent(self):
        """发去列举的：原话、事实、必须保持的和提问。资料、授权上限和上一版都不在里面。"""
        was = self.got(self.said())
        Reader.asked = []
        self.got(self.said("revised"), before=was, run_id="now")
        self.assertEqual(len(set(Reader.asked)), 1, "两次列举问的是同一份")
        text = Reader.asked[0]
        for line in (self.said("revised")["text"], "陶瓶高 32 厘米"):
            self.assertIn(line, text)
        for line in ("瓶身不能贴东西", "陶瓶高 30 厘米", "高低可以拉开", "不少于", str(self.grant["limits"]["calls"]), self.grant["id"]):
            self.assertNotIn(line, text)

    def test_what_does_not_matter_changes_nothing(self):
        """多一条不相干的事实，要求、数目和分交都不变，只有那条事实多出来。"""
        plain, more = self.said("full"), self.said("full")
        more["facts"] = [*more["facts"], {"id": "shop", "text": "仓库在二楼"}]
        one, two = self.got(plain), self.got(more)
        for name in ("requirements", "goal", "distinct", "separate", "origins", "points"):
            self.assertEqual(one[name], two[name])


class HandedOnTest(IntakeCase):
    """交给专业适配的，就是这一份，一条不少，也分得清是哪一条。"""

    def whole(self, commission, run_id="w"):
        first = self.got(commission, run_id=run_id)
        asked = len(Reader.asked)
        done = self.adapt(commission, run_id=run_id, intake=False)
        self.assertEqual(done["files"]["intake"], first, "接着往下做，读的是同一份")
        return first, done, Reader.asked[asked:]

    def test_two_requirements_from_one_sentence_are_told_apart(self):
        """两条引同一句原话。发去解读时写明各是哪一条，回来的各归各位。"""
        first = self.got(self.said(), run_id="peek")
        names = {word: next(item["id"] for item in first["requirements"] if word in item["text"]) for word in ("颜色", "朝向")}
        Reader.fates = {"a": {"id": names["颜色"], "minor": ["R2"]}, "b": {"id": names["朝向"], "why": "没有对应的关系"}}
        _, done, asked = self.whole(self.said())
        self.assertEqual(len(asked), 1)
        for word, name in names.items():
            line = next(line for line in asked[0].split("\n") if line.startswith(f"{name}（ask）"))
            self.assertIn(word, line)
        kept = {item["id"]: item for item in done["files"]["commission"]["prepared"]["requirements"]}
        self.assertEqual((kept[names["颜色"]]["minor"], kept[names["朝向"]].get("minor")), (["R2"], None))

    def test_strength_decides_where_each_one_goes(self):
        _, done, asked = self.whole(self.said())
        effective = done["files"]["commission"]
        fixed, opened = " ".join(item["text"] for item in effective["fixed"]), " ".join(effective["open"])
        for word in ("贴", "唯一", "正面图"):
            self.assertIn(word, fixed)
        for word in ("旁边", "窗边", "参考"):
            self.assertIn(word, opened)
            self.assertNotIn(word, fixed)
        self.assertFalse([line for line in asked[0].split("\n") if "（ask）" in line and ("贴" in line or "参考" in line)], "说清了的不再问")

    def test_numbers_and_parting_arrive_unchanged(self):
        for name, goal, apart in (("raw", (3, "about"), True), ("revised", (5, "exact"), False)):
            with self.subTest(name=name):
                _, done, _ = self.whole(self.said(name), run_id=name)
                effective = done["files"]["commission"]
                self.assertEqual(((effective["goal"]["count"], effective["goal"]["rule"]), effective["separate"], effective.get("opportunities")), (goal, apart, None))
                # 试排和履约真正读的那几栏。套数不直接当成格数，格数由试排推算，写明怎样算的。
                spec = freeze(parse(Commission, effective), parse(Matrix, done["files"]["matrix"]))
                self.assertEqual(((spec.goal.count, spec.goal.rule), spec.separate, parse(Commission, effective).kinds, bool(spec.estimate)), (goal, apart, goal[0], True))
                self.assertEqual(done["files"]["usage"]["commission_ref"], digest(self.now.harness.recorded(name, "input")["commission"]))


if __name__ == "__main__":
    unittest.main()
