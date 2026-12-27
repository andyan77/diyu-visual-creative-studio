"""看图证据：缺图、画错、补齐、换图各影响哪些判断，可互换的一组怎样请用户确认。"""

import unittest
from unittest.mock import patch

from support import Desk, reasons, review_rules, shown, spec

from cie import advance, deliver, observe, plan
from cie.observing import premise
from contracts.review import OBSERVER

AB = {"task": ("ra", "Vary"), "effects": {"ra": "e1", "rb": "e1"}}


def rules(**changes):
    """ra 看全身即可，rb 要全身和袖口两张。label 是与关键关系无关的视图。"""
    found = {**review_rules("preview"), "views": [{"id": name, "text": f"{name} 视图"} for name in ("full", "cuff", "label")], **changes}
    for item, views in zip(found["relations"], (["full"], ["full", "cuff"])):
        item["views"] = views
    return found


class Eyes(Desk):
    """给每个候选配图。pictures：候选名 → {视图: 校验值}，issues 是重出要改正的问题，flaws 是主责看出的问题。"""

    def __init__(self, works, pictures=None, flaws=None, issues=None, matrix=None, **options):
        super().__init__(works, matrix or rules(), **options)
        self.pictures = pictures if pictures is not None else {name: {"full": f"{name}全", "cuff": f"{name}袖"} for name in works}
        self.flaws, self.issues, self.confirms = flaws or {}, issues or {}, []

    def previews(self):
        return [
            {"candidate": name, "view": view, "source": f"preview:{name}/{view}", "version": "1", "ref": ref, "media_type": "image/png",
             "width": 9, "height": 9, "request_id": f"R-{ref}", "visibility": "confirmed", "issue": self.issues.get((name, view))}
            for name, views in self.pictures.items() for view, ref in views.items()]

    def answer(self, question):
        if question.kind == "viewing":
            self.asked.append((question.kind, question.subject))
            return {"question_id": question.id, "by": OBSERVER, "stand_in": True, "goods": "六粒扣", "seen": {"ra": "分界在腰"}}
        found = super().answer(question)
        if question.kind == "observation":
            found["flaws"] = [{"view": view, "text": text} for (name, view), text in self.flaws.items() if name == question.subject]
        return found

    def look(self, observations=(), appraisals=(), viewings=()):
        return observe(self.spec, self.rules, self.plan.tasks, self.candidates(), observations, appraisals, viewings, self.previews())

    def observe(self):
        self.looked, self.seen, self.judged = [], [], []
        for kind, answers in (("viewing", self.looked), ("observation", self.seen), ("appraisal", self.judged)):
            answers += [self.answer(q) for q in self.look(self.seen, self.judged, self.looked).needs if q.kind == kind]
        return self.look(self.seen, self.judged, self.looked)

    def deliver(self, **policy):
        """只交有合格判断的，缺图的由 observe 另列。"""
        found = self.observe()
        assert found.status == "OK", found
        ready = {item.candidate for item in found.verdicts}
        given = [item for item in found.features if item.candidate in ready], found.verdicts
        first = deliver(self.spec, self.rules, *given, policy=policy, confirmations=self.confirms)
        answers = [(q.kind, self.answer(q)) for q in first.needs]
        return deliver(self.spec, self.rules, *given, *([a for k, a in answers if k == kind] for kind in ("interchange", "ranking")),
                       policy, self.confirms)


