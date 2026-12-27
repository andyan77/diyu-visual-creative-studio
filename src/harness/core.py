"""Harness 的四个入口：submit、query、resume、revoke，以及登记运行和来源记录。

每次外部调用都走同一条路：核输入与授权 → 同一事务内查重、核余额、预留、登记意图
→ 发送前再核一次授权 → 发送 → 原返先存成文件，再登记回执并结算。

一笔请求有五个互不替代的事实，分别记录：
state    调用方看到的进展。
attempts 已发送几次，即占用的 calls，发出后不退回。
running  执行是否尚未核实结束。为真就占并发，与等待是否结束、用户如何决定都无关。
stopping 是否要求停止过，撤权即算，不论执行端能否取消。为真则这个身份不再重试，无论停止结论和回执谁先到。
hold     计入授权的资源占用，收到回执后按实更正。

同一运行同一时刻只由一个会话推进（submit、resume），发出的执行没有结束就不交出推进权。
query 和 revoke 不受此限。会话指一个 Harness 对象。

受理与撤权的先后由数据库的写事务排定：核权、执行端收下、记下受理时刻在同一个写事务里完成，撤权登记也是写事务。
所以先登记撤权或已到时的一律收不下，先收下的按在途处理，受理时刻取收下之后的实际时间。

一个机会现在是哪项任务，只从 current_plan 取：封存的计划，加上 assign 登记的替换。封存的计划不改。
登记替换和真正发出都由写事务排定，前者核“执行端还没有可能收下过任何一笔”，后者核“任务就是现行的那项”，所以原任务和替代任务最多被收下一个。
替换写明依据了哪几条记录的哪一版，后者一并核它们没有变。登记和重发时核一次，执行端收下的那个事务里再核一次，所以被收下之前改口一定算数。
能证明从未收下的（_taken）不算派发：换了任务就以它为前序接着发，每笔只能被接续一次。说不清的按收下过算，不换。
这样的机会现在该发哪一项还会变，resume 对它只对账，由提出的一方定下之后指明请求再发。
这里只认计划准许调整哪个机会，不过问为什么要换。

计划以外的附加执行（EXTRA）由系统自己提出，要仍有必要才发。resume 对它们只对账，不重发，
由提出的一方确认仍要做之后，指明请求再发。预览图只为现在还在用的方案重发。leave 写明发出之后至少还要给别的任务留多少，在登记的事务里核。

交给执行端之前先单独提交一条 delivering。发送方中断后没有这一条，就证明执行端从未有机会收下，不必问执行端。
有这一条而执行端说不清的，一律按可能受理过处理。还没开始送达就已停止的，和执行端想收下时被授权或时限拦住的，当场留一条 untaken，也证明从未收下。
"""

from __future__ import annotations

import functools
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from contracts.codec import ContractError, canonical, digest, dump, parse
from contracts.execution import (
    Decision, ExecutionTask, Executor, Grant, Outbound, OutboundImage, Receipt, Reexecution, ReturnContract,
)
from contracts.review import Preview, Revision
from contracts.search import TaskPlan, TaskSpec
from harness.cea import content, form, revised
from harness.images import inspect
from harness.packing import assemble
from harness.returns import place, split
from harness.store import Busy, Store, event, loads

# 本版支持的用途。正式制作和发布一律返回 UNSUPPORTED。
USES = {"ideation", "text_task", "image_task", "preview", "review", "probe"}
# 搜索运行里不对应计划行的用途，任务 ID 须是本次运行已登记的哪种记录，每次出几张图：预览图对候选，看图判断对问题，对照图对一次对照。
SUBJECTS = {"preview": ("candidate", 1), "review": ("question", 0), "probe": ("probe", 1)}
# 本系统出的预览图登记为可引用图片时，来源都以此开头。
DRAWN = "preview:"
# 看图判断和对照图不在计划里，也不是每次都还需要。
EXTRA = ("review", "probe")
IN_FLIGHT = ("reserved", "sent", "unknown")
# 停位或放弃之后才到的结果只用于对账。
CLOSED = ("unresolved", "abandoned")
# 同一位置首发之后，技术重试与再执行合计最多 2 次，再多由用户决定。
MOST_SENDS = 3


class Refused(Exception):
    """按契约拒绝。拒绝不产生新的派发。"""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


def entry(method):
    """对外入口统一返回带 status 的结果，不向调用方抛业务拒绝。"""

    @functools.wraps(method)
    def call(*args, **kwargs):
        try:
            return {"status": "OK", **method(*args, **kwargs)}
        except Refused as refusal:
            return {"status": refusal.status, "reason": refusal.reason}
        except ContractError as error:
            return {"status": "INVALID_INPUT", "reason": str(error)}
        except Busy as error:
            return {"status": "CONFLICT", "reason": str(error)}

    return call


