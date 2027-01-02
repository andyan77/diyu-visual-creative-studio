"""专业空间交得全不全、对不对：逐条身份、规则的四种结果、坏一处只停一处、图上看来的事实。

都从 prepare 的入口走到矩阵，再用规划自己的读取入口看。手册是编造的，预期照手册原文另写，不取程序报的数。
"""

import copy
import json
from dataclasses import replace
from unittest import mock

from support import CASES
from test_declared import Helper
from test_exchange import ExchangeCase

from cie.matrix import read
from contracts.codec import ContractError, digest, dump, parse, text_digest
from contracts.search import Commission, Matrix
from studio import experts, table

TRUE = {"op": "eq", "value": True}
SEEN = {"source": "花瓶照片", "version": "1"}


class Adapted(ExchangeCase):
    def book(self, edit=None, add=(), swap=None):
        """改过的一版手册：原文、清单和声明一起换，摘要重算，所以是对得上的另一版，不是坏的。

        add 是（原文，声明，规则，输入）。swap 是旧编号 → 新编号。
        """
        text, claims, listing = self.text, copy.deepcopy(self.claims), copy.deepcopy(self.listing)
        for quote, item, rule, inputs in add:
            text += f"\n{quote}\n"
            listing["entries"].append({"id": item["id"], "quote": quote, "name": quote.partition("　")[0].partition(" · ")[2]})
            claims["items"].append(item)
            claims["rules"] += [rule] if rule else []
            claims["inputs"] += inputs
        if edit:
            edit({item["id"]: item for item in claims["items"]}, claims)
        for old, new in (swap or {}).items():
            text = text.replace(f"\n{old} · ", f"\n{new} · ")
            listing, claims = (json.loads(json.dumps(part, ensure_ascii=False).replace(f'"{old}"', f'"{new}"').replace(f'"{old} · ', f'"{new} · ')) for part in (listing, claims))
        quotes = {item["id"]: item["quote"] for item in listing["entries"]}
        for item in claims["items"]:
            item["quoteSha256"] = text_digest(quotes[item["id"]])
        listing["material"] = claims["material"] = text_digest(text)
        return text, claims, listing

    def of(self, book, **options):
        self.text, claims, self.listing = book
        return self.made(claims=claims, **options)

    def rules(self, done):
        return read(parse(Matrix, done["files"]["matrix"]))

    def stood(self, done):
        return self.rules(done).standings

    def asking(self, *asks, **more):
        found = self.said(**more)
        found["asks"] += [{"quote": "旁边放什么、给谁用，都由你们定", "text": item["id"], **item} for item in asks]
        return found


def mechanism(name, title, text, joint, requires, inputs=(), kind="necessary"):
    """一条手段和管它的规则。"""
    chosen = f"try{name}"
    return (
        f"{name} · {title}　{text}", {"id": name, "kind": "mechanism", "uses": ["compute", "condition", "observe"], "joint": list(joint)},
        {"id": f"r{name}", "basis": [name], "scope": name, "kind": kind, "when": {"all": [{"ref": chosen, **TRUE}]}, "requires": requires, "unknown": "pending"},
        [{"id": chosen, "source": "proposed_path", "object": name, "type": "boolean", "unit": "真值", "name": f"用不用{title}", "missing": "pending"}, *inputs])


def truth(name, of, source="object_fact"):
    return {"id": name, "source": source, "object": of, "type": "boolean", "unit": "真值", "name": f"{name}这件事", "missing": "pending"}


