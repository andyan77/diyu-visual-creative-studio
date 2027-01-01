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
            "搭配专家", declared=options.pop("declared", load(HAND, "declarations")), inventory=load(HAND, "inventory"), intake=intake, **options)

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

    def test_fields_stand_whether_or_not_there_are_declarations(self):
        """问不问模型只看委托写没写成字段。没有专业声明时也不重读，答错的返回没有机会盖掉写好的要求，M2 收到的就是这些。"""
        full, wrong = self.said("full"), [{"requirements": json.dumps([{"quote": "核心商品只有它", "text": "只做一种", "force": "must", "each": True}], ensure_ascii=False), "unsure": "[]"}]
        rows = lambda got: [(item["id"], item["quote"], item["text"], item["force"]) for item in got["requirements"]]
        known = self.got(full)
        for asks, expected in ((full["asks"], [(item["id"], item["quote"], item["text"], item["force"]) for item in full["asks"]]), ([], [])):
            with self.subTest(asks=len(asks)):
                Reader.turns = [copy.deepcopy(wrong)]
                got = self.got({**full, "asks": asks}, declared=None)
                self.assertEqual((Reader.asked, rows(got), got["structured"], got["goal"], got["distinct"]), ([], expected, True, known["goal"], known["distinct"]))
        # 接着往下做，M2 起草那一次收到的就是这九条。
        Reader.turns = []
        self.adapt(full, declared=None, intake=False)
        words = {"must": "必须", "forbid": "不许", "prefer": "偏好", "reference": "只作参考", "open": "留给创作者定", "differ": "说的是几份之间怎样才算不同"}
        for item in full["asks"]:
            self.assertIn(f"{item['id']}（{words[item['force']]}）：{item['text']}（原话“{item['quote']}”）", Reader.asked[0], "强度和原话一起送到")
        self.assertFalse([text for text in Reader.asked if "把委托里提出的要求逐条列出来" in text])
        # 没有写成字段的照旧读一次原话。
        Reader.asked, told = [], self.said("full")
        del told["asks"]
        self.assertEqual((self.got(told, declared=None)["structured"], len(Reader.asked)), (False, 1))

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
    def test_what_the_user_wrote_stands_and_the_difference_is_told(self):
        got = self.got(self.said(goal={"count": 4, "rule": "exact"}))
        self.assertEqual((got["goal"]["count"], self.kinds(got).count("clash")), (4, 1))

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


def heard(asks=(), unsure=()):
    """一次列举的返回。asks 每条是（原话，强度，另写的几栏），unsure 是（类别，各处原话）。"""
    return [{"requirements": json.dumps([{"quote": quote, "text": quote, "force": force, "each": False, **more} for quote, force, more in asks], ensure_ascii=False),
             "unsure": json.dumps([{"kind": kind, "quotes": quotes, "why": "两处对不上"} for kind, quotes in unsure], ensure_ascii=False)}]


