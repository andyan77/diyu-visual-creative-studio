"""反馈改派用例的共用部分：两项任务都把分界停在腰部，还缺落到下摆的一种，袖口那项先留着。"""

import time

from visual import VisualCase, painter

ROLES, LENGTH, DRAPE, RHYTHM, BACK = "罩在毛衣外面", "向上收短一截", "一直垂到胯下", "左袖翻出两折", "前后反穿"
PLACE = "b1/o3"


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

    def received(self, fragment):
        """执行端实际收到、含这段文字的构思请求数。"""
        return sum(f"本次任务：{fragment}" in text for _, text in self.texts())
