"""I3.2：从商品原图、方案、预览图、看图判断走到组图清单。逐项注入缺图、画错、错连、改版和无关历史。"""

import copy
import unittest

from visual import ORDER, VisualCase

from studio.receive import Receiver

INVERT, RHYTHM, FOLD = ORDER


class ChainTest(VisualCase):
    def test_from_product_picture_to_a_ranked_picture_list(self):
        studio = self.studio()
        done = self.start(studio)
        # 按任务要看的关系出图：一案只要全身，两案各要全身和袖口。
        self.assertEqual((done["complete"], done["gaps"], done["balance"]["images"], self.drawn()), (True, [], 3, 5))
        product = self.commission["images"][0]["ref"]
        for entry in self.executor.ledger().values():
            self.assertEqual(entry["images"], [[product]])
        # 构思时就知道选稿要看哪些视图，免得方案写的取景与图对不上。
        views = {view["id"]: view["text"] for view in self.matrix["views"]}
        ideas = [text for _, text in self.texts() if "本次任务" in text]
        self.assertEqual(sorted((views["full"] in text, views["cuffs"] in text) for text in ideas), [(True, False), (True, True), (True, True)])
        self.assertFalse(any(views["collar"] in text for text in ideas))
        found = studio.deliver("r1")
        self.assertEqual((found["status"], found["complete"], found["receipt"]), ("OK", True, {"listed": 3, "delivered": 3, "short": []}))
        self.assertEqual(self.ranks(found), {"form": [INVERT, RHYTHM, FOLD], "detail": [RHYTHM, FOLD]})
        # 五个入选位置，三个版本。
        self.assertEqual((len(found["list"]), sum(len(item["placements"]) for item in found["list"])), (3, 5))
        for item in found["list"]:
            effect = item["observed"]["effects"]["layer_boundary"]
            self.assertEqual(effect["level"], "confirmed")
            cea = studio.query("r1", record=f"cea/{item['cea']}")["content"]
            self.assertEqual((cea["candidate"]["id"], {i["view"]: i["ref"] for i in cea["images"]}), (item["id"], item["images"]))
            self.assertEqual({(i["width"], i["height"], i["visibility"]) for i in cea["images"]}, {(240, 320, "confirmed")})
        self.assertNotIn("没有看图核实", "".join(found["notices"]))

    def test_the_viewer_goes_first_and_every_later_step_builds_on_it(self):
        studio = self.studio()
        self.start(studio)
        studio.deliver("r1")
        kinds = [kind for kind, _ in self.asked]
        self.assertEqual(sorted(set(kinds), key=kinds.index), ["viewing", "observation", "appraisal", "interchange", "ranking"])
        self.assertEqual({kind: kinds.count(kind) for kind in kinds}, {"viewing": 3, "observation": 3, "appraisal": 3, "interchange": 2, "ranking": 2})

    def test_changing_the_view_draws_nothing_and_comes_back(self):
        studio = self.studio()
        self.start(studio)
        first, sent = studio.deliver("r1"), len(self.texts())
        small = studio.deliver("r1", {"top": 1})
        self.assertEqual(self.ranks(small), {"form": [INVERT], "detail": [RHYTHM]})
        self.assertEqual(self.ranks(studio.deliver("r1", {"directions": ["detail"]})), {"detail": [RHYTHM, FOLD]})
        self.assertEqual(self.ranks(studio.deliver("r1", {"total": 2})), {"form": [INVERT, RHYTHM], "detail": [RHYTHM]})
        asked = len(self.asked)
        again = self.studio().deliver("r1")
        self.assertEqual((again["delivery"], len(self.texts()), len(self.asked)), (first["delivery"], sent, asked))

    def test_missing_layer_judgment_is_reported_not_borrowed(self):
        """换到没有排过序的层级：列出待判，不拿上一层的名次充数，也不找模型。"""
        self.start(self.studio())
        self.studio().deliver("r1")
        deeper = self.studio(ask=None).deliver("r1", {"level": "L3"})
        self.assertEqual((deeper["status"], {q["kind"] for q in deeper["needs"]}), ("NEEDS", {"interchange", "ranking"}))
        self.assertTrue(all(item["images"] for item in deeper["candidates"]))