class MeaningTest(IntakeCase):
    """用户说了什么就记什么，没有说的不补。单件商品只改一句。"""

    def read(self, text, one, **changes):
        Reader.turns = [one]
        return self.got({**self.said("single"), "text": text, **changes})

    def test_one_open_sentence_stays_open(self):
        got = self.got(self.said("single"))
        self.assertEqual((len(Reader.asked), len(got["requirements"]), got["goal"], got["distinct"], got["points"]), (1, 1, None, None, []))
        self.assertEqual({item["by"] for item in got["origins"]}, {"none"})

    def test_what_is_not_clear_is_told_with_both_places(self):
        vague, noted = self.got(self.said("vague")), self.got(self.said("noted"))
        for got, kind, words in ((vague, "clash", ("“可以垫木托”", "“木头的东西都不要”")), (vague, "count", ("“两三套就行”",)), (noted, "clash", ("“放在哪里由你们决定”", "“只能放在照片里那张木桌上”"))):
            with self.subTest(words=words):
                self.assertEqual(len([text for text in self.told(got, kind) if all(word in text for word in words)]), 1)
        self.assertEqual((vague["goal"], vague["distinct"]), (None, None), "没说死的不替用户选一个数")
        for name in ("single", "raw", "full", "linked", "revised", "released"):
            with self.subTest(name=name):
                self.assertEqual(self.told(self.got(self.said(name)), "clash", "count"), [], "说清了的不多报")

    def test_a_clash_inside_one_fact_is_told(self):
        """写在同一条事实里的两处相反要说。同一个编号写了两条的程序已经列过，不重复说。"""
        one, two = "下面穿什么由你们决定", "下身只能用深灰西裤"
        doubt = heard((("请做搭配", "must", {}),), (("clash", [one, two]),))
        for facts in ([{"id": "policy", "text": f"{one}，{two}。"}], [{"id": "policy", "text": one}, {"id": "policy", "text": two}]):
            with self.subTest(facts=len(facts)):
                self.assertEqual(len([line for line in self.told(self.read("请做搭配。", copy.deepcopy(doubt), facts=facts), "clash") if one in line and two in line]), 1)

    def test_a_number_is_kept_as_it_was_said(self):
        """只说要几套的，不替用户加上“彼此要不同”。原话说了要不同，那个数才也是至少几个不同的。"""
        for text, rule, least in (("给我 20 套。", "about", None), ("约 20 套。", "about", None), ("恰好 20 套。", "exact", None), ("至少 20 套。", "least", None), ("最多 20 套。", "most", None),
                                  ("恰好 20 套不同的。", "exact", 20), ("至少 20 套，彼此不重复。", "least", 20), ("给我 20 套不同的。", "about", None)):
            with self.subTest(text=text):
                unlike = "不同" in text or "不重复" in text
                got = self.read(text, heard(((text[:-1], "differ" if unlike else "must", {"distinct": 20, "rule": rule}),)))
                self.assertEqual((got["goal"], got["distinct"]), ({"count": 20, "rule": rule, "quote": text[:-1]}, least))
                goal, ask = {"count": 20, "rule": rule, "quote": text[:-1]}, {"id": "a1", "quote": text[:-1], "text": "这几套要彼此不同", "force": "differ"}
                wrote = self.got({**self.said("single"), "text": text, "asks": [ask] if unlike else [], "goal": goal})
                self.assertEqual((wrote["goal"], wrote["distinct"]), (got["goal"], least), "写成字段的和原话说的一样")
                # 字段里没有写要不同，不凭字眼替用户加，只提醒一句。
                silent = self.got({**self.said("single"), "text": text, "asks": [], "goal": goal})
                self.assertEqual((silent["distinct"], len(self.told(silent, "count"))), (None, int(unlike)))
        got = self.read("给我 20 套。", heard((("给我 20 套", "must", {"distinct": 20}),)))
        self.assertEqual((got["goal"], got["distinct"], len(self.told(got, "count"))), (None, None, 1), "没有读出怎么算的不加重")

    def test_a_number_and_being_unlike_are_read_however_the_model_lays_them_out(self):
        """两种写法都是真实模型答过的，只把大衣换成陶瓶。写在一条里的照读。拆成两条的，套数要在，要不同这一层不能不声不响地丢。"""
        text = "请给我恰好 4 套明显不同的摆法，只换颜色或只换朝向不算不同。"
        number, rest = {"distinct": 4, "rule": "exact"}, [("只换颜色或只换朝向不算不同", "differ", {}), ("只换朝向不算不同", "differ", {})]
        goal = {"count": 4, "rule": "exact"}
        whole = self.read(text, heard((("恰好 4 套明显不同的摆法", "differ", number), *rest)))
        self.assertEqual(({name: whole["goal"][name] for name in goal}, whole["distinct"], self.told(whole, "count")), (goal, 4, []))
        for quote in ("恰好 4 套明显不同的摆法", "恰好 4 套"):
            with self.subTest(quote=quote):
                split = self.read(text, heard(((quote, "must", number), ("明显不同", "differ", {}), *rest)))
                self.assertEqual({name: split["goal"][name] for name in goal}, goal)
                self.assertTrue(split["distinct"] == 4 or any("“明显不同”" in line for line in self.told(split, "count")), "没有读成要 4 种的，要告诉用户")
        # 只说怎样不算另一套，没有要求彼此不同，不替用户加。
        plain = self.read("至少 20 套摆法，只换颜色不算另一套。", heard((("至少 20 套摆法", "must", {"distinct": 20, "rule": "least"}), ("只换颜色不算另一套", "differ", {}))))
        self.assertEqual((plain["goal"]["count"], plain["goal"]["rule"], plain["distinct"]), (20, "least", None))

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
        self.assertEqual((third["goal"], third["distinct"]), (first["goal"], None))
        self.assertEqual(odd("released", third, self.grant, ("revised", second)), [])