class OpenTest(Adapted):
    """一件物品，别的都没有说。"""

    def test_each_item_says_three_things_apart(self):
        def roles(items, _):
            items["P1"]["hold"] = ["T1"]
            items["H1"]["defaultRole"], items["W1"]["defaultRole"], items["J1"]["defaultRole"] = "独立开格", "联合开格", "筛选与约束"
        found = self.stood(self.of(self.book(roles)))
        self.assertEqual(set(found), {item["id"] for item in self.claims["items"]})
        # 高度自己能单独探索，叠高又要它和重心一起动，所以两样都算，还可以自主、观察和取材。
        self.assertEqual(found["H1"].purposes, ("alone", "together", "free", "observe", "inspire"))
        self.assertEqual(found["W1"].purposes, ("together", "free", "observe", "inspire"))
        self.assertEqual(found["J1"].purposes, ("limit", "observe"), "职业只作筛选和观察，不准创作者拿来自主改")
        self.assertEqual((found["scope"].state, found["scope"].purposes), ("fixed", ("limit", "observe")))
        # 手册没有写记号缺省怎样用，就写没有写，不补造。
        self.assertEqual((found["K1"].default, found["K1"].kind, found["K1"].state), (None, "variable", "open"))
        self.assertEqual((found["P1"].joint, found["P1"].alternatives, found["P1"].hold, found["R1"].paths), (("H1", "W1"), ("C1",), ("T1",), ("P1", "P2")))

    def test_one_way_needing_several_sets_does_not_settle_the_relation(self):
        """呼应这一项，手册只列了跨套传记号，要两套。一项任务只交一套，排不进去。资格照留，整项照派，另找手段，不用一套冒充。"""
        done = self.made()
        found = self.stood(done)
        self.assertEqual((found["P4"].state, found["R3"].state), ("limited", "limited"))
        self.assertIn("2 套以上", found["P4"].why)
        self.assertFalse(self.law(done, "rP4").get("facts"), "没有人说过一共几套，不替人填")
        # 写明一共两套，和没有写一样排不进。写明只有一套，才是不成立。
        for sets, state in (("2", "limited"), ("1", "inapplicable")):
            told = self.made(commission=self.said(("sets", sets)))
            self.assertEqual((self.stood(told)["P4"].state, self.usable(told, "R3.by"), self.ways(told)), (state, ["other"], self.ways(done)))
        self.assertEqual((found["R3"].permits, found["R3"].paths), (("compute", "condition", "free", "observe", "inspire"), ("P4",)))
        self.assertEqual(self.usable(done, "R3.by"), ["other"])
        # 手册多列一种一套里就走得通的，多一种可选，别的不变。
        here = mechanism("P6", "一套里重复", "同一处记号在一套里出现两次。", ["K1"], {"all": [{"ref": "twice", **TRUE}]}, [truth("twice", "P6")])
        more = self.of(self.book(lambda items, _: items["R3"].update(paths=["P4", "P6"]), add=[here]))
        self.assertEqual((self.ways(more), self.usable(more, "R3.by")), (self.ways(done), ["P6", "other"]))

    def test_knowing_it_fails_is_never_looser_than_not_knowing(self):
        """到货先后要供给依据。不知道、确认不满足、有冲突，这一项派不派都一样，只有那条手段的判断不同。等专业方确认的，三种都不派。"""
        wait = [{"item": "R4", "change": "hold", "by": "工程方", "basis": "手册没有写明", "text": "供给不足时还派不派"}]
        for facts, state in (((), "unknown"), ((("window", "false"),), "inapplicable"), ((("window", "true"), ("window", "false")), "unknown"), ((("window", "true"),), "open")):
            with self.subTest(facts=facts):
                free, held = (self.made(commission=self.said(*facts), adjust=adjust) for adjust in ([], wait))
                self.assertEqual((self.ways(free), self.ways(held)), (["R1", "R2", "R3", "R4"], ["R1", "R2", "R3"]))
                self.assertEqual([self.stood(done)["P5"].state for done in (free, held)], [state, state])
                self.assertEqual((self.stood(held)["R4"].state, self.stood(held)["R4"].permits), ("unknown", self.stood(free)["R4"].permits))

    def test_where_it_went_never_contradicts_its_standing(self):
        """去向和身份说的是同一件事：不知道的写不知道，不适用的写不适用，都不说成限定范围内能用。"""
        want = {"unknown": {"unclear"}, "inapplicable": {"none"}, "limited": {"limited"}, "fixed": {"fixed"}, "open": {"open", "idle"}}
        for commission in (self.said(("sets", "1")), self.asking({"id": "A9", "force": "forbid", "states": [{"dimension": "R1", "state": "P1"}]})):
            self.setUp()
            done = self.made(commission=commission)
            went = {item["id"]: item["use"] for item in done["files"]["usage"]["table"]["entries"]}
            stood = self.stood(done)
            self.assertLessEqual({"unknown", "inapplicable"}, {item.state for item in stood.values()})
            self.assertEqual({name: went[name] for name, item in stood.items() if went[name] not in want[item.state]}, {})

    def test_what_cannot_be_used_is_not_leaned_on(self):
        """不能用的写出来再写明理由排除，是交代为什么不用。没有排除的，就是拿它作依据，不收。"""
        done = self.made()
        made = parse(table.Table, done["files"]["usage"]["table"])
        find = lambda found: [line for line in table._entries(found, parse(table.Inventory, self.listing), parse(Matrix, done["files"]["matrix"]).material) if "以它为依据" in line]
        self.assertEqual(find(made), [])
        uses = tuple(replace(item, use="unclear", why="说不清") if item.id == "P1" else item for item in made.entries)
        self.assertEqual(find(replace(made, entries=uses)), ["条目 P1 写的是说不清，却有变量以它为依据"])

    def test_being_next_to_an_entry_proves_nothing(self):
        """相邻引用只供参阅。全部去掉、全部连上，能用的关系、手段和身份都一样。"""
        plain = self.made()
        kept = self.ways(plain), {name: (item.state, item.purposes, item.why) for name, item in self.stood(plain).items()}
        every = [item["id"] for item in self.claims["items"]]
        for related in ([], every):
            with self.subTest(related=len(related)):
                self.setUp()
                done = self.of(self.book(lambda items, _: [item.update(related=[name for name in related if name != item["id"]]) for item in items.values()]))
                self.assertEqual((self.ways(done), {name: (item.state, item.purposes, item.why) for name, item in self.stood(done).items()}), kept)

    def test_another_numbering_changes_nothing(self):
        plain, swap = self.stood(self.made()), {"R3": "X71", "P4": "X72", "K1": "X73", "R1": "X74"}
        found = self.stood(self.of(self.book(swap=swap)))
        self.assertEqual({name: (item.state, item.purposes) for name, item in found.items()}, {swap.get(name, name): (item.state, item.purposes) for name, item in plain.items()})

    def test_seed_and_allowance_do_not_change_what_is_allowed(self):
        plain = self.stood(self.made())
        other = self.said()
        other |= {"seed": 7, "opportunity_limit": 2, "goal": {"count": 9, "rule": "about"}}
        self.assertEqual(self.stood(self.made(commission=other)), plain)


