"""专家专属的展示规范：跟着专家走，原样送达，逐张核，改版、重出、接续和旧图都绕不过去。别的专家一个字都不变。"""

import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from visual import Reader, VisualCase

from contracts.codec import ContractError, dump, parse
from contracts.review import CandidateVersion
from contracts.search import Commission, Matrix, Question, SearchSpec
from studio import app, experts
from studio.express import contrast, picture
from studio.intake import freeze

EXPERT = "搭配专家"
NORM = experts.NORMS[EXPERT]
CLEAN = "背景和地面都是纯白，没有别的东西，头顶和双脚都在画面里"


class Stylist(Reader):
    """看图判断时，另写画面环境和逐张结论。told 是图名 → 结论。"""

    told = {}

    def viewing(self, text, fields, names):
        return {**super().viewing(text, [name for name in fields if name != "frame"], names), **({"frame": CLEAN} if "frame" in fields else {})}

    def observation(self, text, fields, names):
        shown = [name for name in fields if name.startswith("display_")]
        by_view = {name.rpartition("-")[2]: name for name in names}
        return {**super().observation(text, fields, names), **{
            name: self.told.get(by_view.get(name.removeprefix("display_")), "符合") for name in shown}}


class DisplayCase(VisualCase):
    def setUp(self):
        super().setUp()
        self.plain, self.matrix = self.matrix, dump(experts.assigned(parse(Matrix, self.matrix), EXPERT))
        self.broken = {}
        base = self.lead

        def lead(question):
            """broken 是图名 → 不符合规范的地方。"""
            given = base(question)
            if "展示规范" not in question.text and "frame" not in question.text:
                return given
            if question.kind == "viewing":
                return {**given, "frame": CLEAN}
            if question.kind == "observation":
                return {**given, "display": [
                    {"view": view, "result": "broken", "text": self.broken[name]} if name in self.broken else {"view": view, "result": "met"}
                    for view, name in self.shown(question.subject).items()]}
            return given
        self.judge = lead

    def studio(self, faults=None, **options):
        return super().studio(faults, **{"ask": self.judge, **options})


class NormTest(unittest.TestCase):
    def test_the_words_are_those_of_the_contract(self):
        text = (Path(__file__).resolve().parent.parent.parent / "专家创意候选与交互协作契约.md").read_text(encoding="utf-8")
        start = text.index("**搭配专家的展示规范（强制）。**")
        rules = text[start:text.index("\n## ", start)]
        for line in NORM.text:
            self.assertIn(line, rules)
        self.assertEqual([line.strip()[2:] for line in rules.splitlines() if line.strip().startswith("- ")], list(NORM.text[:6]))

    def test_a_missing_or_altered_norm_is_refused(self):
        plain = parse(Matrix, {"schema": "matrix/2", "matrix": "m", "revision": "1", "dimensions": [], "relations": [], "search_directions": []})
        given = experts.assigned(plain, EXPERT)
        experts.check(given)
        experts.check(plain)
        other = experts.assigned(plain, "空间专家")
        experts.check(other)
        self.assertEqual((other.expert, other.display, other.views), ("空间专家", None, ()))
        cut = dump(given)
        cut["display"]["text"].pop(2)
        for wrong in (cut, {**dump(plain), "expert": EXPERT}, {**dump(given), "expert": "空间专家"}, {name: value for name, value in dump(given).items() if name != "expert"}):
            with self.assertRaises(ContractError):
                experts.check(parse(Matrix, wrong))