class VersionTest(IntakeCase):
    def test_a_listing_asked_the_earlier_way_is_finished_as_it_was_asked(self):
        """换版之前发出的列举：没有“没说清”那一栏，另有分交一栏。停在半路的照当时的正文做完，收下过的不重发。"""
        old = [{"requirements": self.lists["做好一套可以先交一套"][0]["requirements"], "separate": "无"}]
        ask = adapt.Adapter._ask

        def earlier(this, name, wanted, fields, read, *rest):
            wanted = {**wanted, "question": [line for line in wanted["question"] if "unsure" not in line]}
            return ask(this, name, wanted, {"requirements": fields["requirements"], "separate": "没有说就写 无"}, read, *rest)
        with mock.patch.object(adapt.Adapter, "_ask", earlier):
            Reader.turns = [None]
            self.assertFalse(self.adapt(self.said(), run_id="cut")["complete"])
            Reader.turns = [copy.deepcopy(old)]
            done = self.got(self.said(), run_id="done")
        Reader.turns = [copy.deepcopy(old)]
        self.assertEqual(self.got(self.said(), run_id="cut")["requirements"], done["requirements"])
        self.assertEqual(self.got(self.said(), run_id="done"), done)
        self.assertEqual((len(Reader.asked), "unsure" in "".join(Reader.asked)), (3, False))

    def test_a_field_the_user_changed_is_a_change(self):
        """原话没有动，只把一项从偏好改成必须，也是用户改的。没有改的一项也不报。"""
        full = self.said("full")
        was = self.got(full)
        self.assertEqual(self.got(full, before=was)["changes"], [])
        asks = [{**item, "force": "must"} if item["force"] == "prefer" else item for item in full["asks"]]
        now = self.got({**full, "version": "2", "asks": asks}, before=was)
        self.assertEqual([(item["kind"], item["what"].rpartition("·")[2]) for item in now["changes"]], [("removed", "偏好"), ("added", "必须")])

    def test_each_field_written_requirement_is_told_on_its_own(self):
        """R3、R4 引的是同一句、强度也相同，仍是两条。改了内容或范围要记，只动引文或编号不算。有没有专业声明都一样。"""
        full = self.said("full")

        def edited(**by):
            return {**full, "version": "2", "asks": [{**item, **by.get(item["id"], {})} for item in full["asks"] if by.get(item["id"], {}) is not None]}
        left = edited(R4=None)
        moved = {**left, "asks": [{**item, "id": f"R{n}"} for n, item in enumerate(left["asks"], 1)]}
        told = "说的是几份之间怎样才算不同"
        for declared in (load(HAND, "declarations"), None):
            was = self.got(full, declared=declared)
            for name, now, due in (
                    ("撤回", left, [(f"要求 R4·{told}", "removed", "只换朝向", None)]),
                    ("改内容", edited(R4={"text": "只换背景，不算另一套"}), [(f"要求 R4·{told}", "changed", "只换朝向", "只换背景")]),
                    ("改范围", edited(R4={"minor": ["R2"]}), [(f"要求 R4·{told}", "changed", "minor=[]", "minor=['R2']")]),
                    ("引文加句号", edited(R6={"quote": "瓶身不能贴东西。"}, R3={"quote": "只换颜色"}), []),
                    ("撤回后顺次重编号", moved, [(f"要求 R4·{told}", "removed", "只换朝向", None)])):
                with self.subTest(name=name, declared=bool(declared)):
                    got = self.got(now, declared=declared, before=was)
                    self.assertEqual([(item["what"], item["kind"]) for item in got["changes"]], [row[:2] for row in due])
                    for item, (_, _, before, after) in zip(got["changes"], due):
                        self.assertTrue((before in item["was"]) and (after is None and item["now"] is None or after in item["now"]), item)
                    self.assertEqual([(item["id"], item["quote"], item["text"]) for item in got["requirements"]], [(item["id"], item["quote"], item["text"]) for item in now["asks"]])
        self.assertEqual(Reader.asked, [])

    def test_only_the_values_count_not_how_they_are_laid_out(self):
        """每一种嵌套字段都写上：原样升版、存下再读、先后全部倒过来，都不算改。真改了其中一个值，只报那一处。图片的先后是内容。"""
        def turned(value):
            return {key: turned(value[key]) for key in reversed(value)} if isinstance(value, dict) else [turned(item) for item in reversed(value)] if isinstance(value, list) else value
        full, want = self.said("full"), [{"relation": "relation-6", "effect": "calm", "count": 1}, {"relation": "relation-7", "effect": "busy", "count": 2}]
        task, place = [{"direction": "d1", "operator": "Vary", "states": [{"dimension": "a", "state": "1"}, {"dimension": "b", "state": "2"}]}, {"direction": "d2"}], [{"dimension": "place", "state": "window"}, {"dimension": "place", "state": "table"}]
        rich = {**full, "wanted": want, "required": task, "facts": [{"id": "vase", "text": "高 30 厘米"}, {"id": "vase", "text": "口窄"}], "fixed": [{"id": "f", "text": "固定", "locks": ["x", "y"]}],
                "things": [{**full["things"][0], "slots": ["s1", "s2"], "states": place, "parts": [{"id": "p1", "can": "turn", "holds": "yes"}, {"id": "p2", "can": "lift"}]}],
                "asks": [{**item, **({"states": place, "wanted": want, "required": task, "between": ["r1", "r2"], "minor": ["r3", "r4"]} if item["id"] == "R9" else {})} for item in full["asks"]]}

        def asks(name, **by):
            return {"asks": [{**item, **(by if item["id"] == name else {})} for item in rich["asks"]]}
        more, thing = [want[0], {**want[1], "count": 3}], rich["things"][0]
        for declared in (load(HAND, "declarations"), None):
            was = self.got(rich, declared=declared)
            for name, now, due in (
                    ("原样", rich, []), ("升版", {**rich, "version": "2"}, []), ("倒过来", {**turned(rich), "version": "2"}, []), ("只动引文", asks("R9", quote="每套配一张正面图。"), []),
                    ("要求里的作用", asks("R9", wanted=more), ["要求 R9·必须"]), ("要求里的必保", asks("R9", required=task[:1]), ["要求 R9·必须"]), ("要求里的状态", asks("R9", states=place[:1]), ["要求 R9·必须"]),
                    ("约定作用", {"wanted": more}, ["约定作用"]), ("必保任务", {"required": task[1:]}, ["必保任务"]), ("部位", {"things": [{**thing, "parts": thing["parts"][:1]}]}, ["东西 vase"]),
                    ("固定条件", {"fixed": [{"id": "f", "text": "固定", "locks": ["x"]}]}, ["固定条件 f"])):
                with self.subTest(name=name, declared=bool(declared)):
                    self.assertEqual([item["what"] for item in self.got({**rich, "version": "2", **now}, declared=declared, before=was)["changes"]], due)
        self.assertEqual(Reader.asked, [])

    def test_whatever_the_commission_says_is_compared(self):
        """委托的每一栏改了都要记，只有写明不比的几栏例外。加了新字段，这里要么给一个改法，要么写进不比的那几栏。"""
        from dataclasses import fields
        from studio.accept import UNCOMPARED
        picture = {"source": "参考", "version": "1", "role": "reference", "media_type": "image/png", "ref": "a" * 64}
        full = self.said("full", images=[picture], shown=["参考"], wanted=[{"relation": "relation-6", "effect": "calm"}], required=[{"direction": "d1"}], mode="FEEDBACK_REASSIGN", wait_s=60)
        ways = {
            "project": ("another", "项目"), "lead": ("新主责", "主责"), "shown": ([], "可以给用户看的图"), "mode": ("PREPLAN", "改派方式"), "wait_s": (120, "改派最多等几秒"), "separate": (False, "能不能分开交"),
            "required": ([], "必保任务"), "wanted": ([], "约定作用"), "opportunities": (6, "opportunities"), "opportunity_limit": (9, "opportunity_limit"), "max_outputs": (8, "max_outputs"), "max_candidates": (50, "max_candidates"),
            "discovery": (0, "discovery"), "distinct": (2, "至少几个不同的"), "goal": ({**full["goal"], "rule": "exact"}, "交付套数"), "open": (["鲜花"], "开放项 鲜花"), "facts": ([], "事实 vase"), "things": ([], "东西 vase"),
            "fixed": ([{"id": "f", "text": "固定"}], "固定条件 f"), "images": ([{**picture, "ref": "b" * 64}], "图片 参考"), "asks": (full["asks"][:-1], "要求 R9·必须")}
        self.assertEqual({item.name for item in fields(Commission)}, {*ways, *UNCOMPARED})
        from contracts.codec import dump
        from contracts.execution import Grant
        from contracts.search import Material
        from studio.accept import accepted

        def made(commission, before=None):
            return json.loads(json.dumps(dump(accepted("r", parse(Commission, commission), Material("手册", "1", "0" * 64), parse(Grant, self.grant), before=before)), ensure_ascii=False))
        was = made(full)
        self.assertEqual(made({**full, "version": "2", "seed": 7}, was)["changes"], [])
        for name, (value, told) in ways.items():
            with self.subTest(name=name):
                found = [item["what"] for item in made({**full, "version": "2", name: value}, was)["changes"]]
                self.assertEqual([what for what in found if what != "至少几个不同的" or name != "goal"], [told])

    def test_two_facts_under_one_name_are_asked_about_not_judged(self):
        """程序不判两条合不合得来：都留着，请人核对，不说成有冲突、不要求二选一。"""
        for texts in (("陶瓶高 30 厘米", "口窄，底平"), ("陶瓶高 30 厘米", "陶瓶高 40 厘米")):
            for declared in (load(HAND, "declarations"), None):
                with self.subTest(texts=texts, declared=bool(declared)):
                    got = self.got(self.said("full", facts=[{"id": "vase", "text": text} for text in texts]), declared=declared)
                    told, = self.told(got, "clash")
                    self.assertTrue(all(text in told for text in texts) and "各用一个编号" in told and "以哪一条为准" in told and "冲突" not in told, told)
                    self.assertEqual([item["text"] for item in got["commission"]["facts"]], list(texts))

    def test_two_facts_under_one_name_and_what_is_written_empty(self):
        """同一编号写了两条的，撤回一条要记。没有提供部位和确认没有部位不是一回事。直接写明的约定作用也算委托的内容。"""
        full = self.said("full")
        two = [{"id": "vase", "text": "陶瓶高 30 厘米"}, {"id": "vase", "text": "口窄，底平"}]
        for name, was, now in (
                ("事实 vase", {"facts": two}, {"facts": two[1:]}), ("东西 vase", {}, {"things": [{**full["things"][0], "parts": []}]}),
                ("约定作用", {}, {"wanted": [{"relation": "relation-6", "effect": "calm"}]})):
            with self.subTest(name=name):
                got = self.got({**full, **was, **now, "version": "2"}, before=self.got({**full, **was}))
                self.assertEqual([item["what"] for item in got["changes"]], [name])

    def test_reading_the_same_words_otherwise_is_no_change(self):
        """原话没有动，这次引得长一点、数目读得不一样，不是用户改的。"""
        was = self.got(self.said())
        rows = json.loads(self.lists["做好一套可以先交一套"][0]["requirements"])
        for item in rows:
            if item.get("distinct"):
                item["rule"] = "least"
            if "窗边" in item["quote"]:
                item["quote"], item["force"] = "最好有一套适合窗边。", "open"
        Reader.turns = [[{"requirements": json.dumps(rows, ensure_ascii=False), "unsure": "[]"}]]
        self.assertEqual(self.got(self.said(), before=was)["changes"], [])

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
        Reader.turns = [None]
        stopped = self.adapt(self.said(), run_id="cut")
        self.assertEqual((stopped["complete"], stopped["files"]), (False, {}))
        self.assertEqual(odd("raw", self.got(self.said(), run_id="cut"), self.grant), [])
        self.assertEqual(len(Reader.asked), 2)