class AskedTest(Adapted):
    def test_a_forbidden_way_stops_there(self):
        done = self.made(commission=self.asking({"id": "R8", "force": "forbid", "states": [{"dimension": "R1", "state": "P1"}]}))
        found, plain = self.stood(done), self.stood(self.made())
        self.assertEqual((found["P1"].state, found["P1"].basis), ("inapplicable", ("law:rP1", "ask:R8")))
        self.assertEqual(self.usable(done, "R1.by"), ["P2", "other"])
        # 高低层次照派，高度和重心照样由创作者自主。
        self.assertEqual({name: (found[name].state, found[name].purposes) for name in ("R1", "P2", "H1")}, {name: (plain[name].state, plain[name].purposes) for name in ("R1", "P2", "H1")})
        self.assertIn("free", found["W1"].purposes)

    def test_a_forbidden_relation_is_not_sent(self):
        done = self.made(commission=self.asking({"id": "R8", "force": "forbid", "need": "R2"}))
        self.assertEqual((self.ways(done), self.stood(done)["R2"].state), (["R1", "R3", "R4"], "inapplicable"))

    def test_taking_back_what_was_fixed_leaves_it_as_it_was(self):
        plain = self.stood(self.made())
        done = self.made(commission=self.asking({"id": "R8", "force": "must", "states": [{"dimension": "R1", "state": "P2"}]}))
        found = self.stood(done)
        self.assertEqual((found["R1"].assigned, found["R1"].must, plain["R1"].assigned), ({"R8": "P2"}, (), None))
        self.assertEqual(self.usable(done, "R1.by"), ["P2"], "指定了就只能取它")
        self.assertEqual(replace(found["R1"], assigned=None, basis=plain["R1"].basis), plain["R1"])
        self.assertEqual(self.stood(self.made()), plain)

    def test_must_try_is_not_the_same_as_must_be(self):
        found = self.stood(self.made(commission=self.asking({"id": "R8", "force": "must", "need": "R2"})))
        self.assertEqual((found["R2"].must, found["R2"].assigned), (("R8",), None))

    def test_the_book_reads_the_same_whatever_is_asked(self):
        """换委托，种类、许可、缺省处置和关联一个字不变。"""
        said = lambda done: {name: (item.kind, item.permits, item.default, item.same_as, item.joint, item.paths, item.hold, item.alternatives, item.related) for name, item in self.stood(done).items()}
        plain = said(self.made())
        for commission in (self.listed(("stable", "false")), self.asking({"id": "R8", "force": "forbid", "need": "R1"}), self.said(("does", "剪枝"))):
            self.assertEqual(said(self.made(commission=commission)), plain)


class FoundedTest(Adapted):
    """每一条限制、排除和“已落实”，都指得出手册原文、委托原话或已确认的事实。指不出的不生效。"""

    def table(self, done):
        return done["files"]["usage"]["table"]

    def serving(self, done):
        return [item["id"] for item in self.table(done)["directions"] if item.get("serves")]

    def test_an_opening_that_failed_is_not_leaned_on(self):
        """只准用清单里的，又点名宽窄：自己提搭档那条不成立，不作依据，也不因此整份退回。"""
        commission = self.listed()
        commission["asks"].append({"id": "R8", "quote": "旁边放什么、给谁用，都由你们定", "text": "看宽窄", "force": "must", "need": "W1"})
        done = self.made(commission=commission)
        self.assertEqual(self.stood(done)["fresh"].state, "inapplicable")
        self.assertEqual(next(item for item in self.table(done)["variables"] if item["id"] == "entry")["basis"], ["one"])

    def test_an_opening_nobody_asked_for_stays_shut(self):
        """点名的是动作这一条。动作对照没有人提，它列的入口不跟着打开。"""
        done = self.made(commission=self.asking({"id": "R8", "force": "must", "need": "A1"}))
        self.assertNotIn("S3", self.states(done, "entry"))
        self.assertNotIn("comparePersons", [item["id"] for item in self.made()["files"]["usage"]["declared"]["inputs"]], "没有人说过不做对照，不替人填")

    def test_only_what_rests_on_it_answers_it(self):
        """高度是高低层次那几条手段要一起动的，算落实。物件本身只是相邻，不算，也不先排。"""
        for need, want in (("H1", ["R1"]), ("S1", [])):
            done = self.made(commission=self.asking({"id": "R8", "force": "prefer", "need": need}))
            self.assertEqual(self.serving(done), want)
            first = [item["id"] for item in done["files"]["matrix"]["search_directions"] if item["priority"] == 1]
            self.assertEqual(first, want or self.ways(done))
        # 手册写明和高度是同一件事的，点它就是点高度。
        same = self.of(self.book(lambda items, _: items["T1"].update(sameAs="H1")), commission=self.asking({"id": "R8", "force": "prefer", "need": "T1"}))
        self.assertIn("R1", self.serving(same))

    def test_the_same_place_does_not_mean_one_of_them(self):
        """两件可选的各有一处，合起来算不算两处没有依据，所以待证。写在同一处还是两处，结论一样。"""
        rows = []
        for where in ("base", "side"):
            commission = self.listed(("selfHold", "true"))
            commission["things"][0]["facts"] = [{"id": "sides", "text": "没有", "value": "0"}]
            commission["things"] += [{"id": name, "text": name, "role": "choice", "slots": [slot], "facts": [{"id": "sides", "text": "一处", "value": "1"}]} for name, slot in (("tray", "base"), ("stand", where))]
            law = self.law(self.made(commission=commission), "rP2")
            rows.append((law["barred"], law["pending"]))
        self.assertEqual(rows[0], rows[1])
        self.assertEqual(rows[0], ([["mate=other"]], [["mate=tray"], ["mate=stand"]]))

    def test_not_going_one_way_leaves_the_question(self):
        """写明不走一种手段，只关那一种。只有一种手段的，那道题也照留，另找一种。撤回就和原来一样。"""
        plain = self.made()
        for path, relation, left in (("P1", "R1", ["P2", "other"]), ("P3", "R2", ["other"])):
            done = self.made(commission=self.said((f"try{path}", "false")))
            found = self.stood(done)[path]
            self.assertEqual((self.ways(done), self.usable(done, f"{relation}.by")), (self.ways(plain), left))
            self.assertEqual((found.state, f"fact:try{path}" in found.basis, found.lacks), ("inapplicable", True, None))
            self.assertIn("委托写明不走", found.why)
            self.assertFalse([item["reason"] for item in self.table(done)["conflicts"] if "待证" in item["reason"] and any(state["state"] == path for state in item["states"])])
        commission = self.said(("tryP1", "false"))
        commission["things"][0]["facts"] = [{"id": "tryP1", "text": "走", "value": "true"}]
        self.assertEqual(self.stood(self.made(commission=commission))["P1"].state, "unknown", "又说走又说不走，是冲突")
        self.assertEqual(self.stood(self.made()), self.stood(plain))

    def test_what_was_not_said_to_be_a_must_never_becomes_one(self):
        """强度没有说清的，和只对整批说的，局部解读写成每份必守也不采用，原话照留。"""
        text = self.commission["text"] + "整体显得利落。其中有一套给老人。"
        listed = {"requirements": [{"quote": "整体显得利落", "text": "显得利落"}, {"quote": "其中有一套给老人", "text": "有一套给老人", "force": "must", "each": False}], "unsure": []}
        harder = {"requirements": [{"id": "R1", "fixed": True}, {"id": "R2", "fixed": True}]}
        commission = {key: value for key, value in self.commission.items() if key != "asks"} | {"text": text}
        with mock.patch.object(Helper, "answer", new_callable=mock.PropertyMock, side_effect=lambda: listed if len(Helper.asked) == 1 else harder):
            done = self.made(commission=commission)
        made = done["files"]["commission"]
        self.assertEqual(([item["id"] for item in made["fixed"]], made["text"]), ([], text))
        self.assertEqual([bool(item.get("why")) for item in made["prepared"]["requirements"]], [True, True])
        refused = "".join(done["files"]["usage"]["declared"]["assist"]["refused"])
        self.assertIn("强度没有说清", refused)
        self.assertIn("只对整批说", refused)