class EvidenceTest(unittest.TestCase):
    def test_nothing_is_judged_until_the_needed_picture_arrives(self):
        """缺必要的图时一个问题都不问，不凭文字判断或淘汰。补齐之后才参加排序。"""
        desk = Eyes({"甲": AB, "乙": AB}, {"甲": {"full": "甲全", "cuff": "甲袖"}})
        found = desk.observe()
        self.assertEqual([(gap.candidate, gap.view, gap.flaw) for gap in found.gaps], [("乙", "full", None)])
        self.assertNotIn("乙", {subject for _, subject in desk.asked})
        self.assertEqual([name for name, _ in shown(desk.deliver())], ["甲"])
        desk.pictures["乙"] = {"full": "乙全", "cuff": "乙袖"}
        self.assertEqual({name for name, _ in shown(desk.deliver())}, {"甲", "乙"})

    def test_only_the_views_of_the_task_are_required(self):
        """任务只涉及 ra 就只要全身图。没有袖口图时照常参加 ra 的排序，在 rb 里待核。"""
        desk = Eyes({"甲": AB, "乙": {**AB, "task": ("rb", "Vary")}}, {"甲": {"full": "甲全"}, "乙": {"full": "乙全"}})
        found = desk.observe()
        self.assertEqual([(gap.candidate, gap.view) for gap in found.gaps], [("乙", "cuff")])
        done = desk.deliver()
        self.assertEqual(shown(done), [("甲", [("看ra", 1, ())])])
        self.assertEqual(reasons(done)["看rb"], {"甲": "归属待核：rb 还缺合格的图（cuff）"})
        (feature,) = found.features
        self.assertEqual({key: trait.level for key, trait in feature.traits.items()}, {"ra": "confirmed", "rb": "claimed"})

    def test_independent_viewing_knows_nothing_of_the_scheme(self):
        desk = Eyes({"甲方案": {**AB, "text": "衬衫在外"}}, {"甲方案": {"full": "ab12", "cuff": "cd34"}})
        (asked,) = desk.look().needs
        self.assertEqual((asked.kind, asked.answer_by), ("viewing", OBSERVER))
        for secret in ("甲方案", "衬衫在外", "ra 的 e1", "ra 变化", "委托"):
            self.assertNotIn(secret, asked.text + asked.subject)
        self.assertEqual(asked.materials[1:3], ("ab12", "cd34"))
        wrong = {**desk.answer(asked), "by": "主责"}
        self.assertEqual(desk.look(viewings=[wrong]).status, "INVALID_INPUT")

    def test_flawed_picture_proves_nothing_and_stops_the_appraisal(self):
        """画错商品时，即使作用标签不变，原来的合格也不再成立。"""
        desk = Eyes({"甲": AB})
        before = desk.observe()
        desk.flaws = {("甲", "full"): "六粒扣画成四粒"}
        after = desk.observe()
        self.assertEqual((after.status, after.verdicts, [(g.view, g.flaw) for g in after.gaps]), ("OK", (), [("full", "六粒扣画成四粒")]))
        self.assertEqual({t.level for t in after.features[0].traits.values()}, {"claimed"})
        self.assertEqual({k: t.effect for k, t in after.features[0].traits.items()}, {k: t.effect for k, t in before.features[0].traits.items()})
        stale = deliver(desk.spec, desk.rules, after.features, before.verdicts)
        self.assertEqual(stale.status, "INVALID_INPUT")

    def test_fact_overturned_on_an_optional_view_reopens_the_appraisal(self):
        """问题出在非必需的视图上，证据级别和标签都没有变，也要重新判合格。"""
        same = rules()
        same["relations"][1] |= {"confirmed_by": "text", "views": []}
        same["relations"].append({"id": "rc", "dimensions": ["d_ra"], "observe": "观察 rc", "views": ["cuff", "label"], "confirmed_by": "preview",
                                  "effects": [{"id": "e1", "text": "rc 的 e1"}]})
        desk = Eyes({"甲": AB}, matrix=same)
        before = desk.observe()
        desk.flaws = {("甲", "cuff"): "扣子颜色不对"}
        old = desk.judged
        after = desk.observe()
        self.assertEqual([q.kind for q in desk.look(desk.seen, old, desk.looked).needs], ["appraisal"])
        self.assertNotEqual(premise(after.features[0]), premise(before.features[0]))
        self.assertEqual(after.features[0].traits, before.features[0].traits)

    def test_unrelated_view_asks_nothing_again_and_a_replaced_picture_does(self):
        desk = Eyes({"甲": AB})
        first = desk.deliver()
        self.assertEqual(first.status, "OK")
        answers = desk.seen, desk.judged, desk.looked
        desk.pictures["甲"]["label"] = "甲领标"
        self.assertEqual(desk.look(*answers).needs, ())
        desk.pictures["甲"]["full"], desk.issues = "甲全二", {("甲", "full"): "六粒扣画成四粒"}
        (viewing,) = desk.look(*answers).needs
        self.assertEqual(viewing.kind, "viewing")
        (again,) = desk.look(*answers[:2], [*answers[2], desk.answer(viewing)]).needs
        self.assertEqual(again.kind, "observation")
        self.assertIn("先复验原来的问题“六粒扣画成四粒”是否已改正", again.text)

    def test_flaws_must_name_a_view_that_was_shown(self):
        for flaws in ({("甲", "label"): "看不清"}, {("甲", "cuff"): "看不清"}):
            desk = Eyes({"甲": AB}, {"甲": {"full": "甲全"}}, flaws)
            self.assertEqual(desk.observe().status, "INVALID_INPUT")

    def test_views_are_declared_consistently(self):
        for change, reason in (
            ({"views": []}, "不存在的 full"), ({"confirmed_by": "text"}, "以画面确证"), ({"effects": []}, "声明作用类"),
        ):
            broken = rules()
            broken.update(change) if "views" in change else broken["relations"][0].update(change)
            broken["delivery_directions"] = [{"id": "看rb", "level": "L2", "relations": ["rb"]}]
            with self.subTest(reason):
                try:
                    found = Eyes({"甲": {"task": ("rb", "Vary")}}, matrix=broken).look()
                except AssertionError as error:
                    self.assertIn(reason, str(error))
                else:
                    self.assertIn(reason, found.reasons[0])


