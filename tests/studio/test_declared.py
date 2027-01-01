"""程序化专业适配：有专业声明的资料逐案求值，不调用模型。预期都由用例自己另算，不取程序报的数。编号对应实施方案 M2-A1 至 A10。"""

import copy
import itertools
import json
import unittest

from support import CASES, StudioCase

from cie.matrix import read
from contracts.codec import parse, text_digest
from contracts.execution import Receipt
from contracts.search import Matrix
from harness import Harness
from harness.controlled import ControlledExecutor
from studio import Studio

# 每种内层有几条能单独收放的下缘。用例自己数的，与声明里怎样写无关。
HEMS = {"shirt": 1, "knit": 1, "shirt_vest": 2, "vest_shirt": 2}
FRONT, LOWER, HEM = ("closed", "open"), ("trousers", "skirt"), ("level", "step", "loose", "apart")
AXES = ("front", "lower", "inner", "hem")


class Helper(ControlledExecutor):
    """只在被问到时作答。asked 记下每次收到什么，answer 是给出的回答，写成 None 就当成没有做成。"""

    asked, answer = [], None

    def _answer(self, request, text, fault, pictures):
        if "程序照专业声明算完以后还定不了的" not in text and "把委托里提出的要求逐条列出来" not in text:
            return super()._answer(request, text, fault, pictures)
        self.asked.append(text)
        usual = super()._answer(request, text, None, pictures)
        if self.answer is None:
            return Receipt("failed", "", received_digest=usual.received_digest, reason="这次没有做成")
        fields = {"answers": [], "states": [], "limits": [], "requirements": [], **self.answer}
        return Receipt("completed", json.dumps([{name: json.dumps(value, ensure_ascii=False) for name, value in fields.items()}], ensure_ascii=False), received_digest=usual.received_digest)


class DeclaredCase(StudioCase):
    case = "layered"

    def setUp(self):
        super().setUp()
        self.claims = json.loads((CASES / "layered" / "declared.json").read_text(encoding="utf-8"))
        self.text = (CASES / "layered" / "material.md").read_text(encoding="utf-8")
        self.count, Helper.asked, Helper.answer = 0, [], None
        self.sessions.append(Harness(self.home, "local-user", self.grant["project"], Helper(self.home / "controlled")))
        self.now = Studio(self.sessions[-1])

    def adapt(self, run_id=None, **options):
        self.count += 1
        return self.now.prepare(
            run_id or f"a{self.count}", options.pop("commission", self.commission), {"name": "上下装手册", "version": "1", "text": options.pop("text", self.text)},
            options.pop("grant", self.grant), "搭配专家", declared=options.pop("claims", self.claims), **options)

    def made(self, **options):
        done = self.adapt(**options)
        self.assertEqual(done["status"], "OK", done)
        return done

    def legal(self, done, names=AXES):
        """这份矩阵放行哪些组合。逐一问每种组合能不能成立。"""
        matrix = parse(Matrix, done["files"]["matrix"])
        states = {item.id: [state.id for state in item.states] for item in matrix.dimensions}
        settled, rules = {item.dimension: item.state for item in matrix.settled}, read(matrix).rules
        return {row for row in itertools.product(*([settled[name]] if name in settled else states[name] for name in names)) if not rules.broken(frozenset(zip(names, row)))}

    @staticmethod
    def truth(hems, fronts=FRONT, lowers=LOWER, handled=HEM):
        return {(front, lower, inner, hem) for front in fronts for lower in lowers for inner in hems for hem in handled if hem != "apart" or hems[inner] >= 2}

    def ask(self, name, quote, force, **more):
        """委托多说一句，并写成字段。"""
        found = copy.deepcopy(self.commission)
        found["text"] += quote + "。"
        found["asks"].append({"id": name, "quote": quote, "text": quote, "force": force, **more})
        return found

    def choice(self, *things):
        found = copy.deepcopy(self.commission)
        found["things"] += [{"id": name, "text": text, "role": "choice", "slots": ["inner"], "parts": [
            {"id": part, "can": "单独收放", "holds": holds} for part, holds in parts]} for name, text, parts in things]
        return found

    def law(self, done, name="two_hems"):
        return next(item for item in done["files"]["usage"]["declared"]["laws"] if item["id"] == name)

    def entry(self, done, name):
        return next(item for item in done["files"]["usage"]["declared"]["entries"] if item["id"] == name)

    def received(self, done, run_id, opportunities=4):
        """产物不改，交给 run。返回执行端收到的各份全文。"""
        before = set(self.now.harness.executor.ledger())
        ran = self.now.run(run_id, {**done["files"]["commission"], "opportunities": opportunities}, done["files"]["matrix"], self.grant)
        self.assertEqual(ran["status"], "OK", ran)
        self.tasks = self.now.harness.recorded(run_id, "plan")["plan"]["tasks"]
        return ran, ["\n".join(entry["received"]) for key, entry in self.now.harness.executor.ledger().items() if key not in before]


