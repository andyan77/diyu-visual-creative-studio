"""约定几个实质不同的，就按实质不同的数。已确认可以互换的只算一个，说不清的不报交齐。写出的每一步都照原文执行一遍。"""

import itertools
import random
import re
import unittest
from types import SimpleNamespace

import cie
from casting import CastingCase
from packing import PackingCase, Scribe

from contracts.codec import dump, parse
from contracts.review import Interchange
from contracts.search import Commission, Question
from studio import table
from studio.apart import Apart, Swaps, recount
from studio.desk import Desk

HOME, ACTIVE = {"relation": "scene", "effect": "home"}, {"relation": "cast", "effect": "active"}


class DistinctCase(CastingCase):
    """effects 是主责把哪个场景的图认成了哪一类作用，swaps 是哪两版能不能互换。"""

    def setUp(self):
        super().setUp()
        self.effects, self.swaps, real = {"street": "home"}, {}, self.lead

        def lead(question):
            given = real(question)
            if question.kind == "observation":
                given["effects"]["scene"] = self.effects.get(given["effects"]["scene"], given["effects"]["scene"])
            if question.kind == "interchange":
                given["answer"] = self.swaps.get(frozenset(map(self.scheme, question.materials[-2:])), "rejected")
            return given
        self.lead = lead

    def agree(self, wanted=(), **changes):
        self.commission = {**{name: value for name, value in self.commission.items() if name != "wanted"}, "wanted": list(wanted), **changes}

    def third(self, **changes):
        """第三项任务做出来的也算家里的场景，并且拍得到人物。"""
        self.effects["studio"] = "home"
        use = next(use for use in self.matrix["search_directions"][0]["operators"] if use["op"] == "Reframe")
        use.update({"links": ["cast"], "fills": [HOME], **changes})

    def follow(self, step, run_id="r2", parent="r1"):
        """照写出的那一步接续，一字不加。"""
        self.assertIn("用 extend", step)
        kept = re.findall(r"--candidate (\S+)", step)
        return self.extend(run_id, parent, candidates=kept or None, fill=[dict(zip(("relation", "effect"), item.split("="))) for item in re.findall(r"--fill (\S+)", step)])

    def everywhere(self, done, run_id="r1"):
        """清单、query、resume 和网页说的都一样。"""
        for told in (self.now.query(run_id), self.now.resume(run_id), Desk(self.now, run_id, stand_in=True).state({})):
            self.assertEqual({name: told.get(name) for name in ("complete", "fulfilled", "lacking")}, {name: done.get(name) for name in ("complete", "fulfilled", "lacking")})


