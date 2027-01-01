"""只读一次运行的账本和原件，串成从委托到交付的一条线，并另行核对几项事实。

直接读 SQLite 和原件，不经过 studio 的代码：核对用的预期不能出自被核的同一段程序。
数据库以只读且不加锁的方式打开，运行目录里不会多出任何文件。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

SUFFIX = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
SHORT = 14
LISTS = ("delivery", "rehearsal-delivery")
STEP = 8  # 账本每一步的记号留几个字


class Denied(Exception):
    """这次运行不属于登记的操作者，或没有获准展示。"""


class Originals:
    """按内容摘要取原件。取不到或内容不符的记进 lost，不拿别的顶替。"""

    def __init__(self, home: Path):
        self.home, self.lost, self.files = home, {}, {}

    def raw(self, ref: str | None) -> bytes | None:
        if not ref:
            return None
        try:
            data = (self.home / "originals" / ref).read_bytes()
        except OSError:
            self.lost[ref] = "原件不在"
            return None
        if hashlib.sha256(data).hexdigest() != ref:
            self.lost[ref] = "原件内容与登记的摘要不符"
            return None
        return data

    def text(self, ref: str | None) -> str | None:
        data = self.raw(ref)
        return None if data is None else data.decode("utf-8", "replace")

    def json(self, ref: str | None):
        text = self.text(ref)
        try:
            return None if text is None else json.loads(text)
        except ValueError:
            self.lost[ref] = "原件不是可读的 JSON"
            return None

    def picture(self, ref: str | None, kind: str = "image/png") -> str | None:
        """登记一张要复制到网页旁边的图，返回文件名。"""
        if self.raw(ref) is None:
            return None
        self.files[ref] = f"{ref[:20]}.{SUFFIX.get(kind, 'png')}"
        return self.files[ref]


class Shelf:
    """接收核验（studio.receive）要的两样读法，只读这一份账本，不打开 Harness。原件不在的照样报错，不当成没有登记。"""

    def __init__(self, records: list[dict], rows: list[dict], kept: Originals):
        self.records, self.rows, self.kept = records, rows, kept

    def _fetch(self, ref: str) -> bytes:
        data = self.kept.raw(ref)
        if data is None:
            raise OSError(f"{ref[:12]} {self.kept.lost[ref]}")
        return data

    def recorded(self, _run: str, kind: str) -> dict:
        return {row["key"]: json.loads(self._fetch(row["ref"])) for row in self.records if row["kind"] == kind}

    def open_image(self, run_id: str, ref: str) -> dict:
        known = [*self.recorded(run_id, "image").values(), *(image for row in self.rows for image in (_loads(row["result"]) or {}).get("images", []))]
        if all(item.get("ref") != ref for item in known):
            return {"status": "NOT_FOUND"}
        try:
            return {"status": "OK", "data": self._fetch(ref)}
        except OSError:
            return {"status": "INVALID_INPUT"}


def receipts(run_id: str, deliveries: dict[str, dict | None], shelf: Shelf) -> dict[str, dict]:
    """每份清单从接收的一侧核一遍。用的就是选稿页那一套，这里不另写一份。核不了的写明原因，不算交出，也不算没有交出。
    登记过、现在读不到的清单（值为空）也留在名单里，不当成没有列过。"""
    found, refs = {}, {row["key"]: row["ref"] for row in shelf.records if row["kind"] in LISTS}
    for key, content in deliveries.items():
        if content is None:
            found[key] = {"listed": None, "unclear": f"登记过的清单，{shelf.kept.lost.get(refs[key], '原件是空的')}"}
            continue
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
            from studio.receive import Receiver
            found[key] = Receiver(shelf, run_id).check(content)
        except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            found[key] = {"listed": len(content["list"]), "unclear": f"接收核验做不了：{error if isinstance(error, OSError) else type(error).__name__}"}
        finally:
            sys.path.pop(0)
    return found


def given(told: dict[str, dict], choices: list[dict]) -> dict:
    """实际交出几份，对的是哪一份清单。count 为空就是未知。

    接续时从父运行带来的选定（carried）依据的是父运行的清单，不拿来认这里的。同一份清单再看一次不会重新登记，所以最后登记的不一定是最后看的。选定过的，以选稿依据的那一份为准；没有选定，几份清单核出来都一样的也说得准；其余分不清。
    """
    if not told:
        return {"key": None, "listed": 0, "count": 0, "why": "还没有清单"}
    unknown = {"key": None, "listed": None, "count": None}
    made = [item["content"] for item in choices if item["kind"].endswith("choice") and not item.get("carried")]
    named = {item["delivery"] for item in made if item and item.get("chosen")}
    if gone := sorted(named - told.keys()):
        return {**unknown, "why": "待核，选稿依据的那份清单没有登记在这份账本里", "detail": gone}
    if None in made and len(told) > 1:
        return {**unknown, "why": f"待核，选稿记录的原件读不到，看过的 {len(told)} 份清单里分不出按哪一份选定"}
    pool = {key: item for key, item in told.items() if not named or key in named}
    which = "选稿依据的那份清单" if len(named) == 1 else "唯一的那份清单" if len(told) == 1 else f"看过的 {len(pool)} 份清单，每份都一样"
    if unclear := {key: item["unclear"] for key, item in pool.items() if "unclear" in item}:
        return {**unknown, "why": f"待核，{next(iter(unclear.values()))}", "detail": [f"{key}：{why}" for key, why in unclear.items()]}
    if len(counts := {(item["listed"], item["delivered"]) for item in pool.values()}) > 1:
        return {**unknown, "why": f"看过 {len(pool)} 份清单，交齐的分别是 {'、'.join(str(item['delivered']) for item in pool.values())} 份。账本没有记最后看的是哪一份，也分不出按哪一份选定，记为未知"}
    (listed, count), = counts
    return {"key": list(pool)[-1], "listed": listed, "count": count, "why": f"按{which}：列 {listed} 份，交齐 {count} 份"}


def progress(events: list[dict]) -> dict:
    """这份账本走到哪一步。事件只增不改，每一步的记号都含着它之前的全部，所以一份账本是不是另一份的前半段，比记号的开头就知道。"""
    mark, marks = "", []
    for event in events:
        mark = hashlib.sha256(json.dumps([mark, event["request_id"], event["kind"], event["body"], event["at"]], ensure_ascii=False).encode()).hexdigest()
        marks.append(mark[:STEP])
    return {"steps": len(marks), "marks": "".join(marks)}


def _loads(text):
    return None if text is None else json.loads(text)


def current(plan: dict, assignments: dict[str, dict | None]) -> dict:
    """现行计划：封存的计划加上已经生效的改派。改派记录读不到的那一行写明说不清，不照原来的任务报。"""
    rows, tasks, gone = [], {task["id"]: task for task in plan.get("tasks", [])}, set()
    for row in plan.get("rows", []):
        place = f"{row['batch']}/{row['opportunity']}"
        change = assignments.get(place, {})
        if change is None:
            row = {**row, "unsure": "改派记录的原件读不到，现在是哪项任务说不清"}
        elif task := change.get("task"):
            tasks.setdefault(task["id"], task)
            gone.add(task["id"])
            row = {**row, "replaces": row["task_id"], "task_id": task["id"]}
        rows.append(row)
    return {"rows": rows, "tasks": tasks, "unselected": [item for item in plan.get("unselected", []) if item["task_id"] not in gone]}


def goal(commission: dict, spec: dict) -> dict:
    """用户要几份、给几次机会，和它们的原话。强度没有记就写未知，不从原话里猜。"""
    asked = (commission.get("prepared") or spec.get("prepared") or {}).get("requirements", [])
    return {
        "distinct": commission.get("distinct"), "quotes": [item["quote"] for item in asked if item.get("distinct")], "opportunities": commission.get("opportunities"), "planned": spec.get("opportunities"),
        "estimate": spec.get("estimate"), "wanted": [{**item, "count": item.get("count", 1)} for item in spec.get("wanted") or commission.get("wanted") or []]}


def _lines(value) -> list[str]:
    return [value] if isinstance(value, str) else list(value or ())


def records(home: Path, run_id: str, operator: str) -> list[dict]:
    """一次运行登记过的记录，只有编号和原件引用。"""
    return _tables(home, run_id, operator)[2]


def _tables(home: Path, run_id: str, operator: str) -> tuple:
    path = home / "harness.sqlite3"
    if not path.exists():
        raise OSError(f"没有账本 {path}")
    db = sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)
    db.row_factory = sqlite3.Row
    try:
        run = db.execute("SELECT * FROM runs WHERE run_id = ? AND operator = ?", (run_id, operator)).fetchone()
        if run is None:
            raise Denied(f"账本里没有属于这位操作者的运行 {run_id}")
        rows = [dict(row) for row in db.execute("SELECT * FROM requests WHERE run_id = ? ORDER BY rowid", (run_id,))]
        records = [dict(row) for row in db.execute("SELECT * FROM records WHERE run_id = ? ORDER BY rowid", (run_id,))]
        events = [dict(row) for row in db.execute("SELECT * FROM events WHERE run_id = ? ORDER BY seq", (run_id,))]
    finally:
        db.close()
    return run, rows, records, events


def read(home: Path, run_id: str, operator: str) -> dict:
    run, rows, records, events = _tables(home, run_id, operator)
    kept = Originals(home)
    held: dict[str, dict] = {}
    for row in records:
        held.setdefault(row["kind"], {})[row["key"]] = kept.json(row["ref"]) if row["kind"] != "image" else {**(kept.json(row["ref"]) or {})}
    # 登记过、现在读不到的，按种类记下键。数它们的时候不能当成没有。
    unread: dict[str, list[str]] = {}
    for row in records:
        if row["ref"] in kept.lost:
            unread.setdefault(row["kind"], []).append(row["key"])
    inputs = held.get("input", {})
    refs = {(row["kind"], row["key"]): row["ref"] for row in records}
    commission, matrix, spec = inputs.get("commission") or {}, inputs.get("matrix") or {}, inputs.get("spec") or inputs.get("commission") or {}
    opened = next((event["at"] for event in events if event["kind"] == "run_opened"), run["opened_at"])
    requests = [_request(row, [event for event in events if event["request_id"] == row["request_id"]], kept, opened) for row in rows]
    sealed = (held.get("plan") or {}).get("plan") or {}
    plan = {**sealed, **current(sealed, held.get("assignment", {}))}
    candidates = _candidates(held, requests, kept)
    deliveries = {key: content for kind in LISTS for key, content in held.get(kind, {}).items()}
    told = receipts(run_id, deliveries, Shelf(records, rows, kept))
    brought = {(body["kind"], body["key"]): body["ref"] for event in events if event["kind"] == "carried" and (body := _loads(event["body"]))}
    choices = [{"kind": kind, "key": key, "content": content, "carried": brought.get((kind, key)) == refs[kind, key]} for kind in ("choice", "rehearsal-choice", "lock", "rehearsal-lock") for key, content in held.get(kind, {}).items()]
    settled = given(told, choices)
    # 分不清是哪一份的，网页照列最后登记的那一份，数目另写未知。
    readable = {key: content for key, content in deliveries.items() if content}
    last = settled["key"] and (settled["key"], readable[settled["key"]]) or (list(readable.items())[-1] if readable else None)
    for name, item in candidates.items():
        item["listed"], item["left_out"] = [], []
        for key, content in readable.items():
            item["listed"] += [{"delivery": key, "cea": shown.get("cea"), "images": shown.get("images"), "positions": shown.get("positions"), "conditions": shown.get("conditions")} for shown in content["list"] if shown["id"] == name]
            item["left_out"] += [{"delivery": key, "reasons": hidden.get("reasons", [])} for hidden in content["not_listed"] if hidden["id"] == name]
    grant = inputs.get("grant") or {}
    return {
        "run": run_id, "continues": "continuation" in inputs, "project": run["project"], "kind": run["kind"], "opened": opened, "rehearsal": bool(inputs.get("rehearsal")),
        "grant": {name: grant.get(name) for name in ("limits", "uses", "concurrency")},
        "commission": {
            "text": commission.get("text") or spec.get("text"), "facts": spec.get("facts", []), "fixed": spec.get("fixed", []), "open": spec.get("open", []),
            "ref": refs.get(("input", "commission")),
            "images": [{**{name: image.get(name) for name in ("source", "role", "ref")}, "file": kept.picture(image.get("ref"), image.get("media_type"))} for image in spec.get("images", [])]},
        "matrix": {
            "id": matrix.get("matrix"), "revision": matrix.get("revision"), "ref": refs.get(("input", "matrix")),
            "relations": {item["id"]: item for item in matrix.get("relations", [])}, "directions": matrix.get("search_directions", []),
            "dims": {item["id"]: {**item, "states": item.get("states") or []} for item in matrix.get("dimensions", [])}, "defaults": {item["id"]: item for item in matrix.get("shared_defaults", [])},
            **{name: matrix.get(name) or [] for name in ("conflicts", "conditions", "settled")}, "material": matrix.get("material"), "expert": matrix.get("expert"), "prepared": commission.get("prepared") or spec.get("prepared")},
        "plan": {
            "ref": refs.get(("plan", "plan")), "algorithm": plan.get("algorithm"), "rows": plan["rows"], "tasks": plan["tasks"], "pool": len(sealed.get("rows", [])) + len(sealed.get("unselected", [])),
            **{name: plan.get(name) or [] for name in ("held", "carried", "unplanned", "isolated", "unresolved_limits", "direction_order")}, "amounts": plan.get("amounts"), "truncated": plan.get("truncated"), "course": plan.get("course"), "resources": plan.get("resources"),
            "unselected": plan["unselected"], "excluded": plan.get("excluded") or [], "wanted": plan.get("wanted") or []},
        "requests": requests, "candidates": candidates, "ceas": {key: _cea(content, refs[("cea", key)], kept) for key, content in held.get("cea", {}).items() if content},
        "delivery": last and {"key": last[0], "rehearsal": ("rehearsal-delivery", last[0]) in refs, **{name: last[1].get(name) for name in ("policy", "directions", "actions", "notices", "coverage", "comparisons", "kinds", "goal", "declined")},
                              "list": [item["id"] for item in last[1]["list"]], "not_listed": [{"id": item["id"], "reasons": item.get("reasons", [])} for item in last[1]["not_listed"]]},
        "choices": choices, "receipts": told, "given": settled,
        "goal": goal(commission, spec),
        "unread": unread, "progress": progress(events), "lost": kept.lost, "files": kept.files}


def _request(row: dict, events: list[dict], kept: Originals, opened: float) -> dict:
    task, result = kept.json(row["task_ref"]) or {}, _loads(row["result"]) or {}
    told = {event["kind"]: event for event in events}
    answer = _loads(told["received"]["body"]) if "received" in told else _loads(told["partial"]["body"]) if "partial" in told else {}
    end = next((event["at"] for event in reversed(events) if event["kind"] in ("received", "partial", "failed", "cancelled")), None)
    return {
        "id": row["request_id"], "position": row["position"], "predecessor": row["predecessor"], "reason": row["reason"], "state": row["state"], "attempts": row["attempts"],
        "visibility": row["visibility"], "use": task.get("use"), "task_id": task.get("task_id"), "task_ref": row["task_ref"], "sent_ref": row["sent_ref"], "raw_ref": row["raw_ref"],
        "must_carry": task.get("must_carry", []), "segments": task.get("segments", []), "sent": kept.text(row["sent_ref"]), "raw": kept.text(row["raw_ref"]),
        "asked_images": [image.get("ref") for image in task.get("images", [])], "got_images": answer.get("received_images"), "host": answer.get("host"),
        "metered": _loads(row["metered"]), "settled": _loads(row["settled"]), "note": row["note"],
        "start": events[0]["at"] - opened if events else None, "end": end and end - opened,
        "pictures": [{"ref": image["ref"], "file": kept.picture(image["ref"], image.get("media_type"))} for image in result.get("images", [])],
        "events": [{"kind": event["kind"], "at": event["at"] - opened} for event in events]}


def _candidates(held: dict, requests: list[dict], kept: Originals) -> dict[str, dict]:
    """每一版方案，连同它的图、独立观察、主责判断和排序。版本不同就分开放，不合并。"""
    found = {}
    asked = held.get("question", {})
    for name, item in held.get("candidate", {}).items():
        if not item:
            continue
        drawn = [{"view": request["position"].split("/", 1)[1], "request": request["id"], "predecessor": request["predecessor"], "state": request["state"], "pictures": request["pictures"]}
                 for request in requests if request["position"].startswith(f"{name}/")]
        shown = {picture["ref"][:12] for each in drawn for picture in each["pictures"]}

        def answers(kind: str, about) -> list[dict]:
            return [{"question": key, **answer} for key, answer in held.get(kind, {}).items() if answer and about(asked.get(key) or {})]
        found[name] = {
            **{key: item.get(key) for key in ("id", "proposal", "key_relations", "conditions", "request_id", "index", "task_id", "raw_ref")}, "parent": item.get("parent") or item.get("base"),
            "drawn": drawn, "viewings": answers("viewing", lambda question: any(ref in str(question.get("subject")) for ref in shown)),
            "observations": answers("observation", lambda question: question.get("subject") == name), "appraisals": answers("appraisal", lambda question: question.get("subject") == name),
            "rankings": [{"question": key, "subject": (asked.get(key) or {}).get("subject"), "order": answer.get("order"), "reason": (answer.get("reasons") or {}).get(name), "by": answer.get("by"), "model": answer.get("model")}
                         for key, answer in held.get("ranking", {}).items() if answer and any(name in group for group in answer.get("order", []))]}
    return found


def _cea(content: dict, ref: str, kept: Originals) -> dict:
    inner = content.get("candidate", {})
    return {
        "ref": ref, "candidate": inner.get("id"), "conditions": inner.get("conditions"), "key_relations": inner.get("key_relations"), "proposal": inner.get("proposal"), "task": content.get("task"),
        "images": [{**{name: image.get(name) for name in ("ref", "candidate", "view", "request_id", "reused")}, "file": kept.picture(image.get("ref"), image.get("media_type"))} for image in content.get("images", [])], "unresolved": content.get("unresolved"), "verdict": content.get("verdict")}


STAGES = (
    ("01", "委托与商品事实"), ("02–03", "专业关系与任务字段"), ("04–05", "选行"), ("06–07", "组包、实发与实收"), ("08", "专家原返"), ("08", "入档的候选"),
    ("09", "送拍"), ("09", "真图"), ("09", "独立观察"), ("10", "主责判断"), ("11–12", "取舍与清单"), ("12", "同版 CEA"))


def stages(case: dict) -> dict[str, dict]:
    """每个方案、没成方案的机会和没选中的任务，在 STAGES 的每一步有没有原件。两个网页都读这一份，不各算各的。"""
    requests, tasks, relations = {item["id"]: item for item in case["requests"]}, case["plan"]["tasks"], case["matrix"]["relations"]

    def line(task, request, scheme=None) -> list[bool]:
        drawn = scheme["drawn"] if scheme else []
        cea = None
        if scheme:
            cea = case["ceas"].get(scheme["listed"][-1]["cea"]) if scheme["listed"] else next((item for item in reversed(case["ceas"].values()) if item["candidate"] == scheme["id"]), None)
        return [bool(found) for found in (
            case["commission"]["text"], task and (task.get("relation") in relations or task.get("relation") == "open"), task, request and request["sent"], request and request["raw"], scheme,
            any((requests.get(each["request"]) or {}).get("sent") for each in drawn), any(each["pictures"] for each in drawn) or cea and cea["images"],
            scheme and scheme["viewings"], scheme and (scheme["observations"] or scheme["appraisals"]), scheme and (scheme["listed"] or scheme["left_out"]), cea)]

    found, placed, lost = {}, set(), case["unread"].get("candidate", [])
    for name, scheme in case["candidates"].items():
        request = requests.get(scheme["request_id"])
        if request:
            placed.add(request["position"].rsplit("/", 1)[0])
        mark = "已列入清单" if scheme["listed"] else "没有列入" if scheme["left_out"] else "还没有组织清单"
        found[name] = {"mark": mark, "have": line(tasks.get(scheme["task_id"]), request, scheme)}
    for row in case["plan"]["rows"]:
        place = f"{row['batch']}/{row['opportunity']}"
        if place not in placed:
            found[place] = {"mark": "说不清有没有方案" if lost else "没有形成方案", "have": line(tasks.get(row["task_id"]), next((item for item in case["requests"] if item["position"].startswith(f"{place}/")), None))}
    for name in lost:
        found[name] = {"mark": "方案原件读不到", "have": line(None, None)}
    for item in case["plan"]["unselected"]:
        found[item["task_id"]] = {"mark": "没有选中", "have": line(tasks.get(item["task_id"]), None)}
    return found


# ---- 另行核对的事实。每项写明预期、实测和不符的地方 ----

def _fact(expect: str, wrong: list[str], count: int, unit: str, unclear: list[str] = ()) -> dict:
    """wrong 非空就是不符。一件也没有核到，或有说不清的，都不算通过。"""
    state = "fail" if wrong else "pass" if count and not unclear else "none"
    actual = f"{unit}核了 {count}" + (f"，不符 {len(wrong)}" if wrong else "，全部相符" if count else "") + (f"，说不清 {len(unclear)}" if unclear else "")
    # empty：这次没有这一类东西可核。和核了却说不清不是一回事。
    return {"expect": expect, "result": state, "actual": actual, "detail": [*wrong, *unclear][:40], "empty": not (wrong or unclear or count)}


def _phrases(text: str) -> set[str]:
    """够长、能认出出处的句子。"""
    return {part.strip() for part in re.split(r"[，。；！？\n]", text or "") if len(part.strip()) >= SHORT}


def facts(case: dict) -> dict[str, dict]:
    requests, candidates = case["requests"], case["candidates"]
    unread = lambda *kinds: [f"{name} 的原件读不到" for kind in kinds for name in case["unread"].get(kind, ())]
    unsent = lambda which: [f"{item['id']} 的实发原件读不到" for item in requests if item["sent"] is None and which(item)]
    known = " ".join([case["commission"]["text"] or "", *(item["text"] for item in case["commission"]["facts"]), *(item["text"] for item in case["commission"]["fixed"])])
    found = {}

    wrong, unclear, count = [], [], 0
    for item in requests:
        if item["state"] not in ("received", "partial"):
            continue
        if item["sent"] is None or item["visibility"] != "confirmed":
            unclear.append(f"{item['id']}（{item['position']}）收件情况为{item['visibility'] or '未知'}")
            continue
        count += 1
        wrong += [f"{item['id']} 漏发：{line}" for line in item["must_carry"] if line not in item["sent"]]
        if item["got_images"] is not None and item["got_images"] != item["asked_images"]:
            wrong.append(f"{item['id']} 附图与登记的次序或内容不符")
    found["sent"] = _fact("每笔请求必带的句子逐字送到，附图次序一致", wrong, count, "请求", unclear)

    wrong, count = [], 0
    for item in requests:
        if item["use"] != "ideation" or item["sent"] is None:
            continue
        count += 1
        wrong += [f"{item['id']} 出现方案编号 {name}" for name in candidates if name in item["sent"]]
        for name, scheme in candidates.items():
            if scheme["request_id"] != item["id"]:
                wrong += [f"{item['id']} 出现 {name} 的原文：{part}" for part in sorted(_phrases(scheme["proposal"])) if part in item["sent"] and part not in known]
        judged = {part for scheme in candidates.values() for answer in (*scheme["appraisals"], *scheme["observations"]) for part in _phrases(answer.get("basis"))}
        wrong += [f"{item['id']} 出现评语：{part}" for part in sorted(judged) if part in item["sent"] and part not in known]
    found["isolated"] = _fact("构思请求里没有别的方案、评语和选择", wrong, count, "构思请求", [*unsent(lambda item: item["use"] == "ideation"), *unread("candidate", "appraisal", "observation")])

    wrong, count = [], 0
    viewing = {answer["question"] for scheme in candidates.values() for answer in scheme["viewings"]}
    for item in requests:
        if item["position"].split("/")[0] in viewing and item["sent"] is not None:
            count += 1
            wrong += [f"{item['id']} 出现 {name} 的方案原文：{part}" for name, scheme in candidates.items() for part in sorted(_phrases(scheme["proposal"])) if part in item["sent"]]
            wrong += [f"{item['id']} 出现任务要求：{task['text']}" for task in case["plan"]["tasks"].values() if task["text"] in item["sent"]]
    found["blind"] = _fact("独立观察只看图，不知道方案和任务", wrong, count, "观察请求", [*unsent(lambda item: item["position"].split("/")[0] in viewing), *unread("candidate", "viewing")])

    wrong, count, by_id = [], 0, {item["id"]: item for item in requests}
    for name, scheme in candidates.items():
        source = by_id.get(scheme["request_id"])
        if source is None or source["raw"] is None or scheme["parent"]:
            continue
        try:
            raw = json.loads(source["raw"])
            made = (raw.get("items") if isinstance(raw, dict) else raw)[scheme["index"]]
        except (ValueError, TypeError, IndexError, KeyError):
            wrong.append(f"{name} 在原返里找不到第 {scheme['index']} 项")
            continue
        count += 1
        wrong += [f"{name} 的 {field} 与原返不同" for field in ("proposal", "key_relations", "conditions") if _lines(made.get(field)) != _lines(scheme[field])]
    found["fields"] = _fact("候选的做法、关键关系和成立条件与原返同一项逐字相同", wrong, count, "候选", [
        *unread("candidate"), *(f"{name} 的原返读不到" for name, scheme in candidates.items() if (source := by_id.get(scheme["request_id"])) and source["raw"] is None and not scheme["parent"])])

    wrong, count = [], 0
    for item in requests:
        name = item["position"].split("/")[0]
        if item["use"] != "preview" or name not in candidates or item["sent"] is None:
            continue
        count += 1
        scheme = candidates[name]
        wrong += [f"{item['id']} 没带 {name} 的：{line}" for line in (*_lines(scheme["proposal"]), *_lines(scheme["key_relations"]), *_lines(scheme["conditions"])) if line not in item["sent"]]
    found["drawn"] = _fact("送拍全文带着同一版的做法、关键关系和成立条件", wrong, count, "出图请求", [*unsent(lambda item: item["use"] == "preview"), *unread("candidate")])

    told, last = case["receipts"].values(), case["given"]
    wrong = [f"{item['candidate']} {reason}" for receipt in told for item in receipt.get("short", ()) for reason in item["reasons"]]
    wrong += [f"{name} 的成立条件在候选和清单里不一致" for name, scheme in candidates.items() if any(_lines(shown["conditions"]) != _lines(scheme["conditions"]) for shown in scheme["listed"])]
    found["version"] = _fact("列出的每一版，图、成立条件和 CEA 同版，都能打开", list(dict.fromkeys(wrong)), sum(bool(scheme["listed"]) for scheme in candidates.values()), "列出的方案",
                             list(dict.fromkeys(receipt["unclear"] for receipt in told if "unclear" in receipt)))
    found["given"] = {
        "expect": "实际交出几份，对得上具体哪一份清单，并经接收端同样的核对", "actual": last["why"], "detail": last.get("detail", []),
        "empty": not case["receipts"], "result": "none" if last["count"] is None or not case["receipts"] else "pass" if last["count"] == last["listed"] else "fail"}

    roots: dict[str, int] = {}
    for item in requests:
        if not item["predecessor"]:
            roots[item["position"]] = roots.get(item["position"], 0) + 1
    limits, used = case["grant"]["limits"] or {}, {}
    for item in requests:
        for name, amount in (item["settled"] or {}).items():
            used[name] = used.get(name, 0) + amount
    wrong = [f"{place} 头一次就发了 {times} 笔" for place, times in roots.items() if times > 1]
    found["once"] = _fact("同一位置头一次只发一笔", wrong, len(roots), "位置")
    found["cost"] = {
        "expect": "如实记下实耗", "result": "pass" if requests else "none", "detail": [],
        "actual": "，".join([
            f"请求 {len(requests)} 笔", f"出图 {sum(len(item['pictures']) for item in requests)} 张", *(f"{name} 用 {amount}／上限 {limits.get(name, '未写')}" for name, amount in sorted(used.items())),
            f"token {sum((item['metered'] or {}).get('total_tokens') or 0 for item in requests)}",
            f"全程 {max((item['end'] or 0 for item in requests), default=0) / 60:.1f} 分钟"])}
    return found