class WholeTest(DisplayCase):
    """必有的那张图真要头到脚。编号叫 full，写的却是局部，不算。规范只管头到脚和白底，从哪个角度拍不归它管。"""

    def framed(self, text):
        """全身那张换一种写法。"""
        return replace(parse(Matrix, self.plain), views=tuple(replace(view, text=text) if view.id == "full" else view for view in parse(Matrix, self.plain).views))

    def sent(self, text):
        """全身那张这样写，走完构思和出图。两处收到的就是写的那一句，不会另添一个角度。"""
        given = experts.assigned(self.framed(text), EXPERT)
        self.assertEqual({view.id: view.text for view in given.views}["full"], text, "一字不改")
        self.matrix = dump(given)
        self.assertEqual(self.start(self.studio())["status"], "OK")
        got = [item for _, item in self.texts()]
        self.assertTrue([item for item in got if text in item and "选稿时按这个视图出图" in item], "构思收到")
        self.assertTrue([item for item in got if text in item and "这一张的视图" in item], "出图收到")
        for angle in {"全身正面，", "全身斜正面，"} - {text.partition("，")[0] + "，"}:
            self.assertFalse([item for item in got if angle in item])

    def test_a_slanted_angle_that_shows_head_to_toe_goes_out_as_written(self):
        self.sent("全身斜正面，头顶到鞋底完整入画，背景纯白")

    def test_a_front_angle_that_was_asked_for_is_kept(self):
        self.sent("全身正面，头顶到鞋底完整入画，背景纯白")

    def test_no_angle_is_added_when_none_was_asked_for(self):
        self.sent(NORM.view.text)
        self.assertNotIn("正面", NORM.view.text)

    def test_a_view_that_is_not_head_to_toe_is_stopped(self):
        plain, partial = parse(Matrix, self.plain), self.framed("上身局部")
        with self.assertRaisesRegex(ContractError, "局部图不能代替"):
            experts.assigned(partial, EXPERT)
        self.assertEqual(experts.assigned(plain, EXPERT).views, plain.views, "本来就写了头到脚的一字不改")
        given = experts.assigned(plain, EXPERT)
        # 手写矩阵：全身那张写成局部，或把必有的指到局部图，都不派发，照提示改就能走通。
        detail = next(view.id for view in plain.views if view.id != "full")
        good = dump(given)
        for wrong in ({**good, "views": dump(partial)["views"]}, {**good, "display": {**good["display"], "full": detail}}):
            self.matrix = wrong
            done = self.start(self.studio())
            self.assertEqual((done["status"], self.texts()), ("INVALID_INPUT", []))
            for part in ("局部图不能代替", "display.full 写成 full", f"写明“{experts.WHOLE}”"):
                self.assertIn(part, done["reasons"][0])
        self.matrix = good
        self.assertEqual(self.start(self.studio())["status"], "OK")

    def test_a_whole_picture_that_is_also_cut_is_stopped_before_anything_goes_out(self):
        """既要头到脚，又说只拍一段：先写哪句、怎样说都拦下，一笔也不派发。同样的话写在另一张局部图上照常走。"""
        given, whole = dump(experts.assigned(parse(Matrix, self.plain), EXPERT)), f"全身，{experts.WHOLE}，背景纯白"
        for cut in ("只拍上身局部，不拍下身和双脚", "画面截到膝盖为止", "脚不入画", "拍成半身像", "腰部以上取景", "下半身出画"):
            for text in (f"{whole}。{cut}", f"{cut}。{whole}"):
                self.matrix = {**given, "views": [{**view, "text": text} if view["id"] == "full" else view for view in given["views"]]}
                done = self.start(self.studio())
                with self.subTest(text):
                    self.assertEqual((done["status"], self.texts()), ("INVALID_INPUT", []))
                    self.assertIn("照着拍必有一条做不到", done["reasons"][0])
        self.matrix = {**given, "views": [view if view["id"] == "full" else {**view, "text": "只拍上身局部，不拍下身和双脚"} for view in given["views"]]}
        self.assertEqual(self.start(self.studio())["status"], "OK")
        self.assertTrue([text for _, text in self.texts() if "只拍上身局部，不拍下身和双脚" in text])

    def test_a_cut_in_the_same_sentence_is_still_a_cut(self):
        """同一句里前半说头到脚、后半说只拍一段，或者倒过来，都认得出。"""
        for text in ("上半身构图", "画面从胸口开始", "人物截至膝上", "画面下缘在膝盖处", "头顶到鞋底完整入画但只拍上身", "只拍上身但头顶到鞋底完整入画", "全身入画却截到膝盖", "只拍上身并保证从头到脚完整入画", "不要裁掉头，但只拍上半身", "头到脚完整入画、画面截到大腿"):
            self.assertTrue(experts.cropped(text), text)

    def test_adding_something_else_does_not_excuse_a_cut(self):
        """同一句里另加配饰、另附局部图，不等于说的是另一张：说这一张只拍一段的照样拦下。真的只说另一张的放行。"""
        given, whole = dump(experts.assigned(parse(Matrix, self.plain), EXPERT)), experts.WHOLE
        for text in (f"{whole}，但只拍上身并另加耳环", f"{whole}，只拍上身并另配手提包", f"只拍上身并另附一张领口特写，{whole}"):
            self.matrix = {**given, "views": [{**view, "text": text} if view["id"] == "full" else view for view in given["views"]]}
            self.assertEqual((self.start(self.studio())["status"], self.texts()), ("INVALID_INPUT", []), text)
        for text in ("另加耳环和手提包", "另配一条腰带", "领口特写另拍一张", "全身照另附一张袖口特写", "另拍一张只拍上身的"):
            self.assertEqual(experts.cropped(f"{whole}。{text}"), (), text)

    def full(self, texts, bound):
        """执行端实收的全身图请求里，以规范为准的那一句写在其他说法之后，只有返回约定在它后面。局部图的取景不受它限制。"""
        for text in texts:
            _, mark, after = text.partition("这一张受展示规范约束：")
            self.assertTrue(mark, text)
            self.assertIn("在背景、场景、道具上与展示规范不一致的，都以展示规范为准", after)
            self.assertEqual(f"要求只取一段、裁掉或不拍哪里的，这一张都不照做，仍然{experts.WHOLE}。其余要求照旧。" in after, bound)
            self.assertEqual("取景照上面写的来，不必改成全身。其余要求照旧。" in after, not bound)
            self.assertTrue(after.split("\n\n", 1)[1].startswith("返回一个 JSON 列表"), after)

    def test_the_whole_picture_is_whole_however_the_view_is_worded(self):
        """字面检查认不出的说法，首次送拍时由这一栏定下听规范的，执行端收到的就是定下来的。别的要求一字不少。"""
        given = dump(experts.assigned(parse(Matrix, self.plain), EXPERT))
        for text in (f"{experts.WHOLE}，双脚留在画框外", f"镜头只框住肩膀到腰部，{experts.WHOLE}", f"{experts.WHOLE}。大衣长到膝盖以下，另加耳环", NORM.view.text):
            with self.subTest(text):
                self.setUp()
                self.matrix = {**given, "views": [{**view, "text": text} if view["id"] == "full" else view for view in given["views"]]}
                self.assertEqual(self.start(self.studio())["status"], "OK")
                drawn = [item for _, item in self.texts() if "这一张的视图" in item]
                whole = [item for item in drawn if f"这一张的视图：{text}" in item]
                self.assertEqual((len(whole), len(drawn) > len(whole)), (3, True))
                self.full(whole, True)
                self.full([item for item in drawn if item not in whole], False)

    def test_a_first_picture_registered_before_the_line_existed_is_sent_as_registered(self):
        """以前登记过、从未被收下的首拍，换到现在这版接着做：照登记时的正文发，沿用原来的身份，不当成别的要求。有过锁定的也一样。"""
        for locked in (False, True):
            with self.subTest(locked=locked):
                self.setUp()
                with mock.patch.object(app, "picture", self.unframed):
                    first = self.studio({"做法：毛衣照常穿在外，左袖翻出两折": "reject"})
                    self.start(first)
                    if locked:
                        first.deliver("r1")
                        name = self.id_of("衬衫作为外露主层")
                        relation = next(key for item in first._look("r1")[0].features if item.candidate == name for key, trait in item.traits.items() if trait.level == "confirmed")
                        self.assertEqual(first.lock("r1", name, relation)["status"], "OK")
                before = {item["position"]: item["requests"][-1]["request_id"] for item in first.harness.query("r1")["positions"]
                          if item["use"] == "preview" and not item["requests"][-1]["taken"]}
                self.assertEqual(self.studio().resume("r1")["status"], "OK")
                after = {item["position"]: item["requests"] for item in self.studio().harness.query("r1")["positions"] if item["use"] == "preview"}
                self.assertTrue(before)
                for place, request in before.items():
                    self.assertEqual([(row["request_id"], row["taken"]) for row in after[place]], [(request, True)], place)

    @staticmethod
    def unframed(*given):
        return {name: lines for name, lines in picture(*given).items() if name != "frame"}

    def test_a_redraw_cannot_ask_the_whole_picture_to_be_cut(self):
        """对必有的全身图提出只拍上身：发出去的话里写明规范和视图优先，不再以后面的为准。补充的局部图照旧按要求改。"""
        studio = self.studio()
        self.start(studio)
        for name, view, bound in (("衬衫作为外露主层", "full", True), ("一侧袖口外翻", "cuffs", False)):
            self.assertEqual(studio.redo("r1", self.request_of(name, view), "user_request", "只拍上身")["status"], "OK")
            sent, = [text for _, text in self.texts() if "上一张图有问题：只拍上身" in text and name in text]
            self.full([sent], bound)

    def test_a_redraw_cannot_ask_for_another_background(self):
        """要改的地方写着换成街景或居家背景：附没附上一张图，全身图和局部图，发出去的话都以规范的白底为准，而且是最后一句。"""
        streets = "背景换成雨后的街道，手里加一杯咖啡"
        for attached in (True, False):
            with self.subTest(attached=attached):
                self.setUp()
                studio = self.studio()
                self.start(studio)
                if not attached:
                    studio._base = lambda *_: (None, "打不开")
                for name, view, bound in (("衬衫作为外露主层", "full", True), ("一侧袖口外翻", "cuffs", False)):
                    done = studio.redo("r1", self.request_of(name, view), "user_request", streets)
                    self.assertEqual((done["status"], "附了" in done["base"]), ("OK", attached), done)
                    sent, = [text for _, text in self.texts() if f"上一张图有问题：{streets}" in text and name in text]
                    self.assertEqual("照它改画" in sent, attached)
                    self.full([sent], bound)
                    self.assertGreater(sent.rindex("以展示规范为准"), sent.rindex("以后面的为准"))

    def test_a_redraw_registered_before_the_wording_changed_is_still_the_same_one(self):
        """换过固定说法以后，重复原来的命令取回原来那一笔，不当成别的要求，也不再出图。换了要求的照旧拒绝。"""
        studio = self.studio()
        self.start(studio)
        first = self.request_of("衬衫作为外露主层", "full")
        with mock.patch.object(experts, "WHOLE", "是从前的说法"):
            self.assertEqual(studio.redo("r1", first, "user_request", "扣子少了一颗")["status"], "OK")
        drawn = self.drawn()
        done = self.studio().redo("r1", first, "user_request", "扣子少了一颗")
        self.assertEqual((done["status"], self.drawn()), ("OK", drawn), done.get("reasons"))
        self.assertIn("已按同样的要求登记过", done["base"])
        self.assertEqual(self.studio().redo("r1", first, "user_request", "袖口太宽")["status"], "CONFLICT")

    def test_words_about_the_clothes_are_not_taken_for_a_cut(self):
        for text in ("不裁掉头和脚", "上半身重心前移", "画面从头到脚都要清楚，外套下摆止于腰线", "裤长盖住鞋面，只露鞋尖", "裙子裁到膝下，露出小腿", "头脚都不能出画", "不能只拍上身", "领口特写另拍一张", "画面里要看到腰线的位置", "双脚和鞋都要拍到",
                     "大衣长到膝盖以下", "头和脚都不能裁掉", "全身照，面料特写另附", "全身照另加一张领口特写", "避免只拍半身", "从头到脚全身取景", "画面从头到脚都要清楚", "图中看得到膝盖以下的裙摆"):
            self.assertEqual(experts.cropped(f"{experts.WHOLE}。{text}"), (), text)

    def test_the_judge_is_told_which_picture_must_be_whole(self):
        """局部图作补充照常可用，看图的一方知道只有 full 那张必须头到脚。"""
        studio, asked = self.studio(), []
        base = self.judge
        studio.ask = lambda question: asked.append(question) or base(question)
        self.assertTrue(self.start(studio)["complete"])
        self.assertTrue(studio.deliver("r1")["list"])
        texts = [question.text for question in asked if question.kind == "observation"]
        self.assertTrue(texts)
        for text in texts:
            self.assertIn("每份方案必有的是 full（全身）这一张，规范对取景的要求它必须做到。其余各张是补充，只拍局部不算不符", text)