class SharedTest(DistinctCase):
    """委托只要三份、两种场景和两种神态都要有，准许同一份兼证：三份就能交齐。只改一个条件，结论跟着变。"""

    def three(self, shared=True, **changes):
        """三份：家里安静、街上走动、棚里安静。四项约定作用里，一份可以同时做到场景和神态。"""
        self.effects = {}
        ways = self.matrix["search_directions"][0]
        ways["operators"] = ways["operators"][:4]
        for use in ways["operators"]:
            use["links"] = ["cast"]
        ways["operators"][3]["fills"].append(ACTIVE)
        self.agree([{**want, **({"shared": True} if shared else {})} for want in (
            HOME, {"relation": "scene", "effect": "street"}, {"relation": "cast", "effect": "calm"}, ACTIVE)],
            distinct=3, opportunities=3, required=[{"direction": "scene_play", "operator": name} for name in ("Vary", "Invert", "Reframe")], **changes)
        real = self.lead

        def lead(question):
            given = real(question)
            if question.kind == "observation":
                given["effects"]["cast"] = self.moods.get(self.scheme(question.subject), "calm")
            return given
        self.lead, self.moods = lead, {"street": "active"}

    def test_three_that_prove_all_four_between_them_are_enough(self):
        self.three()
        done = self.begin()
        self.assertEqual((len(done["list"]), done["fulfilled"], [item["short"] for item in done["due"]]), (3, True, [0] * 4), done.get("lacking"))
        self.assertTrue(all(item["shared"] for item in done["due"]))
        self.everywhere(done)

    def test_the_same_three_fall_one_short_when_each_needs_its_own(self):
        """只把准许兼证拿掉：同样三份缺一份，补上才齐。各处说的一样，也不多派。"""
        self.three(shared=False)
        done = self.begin()
        self.assertEqual((done["fulfilled"], sum(item["short"] for item in done["due"])), (False, 1))
        self.everywhere(done)
        lack, = done["lacking"]
        self.moods |= {"stage": "active", "field": "active"}
        self.assertEqual(self.follow(lack["next"].partition("，或改补")[0])["status"], "OK", lack["next"])
        done = self.now.deliver("r2")
        self.assertEqual((done["fulfilled"], self.got(use="idea")), (True, 4), done.get("lacking"))

    def test_one_that_must_stand_alone_is_not_counted_again(self):
        """街上或走动改成独占，能做到这两样的只有街上那一份：缺一份，各处说的一样，写明它已经抵了哪一项。另有一份也走动，就重新分开，不缺。"""
        for alone, spare in ((1, False), (3, False), (1, True), (3, True)):
            for turned in (False, True):
                with self.subTest(alone=alone, spare=spare, turned=turned):
                    self.setUp()
                    self.three()
                    self.commission["wanted"][alone]["shared"] = False
                    if turned:
                        self.commission["wanted"].reverse()
                    if spare:
                        self.moods["studio"] = "active"
                    done = self.begin()
                    self.assertEqual((done["amounts"]["distinct"], done["fulfilled"], sum(item["short"] for item in done["due"])), (3, spare, 0 if spare else 1))
                    self.everywhere(done)
                    if not spare:
                        lack, = done["lacking"]
                        self.assertIn(f"{self.of('street')} 也做到了这一类，但已经抵了", lack["why"])

    def test_filling_what_must_stand_alone_makes_it_whole(self):
        """缺口写了两种补法，照哪一种补一份都齐了。补来的没有做到，就照旧报缺，不说它抵了自己。"""
        for step, made, whole in ((0, {"effects": "street"}, True), (1, {"moods": "active"}, True), (0, {"moods": "active"}, False), (0, {}, False)):
            with self.subTest(step=step, made=made):
                self.setUp()
                self.three()
                self.commission["wanted"][1]["shared"] = False
                lack, = self.begin()["lacking"]
                # 街头那项任务再做一次，交回另一份方案，图里也是街头。
                self.replies["放到街头"] = self.replies["把场景换成舞台"]
                for name, effect in made.items():
                    getattr(self, name).update(dict.fromkeys(("stage", "field"), effect))
                self.assertEqual(self.follow(f"用 extend {lack['next'].split('，或改补 ')[step].partition('（')[0]}")["status"], "OK", lack["next"])
                done = self.now.deliver("r2")
                self.assertEqual((done["fulfilled"], self.got(use="idea")), (whole, 4), done.get("lacking"))
                for item in done.get("lacking", ()):
                    self.assertNotIn("已经抵了“场景在街头”", item["why"])

    def test_enough_schemes_do_not_hide_a_missing_use(self):
        """份数够、彼此也不同，只是没有一份走动的：照样报缺那一项。"""
        self.three()
        self.moods = {}
        done = self.begin()
        self.assertEqual((done["amounts"]["distinct"], done["fulfilled"]), (3, False))
        self.assertEqual([item["what"].partition("（")[2] for item in done["lacking"]], ["cast=active）"])
        self.everywhere(done)

    def test_three_that_can_replace_each_other_do_not_count_as_three(self):
        """四项作用都证得出，其中两份却可以互换：约定的三个不同的还缺一个。"""
        self.three()
        self.effects, self.swaps[frozenset(("home", "studio"))] = {"studio": "home"}, "confirmed"
        done = self.begin()
        self.assertEqual(([item["short"] for item in done["due"]], done["fulfilled"], [item["kind"] for item in done["lacking"]]), ([0] * 4, False, ["distinct"]))
        self.everywhere(done)


