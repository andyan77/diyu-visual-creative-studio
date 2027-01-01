"""本机选稿网页：按方向看系列组图、打开大图和同版 CEA、确认合并、选定，之后找回。

只监听本机，网址里带一次性口令。页面只能拿到这里明确列出的内容：清单、CEA、预览图和委托准许展示的图片。
内部提示、原返、费用和没有准许的素材都没有入口。切换展示只重新组织已有成果，不生成，也不代替主责作判断。
"""

from __future__ import annotations

import json
import pkgutil
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import cie
from contracts.codec import parse
from contracts.search import OPEN, Commission
from harness import Refused
from harness.core import DRAWN
from studio.app import Studio
from studio.receive import Receiver


class Desk:
    """stand_in 为真时是演练，页面上的确认和选定都记为替代数据，与正式的分开存取。"""

    def __init__(self, studio: Studio, run_id: str, stand_in: bool = False):
        self.studio, self.harness, self.run_id = studio, studio.harness, run_id
        self.rehearsal = studio.rehearsal(run_id)
        self.stand_in = stand_in or self.rehearsal
        inputs = studio.inputs(run_id)
        self.commission, self.matrix = parse(Commission, inputs["commission"]), cie.usable(inputs["matrix"])
        if not self.matrix.views:
            raise Refused("UNSUPPORTED", "这次运行的矩阵没有声明视图，没有可以看图选的方案")
        self.turn = threading.Lock()

    # 页面能拿到的全部内容

    def state(self, wanted: dict[str, list[str]]) -> dict:
        """按层级、每方向上限、总限和方向组织，或原样打开一份旧清单（delivery）。"""
        levels = sorted({item.level for item in self.matrix.delivery_directions})
        needed = {item.id: set(item.views) for item in self.matrix.relations}
        common = {
            "run": self.run_id, "rehearse": self.stand_in, "commission": self.commission.text, "lead": self.commission.lead,
            "facts": [item.text for item in self.commission.facts], "fixed": [item.text for item in self.commission.fixed],
            "levels": levels, "relations": {item.id: item.label or item.observe for item in self.matrix.relations},
            "directions": [
                {"id": d.id, "level": d.level, "parent": d.parent, "label": d.label or d.id,
                 "views": [view.id for view in self.matrix.views if any(view.id in needed[name] for name in d.relations)]}
                for d in self.matrix.delivery_directions],
            "views": {view.id: view.label or view.id for view in self.matrix.views},
            "materials": [
                {"source": image.source, "role": image.role, "ref": image.ref}
                for image in self.commission.images if image.source in self.commission.shown],
            # 没有准许外露的只报张数，来源名也不带到页面上。
            "hidden": sum(image.role == "product" and image.source not in self.commission.shown for image in self.commission.images),
        }
        key = (wanted.get("delivery") or [None])[0]
        if key:
            content = self.studio.deliveries(self.run_id, self.stand_in).get(key)
            if not content:
                raise Refused("NOT_FOUND", f"没有清单 {key}")
            found = {"status": "OK", "delivery": key, **content, "feedback": None, "receipt": Receiver(self.harness, self.run_id).check(content),
                     "choices": self.studio.choices(self.run_id, self.stand_in), "offers": []}
        else:
            policy = {
                "level": (wanted.get("level") or ["L2" if "L2" in levels else levels[0]])[0],
                "top": int(wanted["top"][0]) if wanted.get("top") else None, "directions": wanted.get("direction") or [],
                "total": int(wanted["total"][0]) if wanted.get("total") else None}
            found = self.studio.deliver(self.run_id, policy, stand_in=self.stand_in)
            if found["status"] not in ("OK", "NEEDS"):
                raise Refused(found["status"], found["reasons"][0])
        listed, rest = found.get("list", []), found.get("not_listed", found.get("candidates", []))
        chosen = found["choices"] if "choices" in found else self.studio.choices(self.run_id, self.stand_in)
        # 一处新关系一个方向，名字写在清单里。以前的清单合成一个，没有写。
        common["directions"] += [
            {"id": item["direction"], "level": levels[0], "parent": None, "label": item.get("label", "已列关系之外的新发现"), "views": list(common["views"])}
            for item in found.get("directions", []) if item["direction"] not in {d["id"] for d in common["directions"]}]
        short = {item["candidate"]: item["reasons"] for item in found.get("receipt", {}).get("short", [])}
        return {
            **common, "status": found["status"], "delivery": found.get("delivery"), "saved": bool(key), "policy": found.get("policy"),
            "cards": {item["id"]: {**self._card(item), "problems": short.get(item["id"], [])} for item in (*listed, *rest)},
            "listed": [item["id"] for item in listed], "rest": [item["id"] for item in rest],
            "groups": [
                {"direction": view["direction"], "level": view["level"], "shown": view["shown"]} for view in found.get("directions", [])],
            **{name: found.get(name) for name in ("complete", "fulfilled", "compared", "lacking")},
            "due": [{"text": item["text"], "count": item["count"], "short": item.get("owed", item["short"])} for item in found.get("due", [])],
            "locks": self._locks(found), "lockable": self.rehearsal or not self.stand_in,
            "waiting": len(found.get("needs", [])), "offers": found.get("offers", []), "receipt": found.get("receipt"),
            "feedback": self._feedback(found.get("feedback")),
            "notices": found.get("notices", []),
            "choices": [
                {name: item[name] for name in ("candidate", "delivery", "recheck", "stand_in")} for item in chosen],
            "history": self._history(),
        }

    def _feedback(self, found: dict | None) -> dict | None:
        """留作反馈改派的机会：还在等什么，用户现在能决定的是哪几件、各看哪几版的哪个视图。答过的带着现在的回答，可以改口。"""
        if not found:
            return None
        views = {item.id: next(iter(item.views), None) for item in self.matrix.relations}
        offers = [
            {**{name: item[name] for name in ("question_id", "text", "members")}, "view": views[item["relation"]], "answer": item.get("answer")}
            for item in (*found["decided"], *found["offers"])]
        if offers and self.stand_in and not self.rehearsal:
            return {"sent": False, "next": f"{found['next']}。这是正式运行，改派须在不带 --rehearse 的页面上确认或改口", "offers": []}
        return {"sent": found["sent"], "next": found["next"], "offers": offers}

    def _locks(self, found: dict) -> list[dict]:
        """现在锁定着的局部决定。旧清单打开时也按现在的列。"""
        held = found["locks"] if "locks" in found else self.studio.locks(self.run_id)
        return [{name: item[name] for name in ("relation", "candidate", "text", "recheck", "why")} for item in held]

    def _card(self, item: dict) -> dict:
        def signed(found, *names):
            return found and {**{name: found.get(name) for name in names}, "stand_in": found["stand_in"], "model": found.get("model")}
        observed, verdict = item["observed"], item["verdict"]
        return {
            "id": item["id"], "name": self._name(item), "proposal": item["proposal"], "images": item["images"], "cea": item["cea"],
            "observed": signed(observed, "response", "effects", "basis"),
            "verdict": signed(verdict, "verdict", "basis", "develop"),
            "placements": [
                {**signed(place, "direction", "rank", "reason"), "members": place["members"]} for place in item.get("placements", [])],
            "reasons": item.get("reasons", []),
        }

    @staticmethod
    def _name(item: dict) -> str:
        """方案编号取自它在计划里的位置，换展示不会变。接续时新做的写明是第几批。"""
        place = min(item["positions"], default="")
        batch, _, rest = place.partition("/")
        opportunity, _, slot = rest.partition("/")
        number = opportunity.lstrip("o0") or opportunity
        name = (f"第 {batch[1:]} 批" if batch not in ("", "b1") else "") + f"方案 {number}" + (f"-{slot[1:]}" if slot not in ("", "s1") else "")
        return f"{name} 改版 {item['id'][2:6]}" if item.get("parent") else name

    def _history(self) -> list[dict]:
        found = self.studio.deliveries(self.run_id, self.stand_in)
        return [
            {"key": key, "level": item["policy"]["level"], "top": item["policy"]["top"], "total": item["policy"].get("total"),
             "directions": item["policy"]["directions"], "count": len(item["list"])} for key, item in found.items()]

    def image(self, ref: str) -> tuple[str, bytes]:
        """只给预览图和准许展示的素材，别的校验值一律当作不存在。"""
        shown = {image.ref for image in self.commission.images if image.source in self.commission.shown}
        drawn = {item["ref"] for item in self.harness.recorded(self.run_id, "image").values() if item["source"].startswith(DRAWN)}
        opened = self.harness.open_image(self.run_id, ref) if ref in shown | drawn else None
        if not opened or opened["status"] != "OK":
            raise Refused("NOT_FOUND", "没有这张图")
        return opened["image"]["media_type"], opened["data"]

    def cea(self, key: str) -> dict:
        """一版方案的 CEA，去掉只供内部追查的标识。"""
        found = self.harness.recorded(self.run_id, "cea").get(key)
        if not found:
            raise Refused("NOT_FOUND", "没有这份 CEA")
        candidate = {name: found["candidate"].get(name) for name in ("id", "proposal", "key_relations", "conditions", "parent")}
        images = [{name: image.get(name) for name in ("view", "ref", "width", "height", "visibility", "issue", "reused")} for image in found["images"]]
        commission = {name: found["commission"][name] for name in ("text", "facts", "fixed", "open")}
        return {
            "key": key, "commission": commission, "candidate": candidate, "images": images,
            "observed": found["observed"] and {name: item for name, item in found["observed"].items() if name != "viewing"}, "verdict": found["verdict"], "unresolved": found["unresolved"]}

    def act(self, name: str, given: dict) -> dict:
        if name == "confirm":
            done = self.studio.confirm(self.run_id, given.get("question"), given.get("answer"), self.stand_in)
        elif name == "choose":
            done = self.studio.choose(self.run_id, given.get("delivery"), given.get("candidate"), bool(given.get("chosen")), self.stand_in)
        elif name == "lock":
            done = self.studio.lock(self.run_id, given.get("candidate"), given.get("relation"), bool(given.get("locked")), self.stand_in)
        else:
            raise Refused("NOT_FOUND", "没有这个操作")
        if done["status"] != "OK":
            raise Refused(done["status"], done["reasons"][0])
        return {"status": "OK"}