class MergeTest(unittest.TestCase):
    def desk(self, names="甲乙丙", **options):
        pairs = [a + b for i, a in enumerate(names) for b in names[i + 1:]]
        ordered = {key: "".join(sorted(key)) for key in pairs}
        return Eyes({name: AB for name in names}, swaps={("看ra", pair): "confirmed" for pair in ordered.values()}, **options)

    def confirm(self, offer, answer, stand_in=True):
        return {"question_id": offer.id, "answer": answer, "by": "me", "stand_in": stand_in}

    def test_one_offer_per_group_and_silence_keeps_them_apart(self):
        """主责两两判定可互换，还要用户看图确认。没有回答或跳过都分开展示，清单照常给出。"""
        desk = self.desk()
        done = desk.deliver(directions=["看ra"])
        (offer,) = done.offers
        self.assertEqual((done.status, offer.kind, offer.answer_by, offer.materials[2:]), ("OK", "merge", "用户", tuple(sorted("甲乙丙"))))
        self.assertEqual([place[0][2] for _, place in shown(done)], [(), (), ()])
        for answer in ("skipped", "rejected"):
            desk.confirms = [self.confirm(offer, answer)]
            again = desk.deliver(directions=["看ra"])
            self.assertEqual((again.offers, len(shown(again))), ((), 3))

    def test_confirmed_group_shares_one_representative_in_that_direction_only(self):
        desk = self.desk()
        (offer,) = desk.deliver(directions=["看ra"]).offers
        desk.confirms = [self.confirm(offer, "confirmed")]
        done = desk.deliver(directions=["看ra"])
        lead, *others = sorted("甲乙丙")
        self.assertEqual(shown(done), [(lead, [("看ra", 1, tuple(others))])])
        self.assertIn(offer.id, done.used)
        self.assertEqual(len(shown(desk.deliver(directions=["看rb"]))), 3)

    def test_confirmation_belongs_to_the_pictures_that_were_seen(self):
        desk = self.desk("甲乙")
        (offer,) = desk.deliver(directions=["看ra"]).offers
        desk.confirms, desk.pictures["甲"]["full"] = [self.confirm(offer, "confirmed")], "甲全二"
        again = desk.deliver(directions=["看ra"])
        self.assertEqual((len(again.offers), again.offers[0].id != offer.id, len(shown(again))), (1, True, 2))

    def test_text_schemes_need_no_confirmation(self):
        desk = Desk({"甲": AB, "乙": AB}, swaps={("看ra", "".join(sorted("甲乙"))): "confirmed"})
        done = desk.deliver(directions=["看ra"])
        self.assertEqual((done.offers, len(shown(done))), ((), 1))