class OnceTest(Adapted):
    """一个条目这次能不能用只判一次，切入处、操作和算不算落实都读这个结果。"""

    def table(self, done):
        return done["files"]["usage"]["table"]

    def moves(self, done):
        return {item["relation"]: item["operators"][0]["op"] for item in done["files"]["matrix"]["search_directions"]}

    def serving(self, done):
        return [item["id"] for item in self.table(done)["directions"] if item.get("serves")]

    def told(self, done, name):
        return "".join(item["text"] for item in done["files"]["usage"]["declared"]["unresolved"] if item["id"] == name)

    def hold(self, name, change="hold"):
        return [{"item": name, "change": change, "by": "工程方", "basis": "等确认", "text": "还没有定"}]

    def test_a_stopped_move_is_not_sent(self):
        """停用的、等确认的、委托不许的操作，任务里一个也没有。别的操作接着用，那几项关系不少。撤掉就恢复。"""
        plain = self.moves(self.made())
        self.assertIn("Vary", plain.values())
        both = lambda items, _: [item.update(operations=["opVary", "opRecombine"]) for item in items.values() if item.get("operations")]
        for adjust, commission in ((self.hold("opVary", "stop"), self.said()), (self.hold("opVary"), self.said()), ((), self.asking({"id": "R8", "force": "forbid", "need": "opVary"}))):
            with self.subTest(adjust=adjust):
                self.setUp()
                moves = self.moves(self.of(self.book(both), adjust=adjust, commission=commission))
                self.assertEqual((set(moves), set(moves.values())), (set(plain), {"Recombine"}))
        self.setUp()
        self.assertEqual(self.moves(self.made()), plain)
        # 只准变化的几项，变化停了就没有准许的操作，写明原因，不偷偷补一种。
        done = self.made(adjust=self.hold("opVary", "stop"))
        self.assertEqual(self.moves(done), {"R1": "Recombine"})
        self.assertIn("一种准许的操作也没有", self.stood(done)["R2"].why)

    def test_a_liking_that_cannot_be_met_stops_nothing_else(self):
        """偏好的手段不成立、缺依据、要几套、停用、所在的关系还在等：别的照做，写明这一条没有采用，原话照留，也不说已经落实。"""
        like = lambda need, **more: {"id": "R8", "force": "prefer", "need": need, **more}
        cases = (
            ("P1", self.listed(("stable", "false"), ("tiers", "2")), ()), ("P1", self.listed(), ()), ("P5", self.said(), ()), ("P4", self.said(), ()), ("P3", self.said(), self.hold("P3", "stop")),
            ("P1", self.said(), self.hold("R1")), ("P1", self.asking({"id": "R7", "force": "must", "states": [{"dimension": "R1", "state": "P2"}]}), ()), ("P4", self.said(), self.hold("R3")), ("R3", self.said(), self.hold("R3")))
        for need, base, adjust in cases:
            with self.subTest(need=need, adjust=adjust):
                self.setUp()
                plain = self.made(commission=base, adjust=adjust)
                wanted = copy.deepcopy(base)
                wanted["asks"].append({"quote": "旁边放什么、给谁用，都由你们定", "text": "试一试", **like(need)})
                done = self.made(commission=wanted, adjust=adjust)
                self.assertEqual((self.ways(done), self.states(done, "entry"), self.serving(done)), (self.ways(plain), self.states(plain, "entry"), []))
                self.assertIn("只是偏好，别的照做", self.told(done, "R8"))
                self.assertTrue(any(item["id"] == "R8" and "试一试" in item["open"] for item in done["files"]["commission"]["prepared"]["requirements"]))

    def test_an_entry_or_a_variable_that_fails_is_only_left_out(self):
        """资料给切入处或变量自己写了规则，不成立时只是不用它，别的照做，不整份退回。"""
        for name in ("S1", "H1"):
            def rule(items, claims):
                one = copy.deepcopy(next(item for item in claims["rules"] if item["scope"] == "P1"))
                claims["rules"].append({**one, "id": "rX", "scope": name, "when": {"all": [{"ref": "anchorCount", "op": "gte", "value": 1}]}, "requires": {"all": [{"ref": "anchorCount", "op": "gte", "value": 5}]}})
            with self.subTest(name=name):
                self.setUp()
                plain = self.ways(self.made())
                done = self.of(self.book(rule))
                self.assertEqual((self.ways(done), self.stood(done)[name].state), (plain, "inapplicable"))
                self.assertNotIn(name, self.states(done, "entry"))

    def test_a_must_is_a_gap_until_it_is_known_to_fail(self):
        """必须的，还不知道做不做得成就是缺口，别的照做。确认做不成才停下，用委托的话说清冲突。"""
        def asked(base, **more):
            base["asks"].append({"id": "R8", "quote": "旁边放什么、给谁用，都由你们定", "text": "一定要叠高", "force": "must", "need": "P1"})
            return self.adapt(commission=base, **more)
        done = asked(self.listed())
        self.assertEqual((done["status"], self.serving(done)), ("OK", []))
        self.assertIn("仍是缺口", self.told(done, "R8"))
        for base, adjust in ((self.listed(("stable", "false"), ("tiers", "2")), ()), (self.said(), self.hold("P1", "stop"))):
            done = asked(base, adjust=adjust)
            self.assertNotEqual(done["status"], "OK")
            self.assertFalse(done.get("files", {}).get("matrix"))
            self.assertIn("一定要叠高", "".join(done["reasons"]))
            self.assertNotIn("变量以它为依据", "".join(done["reasons"]))

    def test_only_what_was_sent_counts_as_answered(self):
        """高度经叠高和两边分别调连到高低层次。两种都没有排进去，就不算落实，也不先排。"""
        like = {"id": "R8", "quote": "旁边放什么、给谁用，都由你们定", "text": "看高度", "force": "prefer", "need": "H1"}
        forbid = [{"id": f"N{n}", "quote": "陶瓶不能换", "text": f"不许 {path}", "force": "forbid", "states": [{"dimension": "R1", "state": path}]} for n, path in enumerate(("P1", "P2"))]
        for base, want in ((self.said(), ["R1"]), (self.listed(("stable", "false"), ("tiers", "1"), ("sides", "1"), ("selfHold", "true")), []), (self.said(("tryP1", "false"), ("tryP2", "false")), [])):
            self.setUp()
            base["asks"].append(like)
            self.assertEqual(self.serving(self.made(commission=base)), want)
        self.setUp()
        base = self.said()
        base["asks"] += [like, *forbid]
        done = self.made(commission=base)
        way = next(item for item in self.table(done)["directions"] if item["id"] == "R1")
        self.assertEqual((self.serving(done), way["operators"][0].get("fills") or []), ([], []))

    def test_a_limit_goes_with_what_uses_it(self):
        """限定一种操作或一个切入处，原话随用到它的任务送到，别的任务没有。"""
        done = self.made(adjust=[{**self.hold("opVary", "limit")[0], "text": "只许小幅"}, {**self.hold("S1", "limit")[0], "text": "只看正面"}])
        for item in done["files"]["matrix"]["search_directions"]:
            self.assertEqual("只许小幅" in item["operators"][0]["text"], item["operators"][0]["op"] == "Vary")
        entry = next(item for item in done["files"]["matrix"]["dimensions"] if item["id"] == "entry")
        self.assertEqual([state["id"] for state in entry["states"] if "只看正面" in state["text"]], ["S1"])

    def test_one_set_or_several_is_still_one_set(self):
        """写的是一套里怎样做得成、或者两套以上的，一套的那种做得成就照常排进任务。做不成，才是要几套。"""
        several, single = {"ref": "sets", "op": "gte", "value": 2}, {"ref": "stable", "op": "eq", "value": True}
        for either in ([several, single], [single, several]):
            def rule(items, claims):
                next(item for item in claims["rules"] if item["id"] == "rP4")["requires"] = {"all": [{"any": either}]}
            for facts, ways, state in (([("stable", "true")], ["P4", "other"], "open"), ([], ["P4", "other"], "open"), ([("stable", "false")], ["other"], "limited")):
                with self.subTest(either=either, facts=facts):
                    self.setUp()
                    done = self.of(self.book(rule), commission=self.said(*facts))
                    self.assertEqual((self.usable(done, "R3.by"), self.stood(done)["P4"].state), (ways, state))

    def test_the_norm_is_read_from_its_fields(self):
        """只许白底、禁道具和接哪一类委托，读配置的字段，不从名字和字句里认。"""
        value = lambda done, name: [each["value"] for item in done["files"]["usage"]["declared"]["inputs"] if item["id"] == name for each in item["values"]]
        norm = experts.NORMS["搭配专家"]
        add = lambda items, claims: claims["inputs"].extend({**truth(name, "scope", "commission")} for name in ("whiteOnly", "propBan"))
        for text in (norm.text, tuple(line.replace("纯白", "只用白色").replace("禁止", "不得出现") for line in norm.text)):
            self.setUp()
            with mock.patch.dict(experts.NORMS, {"搭配专家": replace(norm, text=text)}):
                done = self.of(self.book(add))
            self.assertEqual((value(done, "whiteOnly"), value(done, "propBan"), value(done, "briefKind")), ([True], [True], ["singleLook"]))
        self.assertIsNone(experts.WORKS.get("不做搭配的专家"))


