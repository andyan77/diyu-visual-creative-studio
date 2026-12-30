"""运行账本的只读视图，供既有 Receiver 和离线复算共用。仅用于已停止变化的授权原件。"""
import json
from hashlib import sha256
from collections import Counter

from board import ledger
from contracts.codec import digest, parse
from studio.express import scheme
from contracts.search import Commission, Matrix
from studio.receive import Receiver, cea_id
from evaluation.measures import choices, proof, unit_cost


class Snapshot:
    def __init__(self, db, home, operator, run):
        self.case = ledger.read(home, run, operator)
        self.store = ledger.Originals(home)
        self.refs = {}
        for kind, key, ref in db.execute("SELECT kind,key,ref FROM records WHERE run_id=?", (run,)):
            self.refs.setdefault(kind, {})[key] = ref
        self.run = run
        self.inputs = self.recorded(run, "input")

    def recorded(self, run, kind):
        if run != self.run:
            raise ledger.Denied(run)
        return {key: value for key, ref in self.refs.get(kind, {}).items()
                if (value := self.store.json(ref)) is not None}

    def open_image(self, run, ref):
        if run != self.run or ref not in self.case["files"]:
            return {"status": "NOT_FOUND"}
        data = self.store.raw(ref)
        return {"status": "OK", "data": data} if data else {"status": "NOT_FOUND"}


def endpoint(home, row):
    """端收回执另核。没有回执时仍可查历史发送与账本记录。"""
    try:
        data = (home / "codex" / row["id"] / "receipt.json").read_bytes()
        received = json.loads(data)
    except (OSError, ValueError):
        return None
    if not isinstance(received, dict):
        return None
    raw = received.get("raw")
    return {"receipt": sha256(data).hexdigest(),
            "text": row["sent"] is not None and received.get("received_digest") == row["sent_ref"],
            "images": received.get("received_images") == row["asked_images"] == (row["got_images"] or []),
            "answer": isinstance(raw, str) and sha256(raw.encode()).hexdigest() == row["raw_ref"]}


def costs(requests):
    return {
        "requests": len(requests), "attempts": sum(x["attempts"] for x in requests),
        "states": Counter(x["state"] for x in requests), "roles": Counter(x["use"] for x in requests),
        "visibility": Counter(x["visibility"] for x in requests),
        "settled": {key: sum((x["settled"] or {}).get(key, 0) for x in requests) for key in ("calls", "images")},
        "unsettled": [x["id"] for x in requests if x["settled"] is None],
        "tokens": sum((x["metered"] or {}).get("total_tokens", 0) for x in requests),
        "unmetered": [x["id"] for x in requests if not x["metered"]],
        "redraws": [x["id"] for x in requests if x["use"] == "preview" and x["predecessor"]],
        "retried": [x["id"] for x in requests if x["attempts"] > 1 or x["position"].rpartition("/")[2].startswith("a") and x["position"].split("/")[-1][1:].isdigit() and not x["position"].endswith("/a1")],
        "seconds_to_last_response": round(max((x["end"] or 0 for x in requests), default=0), 2),
        "request_seconds": round(sum(x["end"] - x["start"] for x in requests
                                     if x["end"] is not None and x["start"] is not None), 2)}