class GapTest(VisualCase):
    def test_short_budget_leaves_gaps_and_only_the_missing_are_added(self):
        """R1、R2：三案共需五张。余量不够就列缺口，不凭文字排序。补额之后只出缺的。"""
        self.grant["limits"]["images"] = 1
        studio = self.studio()
        done = self.start(studio)
        self.assertEqual((done["complete"], len(done["gaps"]), {r["status"] for r in done["refused"]}, self.drawn()), (False, 4, {"LIMIT"}, 1))
        early = studio.deliver("r1")
        self.assertEqual((early["complete"], len(early["list"]) + len(early["not_listed"])), (False, 3))
        waiting = [item for item in early["not_listed"] if any(r.startswith("待补图") for r in item["reasons"])]
        self.assertGreaterEqual(len(waiting), 2)
        self.assertTrue(all(item["observed"] is None and item["verdict"] is None for item in waiting))
        self.assertTrue(all(a["kind"] == "pause" and "余量不足" in a["reason"] for a in early["actions"] if a["gap"] == "evidence" and "/" in a["target"]))
        studio.raise_limits("r1", "补四张", {"images": 4}, "local-user", "三案共需五张")
        done = studio.resume("r1")
        self.assertEqual((done["complete"], done["balance"]["images"], self.drawn()), (True, 0, 5))
        self.assertEqual(self.ranks(studio.deliver("r1")), {"form": [INVERT, RHYTHM, FOLD], "detail": [RHYTHM, FOLD]})
        studio.resume("r1")
        self.assertEqual(self.drawn(), 5)

    def test_two_outputs_need_pictures_by_scheme_not_by_opportunity(self):
        """R2：两次机会，各行 1 份和 2 份。方案上限为 2 时报缺口，为 3 时按各案的视图共需五张。"""
        self.grant["concurrency"], use = 1, self.matrix["search_directions"][1]["operators"]
        self.matrix["search_directions"][1]["operators"] = [{**use[0], "outputs": 2}]
        self.commission.update(opportunities=2, max_outputs=2, required=[{"direction": "layer_roles"}, {"direction": "cuff_rhythm"}])
        self.assertEqual(self.start(self.studio(), "short")["status"], "GAP")
        self.commission["max_outputs"] = 3
        turns, given = iter(self.replies["改变袖口露出的数量与节奏"] + self.replies.pop("借用翻折信封的机制处理袖口")), self.replies

        class EachDiffers(type(self.studio().harness.executor)):
            def _answer(self, request, text, fault, pictures):
                if "改变袖口露出的数量与节奏" in text and not request.returns.images:
                    given["改变袖口露出的数量与节奏"] = [next(turns)]
                return super()._answer(request, text, fault, pictures)
        done = self.start(self.studio(executor=EachDiffers), "r1")
        self.assertEqual(done["status"], "OK", done.get("reasons"))
        self.assertEqual((len(done["plan"]["rows"]), done["complete"], self.drawn(), done["balance"]["images"]), (2, True, 5, 3))

    def test_grant_without_preview_reports_the_gap(self):
        self.grant["uses"] = ["ideation"]
        studio = self.studio()
        done = self.start(studio)
        self.assertEqual((done["complete"], {r["status"] for r in done["refused"]}, self.drawn()), (False, {"DENIED"}, 0))
        found = studio.deliver("r1")
        self.assertEqual((found["list"], self.asked), ([], []))
        self.assertIn("不含用途 preview", next(a["reason"] for a in found["actions"] if a["kind"] == "pause"))