class SeenTest(Adapted):
    """从图上看来的事实。只验怎样处理，不验看得准不准。"""

    def look(self, value, version="1", text="腰上有两处能单独调"):
        found = self.listed(("stable", "true"), ("tiers", "1"))
        found["images"] = [{"source": "花瓶照片", "version": version, "role": "product", "media_type": "image/png", "ref": "a" * 64}]
        found["things"][0]["facts"] = [{"id": "sides", "text": text, **({"value": value} if value else {}), "seen": SEEN}, {"id": "selfHold", "text": "停得住", "value": "true"}]
        return parse(Commission, found)

    def worked(self, commission):
        """看图的委托要登记图片，这里只核求值和矩阵，不走登记。"""
        from contracts.search import Material, Requirement
        from studio import pcm
        listing, material = parse(table.Inventory, {key: value for key, value in self.listing.items() if key != "unassigned"}), Material("手册", "0.9", self.listing["material"])
        asked = tuple(Requirement(item.id, item.quote, item.text, force=item.force) for item in commission.asks)
        done = pcm.work(pcm.load(self.claims), commission, asked, listing, material, "搭配专家")
        checked = table.check(done.table, listing, material, commission, asked, "搭配专家")
        self.assertEqual(checked.wrong, ())
        return checked, read(checked.matrix)

    def test_seen_unseen_and_absent_are_three_things(self):
        states = {}
        for name, value, text in (("有", "2", "腰上有两处能单独调"), ("看不出", None, "腰部被布挡住，看不出"), ("没有", "0", "已确认没有能单独调的地方")):
            _, rules = self.worked(self.look(value, text=text))
            states[name] = rules.standings["P2"].state
            self.assertEqual(rules.standings["P1"].state, "inapplicable", "叠高只有一层，和腰上看没看清无关")
        self.assertEqual(states, {"有": "open", "看不出": "unknown", "没有": "inapplicable"})

    def test_a_still_picture_is_not_said_to_prove_what_it_cannot(self):
        """手册没有写哪项关系凭什么证据，程序不替它分，只把静图认定不了什么写进要观察的问题。"""
        _, rules = self.worked(self.look("2"))
        for item in rules.relations.values():
            self.assertIn("静图认定不了动作过程、实际穿着感受和供给", item.observe)

    def test_another_picture_takes_the_old_fact_out(self):
        checked, rules = self.worked(self.look("2", version="2"))
        self.assertEqual(rules.standings["P2"].state, "unknown", "图换了版，旧的不再算，也不当成没有")
        sent = next(item for item in checked.commission.things[0].facts if item.id == "sides")
        self.assertEqual((sent.value, sent.seen.version), (None, "1"))
        self.assertIn("还没有重核", sent.text)
        # 和这张图无关的照旧。照新图重核过的，又能用。
        self.assertEqual(rules.standings["R2"], self.worked(self.look("2"))[1].standings["R2"])
        again = self.look("2", version="2")
        again = replace(again, things=(replace(again.things[0], facts=tuple(replace(item, seen=replace(item.seen, version="2")) if item.seen else item for item in again.things[0].facts)),))
        self.assertEqual(self.worked(again)[1].standings["P2"].state, "open")

    def test_the_original_order_is_kept_as_written(self):
        commission = self.look("2", version="2")
        before = digest(commission)
        self.assertEqual(self.worked(commission)[0].commission.prepared.commission_ref, before)


