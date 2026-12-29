"""本机选稿网页：从浏览器能拿到的接口走一遍看、比、确认、选定和找回，核对不该外露的都拿不到。"""

import copy
import json
import threading
import unittest
import urllib.error
import urllib.request

from reassign import LENGTH, PLACE, RHYTHM as CUFF, ROLES, FeedbackCase
from casting import CastingCase
from visual import ORDER, VisualCase

from harness import Refused
from studio.desk import Desk, open_server

INVERT, RHYTHM, FOLD = ORDER


class Browser:
    def open(self, run_id="r1", **options):
        """像用户一样重新打开网页：新的会话，没有任何可以提问的一方。"""
        server, self.url = open_server(Desk(self.studio(ask=None), run_id, **{"stand_in": True, **options}))
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def get(self, path, body=None, headers=None, url=None):
        """返回状态码、类型和内容。"""
        request = urllib.request.Request((url or self.url) + path, body and json.dumps(body).encode(), {
            **({"Content-Type": "application/json"} if body else {}), **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return answer.status, answer.headers["Content-Type"], answer.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.headers["Content-Type"], error.read()

    def state(self, query=""):
        code, _, body = self.get(f"state?{query}")
        self.assertEqual(code, 200, body)
        return json.loads(body)

    def prepared(self):
        studio = self.studio()
        self.start(studio)
        return studio, studio.deliver("r1")


class DeskCase(Browser, VisualCase):
    pass


class ExtendedPageTest(Browser, CastingCase):
    """接续之后的页面：分得清是第几批，看得到约定缺几个，能锁定和解除局部。"""

    def test_batches_shortage_and_locks_are_shown(self):
        self.begin()
        self.open()
        home, sent = self.of("home"), len(self.texts())
        found = self.state()
        self.assertEqual((sum(item["short"] for item in found["due"]), found["locks"], found["lockable"]), (3, [], True))
        self.assertEqual(self.get("lock", {"candidate": home, "relation": "cast", "locked": True})[0], 200)
        self.assertEqual(self.state()["locks"], [{"relation": "cast", "candidate": home, "text": "人物安静看着商品", "recheck": False, "why": None}])
        self.assertEqual(self.get("lock", {"candidate": home, "relation": "没有", "locked": True})[0], 404)
        self.assertEqual(len(self.texts()), sent)
        self.studio()
        self.ok(self.extend(fill=[{"relation": "scene", "effect": "studio"}]))
        self.ok(self.now.deliver("r2"))
        self.open("r2")
        found = self.state()
        names = {self.scheme(key): card["name"] for key, card in found["cards"].items()}
        self.assertEqual(({names["home"], names["street"]}, names["studio"]), ({"方案 1", "方案 2"}, "第 2 批方案 1"))
        self.assertEqual((sum(item["short"] for item in found["due"]), found["locks"][0]["candidate"]), (2, home))
        for card in found["cards"].values():
            self.assertEqual({self.get(f"image/{ref}")[0] for ref in card["images"].values()}, {200})
            self.assertEqual(self.get(f"cea/{card['cea']}")[0], 200)
        self.assertEqual(self.get("lock", {"candidate": home, "relation": "cast", "locked": False})[0], 200)
        self.assertEqual(self.state()["locks"], [])

    def test_a_formal_run_opened_for_rehearsal_cannot_be_locked(self):
        self.rehearse = False
        self.begin()
        self.open()
        self.assertFalse(self.state()["lockable"])
        self.assertEqual(self.get("lock", {"candidate": self.of("home"), "relation": "cast", "locked": True})[0], 409)


class FeedbackPageTest(Browser, FeedbackCase):
    def test_user_sees_the_pictures_and_decides_about_the_change(self):
        """并排看两案的图，同意或跳过。页面只记下决定，不派发。"""
        self.begin()
        self.open()
        found = self.state()
        offer, = found["feedback"]["offers"]
        self.assertEqual((set(offer["members"]), offer["view"]), ({self.id_of(ROLES), self.id_of(LENGTH)}, "full"))
        self.assertEqual(("机会 3 " in found["feedback"]["next"], found["status"], len(found["listed"]), found["offers"]), (True, "OK", 2, []))
        for name in offer["members"]:
            self.assertEqual(self.get(f"image/{found['cards'][name]['images']['full']}")[0], 200)
        sent = len(self.texts())
        self.assertEqual(self.get("confirm", {"question": offer["question_id"], "answer": "confirmed"})[0], 200)
        after = self.state()["feedback"]
        self.assertEqual((after["offers"], after["sent"], len(self.texts())), ([{**offer, "answer": "confirmed"}], False, sent))
        self.assertIn("执行 resume 就会换任务并派发", after["next"])
        self.now = self.studio()
        self.now.resume("r1")
        self.now.deliver("r1", stand_in=True)
        self.open()
        done = self.state()
        self.assertEqual((done["feedback"]["sent"], done["feedback"]["offers"], len(done["listed"])), (True, [], 3))
        self.assertTrue(any("机会 3 按反馈换过任务" in line for line in done["notices"]))
        self.assertNotIn(CUFF, json.dumps(done, ensure_ascii=False))

    def answered(self):
        """重新打开网页，看到的问题和现在的回答。"""
        self.open()
        return [(item["question_id"], item["answer"]) for item in self.state()["feedback"]["offers"]]

    def test_the_answer_can_be_changed_until_it_is_taken(self):
        """执行端收下之前，重新打开网页都看得到现在的回答，三种之间随便改，最后一次算数。"""
        for *before, last in (("confirmed", "skipped"), ("confirmed", "rejected"), ("skipped", "confirmed"), ("rejected", "skipped", "confirmed")):
            with self.subTest(before=before, last=last):
                self.setUp()
                question = self.offered()
                self.assertEqual(self.answered(), [(question, None)])
                for answer in (*before, last):
                    self.assertEqual(self.get("confirm", {"question": question, "answer": answer})[0], 200)
                    self.assertEqual(self.answered(), [(question, answer)])
                self.now = self.studio()
                self.now.resume("r1")
                self.assertEqual(self.got(), (0, 1) if last == "confirmed" else (1, 0))
                self.assertEqual(self.answered(), [], "已经收下的不给改")

    def test_after_the_leave_is_withdrawn_consent_can_only_be_taken_back(self):
        """撤权之后仍可撤回同意，再想同意的当场写明不行，原来的回答不变。"""
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        self.now.revoke("r1", "local-user", "停")
        self.assertEqual(self.answered(), [(question, "confirmed")])
        self.assertEqual(self.get("confirm", {"question": question, "answer": "rejected"})[0], 200)
        code, _, body = self.get("confirm", {"question": question, "answer": "confirmed"})
        self.assertEqual((code, "已撤权" in body.decode()), (409, True))
        self.assertEqual(self.answered(), [(question, "rejected")])

    def test_what_is_out_of_date_or_handed_over_is_not_offered(self):
        """问题已经不是现行的，或这个机会转交给了别的运行，网页都不再给改。"""
        for name in ("依据变了", "转交"):
            with self.subTest(name):
                self.setUp()
                question = self.offered()
                self.now.confirm("r1", question, "skipped" if name == "转交" else "confirmed")
                if name == "转交":
                    done = self.now.extend("r2", "r1", {**self.grant, "id": "r2"}, resumed=[PLACE], dispatch=False)
                    self.assertEqual(done["status"], "OK", done)
                else:
                    self.amend("rejected")
                self.assertEqual(self.answered(), [])

    def test_a_formal_answer_is_changed_only_on_the_formal_page(self):
        self.rehearse = False
        question = self.offered()
        self.now.confirm("r1", question, "confirmed")
        self.open()
        shown = self.state()["feedback"]
        self.assertEqual((shown["offers"], "页面上确认或改口" in shown["next"]), ([], True))
        self.assertNotEqual(self.get("confirm", {"question": question, "answer": "skipped"})[0], 200)
        self.open(stand_in=False)
        self.assertEqual([item["answer"] for item in self.state()["feedback"]["offers"]], ["confirmed"])
        self.assertEqual(self.get("confirm", {"question": question, "answer": "skipped"})[0], 200)
        self.assertEqual([item["answer"] for item in self.state()["feedback"]["offers"]], ["skipped"])

    def test_a_rehearsal_page_on_a_formal_run_cannot_change_its_task(self):
        """页面不给改派按钮并说明去哪里确认。绕过页面直接提交也会被拒绝。"""
        self.rehearse = False
        self.begin()
        offer, = self.now.query("r1")["feedback"]["offers"]
        self.open()
        shown = self.state()["feedback"]
        self.assertEqual((shown["offers"], "这是正式运行，改派须在不带 --rehearse 的页面上确认" in shown["next"]), ([], True))
        code, _, body = self.get("confirm", {"question": offer["question_id"], "answer": "confirmed"})
        self.assertNotEqual(code, 200, body)
        self.assertEqual(self.now.query("r1")["feedback"]["offers"], [offer])

    def test_waiting_is_explained_and_other_modes_show_nothing(self):
        self.now = self.studio(ask=None)
        self.start(self.now)
        self.open()
        self.assertRegex(self.state()["feedback"]["next"], "等补图或等判断.*最晚等到 .*不会自动执行")
        self.commission["mode"] = "PREPLAN"
        self.start(self.now, "r2")
        self.open("r2")
        self.assertIsNone(self.state()["feedback"])


class PageTest(DeskCase):
    def test_user_can_browse_open_choose_and_find_it_again(self):
        self.prepared()
        sent = len(self.texts())
        self.open()
        code, kind, page = self.get("")
        self.assertEqual((code, kind), (200, "text/html; charset=utf-8"))
        self.assertIn("选稿".encode(), page)
        found = self.state()
        self.assertEqual({g["direction"]: len(g["shown"]) for g in found["groups"]}, {"form": 3, "detail": 2})
        self.assertEqual(sorted(card["name"] for card in found["cards"].values()), ["方案 1", "方案 2", "方案 3"])
        mine = self.id_of(FOLD)
        card = found["cards"][mine]
        for view, ref in card["images"].items():
            code, kind, data = self.get(f"image/{ref}")
            self.assertEqual((code, kind, data), (200, "image/png", (self.shelf / f"fold-{view}.png").read_bytes()))
        cea = json.loads(self.get(f"cea/{card['cea']}")[2])
        self.assertEqual((cea["candidate"]["id"], {i["view"]: i["ref"] for i in cea["images"]}), (mine, card["images"]))
        self.assertEqual(self.get("choose", {"delivery": found["delivery"], "candidate": mine, "chosen": True})[0], 200)

        small = self.state("top=1&level=L2")
        self.assertEqual({g["direction"]: len(g["shown"]) for g in small["groups"]}, {"form": 1, "detail": 1})
        self.assertEqual(small["choices"], [{"candidate": mine, "delivery": found["delivery"], "recheck": False, "stand_in": True}])
        self.open()
        old = self.state(f"delivery={found['delivery']}")
        self.assertEqual((old["saved"], old["groups"], old["cards"][mine]["images"]), (True, found["groups"], card["images"]))
        self.assertEqual(self.state()["delivery"], found["delivery"])
        self.assertEqual({item["key"] for item in old["history"]}, {found["delivery"], small["delivery"]})
        self.assertEqual(len(self.texts()), sent, "看和选都不应触发任何请求")

    def test_group_confirmation_is_asked_once_and_never_blocks(self):
        self.prepared()
        self.open()
        (offer,) = self.state()["offers"]
        self.assertEqual(self.get("confirm", {"question": offer["question_id"], "answer": "confirmed"})[0], 200)
        after = self.state()
        self.assertEqual((after["offers"], {g["direction"]: len(g["shown"]) for g in after["groups"]}), ([], {"form": 2, "detail": 2}))
        self.assertEqual(self.get("confirm", {"question": offer["question_id"], "answer": "随便"})[0], 409)

    def test_level_without_a_ranking_shows_the_originals_undecided(self):
        self.prepared()
        self.open()
        sent = len(self.texts())
        found = self.state("level=L3")
        self.assertEqual(len(self.texts()), sent, "网页不应代主责去问模型")
        self.assertEqual((found["status"], found["groups"], len(found["rest"]), found["waiting"] > 0), ("NEEDS", [], 3, True))
        self.assertTrue(all(found["cards"][name]["images"] for name in found["rest"]))
        self.assertEqual(self.get("state?level=L9")[0], 409)
        self.assertEqual(self.get("state?top=abc")[0], 400)

    def test_wrong_link_blocks_the_choice_on_the_page(self):
        studio, done = self.prepared()
        wrong = copy.deepcopy(studio.harness.recorded("r1", "delivery")[done["delivery"]])
        wrong["list"][0]["cea"] = wrong["list"][1]["cea"]
        studio.harness.record("r1", "delivery", done["delivery"], wrong, revise=True)
        self.open()
        found, broken = self.state(f"delivery={done['delivery']}"), wrong["list"][0]["id"]
        self.assertEqual((found["receipt"]["listed"], found["receipt"]["delivered"]), (3, 2))
        self.assertTrue(found["cards"][broken]["problems"])
        self.assertEqual(self.get("choose", {"delivery": done["delivery"], "candidate": broken, "chosen": True})[0], 409)

    def test_rehearsal_is_marked_and_the_real_page_is_not(self):
        self.prepared()
        self.open()
        self.assertTrue(self.state()["rehearse"])
        rehearsed = self.state()
        self.get("confirm", {"question": rehearsed["offers"][0]["question_id"], "answer": "confirmed"})
        merged = self.state()
        self.get("choose", {"delivery": merged["delivery"], "candidate": merged["listed"][0], "chosen": True})
        # 演练里确认和选定过，正式打开时仍是原样，看不到演练的清单。
        self.open(stand_in=False)
        real = self.state()
        self.assertEqual((real["rehearse"], real["choices"], len(real["offers"])), (False, [], 1))
        self.assertEqual({item["key"] for item in real["history"]}, {rehearsed["delivery"]})
        self.assertEqual(self.get(f"state?delivery={merged['delivery']}")[0], 404)


class PrivacyTest(DeskCase):
    def test_nothing_internal_is_reachable(self):
        """原返、实发全文、费用和没有准许的素材，既不在页面数据里，也不能按校验值取到。"""
        product = self.commission["images"][0]["ref"]
        self.commission["shown"] = []
        studio, done = self.prepared()
        requests = [studio.query("r1", r["request_id"])["request"] for p in studio.harness.query("r1")["positions"] for r in p["requests"]]
        self.open()
        bodies = [json.dumps(self.state(), ensure_ascii=False)]
        bodies += [self.get(f"cea/{item['cea']}")[2].decode() for item in done["list"]]
        for request in requests:
            for ref in (request["raw_ref"], request["sent_ref"], request["task_ref"]):
                self.assertEqual(self.get(f"image/{ref}")[0], 404)
                self.assertFalse([body for body in bodies if ref in body])
            self.assertFalse([body for body in bodies if request["request_id"] in body or request["sent_text"] in body])
        self.assertEqual(self.get(f"image/{product}")[0], 404)
        self.assertEqual([json.loads(bodies[0])[name] for name in ("materials", "hidden")], [[], 1], "没有准许放上来的只说有几张")
        for word in ("balance", "settled", "calls", "events", str(self.home)):
            self.assertFalse([body for body in bodies if word in body], word)
        for path in ("cea/A-0000000000000000", "query", "image/", "image/../state", "record/input"):
            self.assertEqual(self.get(path)[0], 404, path)

    def test_allowed_material_can_be_compared(self):
        self.prepared()
        self.open()
        (material,) = self.state()["materials"]
        self.assertEqual(self.get(f"image/{material['ref']}")[2], (self.shelf / "product.png").read_bytes())
        self.assertEqual(self.state()["hidden"], 0)

    def test_other_pages_and_other_people_cannot_get_in(self):
        self.prepared()
        self.open()
        root = self.url.rsplit("/", 2)[0] + "/"
        for path in ("", "state", "wrong-token/state"):
            self.assertEqual(self.get(path, url=root)[0], 404)
        self.assertEqual(self.get("state", headers={"Host": "evil.example"})[0], 404)
        self.assertEqual(self.get("choose", {"candidate": "x"}, headers={"Content-Type": "text/plain"})[0], 409)
        self.grant["project"] = "another"
        with self.assertRaises(Refused):
            Desk(self.studio(ask=None), "r1")

    def test_run_without_views_has_nothing_to_open(self):
        for item in self.matrix["relations"]:
            item["views"] = []
        self.matrix["views"] = []
        self.start(self.studio())
        self.assertEqual(self.drawn(), 0)
        with self.assertRaises(Refused):
            Desk(self.studio(ask=None), "r1")


if __name__ == "__main__":
    unittest.main()