class ComputedTest(DeclaredCase):
    def test_a1_nothing_is_asked_from_a_cold_start(self):
        """A1：要求和东西都写成字段、声明够用，从空数据目录开始，一次模型也不问，产物直接交给 run。适配这一步没有任何请求登记。"""
        done = self.made()
        self.assertEqual(self.now.harness.query("a1")["positions"], [], "没有登记过任何请求，也就没有挪到别的步骤里问")
        self.assertEqual(self.now.harness.executor.ledger(), {})
        self.assertEqual(self.legal(done), self.truth(HEMS))
        self.assertEqual((len(self.truth(HEMS)), 2 * 2 * 4 * 4), (56, 64))
        ran, texts = self.received(done, "r1")
        self.assertEqual((len(texts), len(ran["plan"]["rows"])), (4, 4))
        self.assertTrue(all("外套保持原样" in text and "由你定" in text for text in texts))

    def test_a1_a_grant_without_calls_is_enough(self):
        self.made(grant={**self.grant, "id": "none", "uses": ["ideation"], "limits": {"calls": 0}})
        self.assertEqual(Helper.asked, [])

    def test_a2_the_same_input_gives_the_same_table(self):
        """A2：换一次运行、重复同一条命令，使用表、矩阵逐字相同。换了同名资料的内容，旧声明不能再用。"""
        first, again = self.made(), self.made(run_id="a1")
        other = self.made(run_id="b1")
        for done in (again, other):
            self.assertEqual((done["files"]["matrix"], done["files"]["commission"]), (first["files"]["matrix"], first["files"]["commission"]))
            self.assertEqual(done["files"]["usage"]["declared"], first["files"]["usage"]["declared"])
        changed = self.adapt(text=self.text.replace("平底、低跟和短靴", "平底和短靴"))
        self.assertEqual(changed["status"], "GAP")
        self.assertIn("同名的资料换过内容", str(changed["reasons"]))
        # 专业方重新确认过的新版只影响改动的那一处，旧运行还是旧的。
        text, claims = self.text.replace("平底、低跟和短靴", "平底和短靴"), copy.deepcopy(self.claims)
        claims["material"] = text_digest(text)
        next(item for item in claims["entries"] if item["entry"] == "L9")["quote"] = "L9 鞋：平底和短靴。"
        shoe = next(item for item in claims["variables"] if item["id"] == "shoe")
        shoe["options"] = [item for item in shoe["options"] if item["id"] != "low"]
        newer = self.made(text=text, claims=claims)
        self.assertEqual(self.legal(newer), self.legal(first))
        self.assertEqual((len(self.legal(newer, ("shoe",))), len(self.legal(first, ("shoe",)))), (2, 3))
        self.assertEqual(self.made(run_id="a1")["files"]["matrix"], first["files"]["matrix"])

    def test_a3_what_was_not_said_stays_open(self):
        """A3：没有说穿的人、鞋和内层，就都还能选，也不替用户补一个。委托缺一条事实，只有靠它的那一处待证。"""
        done = self.made()
        states = {item["id"]: len(item["states"]) for item in done["files"]["matrix"]["dimensions"]}
        self.assertEqual((states["wearer"], states["shoe"], states["inner"], done["files"]["matrix"].get("settled")), (2, 3, 4, None))
        claims = {**self.claims, "gates": [{"of": "variable:shoe", "fact": "ground", "values": ["dry"]}]}
        lacking = self.made(claims=claims)
        self.assertNotIn("shoe", [item["id"] for item in lacking["files"]["matrix"]["dimensions"]])
        self.assertIn("ground", str(lacking["notices"]))
        self.assertEqual(self.legal(lacking), self.legal(done), "别的照旧")
        for value, there in (("dry", True), ("wet", False)):
            told = {**self.commission, "facts": [*self.commission["facts"], {"id": "ground", "text": "地面", "value": value}]}
            self.assertEqual("shoe" in [item["id"] for item in self.made(claims=claims, commission=told)["files"]["matrix"]["dimensions"]], there)

    def test_a4_a_new_variable_is_used_without_touching_the_engine(self):
        """A4：声明里新增一个变量，组合跟着变多，派出去的任务里真的有它。只有原句、没有取值的，留作取材，不编取值。"""
        text = self.text + "L11 围巾：不围，或者长围巾垂下来。\nL12 香气：衣料的气味也会留下印象。\n"
        claims = copy.deepcopy(self.claims)
        claims["material"] = text_digest(text)
        claims["entries"] += [{"entry": "L11", "roles": ["calc"], "quote": "L11 围巾：不围，或者长围巾垂下来。"}, {"entry": "L12", "roles": ["draw"], "quote": "L12 香气：衣料的气味也会留下印象。"}]
        claims["variables"] += [{"id": "scarf", "label": "围巾", "basis": ["L11"], "options": [{"id": "none", "text": "不围"}, {"id": "long", "text": "长围巾垂下来"}]}, {"id": "scent", "label": "气味", "basis": ["L12"]}]
        claims["relations"][0]["dimensions"] += ["scarf", "scent"]
        claims["directions"][0]["operators"][0]["varies"] += ["scarf"]
        before, after = self.made(), self.made(text=text, claims=claims)
        self.assertEqual(len(self.legal(after, (*AXES, "scarf"))), 2 * len(self.legal(before)))
        ran, texts = self.received(after, "r1", 8)
        self.assertEqual({item["state"] for task in self.tasks for item in task.get("states", []) if item["dimension"] == "scarf"}, {"none", "long"})
        self.assertTrue(any("衣料的气味也会留下印象" in text for text in texts))
        self.assertEqual(next(item for item in after["files"]["matrix"]["dimensions"] if item["id"] == "scent").get("states", []), [])

    def test_a5_the_same_thing_said_ten_times_counts_once(self):
        """A5：把鞋拆成十个等义变量，换名、换序，机会一个不多。取值真的不同的不会被并掉。"""
        claims = copy.deepcopy(self.claims)
        shoe = next(item for item in claims["variables"] if item["id"] == "shoe")
        claims["variables"] = [*({**shoe, "id": f"shoe{n}", "same_as": "shoe"} for n in range(9)), *reversed(claims["variables"])]
        look = claims["directions"][1]["operators"][0]
        look["varies"] = [*(f"shoe{n}" for n in range(9)), *look["varies"]]
        claims["relations"][3]["dimensions"] += [f"shoe{n}" for n in range(9)]
        names = ("front", "lower", "inner", "shoe")
        one, ten = self.made(), self.made(claims=claims)
        self.assertEqual((self.legal(ten), self.legal(ten, names)), (self.legal(one), self.legal(one, names)))
        self.assertEqual(sorted(item["id"] for item in ten["files"]["matrix"]["dimensions"]), sorted(item["id"] for item in one["files"]["matrix"]["dimensions"]))
        self.assertEqual({item["op"]: sorted(item["varies"]) for way in ten["files"]["matrix"]["search_directions"] for item in way["operators"]},
                         {item["op"]: sorted(item["varies"]) for way in one["files"]["matrix"]["search_directions"] for item in way["operators"]})
        # 别名里多出一种真不同的取值，就多一种。
        claims["variables"][0] = {**claims["variables"][0], "options": [*shoe["options"], {"id": "clog", "text": "木底鞋"}]}
        self.assertEqual(len(self.legal(self.made(claims=claims), ("shoe",))), 4)

    def test_a6_a_change_reaches_only_what_it_touches(self):
        """A6：停用、限定、撤回只影响牵涉的部分。撤回以后与原来一样，另一份委托不受影响。"""
        first = self.made()
        stop = [{"change": "stop", "item": "L9", "by": "主责", "basis": "这次不谈鞋"}]
        stopped = self.made(adjust=stop)
        self.assertNotIn("shoe", [item["id"] for item in stopped["files"]["matrix"]["dimensions"]])
        self.assertEqual((self.legal(stopped), self.entry(stopped, "L9")["result"]), (self.legal(first), "本次停用"))
        self.assertFalse(any("平底、低跟和短靴" in text for text in self.received(stopped, "r1")[1]), "停用的不再送给创作者")
        # 约束的出处停用了，约束跟着撤掉，不再拦。
        self.assertEqual(len(self.legal(self.made(adjust=[{"change": "stop", "item": "L5", "by": "主责", "basis": "这次另有做法"}]))), 64)
        limited = self.made(adjust=[{"change": "limit", "item": "L9", "by": "主责", "basis": "只谈室内", "text": "只谈室内穿的"}])
        self.assertEqual(self.entry(limited, "L9")["result"], "限定范围内可用")
        self.assertEqual(self.made()["files"]["matrix"], first["files"]["matrix"], "撤回以后逐字相同")

    def test_a7_only_what_is_forbidden_is_left_out(self):
        """A7：惯例和偏好不排除任何取法，明确不许的才排除，撤回就恢复。只换鞋不另算一套，鞋照样能换。"""
        first = self.made()
        self.assertIn("不排除", self.law(first, "skirt_open")["result"])
        both = {"states": [{"dimension": "lower", "state": "skirt"}, {"dimension": "front", "state": "open"}]}
        liked = self.made(commission=self.ask("R3", "最好别拿长裙配敞开的外套", "prefer", **both))
        self.assertEqual(self.legal(liked), self.truth(HEMS))
        barred = self.made(commission=self.ask("R3", "不许拿长裙配敞开的外套", "forbid", **both))
        self.assertEqual(self.legal(barred), {row for row in self.truth(HEMS) if row[:2] != ("open", "skirt")})
        self.assertEqual({row[at] for row in self.legal(barred) for at in range(4)}, {row[at] for row in self.truth(HEMS) for at in range(4)}, "单项都还在，少的只是那一种搭配")
        self.assertTrue(any("最好别拿长裙配敞开的外套" in text and "可以不照" in text for text in self.received(liked, "r1")[1]))
        self.assertEqual(self.made()["files"]["matrix"], first["files"]["matrix"])
        shoes = self.made(commission=self.ask("R3", "只换鞋不另算一套", "differ", minor=["walk"]))
        self.assertEqual((len(self.legal(shoes, ("shoe",))), shoes["files"]["commission"]["prepared"]["requirements"][2]["minor"]), (3, ["walk"]))
        pinned = self.made(commission=self.ask("R3", "下面一定穿长裙", "must", states=[{"dimension": "lower", "state": "skirt"}]))
        self.assertEqual(self.legal(pinned), {row for row in self.truth(HEMS) if row[1] == "skirt"})

    def test_a7_two_words_that_cannot_both_hold_are_told(self):
        both = self.ask("R3", "下面一定穿长裙", "must", states=[{"dimension": "lower", "state": "skirt"}])
        both["text"] += "下面一定穿直筒裤。"
        both["asks"].append({"id": "R4", "quote": "下面一定穿直筒裤", "text": "直筒裤", "force": "must", "states": [{"dimension": "lower", "state": "trousers"}]})
        done = self.adapt(commission=both)
        self.assertEqual((done["status"], done["files"]), ("GAP", {}))
        self.assertIn("要求 R3 与 要求 R4", str(done["reasons"]))

    def test_a8_what_the_person_does_reaches_the_plan_and_the_creator(self):
        """A8：职业不变，要做的事不同。要走很久的，开合、下装和鞋一起试；要见人的，开合、内层和鞋一起试。只换职业叫法什么都不变。撤掉就复原。"""
        joint = {"walk": ("front", "lower", "shoe"), "meet": ("front", "inner", "shoe")}

        def tried(done, run_id):
            ran, texts = self.received(done, run_id, 24)
            rows = [{item["dimension"]: item["state"] for item in task.get("states", [])} for task in self.tasks if task["direction"] == "look"]
            return {key: len({tuple(row[name] for name in names) for row in rows}) for key, names in joint.items()}, texts, [sorted(row.items()) for row in rows]
        plain, _, rows = tried(self.made(), "r0")
        walk, walked, walking = tried(self.made(commission=self.ask("R3", "穿的人是图书编辑，要走很久", "must", need="long_walk")), "r1")
        meet, met, meeting = tried(self.made(commission=self.ask("R3", "穿的人是图书编辑，要正式见人", "must", need="formal_meeting")), "r2")
        self.assertEqual((walk["walk"], meet["meet"]), (12, min(24, len(meeting))), "各自牵涉的几处，一起的取法尽数试到")
        self.assertGreaterEqual(walk["walk"], plain["walk"])
        self.assertNotEqual(walking, meeting)
        self.assertTrue(any("走了很久以后" in text for text in walked) and not any("显得多正式" in text for text in walked))
        self.assertTrue(any("显得多正式" in text for text in met) and not any("走了很久以后" in text for text in met))
        self.assertTrue(all("要走很久" in text for text in walked))
        named = [self.made(commission=self.ask("R3", f"穿的人是{job}", "must")) for job in ("图书编辑", "出版社编辑")]
        self.assertEqual(self.legal(named[0]), self.legal(named[1]))
        self.assertEqual(tried(named[0], "r3")[2], tried(named[1], "r4")[2], "只换叫法，排的行一样")
        self.assertEqual(tried(self.made(), "r5")[2], rows)

    def test_a9_every_new_thing_is_weighed_by_the_same_rule(self):
        """A9：再加单层、缝住的两层、分开的两层各一种。112 种里只该留 96 种，放错和误删都是零。"""
        given = (("vest", "单层背心", [("背心甲下缘", "yes")]), ("sewn", "看着两层、下缘缝住的假两件", [("假两件外缘", "no"), ("假两件里缘", "no")]), ("dress", "连身裙外罩短衫，下缘分开", [("短衫下缘", "yes"), ("连身裙下缘", "yes")]))
        expected = self.truth({**HEMS, "vest": 1, "sewn": 0, "dress": 2})
        self.assertEqual((len(expected), 2 * 2 * 7 * 4), (96, 112))
        done = self.made(commission=self.choice(*given))
        self.assertEqual(self.legal(done) ^ expected, set())
        self.assertEqual(self.law(done)["pending"], [])
        ran, texts = self.received(done, "r1", 60)
        rows = {tuple(dict((item["dimension"], item["state"]) for item in task["states"])[name] for name in AXES) for task in self.tasks if task["direction"] == "layers"}
        self.assertTrue(rows and rows <= expected, "派出去的都合规")
        self.assertIn("dress", {row[2] for row in rows})

    def test_a9_not_known_is_neither_yes_nor_no(self):
        """下缘能不能分开没有依据：不放行，写待证，不写成不行。补上依据就放行，补成不行就写不行。同一条下缘写两遍仍是一条。"""
        for holds, legal, place in (("unknown", 0, "pending"), ("yes", 2, None), ("no", 0, "barred")):
            with self.subTest(holds):
                done = self.made(commission=self.choice(("mystery", "没有看清的两层", [("外缘", "yes"), ("里缘", holds)])))
                self.assertEqual(self.legal(done) ^ self.truth({**HEMS, "mystery": legal}), set())
                for name in ("pending", "barred"):
                    self.assertEqual(["inner=mystery"] in self.law(done)[name], name == place)
                self.assertEqual("里缘" in str(done["notices"]), holds == "unknown")
        twice = self.made(commission=self.choice(("same", "同一件衬衫写了两遍", [("衬衫下缘", "yes"), ("衬衫下缘", "yes")])))
        self.assertEqual(self.legal(twice) ^ self.truth({**HEMS, "same": 1}), set())

    def test_a9_either_way_is_not_both_ways(self):
        """任选其一的写成任选，就有几条路都通；写成都要，才缺一不可；缺的那一样换掉或撤掉约束，马上恢复。"""
        skirt, closed = {"dimension": "lower", "state": "skirt"}, {"dimension": "front", "state": "closed"}

        def ruled(**needs):
            law = {"id": "x", "entry": "L5", "on": [{"dimension": "hem", "state": "step"}], "why": "上短下长要有依托", **needs}
            return self.legal(self.made(claims={**self.claims, "laws": [*self.claims["laws"], law]}))
        base = self.truth(HEMS)
        self.assertEqual(ruled(any=[[skirt], [closed]]) ^ {row for row in base if row[3] != "step" or row[1] == "skirt" or row[0] == "closed"}, set())
        self.assertEqual(ruled(all=[skirt, closed]) ^ {row for row in base if row[3] != "step" or row[1] == "skirt" and row[0] == "closed"}, set())
        self.assertEqual(ruled(all=[skirt], force="usual"), base)
        self.assertEqual(ruled() ^ {row for row in base if row[3] != "step"}, set(), "什么都没写要有，就是这种取法不行")

    def test_what_the_goods_already_have_counts(self):
        """核心商品自己有一条能单独收放的下缘，配单层也成立。商品已定的状态不再变化，撤掉这条事实就恢复。"""
        found = copy.deepcopy(self.commission)
        found["things"][0] |= {"parts": [{"id": "外套下缘", "can": "单独收放", "holds": "yes"}], "states": [{"dimension": "front", "state": "open"}]}
        done = self.made(commission=found)
        self.assertEqual(self.legal(done), {row for row in itertools.product(("open",), LOWER, HEMS, HEM)})
        self.assertFalse(any("front" in use["varies"] for way in done["files"]["matrix"]["search_directions"] for use in way["operators"]))


