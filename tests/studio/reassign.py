"""反馈改派用例的共用部分：两项任务都把分界停在腰部，还缺落到下摆的一种，袖口那项先留着。"""

import json
import shutil
import tempfile
import time

from visual import VisualCase, painter

ROLES, LENGTH, DRAPE, RHYTHM, BACK = "罩在毛衣外面", "向上收短一截", "一直垂到胯下", "左袖翻出两折", "前后反穿"
PLACE = "b1/o3"
# 留下的机会原来的任务，和替代任务。
OLD, NEW = "改变袖口露出的数量与节奏", "借用幕布垂落的机制"
# 输入 → 走到等用户确认时的现场副本，和那个问题。
SCENES = {}


class FeedbackCase(VisualCase):
    case, drawing, rehearse = "converge", painter("converge"), True
    order = (DRAPE, ROLES, LENGTH, RHYTHM, BACK)
    facts = {
        "roles-full": {"goods": "蓝衬衫罩在灰毛衣外", "layer_boundary": "分界在裤腰"},
        "length-full": {"goods": "灰毛衣很短，衬衫塞进裤腰", "layer_boundary": "分界在裤腰"},
        "drape-full": {"goods": "蓝衬衫，六粒深色扣", "layer_boundary": "分界在衬衫下摆"},
        "rhythm-cuffs": {"cuff_exposure": "左侧露出很长，右侧很短", "goods": "灰毛衣袖口"},
        "back-full": {"goods": "蓝衬衫，正面没有扣子", "layer_boundary": "分界在裤腰"}, "back-cuffs": {"cuff_exposure": "两侧相同"},
    }
    effects = {
        ROLES: ("waist_line", "even"), LENGTH: ("waist_line", "even"), DRAPE: ("hem_line", "even"),
        RHYTHM: ("waist_line", "uneven"), BACK: ("waist_line", "even")}

    def setUp(self):
        super().setUp()
        self.finding, self.shift = "confirmed", 0

    def start(self, studio, run_id="r1", **options):
        """测试里的确认都是替代数据，所以整次运行都是演练。rehearse 设为假时按正式运行。"""
        return super().start(studio, run_id, **{"rehearse": self.rehearse, **options})

    def studio(self, *given, **options):
        """时钟可以往后拨，用来演练等到时限。"""
        made = super().studio(*given, **options)
        made.harness.clock = lambda: time.time() + self.shift
        return made

    def lead(self, question):
        if question.kind == "finding":
            self.asked.append((question.kind, question.subject))
            given = self.finding if isinstance(self.finding, dict) else {"answer": self.finding}
            return {"question_id": question.id, "by": question.answer_by, "stand_in": True, "basis": "看过两张原图", **given}
        return super().lead(question)

    def begin(self, **options):
        """派发、出图、答完判断，停在等用户看图确认。"""
        self.now = self.studio(**options)
        self.start(self.now)
        return self.now.deliver("r1", stand_in=True)

    def agree(self, answer="confirmed", stand_in=True):
        offer, = self.now.deliver("r1", stand_in=stand_in)["feedback"]["offers"]
        return self.now.confirm("r1", offer["question_id"], answer, stand_in=stand_in)

    def tasks(self):
        """机会 → 现行任务的文本。"""
        return {row["opportunity"]: row["text"] for row in self.now.query("r1")["plan"]["rows"]}

    def correct(self, name, **changes):
        """主责更正对某一案的观察。"""
        asked, mine = self.now.harness.recorded("r1", "question"), self.id_of(name)
        for key, answer in self.now.harness.recorded("r1", "observation").items():
            if asked[key]["subject"] == mine:
                return self.now.deliver("r1", None, {"schema": "reviews/1", "observations": [{**answer, **changes}]}, stand_in=True)

    def offered(self):
        """停在等用户确认，返回那个问题。相同的输入只真走一遍，之后从那时的现场副本接着走。"""
        key = json.dumps([type(self).__name__, self.commission, self.matrix, self.grant, self.finding, self.interchange, self.rehearse], sort_keys=True)
        if key in SCENES:
            scene, question = SCENES[key]
            shutil.copytree(scene.name, self.home, dirs_exist_ok=True)
            self.now = self.studio()
            return question
        offer, = self.begin()["feedback"]["offers"]
        self.settle()
        scene = tempfile.TemporaryDirectory()
        shutil.copytree(self.home, scene.name, dirs_exist_ok=True)
        SCENES[key] = scene, offer["question_id"]
        return offer["question_id"]

    def amend(self, answer):
        """主责更正对改派依据的核对。"""
        (key, saved), = self.now.harness.recorded("r1", "finding").items()
        return self.now.deliver("r1", None, {"schema": "reviews/1", "findings": [{**saved, "question_id": key, "answer": answer}]})

    def lose(self, ref):
        """一张图的原件丢了。"""
        (self.now.harness.store.originals / ref).unlink()

    def spend(self, keep):
        """同一授权下的另一个运行把调用次数用到只剩 keep 次。授权须含 text_task。"""
        harness, number = self.now.harness, 0
        harness.open_run("other", "standalone", self.grant)
        while harness.balance("other")["calls"] > keep:
            number += 1
            done = harness.submit({
                "schema": "execution-task/1", "run_id": "other", "project": "demo", "operator": "local-user", "grant_id": self.grant["id"],
                "use": "text_task", "executor": "controlled", "task_id": f"t{number}", "version": "1", "slot": "s1",
                "segments": [{"source": "brief", "text": "改短"}], "visible": ["brief"], "must_carry": ["改短"],
                "returns": {"items": 1, "fields": ["title"]}})
            self.assertEqual(done["status"], "OK", done)

    def last(self):
        """留下的机会最后一笔请求。"""
        return next(item for item in self.now.query("r1")["positions"] if item["position"] == f"{PLACE}/s1")

    def late_at_the_gate(self, sure=True):
        """用户同意改派，替代任务拖到单次时限也没有走到收下。sure 为假时，执行端说不清有没有停止。"""
        self.setUp()
        self.grant["request_timeout_s"] = 1
        self.grant["uses"].append("text_task")
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        executor, send = self.now.harness.executor, self.now.harness.executor.send

        def slow(request, timeout, accepting):
            time.sleep(timeout + .2)
            return send(request, timeout, accepting)
        executor.send = slow
        if not sure:
            executor.cancel = lambda key: None
        self.now.resume("r1")
        self.settle()
        self.now = self.studio()
        self.assertEqual((self.got(), self.last()["state"]), ((0, 0), "failed"))
        return question

    def got(self):
        """执行端收到原任务和替代任务各几次。"""
        return self.received(OLD), self.received(NEW)

    def received(self, fragment):
        """执行端实际收到、含这段文字的构思请求数。"""
        return sum(f"本次任务：{fragment}" in text for _, text in self.texts())