class RepairTest(VisualCase):
    def test_wrong_product_is_redrawn_with_its_question_and_rechecked(self):
        """画错：这一案待复验、不排序。重出时带着原问题，新图复验后才恢复，旧图保留。"""
        self.wrong_picture()
        self.grant["limits"]["images"] = 5
        studio = self.studio()
        self.start(studio)
        before = studio.deliver("r1")
        self.assertEqual(self.ranks(before)["form"], [RHYTHM, FOLD])
        held = next(item for item in before["not_listed"] if item["id"] == self.id_of(INVERT))
        self.assertEqual(held["reasons"], ["待复验：全身图有问题，六粒扣画成了四粒"])
        wrong = self.request_of(INVERT, "full")
        # R3：上限用完，先报差额。用户增额后按原位置只补一张，重放不再出图。
        refused = studio.redo("r1", wrong, "user_request")
        self.assertEqual((refused["status"], self.drawn()), ("LIMIT", 5))
        studio.raise_limits("r1", "补一张", {"images": 1}, "local-user", "扣子数量画错")
        for _ in range(2):
            self.assertEqual(studio.redo("r1", wrong, "user_request")["status"], "OK")
        self.assertEqual(self.drawn(), 6)
        self.assertIn("上一张图有问题：六粒扣画成了四粒", studio.query("r1", self.request_of(INVERT, "full"))["request"]["sent_text"])
        self.asked.clear()
        after = studio.deliver("r1")
        self.assertEqual(self.ranks(after)["form"], [INVERT, RHYTHM, FOLD])
        self.assertEqual([kind for kind, _ in self.asked], ["viewing", "observation", "appraisal", "ranking"])
        question = next(q for q in studio.harness.recorded("r1", "question").values() if q["kind"] == "observation" and "先复验" in q["text"])
        self.assertIn("六粒扣画成了四粒", question["text"])
        self.assertEqual(studio.harness.open_image("r1", held["images"]["full"])["status"], "OK")

    def test_redraw_without_a_stated_problem_is_refused(self):
        studio = self.studio()
        self.start(studio)
        refused = studio.redo("r1", self.request_of(RHYTHM, "full"), "user_request")
        self.assertEqual((refused["status"], self.drawn()), ("INVALID_INPUT", 5))
        self.assertEqual(studio.redo("r1", self.request_of(RHYTHM, "full"), "user_request", "左袖没有画全")["status"], "OK")

    def test_choosing_changes_nothing_owed(self):
        """选定一版、再撤回：欠几套、交齐没有、还要做什么、花了多少都不变。没有选的不算不满意，也不算没有交。"""
        for count, short in ((3, 0), (4, 1)):
            with self.subTest(count=count):
                self.setUp()
                self.commission |= {"goal": {"count": count, "rule": "exact", "quote": None}, "separate": True}
                studio = self.studio()
                self.start(studio)

                def owed():
                    done = studio.deliver("r1")
                    going = studio.resume("r1")
                    return done["delivery"], done["amounts"], done["fulfilled"], done.get("lacking"), done["actions"], going["fulfilled"], going.get("lacking"), self.drawn()
                before = owed()
                self.assertEqual((before[1]["goal"]["short"], before[2]), (short, not short))
                for chosen in (True, False):
                    self.assertEqual(studio.choose("r1", before[0], self.id_of(RHYTHM), chosen, stand_in=True)["status"], "OK")
                    self.assertEqual(owed(), before)

    def test_overturned_fact_suspends_the_choice(self):
        """选定之后主责发现商品画错：作用标签没变，合格也不再成立，选定标为需复核。"""
        studio = self.studio()
        self.start(studio)
        first = studio.deliver("r1")
        mine = self.id_of(RHYTHM)
        self.assertFalse(studio.choose("r1", first["delivery"], mine, stand_in=True)["choices"][0]["recheck"])
        question, answer = next(
            (q, a) for q, a in studio.harness.recorded("r1", "observation").items()
            if studio.harness.recorded("r1", "question")[q]["subject"] == mine)
        changed = {**answer, "flaws": [{"view": "full", "text": "毛衣颜色不对"}]}
        after = studio.deliver("r1", None, {"schema": "reviews/1", "observations": [changed]}, stand_in=True)
        self.assertNotIn(mine, {item["id"] for item in after["list"]})
        self.assertTrue(after["choices"][0]["recheck"])
        self.assertEqual(studio.choose("r1", first["delivery"], mine, stand_in=True)["status"], "CONFLICT")
        self.assertEqual((self.drawn(), studio.query("r1", record=f"delivery/{first['delivery']}")["status"]), (5, "OK"))

    def test_corrected_viewing_reopens_every_later_judgment(self):
        """独立观察由六粒扣更正为四粒，主责重认后作用没有变：合格、排序都要重新判断，已选定的标为需复核。"""
        studio = self.studio()
        self.start(studio)
        first = studio.deliver("r1")
        mine = self.id_of(INVERT)
        studio.choose("r1", first["delivery"], mine)
        viewing = next(v for v in studio.harness.recorded("r1", "viewing").values() if "六粒" in v["goods"])
        self.asked.clear()
        after = studio.deliver("r1", None, {"schema": "reviews/1", "viewings": [{**viewing, "goods": "蓝衬衫，四粒深色扣"}]})
        self.assertEqual(self.asked, [("observation", mine), ("appraisal", mine), ("ranking", "form")])
        self.assertEqual([(c["candidate"], c["recheck"]) for c in after["choices"]], [(mine, True)])
        self.assertEqual(studio.choose("r1", first["delivery"], mine)["status"], "CONFLICT")
        self.assertFalse(studio.choose("r1", after["delivery"], mine)["choices"][0]["recheck"])

    def test_old_list_is_readable_but_only_the_current_version_can_be_chosen(self):
        studio = self.studio()
        self.start(studio)
        old = studio.deliver("r1")["delivery"]
        rejected, redrawn, same = (self.id_of(name) for name in (RHYTHM, INVERT, FOLD))
        question, answer = next(
            (q, a) for q, a in studio.harness.recorded("r1", "appraisal").items()
            if studio.harness.recorded("r1", "question")[q]["subject"] == rejected)
        self.pictures = {"衬衫作为外露主层 & 视图：全身 & 上一张图有问题": [str(self.shelf / "invert-wrong.png")], **self.pictures}
        studio = self.studio()
        self.assertEqual(studio.redo("r1", self.request_of(INVERT, "full"), "user_request", "下摆要再低一点")["status"], "OK")
        now = studio.deliver("r1", None, {"schema": "reviews/1", "appraisals": [{**answer, "verdict": "rejected", "basis": "改判"}]})
        self.assertEqual(self.ranks(now)["form"], [FOLD])
        for name in (rejected, redrawn):
            refused = studio.choose("r1", old, name)
            self.assertEqual(refused["status"], "CONFLICT")
            self.assertIn("请回到现在的清单再选", refused["reasons"][0])
        self.assertEqual(studio.choose("r1", old, same)["choices"][0]["recheck"], False)

    def test_lost_original_counts_as_no_picture(self):
        """必要的原图打不开：不再入选，已选定的需复核，不自动重画。写明原因后可以重出。"""
        studio = self.studio()
        self.start(studio)
        first = studio.deliver("r1")
        mine, request = self.id_of(RHYTHM), self.request_of(RHYTHM, "cuffs")
        studio.choose("r1", first["delivery"], mine)
        ref = next(item for item in first["list"] if item["id"] == mine)["images"]["cuffs"]
        (studio.harness.store.originals / ref).unlink()
        after = studio.deliver("r1")
        self.assertEqual((after["complete"], len(after["list"]), after["receipt"]["delivered"]), (False, 2, 2))
        self.assertTrue(after["choices"][0]["recheck"])
        self.assertEqual((studio.resume("r1")["complete"], self.drawn()), (False, 5))
        self.assertEqual(studio.redo("r1", request, "user_request", "原件打不开")["status"], "OK")
        self.assertEqual((studio.deliver("r1")["complete"], self.drawn()), (True, 6))

    def test_new_request_is_added_to_the_recorded_problem(self):
        """重出时另外提的要求和看图记下的问题一起带上，新图两样都要复验。再改须以新的一笔为前序。"""
        self.wrong_picture()
        self.grant["limits"]["images"] = 20
        studio = self.studio()
        self.start(studio)
        studio.deliver("r1")
        wrong = self.request_of(INVERT, "full")
        studio.redo("r1", wrong, "user_request", "机位再低一点")
        sent = studio.query("r1", self.request_of(INVERT, "full"))["request"]["sent_text"]
        self.assertIn("上一张图有问题：六粒扣画成了四粒；机位再低一点\n", sent)
        self.assertEqual(studio.redo("r1", wrong, "user_request", "机位再低一点")["status"], "OK")
        refused = studio.redo("r1", wrong, "user_request", "换个背景")
        self.assertEqual((refused["status"], self.drawn()), ("CONFLICT", 6))
        # 新图还没有人看过，再改一次时老问题仍要带上。看过没有问题的就不再带。
        studio.redo("r1", self.request_of(INVERT, "full"), "user_request", "换个背景")
        self.assertIn("六粒扣画成了四粒；机位再低一点；换个背景", studio.query("r1", self.request_of(INVERT, "full"))["request"]["sent_text"])
        for wish in ("左袖没画全", "光线再亮一点"):
            self.assertEqual(studio.redo("r1", self.request_of(RHYTHM, "full"), "user_request", wish)["status"], "OK")
            studio.deliver("r1")
        self.assertIn("上一张图有问题：光线再亮一点\n", studio.query("r1", self.request_of(RHYTHM, "full"))["request"]["sent_text"])

    def test_wrong_link_is_reported_and_mending_it_needs_no_drawing(self):
        """把一项错连到另一案的 CEA：入选数不变，这一项报未交齐、不能选定。改回引用就好，不重画。"""
        studio = self.studio()
        self.start(studio)
        found = studio.deliver("r1")
        key, right = found["delivery"], studio.harness.recorded("r1", "delivery")[found["delivery"]]
        wrong = copy.deepcopy(right)
        wrong["list"][0]["cea"] = right["list"][1]["cea"]
        studio.harness.record("r1", "delivery", key, wrong, revise=True)
        broken = Receiver(studio.harness, "r1").check(wrong)
        self.assertEqual((broken["listed"], broken["delivered"], [s["candidate"] for s in broken["short"]]), (3, 2, [right["list"][0]["id"]]))
        self.assertIn("不是这一版", broken["short"][0]["reasons"][0])
        self.assertEqual(studio.choose("r1", key, right["list"][0]["id"], stand_in=True)["status"], "CONFLICT")
        swapped = copy.deepcopy(right)
        swapped["list"][0]["images"] = right["list"][1]["images"]
        self.assertEqual(Receiver(studio.harness, "r1").check(swapped)["delivered"], 2)
        # CEA 自己也登记成了另一案的图：两边一致，但图不是这一版的。
        cea = copy.deepcopy(studio.harness.recorded("r1", "cea")[right["list"][0]["cea"]])
        cea["images"] = studio.harness.recorded("r1", "cea")[right["list"][1]["cea"]]["images"]
        studio.harness.record("r1", "cea", "A-错图", cea)
        swapped["list"][0]["cea"] = "A-错图"
        # 同一方案、同一组图，但那份 CEA 的评价与清单相反。
        opposite = copy.deepcopy(studio.harness.recorded("r1", "cea")[right["list"][0]["cea"]])
        opposite["verdict"]["verdict"] = "rejected"
        studio.harness.record("r1", "cea", "A-相反", opposite)
        against = copy.deepcopy(right)
        against["list"][0]["cea"] = "A-相反"
        self.assertEqual(Receiver(studio.harness, "r1").check(against)["short"][0]["reasons"], ["观察或评价与 CEA 登记的不一致"])
        self.assertIn("不是这一版方案的", Receiver(studio.harness, "r1").check(swapped)["short"][0]["reasons"][0])
        studio.harness.record("r1", "delivery", key, right, revise=True)
        self.assertEqual(Receiver(studio.harness, "r1").check(right), {"listed": 3, "delivered": 3, "short": []})
        self.assertEqual((studio.choose("r1", key, right["list"][0]["id"], stand_in=True)["status"], self.drawn()), ("OK", 5))


