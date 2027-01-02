"""PCM 交换声明：同一条适配路读另一种写法。样例手册是编造的，预期由用例照手册原文另写，不取程序报的数。"""

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from support import CASES
from test_declared import DeclaredCase, Helper

from cie.matrix import read
from contracts.codec import ContractError, parse, text_digest
from contracts.search import Matrix
from harness import Refused
from studio import intake
from studio.__main__ import main

HERE = CASES / "exchange"


class ExchangeCase(DeclaredCase):
    case = "exchange"

    def setUp(self):
        super().setUp()
        self.text = (HERE / "material.md").read_text(encoding="utf-8")
        self.claims, self.listing = (json.loads((HERE / f"{name}.json").read_text(encoding="utf-8")) for name in ("declarations", "inventory"))

    def adapt(self, run_id=None, **options):
        return super().adapt(run_id, inventory=options.pop("inventory", self.listing), **options)

    def said(self, *facts, thing=None, drop=(), text=None):
        """委托多给几条事实。写了 thing 的只属于那一件。"""
        found = copy.deepcopy(self.commission)
        found["facts"] = [item for item in found["facts"] if item["id"] not in drop]
        rows = [{"id": name, "text": f"已核：{name}", "value": value} for name, value in facts]
        if thing:
            next(item for item in found["things"] if item["id"] == thing).setdefault("facts", []).extend(rows)
        else:
            found["facts"] += rows
        found["text"] = text or found["text"]
        return found

    def listed(self, *facts, **more):
        """只准用清单里的，创作者不能另提一件。"""
        return self.said(("memberPolicy", "listed"), *facts, drop=("memberPolicy",), **more)

    def states(self, done, name):
        return [item["id"] for axis in done["files"]["matrix"]["dimensions"] if axis["id"] == name for item in axis["states"]]

    def usable(self, done, name):
        """这条轴上，不搭配任何别的也能取的状态。"""
        rules = read(parse(Matrix, done["files"]["matrix"])).rules
        return [state for state in self.states(done, name) if not rules.broken(frozenset({(name, state)}))]

    def ways(self, done):
        return [item["id"] for item in done["files"]["matrix"]["search_directions"]]