class CarriedTest(DisplayCase):
    def assert_carried(self, texts):
        self.assertTrue(texts)
        for text in texts:
            for line in NORM.text:
                self.assertIn(line, text)

    def test_every_request_carries_the_whole_norm(self):
        self.wrong_picture()
        studio = self.studio()
        done = self.start(studio)
        self.assertEqual(done["status"], "OK", done)
        self.assert_carried([text for _, text in self.texts()])
        studio.deliver("r1")
        studio.redo("r1", self.request_of("衬衫作为外露主层", "full"), "user_request")
        again = [text for _, text in self.texts() if "上一张图有问题" in text]
        self.assert_carried(again)
        self.assertIn("随附的上一张图里不合规范的，也不照它留下。", again[0])
        spec, matrix = (parse(cls, studio.inputs("r1")[name]) for cls, name in ((SearchSpec, "spec"), (Matrix, "matrix")))
        item = parse(CandidateVersion, self.record("candidate", self.id_of("左袖翻出两折")))
        told = contrast(spec, matrix, item, matrix.views[0], "换一处")
        self.assertEqual(list(told)[-3:], ["contrast", "frame", "returns"], "对照图要改的地方也不能把全身图改成半身")
        self.assertEqual(told["display"][1:], list(NORM.text))
        self.assertIn("现在的图与展示规范不一致的地方，以规范为准。", told["contrast"])

    def test_others_send_exactly_what_they_did(self):
        spec, plain = parse(SearchSpec, self.frozen(self.plain)), parse(Matrix, self.plain)
        item = CandidateVersion("C-1", "T-1", "x", "做法", ("靠",), (), "R-1", 0, "r")
        for issue, base in ((None, None), ("画错", "C-1")):
            wanted = picture(spec, plain, item, plain.views[0], issue, base)
            self.assertNotIn("display", wanted)
            self.assertNotIn("规范", str(wanted))

    def frozen(self, matrix):
        return dump(freeze(parse(Commission, self.commission), parse(Matrix, matrix)))

    def test_an_altered_norm_sends_nothing(self):
        self.matrix["display"]["text"].pop(2)
        done = self.start(self.studio())
        self.assertEqual((done["status"], self.texts()), ("INVALID_INPUT", []))
        self.assertIn("与现行规范不同", done["reasons"][0])