class Harness:
    """绑定一个操作者和一个项目。其他项目或操作者的运行一律查不到。"""

    def __init__(self, home, operator: str, project: str, executor: Executor, clock=time.time):
        self.operator, self.project, self.executor, self.clock = operator, project, executor, clock
        self.store = Store(home)
        # 本会话内：同一请求的处理依次进行；执行端尚未返回的请求。
        self._turns: dict[str, threading.Lock] = {}
        self._sending: set[str] = set()

    @contextmanager
    def lead(self, run_id: str, wait_s: float | None = None):
        """取得一个运行的推进权，会话内可重入。其他会话正在推进时最多等一个单次时长。"""
        with self._leading(run_id, wait_s) as leading:
            if not leading:
                raise Refused("CONFLICT", f"运行 {run_id} 正由另一会话推进，请等它结束后再试")
            yield

    @contextmanager
    def _leading(self, run_id: str, wait_s: float | None = None):
        if wait_s is None:
            wait_s = loads(self._run(run_id)["grant_body"])["request_timeout_s"]
        lease = self.store.lease(run_id)
        leading = lease.acquire(wait_s)
        try:
            yield leading
        finally:
            if leading:
                lease.release()

    def _turn(self, request_id: str) -> threading.Lock:
        return self._turns.setdefault(request_id, threading.Lock())

    # ---- 登记运行与来源 ----

    def open_run(self, run_id: str, kind: str, grant, inputs: dict | None = None) -> None:
        """登记运行、授权和全部输入，要么都登记要么都不登记。

        限额按授权 ID 累计，换运行 ID 不会得到新的额度。图片张数按项目累计，换授权也不会。
        """
        grant, run_id = parse(Grant, grant), parse(str, run_id, "运行 ID")
        if (grant.operator, grant.project) != (self.operator, self.project):
            raise Refused("DENIED", "授权不属于当前操作者和项目")
        if kind not in ("search", "standalone"):
            raise Refused("UNSUPPORTED", f"不支持的运行类型 {kind}")
        if "calls" not in grant.limits:
            raise Refused("INVALID_INPUT", "授权没有写明执行次数上限 calls")
        if not (grant.concurrency and grant.request_timeout_s and grant.valid_s):
            raise Refused("INVALID_INPUT", "授权的并发、单次时长和有效期都至少为 1")
        body = canonical(grant)
        refs = {key: self.store.keep(canonical(content)) for key, content in (inputs or {}).items()}
        with self.store.write() as db:
            old = db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if old:
                saved = db.execute("SELECT key, ref FROM records WHERE run_id = ? AND kind = 'input'", (run_id,))
                if (old["project"], old["operator"], old["kind"], old["grant_body"], dict(map(tuple, saved))) != (
                    self.project, self.operator, kind, body, refs
                ):
                    raise Refused("CONFLICT", f"运行 {run_id} 已按不同的项目、授权或输入登记，新的输入请另开运行")
                return
            same = db.execute(
                "SELECT grant_body FROM runs WHERE project = ? AND grant_id = ?", (self.project, grant.id)
            ).fetchone()
            if same and same["grant_body"] != body:
                raise Refused("CONFLICT", f"授权 {grant.id} 已登记过不同内容，新的授权请换 ID")
            now = self.clock()
            db.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?)",
                (run_id, self.project, self.operator, kind, grant.id, body, now),
            )
            db.executemany("INSERT INTO records VALUES (?, 'input', ?, ?)", [(run_id, *item) for item in refs.items()])
            event(db, run_id, None, "run_opened", {"kind": kind, "grant": grant.id, "inputs": refs}, now)

    def record(self, run_id: str, kind: str, key: str, content, revise: bool = False) -> bool:
        """保存一份来源记录（问题、判断、计划等）。同一键只写一次，revise 准许更正，旧内容留在原件和事件里。

        本项目内第一次出现这个键时返回 True，据此决定由谁去询问判断。
        """
        self._run(run_id)
        ref = self.store.keep(canonical(content))
        with self.store.write() as db:
            first = not self._known(db, kind, key)
            self._note(db, run_id, kind, key, ref, revise)
        return first

    def _note(self, db, run_id: str, kind: str, key: str, ref: str, revise: bool = False) -> None:
        """在给定的写事务里登记一条记录。几条须同时成立的记录放在同一个事务里。"""
        old = db.execute("SELECT ref FROM records WHERE run_id = ? AND kind = ? AND key = ?", (run_id, kind, key)).fetchone()
        if old and old["ref"] != ref:
            if not revise:
                raise Refused("CONFLICT", f"运行 {run_id} 已登记过不同内容的 {kind}/{key}")
            db.execute("UPDATE records SET ref = ? WHERE run_id = ? AND kind = ? AND key = ?", (ref, run_id, kind, key))
            event(db, run_id, None, "revised", {"kind": kind, "key": key, "ref": ref, "previous": old["ref"]}, self.clock())
        if not old:
            db.execute("INSERT INTO records VALUES (?, ?, ?, ?)", (run_id, kind, key, ref))
            event(db, run_id, None, "recorded", {"kind": kind, "key": key, "ref": ref}, self.clock())

    def recall(self, kind: str, key: str):
        """取回本项目其他运行已登记的同一条记录，没有则返回 None。"""
        with self.store.read() as db:
            known = self._known(db, kind, key)
        return loads(self.store.fetch(known["ref"])) if known else None

    def _known(self, db, kind: str, key: str):
        return db.execute(
            "SELECT c.ref FROM records c JOIN runs r USING (run_id)"
            " WHERE r.project = ? AND r.operator = ? AND c.kind = ? AND c.key = ? ORDER BY r.opened_at DESC LIMIT 1",
            (self.project, self.operator, kind, key),
        ).fetchone()

    def recorded(self, run_id: str, kind: str, before: float | None = None) -> dict:
        """这一类的全部记录。给出 before 时，取那一刻之前存着的那一版。"""
        self._run(run_id)
        with self.store.read() as db:
            if before is None:
                rows = db.execute("SELECT key, ref FROM records WHERE run_id = ? AND kind = ?", (run_id, kind)).fetchall()
            else:
                rows = [loads(row["body"]) for row in db.execute(
                    "SELECT body FROM events WHERE run_id = ? AND kind IN ('recorded', 'revised') AND at < ? ORDER BY seq", (run_id, before))]
                rows = [row for row in rows if row["kind"] == kind]
        return {row["key"]: loads(self.store.fetch(row["ref"])) for row in rows}

    def current_plan(self, run_id: str) -> tuple[TaskPlan, str]:
        """现行计划和封存计划的引用。换过任务的机会在 replaces 写明原来的任务。"""
        self._run(run_id)
        with self.store.read() as db:
            found = self._current(db, run_id)
        if not found:
            raise Refused("NOT_FOUND", f"运行 {run_id} 还没有计划")
        return found

    def _current(self, db, run_id: str) -> tuple[TaskPlan, str] | None:
        rows = db.execute("SELECT kind, key, ref FROM records WHERE run_id = ? AND kind IN ('plan', 'assignment')", (run_id,)).fetchall()
        sealed = next((row["ref"] for row in rows if row["kind"] == "plan"), None)
        if not sealed:
            return None
        plan = parse(TaskPlan, loads(self.store.fetch(sealed)))
        for item in rows:
            task = loads(self.store.fetch(item["ref"]))["task"] if item["kind"] == "assignment" else None
            if task:
                task = parse(TaskSpec, task)
                plan = replace(
                    plan, unselected=tuple(known for known in plan.unselected if known.task_id != task.id), tasks=plan.tasks if any(known.id == task.id for known in plan.tasks) else (*plan.tasks, task),
                    rows=tuple(
                        replace(row, task_id=task.id, task_ref=digest(task), replaces=row.task_id)
                        if f"{row.batch}/{row.opportunity}" == item["key"] else row for row in plan.rows))
        return plan, sealed

    @entry
    def assign(self, run_id: str, place: str, task, basis: dict | None = None, relies: dict | None = None) -> dict:
        """把计划准许调整、执行端还没有收下过的一个机会换成另一项任务，basis 写明依据。task 为空时撤回，换回原来的任务。

        relies 是“记录种类 → {键: 内容}”：被收下之前其中任何一条改过，这份替换就不能再发，须撤回重定。
        只登记，不派发，也不占额度。机会数不变，额度在登记请求时照常核对和预留。
        同一份替换重复登记只算一次。要换成别的，或依据变了，须先撤回。各次登记和撤回都留在事件里。
        """
        run, task = self._run(run_id), None if task is None else parse(TaskSpec, task)
        relies = loads(canonical(relies or {}))
        ref = self.store.keep(canonical({"task": task, "basis": basis, **({"relies": relies} if relies else {})}))
        with self.lead(run_id), self.store.write() as db:
            found = self._current(db, run_id)
            if not found or place not in found[0].held:
                raise Refused("INVALID_INPUT", f"计划没有准许调整机会 {place}")
            known = db.execute(
                "SELECT ref FROM records WHERE run_id = ? AND kind = 'assignment' AND key = ?", (run_id, place)).fetchone()
            old = loads(self.store.fetch(known["ref"]))["task"] if known else None
            if (known and known["ref"] == ref) or (old is None and task is None):
                return {"changed": False}
            if self._begun(db, run_id, place):
                raise Refused("CONFLICT", f"机会 {place} 已经派发，或说不清执行端是否收下，不能再换任务")
            if old and task:
                raise Refused("CONFLICT", f"机会 {place} 已登记过另一份替换，须先撤回")
            self._authorize(db, run, place)
            self._unchanged(db, run_id, relies)
            self._note(db, run_id, "assignment", place, ref, revise=True)
        return {"changed": True}

    def _begun(self, db, run_id: str, place: str, but: str | None = None) -> bool:
        """执行端可能已经收下过这个机会的某一笔，正要请它收下的 but 不算。"""
        return any(row["request_id"] != but and self._taken(db, row) is not False for row in db.execute(
            "SELECT * FROM requests WHERE run_id = ? AND substr(position, 1, ?) = ?", (run_id, len(place) + 1, f"{place}/")).fetchall())

    @staticmethod
    def _taken(db, row) -> bool | None:
        """执行端有没有收下这一笔，说不清的返回 None，按可能收下过处理。能证明没有的只有三种：登记了还没发，确认未受理，留下过 untaken。

        只是没有受理的记录不算证明：执行端收下之后、这边登记之前也会中断。到截止仍查不清和用户已放弃的（CLOSED），一律算说不清。
        """
        if row["state"] in ("reserved", "not_accepted"):
            return False
        last = db.execute(
            "SELECT kind FROM events WHERE request_id = ? AND kind IN ('sent', 'accepted', 'untaken') ORDER BY seq DESC LIMIT 1",
            (row["request_id"],)).fetchone()
        if last and last["kind"] == "untaken" and row["state"] not in CLOSED:
            return False
        return True if row["state"] in ("received", "partial") or last and last["kind"] == "accepted" else None

    def _movable(self, db, run_id: str, row) -> bool:
        """这一笔从未被收下，而它所占的机会现在该发哪一项还会变，或者已经换成别的。"""
        place, found = row["position"].rpartition("/")[0], self._current(db, run_id)
        mine = found and next((item for item in found[0].rows if f"{item.batch}/{item.opportunity}" == place), None)
        return bool(mine) and self._taken(db, row) is False and (
            loads(self.store.fetch(row["task_ref"]))["task_id"] != mine.task_id or place in found[0].held and not self._begun(db, run_id, place))

    def _unchanged(self, db, run_id: str, relies: dict) -> None:
        for kind, items in relies.items():
            for key, content in items.items():
                row = db.execute("SELECT ref FROM records WHERE run_id = ? AND kind = ? AND key = ?", (run_id, kind, key)).fetchone()
                if not row or loads(self.store.fetch(row["ref"])) != content:
                    raise Refused("CONFLICT", f"换任务所依据的 {kind}/{key} 刚改过，须按现在的内容重新决定")

    @entry
    def admit_image(self, run_id: str, path, source: str, version: str) -> dict:
        """登记一张获准使用的图片：核文件完整、读出像素、存入原件库。任务只能引用本项目登记过的图。

        同一来源的同一版本只对应一份文件，换了文件须换版本号。
        """
        self._run(run_id)
        source, version = parse(str, source, "图片来源"), parse(str, version, "图片版本")
        if source.startswith(DRAWN):
            raise Refused("INVALID_INPUT", f"图片来源不能以 {DRAWN} 开头，这个前缀留给本系统出的预览图")
        try:
            data = Path(path).read_bytes()
        except OSError as error:
            raise Refused("INVALID_INPUT", f"读不到图片 {source}：{error.strerror}")
        found = {"source": source, "version": version, **inspect(data), "bytes": len(data)}
        found["ref"], key = self.store.keep(data), canonical([source, version])
        known = self.recall("image", key)
        if known and known != found:
            raise Refused("CONFLICT", f"图片 {source} 的版本 {version} 已登记过不同的文件，新文件请换版本号")
        self.record(run_id, "image", key, found)
        return {"image": found}

    @entry
    def open_image(self, run_id: str, ref: str) -> dict:
        """按校验值读回一张图。只能读本次运行登记或返回的图，不触发生成。"""
        run = self._run(run_id)
        known = [*self.recorded(run_id, "image").values()]
        for row in self._rows(run, None):
            known += (loads(row["result"]) or {}).get("images", [])
        found = next((item for item in known if item.get("ref") == ref), None)
        if not found:
            raise Refused("NOT_FOUND", f"运行 {run_id} 没有图片 {ref[:12]}")
        try:
            return {"image": found, "data": self.store.fetch_bytes(ref)}
        except OSError as error:
            raise Refused("INVALID_INPUT", f"图片原件无法读回：{error}")

    @entry
    def candidates(self, run_id: str) -> dict:
        """H10：把目前采用的完整项存成候选版本，连同各位置进展一次返回。不触发任何生成。

        草稿、越限项单列，送达不符的原返不采用。placed 是各位置上的候选，改出的新版排在它依据的那一版之后。
        executors 是实际用到的执行端。
        """
        run = self._run(run_id)
        if run["kind"] != "search":
            raise Refused("UNSUPPORTED", "只有搜索运行产生候选")
        view, saved = self._view(run, None), self.recorded(run_id, "candidate")
        revisions = self.recorded(run_id, "revision")
        placed, drafts, surplus = {}, [], []
        positions = [place for place in view["positions"] if place["use"] not in SUBJECTS]
        for place in positions:
            rows = {row["request_id"]: row for row in place["requests"] if row["visibility"] != "mismatch"}
            placed[place["position"]] = mine = []
            for item in place["items"]:
                row = rows[item["request_id"]]
                found = form(item["item"], loads(self.store.fetch(row["task_ref"])), {**item, "raw_ref": row["raw_ref"]})
                if found.id not in saved:
                    self.record(run_id, "candidate", found.id, found)
                    saved[found.id] = dump(found)
                mine.append(found.id)
            for name in mine:
                mine += sorted(key for key, item in revisions.items() if item["parent"] == name and key not in mine)
            for key, row in rows.items():
                result = row["result"] or {"incomplete": [], "surplus": []}
                drafts += [{"position": place["position"], "request_id": key, **item} for item in result["incomplete"]]
                surplus += [{"position": place["position"], "request_id": key, **item} for item in result["surplus"]]
        current = sorted({name for names in placed.values() for name in names})
        return {
            "candidates": [saved[name] for name in current], "placed": placed, "drafts": drafts, "surplus": surplus,
            "positions": positions, "executors": sorted({place["executor"] for place in view["positions"]}),
        }

    @entry
    def revise(self, run_id: str, revision) -> dict:
        """把主责改出的新版存成候选。上一版保留。只记录，不出图。"""
        revision = parse(Revision, revision)
        saved = self.recorded(run_id, "candidate")
        if revision.parent not in saved:
            raise Refused("NOT_FOUND", f"运行 {run_id} 没有候选 {revision.parent}")
        kept = {
            item["view"]: item for item in self.previews(run_id)["previews"]
            if item["candidate"] == revision.parent and not item.get("lost")}
        absent = sorted(set(revision.keeps) - set(kept))
        if absent:
            raise Refused("INVALID_INPUT", f"上一版没有这些视图的图，或原件打不开，不能沿用：{'、'.join(absent)}")
        found = revised(saved[revision.parent], revision)
        body = {**dump(revision), "previews": {view: kept[view] for view in revision.keeps}}
        refs = {kind: self.store.keep(canonical(content)) for kind, content in (("candidate", found), ("revision", body))}
        with self.store.write() as db:
            for kind, ref in refs.items():
                self._note(db, run_id, kind, found.id, ref)
        return {"candidate": dump(found)}

    @entry
    def previews(self, run_id: str) -> dict:
        """各候选目前采用的预览图，并登记为本项目可引用的图片，供看图判断使用。不触发任何生成。

        原件打不开的照列，写明 lost。改版沿用上一版的图，自己出过之后就不再沿用。
        contrasts 是各次对照的图，能证明送达并且打得开的才列。
        """
        found, contrasts, known = [], {}, self.recorded(run_id, "image")
        for place in self._view(self._run(run_id), None)["positions"]:
            if place["use"] == "probe" and place["items"] and place["requests"][-1]["visibility"] == "confirmed":
                ref = place["items"][0]["images"][0]
                contrasts |= {place["position"].partition("/")[0]: ref} if self._intact(ref) else {}
            if place["use"] != "preview" or not place["items"]:
                continue
            (item,), (candidate, view) = place["items"], place["position"].split("/")
            row = next(row for row in place["requests"] if row["request_id"] == item["request_id"])
            image = next(image for image in row["result"]["images"] if image["ref"] == item["images"][0])
            picture = {
                "source": f"{DRAWN}{place['position']}", "version": image["ref"][:16],
                **{name: image[name] for name in ("media_type", "width", "height", "ref")},
            }
            if canonical([picture["source"], picture["version"]]) not in known:
                self.record(run_id, "image", canonical([picture["source"], picture["version"]]), picture)
            found.append(dump(Preview(
                candidate=candidate, view=view, **picture, request_id=row["request_id"], visibility=row["visibility"])))
        for name, item in self.recorded(run_id, "revision").items():
            drawn = {image["view"] for image in found if image["candidate"] == name}
            found += [
                {**image, "candidate": name, "reused": f"沿用 {item['parent']} 的图：{item['keeps'][view]}"}
                for view, image in item["previews"].items() if view not in drawn]
        return {"previews": [image if self._intact(image["ref"]) else {**image, "lost": True} for image in found], "contrasts": contrasts}

    def _intact(self, ref: str) -> bool:
        try:
            return bool(self.store.fetch_bytes(ref))
        except OSError:
            return False

    def barred(self, run_id: str, cost: dict[str, int], use: str | None = None, leave: dict[str, int] | None = None) -> str | None:
        """现在能否为这次运行新派发一项，leave 是还要留下多少。不能时返回原因，与真正派发时的拒绝相同。"""
        run = self._run(run_id)
        if use and use not in loads(run["grant_body"])["uses"]:
            return f"授权 {run['grant_id']} 不含用途 {use}"
        with self.store.read() as db:
            return self._barred(db, run, "", {"calls": 1, **cost}, leave)

    def balance(self, run_id: str) -> dict[str, int]:
        """授权范围内各项资源的可用余量。图片张数减去的是整个项目的累计用量，换授权不会重新起算。"""
        run = self._run(run_id)
        with self.store.read() as db:
            return self._balance(db, run)

    # ---- 四个入口 ----

    @entry
    def submit(self, task, again=None, leave: dict[str, int] | None = None) -> dict:
        """执行一项任务，等到完成或超时才返回。重复提交等待并返回同一笔记录，不另行发送。

        补缺、修正组包和用户要求重出都经此入口，again 写明前序请求 ID。leave 是发出之后至少还要留下的资源，不够就不发。
        """
        task = parse(ExecutionTask, task)
        again = None if again is None else parse(Reexecution, again)
        run = self._run(task.run_id)
        with self._leading(task.run_id) as leading:
            return self._execute(run, task, again, None, leading, leave)

    @entry
    def query(self, run_id: str, request_id: str | None = None) -> dict:
        """按运行 ID 查询，可选请求 ID 查看实发全文、原返和事件。不触发任何生成。"""
        return self._view(self._run(run_id), request_id)

    @entry
    def resume(self, run_id: str, request_id: str | None = None, decision=None, leave: dict[str, int] | None = None) -> dict:
        """对账结果不明项，安全重试确认未受理项，继续已登记未发项。附加执行只对账，指明请求才重发，leave 同 submit。

        结果不明到截止仍查不清、或执行次数已用尽的位置，凭用户 decision 放弃或再执行一次。
        """
        run = self._run(run_id)
        if decision is not None and request_id is None:
            raise Refused("INVALID_INPUT", "用户决定须指明请求 ID")
        with self.lead(run_id):
            if decision is not None:
                return self._decide(run, request_id, parse(Decision, decision))
            refused = []
            for row in self._rows(run, request_id):
                try:
                    self._recover(run, row["request_id"], request_id is not None, leave)
                except Refused as refusal:
                    refused.append(
                        {"request_id": row["request_id"], "status": refusal.status, "reason": refusal.reason}
                    )
            return {**self._view(run, request_id), "refused": refused}

    @entry
    def revoke(self, run_id: str, by: str, basis: str, request_id: str | None = None) -> dict:
        """登记撤权并停止范围内的新派发。指定请求时，撤销该请求所在的位置。

        重复撤销不重复登记，只对仍在途的请求再试一次取消。
        """
        run = self._run(run_id)
        self._user_only(run, by)
        parse(str, basis, "撤权依据")
        rows = self._rows(run, request_id)
        position = rows[0]["position"] if request_id else ""
        with self.store.write() as db:
            fresh = db.execute(
                "INSERT OR IGNORE INTO revocations VALUES (?, ?, ?, ?)", (run_id, position, by, basis)
            ).rowcount
            if fresh:
                event(db, run_id, request_id, "revoked", {"by": by, "basis": basis, "position": position}, self.clock())
            for row in db.execute("SELECT * FROM requests WHERE run_id = ? AND state = 'reserved'", (run_id,)).fetchall():
                if position in ("", row["position"]):
                    self._end(db, row, "cancelled", "撤权时尚未发出")
            db.execute("UPDATE requests SET stopping = 1 WHERE run_id = ? AND running AND ? IN ('', position)", (run_id, position))
        for row in self._rows(run, None):
            if row["running"] and position in ("", row["position"]) and not self._halt(row["request_id"], "执行端已确认停止"):
                with self.store.write() as db:
                    row = self._row(db, row["request_id"])
                    if row["running"]:
                        self._set(db, row, row["state"], "已撤权，执行端未确认停止")
        return self._view(run, None)

    @entry
    def raise_limits(self, run_id: str, key: str, add: dict[str, int], by: str, basis: str) -> dict:
        """用户明确给这份授权增加额度。只加数量，不改用途、期限和并发。同一个 key 在这份授权下只算一次，换运行提交也一样。"""
        run = self._run(run_id)
        self._user_only(run, by)
        add = parse(dict[str, int], add, "增加的额度")
        if not any(add.values()):
            raise Refused("INVALID_INPUT", "没有写明增加哪项额度")
        key = parse(str, key, "增额标识")
        ref = self.store.keep(canonical({"add": add, "by": by, "basis": parse(str, basis, "增额依据")}))
        with self.store.write() as db:
            known = {row["ref"] for row in self._increases(db, run) if row["key"] == key}
            if known - {ref}:
                raise Refused("CONFLICT", f"增额 {key} 已按不同内容登记过，另一次增额请换标识")
            if not known:
                self._note(db, run_id, "increase", key, ref)
        return {"balance": self.balance(run_id)}

    def follow_up(self, run_id: str, request_id: str, reason: str) -> ExecutionTask:
        """取回原任务，供以它为前序再执行。"""
        row = self._rows(self._run(run_id), request_id)[0]
        with self.store.read() as db:
            returns = self._returns(db, row, reason)
        return replace(parse(ExecutionTask, loads(self.store.fetch(row["task_ref"]))), returns=returns)

    def _returns(self, db, last, reason: str) -> ReturnContract:
        """再执行应有的返回约定：补缺只要所缺的项数，其他原因沿用该位置最初的约定。"""
        first = db.execute(
            "SELECT * FROM requests WHERE run_id = ? AND position = ? ORDER BY rowid LIMIT 1",
            (last["run_id"], last["position"]),
        ).fetchone()
        source = last if reason == "fill_gap" else first
        returns = parse(ExecutionTask, loads(self.store.fetch(source["task_ref"]))).returns
        if reason == "fill_gap" and last["state"] == "partial":
            return replace(returns, items=loads(last["result"])["missing"])
        return returns

    # ---- 核对 ----

    def _run(self, run_id: str):
        with self.store.read() as db:
            run = db.execute(
                "SELECT * FROM runs WHERE run_id = ? AND project = ? AND operator = ?",
                (run_id, self.project, self.operator),
            ).fetchone()
        if not run:
            raise Refused("NOT_FOUND", f"当前操作者和项目下没有运行 {run_id}")
        return run

    def _rows(self, run, request_id: str | None) -> list:
        with self.store.read() as db:
            rows = db.execute(
                "SELECT * FROM requests WHERE run_id = ? AND ? IN ('', request_id) ORDER BY rowid",
                (run["run_id"], request_id or ""),
            ).fetchall()
        if request_id and not rows:
            raise Refused("NOT_FOUND", f"运行 {run['run_id']} 下没有请求 {request_id}")
        return rows

    @staticmethod
    def _row(db, request_id: str):
        """在事务内重读一笔请求。"""
        return db.execute("SELECT * FROM requests WHERE request_id = ?", (request_id,)).fetchone()

    def _user_only(self, run, by: str) -> None:
        if by != run["operator"]:
            raise Refused("DENIED", "只有本次授权的操作者可以作此决定")

    def _bind(self, run, task: ExecutionTask) -> None:
        """H01：核任务与运行、授权、计划来源一致。"""
        grant = parse(Grant, loads(run["grant_body"]))
        if (task.project, task.operator, task.grant_id) != (run["project"], run["operator"], grant.id):
            raise Refused("DENIED", "任务的项目、操作者或授权与运行登记不一致")
        if task.use not in USES:
            raise Refused("UNSUPPORTED", f"本版不支持用途 {task.use}")
        if task.executor != self.executor.name:
            raise Refused("UNSUPPORTED", f"当前没有接入执行端 {task.executor}")
        if task.use not in grant.uses:
            raise Refused("DENIED", f"授权 {grant.id} 不含用途 {task.use}")
        if "calls" in task.cost:
            raise Refused("INVALID_INPUT", "calls 由 Harness 计入，不在 cost 中填写")
        if not task.returns.items:
            raise Refused("INVALID_INPUT", "返回约定至少为 1 项")
        self._bind_images(task)
        if "/" in task.task_id + task.slot:
            raise Refused("INVALID_INPUT", "任务 ID 和输出位置不能含 /")
        if run["kind"] == "standalone":
            if task.source or task.use in SUBJECTS:
                raise Refused("INVALID_INPUT", "独用运行的任务不应带搜索关联")
            return
        if task.use in SUBJECTS:
            kind, images = SUBJECTS[task.use]
            if task.source or task.task_id not in self.recorded(run["run_id"], kind):
                raise Refused("INVALID_INPUT", f"用途 {task.use} 的任务 ID 应是本次运行已登记的 {kind}，且不带计划关联")
            if task.use == "preview" and task.version != task.task_id:
                raise Refused("INVALID_INPUT", "预览图的任务 ID 和版本应是同一个候选版本")
            if (task.returns.items, task.returns.images) != (1, images):
                raise Refused("INVALID_INPUT", f"用途 {task.use} 每次返回 1 项，带 {images} 张图")
            return
        if not task.source:
            raise Refused("INVALID_INPUT", "搜索运行的任务缺少计划关联，不能改按独用受理")
        if task.returns.items != 1:
            raise Refused("INVALID_INPUT", "搜索的每个输出位置只接纳一份方案")
        with self.store.read() as db:
            self._bind_plan(db, run, task)

    def _bind_plan(self, db, run, task: ExecutionTask, request_id: str | None = None) -> None:
        """任务须是它所占机会现行的那一项，依据也没有改过。登记、重发和执行端收下时，都在写事务里核。request_id 是正要收下的那一笔。"""
        plan, ref = self._current(db, run["run_id"]) or (None, None)
        if ref is None or ref != task.source.plan_ref:
            raise Refused("INVALID_INPUT", "任务引用的计划不是本次运行已保存的计划")
        wanted = (task.source.batch, task.source.opportunity, task.task_id, task.source.task_ref)
        row = next((r for r in plan.rows if (r.batch, r.opportunity, r.task_id, r.task_ref) == wanted), None)
        if not row:
            raise Refused("INVALID_INPUT", "任务与计划中该机会的 TaskSpec 或版本不一致")
        place = f"{row.batch}/{row.opportunity}"
        if row.replaces and not self._begun(db, run["run_id"], place, request_id):
            known = db.execute("SELECT ref FROM records WHERE run_id = ? AND kind = 'assignment' AND key = ?", (run["run_id"], place)).fetchone()
            self._unchanged(db, run["run_id"], loads(self.store.fetch(known["ref"])).get("relies", {}))
        outputs = next(t.outputs for t in plan.tasks if t.id == task.task_id)
        if task.slot not in {f"s{i}" for i in range(1, outputs + 1)}:
            raise Refused("INVALID_INPUT", f"输出位置 {task.slot} 超出该行的 {outputs} 份上限")

    def _bind_images(self, task: ExecutionTask) -> None:
        """核收图和出图是否在执行端能力、用途和额度之内。做不到就拒绝，不改按文字任务执行。"""
        if not task.images and not task.returns.images:
            return
        if task.returns.images > 1:
            raise Refused("UNSUPPORTED", "每项最多返回一张图，多个视图请分成多项或多个请求")
        limits, wanted = self.executor.capabilities.images, task.returns.items * task.returns.images
        if not limits:
            raise Refused("UNSUPPORTED", f"执行端 {self.executor.name} 不能收图或出图")
        if wanted and task.use not in ("image_task", "preview", "probe"):
            raise Refused("INVALID_INPUT", f"用途 {task.use} 不出图，要出图须用 image_task、preview 或 probe 并取得授权")
        if task.cost.get("images", 0) < wanted:
            raise Refused("INVALID_INPUT", f"约定出图 {wanted} 张，cost 里的 images 不能少于这个数")
        most = limits.references if wanted else limits.inputs
        if len(task.images) > most:
            raise Refused("UNSUPPORTED", f"执行端一次最多收 {most} 张图，任务带了 {len(task.images)} 张")
        self._outbound_images(task)

    def _outbound_images(self, task: ExecutionTask) -> tuple[OutboundImage, ...]:
        """逐张核对登记的版本、校验值、尺寸和原件，按任务写明的次序交给执行端。"""
        found, limits = [], self.executor.capabilities.images
        for number, image in enumerate(task.images, 1):
            name = f"第 {number} 张图 {image.source} 版本 {image.version}"
            known = self.recall("image", canonical([image.source, image.version]))
            if not known:
                raise Refused("DENIED", f"{name} 没有在本项目登记")
            if (known["ref"], known["media_type"]) != (image.ref, image.media_type):
                raise Refused("INVALID_INPUT", f"{name} 与登记的文件不符")
            if max(known["width"], known["height"]) > limits.edge or known["width"] * known["height"] > limits.pixels:
                raise Refused("UNSUPPORTED", f"{name} 为 {known['width']}×{known['height']}，超过执行端能原样接收的大小，请缩小后登记为新版本")
            try:
                self.store.fetch_bytes(image.ref)
            except OSError as error:
                raise Refused("INVALID_INPUT", f"{name} 的原件无法读回：{error}")
            found.append(OutboundImage(image.ref, image.media_type, str(self.store.originals / image.ref)))
        return tuple(found)

    def _keep_images(self, receipt: Receipt) -> list[dict]:
        """先把返回的每张图存成原件再核验。坏图也留下原件，写明原因。读不到的只记原因。"""
        kept = []
        for number, image in enumerate(receipt.images, 1):
            entry = {"item": image.item}
            try:
                data = Path(image.path).read_bytes()
                entry["ref"] = self.store.keep(data)
                entry.update(inspect(data))
            except OSError as error:
                entry["reason"] = f"第 {number} 张返回图读不到：{error.strerror or error}"
            except ContractError as error:
                entry["reason"] = f"第 {number} 张返回图不可用：{error}"
            kept.append(entry)
        return kept

    def _mine(self, row) -> bool:
        """这笔请求是否由当前接入的执行端负责。"""
        return loads(self.store.fetch(row["task_ref"]))["executor"] == self.executor.name

    def _authorize(self, db, run, position: str) -> None:
        """H02：撤权优先于一切快照，授权到期即失效。"""
        revoked = db.execute(
            "SELECT basis FROM revocations WHERE run_id = ? AND position IN ('', ?)", (run["run_id"], position)
        ).fetchone()
        if revoked:
            raise Refused("DENIED", f"已撤权：{revoked['basis']}")
        if self._remaining(db, run) <= 0:
            raise Refused("DENIED", "授权已到期")

    def _remaining(self, db, run) -> float:
        return self._expires(db, run) - self.clock()

    @staticmethod
    def _expires(db, run) -> float:
        """授权到期的时刻，从该授权首次登记起算。"""
        since = db.execute(
            "SELECT MIN(opened_at) FROM runs WHERE project = ? AND grant_id = ?", (run["project"], run["grant_id"])
        ).fetchone()[0]
        return since + loads(run["grant_body"])["valid_s"]

    @staticmethod
    def _increases(db, run) -> list:
        """同一授权下登记过的全部增额，不论从哪个运行提交。"""
        return db.execute(
            "SELECT c.key, c.ref FROM records c JOIN runs r USING (run_id) WHERE r.project = ? AND r.grant_id = ? AND c.kind = 'increase'",
            (run["project"], run["grant_id"]),
        ).fetchall()

    def _occupying(self, db, run) -> list:
        """占着并发的执行：本授权下尚未结束的，加上本项目其他授权下查不清的、要求停止而未确认的。后两种不因换授权而不算。"""
        return db.execute(
            "SELECT q.request_id, q.run_id, q.stopping OR q.state IN ('unknown', 'unresolved', 'abandoned') AS stuck"
            " FROM requests q JOIN runs r USING (run_id) WHERE r.project = ? AND q.running AND (r.grant_id = ? OR stuck)"
            " ORDER BY q.rowid",
            (run["project"], run["grant_id"]),
        ).fetchall()

    def _balance(self, db, run) -> dict[str, int]:
        """本授权的上限加增额，减去占用。图片张数减项目累计，其余只减本授权下的。"""
        left = dict(loads(run["grant_body"])["limits"])
        for row in self._increases(db, run):
            for name, amount in loads(self.store.fetch(row["ref"]))["add"].items():
                left[name] = left.get(name, 0) + amount
        for row in db.execute(
            "SELECT q.hold, r.grant_id = ? AS mine FROM requests q JOIN runs r USING (run_id) WHERE r.project = ?",
            (run["grant_id"], run["project"]),
        ).fetchall():
            for name, amount in loads(row["hold"]).items():
                if row["mine"] or (name == "images" and name in left):
                    left[name] = left.get(name, 0) - amount
        return left

    def _afford(self, db, run, position: str, need: dict[str, int], decided: bool = False, leave: dict[str, int] | None = None) -> None:
        """H05、H09：该位置的执行次数、各项资源和并发都够才放行。次数用尽后凭用户决定可再执行。要用到的资源还得留下 leave。"""
        if not decided and self._sends(db, run, position) >= MOST_SENDS:
            raise Refused("LIMIT", f"该位置已执行 {MOST_SENDS} 次，再要执行须由用户决定")
        left, leave = self._balance(db, run), leave or {}
        short = [
            f"{name} 需要 {amount}，{f'另须留下 {leave[name]}，' if leave.get(name) else ''}可用 {left.get(name, 0)}"
            for name, amount in need.items() if amount + (leave.get(name, 0) if amount else 0) > left.get(name, 0)]
        if short:
            raise Refused("LIMIT", "余量不足：" + "；".join(short))
        most = loads(run["grant_body"])["concurrency"]
        busy = self._occupying(db, run)
        if len(busy) >= most:
            stuck = "、".join(f"{row['request_id']}（运行 {row['run_id']}）" for row in busy if row["stuck"])
            way = f"。其中结果不明或未确认停止的有 {stuck}，对它所在的运行执行 resume，核实已停止就会让出" if stuck else "，须先等它结束"
            raise Refused("LIMIT", f"尚未核实结束的执行已达并发上限 {most}{way}")

    def _barred(self, db, run, position: str, need: dict[str, int] | None, leave: dict[str, int] | None = None) -> str | None:
        """此刻在该位置上再派发一次会被拒绝的原因。need 为 None 时只核授权。"""
        try:
            self._authorize(db, run, position)
            if need is not None:
                self._afford(db, run, position, need, leave=leave)
        except Refused as refusal:
            return refusal.reason

    # ---- 登记与发送 ----

    def _execute(
        self, run, task: ExecutionTask, again: Reexecution | None, decision: Decision | None, leading: bool = True,
        leave: dict[str, int] | None = None,
    ) -> dict:
        self._bind(run, task)
        text = assemble(task)
        task_ref, sent_ref = self.store.keep(canonical(task)), self.store.keep(text)
        place = f"{task.source.batch}/{task.source.opportunity}" if task.source else task.task_id
        position = f"{place}/{task.slot}"
        predecessor = again.predecessor if again else None
        request_id = "R-" + digest([self.project, task.run_id, position, predecessor])[:24]
        need = {"calls": 1, **task.cost}
        with self._turn(request_id):
            with self.store.write() as db:
                old = self._row(db, request_id)
                if old and old["task_ref"] != task_ref:
                    raise Refused("CONFLICT", f"请求 {request_id} 已登记过不同的内容或版本")
                if not old:
                    if not leading:
                        raise Refused("CONFLICT", f"运行 {run['run_id']} 正由另一会话推进，请等它结束后再试")
                    self._authorize(db, run, position)
                    if task.source:
                        self._bind_plan(db, run, task)
                    moved = bool(again) and self._may_follow(db, run, position, task, again, decision)
                    self._afford(db, run, position, need, moved or decision is not None, leave)
                    db.execute(
                        "INSERT INTO requests (request_id, run_id, position, predecessor, reason, task_ref, sent_ref,"
                        " state, need, hold) VALUES (?, ?, ?, ?, ?, ?, ?, 'reserved', ?, ?)",
                        (request_id, run["run_id"], position, predecessor, again and again.reason, task_ref, sent_ref,
                         canonical(need), canonical(need)),
                    )
                    if decision:
                        event(db, run["run_id"], predecessor, "decision", decision, self.clock())
                    event(db, run["run_id"], request_id, "reserved",
                          {"position": position, "again": again, "task": task_ref, "need": need}, self.clock())
            if not old:
                self._dispatch(run, request_id)
        return self._view(run, request_id)

    def _may_follow(
        self, db, run, position: str, task: ExecutionTask, again: Reexecution, decision: Decision | None
    ) -> bool:
        """H09：再执行须以同一位置上已结束的一笔为前序，且每笔只能被接续一次。

        返回是否只是换了任务：前序从未被收下，这个机会现在改做另一项。这是头一次做这一项，不算重发，不用请用户决定。
        """
        last = self._row(db, again.predecessor)
        if not last or (last["run_id"], last["position"]) != (run["run_id"], position):
            raise Refused("INVALID_INPUT", "前序请求不在同一运行的同一位置")
        if last["state"] in IN_FLIGHT:
            raise Refused("CONFLICT", "前序结果不明或仍在途，先用 resume 对账")
        if last["state"] in ("cancelled", "abandoned"):
            raise Refused("CONFLICT", f"前序状态为 {last['state']}，不能再执行")
        moved = self._taken(db, last) is False and loads(self.store.fetch(last["task_ref"]))["task_id"] != task.task_id
        if last["state"] == "not_accepted" and not (decision or moved):
            raise Refused("CONFLICT", "前序确认未受理，用 resume 沿用原身份重试，次数用尽后由用户决定")
        if last["state"] == "unresolved" and not decision:
            raise Refused("LIMIT", "结果不明已到截止，须由用户决定放弃，或接受可能重复扣费后再执行一次")
        if again.reason == "fill_gap":
            if last["visibility"] == "mismatch":
                raise Refused("CONFLICT", "前序送达不符，原返已作废，应按 packaging_error 整份再执行")
            if last["state"] == "received":
                raise Refused("CONFLICT", "前序没有缺项")
        returns = self._returns(db, last, again.reason)
        if task.returns != returns:
            raise Refused("INVALID_INPUT", f"再执行须沿用原返回约定：{returns.items} 项，每项含 {'、'.join(returns.fields)}")
        return moved

    def _sends(self, db, run, position: str) -> int:
        return db.execute(
            "SELECT SUM(attempts) FROM requests WHERE run_id = ? AND position = ?", (run["run_id"], position)
        ).fetchone()[0] or 0

    def _dispatch(self, run, request_id: str) -> None:
        """发送前再核一次授权，再把状态改为已发出，然后发送并等到完成或超时。"""
        row = self._rows(run, request_id)[0]
        task = parse(ExecutionTask, loads(self.store.fetch(row["task_ref"])))
        outbound = Outbound(request_id, self.store.fetch(row["sent_ref"]), task.returns, self._outbound_images(task))
        with self.store.write() as db:
            row = self._row(db, request_id)
            if row["state"] != "reserved":
                return
            try:
                self._authorize(db, run, row["position"])
            except Refused as refusal:
                self._end(db, row, "cancelled", refusal.reason)
                return
            expires = self.clock() + self._remaining(db, run)
            db.execute("UPDATE requests SET attempts = attempts + 1 WHERE request_id = ?", (request_id,))
            self._set(
                db, row, "sent", None, attempt=row["attempts"] + 1, sent_ref=row["sent_ref"],
                capabilities=self.executor.capabilities, delivery="pending",
            )
        failure: list[Exception] = []
        barred: list[Refused] = []
        lease = self.store.lease(run["run_id"])

        @contextmanager
        def accepting():
            """先登记开始送达，再在一个写事务里核授权、单次截止和现行任务，由执行端收下，记下实际受理时刻。"""
            with self.store.write() as db:
                event(db, run["run_id"], request_id, "delivering", {}, self.clock())
            with self.store.write() as db:
                try:
                    self._authorize(db, run, row["position"])
                    if time.monotonic() >= deadline:
                        raise Refused("DENIED", "等待已到时，未被收下")
                    if task.source:
                        try:
                            self._bind_plan(db, run, task, request_id)
                        except Refused as refusal:
                            raise Refused("CONFLICT", f"执行端收下之前，这个机会该做的已经变了：{refusal.reason}")
                except Refused as refusal:
                    barred.append(refusal)
                    raise
                yield
                late = time.monotonic() >= deadline
                event(db, run["run_id"], request_id, "accepted", {"late": late}, self.clock())

        def work():
            try:
                self._receive(request_id, self.executor.send(outbound, timeout, accepting))
            except Exception as error:
                if barred:
                    with self.store.write() as db:
                        event(db, run["run_id"], request_id, "untaken", {"note": barred[0].reason}, self.clock())
                    # 授权和时限不会再放行，任务或依据变了的还可以按现在的重新决定。
                    outcome = "not_accepted" if barred[0].status == "CONFLICT" else "cancelled"
                    self._receive(request_id, Receipt(outcome, reason=barred[0].reason))
                else:
                    failure.append(error)
            finally:
                self._sending.discard(request_id)
                lease.release()

        # 执行端没有返回之前，这个会话不交出推进权。
        lease.acquire(0)
        self._sending.add(request_id)
        timeout = max(min(loads(run["grant_body"])["request_timeout_s"], expires - self.clock()), 0)
        deadline = time.monotonic() + timeout
        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(timeout)
        if worker.is_alive():
            if not self._halt(request_id, f"超过 {timeout:g} 秒，执行端已确认停止"):
                self._unknown(run, request_id, f"等待超过 {timeout:g} 秒，执行端未确认停止")
        elif failure:
            self._unknown(run, request_id, f"没有取得可确认的回执：{failure[0]}")
        elif barred and barred[0].status == "CONFLICT":
            raise barred[0]

    # ---- 回执、对账与结算 ----

    def _set(
        self, db, row, state: str, note: str | None, hold=None, settled=None, running=None, **detail
    ) -> None:
        db.execute(
            "UPDATE requests SET state = ?, note = ?, hold = COALESCE(?, hold), settled = COALESCE(?, settled),"
            " running = COALESCE(?, running) WHERE request_id = ?",
            (state, note, hold, settled, running, row["request_id"]),
        )
        event(db, row["run_id"], row["request_id"], state, {"note": note, **dump(detail)}, self.clock())

    def _end(self, db, row, state: str, note: str | None, free: bool = True) -> None:
        """核实没有执行或已经停止：让出并发，已发送的次数不退。不计费的释放资源，费用不清楚的按预留上界计。"""
        spent = canonical({"calls": row["attempts"]}) if free else row["hold"]
        if row["state"] == "reserved":
            event(db, row["run_id"], row["request_id"], "untaken", {"note": note}, self.clock())
        self._set(db, row, state, note, hold=spent, settled=spent, running=0)

    def _halt(self, request_id: str, note: str) -> bool:
        """请执行端停止一笔尚未核实结束的执行，返回是否确认停止。

        先登记再请求：取消可能已在执行端生效而结论没有传回，此后不能再用这个身份重试。
        """
        if not self.executor.capabilities.cancel:
            return False
        with self.store.write() as db:
            row = self._row(db, request_id)
            if not row["running"]:
                return True
            if not self._mine(row):
                return False
            db.execute("UPDATE requests SET stopping = 1 WHERE request_id = ?", (request_id,))
        try:
            receipt = parse(Receipt | None, self.executor.cancel(request_id))
        except Exception:
            receipt = None
        if not receipt or receipt.outcome not in ("cancelled", "stopped"):
            return False
        self._receive(request_id, receipt, note)
        return True

    def _stopped(self, db, row, note: str | None, free: bool) -> None:
        """已确认停止。无论由超时、撤权、用户决定还是执行端回报得知，结论都一样。"""
        if not row["running"]:
            return
        state = row["state"] if row["state"] in CLOSED else "failed"
        if state != "abandoned":
            try:
                self._authorize(db, self._run(row["run_id"]), row["position"])
            except Refused:
                state = "cancelled"
        self._end(db, row, state, note if free else f"{note or '执行端已确认停止'}。没有结果，费用按预留上界计", free)

    def _unknown(self, run, request_id: str, why: str) -> None:
        with self.store.write() as db:
            row = self._row(db, request_id)
            if row["state"] == "sent":
                until = self.clock() + loads(run["grant_body"])["reconcile_s"]
                db.execute("UPDATE requests SET reconcile_by = ? WHERE request_id = ?", (until, request_id))
                self._set(db, row, "unknown", why)

    def _receive(self, request_id: str, receipt: Receipt, note: str | None = None) -> None:
        """先存原返再拆分和结算。停位或放弃之后才到的，只留证据并更正费用。note 是主动要求停止的原因。"""
        receipt = parse(Receipt, receipt)
        raw_ref, images = None if receipt.raw is None else self.store.keep(receipt.raw), self._keep_images(receipt)
        early = receipt.outcome == "cancelled" and self._undelivered(request_id)
        with self.store.write() as db:
            row = self._row(db, request_id)
            if not row["running"]:
                return
            if early:
                event(db, row["run_id"], request_id, "untaken", {"note": note or receipt.reason}, self.clock())
            task = parse(ExecutionTask, loads(self.store.fetch(row["task_ref"])))
            if images and receipt.outcome == "stopped":
                # 停止之前已经出好的图留作证据。费用按预留上界计，实际收到的图更多时按收到的计。
                hold = loads(row["hold"])
                hold["images"] = max(hold.get("images", 0), len(images))
                db.execute("UPDATE requests SET result = ?, hold = ? WHERE request_id = ?",
                           (canonical(split(None, task.returns, None, images)), canonical(hold), request_id))
                row = self._row(db, request_id)
            late = row["state"] in CLOSED
            if receipt.outcome in ("cancelled", "stopped") or (receipt.outcome == "not_accepted" and row["stopping"]):
                self._stopped(db, row, note or receipt.reason, receipt.outcome != "stopped")
                return
            if receipt.outcome == "not_accepted":
                self._end(db, row, row["state"] if late else "not_accepted", receipt.reason)
                return
            need = loads(row["need"])
            # 没有报告的资源按预留上界结算。实际收到的图比报告的多时，按收到的计。
            actual = {**need, **(receipt.usage or {}), "calls": row["attempts"]}
            if images:
                actual["images"] = max(actual.get("images", 0), len(images))
            result = split(
                receipt.raw if receipt.outcome == "completed" else None, task.returns, content if task.source else None, images)
            state = "failed" if receipt.outcome == "failed" else "partial" if result["missing"] else "received"
            visibility = self._visibility(row, task, receipt)
            db.execute(
                "UPDATE requests SET raw_ref = ?, visibility = ?, result = ?, metered = ? WHERE request_id = ?",
                (raw_ref, visibility, canonical(result), canonical(receipt.metered or {}), request_id),
            )
            settled = canonical(actual)
            self._set(
                db, row, row["state"] if late else state,
                "停位或决定之后才到的结果，只用于对账，不采用" if late else receipt.reason, settled, settled, 0,
                raw=raw_ref, visibility=visibility, usage=receipt.usage, metered=receipt.metered,
                **({"received_images": receipt.received_images} if task.images else {}),
                over={k: v for k, v in actual.items() if k != "calls" and v > need.get(k, 0)},
            )

    @staticmethod
    def _visibility(row, task: ExecutionTask, receipt: Receipt) -> str:
        """执行端收到的文字和每张图是否与实发一致，包括次序。有一处不符即不符，有一处不能核实即未知。"""
        pairs = [(receipt.received_digest or None, row["sent_ref"])]
        if task.images:
            pairs.append((receipt.received_images, tuple(image.ref for image in task.images)))
        if any(got is not None and got != sent for got, sent in pairs):
            return "mismatch"
        return "unknown" if any(got is None for got, _ in pairs) else "confirmed"

    def _undelivered(self, request_id: str) -> bool:
        """最近一次发送是否还没有开始送达。旧版的发送没有 delivery 标记，不作结论。"""
        with self.store.read() as db:
            last = db.execute(
                "SELECT kind FROM events WHERE request_id = ? AND (kind = 'delivering' OR"
                " kind = 'sent' AND json_extract(body, '$.delivery') = 'pending') ORDER BY seq DESC LIMIT 1",
                (request_id,),
            ).fetchone()
        return bool(last) and last["kind"] == "sent"

    def _lookup(self, request_id: str, sending: bool) -> None:
        if not self.executor.capabilities.lookup:
            return
        try:
            receipt = parse(Receipt | None, self.executor.lookup(request_id))
        except Exception:
            return
        # 发送还没有返回时，查无此请求可能只是尚未到达。
        if receipt and not (sending and receipt.outcome == "not_accepted"):
            self._receive(request_id, receipt)

    def _recover(self, run, request_id: str, named: bool = False, leave: dict[str, int] | None = None) -> None:
        """H08：按已提交状态恢复一笔请求。没有指明（named）的，不该自行重发的只对账，登记了还没发的退回未受理，让出占用。

        推进权在手，且本会话没有等着执行端返回，就说明没有别人在处理它。
        """
        with self._turn(request_id):
            row = self._rows(run, request_id)[0]
            mine = not (row["running"] or row["state"] == "not_accepted") or self._mine(row)
            sending = request_id in self._sending
            if row["running"] and row["state"] != "reserved":
                if not sending and self._undelivered(request_id):
                    self._receive(request_id, Receipt("not_accepted", reason="发送方在交给执行端之前中断，从未受理"))
                else:
                    if not sending:
                        self._unknown(run, request_id, "执行进程已中断，没有回执")
                    if mine:
                        self._lookup(request_id, sending)
            # 对账可能刚查明从未受理，所以要不要重发按对账之后的状态定。
            row = self._rows(run, request_id)[0]
            idle = not named and row["state"] in ("reserved", "not_accepted") and self._needless(run, row)
            with self.store.write() as db:
                row = self._row(db, request_id)
                if idle and row["state"] == "reserved":
                    self._end(db, row, "not_accepted", "还没有发出就中断，从未受理")
                    row = self._row(db, request_id)
                ready = row["state"] == "reserved"
                if row["state"] == "unknown" and self.clock() >= row["reconcile_by"]:
                    self._set(db, row, "unresolved", "到截止仍查不清，按预留上界计费，等用户决定", settled=row["hold"])
                replaced = db.execute("SELECT 1 FROM requests WHERE predecessor = ?", (request_id,)).fetchone()
                retry = row["state"] == "not_accepted" and not replaced and not idle
                waiting = row["running"] or retry
                if (ready or retry) and mine and (task := parse(ExecutionTask, loads(self.store.fetch(row["task_ref"])))).source:
                    self._bind_plan(db, run, task)
                if retry and mine:
                    self._authorize(db, run, row["position"])
                    need = loads(row["need"])
                    self._afford(db, run, row["position"], need, leave=leave)
                    db.execute("UPDATE requests SET settled = NULL WHERE request_id = ?", (request_id,))
                    hold = canonical({**need, "calls": row["attempts"] + 1})
                    self._set(db, row, "reserved", "确认未受理，沿用原身份重试", hold=hold, running=1)
                    ready = True
            # 截止停位是本地的事，不依赖执行端。需要执行端的，只找任务指定的那一个。
            if waiting and not mine:
                raise Refused("UNSUPPORTED", f"该请求由其他执行端负责，当前接入的是 {self.executor.name}，没有向它查询或发送")
            if ready:
                self._dispatch(run, request_id)

    def _needless(self, run, row) -> bool:
        """没有发出或没有被受理的，resume 是否不该自行重发。"""
        task = loads(self.store.fetch(row["task_ref"]))
        if task["source"]:
            with self.store.read() as db:
                return self._movable(db, run["run_id"], row)
        return task["use"] in EXTRA or (
            task["use"] == "preview" and task["task_id"] not in {item["id"] for item in self.candidates(run["run_id"])["candidates"]})

    def _decide(self, run, request_id: str, decision: Decision) -> dict:
        self._user_only(run, decision.by)
        row = self._rows(run, request_id)[0]
        if row["state"] == "unresolved" and row["running"]:
            self._halt(request_id, "用户决定时，执行端已确认停止")
        if decision.choice == "abandon":
            with self.store.write() as db:
                row = self._row(db, request_id)
                state = row["state"]
                if state == "unresolved":
                    event(db, run["run_id"], request_id, "decision", decision, self.clock())
                    self._set(db, row, "abandoned", decision.basis)
                elif state not in ("abandoned", "cancelled"):
                    raise Refused("CONFLICT", f"请求状态为 {state}，只有结果不明已到截止的位置才需要决定放弃")
            return self._view(run, request_id)
        reason = self._next_reason(row)
        task = self.follow_up(run["run_id"], request_id, reason)
        return self._execute(run, task, Reexecution(request_id, reason), decision)

    @staticmethod
    def _next_reason(row) -> str:
        """以这一笔为前序再执行时的原因。补缺没有得到结果的，接着补缺，不重出已有的完整项。"""
        if row["visibility"] == "mismatch":
            return "packaging_error"
        if row["state"] == "partial" or (row["reason"] == "fill_gap" and row["state"] != "received"):
            return "fill_gap"
        return "user_request"

    # ---- 查询 ----

    def _view(self, run, request_id: str | None) -> dict:
        """同一时刻的完整视图，全部取自一次读取。"""
        with self.store.read() as db:
            rows = db.execute("SELECT * FROM requests WHERE run_id = ? ORDER BY rowid", (run["run_id"],)).fetchall()
            balance = self._balance(db, run)
            records = db.execute("SELECT kind, key, ref FROM records WHERE run_id = ?", (run["run_id"],)).fetchall()
            revoked = db.execute(
                "SELECT position, decided_by, basis FROM revocations WHERE run_id = ?", (run["run_id"],)
            ).fetchall()
            expires = self._expires(db, run)
            started = db.execute("SELECT MIN(at) FROM events WHERE run_id = ? AND kind = 'reserved'", (run["run_id"],)).fetchone()[0]
            events = db.execute(
                "SELECT kind, body, at FROM events WHERE run_id = ? AND request_id = ? ORDER BY seq",
                (run["run_id"], request_id),
            ).fetchall()
            chains: dict[str, list] = {}
            for row in rows:
                chains.setdefault(row["position"], []).append(row)
            # 已登记未发的和等用户决定的，占用还没有结算，只核授权。
            barred = {
                key: self._barred(db, run, key, None if chain[-1]["state"] in ("reserved", "unresolved") else loads(chain[-1]["need"]))
                for key, chain in chains.items()
            }
            taken = {row["request_id"]: self._taken(db, row) for row in rows}
            movable = {key for key, chain in chains.items() if chain[-1]["state"] in ("reserved", "not_accepted") and self._movable(db, run["run_id"], chain[-1])}
        chosen = next((row for row in rows if row["request_id"] == request_id), None)
        if request_id and not chosen:
            raise Refused("NOT_FOUND", f"运行 {run['run_id']} 下没有请求 {request_id}")
        view = {
            "run_id": run["run_id"], "project": run["project"], "kind": run["kind"], "balance": balance, "started_at": started, "expires_at": expires,
            "revoked": [{"position": r["position"] or "整个运行", "by": r["decided_by"], "basis": r["basis"]} for r in revoked],
        }
        if request_id is None:
            view["records"] = {f"{r['kind']}/{r['key']}": r["ref"] for r in records}
            view["positions"] = [
                self._position(position, chain, barred[position], taken, position in movable) for position, chain in sorted(chains.items())]
            return view
        view["request"] = {
            **self._summary(chosen, taken),
            "task": loads(self.store.fetch(chosen["task_ref"])),
            "sent_text": self.store.fetch(chosen["sent_ref"]),
            "raw": chosen["raw_ref"] and self.store.fetch(chosen["raw_ref"]),
            "events": [{"kind": e["kind"], "at": e["at"], **loads(e["body"])} for e in events],
        }
        name = chosen["position"]
        view["position"] = self._position(name, chains[name], barred[name], taken, name in movable)
        return view

    @staticmethod
    def _summary(row, taken: dict) -> dict:
        """taken 是执行端有没有收下，假是能证明从未收下，空是说不清。"""
        return {
            "request_id": row["request_id"], "position": row["position"], "state": row["state"],
            "predecessor": row["predecessor"], "reason": row["reason"], "attempts": row["attempts"], "taken": taken[row["request_id"]],
            "note": row["note"], "running": bool(row["running"]), "visibility": row["visibility"], "reserved": loads(row["need"]),
            "settled": loads(row["settled"]), "metered": loads(row["metered"]), "result": loads(row["result"]),
            "task_ref": row["task_ref"], "sent_ref": row["sent_ref"], "raw_ref": row["raw_ref"],
        }

    def _position(self, position: str, chain: list, barred: str | None, taken: dict, movable: bool) -> dict:
        """采用哪些完整项：从最新一笔往前取。补缺放回前序所缺的位置，重出未得结果时仍用前序，
        送达不符或已按组包错误作废的原返不采用。
        下一步需要派发而现在不能派发时，barred 写明原因，next 不再建议执行。"""
        items, state = {}, chain[-1]["state"]
        for row in reversed(chain):
            if row["result"] and row["visibility"] != "mismatch" and row["state"] in ("received", "partial"):
                found = loads(row["result"])
                found["complete"] = [{"request_id": row["request_id"], **item} for item in found["complete"]]
                items = place(found, items)
            if row["reason"] == "packaging_error" or (items and row["reason"] != "fill_gap"):
                break
        latest = chain[-1]["request_id"]
        redo = f"以 {latest} 为前序再执行（{self._next_reason(chain[-1])}）"
        mismatch, task = chain[-1]["visibility"] == "mismatch", loads(self.store.fetch(chain[0]["task_ref"]))
        use = task["use"]
        if mismatch and state in ("received", "partial"):
            hint = f"执行端收到的内容与实发不符，原返保留但不采用，{redo}"
        else:
            hint = {
                "reserved": "尚未发出，resume 可继续",
                "sent": "执行中。若执行进程已中断，resume 会先对账",
                "partial": f"缺项可{redo}",
                "failed": f"可{redo}",
                "not_accepted": "确认未受理，仍需要时会沿用原身份重试" if use in EXTRA else "确认未受理，resume 会沿用原身份重试",
                "unknown": "结果不明，resume 会先对账",
                "unresolved": "请用户决定：放弃，或接受可能重复扣费后再执行一次",
            }.get(state)
        if movable:
            hint = "执行端从未收下，不算派发。接下来发哪一项，由 resume 按现在的依据决定"
        if state not in ("reserved", "partial", "failed", "not_accepted", "unresolved") and not (mismatch and state == "received"):
            barred = None
        if barred:
            hint = f"{'请用户决定是否放弃。' if state == 'unresolved' else ''}现在不能再执行：{barred}"
        return {
            "position": position, "use": use, "executor": task["executor"], "state": state, "items": [items[slot] for slot in sorted(items)], "next": hint, "barred": barred,
            "running": [row["request_id"] for row in chain if row["running"]],
            # 最新一笔自己收齐才算完成，沿用前序结果不算。
            "complete": state == "received" and not mismatch,
            "requests": [self._summary(row, taken) for row in chain],
        }