class ReadTest(ExchangeCase):
    def test_the_whole_case_needs_no_model(self):
        done = self.made()
        self.assertEqual((self.now.harness.query(done["run_id"])["positions"], self.now.harness.executor.ledger()), ([], {}))
        # 照手册：有真实物品又准许自己提，两条机会都开，入口是它们列出的四处。动作没有对照，那条不开。
        self.assertEqual(self.states(done, "entry"), ["S1", "S2", "H1", "W1"])
        # 物件本身牵到高低和透光。透光那条手段还列了一个候选身份的条目，它不能反过来挡路。呼应和到货先后列出的手段走不通，照派，另找手段。
        self.assertEqual(self.ways(done), ["R1", "R2", "R3", "R4"])
        self.assertEqual(self.usable(done, "R1.by"), ["P1", "P2", "other"])

    def test_every_item_is_told_apart(self):
        found = {item["id"]: item["result"] for item in self.made(adjust=[{"item": "R3", "change": "hold", "by": "工程方", "basis": "手册没有写明", "text": "一套里能不能成立"}])["files"]["usage"]["declared"]["entries"]}
        self.assertEqual(set(found), {item["id"] for item in self.claims["items"]})
        self.assertIn("只作条件", found["scope"])
        # 呼应在等确认，记号没有单独派题，资格还在，不说成没有用。
        self.assertIn("有资格", found["K1"])
        self.assertIn("手段", found["P2"])

    def test_where_it_was_first_lost_is_told(self):
        """没有派的，写明真正卡在哪里。相邻不相邻不是理由：和入口不相邻的呼应，也要看到它自己的手段为止。"""
        found = {item["id"]: item["result"] for item in self.made()["files"]["usage"]["declared"]["entries"]}
        self.assertIn("待证", found["P5"])
        # 手册说的是一共摆几套。没有人说只有一套，所以不是不成立，只是排不进只交一套的任务。
        self.assertIn("没有排进只交一套的任务", found["P4"])
        other = {item["id"]: item["result"] for item in self.made(commission=self.said(("sets", "1")))["files"]["usage"]["declared"]["entries"]}
        self.assertIn("不成立", other["P4"])

    def test_a_known_person_brings_the_line_about_people(self):
        """委托给了人物的事，相应的专业原文随任务送到。没有给的不带。"""
        line = next(item["quote"] for item in self.listing["entries"] if item["id"] == "A1")
        self.assertFalse(any(line in text for text in self.received(self.made(), "r0")[1]))
        texts = self.received(self.made(commission=self.said(("does", "剪枝"))), "r1")[1]
        self.assertGreaterEqual(sum(line in text for text in texts), len(texts) - 1, "开放的那一行不带专业原文")

    def test_the_draft_is_not_called_confirmed(self):
        done = self.made()
        self.assertTrue(done["files"]["usage"]["declared"]["confirmed"]["draft"])
        self.assertTrue(any("没有正式采用" in line for line in done["notices"]))

    def test_what_cannot_be_read_is_told_not_dropped(self):
        """用户 2027-01-01 定：坏一处只停那一处，写明原因；说不清是不是这一版的，整份不收。各种坏法各停什么，见 test_adapted。"""
        def broken(change):
            found = copy.deepcopy(self.claims)
            change(found)
            return self.adapt(claims=found)
        for change in (
                lambda made: made["items"][3].update(新字段=1), lambda made: made["rules"][0]["requires"]["all"][0].update(op="like"),
                lambda made: made["rules"][0]["requires"]["all"][0].update(ref="没有这条"), lambda made: made["rules"][0]["basis"].append("没有这条"),
                lambda made: made["items"][3].update(quoteSha256="0" * 64), lambda made: made["items"].pop()):
            with self.subTest(change=change):
                done = broken(change)
                self.assertEqual(done["status"], "OK")
                self.assertTrue(any("只停这一处" in line for line in done["notices"]))
        self.assertEqual(broken(lambda made: made.update(version="0.8"))["status"], "GAP")

    def test_the_approved_file_is_the_only_one_taken(self):
        # 原文和摘要一起换掉，自己查自己是查不出的，要靠获准那一份的校验值。
        with tempfile.TemporaryDirectory() as folder:
            arguments = ["studio", "--home", folder + "/data", "prepare", "--run", "x", *(part for name, file in (
                ("commission", "commission.json"), ("material", "material.md"), ("inventory", "inventory.json"), ("declared", "declarations.json"), ("grant", "grant.json"))
                for part in (f"--{name}", str(HERE / file))), "--expert", "搭配专家", "--out", folder + "/out", "--declared-sha256", text_digest("另一份")]
            with mock.patch("sys.argv", arguments), redirect_stdout(io.StringIO()) as said, redirect_stderr(said):
                self.assertNotEqual(main(), 0)
            self.assertIn("不是获准的那一份", said.getvalue())
            self.assertFalse(Path(folder, "out", "matrix.json").exists())

    def test_what_waits_beside_the_claims_comes_along(self):
        """等专业方确认的几项放在声明旁边，照常执行就带上，不用记得写参数。撤一条只恢复那一项，写了 --adjust 的以它为准。"""
        wait = [{"item": name, "change": "hold", "by": "工程方", "basis": "手册没有写明", "text": "一套里能不能成立"} for name in ("R3", "R4")]

        def prepare(folder, beside, asked=None):
            home = Path(folder)
            for name in ("commission.json", "material.md", "inventory.json", "declarations.json", "grant.json"):
                (home / name).write_bytes((HERE / name).read_bytes())
            for name, rows in (("declarations.adjust.json", beside), ("asked.json", asked)):
                if rows is not None:
                    (home / name).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            arguments = ["studio", "--home", folder + "/data", "prepare", "--run", "x", *(part for name, file in (
                ("commission", "commission.json"), ("material", "material.md"), ("inventory", "inventory.json"), ("declared", "declarations.json"), ("grant", "grant.json"))
                for part in (f"--{name}", str(home / file))), "--expert", "搭配专家", "--out", folder + "/out", *(["--adjust", str(home / "asked.json")] if asked is not None else [])]
            with mock.patch("sys.argv", arguments), redirect_stdout(io.StringIO()) as said, redirect_stderr(said):
                self.assertEqual(main(), 0, said.getvalue())
            return [item["id"] for item in json.loads((home / "out" / "matrix.json").read_text(encoding="utf-8"))["search_directions"]], said.getvalue()
        for beside, asked, ways, told in (
                (None, None, ["R1", "R2", "R3", "R4"], False), (wait, None, ["R1", "R2"], True), (wait[:1], None, ["R1", "R2", "R4"], True),
                (wait, [{**wait[0], "item": "R2"}], ["R1"], True), (wait, [{**wait[0], "change": "limit"}, {**wait[1], "change": "limit"}], ["R1", "R2", "R3", "R4"], False)):
            with self.subTest(beside=beside, asked=asked), tempfile.TemporaryDirectory() as folder:
                got, said = prepare(folder, beside, asked)
                self.assertEqual((got, "自动带上了" in said), (ways, told))