class FactTest(DeclaredCase):
    """部位资料没有提供、写明能力没有写、已证没有、已证能，各是各的。"""

    def brought(self, **more):
        found = copy.deepcopy(self.commission)
        found["things"] += [{"id": "new", "text": "一件新的内层", "role": "choice", "slots": ["inner"], **more}]
        done = self.made(commission=found)
        law = next(item for item in done["files"]["usage"]["declared"]["laws"] if item["id"] == "two_hems")
        return "yes" if ["inner=new"] not in law["barred"] + law["pending"] else "no" if ["inner=new"] in law["barred"] else "unknown", done

    def test_what_was_not_given_is_neither_yes_nor_no(self):
        def parts(*holds):
            return [{"id": f"缘{n}", "can": "单独收放", **({"holds": value} if value else {})} for n, value in enumerate(holds)]
        told, done = self.brought()
        self.assertEqual(told, "unknown", "没有提供部位资料，不能判不成立")
        self.assertIn("没有提供部位资料", str(done["files"]["usage"]["declared"]["unresolved"]))
        self.assertEqual(self.brought(parts=parts(None, None))[0], "unknown", "没有写能不能，不能当成具备")
        self.assertEqual(self.brought(parts=[])[0], "no", "写明没有这样的部位")
        self.assertEqual(self.brought(parts=parts("yes", "no"))[0], "no")
        self.assertEqual(self.brought(parts=parts("yes", "yes"))[0], "yes")
        self.assertEqual(self.brought(parts=[{"id": "领", "can": "翻折", "holds": "yes"}])[0], "unknown", "只说了别的部位")