class Handler(BaseHTTPRequestHandler):
    server_version = "studio"

    def log_message(self, *_) -> None:
        pass

    def _route(self) -> list[str] | None:
        """网址须带口令，主机名须是本机，否则一律 404，不给别的网页试探的余地。"""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        parts = urlsplit(self.path).path.strip("/").split("/")
        if host not in ("127.0.0.1", "localhost") or not secrets.compare_digest(parts[0].encode(), self.server.token.encode()):
            return None
        return parts[1:] or [""]

    def do_GET(self) -> None:
        def work(parts):
            desk = self.server.desk
            if parts == [""]:
                return "text/html; charset=utf-8", pkgutil.get_data("studio", "page.html")
            if parts == ["state"]:
                return desk.state(parse_qs(urlsplit(self.path).query))
            if len(parts) == 2 and parts[0] == "image":
                return desk.image(parts[1])
            if len(parts) == 2 and parts[0] == "cea":
                return desk.cea(parts[1])
            raise Refused("NOT_FOUND", "没有这个页面")
        self._answer(work)

    def do_POST(self) -> None:
        def work(parts):
            size = int(self.headers.get("Content-Length") or 0)
            if size > 10_000 or self.headers.get("Content-Type") != "application/json":
                raise Refused("INVALID_INPUT", "请求格式不对")
            return self.server.desk.act(parts[0], json.loads(self.rfile.read(size)))
        self._answer(work)

    def _answer(self, work) -> None:
        parts, code = self._route(), 200
        try:
            if parts is None:
                raise Refused("NOT_FOUND", "没有这个页面")
            with self.server.desk.turn:
                found = work(parts)
        except Refused as refusal:
            code, found = (404 if refusal.status == "NOT_FOUND" else 409), {"status": refusal.status, "reason": refusal.reason}
        except (ValueError, KeyError, TypeError) as error:
            code, found = 400, {"status": "INVALID_INPUT", "reason": str(error)}
        kind, body = found if isinstance(found, tuple) else ("application/json; charset=utf-8", json.dumps(found, ensure_ascii=False).encode())
        self.send_response(code)
        for name, value in {
            "Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'none'; img-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'",
        }.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


def open_server(desk: Desk, port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    """建好服务，返回它和带口令的网址。"""
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads, server.desk, server.token = True, desk, secrets.token_urlsafe(16)
    return server, f"http://127.0.0.1:{server.server_port}/{server.token}/"


def serve(desk: Desk, port: int = 0) -> None:
    """一直开着，按 Ctrl+C 关闭。"""
    server, url = open_server(desk, port)
    print(f"选稿网页已打开，在浏览器里访问：{url}\n按 Ctrl+C 关闭。关闭后已选定的仍然保存，再次打开即可找回。", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