class DistinctTest(DistinctCase):
    def test_two_that_can_replace_each_other_are_one(self):
        self.agree(distinct=2)
        self.swaps[frozenset(("home", "street"))] = "confirmed"
        done = self.begin()
        self.assertEqual((done["complete"], done["fulfilled"], done["amounts"]["distinct"]), (True, False, 1))
        lack, = done["lacking"]
        self.assertEqual((lack["kind"], lack["count"], lack["short"]), ("distinct", 2, 1))
        self.assertIn("已确认可以互换，只算一个", lack["why"])
        self.assertIn("约定要至少 2 个实质不同的合格方案", " ".join(done["notices"]))
        self.everywhere(done)
        self.assertEqual(self.follow(lack["next"])["status"], "OK")
        filled = self.now.deliver("r2")
        self.assertEqual((filled["complete"], filled["fulfilled"], "lacking" in filled), (True, True, False), "带来的也算数")
        self.assertEqual(self.got(use="idea"), 3, "带来的不重新出，只多做一份")
        self.everywhere(filled, "r2")

    def test_two_that_are_different_are_two(self):
        self.agree(distinct=2)
        done = self.begin()
        self.assertEqual((done["fulfilled"], done["amounts"]["distinct"]), (True, 2), "主责判定不能互换")
        self.everywhere(done)

    def test_what_nobody_can_tell_is_not_called_delivered(self):
        """说不清能不能互换：不报交齐，也不写成还差一个。照写的那一步更正判断之后才算。"""
        self.agree(distinct=2)
        self.swaps[frozenset(("home", "street"))] = "unknown"
        done = self.begin()
        self.assertEqual((done["complete"], done["fulfilled"], done["amounts"]["distinct"]), (True, False, None))
        lack, = done["lacking"]
        self.assertNotIn("short", lack)
        self.assertIn("说不清", lack["why"])
        self.everywhere(done)
        self.assertIn("deliver --reviews 更正互换判断", lack["next"])
        before = [self.now.harness.recorded("r1", "interchange")[key] for key in re.findall(r"Q-\w+", lack["next"])]
        for answer, met in (("rejected", True), ("confirmed", False)):
            again = self.now.deliver("r1", None, {"schema": "reviews/1", "interchanges": [dump(parse(Interchange, {**item, "answer": answer})) for item in before]})
            self.assertEqual(again["fulfilled"], met)
        self.assertEqual(again["lacking"][0]["short"], 1)

    def test_an_unanswered_pair_says_who_must_answer(self):
        """还没有问过能不能互换的，先写明去答，答完就清楚。"""
        self.agree(distinct=2)
        self.studio()
        self.ok(self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True))
        ran = self.now.query("r1")
        self.assertEqual((ran["complete"], ran["fulfilled"]), (True, False))
        self.assertIn("先执行 deliver", next(item["next"] for item in ran["lacking"] if item["kind"] == "distinct"))
        self.studio(ask=None)
        half = self.now.deliver("r1")
        while others := [need for need in half["needs"] if need["kind"] not in ("interchange", "ranking")]:
            given = {}
            for need in others:
                given.setdefault(f"{need['kind']}s", []).append(self.lead(parse(Question, self.now.harness.recorded("r1", "question")[need["question_id"]])))
            half = self.now.deliver("r1", None, {"schema": "reviews/1", **given})
        self.assertEqual((half["status"], half["fulfilled"]), ("NEEDS", False))
        self.assertIn("执行 deliver，答完", half["lacking"][0]["next"])
        self.assertNotIn("short", half["lacking"][0])
        self.assertTrue(self.answer("r1")["fulfilled"])

    def test_fewer_chances_than_agreed_is_told_before_sending(self):
        self.agree(distinct=3)
        self.studio()
        planned = self.now.run("r1", self.commission, self.matrix, self.grant, paths=self.paths, rehearse=True, dispatch=False)
        self.assertEqual((len(planned["plan"]["rows"]), planned["fulfilled"], self.got()), (2, False, 0), "不自动加机会，也没有派发")
        self.assertIn("这次计划全部做完也最多 2 个", next(item["why"] for item in planned["lacking"] if item["kind"] == "distinct"))