class WeighedTest(Adapted):
    """规则判出来，要落到具体哪一条上。"""

    def wearing(self):
        rule = mechanism("show", "摆上台面", "只有真摆在台面上的才算。", (), {"all": [{"ref": "onTable", "op": "eq", "value": True}]}, [{**truth("onTable", "show"), "source": "proposed_path"}])
        return self.book(lambda items, _: items["H1"].update(paths=["show"]), add=[rule])

    def test_four_answers_are_four(self):
        book, seen = self.wearing(), {}
        for name, facts in (("没有提出", ()), ("缺证", (("tryshow", "true"),)), ("违反", (("tryshow", "true"), ("onTable", "false"))), ("满足", (("tryshow", "true"), ("onTable", "true")))):
            self.setUp()
            done = self.of(book, commission=self.said(*facts))
            found, told = self.stood(done), next(state.text for state in parse(Matrix, done["files"]["matrix"]).dimensions[0].states if state.id == "H1")
            seen[name] = self.law(done, "rshow")["result"].partition("，")[0].partition("：")[0], found["show"].state, found["H1"].state
            self.assertEqual("这种做法" in told, name in ("缺证", "违反"), "影响要写到专家看得见的那一处")
            self.assertEqual(found["W1"].state, "open", "不用这种做法的不受影响")
            self.assertEqual([item for item in found["show"].basis if item.startswith("fact:")], [f"fact:{key}" for key, _ in facts])
        self.assertEqual(seen, {"没有提出": ("没有触发", "open", "open"), "缺证": ("待证", "unknown", "limited"), "违反": ("不成立", "inapplicable", "limited"), "满足": ("成立", "open", "open")})

    def test_may_go_ahead_is_not_the_same_as_holds(self):
        """创作者自己定的条件，路先走，成果出来再核。条件照写，不说成已经成立。"""
        found = self.stood(self.made())
        self.assertEqual(found["P1"].state, "open")
        self.assertIn("底下放得稳", found["P1"].needs)
        sure = self.stood(self.made(commission=self.listed(("stable", "true"), ("tiers", "2"))))
        self.assertIsNone(sure["P1"].needs)

    def test_a_limit_is_lifted_or_kept_by_its_own_rule(self):
        """一项临时限定值不值得留，由手册里管这种判断的那一条说。没必要的放开，必要的留，缺证据的也留。只动这一项。"""
        keep = mechanism("tight", "收紧值不值得", "少了它就交不出，才值得收紧。", (), {"all": [{"ref": "loss", **TRUE}, {"ref": "looser", "op": "eq", "value": False}]},
                         [{**truth(name, "tight"), "source": "authorized_decision"} for name in ("loss", "looser")], "eligibility")
        free = mechanism("habit", "惯常做法", "反复这样做、又只是习惯，才可以放开。", (), {"all": [{"ref": "again", **TRUE}, {"ref": "onlyHabit", **TRUE}]},
                         [{**truth(name, "habit"), "source": "authorized_decision"} for name in ("again", "onlyHabit")], "opportunity")
        book = self.book(add=[keep, free])
        facts = ("stable", "true"), ("tiers", "2"), ("sides", "2"), ("selfHold", "true"), ("propped", "false")

        def limits(item, lifts, rule, **given):
            return {"item": item, "change": "limit", "by": "主责", "basis": "演练", "text": f"{item} 先要有准许的支撑", "needs": ["propped"],
                    "unless": {"item": rule, "lifts": lifts, "facts": [{"id": name, "text": name, **({} if value is None else {"value": value})} for name, value in given.items()]}}
        other = {"item": "P2", "change": "limit", "by": "主责", "basis": "演练", "text": "另一项，没有写什么时候放开", "needs": ["propped"]}
        for name, change, lifted in (
                ("少了它就交不出", limits("P1", "fails", "tight", loss="true", looser="false"), False), ("放宽也做得到", limits("P1", "fails", "tight", loss="false", looser="true"), True),
                ("缺证据", limits("P1", "fails", "tight", loss="false", looser=None), True), ("一样都没有核", limits("P1", "fails", "tight", loss=None, looser=None), False),
                ("只是习惯", limits("P1", "holds", "habit", again="true", onlyHabit="true"), True), ("来自用户", limits("P1", "holds", "habit", again="true", onlyHabit="false"), False)):
            with self.subTest(name):
                self.setUp()
                done = self.of(book, commission=self.listed(*facts), adjust=[change, other])
                self.assertEqual(self.usable(done, "R1.by"), ["P1", "other"] if lifted else ["other"])
                self.assertTrue(any(("已放开" if lifted else "照旧限定") in line for line in done["notices"]))
        # 放开的只是临时限定。用户自己不许的，照旧不许。
        self.setUp()
        refused = self.listed(*facts)
        refused["asks"].append({"id": "R8", "quote": "陶瓶不能换", "text": "不叠高", "force": "forbid", "states": [{"dimension": "R1", "state": "P1"}]})
        self.assertNotIn("P1", self.usable(self.of(book, commission=refused, adjust=[limits("P1", "fails", "tight", loss="false", looser="true")]), "R1.by"))


