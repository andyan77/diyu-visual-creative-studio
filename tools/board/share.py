"""把本机算好的同一次结果，按字段名单取出一份可以离开本机的摘要，并管住发布的先后。

只做三件事：取字段、查私有内容、记发布到了哪一版。不重新判断任何指标。
取不准、查不过就不出页，本机结果不受影响。这里不联网，也不发布：发布由获准的会话动手，之后用 sent、confirm 记回来。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import ledger

HERE = Path(__file__).resolve().parent
SCHEMA = "board-summary/1"
HELD = "说明只在本机"
RUN = 10  # 与私有原文连续这么多字相同，就当作夹带

# 获准离开本机的字段。摘要里多出名单之外的任何一个，就不出页。* 是编号一类会变的键。
FIELDS = frozenset("""
schema snapshot made zone evidence_at commit changed goal counts.* broken omitted[]
states.*[] layers.* lines.* stages[][]
nodes[].id nodes[].name nodes[].ask nodes[].owner nodes[].input nodes[].work nodes[].context nodes[].output nodes[].next[] nodes[].back[]
indicators[].id indicators[].node indicators[].layer indicators[].lines[] indicators[].works[] indicators[].title indicators[].expect indicators[].clause indicators[].down[]
indicators[].fault.last indicators[].fault.first indicators[].fault.cause indicators[].fault.basis
views[].id views[].label views[].at views[].commit views[].found.*.state views[].found.*.why views[].found.*.review
found.*.proof[].no found.*.proof[].kind found.*.proof[].at found.*.proof[].version found.*.proof[].changed found.*.proof[].past found.*.proof[].measured found.*.proof[].cases[] found.*.proof[].more
found.*.proof[].count.* found.*.review.result found.*.review.no found.*.review.version found.*.last_pass.at found.*.last_pass.version
tracks[].name tracks[].version tracks[].now tracks[].done tracks[].wait tracks[].block tracks[].next
works[].id works[].name works[].step works[].stage works[].now works[].next
asks[].id asks[].what asks[].facts asks[].effect asks[].options[] asks[].advice asks[].meanwhile
records[].no records[].kind records[].result records[].version records[].at records[].title records[].findings
checks[].no checks[].at checks[].commit checks[].changed checks[].tests checks[].bad checks[].steps[].name checks[].steps[].ok
runs[].no runs[].nature runs[].rehearsal runs[].commit runs[].opened runs[].facts.*.expect runs[].facts.*.result runs[].facts.*.actual
runs[].things[].id runs[].things[].mark runs[].things[].have[] runs[].funnel.* runs[].cost.* runs[].limits.* runs[].group runs[].continues runs[].carried
gains[].before gains[].after gains[].verdict gains[].why
""".split())

FORBIDDEN = {
    "本机路径": r"(?<![\w.])/(?:home|mnt|tmp|root|Users|var|private)/|\b[A-Za-z]:\\\\?\w|file://",
    "邮箱": r"[\w.+-]+@[\w-]+\.[\w.-]+", "密钥": r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{12,}|\bgh[pousr]_\w{16,}|\bAKIA[0-9A-Z]{12,}|\bAIza[\w-]{20,}|\bBearer\s+\S{12,}|-----BEGIN",
    "内网地址": r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "会话编号": r"\blocal_[0-9a-f-]{16,}",
}


class Unsafe(Exception):
    """摘要里有没获准的字段，或查出私有内容。"""


def paths(value, at="") -> set[str]:
    """一份摘要里出现的全部字段。编号一类的键收成 *。"""
    if isinstance(value, dict):
        loose = at in {"counts", "states", "layers", "lines", "found", "views[].found", "found.*.proof[].count", "runs[].facts", "runs[].funnel", "runs[].cost", "runs[].limits"}
        return {found for key, item in value.items() for found in paths(item, f"{at}.{'*' if loose else key}" if at else key)}
    if isinstance(value, list):
        return {found for item in value for found in paths(item, f"{at}[]")}
    return {at}


def contract() -> str:
    """字段名单的指纹。名单改了，原来的上传同意就不再覆盖。"""
    return hashlib.sha256("\n".join(sorted(FIELDS)).encode()).hexdigest()[:10]


CODES = {"id", "no", "version", "commit", "snapshot", "group", "before", "after"}


def _texts(value, skip=frozenset()):
    """一份数据里的全部文字。skip 里的键不看。"""
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in skip:
                yield from _texts(item, skip)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _texts(item, skip)
    elif isinstance(value, str):
        yield value


def private(content: dict) -> list[str]:
    """不许离开本机的原文：委托、专业资料、收发全文、方案、判断、审查原话和报错。路径由写法检查拦。"""
    kept = []
    for case in content["cases"]:
        kept += [case["key"], case.get("note", ""), case["project"], case["run"] if len(case["run"]) > 3 else ""]
        kept += _texts([case.get(name) for name in ("commission", "matrix", "ceas", "choices", "delivery", "adapted", "goal", "own")])
        kept += _texts([[task.get("text"), task.get("scope"), task.get("states"), task.get("fills")] for task in case["plan"]["tasks"].values()])
        kept += _texts([[request[name] for name in ("sent", "raw", "must_carry", "note")] for request in case["requests"]])
        kept += _texts([[scheme[name] for name in ("proposal", "key_relations", "conditions", "viewings", "observations", "appraisals", "rankings")] for scheme in case["candidates"].values()])
        kept += _texts([fact.get("detail") for fact in case["facts"].values()])
    for record in content["records"]:
        kept += [record.get("quote") or "", *_texts(record.get("findings"))]
    for result in content["views"][-1]["found"].values():
        kept += [entry.get("detail") or "" for entry in result["proof"]]
    return [text for text in kept if text]


def inspect(text: str, summary: dict, content: dict, public: str) -> None:
    """text 是整页待发内容。先查写法，再拿每个字段和私有原文比，已经公开在仓库里的话除外。"""
    found = [f"{name}：{match.group()[:12]}…" for name, pattern in FORBIDDEN.items() if (match := re.search(pattern, text))]
    extra = sorted(paths(summary) - FIELDS)
    found += [f"名单外的字段 {name}" for name in extra]
    squeeze = lambda value: re.sub(r"\s+", "", value)
    known = {part for item in private(content) for part in _grams(squeeze(item))}
    # 编号只验格式：没有空白，也没有整句话。
    found += [f"编号写法不对 {code[:20]}" for code in _codes(summary) if not re.fullmatch(r"[\w./–-]{0,48}", code)]
    for item in set(_texts({**summary, "tracks": [{**track, "said": track["version"]} for track in summary["tracks"]]}, CODES)):
        # 用例的名字本来就在公开仓库里。
        if item in public or re.fullmatch(r"[a-z]+\.test_\w+\.\w+\.test_\w+", item):
            continue
        hit = next((part for part in _grams(squeeze(item)) if part in known and part not in squeeze(public)), None)
        if hit:
            found.append(f"与私有原文相同的一段：{hit}")
    if found:
        raise Unsafe("；".join(found[:6]))


def _codes(value):
    """编号类字段的值。进展里的“版本”是手写的话，不算编号。"""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in CODES and isinstance(item, str):
                yield item
            elif key != "tracks":
                yield from _codes(item)
    elif isinstance(value, list):
        for item in value:
            yield from _codes(item)


def _grams(text: str):
    return {text[i:i + RUN] for i in range(len(text) - RUN + 1)}


def _open(item: dict, *names) -> dict:
    """手写的说明只有登记时标明 share = true 才出本机，其余写明留在本机。"""
    return {name: item.get(name, "") if item.get("share") or not item.get(name) else HELD for name in names}


def _why(result: dict, records: dict) -> str:
    """判定理由。带审查标题或引文的，改写成编号，不照抄。"""
    text = result["why"]
    for record in records.values():
        for part in (record.get("quote"), record.get("title")):
            if part and part in text:
                text = text.replace(part, record["no"])
    return text


def _proofs(proof: list[dict]) -> list[dict]:
    """同一来源的用例并成一行：核了几条、各是什么结果、不符的是哪几条。"""
    rows: dict = {}
    for entry in proof:
        row = rows.setdefault((entry.get("no"), entry["kind"], bool(entry.get("past"))), {
            "no": entry.get("no") or "没有", "kind": entry["kind"], "at": entry.get("at"), "version": (entry.get("version") or "")[:7], "changed": bool(entry.get("changed")),
            "past": bool(entry.get("past")), "count": {}, "measured": "", "cases": [], "more": 0})
        row["count"][entry["result"]] = row["count"].get(entry["result"], 0) + 1
        if str(entry.get("no")).startswith("R"):
            row["measured"] = entry["why"]
        elif entry["kind"] == "可控" and entry["result"] != "pass":
            if len(row["cases"]) < 6:
                row["cases"].append(entry["what"])
            else:
                row["more"] += 1
    return list(rows.values())


def _run(case: dict, group: str) -> dict:
    schemes, requests = case["candidates"].values(), case["requests"]
    return {
        "no": case["no"], "nature": case["nature"], "rehearsal": case["rehearsal"], "commit": (case["commit"] or "")[:7], "opened": case["opened"], "group": group,
        "continues": case["continues"], "carried": sum(item["request_id"] not in {request["id"] for request in requests} for item in schemes),
        "facts": {key: {name: fact[name] for name in ("expect", "result", "actual")} for key, fact in case["facts"].items()},
        "things": [{"id": key, "mark": item["mark"], "have": item["have"]} for key, item in case["stages"].items()],
        "funnel": funnel(case),
        "cost": {
            "请求": len(requests), "出图": sum(len(item["pictures"]) for item in requests), "token": sum((item["metered"] or {}).get("total_tokens") or 0 for item in requests),
            "分钟": round(max((item["end"] or 0 for item in requests), default=0) / 60, 1)},
        "limits": {name: amount for name, amount in (case["grant"]["limits"] or {}).items()}}


def funnel(case: dict) -> dict:
    """从可选任务到实际交出，各有几份。两份网页都用这一份。"""
    schemes = case["candidates"].values()
    # 数目依据的原件有一份读不到，就写未知，不当成没有。
    sure = lambda count, *kinds: None if any(kind in case["unread"] for kind in kinds) else count
    return {
        "可选任务": sure(case["plan"]["pool"], "plan"), "排上": sure(len(case["plan"]["rows"]), "plan"), "成方案": sure(len(schemes), "candidate"),
        "有真图": sure(sum(any(each["pictures"] for each in item["drawn"]) for item in schemes), "candidate"),
        "合格": sure(sum(any(answer.get("verdict") == "qualified" for answer in item["appraisals"]) for item in schemes), "candidate", "appraisal", "question"),
        "列过清单": sure(sum(bool(item["listed"]) for item in schemes), "candidate", *ledger.LISTS),
        # 对得上是哪一份清单、并经接收端同样核过的才有数，分不清或核不了的为空。看过几份清单、放宽过几次名额，都不算多交。
        "实际交出": case["given"]["count"]}


def gain(before: dict, after: dict) -> dict:
    """两次运行能不能比、比出什么。委托和上限有一样不同就不比，接续带着前一次的成果，也不比。清单的展示名额不同，交出几份本来就不同，也不比。
    份数多了只说份数：彼此是不是实质不同，这里没有核，不写成有效选择增加。shown 是清单用的展示名额。"""
    told = {"before": before["no"], "after": after["no"]}
    if before["continues"] or after["continues"]:
        return {**told, "verdict": "不可比", "why": "其中一次是接续，带着更早的成果"}
    if before["group"] != after["group"]:
        return {**told, "verdict": "不可比", "why": "委托或用量上限不同"}
    if before["shown"] != after["shown"]:
        return {**told, "verdict": "不可比", "why": "清单的展示名额或方向不同，交出几份本来就会不同"}
    if None in (before["funnel"]["实际交出"], after["funnel"]["实际交出"]):
        return {**told, "verdict": "不可比", "why": "其中一次实际交出几份还说不准"}
    more = {name: after["funnel"][name] - before["funnel"][name] for name in before["funnel"] if None not in (before["funnel"][name], after["funnel"][name])}
    if more["实际交出"] > 0:
        return {**told, "verdict": "实际交出多了", "why": f"多 {more['实际交出']} 份，都核过打得开。是不是实质不同没有核，不算有效选择增加。单次运行，不能推断稳定改善"}
    better = "、".join(name for name in ("排上", "成方案", "合格") if more.get(name, 0) > 0)
    return {**told, "verdict": "没有整体增益", "why": f"{better}多了，实际交出没有多" if better else "实际交出没有多"}


def summarize(content: dict) -> dict:
    now, plan, records = content["views"][-1], content["plan"], {record["no"]: record for record in content["records"]}
    groups = {case["no"]: hashlib.sha256(json.dumps([case["commission"].get("ref"), case["grant"]["limits"]], sort_keys=True).encode()).hexdigest()[:6] for case in content["cases"]}
    runs = [_run(case, groups[case["no"]]) for case in content["cases"]]
    shows = {case["no"]: (case["delivery"] or {}).get("policy") for case in content["cases"]}
    ordered = sorted(({**run, "shown": shows[run["no"]]} for run in runs), key=lambda item: item["opened"])
    counts: dict = {}
    for result in now["found"].values():
        counts[result["state"]] = counts.get(result["state"], 0) + 1
    found = {}
    for key, result in now["found"].items():
        review, passed = result.get("review", {}), [entry["last_pass"] for entry in result["proof"] if entry["result"] in ("fail", "stale") and entry.get("last_pass")]
        reviewed = next((record["no"] for record in records.values() if record["path"] == review.get("source") and record.get("commit") == review.get("version")), "")
        found[key] = {"proof": _proofs(result["proof"]), "review": {"result": review.get("result", "na"), "no": reviewed, "version": (review.get("version") or "")[:7]}}
        if passed:
            last = max(passed, key=lambda item: item["at"])
            found[key]["last_pass"] = {"at": last["at"], "version": last["version"][:7]}
    dated = [item["at"] for item in (*content["checks"], *content["records"])] + [case["opened"] for case in content["cases"]]
    summary = {
        "schema": SCHEMA, "zone": time.strftime("%z"), "evidence_at": max((at for at in dated if at <= content["made"]), default=0), "commit": now["commit"][:7], "changed": "未提交" in now["label"],
        "goal": _open(content["about"], "goal")["goal"], "counts": counts, "broken": len(content["broken"]),
        "omitted": ["委托、专业资料、收发全文、方案、判断和审查原文", "商品图和成品图", "用例的报错明细", "没有标明可以上传的手写说明"],
        "states": {key: list(item) for key, item in content["states"].items()}, "layers": plan["layers"], "lines": plan["lines"], "stages": [list(item) for item in ledger.STAGES],
        "nodes": [{name: node[name] for name in ("id", "name", "ask", "owner", "input", "work", "context", "output", "next", "back") if name in node} for node in plan["node"]],
        "indicators": [{**{name: item[name] for name in ("id", "node", "layer", "lines", "works", "title", "expect", "clause", "down") if name in item},
                        **({"fault": {name: item["fault"][name] for name in ("last", "first", "cause", "basis") if name in item["fault"]}} if item.get("fault") else {})} for item in plan["indicator"]],
        "views": [{"id": view["id"], "label": view["label"], "at": view["at"], "commit": view["commit"][:7], "found": {
            key: {"state": result["state"], "why": _why(result, records), "review": result.get("review", {}).get("result", "na")} for key, result in view["found"].items()}} for view in content["views"]],
        "found": found,
        "tracks": [{"name": item["name"], **_open(item, "version", "now", "done", "wait", "block", "next")} for item in content["tracks"]],
        "works": [{**{name: item[name] for name in ("id", "stage")}, **_open(item, "name", "step", "now", "next")} for item in content["works"]],
        "asks": [{"id": item["id"], **_open(item, "what", "facts", "effect", "advice", "meanwhile"), "options": item.get("options", []) if item.get("share") else [HELD]} for item in content["asks"]],
        "records": [{"no": item["no"], "kind": item["kind"], "result": item["result"] or "none", "version": (item.get("commit") or "")[:7], "at": item["at"], "title": _open(item, "title")["title"], "findings": len(item.get("findings") or [])} for item in content["records"]],
        "checks": [{"no": item["id"], "at": item["at"], "commit": item["commit"][:7], "changed": bool(item["changed"]), "tests": item["tests"], "bad": item["bad"], "steps": [{"name": step["name"], "ok": step["ok"]} for step in item["steps"]]} for item in content["checks"]],
        "runs": runs, "gains": [gain(before, after) for before, after in zip(ordered, ordered[1:])]}
    # 内容相同就是同一个快照，不看什么时候算的。
    same = {**summary, "views": [{**view, "at": 0} if view["id"] == "now" else view for view in summary["views"]]}
    return {**summary, "snapshot": hashlib.sha256(json.dumps(same, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:10], "made": content["made"]}


def page(summary: dict, base: dict | None, plan: dict) -> str:
    data = json.dumps({"now": summary, "base": base}, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return framed("share.html", plan).replace("/*DATA*/null", data)


def framed(name: str, plan: dict) -> str:
    """网页模板，嵌进两份网页共用的单元首页、风险视图和四个维度的判法。

    单元要交什么、风险问什么、哪几项已定后置或后来才定，都是仓库里公开的固定说明，随模板走，不进摘要，字段名单不变。
    """
    text = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    fixed = {
        "VIEWS": [plan.get("risk", []), plan.get("path", [])], "UNITS": plan.get("unit", []), "BLOCKS": plan.get("block", []),
        "LATER": {item["id"]: item["later"] for item in plan.get("indicator", []) if item.get("later")}, "FRESH": {item["id"]: True for item in plan.get("indicator", []) if item.get("since")}}
    read = lambda part: (HERE / part).read_text(encoding="utf-8")
    script = "\n".join([*(f"const {key}={text(value)};" for key, value in fixed.items()), *map(read, ("risks.js", "facets.js", "units.js"))])
    return read(name).replace("/*UNITS*/", read("units.css")).replace("/*RISKS*/", script).replace("/*CASES*/", read("cases.js") + read("m1.js"))


class Outlet:
    """发布台账，放在证据目录旁边。一个固定入口，一次一版，回读核对过才算发出。root 是认提交先后用的仓库。"""

    def __init__(self, folder: Path, root: Path = HERE.parents[1]):
        self.folder, self.root, self.path = folder, root, folder / "outlet.json"
        self.held = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {"url": None, "sent": [], "snapshots": []}

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        draft = self.folder / ".outlet.json"
        draft.write_text(json.dumps(self.held, ensure_ascii=False, indent=1), encoding="utf-8")
        draft.replace(self.path)

    def confirmed(self) -> dict | None:
        return next((item for item in reversed(self.held["sent"]) if item["state"] == "confirmed"), None)

    def keep(self, summary: dict, committed: float, commit: str, evidence: list[str], ledgers: dict[str, str]) -> None:
        """每个快照留一行，本机才能按摘要上的编号查回当时的状态。提交、它的时间、用到的每一条证据和各账本走到哪一步只留在本机，用来分先后。

        摘要一个字没变、账本却往后走了的，还是同一个快照，记下更靠后的那一步。
        """
        self.held["ledgers"] = {**self.held.get("ledgers", {}), **ledgers}
        known = next((item for item in self.held["snapshots"] if item["id"] == summary["snapshot"]), None)
        if known and "evidence" in known and (any(_bare(item) for item in known["evidence"]) or not self._lost(known, {"evidence": evidence}, None)):
            known["evidence"] = evidence
            self.save()
        self.held["snapshots"] = [item for item in self.held["snapshots"] if item is not known or "evidence" in item]
        if all(item["id"] != summary["snapshot"] for item in self.held["snapshots"]):
            self.held["snapshots"].append({
                **brief(summary), "at": summary["made"], "label": summary["views"][-1]["label"], "committed": committed, "evidence_at": summary["evidence_at"], "commit": commit, "evidence": evidence})
            self.save()

    def behind(self, name: str, done: str, summary: dict | None = None) -> str | None:
        """name 这个快照为什么不能盖掉 done。代码须是同一版或它的后代，它用过的证据须一条不少，每次运行的账本须接着它往后走。什么时候重建的不算数。

        提交的时间只在两版互不相承时才看，同一秒或更早的分不清先后，留着已发布的。以前登记的快照没有记证据，只能比最晚的一条。
        """
        kept = {item["id"]: item for item in self.held["snapshots"] if "committed" in item}
        if name not in kept or done not in kept:
            return None
        mine, theirs = kept[name], kept[done]
        if "evidence" not in theirs or "evidence" not in mine:
            return "代码比已发布的那一版早" if mine["committed"] < theirs["committed"] else "证据比已发布的那一版少，最晚的一条更早" if mine["evidence_at"] < theirs["evidence_at"] else None
        if mine["commit"] != theirs["commit"] and not self._follows(theirs["commit"], mine["commit"]):
            if self._follows(mine["commit"], theirs["commit"]):
                return "代码是已发布的那一版之前的"
            if mine["committed"] <= theirs["committed"]:
                return "代码和已发布的那一版互不相承，分不清先后"
        return self._lost(theirs, mine, summary)

    def _lost(self, theirs: dict, mine: dict, summary: dict | None) -> str | None:
        """theirs 用过的证据，mine 是不是都有。运行要比账本的内容和进度，叫同一个名字不算同一份。"""
        lost, ledgers = [], self.held.get("ledgers", {})
        for item in (item for item in theirs["evidence"] if item not in mine["evidence"]):
            run = item.partition("#")[0]
            now = [each for each in mine["evidence"] if each.partition("#")[0] == run]
            if not item.startswith("运行 ") or not now:
                lost.append(item)
            elif _bare(item):
                # 以前发布的只记了名字。用回读到的那一页补记的数来比，补不上就分不清。
                if "amounts" not in theirs:
                    return "已发布的那一版没有记账本走到哪一步，分不清先后，先拿线上回读到的页面再核对一次（confirm --page）"
                before, after = theirs["amounts"].get(run.rpartition("@")[2]), summary and amounts(summary).get(run.rpartition("@")[2])
                if before and after and any(b > a for b, a in zip(before, after)):
                    return f"{run} 的请求或原件比已发布的那一版少"
            elif not any(ledgers[each].startswith(ledgers[item]) for each in now):
                steps = lambda each: len(ledgers[each]) // ledger.STEP
                return (f"{run} 的账本只到第 {steps(now[0])} 步，已发布的到第 {steps(item)} 步" if any(ledgers[item].startswith(ledgers[each]) for each in now)
                        else f"{run} 的账本和已发布的那一份从同一处分开走了，分不清先后")
        return f"已发布的那一版用过的证据少了 {len(lost)} 条（{'、'.join(lost[:3])}）" if lost else None

    def _follows(self, early: str, late: str) -> bool:
        """late 是不是从 early 接着提交出来的。这个仓库里查不到的不算。"""
        return subprocess.run(["git", "merge-base", "--is-ancestor", early, late], cwd=self.root, capture_output=True).returncode == 0

    def decide(self, summary: dict, consent: dict | None) -> tuple[str, str]:
        """这一版现在能不能发。返回（做法，原因）。"""
        if not consent or consent.get("revoked"):
            return "held", "用户撤回了上传同意" if consent else "还没有用户对上传的同意"
        if consent.get("fields") != contract():
            return "held", "字段名单变了，原来的同意不覆盖"
        last = self.held["sent"][-1] if self.held["sent"] else None
        if last and last["state"] == "unknown":
            return "verify", f"上一次（{last['id']}）有没有发成还不知道，先回读核对"
        done = self.confirmed()
        if done and done["id"] == summary["snapshot"]:
            return "same", "和已发布的内容相同"
        if done and (why := self.behind(summary["snapshot"], done["id"], summary) or (summary["made"] < done["made"] and "比已发布的那一版旧")):
            return "stale", f"{why}，不能盖回去"
        return "send", "内容有变化" if done else "还没有发布过"

    def sent(self, summary: dict, url: str) -> None:
        if self.held["url"] not in (None, url):
            raise Unsafe("和登记的固定入口不是同一个链接")
        self.held["url"] = url
        self.held["sent"].append({**brief(summary), "made": summary["made"], "at": time.time(), "state": "unknown"})
        self.save()

    def confirm(self, read_back: str) -> str:
        """拿回读到的整页核对：快照、时间和每项状态都一致才算发出。"""
        last, told = self.held["sent"][-1], None
        if match := re.search(r'<script[^>]*id="data"[^>]*>(.*?)</script>', read_back, re.S):
            try:
                told = json.loads(match.group(1))["now"]
            except (ValueError, KeyError, TypeError):
                told = None
        same = told is not None and told["made"] == last["made"] and brief(told) == {name: last[name] for name in brief(told)}
        last["state"] = "confirmed" if same else "unknown"
        for item in self.held["snapshots"]:
            if same and item["id"] == last["id"]:
                item["amounts"] = amounts(told)
        self.save()
        return last["state"]

    def failed(self) -> None:
        """平台明确说没有发成。旧页还停在上一次核对过的那一版。"""
        self.held["sent"][-1]["state"] = "failed"
        self.save()


def brief(summary: dict) -> dict:
    now = summary["views"][-1]["found"]
    return {"id": summary["snapshot"], "states": {key: [result["state"], result["review"]] for key, result in now.items()}, "asks": [item["id"] for item in summary["asks"]]}


def _bare(item: str) -> bool:
    """只记了运行的名字、没有记账本走到哪一步的旧写法。"""
    return item.startswith("运行 ") and "#" not in item


def amounts(summary: dict) -> dict[str, list[int]]:
    """摘要里看得出的进度：每次运行几笔请求、几处有原件。只用来和没有记账本进度的旧快照比。"""
    return {f"{run['opened']:.0f}": [run["cost"]["请求"], sum(sum(item["have"]) for item in run["things"])] for run in summary["runs"]}


def ledgers(content: dict) -> dict[str, str]:
    """每次运行的账本叫什么、走过哪些步。名字带着走到第几步和那一步的记号，内容不同名字就不同。"""
    return {f"运行 {item['run']}@{item['opened']:.0f}#{item['progress']['steps']}-{item['progress']['marks'][-ledger.STEP:]}": item["progress"]["marks"] for item in content["cases"]}


def held(content: dict) -> list[str]:
    """这一版用到的每一条证据叫什么，只留在本机。同一条记录改了结论，算另一条：不能悄悄把没通过的改成通过。标题和引文改字不算。"""
    return [
        *(f"检查 {item['id']}" for item in content["checks"]), *ledgers(content),
        *(f"{item['kind']} {Path(item['path']).parent.name}/{Path(item['path']).name}@{(item.get('commit') or '')[:7]}@{item['at']:.0f}={item['result'] or 'none'}" for item in content["records"])]


def produce(content: dict, folder: Path, consent: dict | None = None, root: Path = HERE.parents[1]) -> dict:
    """写出待发页和本机预览，返回给本机工作台看的同步情况。查不过就撤下待发页。"""
    outlet = Outlet(folder, root)
    ready, look = folder / "待发.html", folder / "预览.html"
    try:
        summary = summarize(content)
        done = outlet.confirmed()
        text = page(summary, done and {name: done[name] for name in ("id", "made", "states", "asks")}, content["plan"])
        # 仓库里登记的文件名也是公开的：报错原文带着它们，不能因此把“改过哪个文件”当成私有原文。
        names = subprocess.run(["git", "ls-files", "src", "tests", "tools"], cwd=root, capture_output=True, text=True, check=True).stdout
        inspect(text, summary, content, names + "".join((HERE / name).read_text(encoding="utf-8") for name in ("indicators.toml", "ledger.py", "board.py")))
    except (Unsafe, KeyError, TypeError, ValueError) as error:
        for path in (ready, look):
            path.unlink(missing_ok=True)
        return {"action": "refused", "why": f"没有出摘要页：{error}", "sent": outlet.held["sent"][-5:], "snapshots": outlet.held["snapshots"]}
    outlet.keep(summary, content["committed"], content["views"][-1]["commit"], held(content), ledgers(content))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    ready.write_text(text, encoding="utf-8")
    look.write_text('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><style>body{margin:0}[hidden]{display:none!important}</style></head><body>' + text + "</body></html>", encoding="utf-8")
    action, why = outlet.decide(summary, consent)
    moved = [key for key, pair in brief(summary)["states"].items() if done and done["states"].get(key) != pair]
    return {"action": action, "why": why, "snapshot": summary["snapshot"], "bytes": len(text.encode()), "contract": contract(), "url": outlet.held["url"], "sent": outlet.held["sent"][-5:],
            "done": done and {"id": done["id"], "made": done["made"]}, "pending": moved, "snapshots": outlet.held["snapshots"]}


def main(words=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--share", type=Path, required=True, help="摘要目录，默认在证据目录旁的 share")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("next", help="这一版现在能不能发")
    commands.add_parser("sent", help="已经提交发布，结果还没核对").add_argument("--url", required=True)
    commands.add_parser("confirm", help="拿回读到的页面核对").add_argument("--page", type=Path, required=True)
    commands.add_parser("failed", help="平台明确说没有发成")
    options = parser.parse_args(words)
    outlet, summary = Outlet(options.share), json.loads((options.share / "summary.json").read_text(encoding="utf-8"))
    registry = options.share.parent / "evidence" / "sources.toml"
    consent = tomllib.loads(registry.read_text(encoding="utf-8")).get("upload") if registry.exists() else None
    # 没有出成待发页时，留着的 summary 是上一份的，不能拿它说可以发。
    action, why = outlet.decide(summary, consent) if (options.share / "待发.html").exists() else ("refused", "没有待发页，原因看刷新时写的那一行")
    if options.command == "next":
        print(f"{action}　{why}　快照 {summary['snapshot']}")
        return 0 if action in ("send", "same") else 1
    if options.command == "sent":
        if action != "send":
            print(f"不该发：{why}")
            return 1
        outlet.sent(summary, options.url)
        print("已记下，结果未知，请回读核对")
        return 0
    if not outlet.held["sent"]:
        print("还没有发布过")
        return 1
    if options.command == "failed":
        outlet.failed()
        return 0
    state = outlet.confirm(options.page.read_text(encoding="utf-8"))
    print("回读一致，已确认" if state == "confirmed" else "回读对不上，结果仍未知")
    return 0 if state == "confirmed" else 1


if __name__ == "__main__":
    sys.exit(main())
