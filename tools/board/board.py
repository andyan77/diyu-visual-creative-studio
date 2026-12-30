"""工程全景工作台。读统一检查的逐条结果、运行账本和审查记录，算出每项指标的状态，写成一份本机网页。

只读：不派发、不调用模型、不出图，也不改运行数据。状态只从证据算出，没有手工改状态的入口。
结果含私有原件，只写到代码仓库外。删掉 tools/board 不影响主工程。
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import html
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    sys.exit("需要 Python 3.12，请照 tools/board/README.md 里的命令运行")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import cases  # noqa: E402
import ledger  # noqa: E402
import m1  # noqa: E402
import share  # noqa: E402

STATES = {
    "fail": ("红", "未通过"), "part": ("黄", "部分成立"), "pass": ("绿", "本范围通过"), "work": ("蓝", "建设或验证中"),
    "none": ("灰", "缺证或原证失效"), "void": ("黑", "未建设"), "na": ("—", "不适用"),
}
# 汇总时谁先露出来。必要项失败不被通过的数量抵消。
ORDER = ("fail", "part", "none", "work", "void", "pass", "na")
# 作者自己的说法只作说明，不能让指标变绿。
INDEPENDENT = {"独立审查", "明确免审"}
# 专业效果只认这几种依据。可控用例和演练只说明处理得对，照列，不能让效果变绿。
WORTH = {"真实", "独立评价", "用户决定"}
# 代码在不在、接没接上。只供“工程实现”那一栏，不参与最终验收。
LANDED = "代码"


class Unreadable(Exception):
    """证据读不出来，或内容与登记的不符。"""


def blob(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def working_files(root: Path) -> dict[str, str]:
    """工作区里现在的文件 → 内容指纹。"""
    found = [path for folder in ("src", "tests", "tools") for path in (root / folder).rglob("*") if path.is_file() and "__pycache__" not in path.parts]
    return {path.relative_to(root).as_posix(): blob(path.read_bytes()) for path in found}


def git(root: Path, *words: str) -> str:
    return subprocess.run(["git", "-c", "core.quotepath=false", *words], cwd=root, capture_output=True, text=True, check=True).stdout


def committed_files(root: Path, commit: str) -> dict[str, str]:
    try:
        lines = git(root, "ls-tree", "-r", commit, "--", "src", "tests", "tools").splitlines()
    except subprocess.CalledProcessError as error:
        raise Unreadable(f"查不到提交 {commit[:7]}：{error.stderr.strip()}") from error
    return {name: head.split()[2] for head, name in (line.split("\t", 1) for line in lines)}


def concerning(files: dict[str, str], patterns) -> dict[str, str]:
    """指标依赖的那几个文件。以 / 结尾的写法指整个目录。"""
    return {name: key for name, key in files.items() if any(name == p or p.endswith("/") and name.startswith(p) or fnmatch.fnmatchcase(name, p) for p in patterns)}


def test_file(name: str) -> str:
    group, module, *_ = name.split(".")
    return f"tests/{group}/{module}.py"


class Evidence:
    """登记过的全部证据，按时间排好。读不出来的留在 broken 里，照样给人看。"""

    def __init__(self, folder: Path, root: Path = ROOT):
        self.folder, self.root, self.broken = folder, root, []
        self.sources = tomllib.loads((folder / "sources.toml").read_text(encoding="utf-8")) if (folder / "sources.toml").exists() else {}
        self.checks = sorted(self._checks(), key=lambda item: item["at"])
        self.records = sorted(self._records(), key=lambda item: item["at"])
        self.unread = []
        self.runs = list(self._runs())

    def _miss(self, what: str, why) -> None:
        self.broken.append({"what": what, "why": str(why)})

    def _checks(self):
        for path in sorted((self.folder / "checks").glob("*.json")):
            try:
                found = json.loads(path.read_text(encoding="utf-8"))
                if found["schema"] != "check/1":
                    raise Unreadable(f"不认识的格式 {found['schema']}")
                yield {**found, "path": str(path), "id": path.stem}
            except (OSError, ValueError, KeyError, Unreadable) as error:
                self._miss(f"检查记录 {path.name}", error)

    def _records(self):
        """审查、复核、评测和用户决定。结论取自原件：审查报告读它自己的 status，文字记录核对引用的那句确实在原件里。"""
        for number, item in enumerate(self.sources.get("record", []), 1):
            item = {**item, "no": f"D{number}"}
            try:
                text = Path(item["path"]).expanduser().read_text(encoding="utf-8")
                result, quote = item.get("result"), item.get("quote")
                if item["path"].endswith("report.json"):
                    report = json.loads(text)
                    result = {"PASS": "pass", "FAIL": "fail"}.get(report["status"], "none")
                    found = report.get("peer_report", {})
                    quote = found.get("summary") or quote
                    item = {**item, "by": f"{report['reviewer']} {report['peer_metadata'].get('observed_model', '')}".strip(), "findings": [
                        {name: finding.get(name) for name in ("mechanism", "message", "evidence", "consumer", "next_action")} for finding in found.get("findings", []) if finding.get("blocking")]}
                    named = report["identity"].get("commit")
                    if named and named != git(self.root, "rev-parse", item["commit"]).strip():
                        raise Unreadable(f"报告审的是 {named[:7]}，登记成了 {item['commit'][:7]}")
                elif not quote or quote not in text:
                    raise Unreadable("引用的那句话不在原件里")
                if _stamp(item["at"]) > time.time() + 60:
                    raise Unreadable("登记的时间还没有到。这样写会一直不生效，查实的不符也显示不出来")
                files = committed_files(self.root, item["commit"]) if item.get("commit") else {}
                yield {**item, "result": result, "quote": quote, "files": files, "at": _stamp(item["at"])}
            except (OSError, ValueError, KeyError, Unreadable, subprocess.CalledProcessError) as error:
                self._miss(f"{item.get('kind', '记录')}：{item.get('title', item.get('path'))}", error)

    def _runs(self):
        """只读获准展示的那几次运行。同一账本里没有列出的运行，一个字也不读出来。"""
        for number, item in enumerate(self.sources.get("run", []), 1):
            item = {**item, "no": f"R{number}"}
            try:
                home = Path(item["home"]).expanduser()
                case = cases.extended(ledger.read(home, item["run"], item["operator"]), home, item["operator"], item.get("prepared"))
                files = committed_files(self.root, item["commit"]) if item.get("commit") else {}
                yield {**item, "files": files, "case": case, "facts": ledger.facts(case), "key": f"{item['name']}"}
            except (OSError, ValueError, KeyError, Unreadable, ledger.Denied) as error:
                self._miss(f"运行 {item.get('name', item.get('run'))}", error)
                self.unread.append(item)


def _stamp(value) -> float:
    return value.timestamp() if hasattr(value, "timestamp") else float(value)


def _since(item: dict) -> float:
    """这条要求从什么时候起才有。原来就有的是 0。"""
    return _stamp(item["since"]) if item.get("since") else 0.0


def judge(item: dict, files: dict[str, str], checks: list[dict], records: list[dict], runs: list[dict], active: set, known: set[str], reached: set[str] | None = None, seen: dict | None = None) -> dict:
    """一项指标在 files 这个版本上的状态，只看给出的这些证据。reached 是正常入口走得到的源文件，不给就不核接没接上，seen 写明核的是哪一版、什么时候。"""
    if item.get("na"):
        return {"state": "na", "why": item["na"], "proof": []}
    if item.get("build"):
        path, _, symbol = item["build"].partition("::")
        if path not in files or symbol and symbol not in known:
            return {"state": "void", "why": f"还没有 {item['build']}", "proof": []}
    now, proof = concerning(files, item.get("code", [])), []
    if item.get("code") and reached is not None:
        proof.append({**_landed(item, now, reached), **(seen or {})})
    for wanted in item.get("tests", []):
        names = sorted({name for check in checks for name in check["tests"] if fnmatch.fnmatchcase(name, wanted)} or {wanted})
        for name in names:
            last = next((check for check in reversed(checks) if name in check["tests"]), None)
            if last is None:
                proof.append({"what": name, "kind": "可控", "result": "none", "why": "没有这条用例的结果"})
                continue
            if any(name not in check["tests"] and any(test_file(other) == test_file(name) for other in check["tests"]) for check in checks[checks.index(last) + 1:]):
                # 同一个文件后来又跑过，里面已经没有它：删了或改了名。照列给人看，不再算数。
                proof.append({"what": name, "kind": "可控", "result": "none", "why": "这条用例后来删了或改了名", "at": last["at"], "version": last["commit"], "source": last["path"], "no": last["id"], "past": True})
                continue
            result, detail = last["tests"][name]
            before = {**concerning(last["files"], item.get("code", [])), test_file(name): last["files"].get(test_file(name))}
            after = {**now, test_file(name): files.get(test_file(name))}
            moved = sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))
            passed = next((check for check in reversed(checks) if check["tests"].get(name, [""])[0] == "pass"), None)
            entry = {
                "what": name, "kind": "可控", "at": last["at"], "version": last["commit"], "changed": bool(last["changed"]), "source": last["path"], "no": last["id"],
                "moved": moved, "detail": detail, "last_pass": passed and {"at": passed["at"], "version": passed["commit"]}}
            if result in ("fail", "error"):
                # 改了代码不算修好，要等复验。
                proof.append({**entry, "result": "fail", "why": "代码已改，还没有复验" if moved else "实测不符"})
            elif result == "skip":
                proof.append({**entry, "result": "none", "why": "这条用例被跳过"})
            elif moved:
                proof.append({**entry, "result": "stale", "why": f"之后改过 {'、'.join(moved[:3])}{' 等' if len(moved) > 3 else ''}，原结果不再算数"})
            else:
                proof.append({**entry, "result": "pass", "why": "符合"})
    if item.get("fact"):
        proof += _real(item, now, runs)
    told = [record for record in records if item["id"] in record.get("covers", ())]
    for record in told:
        before = concerning(record["files"], item.get("code", [])) if record.get("commit") else now
        result, moved = record["result"], sorted(name for name in before.keys() | now.keys() if before.get(name) != now.get(name))
        proof.append({
            "what": record["title"], "kind": record["kind"], "result": "stale" if moved and result == "pass" else result, "at": record["at"], "moved": moved,
            "why": record["quote"] + ("。之后代码改过，要在现在的版本上再核" if moved else ""), "version": record.get("commit"), "source": record["path"], "no": record["no"], "by": record.get("by"),
            # 同一个题目重新核过的，以最近一次为准，早先的照列。
            **({"past": True} if any(other["title"] == record["title"] and other["at"] > record["at"] for other in told) else {})})
    if item.get("layer") == "value":
        proof = [{**entry, "result": "handled", "why": "只说明处理得对，不说明专业效果"} if entry["kind"] not in {*WORTH, LANDED} and entry["result"] == "pass" else entry for entry in proof]
    if since := _since(item):
        # 要求是后来才定的：更早的通过和审查都不抵它。更早查实的不符照留。
        proof = [{**entry, "result": "stale", "why": "这条要求是之后才定的，更早的结果不抵它"} if entry["result"] in ("pass", "handled") and entry["kind"] != LANDED and (entry.get("at") or 0) < since else entry for entry in proof]
        records = [record for record in records if record["at"] >= since or record["result"] == "fail"]
    review = _review(item, now, records)
    return {**_weigh(item, proof, review, active), "proof": proof, "review": review}


def _landed(item: dict, now: dict, reached: set[str]) -> dict:
    """这项能力的代码在不在、从正常入口走不走得到。只说明接上了，不说明做得对，最终验收不看它。"""
    gone = [wanted for wanted in item["code"] if not concerning(now, [wanted])]
    loose = sorted(name for name in now if name.startswith("src/") and name.endswith(".py") and name not in reached)
    why = f"还没有 {'、'.join(gone[:3])}" if gone else f"正常入口走不到 {'、'.join(loose[:3])}" if loose else f"{len(now)} 个文件都在，从正常入口走得到"
    return {"what": "代码落盘并接上正常入口", "kind": LANDED, "result": "none" if gone or loose else "pass", "why": why}


def _real(item: dict, now: dict, runs: list[dict]) -> list[dict]:
    """从真实运行账本里逐项核出来的结果。旧版本的真实运行照列，但不替现在的版本作证。"""
    found, empty, gone = [], [], [{
        "what": f"登记过的运行 {run.get('name', run.get('run'))}", "kind": run.get("nature", "真实"), "result": "none", "why": "账本读不出来，最近一次的结果说不准，不拿更早的顶替", "version": run.get("commit"), "source": f"{run.get('home')}#{run.get('run')}", "no": run["no"]}
        for run in runs if "facts" not in run]
    for run in runs:
        fact = run.get("facts", {}).get(item["fact"])
        if fact is None:
            continue
        same = bool(now) and concerning(run["files"], item.get("code", [])) == now
        result = fact["result"]
        if result == "pass" and not same:
            result = "stale"
        found.append({
            "what": f"{run['name']}：{fact['expect']}", "kind": run["nature"], "result": result, "why": fact["actual"] + ("。那是更早的程序，之后代码改过，要在现在的版本上再跑" if result == "stale" else ""), "at": run["case"]["opened"],
            "version": run.get("commit"), "source": f"{run['home']}#{run['run']}", "no": run["no"], "case": run["key"], "detail": "\n".join(fact.get("detail", []))})
        empty.append(bool(fact.get("empty")))
    if not found:
        return gone or [{"what": item["fact"], "kind": "真实", "result": "none", "why": "没有核过这一项的真实运行"}]
    # 每一项只看最近一次有东西可核的运行。核了却说不清的照样算数，不退回更早那次。更早的照列，不参与判断。
    latest = max(range(len(found)), key=lambda i: (not empty[i], found[i]["at"]))
    return [*gone, *(entry if i == latest else {**entry, "past": True} for i, entry in enumerate(found))]


def _review(item: dict, now: dict, records: list[dict]) -> dict:
    """这项指标依赖的代码，有没有哪次独立审查通过或明确免审时就是现在这样。

    没有的话写明是哪一种：open 正在审，fail 点了这一项的名还没有改，redo 点过名、之后改了代码，cleared 改过以后又审了一次、没有再点它但整体没有通过，unsure 那次没有通过但没有点这一项的名，
    unformed 审过却没有形成结论，lapsed 审过之后代码改了，none 从来没有审过。只有 pass 和 waived 算数。
    """
    if not item.get("code"):
        return {"result": "na", "why": "不涉及代码"}
    ruled = [{**record, "same": concerning(record["files"], item["code"]) == now} for record in records if record["kind"] in INDEPENDENT and record.get("commit")]
    held = [record for record in ruled if record["same"]]

    def told(result: str, why: str, record: dict) -> dict:
        return {"result": result, "why": why, "version": record["commit"], "source": record["path"], "at": record["at"], "quote": record["quote"]}

    for kind, word in (("独立审查", "pass"), ("明确免审", "waived")):
        for record in reversed(held):
            if record["kind"] == kind and record["result"] == word:
                return told(word, f"{kind}：{record['title']}", record)
    asked = [record for record in ruled if record["kind"] == "独立审查"]
    if asked and asked[-1]["same"] and asked[-1]["result"] == "open":
        return told("open", f"已经送审，等结论：{asked[-1]['title']}", asked[-1])
    named = next((record for record in reversed(asked) if record["result"] == "fail" and item["id"] in record.get("hits", ())), None)
    last = next((record for record in reversed(asked) if record["same"]), None)
    if named and last and last["result"] == "fail" and last["at"] > named["at"]:
        return told("cleared", f"上次独立审查点过这一项，改过以后又审了一次，没有再点它，那次整体没有通过：{last['title']}", last)
    if named:
        return told("fail", f"独立审查未通过，点了这一项：{named['title']}", named) if named["same"] else told("redo", f"上次独立审查点过这一项，之后改了代码，还没有复核：{named['title']}", named)
    if last:
        if last["result"] == "fail":
            # 一次审查没有通过，不等于它看过的每一项都有问题。没有点名的如实写待核。
            return told("unsure", f"那次独立审查没有通过，没有点这一项的名，有没有受影响待核：{last['title']}", last)
        return told("unformed", f"审过，没有形成有效结论：{last['title']}", last)
    if passed := next((record for record in reversed(asked) if record["result"] == "pass" and concerning(record["files"], item["code"])), None):
        return told("lapsed", f"审过，之后代码改了，原来的结论不再算数：{passed['title']}", passed)
    return {"result": "none", "why": "现在的代码还没有经过独立审查，也没有免审决定"}


def _weigh(item: dict, proof: list[dict], review: dict, active: set) -> dict:
    live = [entry for entry in proof if not entry.get("past") and entry["result"] in ("pass", "fail", "stale", "none", "handled") and entry["kind"] != LANDED and (entry["kind"] not in ("作者自验", "审核线程", "用户决定") or item.get("layer") == "value" and entry["kind"] == "用户决定")]
    if bad := [entry for entry in live if entry["result"] == "fail"]:
        open_ = [entry for entry in bad if not entry.get("moved")]
        return {"state": "fail", "why": f"{len(open_)} 条实测不符" + (f"，另有 {len(bad) - len(open_)} 条改过代码还没有复验" if len(open_) < len(bad) else "") if open_ else f"代码已改，{len(bad)} 条还没有复验"}
    good, old = [entry for entry in live if entry["result"] == "pass"], [entry for entry in live if entry["result"] == "stale"]
    if live and len(good) == len(live):
        if review["result"] in ("pass", "waived", "na"):
            return {"state": "pass", "why": review["why"] if review["result"] != "na" else "必要结果都成立"}
        return {"state": "part", "why": f"结果成立，{review['why']}"}
    if good:
        return {"state": "part", "why": f"{len(good)}/{len(live)} 条有效，其余{'原证失效' if old else '缺证'}"}
    if old:
        return {"state": "none", "why": f"原证失效：{old[0]['why']}"}
    if item.get("since") and not live:
        return {"state": "none", "why": "新增要求，待验证：现在的版本还没有用例或真实证据"}
    if active & set(item.get("works", ())):
        return {"state": "work", "why": "正在施工，还没有可用的结果"}
    return {"state": "none", "why": live[0]["why"] if live else "还没有证据"}


def gather(states) -> str:
    found = list(states)
    return next((state for state in ORDER if state in found), "none")


def stray(plan: dict, checks: list[dict]) -> list[str]:
    """最近一次统一检查里不符、却没有哪项指标认领的用例。"""
    wanted = [name for item in plan["indicator"] for name in item.get("tests", [])]
    return sorted(name for name, (result, _) in (checks[-1]["tests"] if checks else {}).items() if result in ("fail", "error") and not any(fnmatch.fnmatchcase(name, each) for each in wanted))


def told(record: dict, plan: dict, files: dict[str, str]) -> dict:
    """给网页看的一条记录。说的是工作台自己那几条阻断的，另写明登记之后工作台有没有再改过。"""
    shown = {key: value for key, value in record.items() if key != "files"}
    own = any(f"阻断{block['mark']}" in record.get("title", "") for block in plan.get("block", []) if not block["items"])
    return {**shown, "moved": concerning(record["files"], ["tools/board/"]) != concerning(files, ["tools/board/"])} if own and record.get("commit") else shown


def build(evidence: Evidence, plan: dict, head: dict) -> dict:
    """从头重放：每来一份检查记录就重算一遍，得出各版本的状态和变化。最后一站是现在的工作区。"""
    active = {work["id"] for work in evidence.sources.get("work", []) if work.get("stage") == "进行中"}
    stops = [{
        "id": check["id"], "label": f"{check['commit'][:7]}{'＋未提交' if check['changed'] else ''}", "at": check["at"], "files": check["files"],
        "commit": check["commit"], "upto": check["at"], "known": None} for check in evidence.checks]
    now = {"id": "now", "label": f"{head['commit'][:7]}{'＋未提交' if head['changed'] else ''}（现在）", "at": head["at"], "files": head["files"], "commit": head["commit"], "upto": head["at"]}
    views, past = [], {}
    for stop in [*stops, now]:
        checks = [check for check in evidence.checks if check["at"] <= stop["upto"]]
        records = [record for record in evidence.records if record["at"] <= stop["upto"]]
        # 读不出来的运行不知道是什么时候的，只在现在这一版里拦着，不去改以前各版的样子。
        runs = [*(run for run in evidence.runs if run["case"]["opened"] <= stop["upto"]), *(evidence.unread if stop is now else ())]
        found = {item["id"]: judge(item, stop["files"], checks, records, runs, active if stop is now else set(), head["known"], head.get("reached"), {"version": stop["commit"], "at": stop["at"]}) for item in plan["indicator"] if stop is now or _since(item) <= stop["upto"]}
        for key, result in found.items():
            trail = past.setdefault(key, [])
            if not trail or trail[-1]["state"] != result["state"]:
                trail.append({"state": result["state"], "why": result["why"], "at": stop["at"], "version": stop["label"], "was": trail[-1]["state"] if trail else None})
        views.append({
            "id": stop["id"], "label": stop["label"], "at": stop["at"], "commit": stop["commit"],
            "found": found if stop is now else {key: {"state": result["state"], "why": result["why"], "review": {"result": result.get("review", {}).get("result", "na")}, "rows": _brief(result["proof"])} for key, result in found.items()}})
    return {
        "made": head["at"], "stages": [list(item) for item in ledger.STAGES], "committed": head["committed"], "views": views, "trail": past, "plan": plan, "broken": evidence.broken, "states": STATES,
        "works": evidence.sources.get("work", []), "steps": evidence.sources.get("step", []), "asks": evidence.sources.get("ask", []), "tracks": evidence.sources.get("track", []),
        "about": evidence.sources.get("about", {}), "records": [told(record, plan, head["files"]) for record in evidence.records], "stray": stray(plan, evidence.checks),
        "standings": cases.standings(evidence.runs, evidence.records),
        "cases": [{"key": run["key"], "no": run["no"], "stages": ledger.stages(run["case"]), "nature": run["nature"], "commit": run.get("commit"), "note": run.get("note", ""), "facts": run["facts"], "funnel": share.funnel(run["case"]), **run["case"]} for run in evidence.runs],
        "checks": [{
            "id": check["id"], "at": check["at"], "commit": check["commit"], "changed": check["changed"], "steps": check["steps"], "tests": len(check["tests"]),
            "bad": sum(result in ("fail", "error") for result, _ in check["tests"].values())} for check in evidence.checks]}


def _brief(proof: list[dict]) -> list[dict]:
    """历史版本只留每种依据各有几条、是什么结果，够重算四个维度，不带明细。"""
    counted: dict = {}
    for entry in proof:
        if not entry.get("past"):
            counted.setdefault(entry["kind"], {}).setdefault(entry["result"], 0)
            counted[entry["kind"]][entry["result"]] += 1
    return [{"kind": kind, "count": count} for kind, count in counted.items()]


def reach(root: Path, entry: str = "studio.__main__") -> set[str]:
    """从正常入口顺着 import 走得到的源文件。函数里面才 import 的也算。"""
    names = {".".join(path.relative_to(root / "src").with_suffix("").parts).removesuffix(".__init__"): path for path in (root / "src").rglob("*.py")}
    seen, left = set(), [entry]
    while left:
        name = left.pop()
        if name in seen or name not in names:
            continue
        seen.add(name)
        left.append(name.rpartition(".")[0])
        inside = name if names[name].name == "__init__.py" else name.rpartition(".")[0]
        for node in ast.walk(ast.parse(names[name].read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                left += [each.name for each in node.names]
            elif isinstance(node, ast.ImportFrom):
                above = inside.split(".")[:len(inside.split(".")) - node.level + 1] if node.level else []
                home = ".".join([*above, *([node.module] if node.module else [])])
                left += [home, *(f"{home}.{each.name}" for each in node.names)]
    return {names[name].relative_to(root).as_posix() for name in seen}


def symbols(root: Path) -> set[str]:
    """源码里现有的函数和类名，用来判断一项能力建了没有。"""
    return {name for path in (root / "src").rglob("*.py") for name in re.findall(r"^\s*(?:def|class) (\w+)", path.read_text(encoding="utf-8"), re.M)}


def collect(root: Path, folder: Path) -> str | None:
    """把刚跑完的检查记录收进证据目录。同一份只收一次。"""
    made = root / "build" / "check.json"
    if not made.exists():
        return None
    data = made.read_bytes()
    found = json.loads(data)
    target = folder / "checks" / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(found['at']))}-{found['commit'][:7]}.json"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return target.name


def accepted(root: Path, folder: Path) -> dict | None:
    """M1 验收命令写下的结果，原样给网页看，这里不另判。连私有证据一起判的才算数，公开组只另列一行。

    代码、案例或私有原件变过的，写明是哪几件，标成失效。旧判据写下的只留在历次里，不再当成结论。
    当前结果按验收的时间定：迟到的旧结果只进历次，盖不掉后来的。写坏的一份跳过，另写明是哪一份。
    """
    unread: list[str] = []

    def loaded(path: Path) -> dict | None:
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
            return found if {"mark", "at", "commit", "A", "schema", "public", "files"} <= found.keys() else unread.append(path.name)
        except (OSError, ValueError, AttributeError):
            unread.append(path.name)

    def kept(made: Path, public: bool) -> list[tuple[Path, dict]]:
        place = folder / ("m1-public" if public else "m1")
        if made.exists() and (found := loaded(made)) and found["public"] == public:
            target = place / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(found['at']))}-{found['commit'][:7]}.json"
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(made.read_bytes())
        return sorted(((path, found) for path in place.glob("*.json") if (found := loaded(path)) and found["public"] == public), key=lambda pair: pair[1]["at"])
    whole, part = kept(root / "build" / "m1.json", False), kept(root / "build" / "m1-public.json", True)
    if not whole:
        return None
    past = [found for _, found in whole]
    last, moved = past[-1], m1.stale(past[-1])
    found = {"mark": last["mark"], "fresh": not moved, "moved": moved, "withdrawn": last["schema"] != m1.SCHEMA, "path": str(whole[-1][0]), "unread": sorted(set(unread)), "times": len(whole), "at": last["at"], "commit": last["commit"], "A": last["A"],
             "past": [{"at": item["at"], "commit": item["commit"], "mark": item["mark"], "A": item["A"], "withdrawn": item["schema"] != m1.SCHEMA} for item in reversed(past)], "public_only": None}
    if part:
        only = part[-1][1]
        found["public_only"] = {**{name: only[name] for name in ("mark", "at", "commit", "A")}, "fresh": not m1.stale(only)}
    # 首页和脱敏摘要都用这一句，跟着证据变，不靠人改。
    found["standing"] = "M1 前置：还没有用现在的判据跑过" if found["withdrawn"] else m1.standing(last, moved)
    found["interrupted"] = "m1.json" in unread or not (root / "build" / "m1.json").exists()
    if found["interrupted"]:
        found["standing"] = f"M1 前置：当前结果不可核，最后可读 {last['mark']}，待恢复"
    return found if found["withdrawn"] else {"mark": last["mark"], **{name: value for name, value in last.items() if name not in ("mark", "files", "tests")}, **found, "tests": len(last["tests"])}


def inside_repository(place: Path) -> bool:
    return any((folder / ".git").is_file() or (folder / ".git" / "HEAD").is_file() for folder in (place, *place.parents))


def write(out: Path, content: dict, evidence: Evidence) -> Path:
    """写出网页。用到的图片原样复制到旁边，不改原件。"""
    pictures = out / "files"
    pictures.mkdir(parents=True, exist_ok=True)
    for run in evidence.runs:
        for ref, name in run["case"]["files"].items():
            if not (pictures / name).exists():
                shutil.copyfile(Path(run["home"]).expanduser() / "originals" / ref, pictures / name)
    data = json.dumps(content, ensure_ascii=False).replace("</", "<\\/")
    page = share.framed("page.html", content["plan"]).replace("/*DATA*/null", data).replace("{{MADE}}", html.escape(str(content["made"])))
    draft = out / ".index.html"
    draft.write_text(page, encoding="utf-8")
    draft.replace(out / "index.html")
    # 打开着的网页隔一会儿读一次这个小文件，发现有更新就提示。
    (out / "made.js").write_text(f"window.MADE={content['made']!r};\n", encoding="utf-8")
    return out / "index.html"


def definitions() -> dict:
    """指标、单元和阻断的定义。时间换成秒，好写进网页。"""
    plan = tomllib.loads((HERE / "indicators.toml").read_text(encoding="utf-8"))
    plan["indicator"] = [{**item, **({"since": _since(item)} if item.get("since") else {})} for item in plan["indicator"]]
    return plan


def main(words=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, required=True, help="证据目录，内有 sources.toml 和 checks/，须在代码仓库外")
    parser.add_argument("--out", type=Path, help="网页写到哪里，默认是证据目录旁的 page")
    parser.add_argument("--check", action="store_true", help="先跑一遍统一检查再刷新。退出码是检查的结论")
    options = parser.parse_args(words)
    folder = options.evidence.expanduser().resolve()
    out = (options.out or folder.parent / "page").expanduser().resolve()
    if inside_repository(out) or inside_repository(folder):
        print("证据和网页含私有原件，请放在代码仓库外")
        return 2
    code = subprocess.run([sys.executable, str(ROOT / "tools" / "check.py")], cwd=ROOT).returncode if options.check else 0
    taken = collect(ROOT, folder)
    evidence = Evidence(folder)
    head = {
        "commit": git(ROOT, "rev-parse", "HEAD").strip(), "committed": float(git(ROOT, "show", "-s", "--format=%ct", "HEAD")), "changed": bool(git(ROOT, "diff", "--name-only", "HEAD", "--", "src", "tests", "tools").strip()),
        "at": time.time(), "files": working_files(ROOT), "known": symbols(ROOT), "reached": reach(ROOT)}
    content = build(evidence, definitions(), head)
    content["m1"] = accepted(ROOT, folder)
    if content["m1"]:
        content["about"] = {**content["about"], "goal": "｜".join(filter(None, (content["about"].get("goal"), content["m1"]["standing"])))}
    # 摘要页出不出得来，都不影响本机这一页。
    content["share"] = share.produce(content, folder.parent / "share", evidence.sources.get("upload"), ROOT)
    page = write(out, content, evidence)
    counted = {}
    for result in content["views"][-1]["found"].values():
        counted[result["state"]] = counted.get(result["state"], 0) + 1
    print(f"已写出 {page}\n检查记录 {taken or '没有新的'}，指标 " + "，".join(f"{STATES[state][0]} {counted[state]}" for state in STATES if state in counted))
    print(f"可上传的摘要：{content['share']['why']}" + (f"，快照 {content['share']['snapshot']}，{content['share']['bytes'] // 1024} KB" if "snapshot" in content["share"] else ""))
    if content["m1"]:
        print(f"M1 验收 {content['m1']['mark']}{'' if content['m1']['fresh'] else '，已失效：' + '、'.join(content['m1']['moved'][:5])}")
    for item in content["broken"]:
        print(f"读不出：{item['what']}，{item['why']}")
    return code


if __name__ == "__main__":
    sys.exit(main())