class WeighTest(ExchangeCase):
    def test_one_way_failing_leaves_the_others(self):
        done = self.made(commission=self.listed(("stable", "true"), ("tiers", "1"), ("sides", "2"), ("selfHold", "true"), thing=None))
        self.assertEqual(self.usable(done, "R1.by"), ["P2", "other"])
        self.assertIn("不成立", self.law(done, "rP1")["result"])

    def test_either_support_will_do(self):
        for held, propped, ok in (("true", "false", True), ("false", "true", True), ("false", "false", False)):
            with self.subTest(held=held, propped=propped):
                done = self.made(commission=self.listed(("sides", "2"), ("selfHold", held), ("propped", propped)))
                self.assertEqual("P2" in self.usable(done, "R1.by"), ok)

    def test_a_missing_fact_is_neither_yes_nor_no(self):
        done = self.made(commission=self.listed(("stable", "true")))
        self.assertIn("待证", self.law(done, "rP1")["result"])
        self.assertNotIn("P1", self.usable(done, "R1.by"))
        # 不知道不等于不行：这一项照派，缺什么写给创作者。到货先后他补不了，那条手段先不采用。
        self.assertEqual(self.ways(done), ["R1", "R2", "R3", "R4"])
        self.assertTrue(any("叠高现在缺依据" in item["text"] for axis in done["files"]["matrix"]["dimensions"] if axis["id"] == "R1.by" for item in axis["states"]))

    def test_what_the_creator_picks_is_carried_as_a_condition(self):
        done = self.made()
        self.assertIn("条件随任务送到", self.law(done, "rP1")["result"])
        text = next(item["text"] for axis in done["files"]["matrix"]["dimensions"] if axis["id"] == "R1.by" for item in axis["states"] if item["id"] == "P1")
        self.assertIn("底下放得稳", text)
        self.assertIn("不少于2 层", text)

    def test_two_answers_that_differ_are_never_taken(self):
        # 对象由创作者挑也不能把互相矛盾的事实当成能成立。
        done = self.made(commission=self.said(("propped", "true"), ("window", "true"), ("window", "false")))
        self.assertNotIn("P5", self.usable(done, "R4.by"))
        self.assertTrue(any(item["id"] == "window" and "有冲突" in item["text"] for item in done["files"]["usage"]["declared"]["unresolved"]))

    def test_a_value_of_the_wrong_kind_is_not_a_fact(self):
        done = self.made(commission=self.listed(("stable", "true"), ("tiers", "两层左右")))
        self.assertNotIn("P1", self.usable(done, "R1.by"))
        self.assertTrue(any(item["id"] == "tiers" for item in done["files"]["usage"]["declared"]["unresolved"]))

    def test_two_things_do_not_lend_each_other_facts(self):
        # 陶瓶有两处能调、停不住，托盘停得住、只有一处。没有哪一件两样都够。
        found = self.listed()
        found["things"][0]["facts"] = [{"id": "sides", "text": "两处", "value": "2"}, {"id": "selfHold", "text": "停不住", "value": "false"}]
        found["things"].append({"id": "tray", "text": "托盘", "role": "choice", "slots": ["base"], "facts": [{"id": "sides", "text": "一处", "value": "1"}, {"id": "selfHold", "text": "停得住", "value": "true"}]})
        found["facts"].append({"id": "propped", "text": "没有准许的支撑", "value": "false"})
        done = self.made(commission=found)
        self.assertNotIn("P2", self.usable(done, "R1.by"))
        self.assertEqual(self.states(done, "mate"), ["tray", "other"], "可选不等于要用")
        # 两件各只核实了一半，合不成一件的依据。
        halves = copy.deepcopy(found)
        halves["things"][0]["facts"], halves["things"][1]["facts"] = [found["things"][0]["facts"][0]], [found["things"][1]["facts"][1]]
        self.assertNotIn("P2", self.usable(self.made(commission=halves), "R1.by"))
        # 托盘自己两样都够了，只在用上它时放行，不用它时仍不行。
        found["things"][1]["facts"][0]["value"] = "2"
        rules = read(parse(Matrix, self.made(commission=found)["files"]["matrix"])).rules
        self.assertEqual([bool(rules.broken(frozenset({("R1.by", "P2"), ("mate", mate)}))) for mate in ("tray", "other")], [False, True])