class DecisionTest(VisualCase):
    def test_group_is_merged_only_after_the_user_looks(self):
        studio = self.studio()
        self.start(studio)
        found = studio.deliver("r1")
        (offer,) = found["offers"]
        self.assertEqual({self.works(name) for name in offer["members"]}, {RHYTHM, FOLD})
        self.assertEqual(studio.confirm("r1", offer["question_id"], "skipped", stand_in=True)["status"], "OK")
        skipped = studio.deliver("r1", stand_in=True)
        self.assertEqual((skipped["offers"], self.ranks(skipped)["form"]), ([], [INVERT, RHYTHM, FOLD]))
        studio.confirm("r1", offer["question_id"], "confirmed", stand_in=True)
        merged = self.studio().deliver("r1", stand_in=True)
        self.assertEqual(self.ranks(merged), {"form": [INVERT, RHYTHM], "detail": [RHYTHM, FOLD]})
        self.assertIn(offer["question_id"], merged["judgments"])
        (place,) = [p for item in merged["list"] for p in item["placements"] if p["members"]]
        self.assertEqual((place["direction"], [self.works(m) for m in place["members"]]), ("form", [FOLD]))
        other = next(iter(q for q, item in studio.harness.recorded("r1", "question").items() if item["kind"] == "ranking"))
        self.assertEqual(studio.confirm("r1", other, "confirmed")["status"], "NOT_FOUND")

    def test_choice_survives_restart_and_reordering(self):
        studio = self.studio()
        self.start(studio)
        found = studio.deliver("r1")
        mine = self.id_of(FOLD)
        studio.choose("r1", found["delivery"], mine, stand_in=True)
        later = self.studio().deliver("r1", {"top": 1}, stand_in=True)
        ((choice),) = later["choices"]
        self.assertEqual((choice["candidate"], choice["delivery"], choice["recheck"]), (mine, found["delivery"], False))
        self.assertNotIn(mine, {item["id"] for item in later["list"]})
        old = self.studio().query("r1", record=f"delivery/{choice['delivery']}")["content"]
        self.assertIn(mine, {item["id"] for item in old["list"]})
        self.assertEqual(self.studio().choose("r1", found["delivery"], mine, chosen=False, stand_in=True)["choices"], [])

    def test_rehearsal_and_the_real_decision_never_touch_each_other(self):
        """演练里确认合并、选定、撤回，正式的一方看不到也不受影响。反过来也一样。"""
        studio = self.studio()
        self.start(studio)
        real = studio.deliver("r1")
        (offer,), mine, other = real["offers"], self.id_of(INVERT), self.id_of(RHYTHM)
        studio.confirm("r1", offer["question_id"], "confirmed", stand_in=True)
        rehearsed = studio.deliver("r1", stand_in=True)
        self.assertEqual(len(self.ranks(rehearsed)["form"]), 2)
        again = studio.deliver("r1")
        self.assertEqual((again["delivery"], again["offers"]), (real["delivery"], real["offers"]))
        studio.choose("r1", real["delivery"], mine)
        self.assertEqual(studio.choices("r1", stand_in=True), [])
        studio.choose("r1", rehearsed["delivery"], other, stand_in=True)
        studio.choose("r1", real["delivery"], mine, chosen=False, stand_in=True)
        self.assertEqual([(c["candidate"], c["stand_in"]) for c in studio.choices("r1")], [(mine, False)])
        self.assertEqual([(c["candidate"], c["stand_in"]) for c in studio.choices("r1", stand_in=True)], [(other, True)])
        # 演练能打开正式的清单，正式的找不到演练的清单。
        self.assertEqual(set(studio.deliveries("r1")), {real["delivery"]})
        self.assertEqual(studio.choose("r1", rehearsed["delivery"], other)["status"], "NOT_FOUND")
        studio.confirm("r1", offer["question_id"], "rejected")
        self.assertEqual(self.studio().deliver("r1", stand_in=True)["delivery"], rehearsed["delivery"])

    def test_kept_picture_is_redrawn_for_the_new_version_only(self):
        """改版沿用的图要重出：写明是哪一版，在新版自己的位置上出，上一版不动。没写明时不猜，也不出图。"""
        studio = self.studio()
        self.start(studio)
        studio.deliver("r1")
        parent = self.id_of(RHYTHM)
        new = studio.revise("r1", {
            "parent": parent, "proposal": "毛衣照常穿在外，左袖翻出两折，右袖平放，下摆塞入", "key_relations": ["两侧袖口露出不同"], "conditions": [],
            "by": "搭配主责", "stand_in": True, "basis": "下摆外露分散注意", "keeps": {"cuffs": "只改下摆"}})["candidate"]["id"]
        studio.resume("r1")

        def used():
            return {(i["candidate"], i["view"]): (i["request_id"], bool(i["reused"])) for i in studio.harness.previews("r1")["previews"]}
        before, shared = used(), self.request_of(RHYTHM, "cuffs")
        unclear = studio.redo("r1", shared, "user_request", "袖口再高一点")
        self.assertEqual((unclear["status"], self.drawn()), ("INVALID_INPUT", 6))
        self.assertIn(f"{parent}、{new} 共用", unclear["reasons"][0])
        self.assertEqual(studio.redo("r1", shared, "user_request", "袖口再高一点", self.id_of(FOLD))["status"], "INVALID_INPUT")
        for _ in range(2):
            self.assertEqual(studio.redo("r1", shared, "user_request", "袖口再高一点", new)["status"], "OK")
        after = used()
        self.assertEqual((self.drawn(), after[parent, "cuffs"], after[new, "cuffs"][1]), (7, before[parent, "cuffs"], False))
        self.assertIn("袖口再高一点", studio.query("r1", after[new, "cuffs"][0])["request"]["sent_text"])
        # 分开之后，原来的请求只属于上一版，不用再写明。
        self.assertEqual(studio.redo("r1", shared, "user_request", "上一版也改")["status"], "OK")
        self.assertEqual((used()[new, "cuffs"], self.drawn()), (after[new, "cuffs"], 8))

    def test_revision_reuses_what_the_lead_vouches_for(self):
        """改版：主责写明袖口不受影响就沿用原图，只补全身一张。原版保留。"""
        studio = self.studio()
        self.start(studio)
        studio.deliver("r1")
        parent = self.id_of(RHYTHM)
        revision = {"parent": parent, "proposal": "毛衣照常穿在外，左袖翻出两折，右袖平放，下摆塞入", "key_relations": ["两侧袖口露出不同"],
                    "conditions": ["下摆塞入"], "by": "搭配主责", "stand_in": True, "basis": "下摆外露分散注意",
                    "keeps": {"cuffs": "只改下摆，袖口画面不变"}}
        self.assertEqual(studio.revise("r1", {**revision, "by": "别人"})["status"], "DENIED")
        new = studio.revise("r1", revision)["candidate"]["id"]
        waiting = studio.deliver("r1")
        self.assertIn("待补图：缺全身图", next(item for item in waiting["not_listed"] if item["id"] == new)["reasons"])
        done = studio.resume("r1")
        self.assertEqual((done["complete"], self.drawn()), (True, 6))
        after = studio.deliver("r1")
        item = next(item for item in (*after["list"], *after["not_listed"]) if item["id"] == new)
        self.assertEqual(item["images"]["cuffs"], next(i for i in after["list"] if i["id"] == parent)["images"]["cuffs"])
        cea = studio.query("r1", record=f"cea/{item['cea']}")["content"]
        self.assertIn("只改下摆，袖口画面不变", next(i["reused"] for i in cea["images"] if i["view"] == "cuffs"))
        self.assertEqual(after["receipt"]["short"], [])


