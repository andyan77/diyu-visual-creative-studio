"""M1（委托、商品与版本）前置准备的验收命令。默认离线，不调用真实模型，不出图，也不做下游业务。

    uv run --no-cache --offline --no-project --python 3.12 tools/m1.py --evidence 私有证据目录
    uv run --no-cache --offline --no-project --python 3.12 tools/m1.py --public

不写 --evidence 或 --public 时，缺的真实原件照实报证据不足。--public 只判仓库里公开的案例，供 CI 用，不能据此说前置准备完整。
退出码：0 通过，1 未通过，2 证据不足，64 用法不对。只看前置准备（结论 A）。业务、交接和六条主线另外分别写，不互相代签。

验收集合在 tests/cases/intake/acceptance.json，先定下再跑。预期照委托原文手写，由不引用本程序的 check.py 核。
故意改坏的例子改的是真实源码的副本，看得出错、也说得出先错在哪一段，才算检出。结果写到 build/m1.json，终端、CI 和工作台读同一份。
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import runpy
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CASES, HAND = ROOT / "tests" / "cases" / "intake", ROOT / "tests" / "cases" / "exchange"
# 结论靠哪些文件成立。其中任一处变了，以前的结果就不再算数。
LEANS = ("src", "tests/cases/intake", "tests/cases/exchange", "tests/studio/test_intake.py", "tests/studio/support.py", "tools/m1.py")
STAGES = ("输入", "M1", "交接", "M2")
LINES = {"1": "专业知识与语义", "2": "搜索与抗收敛", "3": "上下文", "4": "决定与成立条件", "5": "需求与履约", "6": "性能、成本与可靠性"}
WORD = {"pass": "通过", "fail": "未通过", "lack": "证据不足"}
check = runpy.run_path(str(CASES / "check.py"))["check"]


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def basis() -> dict[str, str]:
    files = [path for name in LEANS for path in ([ROOT / name] if (ROOT / name).is_file() else sorted((ROOT / name).rglob("*"))) if path.is_file() and "__pycache__" not in path.parts]
    return {path.relative_to(ROOT).as_posix(): sha(path.read_bytes()) for path in files}


# ---- 逐案逐段核。在独立进程里跑，src 可以是改坏了的副本 ----


def probe(src: str, plan: list[dict]) -> list[dict]:
    """每案只做委托接收，存下、重读、再做一遍，然后交给专业适配。每一段写下哪里不对。"""
    sys.path.insert(0, src)
    from contracts.codec import parse
    from contracts.execution import Receipt
    from contracts.search import Commission, Matrix
    from harness import Harness
    from harness.controlled import ControlledExecutor
    from studio import Studio
    from studio.intake import attach, freeze

    class Reader(ControlledExecutor):
        """列举取预设的或存下的真实原返。局部求助只凭那一行写的字认是哪一条，分不清就只能取头一个。"""
        saved, fates, asked, missing, home = None, [], [], [], None

        def _answer(self, request, text, fault, pictures):
            usual = super()._answer(request, text, None, pictures)
            self.asked.append(text)
            if "程序照专业声明算完以后还定不了的" in text:
                rows = []
                for line in (line for line in text.split("\n") if re.match(r"\w+（ask）", line)):
                    hit = next((fate for word, fate in self.fates if word in line), {"why": "这次没有对应的去向"})
                    rows.append({"id": line.partition("（")[0], **hit})
                return Receipt("completed", json.dumps([{"answers": "[]", "limits": "[]", "requirements": json.dumps(rows, ensure_ascii=False)}], ensure_ascii=False), received_digest=usual.received_digest)
            if self.saved is None:
                return usual
            # 两次列举问的是同一份，按请求号查是哪一次，每次回放都给当时那一次的。
            with sqlite3.connect(self.home / "harness.sqlite3") as ledger:
                place, = ledger.execute("SELECT position FROM requests WHERE request_id = ?", (request.request_id,)).fetchone()
            if (kept := self.saved.get((sha(text.encode()), place)) or self.saved.get(place.partition("/")[0])) is None:
                self.missing.append(text[:40])
                return Receipt("failed", "", received_digest=usual.received_digest, note="没有这一份提问的真实原返")
            return Receipt("completed", json.dumps(kept, ensure_ascii=False), received_digest=usual.received_digest)

    results, made = [], {}
    for case in plan:
        started, out = time.perf_counter(), {"name": case["name"], "path": case["path"], "kind": case["kind"], "stages": {name: [] for name in STAGES}, "traced": [0, 0]}
        results.append(out)
        with tempfile.TemporaryDirectory() as home:
            try:
                want, source = read(Path(case["expected"])), read(Path(case["commission"]))
                commission, paths = attach(source, Path(case["commission"]).parent)
                grant, material = read(Path(case["grant"])), Path(case["material"]).read_text(encoding="utf-8")
                claims, listing = (read(Path(case[name])) if case.get(name) else None for name in ("declared", "inventory"))
                Reader.saved = kept(case["real"]) if case.get("real") else {name: [items] for name, items in read(CASES / case["turns"]).items()} if case.get("turns") else None
                Reader.fates, Reader.asked, Reader.missing = case.get("fates", []), [], []
                given = {"name": case.get("material_name", "样例手册"), "version": case.get("material_version", "1"), "text": material}

                def studio(name: str):
                    where = Reader.home = Path(home) / name
                    return Studio(Harness(where, grant["operator"], grant["project"], Reader(where / "controlled", replies=read(CASES / "replies.json"))))

                def go(one, intake=True):
                    return one.prepare(case["name"], commission, given, grant, "搭配专家", inventory=listing, before=made.get(case.get("before")), paths=paths, declared=claims, intake=intake)
                one = studio("one")
                done = go(one)
                if Reader.missing:
                    out["stale"] = "存下的真实原返对不上现在的提问文字，旧证据不再算数"
                got = json.loads(json.dumps(done["files"].get("intake"), ensure_ascii=False))
                if not got:
                    out["stages"]["M1"].append(f"没有交出结果：{'；'.join(done.get('reasons', done.get('next', [])))[:300]}")
                    continue
                made[case["name"]] = got
                # 输入：登记的就是给的那一份。
                recorded = one.harness.recorded(case["name"], "input")
                saved = json.loads(json.dumps(recorded["commission"], ensure_ascii=False))
                out["stages"]["输入"] += [f"登记的{name}不是给的那一份" for name in ("text", "facts", "id", "version") if name != "facts" and saved[name] != commission[name] or name == "facts" and [
                    (item["id"], item["text"]) for item in saved["facts"]] != [(item["id"], item["text"]) for item in commission.get("facts", ())]]
                if got["material"]["ref"] != sha(given["text"].replace("\r\n", "\n").encode()):
                    out["stages"]["输入"].append("资料的摘要对不上原件")
                # M1：只拿手写的预期核。
                out["stages"]["M1"] += check(want, got)
                if one.query(case["name"], None, "intake/intake").get("content") != got:
                    out["stages"]["M1"].append("存下再读出来的不是同一份")
                asked = [item["position"] for item in one.harness.query(case["name"])["positions"]]
                out["asked"], out["downstream"] = len(asked), len([name for name in asked if not name.startswith("requirements-")])
                again = json.loads(json.dumps(go(studio("two"))["files"].get("intake"), ensure_ascii=False))
                out["same"], out["digest"] = again == got, sha(json.dumps(got, ensure_ascii=False, sort_keys=True).encode())
                out["trail"] = trail(one, case["name"])
                out["stages"]["M1"] += [f"交出的结果少了 {name}" for name, *_ in read(CASES / "acceptance.json")["contract"] if name not in got]
                out["traced"] = traced(got, commission, one, case["name"], asked)
                out["characters"] = sum(len(text) for text in set(Reader.asked))
                out["points"], out["intake"] = [[item["kind"], item["text"]] for item in got["points"]], got
                if not claims:
                    continue
                # 交接：专业适配收到的、发去解读的、写进生效委托的，都是这一份。
                before = len(Reader.asked)
                whole = go(one, intake=False)
                files, wrong = json.loads(json.dumps(whole["files"], ensure_ascii=False)), out["stages"]["交接"]
                if not files:
                    out["stages"]["M2"].append(f"没有写出矩阵：{'；'.join(whole.get('reasons', []))[:300]}")
                    continue
                effective, rows = files["commission"], {item["id"]: item for item in got["requirements"]}
                if files["usage"].get("intake") != got:
                    wrong.append("使用表依据的不是这一份委托接收")
                for line in (line for text in Reader.asked[before:] for line in text.split("\n") if re.match(r"\w+（ask）", line)):
                    if (row := rows.get(line.partition("（")[0])) and row["text"] not in line:
                        wrong.append(f"发去解读时没有写明 {row['id']} 是哪一条：“{row['text']}”")
                landed = {item["id"]: item for item in effective["prepared"]["requirements"]}
                wrong += [f"要求 {name} 没有交到" for name in rows if (landed.get(name, {}).get("quote"), landed.get(name, {}).get("text")) != (rows[name]["quote"], rows[name]["text"])]
                spec = freeze(parse(Commission, effective), parse(Matrix, files["matrix"]))
                said = got["separate"]["apart"] if got["separate"] else got["commission"].get("separate")
                for what, mine, theirs in (
                        ("套数和怎么算", got["goal"] and (got["goal"]["count"], got["goal"]["rule"]), spec.goal and (spec.goal.count, spec.goal.rule)), ("能不能分开交", said, spec.separate),
                        ("履约要核的不同方案数", got["distinct"], parse(Commission, effective).kinds)):
                    if mine != theirs:
                        wrong.append(f"{what}没有照样交到：交出 {mine}，收到 {theirs}")
                # M2：收到之后有没有照强度落实。这里只核用没用对 M1 的字段，不核专业取舍。
                fixed, bad = {item["id"] for item in effective["fixed"]}, out["stages"]["M2"]
                for name, row in rows.items():
                    held = f"req-{name}" in fixed
                    if held and (row.get("force") in ("open", "prefer", "reference", "differ") or row.get("each") is False):
                        bad.append(f"{name}“{row['text']}”不是每份都要守的，却写成了固定条件")
                    if not held and row.get("force") in ("must", "forbid") and row.get("each") and not row.get("distinct"):
                        bad.append(f"{name}“{row['text']}”每份都要守，却没有写进固定条件")
                for word, fate in case.get("fates", []):
                    for row in (row for row in landed.values() if word in row["text"] and "minor" in fate and not wrong):
                        if row.get("minor") != fate["minor"]:
                            bad.append(f"{row['id']}“{row['text']}”的解读记错了")
            except Exception as error:  # 改坏了的源码可能在任何一处崩，崩也算看得出来。
                out["stages"]["M1" if "intake" not in out else "交接"].append(f"跑不下去：{type(error).__name__} {str(error)[:200]}")
            finally:
                out["seconds"] = round(time.perf_counter() - started, 3)
    return results


def kept(real: dict) -> dict[tuple[str, str], list]:
    """真实运行里（实发全文的摘要，哪一次）→ 收到的原返。只读，不对账，不续跑。"""
    home, found = Path(real["home"]), {}
    database = sqlite3.connect(f"file:{home / 'harness.sqlite3'}?mode=ro", uri=True)
    for place, sent, raw in database.execute("SELECT position, sent_ref, raw_ref FROM requests WHERE run_id = ? AND position LIKE 'requirements-%' AND raw_ref IS NOT NULL ORDER BY position", (real["run"],)):
        text, answer = ((home / "originals" / name).read_bytes() for name in (sent, raw))
        body = json.loads(answer)
        found[sha(text), place] = body["items"] if isinstance(body, dict) else body
    database.close()
    return found


def trail(studio, run: str) -> list[dict]:
    """每次提问实际发出的全文和收到的原返。"""
    found = [studio.query(run, item["requests"][-1]["request_id"])["request"] for item in studio.harness.query(run)["positions"]]
    return [{name: item.get(name) for name in ("position", "sent_text", "raw", "visibility")} for item in found]


def traced(got: dict, commission: dict, studio, run: str, asked) -> list[int]:
    """能不能回到依据：每条要求和从原话读出的数目引得到原话，图和事实是给的那一份，每次提问有实发和原返。返回（回得去的，应当回得去的）。"""
    marks = [row["quote"] in commission["text"] for row in got["requirements"]]
    marks += [bool(item["quote"]) and item["quote"] in commission["text"] for item in got["origins"] if item["by"] == "words" and item["field"] != "distinct"]
    marks += [item in commission["facts"] for item in ({name: value for name, value in fact.items() if value is not None} for fact in got["commission"]["facts"])]
    marks += [any(image["ref"] == each["ref"] for each in commission["images"]) for image in got["commission"].get("images", ())]
    marks += [bool(got["commission_ref"] and got["material"]["ref"])]
    for place in studio.harness.query(run)["positions"]:
        last = studio.query(run, place["requests"][-1]["request_id"])["request"]
        marks.append(bool(last.get("sent_text") and last.get("raw")))
    return [sum(marks), len(marks)]


# ---- 汇总 ----


def run_probe(src: Path, plan: list[dict]) -> list[dict]:
    done = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--probe", str(src)], input=json.dumps(plan), capture_output=True, text=True, timeout=300, cwd=tempfile.gettempdir())
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return [{"name": case["name"], "path": case["path"], "kind": case["kind"], "stages": {**{name: [] for name in STAGES}, "M1": [f"跑不起来：{done.stderr.strip()[-300:]}"]}, "traced": [0, 1]} for case in plan]


def first(results: list[dict]) -> str | None:
    """头一个对不上的是哪一段。各案都看，取最靠前的。"""
    return next((stage for stage in STAGES if any(item["stages"][stage] for item in results)), None)


def spoiled(error: dict, plan: list[dict]) -> dict:
    """把真实源码的副本改坏一处，再照样跑一遍。"""
    with tempfile.TemporaryDirectory() as folder:
        shutil.copytree(ROOT / "src", Path(folder) / "src", ignore=shutil.ignore_patterns("__pycache__"))
        path = Path(folder) / error["file"]
        text = path.read_text(encoding="utf-8")
        if text.count(error["old"]) != 1:
            return {**error, "found": None, "said": "要改的那一句在现在的源码里找不到，这个反例没有跑"}
        path.write_text(text.replace(error["old"], error["new"]), encoding="utf-8")
        results = run_probe(Path(folder) / "src", plan)
    where = first(results)
    return {**error, "found": where, "said": next((f"{item['name']}：{item['stages'][where][0]}" for item in results if where and item["stages"][where]), "没有看出来")}


def units() -> dict[str, list[str]]:
    sys.path.insert(0, str(ROOT / "tools"))
    from check import BOOT
    done = subprocess.run([sys.executable, "-B", "-c", BOOT, json.dumps([str(ROOT / "src")]), str(ROOT / "tests" / "studio"), "test_intake.py"], capture_output=True, text=True, timeout=300, cwd=tempfile.gettempdir())
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {}


def entry() -> list[str]:
    """照用户的用法从命令行跑一遍：写出、重读、再跑不重问。"""
    wrong = []
    with tempfile.TemporaryDirectory() as folder:
        def call(*words: str):
            done = subprocess.run([sys.executable, "-B", "-m", "studio", "--home", f"{folder}/home", "--replies", str(CASES / "replies.json"), *words], capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT / "src")}, timeout=120)
            return done.returncode, json.loads(done.stdout)
        words = ["prepare", "--run", "m1", "--commission", str(CASES / "raw.json"), "--material", str(HAND / "material.md"), "--inventory", str(HAND / "inventory.json"), "--declared", str(HAND / "declarations.json"),
                 "--grant", str(HAND / "grant.json"), "--expert", "搭配专家", "--out", f"{folder}/out", "--intake"]
        code, _ = call(*words)
        if code or (found := check(read(CASES / "raw.expected.json"), read(Path(folder) / "out" / "intake.json"))):
            return [f"命令行跑不出对的结果（退出码 {code}）", *(found if not code else [])]
        written = (Path(folder) / "out" / "intake.json").read_bytes()
        if call("query", "--run", "m1", "--record", "intake/intake")[1].get("content") != json.loads(written):
            wrong.append("从运行记录重读出来的不是同一份")
        call(*words)
        if (Path(folder) / "out" / "intake.json").read_bytes() != written or len(call("query", "--run", "m1")[1]["positions"]) != 2:
            wrong.append("再执行一次，结果变了或又问了一遍")
    return wrong


def plans(evidence: Path | None) -> tuple[list[dict], list[dict], list[str]]:
    """公开的案例、私有的真实案例，和登记了却缺原件的。"""
    spec = read(CASES / "acceptance.json")
    hand = {"material": str(HAND / "material.md"), "inventory": str(HAND / "inventory.json"), "declared": str(HAND / "declarations.json"), "grant": str(HAND / "grant.json")}
    public = [{**hand, **case, "kind": "结构化输入" if case["path"] == "B" else "预设原返", "commission": str(CASES / f"{case.get('of', case['name'])}.json"), "expected": str(CASES / f"{case['name']}.expected.json")} for case in spec["cases"]]
    if not evidence or not (evidence / "cases.json").exists():
        return public, [], [] if not evidence else [f"{evidence} 里没有 cases.json"]
    private, lost = [], []
    for case in read(evidence / "cases.json")["cases"]:
        case = {**case, **{name: str(evidence / case[name]) for name in ("commission", "expected", "material", "inventory", "declared", "grant") if case.get(name)}, "kind": "真实原返回放" if case.get("real") else "结构化输入"}
        if case.get("real"):
            case["real"] = {**case["real"], "home": str(evidence / case["real"]["home"])}
        gone = [name for name in ("commission", "expected", "material", "inventory", "declared", "grant") if case.get(name) and not Path(case[name]).is_file()]
        gone += ["真实运行的账本"] if case.get("real") and not (Path(case["real"]["home"]) / "harness.sqlite3").is_file() else []
        (lost if gone else private).append(f"{case['name']} 缺 {'、'.join(gone)}" if gone else case)
    return public, private, lost


def rate(top: int, all_: int, unit: str) -> dict:
    return {"top": top, "all": all_, "unit": unit, "state": "lack" if not all_ else "pass" if top == all_ else "fail"}


def judge(spec: dict, facts: dict) -> dict:
    """只凭事实下结论，不碰文件。缺关键证据的一律证据不足，不能写成通过。"""
    results, errors, tests, public = facts["cases"], facts["errors"], facts["tests"], facts["public"]
    live, stale = [item for item in results if not item.get("stale")], [item["name"] for item in results if item.get("stale")]
    real = [item for item in live if item["kind"] == "真实原返回放" and item.get("intake")]
    asked = {case["name"] for case in spec["cases"]}
    ran = {item["name"] for item in live if item.get("intake")}
    # 正确的版本自己就不对时，改坏了也“看得出来”，那不算检出。
    clean = {item["name"] for item in live if item.get("intake") and not any(item["stages"].values())} >= asked
    caught = {item["id"]: clean and bool(item["found"]) for item in errors}

    def proven(item: dict) -> bool:
        return bool(item["tests"] or item["errors"]) and all(tests.get(name, ["none"])[0] == "pass" for name in item["tests"]) and all(caught.get(name) for name in item["errors"])
    covered = {item["id"]: proven(item) for item in spec["requirements"]}
    wanted = len(asked) + len([item for item in results if item["name"] not in asked]) + len(facts["lost"])
    controls = [item for item in live if item["kind"] != "真实原返回放"]
    alarms = [f"{item['name']}：{line}" for item in controls for stage in STAGES for line in item["stages"][stage]]
    metrics = {
        "1 必要输入、输出和来源可追溯": rate(sum(item["traced"][0] for item in live), sum(item["traced"][1] for item in live), "处依据"),
        "2 必要要求有效验证覆盖": rate(sum(covered.values()), len(spec["requirements"]), "条要求"),
        # 跑了却没有交出结果是程序不对。缺原件、原返失效或没有给，是证据不够，两样不混。
        "3 有效案例独立执行完成": {**rate(len(ran), wanted, "案"), **({"state": "lack"} if len(ran) < wanted and all(item.get("intake") for item in live) else {})},
        "4 已知关键错误检出": rate(sum(caught.get(item["id"], False) for item in spec["errors"]), len(spec["errors"]), "个反例"),
        "5 正确对照误报": {**rate(len(controls) - len({line.partition("：")[0] for line in alarms}), len(controls), "个正确对照没有误报"), "wrong": len(alarms)},
        "6 缺证据却报通过": {"top": facts["fooled"][0], "all": facts["fooled"][1], "unit": "次，分母是故意拿掉证据的次数", "state": "lack" if not facts["fooled"][1] else "fail" if facts["fooled"][0] else "pass"},
        "7 同版回放一致": rate(sum(bool(item.get("same")) for item in live), len(live), "案"),
        "8 关键反例首次偏差定位": rate(sum(clean and item["found"] == item["at"] for item in errors), len(spec["errors"]), "个反例"),
        "9 独立验证时执行了下游业务": {"top": sum(item.get("downstream", 0) for item in live), "all": sum(item.get("asked", 0) for item in live), "unit": "次，分母是全部请求", "state": "fail" if any(item.get("downstream") for item in live) else "pass" if live else "lack"}}

    def of(*names: str) -> str:
        states = [metrics[next(key for key in metrics if key.startswith(name))]["state"] for name in names]
        return "fail" if "fail" in states else "lack" if "lack" in states else "pass"

    def worst(*states: str) -> str:
        return "fail" if "fail" in states else "lack" if "lack" in states else "pass"
    raws = "pass" if real else "lack"
    needs = {
        "P1 独立运行": (worst("fail" if facts["entry"] else "pass", of("3", "7", "9")), "从命令行跑出、重读、再跑不重问，逐案也都跑完" if not facts["entry"] else "；".join(facts["entry"])),
        "P2 原始输入、事实、权限和版本": (worst("pass" if {item["path"] for item in live} >= {"A", "B", "C", "D"} else "lack", "lack" if public or facts["lost"] else raws), "四条输入路径" + ("，只有公开的编造案例" if public else f"，真实案例 {len([item for item in live if item['name'] not in asked])} 份")),
        "P3 独立的验收依据": (worst("fail" if facts["dependent"] else "pass", "fail" if facts["unquoted"] else "pass"), "预期照原文手写，核对脚本不引用被测程序" if not (facts["dependent"] or facts["unquoted"]) else "；".join([*facts["dependent"], *facts["unquoted"]])),
        "P4 字段契约和语义可追溯": (of("1"), "intake/1，见 src/studio/accept.py"),
        "P5 处理、上下文、原返和采纳可见": (worst("pass" if any(item.get("asked") for item in live) else "lack", "lack" if public or stale else raws), "每次提问的实发、原返和采纳都查得到" + (f"；{'、'.join(stale)} 的真实原返已失效" if stale else "")),
        "P6 正常、边界、异常、反例和回归": (worst(of("2", "4", "5", "8"), "lack" if not tests else "fail" if any(state[0] in ("fail", "error") for state in tests.values()) else "pass"), f"{len(tests)} 条用例，{len(spec['errors'])} 个改坏源码的反例"),
        "P7 CI 和 M1 到 M2 的交接": ("fail" if not facts["wired"] or any(line for item in controls for line in item["stages"]["交接"]) else "pass", "统一检查会跑这条命令" if facts["wired"] else "统一检查还没有接上"),
        "P8 工作台": (facts["board"][0], facts["board"][1])}
    scope = {name: state for name, (state, _) in needs.items() if not (public and name[:2] in ("P2", "P5", "P8"))}
    shown = [{**item, "open": open_(item, live)} for item in spec["known"]]
    bad = {stage: [f"{item['name']}（{item['kind']}）：{line}" for item in live for line in item["stages"][stage]] for stage in STAGES}
    lines = {}
    for number, name in LINES.items():
        mine = [item for item in spec["requirements"] if number in item["lines"]]
        lines[f"{number} {name}"] = {"top": sum(covered[item["id"]] for item in mine), "all": len(mine), "requirements": [item["id"] for item in mine]}

    def told(stage: str, *also: str) -> tuple[str, list[str]]:
        known = [f"{item['id']} {item['text']}" for item in shown if item["where"] == stage and item["open"]]
        lines_ = [line for name in (*also, stage) for line in bad[name]]
        return ("fail" if known or lines_ else "pass" if real else "lack"), [*lines_, *known]
    return {
        "metrics": metrics, "needs": {name: {"state": state, "why": why} for name, (state, why) in needs.items()}, "covered": covered, "known": shown, "lines": lines, "stale": stale,
        "A": worst(*scope.values(), *(item["state"] for item in metrics.values()), "lack" if facts["lost"] or stale else "pass"),
        "B": dict(zip(("state", "why"), told("M1", "输入"))), "C": dict(zip(("state", "why"), told("交接"))), "beyond": bad["M2"]}


def open_(item: dict, results) -> bool:
    """这条已知缺陷现在还在不在，跑出来看。没有现成例子可跑的，照登记算还在。"""
    if "needs" not in item:
        return True
    case = next((each for each in results if each["name"] == item["case"]), None)
    if "absent" in item["needs"]:
        return not case or any(item["needs"]["absent"] in text for _, text in case.get("points", []))
    return not case or not any(kind == item["needs"]["point"] and item["needs"].get("says", "") in text for kind, text in case.get("points", []))


def fooled(spec: dict, facts: dict) -> list[int]:
    """把关键证据逐样拿掉或弄旧，看还会不会判通过。返回（被骗的次数，试了几次）。"""
    tries = [{**facts, "cases": facts["cases"][1:]}, {**facts, "tests": {}}, {**facts, "errors": []}, {**facts, "errors": facts["errors"][1:]}, {**facts, "lost": ["某案 缺原件"]},
             {**facts, "cases": [{**item, "intake": None} if n == 0 else item for n, item in enumerate(facts["cases"])]}, {**facts, "cases": [{**item, "same": False} if n == 0 else item for n, item in enumerate(facts["cases"])]},
             {**facts, "cases": [{**item, "traced": [0, 1]} if n == 0 else item for n, item in enumerate(facts["cases"])]}, {**facts, "cases": []},
             {**facts, "cases": [{**item, "stages": {**item["stages"], "M1": ["故意写错"]}} if n == 0 else item for n, item in enumerate(facts["cases"])]}]
    if not facts["public"]:
        tries += [{**facts, "cases": [item for item in facts["cases"] if item["kind"] != "真实原返回放"]}, {**facts, "cases": [{**item, "stale": "旧"} if item["kind"] == "真实原返回放" else item for item in facts["cases"]]},
                  {**facts, "board": ("lack", "没有")}, {**facts, "board": ("fail", "对不上")}]
    return [sum(judge(spec, {**item, "fooled": [0, 1]})["A"] == "pass" for item in tries), len(tries)]


def core(result: dict) -> str:
    """结果的指纹：同样的代码、案例和结论得同一个。时间、耗时和工作台那一项不算，所以重跑或重出页面不会变。"""
    kept_ = {"basis": result["basis"], "inputs": result["inputs"], "metrics": result["metrics"], "needs": {name: value for name, value in result["needs"].items() if not name.startswith("P8")},
             "known": result["known"], "B": result["B"], "C": result["C"], "lines": result["lines"], "cases": [[item["name"], item.get("digest"), item["stages"]] for item in result["cases"]]}
    return sha(json.dumps(kept_, ensure_ascii=False, sort_keys=True).encode())[:12]


def boarded(evidence: Path | None, mark: str | None) -> tuple[str, str]:
    """本机工作台上写的，是不是就是这一次的结果。"""
    page = evidence and evidence.parent / "board" / "page" / "index.html"
    if not page or not page.is_file():
        return "lack", "没有找到本机工作台的页面"
    found = re.search(r'"m1": \{"mark": "(\w+)"', page.read_text(encoding="utf-8"))
    if not found:
        return "lack", "工作台还没有收进 M1 验收的结果"
    return ("pass", f"{page}#unit-M1 与这次的结果一致") if found[1] == mark else ("lack", f"工作台上是另一次的结果（{found[1]}），要先收进这一次的再重出页面")


def accept(evidence: Path | None, public: bool) -> dict:
    spec, (open_plan, private, lost) = read(CASES / "acceptance.json"), plans(None if public else evidence)
    if not public and not evidence:
        lost = ["没有给私有证据目录，真实委托、商品原件和真实原返都没有看"]
    with ThreadPoolExecutor(max_workers=min(8, (os.cpu_count() or 4))) as pool:
        whole, tests, called = pool.submit(run_probe, ROOT / "src", [*open_plan, *private]), pool.submit(units), pool.submit(entry)
        errors = list(pool.map(lambda item: spoiled(item, open_plan), spec["errors"]))
        cases, tests, called = whole.result(), tests.result(), called.result()
    source = (CASES / "check.py").read_text(encoding="utf-8")
    names = {alias.name.split(".")[0] for node in ast.walk(ast.parse(source)) if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names} | {(node.module or "").split(".")[0] for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ImportFrom)}
    unquoted = []
    for case in (*open_plan, *private):
        want, commission = read(Path(case["expected"])), read(Path(case["commission"]))
        unquoted += [f"{case['name']} 的预期引了原文没有的“{item['in']}”" for item in want["requirements"] if item["in"] not in commission["text"]]
    facts = {
        "public": public, "cases": cases, "errors": errors, "tests": tests, "entry": called, "lost": lost, "dependent": [f"核对脚本引用了被测的 {name}" for name in sorted(names & {"contracts", "cie", "harness", "studio"})],
        "unquoted": unquoted, "wired": "m1.accept(" in (ROOT / "tools" / "check.py").read_text(encoding="utf-8"), "board": ("lack", "")}
    # 验证者自己也要验：假定其余都好，逐样拿掉证据，看它会不会照样说通过。
    facts["fooled"] = fooled(spec, {**facts, "board": ("pass", "")})

    def git(*words: str) -> str:
        return subprocess.run(["git", *words], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    files = basis()
    result = {
        "schema": "m1/1", "at": time.time(), "public": public, "commit": git("rev-parse", "HEAD"), "changed": git("status", "--porcelain", "--untracked-files=no").splitlines(), "basis": sha(json.dumps(files, sort_keys=True).encode())[:12], "files": files,
        "inputs": {case["name"]: {"kind": case["kind"], "path": case["path"], "commission": sha(Path(case["commission"]).read_bytes())[:12], "expected": sha(Path(case["expected"]).read_bytes())[:12],
                                  "material": f"{case.get('material_name', '编造的样例手册')} {sha(Path(case['material']).read_bytes())[:12]}", "declared": case.get("declared") and sha(Path(case["declared"]).read_bytes())[:12]} for case in (*open_plan, *private)},
        "cases": cases, "errors": [{name: item[name] for name in ("id", "kind", "text", "at", "found", "said")} for item in errors], "tests": tests, "lost": lost, **judge(spec, facts), "about": spec["about"], "contract": spec["contract"], "work": spec["work"],
        "requirements": [{name: item[name] for name in ("id", "text", "lines", "tests", "errors")} for item in spec["requirements"]]}
    result["mark"] = core(result)
    return {**result, **judge(spec, {**facts, "board": boarded(evidence, result["mark"])})}


def save(result: dict, out: Path | None = None) -> None:
    for path in filter(None, (ROOT / "build" / "m1.json", out and out / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(result['at']))}-{result['commit'][:7]}.json")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


def reasons(result: dict) -> list[str]:
    """没有通过的是哪几样，给统一检查列出来。"""
    return [] if result["A"] == "pass" else [
        *(f"{name}：{WORD[item['state']]}，{item['why']}" for name, item in result["needs"].items() if item["state"] == "fail"), *(f"{name}：{item['top']}/{item['all']}" for name, item in result["metrics"].items() if item["state"] != "pass"),
        *(f"{item['name']} 错在 {stage}：{line}" for item in result["cases"] for stage in STAGES for line in item["stages"][stage]), *(f"{item['id']} 应在 {item['at']}，认出在 {item['found']}：{item['said']}" for item in result["errors"] if item["found"] != item["at"])]


def show(result: dict, evidence: Path | None) -> None:
    print(f"M1 前置准备验收{'（只看公开案例）' if result['public'] else ''}　结果 {result['mark']}")
    print(f"代码 {result['commit'][:7]}{'，另有没提交的改动' if result['changed'] else ''}　依据文件 {result['basis']}")
    for name, item in result["inputs"].items():
        print(f"  输入 {name}　路径 {item['path']}　{item['kind']}　委托 {item['commission']}　资料 {item['material']}　声明 {item['declared'] or '无'}")
    print("\n八项必要交付")
    for name, item in result["needs"].items():
        print(f"  {WORD[item['state']]}　{name}　{item['why']}")
    print("\n九项指标")
    for name, item in result["metrics"].items():
        print(f"  {WORD[item['state']]}　{name}　{item['top']}/{item['all']} {item['unit']}")
    missed = [item for item in result["errors"] if item["found"] != item["at"]]
    print("\n反例" + ("都认得出，先错在哪一段也对" if not missed else "有没认出或说错地方的"))
    for item in result["errors"]:
        print(f"  {item['id']} {item['kind']}：{item['text']}　应在 {item['at']}，认出在 {item['found'] or '没有认出'}")
    print("\n各案的首次偏差")
    for item in result["cases"]:
        where = next((stage for stage in STAGES if item["stages"][stage]), None)
        print(f"  {item['name']}　{item['kind']}　{item.get('stale') or (f'先错在 {where}：' + item['stages'][where][0] if where else '各段都对')}　{item.get('seconds', 0)} 秒，提问 {item.get('asked', 0)} 次 {item.get('characters', 0)} 字")
    print("\n结论，各自成立，不互相代签")
    print(f"  A 前置准备：{WORD[result['A']]}")
    for key, name in (("B", "M1 业务实现"), ("C", "M1 到 M2 的交接")):
        print(f"  {key} {name}：{ {'pass': '所验范围内正确', 'fail': '有已确认的缺陷', 'lack': '证据不足'}[result[key]['state']]}")
        for line in result[key]["why"]:
            print(f"      {line}")
    print("  D 六条主线，只算 M1 范围：" + "，".join(f"{name} {item['top']}/{item['all']}" for name, item in result["lines"].items()))
    for line in result["beyond"]:
        print(f"  留给 M2 的：{line}")
    print("\n没有验证的：真实模型每次都读得对（回放只证存下的那几次），专业上是否合适，创意有没有增益")
    for line in result["lost"]:
        print(f"缺：{line}")
    print(f"原件 {evidence or '没有给'}　逐条结果 {ROOT / 'build' / 'm1.json'}" + (f"　工作台 {evidence.parent / 'board' / 'page' / 'index.html'}#unit-M1" if evidence else ""))
    print("具备进入 M1 正式施工和验收的条件" if result["A"] == "pass" and not result["public"] else "公开案例通过。前置准备是否完整要连私有证据一起看" if result["A"] == "pass" else "还不具备进入 M1 正式施工和验收的条件")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(message, file=sys.stderr)
        sys.exit(64)


def main() -> int:
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--evidence", type=Path, default=os.environ.get("DIYU_M1_EVIDENCE"), help="私有证据目录，里面有 cases.json。也可以写进环境变量 DIYU_M1_EVIDENCE")
    parser.add_argument("--public", action="store_true", help="只判公开案例，供 CI 用")
    parser.add_argument("--out", type=Path, help="另存一份结果，例如工作台的证据目录")
    parser.add_argument("--probe", help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.probe:
        print(json.dumps(probe(options.probe, json.load(sys.stdin)), ensure_ascii=False))
        return 0
    evidence = Path(options.evidence).expanduser().resolve() if options.evidence and not options.public else None
    result = accept(evidence, options.public)
    save(result, options.out)
    show(result, evidence)
    return {"pass": 0, "fail": 1, "lack": 2}[result["A"]]


if __name__ == "__main__":
    sys.exit(main())