class ChangeTest(ExchangeCase):
    def test_another_name_for_the_same_work_changes_nothing(self):
        one, two = (self.made(commission=self.said(("does", "剪枝"), ("did", "剪枝"), ("comparePersons", "true"), text=self.commission["text"] + who)) for who in ("给花艺师用。", "给插花师傅用。"))
        shape = lambda done: [(item["direction"], [state["state"] for state in item["states"]]) for item in done["tasks"]]
        self.assertEqual(shape(one), shape(two))
        self.assertEqual(self.states(one, "entry"), self.states(self.made(), "entry"))

    def test_other_work_opens_another_way_in(self):
        done = self.made(commission=self.said(("does", "剪枝"), ("did", "写字"), ("comparePersons", "true")))
        self.assertIn("S3", self.states(done, "entry"))
        # 它牵到几套之间的呼应。一格只交一套，跨套传记号这一种用不上，另找手段。
        self.assertEqual(self.usable(done, "R3.by"), ["other"])

    def test_a_pause_is_taken_back_whole(self):
        plain = self.made()
        pause = [{"item": "P1", "change": "stop", "by": "专业方", "basis": "演练：这次先不叠高"}]
        paused = self.made(adjust=pause)
        self.assertEqual(self.states(paused, "R1.by"), ["P2", "other"])
        self.assertEqual([item["text"] for item in paused["requirements"]], [item["text"] for item in plain["requirements"]])
        self.assertEqual(self.made()["files"]["matrix"]["dimensions"], plain["files"]["matrix"]["dimensions"])

    def test_a_limit_adds_a_condition_to_its_own_item_only(self):
        limit = [{"item": "P1", "change": "limit", "by": "专业方", "basis": "演练：叠高要有支撑", "text": "要有准许的支撑", "needs": ["propped"]}]
        facts = ("stable", "true"), ("tiers", "2"), ("sides", "2"), ("selfHold", "true"), ("propped", "false")
        self.assertEqual(self.usable(self.made(commission=self.listed(*facts)), "R1.by"), ["P1", "P2", "other"])
        self.assertEqual(self.usable(self.made(commission=self.listed(*facts), adjust=limit), "R1.by"), ["P2", "other"])

    def test_a_change_that_cannot_be_done_is_told(self):
        """限定写了声明里没有的条件，说出来，不崩也不当没看见。增加的条目没有声明，记下但不冒充能算。"""
        change = {"item": "P1", "change": "limit", "by": "专业方", "basis": "演练", "text": "另有条件"}
        self.assertTrue(any("没有这条" in line for line in self.adapt(adjust=[{**change, "needs": ["没有这条"]}])["reasons"]))
        done = self.made(adjust=[{**change, "item": "N1", "change": "add", "text": "另摆一盏小灯"}])
        self.assertTrue(any(item["id"] == "N1" for item in done["files"]["usage"]["declared"]["unresolved"]))
        self.assertEqual(done["files"]["matrix"]["dimensions"], self.made()["files"]["matrix"]["dimensions"])

    def test_the_chosen_way_reaches_the_creator_in_its_own_words(self):
        done = self.made(adjust=[{"item": name, "change": "hold", "by": "工程方", "basis": "手册没有写明", "text": "一套里能不能成立"} for name in ("R3", "R4")])
        _, texts = self.received(done, "r")
        quotes, chosen = {item["id"]: item["quote"] for item in self.listing["entries"]}, {state["state"] for task in done["tasks"] for state in task["states"]}
        self.assertTrue(chosen & {"P1", "P2", "P3"} and chosen & {"S1", "S2", "H1", "W1"})
        for name in chosen & set(quotes):
            self.assertTrue(any(quotes[name] in text for text in texts), name)
        # 没有选到的手段，原文不进任何一份。
        for name in {"P1", "P2", "P3", "P4", "P5"} - chosen:
            self.assertFalse(any(quotes[name] in text for text in texts), name)