class ContextTest(IntakeCase):
    def test_only_what_is_needed_is_sent(self):
        """发去列举的：原话、事实、必须保持的和提问。资料、授权上限和上一版都不在里面。"""
        was = self.got(self.said())
        Reader.asked = []
        self.got(self.said("revised"), before=was, run_id="now")
        self.assertEqual(len(Reader.asked), 1, "原话只读一次")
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
        for name in ("requirements", "goal", "distinct", "origins", "points"):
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

    def test_numbers_arrive_unchanged(self):
        for name, goal in (("raw", (3, "about")), ("revised", (5, "exact"))):
            with self.subTest(name=name):
                _, done, _ = self.whole(self.said(name), run_id=name)
                effective = done["files"]["commission"]
                self.assertEqual(((effective["goal"]["count"], effective["goal"]["rule"]), effective.get("opportunities")), (goal, None))
                # 试排和履约真正读的那几栏。套数不直接当成格数，格数由试排推算，写明怎样算的。
                spec = freeze(parse(Commission, effective), parse(Matrix, done["files"]["matrix"]))
                self.assertEqual(((spec.goal.count, spec.goal.rule), parse(Commission, effective).suits, bool(spec.estimate)), (goal, goal[0], True))
                self.assertEqual(done["files"]["usage"]["commission_ref"], digest(self.now.harness.recorded(name, "input")["commission"]))


if __name__ == "__main__":
    unittest.main()