class HandedTest(Adapted):
    """交到规划手里：总数不变、只错一条，也要看得出；读到的身份真的管用。"""

    def changed(self, done, name, **to):
        made = parse(Matrix, done["files"]["matrix"])
        return replace(made, standings=tuple(replace(item, **to) if item.id == name else item for item in made.standings))

    def test_planning_goes_by_what_it_reads(self):
        done = self.made()
        self.assertEqual([item.id for item in self.rules(done).directions], ["R1", "R2", "R3", "R4"])
        shut = read(self.changed(done, "R2", state="unknown", why="还缺依据"))
        self.assertEqual([item.id for item in shut.directions], ["R1", "R3", "R4"])
        self.assertTrue(any("还缺依据" in item.reason for item in shut.isolated))
        barred = read(self.changed(done, "P1", state="inapplicable", why="事实不满足"))
        self.assertIn("事实不满足", barred.rules.broken({("R1.by", "P1")}))
        self.assertIsNone(barred.rules.broken({("R1.by", "P2")}))

    def test_one_wrong_part_is_found_though_the_count_is_right(self):
        done = self.made()
        made = parse(Matrix, done["files"]["matrix"])
        usage = parse(table.Table, done["files"]["usage"]["table"])
        listing, material = parse(table.Inventory, {key: value for key, value in self.listing.items() if key != "unassigned"}), made.material
        self.assertEqual(table._stood(usage, listing, material), [])
        swap = lambda **to: replace(usage, standings=tuple(replace(item, **to) if item.id == "P1" else item for item in usage.standings))
        self.assertTrue(table._stood(swap(purposes=("free",)), listing, material), "许可里没有自主")
        self.assertTrue(table._stood(swap(state="unknown"), listing, material), "没有写为什么")
        self.assertTrue(table._stood(replace(usage, standings=usage.standings[1:]), listing, material), "漏写一条")
        self.assertTrue(table._stood(replace(usage, standings=(*usage.standings[:-1], usage.standings[0])), listing, material), "总数不变，重了一条、少了一条")

    def test_an_older_matrix_is_read_as_unrecorded(self):
        made = parse(Matrix, self.made()["files"]["matrix"])
        old = {key: value for key, value in dump(made).items() if key != "standings"}
        found = read(parse(Matrix, old))
        self.assertIsNone(found.standings, "以前没有写的，不替它编")
        self.assertEqual([item.id for item in found.directions], ["R1", "R2", "R3", "R4"])

    def test_the_creator_is_not_handed_the_whole_ledger(self):
        done = self.made()
        rules = self.rules(done)
        from cie import tasks
        texts = ["\n".join(rules.brief(item)) for item in tasks.propose(rules)] if hasattr(tasks, "propose") and tasks.propose.__code__.co_argcount == 1 else ["\n".join(text for text in self.received(done, "r")[1])]
        self.assertFalse(any("purposes" in text or "permits" in text for text in texts))