class SeenTest(DisplayCase):
    def listed(self, done):
        return {self.works(item["id"]) for item in done["list"]}

    def test_what_breaks_the_norm_is_kept_out_and_redrawn(self):
        """街景、浅灰墙面、椅子、手里的咖啡杯、截掉脚，各算不符，不进清单。重出之后按规范再核。"""
        studio = self.studio()
        self.start(studio)
        first = self.id_of("衬衫作为外露主层")
        for problem in ("背景是街景", "后面有浅灰墙面", "人物旁边有一把椅子", "手里拿着咖啡杯", "双脚被截在画面外"):
            with self.subTest(problem):
                self.broken = {"invert-full": problem}
                answers = self.corrections(studio)
                done = studio.deliver("r1", None, answers)
                self.assertEqual(done["status"], "OK", done)
                self.assertNotIn("衬衫作为外露主层", self.listed(done))
                self.assertFalse(done["complete"])
                (gap,) = [item for item in done["actions"] if item["target"] == f"{first}/full"]
                self.assertIn(f"不符合展示规范：{problem}", gap["reason"])
        self.broken = {}
        studio.redo("r1", self.request_of("衬衫作为外露主层", "full"), "user_request")
        done = studio.deliver("r1")
        self.assertIn("衬衫作为外露主层", self.listed(done))
        self.assertTrue(done["complete"])
        cea = self.record("cea", next(item["cea"] for item in done["list"]))
        self.assertEqual((cea["display"]["expert"], tuple(cea["display"]["text"])), (EXPERT, NORM.text))

    def corrections(self, studio):
        """主责把观察更正成现在的结论。"""
        studio.deliver("r1")
        questions = [parse(Question, item) for item in self.sessions[-1].recorded("r1", "question").values()]
        return {"schema": "reviews/1", "observations": [self.judge(item) for item in questions if item.kind == "observation"]}

    def test_only_a_detail_picture_is_not_enough(self):
        """袖口图出来了，全身图没有：这一案缺图，不算交齐。"""
        studio = self.studio({"视图：全身": "no_image"})
        done = self.start(studio)
        self.assertFalse(done["complete"])
        lacking = [item for item in done["gaps"] if item["view"] == "full"]
        self.assertEqual(len(lacking), 1)
        self.assertNotIn(lacking[0]["candidate"], [item["id"] for item in studio.deliver("r1")["list"]])

    def test_an_unclear_picture_does_not_pass_either(self):
        studio = self.studio()

        def unsure(question):
            given = self.judge(question)
            return {**given, "display": [{**item, "result": "unclear", "text": "背景边缘发灰，分不清"} for item in given["display"]]} if "display" in given else given
        studio.ask = unsure
        self.start(studio)
        done = studio.deliver("r1")
        self.assertEqual((done["list"], done["complete"]), ([], False))
        self.assertIn("看不清是否符合展示规范", str(done["actions"]))

    def test_answers_that_skip_the_norm_are_not_taken(self):
        studio = self.studio()
        base = self.judge
        studio.ask = lambda question: {name: value for name, value in base(question).items() if name != "display"}
        self.start(studio)
        self.assertIn("没有恰好逐张写明符不符合展示规范", studio.deliver("r1")["reasons"][0])

    def test_a_model_judges_picture_by_picture(self):
        studio = self.studio(executor=Stylist, ask=None)
        Reader.seen, Reader.names, Reader.broken, Stylist.told = [], {**self.names}, [], {"rhythm-cuffs": "不符：袖口旁边摆着一本书"}
        self.addCleanup(setattr, Stylist, "told", {})
        self.start(studio)
        done = studio.deliver("r1", judge=True)
        self.assertEqual(done["status"], "OK", done)
        self.assertEqual(self.listed(done), {"衬衫作为外露主层", "一侧袖口外翻"})
        self.assertIn("袖口旁边摆着一本书", str(done["actions"]))
        asked = [text for kind, text, _ in Reader.seen if kind == "observation"]
        for line in NORM.text:
            self.assertIn(line, asked[0])


class BroughtTest(DisplayCase):
    def test_old_pictures_are_looked_at_again_under_the_norm(self):
        """没有规范时做出的街景图和判断，带进有规范的新运行：图重新核，判不符。方案文字保留。"""
        rules, self.matrix = self.matrix, self.plain
        studio = self.studio()
        self.assertTrue(self.start(studio)["complete"])
        self.assertTrue(studio.deliver("r1")["list"])
        self.matrix = rules
        self.broken = dict.fromkeys(self.drawing.PICTURES, "背景是街景")
        done = studio.extend("r2", "r1", {**self.grant, "id": "another"}, views=(), matrix=rules)
        self.assertEqual(done["status"], "OK", done)
        found = studio.deliver("r2")
        self.assertEqual((found["status"], found["list"], found["complete"]), ("OK", [], False), found.get("reasons"))
        self.assertEqual({item["proposal"] for item in found["not_listed"]}, {item["proposal"] for item in self.sessions[-1].recorded("r1", "candidate").values()})
        self.assertIn("不符合展示规范：背景是街景", str(found["actions"]))
        self.assertTrue(studio.deliver("r1")["list"], "旧运行照旧可以打开")


if __name__ == "__main__":
    unittest.main()