def trace(view, item, receiver, judgments):
    name = item["id"]
    cid = item.get("cea")
    cea = receiver.ceas.get(cid, {})
    archive = view.recorded(view.run, "candidate").get(name)
    issues = receiver.problems(item)
    if not cea or not archive or not item.get("images"):
        issues.append("缺候选、图或 CEA 原件")
    elif (cea["observed"], cea["verdict"]) != (item["observed"], item["verdict"]):
        issues.append("同版判断不符")
    # 逐图核登记与文件，不能从有缩略图或曾列入清单推出交付。
    registrations = list(view.recorded(view.run, "image").values())
    for slot, ref in item.get("images", {}).items():
        if view.store.raw(ref) is None:
            issues.append(f"{slot} 缺图原件")
        if not any(i["source"] == f"preview:{name}/{slot}" and i["ref"] == ref for i in registrations):
            carried = view.inputs.get("continuation", {}).get("candidates", ())
            revised = view.recorded(view.run, "revision").get(name, {}).get("previews", {})
            if revised.get(slot, {}).get("ref") != ref and not any(
                    (i["candidate"], i["view"], i["ref"]) == (name, slot, ref)
                    for c in carried for i in c["previews"]):
                issues.append(f"{slot} 缺同版图源登记")
    if cea and (cea_id(cea) != cid or cea["candidate"] != archive or
                cea["commission"]["ref"] != view.inputs["spec"]["commission_ref"]):
        issues.append("CEA 与候选或委托版本不符")
    origin = view.store.json(item["raw_ref"])
    original = next((v for i, v in enumerate((origin or {}).get("items", [])) if i == item["index"]), {})
    match = {key: original.get(key) == item[key] for key in ("proposal", "key_relations", "conditions")}
    match = {key: (same or [original.get(key)] == item[key]) if original else None for key, same in match.items()}
    requests = view.case["requests"]
    made = next((x for x in requests if x["id"] == item["request_id"]), None)
    photos = {x["id"]: {"missing_lines": [i for i, line in enumerate(scheme(item)) if line not in (x["sent"] or "")],
                         "visibility": x["visibility"], "pictures": x["pictures"]}
              for x in requests if x["position"].startswith(name + "/")}
    refs = view.refs
    seen = item.get("observed") or {}
    viewing = seen.get("viewing")
    answers = {}
    questions = view.recorded(view.run, "question")
    for kind in ("viewing", "observation", "appraisal"):
        answers[kind] = {key: ref for key, ref in refs.get(kind, {}).items()
                         if (ref == viewing if kind == "viewing" else questions.get(key, {}).get("subject") == name
                             and (kind != "observation" or viewing in questions[key]["materials"]))}
    for kind, values in answers.items():
        answers[kind] = {key: ref for key, ref in values.items() if judgments.get(key) == ref and view.store.json(ref) is not None}
    for ref in answers["observation"].values():
        record = view.store.json(ref)
        if record["basis"] != seen["basis"] or any(
                seen["effects"][k]["effect"] != v for k, v in record["effects"].items() if k in seen["effects"]):
            issues.append("原观察与清单不符")
    for ref in answers["appraisal"].values() if item.get("verdict") else ():
        record = view.store.json(ref)
        if any(record[k] != item["verdict"][k] for k in ("verdict", "basis")):
            issues.append("原评价与清单不符")
    if not answers["viewing"]:
        issues.append("缺同版看图依据")
    if not answers["observation"] or (item.get("verdict") and not answers["appraisal"]):
        issues.append("缺判断依据")
    return {"photos": photos, "visibility": made and made["visibility"],
            "source": [item["raw_ref"], item["index"]], "candidate": refs.get("candidate", {}).get(name),
            "request": item["request_id"], "task": item["task_id"], "raw_fields_equal": match,
            "images": item.get("images"), "cea": cid, "cea_ref": refs.get("cea", {}).get(cid),
            "answers": answers, "observed": seen, "verdict": item.get("verdict"),
            "placements": item.get("placements"), "reasons": item.get("reasons"),
            "unresolved": cea.get("unresolved"), "issues": issues}


def scopes(commission, matrix, report, broken, visible=None):
    rows = report["list"] + report["not_listed"]
    groups = {"pool": [r["id"] for r in rows if (r.get("verdict") or {}).get("verdict") == "qualified"],
              "visible": visible if visible is not None else [n for d in report["directions"] for n in d["shown"]],
              "delivered": [r["id"] for r in report["list"]]}
    return {k: proof(commission, matrix, report, ids, broken) for k, ids in groups.items()}