class MinorTest(DistinctCase):
    """两份场景相同，只有人物神态不同。委托说了只在哪几项上不同不算，差在那上面的就由主责判断，不凭作用不同直接算两个。"""

    def two(self, minor, answer=None):
        self.agree(distinct=2, prepared={"commission_ref": "x", "requirements": [{"id": "R1", "quote": "只换神态不算不同", "text": "只换神态不算不同", "minor": minor}]})
        for use in self.matrix["search_directions"][0]["operators"]:
            use["links"] = ["cast"]
        real = self.lead

        def lead(question):
            given = real(question)
            if question.kind == "observation":
                given["effects"]["cast"] = "active" if self.scheme(question.subject) == "street" else "calm"
            if question.kind == "interchange":
                self.told = question.text
            return given
        self.lead, self.told = lead, ""
        if answer:
            self.swaps[frozenset(("home", "street"))] = answer
        done = self.begin()
        self.everywhere(done)
        return done["fulfilled"], done["amounts"]["distinct"]

    def test_a_difference_that_does_not_count_is_put_to_the_lead(self):
        self.assertEqual(self.two(["cast"], "confirmed"), (False, 1), "能互换，只算一个")
        self.assertIn("只在 cast 上不同", self.told)

    def test_the_lead_may_still_find_them_different(self):
        """同属一类也可能是两套不同的做法，不因为分类粗就否掉。"""
        self.assertEqual(self.two(["cast"], "rejected"), (True, 2))

    def test_not_told_is_not_counted(self):
        self.assertEqual(self.two(["cast"], "unknown"), (False, None))

    def test_without_such_words_any_difference_counts(self):
        """只说要不同、没有说怎样才算：作用确证不同就是不同，不再问。"""
        self.assertEqual(self.two([]), (True, 2))
        self.assertEqual(self.told, "")


class SameEffectTest(DistinctCase):
    """约定同一类作用要两个以上的，也按实质不同的数。"""

    def test_two_of_one_kind_must_differ(self):
        """名下两份可以互换：还差一个。已经够数的作用接续时不会再补，所以写出的那一步只带一份去。"""
        self.agree([{**HOME, "count": 2}], required=self.commission["required"][:1])
        self.swaps[frozenset(("home", "street"))] = "confirmed"
        ways, self.matrix["search_directions"][0]["operators"] = self.matrix["search_directions"][0]["operators"], self.matrix["search_directions"][0]["operators"][:2]
        done = self.begin()
        self.assertEqual((done["complete"], done["fulfilled"], [item["short"] for item in done["due"]]), (True, False, [1]))
        lack, = done["lacking"]
        self.assertEqual((lack["kind"], lack["short"]), ("wanted", 1))
        self.assertIn("现在合格且实质不同的有 1 个，还缺 1 个", " ".join(done["notices"]))
        self.everywhere(done)
        self.assertEqual(self.extend("r9", fill=[HOME])["status"], "INVALID_INPUT", "两份都带着，补不了")
        self.matrix["search_directions"][0]["operators"] = ways
        self.third()
        self.assertEqual(len(re.findall("--candidate", lack["next"])), 1)
        self.assertEqual(self.extend("r2", fill=[HOME], candidates=re.findall(r"--candidate (\S+)", lack["next"]), matrix=self.matrix)["status"], "OK")
        filled = self.now.deliver("r2")
        self.assertTrue(filled["fulfilled"], filled.get("lacking"))

    def test_what_must_be_done_is_never_dropped_to_make_room(self):
        """互换的两份各是一项必保任务唯一的方案：少带一份就丢了必保，所以不写那一步，写明接续补不了。"""
        self.agree([{**HOME, "count": 2}])
        self.swaps[frozenset(("home", "street"))] = "confirmed"
        lack, = self.begin()["lacking"]
        self.assertEqual((lack["short"], lack["next"]), (1, "接续补不了，另开一次运行，把 opportunities 写大"))

    def test_all_that_qualify_are_counted(self):
        """三份里有两份可以互换，另一份不同：两个凑得齐，不因为名下恰好是那一对就报缺。"""
        for pair in (("home", "street"), ("home", "studio"), ("street", "studio")):
            with self.subTest(pair):
                self.setUp()
                self.agree([{**HOME, "count": 2}], opportunities=3)
                self.third()
                self.matrix["search_directions"][0]["operators"] = self.matrix["search_directions"][0]["operators"][:3]
                self.swaps[frozenset(pair)] = "confirmed"
                done = self.begin()
                self.assertEqual((done["fulfilled"], done["amounts"]["distinct"]), (True, 2), done.get("lacking"))

    def test_what_was_never_seen_can_be_replaced(self):
        """有一份的人物没有拍到，说不清与另一份同不同，也没有图可核：写明另补一份的那一步，照做走得通。"""
        self.agree([{**HOME, "count": 2}], opportunities=3)
        self.third(links=[])
        self.matrix["search_directions"][0]["operators"] = self.matrix["search_directions"][0]["operators"][:3]
        self.verdicts["street"] = "rejected"
        done = self.begin()
        lack, = done["lacking"]
        self.assertEqual((done["fulfilled"], "short" in lack, "核不清的另补一份" in lack["next"]), (False, False, True))
        self.assertEqual(self.follow(lack["next"])["status"], "OK")

    def test_unclear_ones_of_one_kind(self):
        self.agree([{**HOME, "count": 2}])
        self.swaps[frozenset(("home", "street"))] = "unknown"
        done = self.begin()
        self.assertEqual((done["fulfilled"], done["due"][0]["short"], "short" in done["lacking"][0]), (False, 0, False))
        self.assertIn("说不清", done["lacking"][0]["why"])
        self.everywhere(done)