class HeardTest(ExchangeCase):
    """委托的话没有写成字段，只问挡住了什么的那一条。"""

    def setUp(self):
        super().setUp()
        self.loose = self.said(drop=("memberPolicy",))

    def test_a_said_thing_is_read_with_its_words(self):
        Helper.answer = {"answers": [{"id": "memberPolicy", "quote": "旁边放什么、给谁用，都由你们定", "why": "交给创作者提", "value": "open"}]}
        done = self.made(commission=self.loose)
        self.assertEqual(len(Helper.asked), 1)
        self.assertIn("W1", self.states(done, "entry"))

    def test_what_two_people_do_is_read_from_the_words_not_filled_in(self):
        """两个人做的事只写在文字里：读成同一件事，不多开入口；读成两件事，才从顺手不顺手再看。"""
        one, two = "甲是花艺师，站着剪枝", "乙坐着写字"
        for second, opens in (("剪枝", False), ("写字", True)):
            with self.subTest(second=second):
                Helper.asked = []
                Helper.answer = {"answers": [{"id": "does", "quote": one, "why": "甲做的", "value": "剪枝"}, {"id": "did", "quote": two, "why": "乙做的", "value": second}]}
                done = self.made(commission=self.said(("comparePersons", "true"), text=f"{self.commission['text']}{one}，{two}。"))
                self.assertEqual((len(Helper.asked), "S3" in self.states(done, "entry")), (1, opens))

    def test_words_that_were_not_said_do_not_count(self):
        """原话里没有的限定不作数，照没有限定算。原话里真有的才收紧。"""
        Helper.answer = {"answers": [{"id": "memberPolicy", "quote": "只用清单里的", "why": "猜的", "value": "listed"}]}
        self.assertIn("W1", self.states(self.made(commission=self.loose), "entry"))
        said = self.said(drop=("memberPolicy",), text="围绕这只陶瓶给几套摆法，陶瓶不能换，旁边只用清单里的。旁边放什么、给谁用，都由你们定。")
        self.assertNotIn("W1", self.states(self.made(commission=said), "entry"))