class IsolationTest(VisualCase):
    def test_unrelated_history_never_reaches_a_request(self):
        """同一项目里已有另一次运行，带独特标记。这次的实发文字和图片都不含它。"""
        mark, clean = "标记-紫檀木匣", copy.deepcopy(self.commission)
        self.commission.update(id="old", text=f"{mark}。{clean['text']}", facts=[{"id": "mark", "text": mark}])
        self.grant["limits"] = {"calls": 90, "images": 20}
        old = self.studio()
        self.start(old, "history")
        texts = len(self.texts())
        self.assertTrue(all(mark in text for _, text in self.texts()))
        self.commission = clean
        studio = self.studio()
        self.start(studio, "r1")
        studio.deliver("r1")
        mine = {r["request_id"] for p in studio.harness.query("r1")["positions"] for r in p["requests"]}
        sent = [text for key, text in self.texts() if key in mine]
        self.assertEqual((len(self.texts()) - texts, len(sent), [text for text in sent if mark in text]), (8, 8, []))
        # 各案之间也互不可见。
        self.assertTrue(all(sum(name in text for name in ORDER) <= 1 for text in sent))

    def test_same_named_picture_of_another_project_is_refused(self):
        studio = self.studio()
        self.start(studio)
        mine = self.commission["images"][0]
        self.grant.update(project="another", id="g-another")
        self.commission.update(project="another")
        (self.shelf / "product.png").write_bytes((self.shelf / "fold-full.png").read_bytes())
        other = self.studio()
        refused = self.start(other, "r2")
        self.assertEqual(refused["status"], "INVALID_INPUT")
        self.assertEqual(other.harness.open_image("r1", mine["ref"])["status"], "NOT_FOUND")
        self.assertEqual(other.harness.open_image("r2", mine["ref"])["status"], "NOT_FOUND")
        self.assertEqual(other.deliver("r1")["status"], "NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