class WordsTest(PackingCase):
    """prepare 只取原话里的数目，读法不一致的不采用。"""

    ASKED = "给出三套明显不同的装法"

    def setUp(self):
        super().setUp()
        self.commission["text"] += self.ASKED + "。"

    def listed(self, distinct, quote=ASKED, rule=None):
        def change(found):
            found["requirements"].append({"quote": quote, "text": "装法要有几套明显不同的", **({"distinct": distinct} if distinct else {}), **({"rule": rule} if rule else {})})
        return self.changed("requirements", change)

    def placed(self, **fate):
        """这一条是第几号，由原话的先后定。"""
        def change(found):
            found["requirements"].append({"id": "R5", **fate})
        return self.changed("usage", change)

    def test_the_number_comes_from_the_words(self):
        Scribe.script["requirements"], Scribe.script["usage"] = [self.listed(3, rule="least")], [self.placed()]
        done = self.made()
        commission = done["files"]["commission"]
        self.assertEqual((commission["distinct"], commission.get("opportunities")), (3, self.commission.get("opportunities")), "机会数不因此改变")
        self.assertEqual([(item["quote"], item["distinct"]) for item in commission["prepared"]["requirements"] if "distinct" in item], [(self.ASKED, 3)])
        self.assertIn("约定至少 3 个明显不同的方案", next(text for name, text in Scribe.asked if name == "usage"))
        self.assertNotIn("最多做到", str(done["notices"]))
        self.assertFalse(self.go(done)["fulfilled"])

    def test_how_the_number_counts_decides_how_many_are_planned(self):
        """原话里的数目怎么算，两次读得一样，就由它推算安排几次。改了数，计划就跟着变。"""
        for words, number, rule, rows in (("恰好交六套明显不同的装法", 6, "exact", 6), ("给我 10 套明显不同的装法", 10, "about", 10), ("最多两套明显不同的装法", 2, "most", 2)):
            with self.subTest(words):
                self.setUp()
                self.commission["text"] = self.commission["text"].replace(self.ASKED, words)
                self.commission.pop("opportunities", None)
                Scribe.script["requirements"], Scribe.script["usage"] = [self.listed(number, words, rule)], [self.placed()]
                done = self.made()
                commission = done["files"]["commission"]
                self.assertEqual(commission["goal"], {"count": number, "rule": rule, "quote": words})
                self.assertEqual(commission.get("distinct"), number if rule in ("exact", "least") else None, "只说了一个数目的是近似目标，不是至少")
                self.assertIn(f"定为 {rows} 次", done["estimate"])

    def test_more_than_there_are_is_told_before_anything_goes_out(self):
        """资料里做得成的不同做法只有 13 种，要 24 套：规划阶段就写明最多几套、差几套，不拿同一种换个说法凑。"""
        words = "给我 24 套明显不同的装法"
        self.commission["text"] = self.commission["text"].replace(self.ASKED, words)
        Scribe.script["requirements"], Scribe.script["usage"] = [self.listed(24, words, "about")], [self.placed()]
        done = self.adapt()
        self.assertEqual(done["status"], "GAP")
        self.assertIn("最多凑得出 14 套，差 10 套：可行的不同命题一共 13 个，另有开放发现 1 项", done["reasons"][0])
        self.assertNotIn("opportunities 写大", str(done["notices"]))

    def test_two_readings_of_how_it_counts_do_not_decide(self):
        Scribe.script["requirements"], Scribe.script["usage"] = [self.listed(3, rule="exact"), self.listed(3, rule="least")], [self.placed()]
        done = self.made()
        self.assertEqual((done["files"]["commission"]["distinct"], "goal" in done["files"]["commission"]), (3, False))
        self.assertIn("两次读法不一致，先按至少核", str(done["notices"]))

    def test_numbers_are_read_as_people_write_them(self):
        for text, number in (("给我 1,000 套", 1000), ("一千套", 1000), ("一千零五十套", 1050), ("两万套", 20000), ("2 千套", 2000), ("二十三套", 23), ("十二套", 12), ("一百二十套", 120)):
            self.assertIn(number, table.numbers(text), text)
        self.assertEqual(table.numbers("一百二"), set(), "说不清是一百二十还是一百零二，不猜")

    def test_a_number_not_in_the_words_is_sent_back(self):
        Scribe.script["requirements"], Scribe.script["usage"] = [self.listed(4, rule="least"), self.listed(3, rule="least")], [self.placed()]
        self.assertEqual(self.made()["files"]["commission"]["distinct"], 3)
        self.assertIn("里没有写要 4 个", str(Scribe.asked))

    def test_only_one_reading_is_not_used(self):
        Scribe.script["requirements"], Scribe.script["usage"] = [self.listed(3), self.listed(None)], [self.placed(open="装法几套")]
        done = self.made()
        self.assertNotIn("distinct", done["files"]["commission"])
        self.assertIn("两次读法不一致，没有采用。请在委托写明 distinct", str(done["notices"]))

    def test_nothing_said_nothing_written(self):
        self.commission["text"] = self.commission["text"].replace(self.ASKED + "。", "")
        self.assertNotIn("distinct", str(self.made()["files"]["commission"]))
        self.assertNotIn("distinct", dump(parse(Commission, self.commission)))

    def test_what_the_user_wrote_stands_and_the_shortage_is_told(self):
        self.commission["distinct"] = 9
        Scribe.script["requirements"], Scribe.script["usage"] = [self.listed(3)], [self.placed()]
        done = self.made()
        self.assertEqual(done["files"]["commission"]["distinct"], 9)
        self.assertIn("委托约定至少 9 个明显不同的方案，这次计划最多做到 4 个，不会自动加机会", str(done["notices"]))