class GapActionTest(unittest.TestCase):
    def follow(self, desk, *gaps):
        found, result = desk.observe(), desk.start()
        for event in [*({"progress": item} for item in desk.places()), *({"feature": item} for item in found.features),
                      *({"verdict": item} for item in found.verdicts), *({"gap": gap} for gap in gaps or found.gaps)]:
            result = advance(result.state, event)
            self.assertEqual(result.status, "OK", result.reasons)
        return result

    def test_missing_and_flawed_pictures_become_repairs(self):
        desk = Eyes({"甲": AB, "乙": AB}, {"甲": {"full": "甲全"}}, {("甲", "full"): "扣子画错"})
        found = self.follow(desk)
        repairs = {a.target: a.reason for a in found.actions if a.kind == "repair"}
        self.assertEqual(set(repairs), {"甲/full", "乙/full"})
        self.assertIn("并复验原来的问题", repairs["甲/full"])
        self.assertIn("不凭文字淘汰", repairs["乙/full"])
        self.assertFalse([a for a in found.actions if a.kind == "stop"])
        blocked = self.follow(desk, {"candidate": "乙", "view": "full", "barred": "余量不足"})
        self.assertEqual([(a.kind, a.target) for a in blocked.actions if a.gap == "evidence" and "/" in a.target], [("pause", "乙/full")])

    def test_known_problem_and_lost_original_stay_open_until_looked_at(self):
        """还没有看的图，已知的问题照样算缺口。原件打不开就不提问，也不算没有出过。两张各报各的。"""
        class Known(Eyes):
            facts = {}

            def previews(self):
                return [{**item, **self.facts.get(item["view"], {})} for item in super().previews()]

        desk = Known({"甲": AB})
        desk.facts = {"full": {"flaw": "少了口袋"}}
        found = desk.look()
        self.assertEqual([(g.view, g.flaw, g.lost, g.unseen) for g in found.gaps], [("full", "少了口袋", False, True)])
        self.assertEqual([q.kind for q in found.needs], ["viewing"])
        (action,) = [a for a in self.follow(desk, *found.gaps).actions if a.target == "甲/full"]
        self.assertEqual((action.kind, action.reason), ("keep", "图有问题：少了口袋。这个问题还没有复验，先看现在的这组图，仍有问题再以原请求为前序重出"))
        # 看过没有问题，缺口随即撤下。
        self.assertEqual(desk.observe().gaps, ())
        desk.facts = {"full": {"flaw": "少了口袋", "lost": True}}
        found = desk.look()
        self.assertEqual([(g.view, g.flaw, g.lost, g.unseen) for g in found.gaps], [("full", "少了口袋", True, False)])
        self.assertEqual(found.needs, ())
        (action,) = [a for a in self.follow(desk, *found.gaps).actions if a.target == "甲/full"]
        self.assertEqual((action.kind, action.reason), (
            "repair", "图的原件打不开，保留待核。图有问题：少了口袋。不会自动重画。先恢复原件，或以原请求为前序重出这一张"))

    def test_new_standard_for_flaws_asks_again(self):
        """怎样算图有问题变了，按旧标准作的观察不再沿用。有意盖住的部分不算问题，这一条写在问题里。"""
        desk = Eyes({"甲": AB})
        desk.observe()
        asked = desk.look((), (), desk.looked).needs
        self.assertIn("方案有意盖住或不入画的部分不算问题", asked[0].text)
        self.assertEqual(desk.look(desk.seen, desk.judged, desk.looked).status, "OK")
        with patch("cie.observing.FLAWS", "另一套标准"):
            self.assertEqual([q.kind for q in desk.look(desk.seen, desk.judged, desk.looked).needs], ["observation"])

    def test_corrected_viewing_is_a_new_premise(self):
        desk = Eyes({"甲": AB})
        first = desk.observe()
        desk.looked[0] = {**desk.looked[0], "goods": "四粒扣"}
        self.assertEqual([q.kind for q in desk.look(desk.seen, desk.judged, desk.looked).needs], ["observation"])
        desk.seen = [desk.answer(q) for q in desk.look((), (), desk.looked).needs]
        again = desk.look(desk.seen, desk.judged, desk.looked)
        self.assertEqual(([q.kind for q in again.needs], again.features[0].traits), (["appraisal"], first.features[0].traits))

    def test_visual_relation_must_name_its_views(self):
        """矩阵用了视图，靠画面确证的关系就要写明看清它要哪些。漏写不照收，文字可证的须写明。"""
        bare = rules()
        bare["relations"][1]["views"] = []
        found = plan(spec(bare), bare, {}, {"calls": 99})
        self.assertEqual(found.status, "INVALID_INPUT")
        self.assertIn("关系 rb 要靠画面确证，却没有写明看清它要哪些 views", found.reasons[0])
        bare["relations"][1]["confirmed_by"] = "text"
        self.assertEqual(Eyes({"甲": AB}, matrix=bare).look().status, "NEEDS")

    def test_missing_picture_withdraws_the_appraisal(self):
        """单独使用 CIE 时，合格之后送来缺图：撤下合格，重放旧判断也不恢复，重新看过才恢复。"""
        desk = Eyes({"甲": AB})
        found, state = desk.observe(), self.follow(desk).state
        self.assertIn("甲", state.verdicts)
        without = advance(state, {"gap": {"candidate": "甲", "view": "full"}})
        self.assertEqual((without.state.verdicts, without.coverage.effective["confirmed"]), ({}, 0))
        replayed = advance(without.state, {"verdict": found.verdicts[0]})
        self.assertEqual(replayed.state.verdicts, {})
        seen = advance(replayed.state, {"feature": found.features[0]})
        self.assertIn("甲", advance(seen.state, {"verdict": found.verdicts[0]}).state.verdicts)

    def test_looking_again_settles_the_old_gap(self):
        desk = Eyes({"甲": AB}, flaws={("甲", "full"): "扣子画错"})
        state = self.follow(desk).state
        desk.flaws, desk.pictures["甲"]["full"] = {}, "甲全二"
        again = advance(state, {"feature": desk.observe().features[0]})
        self.assertEqual((again.state.gaps, [a for a in again.actions if a.kind == "repair"]), ({}, []))


if __name__ == "__main__":
    unittest.main()