def read_run(view, report, across, commission, visible=None):
    case = view.case
    inputs = view.inputs
    run = case["run"]
    if any(obj["run_id"] != run or obj["status"] != "OK" for obj in (report, across)):
        raise ValueError("运行或状态不匹配")
    kind = "rehearsal-delivery" if case["rehearsal"] else "delivery"
    saved = view.recorded(run, kind).get(report["delivery"])
    if not saved or any(report.get(k) != v for k, v in saved.items()):
        raise ValueError("与登记的清单版本不符")
    given = parse(Commission, inputs["commission"])
    matrix = parse(Matrix, inputs["matrix"])
    origin_ok = bool(given.prepared and given.prepared.commission_ref == digest(commission))
    receiver = Receiver(view, run)
    members = {r["id"]: trace(view, r, receiver, report["judgments"]) for r in report["list"] + report["not_listed"]}
    broken = [name for name, item in members.items() if item["issues"]]
    sets = scopes(given, matrix, report, broken, visible)
    delivered = sets["delivered"]["members"]
    receipt = receiver.check(report)
    verified = sorted(set(delivered) - set(broken))
    targets = inputs["spec"]["wanted"] + inputs.get("asked", {}).get("fill", [])
    facts = []
    for target in targets:
        supports = []
        for name in verified:
            item = members[name]
            trait = item["observed"]["effects"].get(target["relation"], {})
            if ((item["verdict"] or {}).get("verdict") == "qualified"
                    and trait.get("level") == "confirmed" and trait.get("effect") == target["effect"]):
                supports.append(name)
        facts.append({"target": target, "supports": supports})
    # 只列原子证据；有独占项时，支持者不可直接相加。
    requests = case["requests"]
    history = inputs.get("continuation", {})
    brought = [x["candidate"] for x in history.get("candidates", [])]
    costs_now = costs(requests)
    # 没有独立评价时，资格和两两判异均为空，不挪用主责结论。
    bounds = {scope: choices({tuple(members[n]["source"]): None for n in names}, {}) for scope, names in
              (("before", members), ("delivered", delivered))}
    return {
        "run": run, "project": case["project"], "rehearsal": case["rehearsal"], "original_matches": origin_ok,
        "inputs": view.refs["input"], "grant": case["grant"], "material": inputs["matrix"].get("material"),
        "prepared": case["matrix"]["prepared"], "plan": case["plan"], "members": members,
        "requests": {r["id"]: {k: v for k, v in r.items() if k not in ("segments", "sent", "raw")}
                     for r in requests},
        "endpoint": {r["id"]: endpoint(view.store.home, r) for r in requests},
        "verified": verified, "target_evidence": facts, "distinct_required": inputs["commission"].get("distinct"),
        "history": view.refs[kind], "delivery": report["delivery"], "receipt": receipt,
        "historical": {k: report[k] for k in ("complete", "fulfilled", "lacking", "compared", "requirements",
                        "due", "promised", "amounts", "policy", "directions", "actions") if k in report},
        "coverage": report.get("coverage"), "cells": report.get("cells"),
        "scopes": sets, "costs": costs_now, "independent_yield": bounds,
        "per_delivered": {k: unit_cost(v, bounds["delivered"]) for k, v in costs_now["settled"].items()},
        "across": {k: across.get(k) for k in ("pairs", "standing", "earlier", "repeats")},
        "parent": history.get("parent"), "brought": brought, "asked": inputs.get("asked"),
        "locks": case["choices"], "lost": {**case["lost"], **view.store.lost}}


def continuation(parent, child):
    if parent["run"] != child["parent"] or parent["project"] != child["project"]:
        raise ValueError("接续来源不匹配")
    comparisons = {}
    for name in child["brought"]:
        a, b = parent["members"].get(name), child["members"].get(name)
        comparisons[name] = {k: bool(a and b and a[k] and a[k] == b[k]) for k in
                             ("source", "candidate", "images", "cea_ref", "observed", "verdict")}
        comparisons[name]["shared_answers"] = {k: sorted(set(v.values()) & set(b["answers"][k].values()))
                                               for k, v in a["answers"].items()} if a and b else {}
    before = parent["scopes"]["delivered"]["members"]
    after = child["scopes"]["delivered"]["members"]
    source = {tuple(v["source"]) for v in parent["members"].values()}
    fresh = [k for k, v in child["members"].items() if tuple(v["source"]) not in source]
    return {"not_carried": sorted(set(before) - set(child["brought"])), "reuse": comparisons,
            "new_to_parent": fresh, "new_listed": sorted(set(after) & set(fresh)),
            "pending": [n for n in fresh if not child["members"][n]["verdict"]],
            "listed_delta": len(after) - len(before)}