class PlainTest(ExchangeCase):
    """委托没有写的，不替它收紧，也不替它填。"""

    def results(self, done):
        return {item["id"]: item["result"] for item in done["files"]["usage"]["declared"]["entries"]}

    def value(self, done, name):
        return next(([each["value"] for each in item["values"]] for item in done["files"]["usage"]["declared"]["inputs"] if item["id"] == name), [])

    def quiet(self, **more):
        """只有一件商品和一句开放的话，没有硬要求。"""
        found = self.said(drop=("memberPolicy",), text="围绕这只陶瓶给几套摆法。")
        return {**found, "asks": [], **more}

    def test_not_naming_partners_is_as_open_as_saying_any(self):
        """没提搭档和写明不限，逐条的去向一样，都不问模型。写明只用清单的收紧，去掉又恢复。"""
        plain = self.quiet()
        told = {**plain, "facts": [*plain["facts"], {"id": "memberPolicy", "text": "搭档不限", "value": "open"}]}
        only = {**plain, "facts": [*plain["facts"], {"id": "memberPolicy", "text": "只用清单里的", "value": "listed"}]}
        silent, free, tight, again = (self.made(commission=item) for item in (plain, told, only, plain))
        self.assertEqual(self.results(silent), self.results(free))
        self.assertEqual(self.states(silent, "entry"), ["S1", "S2", "H1", "W1"])
        # 照手册：两层和两面都由创作者挑东西来满足，可以走；到货先后要供给依据，创作者补不了，先不采用。
        self.assertEqual([self.results(silent)[name][:4] for name in ("P1", "P2", "P5")], ["进入构造", "进入构造", "待证，先"])
        self.assertNotIn("W1", self.states(tight, "entry"))
        self.assertNotIn("进入构造", self.results(tight)["P1"])
        self.assertEqual(self.results(again), self.results(silent))
        self.assertEqual(Helper.asked, [])
        self.assertEqual({item["id"] for item in silent["files"]["commission"]["facts"]}, {"vase"}, "不替委托添一条事实")
        # 开放的单件商品，清单缺省全部列出。只用清单里的不是，照原来的缺省。
        self.assertEqual([item["files"]["commission"]["prepared"].get("browse") for item in (silent, free, tight)], ["all", "all", None])

    def test_two_views_of_one_thing_are_one_thing(self):
        """写明一件的，正反两张图、换了次序都是一件，两张都送到。写明两件的是两件，是配成一套还是一盘货，件数说明不了，没写明就问。只有图的，一张两张都不凭张数推断：只凭委托的文字问一次，引得出原句才算。"""
        from harness.controlled import draw
        paths = {}
        for name in ("front", "back"):
            paths[name] = self.home / f"{name}.png"
            paths[name].write_bytes(draw(name))
        shots = [{"source": name, "role": "product", "version": "1", "path": paths[name].name} for name in paths]

        def got(things, order=1):
            commission, files = intake.attach(self.quiet(images=shots[::order], things=things), self.home)
            return self.made(commission=commission, paths=files)
        vase = {"id": "vase", "text": "陶瓶", "role": "core"}
        for order in (1, -1):
            done = got([vase], order)
            self.assertEqual((self.value(done, "anchorCount"), self.value(done, "briefKind")), ([1], ["singleLook"]))
            self.assertEqual([item["source"] for item in done["files"]["commission"]["images"]], ["front", "back"][::order])
        two = got([vase, {**vase, "id": "bowl", "text": "陶碗"}])
        self.assertEqual((self.value(two, "anchorCount"), self.value(two, "briefKind")), ([2], []))
        self.assertTrue(Helper.asked and all("briefKind" in text for text in Helper.asked))
        Helper.asked.clear()
        one = self.quiet(images=shots, things=[vase, {**vase, "id": "bowl", "text": "陶碗"}])
        commission, files = intake.attach({**one, "facts": [*one["facts"], {"id": "briefKind", "text": "配成一套", "value": "singleLook"}]}, self.home)
        told = self.made(commission=commission, paths=files)
        # 手册写的是至少一件，两件配成一套同样开这两项机会。
        self.assertEqual(self.states(told, "entry"), ["S1", "S2", "H1", "W1"])
        self.assertEqual(Helper.asked, [])
        for shown in (shots[:1], shots):
            Helper.asked.clear()
            commission, files = intake.attach(self.quiet(images=shown, things=[]), self.home)
            blank = self.made(commission=commission, paths=files)
            self.assertEqual((self.value(blank, "anchorCount"), self.value(blank, "briefKind")), ([], []))
            self.assertIn("没有写明委托要做的是几件商品", str(blank["notices"]))
            self.assertEqual(len(Helper.asked), 1)
            self.assertNotIn("browse", blank["files"]["commission"]["prepared"])

    def test_what_must_be_seen_stays_unproven_without_a_picture(self):
        """只交文字时，要看图的关系不改成文字就能确证：观察写了做到，也只记为文字主张。"""
        done = self.made(commission=self.quiet())
        self.assertEqual({item.get("confirmed_by", "preview") for item in done["files"]["matrix"]["relations"]}, {"preview"})
        self.received(done, "r1")
        relations = [item["id"] for item in done["files"]["matrix"]["relations"]]
        needs = self.now.deliver("r1")["needs"]
        seen = [{"question_id": item["question_id"], "by": item["answer_by"], "stand_in": True, "response": "full", "temporary": [], "flaws": [], "basis": "替代",
                 "effects": {name: next(each["id"] for one in done["files"]["matrix"]["relations"] if one["id"] == name for each in one["effects"]) for name in relations}}
                for item in needs if item["kind"] == "observation"]
        self.assertTrue(seen)
        self.now.deliver("r1", None, {"schema": "reviews/1", "observations": seen}, stand_in=True)
        traits = [each for item in self.now._followed("r1").state.features.values() for each in item.traits.values()]
        self.assertEqual({(each.level, each.effect in ("unknown", "not_applicable")) for each in traits}, {("claimed", False)})

    def test_nothing_proposed_is_not_a_missing_fact(self):
        """要先有人提出才核的机会：没有人提出是没有触发，不列疑点；提出了缺依据才待证；依据说不成立是不成立；说成立才打开。"""
        self.claims["inputs"] += [
            {"id": "pair", "source": "proposed_path", "object": "acts", "type": "boolean", "unit": "真值", "name": "要两相对照", "missing": "pending"},
            {"id": "loss", "source": "verified_context", "object": "acts", "type": "boolean", "unit": "真值", "name": "换过来有损失", "missing": "pending"}]
        rule = next(item for item in self.claims["rules"] if item["id"] == "racts")
        rule.update(when={"all": [{"ref": "pair", "op": "eq", "value": True}]}, requires={"all": [{"ref": "loss", "op": "eq", "value": True}]})
        for facts, asked, told in (((), 0, "没有触发"), ((("pair", "true"),), 1, "待证"), ((("pair", "true"), ("loss", "false")), 0, "不成立"), ((("pair", "true"), ("loss", "true")), 0, "成立，")):
            with self.subTest(facts=facts):
                Helper.asked, Helper.answer, found = [], {}, self.quiet()
                found["facts"] += [{"id": name, "text": name, "value": value} for name, value in facts]
                done = self.made(commission=found)
                self.assertTrue(self.law(done, "racts")["result"].startswith(told), self.law(done, "racts"))
                self.assertEqual((len(Helper.asked), bool(done["files"]["usage"]["declared"]["unresolved"])), (asked, bool(asked)))


if __name__ == "__main__":
    unittest.main()