class BrokenTest(Adapted):
    """坏一处只停一处。说不清影响到哪里的才整份不收。"""

    def broken(self, change, **options):
        claims = copy.deepcopy(self.claims)
        change({item["id"]: item for item in claims["items"]}, {item["id"]: item for item in claims["rules"]}, claims)
        return self.adapt(claims=claims, **options)

    def test_only_what_is_broken_and_what_rests_on_it_stops(self):
        for name, change, off, ways in (
                ("原文不是同一段", lambda items, rules, _: items["P1"].update(quoteSha256="0" * 64), {"P1"}, ["R1", "R2", "R3", "R4"]),
                ("多了不认识的栏", lambda items, rules, _: items["S1"].update(新栏=1), {"S1"}, ["R1", "R2", "R3", "R4"]),
                ("不认识的种类", lambda items, rules, _: items["A1"].update(kind="新种类"), {"A1"}, ["R1", "R2", "R3", "R4"]),
                ("没有声明", lambda items, rules, made: made["items"].remove(items["A1"]), {"A1"}, ["R1", "R2", "R3", "R4"]),
                ("规则的依据断了", lambda items, rules, _: rules["rP1"]["basis"].append("没有这条"), {"P1"}, ["R1", "R2", "R3", "R4"]),
                ("要一起动的坏了", lambda items, rules, _: items["T1"].update(quoteSha256="0" * 64), {"T1", "P3"}, ["R1", "R2", "R3", "R4"]),
                ("整项关系坏了", lambda items, rules, _: items["R2"].update(quoteSha256="0" * 64), {"R2"}, ["R1", "R3", "R4"])):
            with self.subTest(name):
                done = self.broken(change)
                self.assertEqual(done["status"], "OK", done.get("reasons"))
                found = self.stood(done)
                self.assertEqual({key for key, item in found.items() if "停用" in (item.why or "")}, off)
                self.assertEqual({found[key].state for key in off}, {"unknown"})
                self.assertEqual(self.ways(done), ways)
                if name == "要一起动的坏了":
                    self.assertTrue(any("另找一种能改变" in use["text"] for way in done["files"]["matrix"]["search_directions"] if way["id"] == "R2" for use in way["operators"]), "列出的手段停了，这一项仍叫创作者另找")
                self.assertTrue(all(any(f"{key}　" in line for line in done["notices"]) for key in off), "停了哪几条要告诉人")

    def test_a_broken_reference_only_loses_the_reference(self):
        done = self.broken(lambda items, rules, _: items["S1"]["related"].append("没有这条"))
        self.assertEqual({key: item.state for key, item in self.stood(done).items()}, {key: item.state for key, item in self.stood(self.made()).items()})
        self.assertTrue(any("只去掉这一处引用" in line for line in done["notices"]))

    def test_a_condition_that_cannot_be_read_is_not_known(self):
        """两边分别调：自己停得住或有支撑，一样就行。其中一样读不懂，另一样满足的照走。都要满足的读不懂，就是待证。"""
        facts = ("sides", "2"), ("propped", "true"), ("stable", "true"), ("tiers", "2")
        either = self.broken(lambda items, rules, _: rules["rP2"]["requires"]["all"][1]["any"][0].update(op="like"), commission=self.listed(*facts))
        self.assertIn("P2", self.usable(either, "R1.by"))
        both = self.broken(lambda items, rules, _: rules["rP1"]["requires"]["all"][0].update(op="like"), commission=self.listed(*facts))
        self.assertEqual((self.usable(both, "R1.by"), self.stood(both)["P1"].state), (["P2", "other"], "unknown"))

    def test_what_cannot_be_placed_stops_it_all(self):
        for name, change in (
                ("版本不同", lambda items, rules, made: made.update(version="0.8")), ("不是这份原文的", lambda items, rules, made: made.update(material="0" * 64)),
                ("编号重复", lambda items, rules, made: made["items"].append(items["S1"])), ("读不出是哪一条", lambda items, rules, _: items["S1"].update(id=3)),
                ("关系一项不剩", lambda items, rules, _: [items[key].update(quoteSha256="0" * 64) for key in ("R1", "R2", "R3", "R4")])):
            with self.subTest(name):
                try:
                    done = self.broken(change)
                except ContractError:
                    continue
                self.assertNotEqual(done["status"], "OK")
                self.assertFalse(done.get("files"))

    def test_waiting_for_a_word_keeps_the_standing_and_comes_back(self):
        plain = self.made()
        wait = [{"item": "R2", "change": "hold", "by": "工程方", "basis": "手册没有写明", "text": "一件东西能不能算"}]
        done = self.made(adjust=wait)
        found = self.stood(done)["R2"]
        self.assertEqual((self.ways(done), found.state, found.permits), (["R1", "R3", "R4"], "unknown", self.stood(plain)["R2"].permits))
        self.assertIn("等专业方确认", found.why)
        # 手段自己判成什么样，不因为整项在等就抹掉。撤掉哪一项，只恢复哪一项。
        self.assertEqual(self.stood(done)["P3"].state, self.stood(plain)["P3"].state)
        both = self.made(adjust=[*wait, {**wait[0], "item": "R3"}])
        self.assertEqual((self.ways(both), self.ways(self.made(adjust=[{**wait[0], "item": "R3"}]))), (["R1", "R4"], ["R1", "R2", "R4"]))
        self.assertEqual(self.stood(self.made()), self.stood(plain))


class BareTest(Adapted):
    """没有专业声明，也照样交代每一条。"""

    def test_without_claims_the_gap_is_told(self):
        made = table.Table((table.Use("A", "open"), table.Use("B", "unclear", "说不清")), (), (), (), (), ())
        from contracts.search import Material
        found = {item.id: item for item in table.standing(made, Material("资料", "1", "x"))}
        self.assertEqual((found["A"].state, found["B"].state, found["A"].kind, found["A"].permits), ("open", "unknown", None, ()))


del Adapted, ExchangeCase
