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
        # 物件本身牵到高低和透光。透光那条手段还列了一个候选身份的条目，它不能反过来挡路。到货先后没有依据，先不派。
        self.assertEqual(self.ways(done), ["R1", "R2"])
        self.assertEqual(self.usable(done, "R1.by"), ["P1", "P2", "other"])

    def test_every_item_is_told_apart(self):
        found = {item["id"]: item["result"] for item in self.made()["files"]["usage"]["declared"]["entries"]}
        self.assertEqual(set(found), {item["id"] for item in self.claims["items"]})
        self.assertIn("只作条件", found["scope"])
        self.assertIn("没有入口", found["K1"])
        self.assertIn("手段", found["P2"])

    def test_where_it_was_first_lost_is_told(self):
        """够得着、却没有派的，写明卡在哪里，不说成没有人用到。"""
        found = {item["id"]: item["result"] for item in self.made()["files"]["usage"]["declared"]["entries"]}
        self.assertIn("缺依据", found["R4"])
        self.assertIn("待证", found["P5"])
        self.assertIn("没有入口", found["R3"], "没有哪个切入处牵到它")
        other = {item["id"]: item["result"] for item in self.made(commission=self.said(("does", "剪枝"), ("did", "写字"), ("comparePersons", "true")))["files"]["usage"]["declared"]["entries"]}
        self.assertIn("几套之间", other["R3"])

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

    def test_what_cannot_be_read_is_refused_not_dropped(self):
        def broken(change):
            found = copy.deepcopy(self.claims)
            change(found)
            return found
        for change in (
                lambda made: made["items"][3].update(新字段=1), lambda made: made["rules"][0]["requires"]["all"][0].update(op="like"),
                lambda made: made["rules"][0]["requires"]["all"][0].update(ref="没有这条"), lambda made: made["rules"][0]["basis"].append("没有这条"),
                lambda made: made.update(version="0.8"), lambda made: made["items"][3].update(quoteSha256="0" * 64), lambda made: made["items"].pop()):
            with self.subTest(change=change):
                try:
                    done = self.adapt(claims=broken(change))
                except (ContractError, Refused):
                    continue
                self.assertIn(done["status"], ("GAP", "INVALID_INPUT"), done)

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
        # 不知道不等于不行：这一项照派，缺什么写给创作者。到货先后他补不了，不派。
        self.assertEqual(self.ways(done), ["R1", "R2"])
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
        self.assertNotIn("R4", self.ways(done))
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
        # 它牵到几套之间的呼应。一格只交一套，这一项放到几份之间比，不硬派给一格。
        self.assertNotIn("R3", self.ways(done))
        self.assertTrue(any(line.startswith("关系 R3") for line in done["files"]["usage"]["declared"]["left_out"]))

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
        done = self.made()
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
        Helper.answer = {"answers": [{"id": "memberPolicy", "quote": "随便放什么都行", "why": "猜的", "value": "open"}]}
        self.assertNotIn("W1", self.states(self.made(commission=self.loose), "entry"))


if __name__ == "__main__":
    unittest.main()