class WitnessTest(unittest.TestCase):
    """报告写明由哪几份作证，就是照着能同时成立的那几份。独立复核阻断②。"""

    def told(self, did, swap=(), vague=(), whole=False, wanted=(("甲", 2), ("乙", 1))):
        """did 是每一份做到了哪几类，swap 和 vague 是可以互换、说不清的几对。先照不看互换的分法写，再核。"""
        found = Apart((), (), Swaps({}, {}, frozenset()))
        found.names = sorted(did)
        for kind, pairs in (("swap", swap), ("vague", vague)):
            setattr(found, kind, {name: {other for pair in pairs if name in pair for other in pair} - {name} for name in did})
        state = SimpleNamespace(features={name: SimpleNamespace(traits={each: SimpleNamespace(effect=each, level="confirmed") for each in made}) for name, made in did.items()})
        due = [{"relation": name, "effect": name, "count": count, "have": [], "short": 0} for name, count in wanted]
        for item, mine in zip(due, cie.allot([cie.Need(item["count"], [name for name in did if item["effect"] in did[name]]) for item in due]).given):
            item.update(have=mine, short=item["count"] - len(mine))
        return due, recount(due, found, state, whole), found

    def right(self, due, found, did, doubt=False):
        """照报告写明的几份代回去：都做得到，一份只抵一项，同一项里没有可以互换的。"""
        named = [name for item in due for name in item["have"]]
        self.assertEqual(len(named), len(set(named)))
        for item in due:
            self.assertTrue(all(item["effect"] in did[name] for name in item["have"]))
            self.assertEqual(item["short"], item["count"] - len(item["have"]))
            self.assertFalse([pair for pair in itertools.combinations(item["have"], 2) if pair[1] in found.swap[pair[0]] or not doubt and pair[1] in found.vague[pair[0]]])

    def test_the_schemes_named_are_the_ones_that_hold_together(self):
        """甲要两份、乙要一份，A、B 可以互换。份数没有变，作证的要从 A、B 换成 A、C，乙改由 D 抵。写的次序怎样换都一样。"""
        did = {"A": ["甲"], "B": ["甲"], "C": ["甲", "乙"], "D": ["乙"]}
        for whole in (False, True):
            for wanted in ((("甲", 2), ("乙", 1)), (("乙", 1), ("甲", 2))):
                with self.subTest(whole=whole, wanted=wanted):
                    due, group, found = self.told(did, [("A", "B")], whole=whole, wanted=wanted)
                    self.right(due, found, did)
                    self.assertEqual([item["short"] for item in due], [0, 0])
                    self.assertEqual({item["effect"]: item["have"][-1] for item in due}, {"甲": "C", "乙": "D"})
                    if whole:
                        self.assertEqual(group, {"candidates": sorted(name for item in due for name in item["have"]), "apart": True})

    def test_nothing_changes_when_nothing_can_be_swapped(self):
        due, group, found = self.told({"A": ["甲"], "B": ["甲"], "C": ["乙"]})
        self.right(due, found, {"A": ["甲"], "B": ["甲"], "C": ["乙"]})
        self.assertEqual(([item["have"] for item in due], group), ([["A", "B"], ["C"]], None))

    def test_a_swap_that_leaves_too_few_is_told_with_its_reason(self):
        did = {"A": ["甲"], "B": ["甲"], "D": ["乙"]}
        due, _, found = self.told(did, [("A", "B")])
        self.right(due, found, did)
        self.assertEqual((due[0]["short"], due[0]["same"]), (1, [["A", "B"]]))
        due, _, found = self.told(did, vague=[("A", "B")])
        self.right(due, found, did, doubt=True)
        self.assertEqual((due[0]["short"], due[0]["unclear"]), (0, [["A", "B"]]))

    def test_two_neighbours_of_one_scheme_are_not_the_same_scheme(self):
        """A 与 B、B 与 C 可以互换，A 与 C 确实不同：是两份。只有 A 与 C 也可以互换才是一份，说不清就是一到两份。"""
        pairs = [("A", "B"), ("B", "C")]
        for more, vague, least, most, groups in (((), (), 2, 2, [["A", "B"], ["B", "C"]]), ((("A", "C"),), (), 1, 1, [["A", "B", "C"]]), ((), (("A", "C"),), 1, 2, [["A", "B"], ["B", "C"]])):
            with self.subTest(more=more, vague=vague):
                _, _, found = self.told(dict.fromkeys("ABC", ["甲"]), [*pairs, *more], vague, wanted=(("甲", 1),))
                self.assertEqual((len(found.least()), found.most(), found.exact(), found.same()), (least, most, least if least == most else None, groups))


if __name__ == "__main__":
    unittest.main()