class AssistTest(DeclaredCase):
    """A10：声明里少一条，只问这一条。别的结论一个不变，解读不能自己变成规矩。"""

    def setUp(self):
        super().setUp()
        self.whole = self.made()
        self.claims["entries"] = [{**item, "quote": item["quote"]} for item in self.claims["entries"]]
        self.lines = {item["entry"]: item["quote"] for item in self.claims["entries"]}
        self.inventory = {"schema": "inventory/1", "material": self.claims["material"], "entries": [{"id": key, "quote": quote} for key, quote in self.lines.items()]}
        self.claims["entries"] = [item for item in self.claims["entries"] if item["entry"] != "L6"]
        self.claims["laws"] = self.claims["laws"][:1]

    def help(self, **answer):
        Helper.answer = answer
        return self.made(inventory=self.inventory)

    def test_only_the_missing_one_is_asked(self):
        done = self.help(answers=[{"id": "L6", "quote": "长裙通常不配敞开的外套", "why": "是一句惯例，供取材", "variable": "lower"}])
        self.assertEqual(len(Helper.asked), 1)
        text, = Helper.asked
        self.assertIn(self.lines["L6"], text)
        for name in ("L1", "L3", "L9", "L10"):
            self.assertNotIn(self.lines[name], text, "没有疑问的原文不给")
        self.assertEqual(self.legal(done), self.legal(self.whole))
        self.assertEqual(done["files"]["usage"]["declared"]["assist"]["used"][0]["id"], "L6")
        self.assertTrue(any(self.lines["L6"] in text for text in self.received(done, "r1")[1]), "采纳以后创作者拿得到这句原文")

    def test_a_reading_never_becomes_a_ban(self):
        """把惯例说成限制的、引不出原句的、改动已定内容的，都不影响放行，写明没有采用或等专业方确认。"""
        done = self.help(
            answers=[{"id": "L6", "quote": "资料里没有的一句", "why": "编的"}],
            limits=[{"text": "长裙不能配敞开的外套", "quote": "长裙通常不配敞开的外套"}, {"text": "不能穿短靴", "quote": "短靴不行"}],
            states=[{"variable": "inner", "id": "cape", "text": "披肩当内层", "quote": "没有这一句"}])
        self.assertEqual(self.legal(done), self.legal(self.whole))
        found = done["files"]["usage"]["declared"]["assist"]
        self.assertEqual(([item["text"] for item in found["proposed"]], len(found["refused"]), found["used"]), (["长裙不能配敞开的外套"], 3, []))
        self.assertEqual(self.entry(done, "L6")["result"], "待判")

    def test_a_new_value_is_weighed_like_the_rest(self):
        """补的新取值照样过同一条约束。它说自己两条下缘都能分开，只凭这句话不算有依据，先待证。已经定下的不能补。"""
        parts = [{"id": "斗篷外缘", "can": "单独收放", "holds": "yes"}, {"id": "斗篷里缘", "can": "单独收放", "holds": "yes"}]
        fresh = {"variable": "inner", "id": "cape", "text": "斗篷罩一层", "quote": "也可以穿两层", "parts": parts}
        self.commission["things"][0]["states"] = [{"dimension": "front", "state": "open"}]
        done = self.help(states=[fresh, {"variable": "front", "id": "half", "text": "只扣一半", "quote": "外套可以全部扣上"}])
        self.assertEqual(self.legal(done) ^ self.truth({**HEMS, "cape": 0}, fronts=("open",)), set())
        self.assertIn(["inner=cape"], self.law(done)["pending"])
        self.assertIn("与已知事实相反", str(done["files"]["usage"]["declared"]["assist"]["refused"]))

    def test_no_answer_leaves_it_unknown(self):
        """没有做成、额度不许：已经算定的照样交出来，那一条写待判，不默认填上。补上声明就不再问。"""
        done = self.made(inventory=self.inventory)
        self.assertEqual((self.legal(done), self.entry(done, "L6")["result"]), (self.legal(self.whole), "待判"))
        self.assertIn("先都按未知处理", str(done["notices"]))
        Helper.asked.clear()
        denied = self.made(inventory=self.inventory, grant={**self.grant, "id": "none", "uses": ["ideation"]})
        self.assertEqual((Helper.asked, self.legal(denied)), ([], self.legal(self.whole)))
        self.assertEqual(self.made(inventory=self.inventory, claims=json.loads((CASES / "layered" / "declared.json").read_text(encoding="utf-8")))["files"]["matrix"], self.whole["files"]["matrix"])
        self.assertEqual(Helper.asked, [])


if __name__ == "__main__":
    unittest.main()
