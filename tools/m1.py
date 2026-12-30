"""M1（委托、商品与版本）前置准备的验收命令。默认离线，不调用真实模型，不出图，也不做下游业务。

    uv run --no-cache --offline --no-project --python 3.12 tools/m1.py --evidence 私有证据目录
    uv run --no-cache --offline --no-project --python 3.12 tools/m1.py --public

--public 只判仓库里公开的案例，供 CI 用，不能据此说前置准备完整。两种结果分开存：完整的写 build/m1.json，公开的写 build/m1-public.json。
退出码：0 通过，1 未通过，2 证据不足，64 用法不对，70 验收程序自己跑断、没有结论。只看前置准备（结论 A）。业务、交接和六条主线另外分别写，不互相代签。

必验集合和职责在 tests/cases/intake/acceptance.json，先定下再跑，跑完逐项对账，少了就是缺证。应当有什么由预期、委托、授权和资料推出，不从交出的结果里数，由不引用本程序的 check.py 核。
验收程序自己也要验：正确的结果逐格换一次值，拿同一案别的反例来冒充，把证据逐件拿掉，都要看得出来。
私有原件的摘要记在证据目录的 封存.json，它自己的摘要写在验收定义里，所以少一件、换一版都看得出来。补了新原件，用 --seal 重新封存，再把摘要写进验收定义。
故意改坏的例子改的是真实源码的副本。每个反例写死改坏以后哪几处从什么变成什么，多一处、少一处、换一个值都不算它。真的这样变了、又因为这个变化在指定的那一栏和那个对象上看出来，才算检出。
完整组通过，另要有对这一版验收程序的独立复验。作者自验再齐，也只到证据不足。
"""

from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import html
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
import tomllib
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CASES, HAND = ROOT / "tests" / "cases" / "intake", ROOT / "tests" / "cases" / "exchange"
FULL, PUBLIC = ROOT / "build" / "m1.json", ROOT / "build" / "m1-public.json"
# 结论靠哪些文件成立。其中任一处变了，以前的结果就不再算数。私有原件另由 stock 逐件列出。
LEANS = ("src", "tests/cases/intake", "tests/cases/exchange", "tests/studio/test_intake.py", "tests/studio/support.py", "tests/m1", "tools/m1.py", "tools/check.py", "tools/board/m1.js", "tools/board/board.py")
STAGES = ("输入", "M1", "交接", "M2")
LINES = {"1": "专业知识与语义", "2": "搜索与抗收敛", "3": "上下文", "4": "决定与成立条件", "5": "需求与履约", "6": "性能、成本与可靠性"}
SCHEMA = "m1/4"
WORD = {"pass": "通过", "fail": "未通过", "lack": "证据不足"}
PARTS = ("commission", "expected", "material", "inventory", "declared", "grant")
NAMES = {"commission": "委托", "expected": "预期", "material": "专业资料", "inventory": "条目清单", "declared": "专业声明", "grant": "授权"}
SEAL = "封存.json"
# 专业适配和它问的两样。M1 的验证里不该出现别的请求。
WITHIN = ("requirements-", "usage/", "assist/", "space/")
# 判据在哪几个文件里。独立复验审的是不是这一版，只看它们。
JUDGE = ("tools/m1.py", "tools/board/m1.js", "tools/board/board.py", "tests/cases/intake", "tests/m1")
REVIEW = "M1 前置独立复验"
AGAIN = "上一次的回答没有通过核对，照下面的问题逐条改正："
# 写进事实里、其实是在定规矩的话。商品本身是什么样不算。
RULING = re.compile(r"(你们|创作者|我|委托人)[^，。；]*(决定|定)|不要|不许|不能|必须|只能|可以")
MARKS = {"must": "必须", "forbid": "不许", "prefer": "偏好", "reference": "参考", "open": "创作者", "differ": "不同"}
checker = runpy.run_path(str(CASES / "check.py"))
check, same, BLANK = checker["check"], checker["same"], checker["BLANK"]


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def worst(*states: str) -> str:
    return "fail" if "fail" in states else "lack" if "lack" in states else "pass"


# ---- 私有原件：该有哪些，实际有哪些，是不是封存时的那一版 ----


def basis() -> dict[str, str]:
    """仓库这一侧的依据。"""
    files = [path for name in LEANS for path in ([ROOT / name] if (ROOT / name).is_file() else sorted((ROOT / name).rglob("*"))) if path.is_file() and "__pycache__" not in path.parts]
    return {path.relative_to(ROOT).as_posix(): sha(path.read_bytes()) for path in files}


def attached(commission: dict, folder: Path) -> dict:
    """委托原件，图片的路径换成内容摘要。另写一遍，不用被测程序的那一份。"""
    kinds = {b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg", b"RIFF": "image/webp"}
    images = []
    for item in commission.get("images", ()):
        data = (folder / item["path"]).read_bytes()
        images.append({**{name: value for name, value in item.items() if name != "path"}, "ref": sha(data), "media_type": next(kind for head, kind in kinds.items() if data.startswith(head))})
    return {**commission, "images": images} if images else commission


def original(case: dict) -> dict:
    """一案的原件，核对时拿来当依据的那几样。"""
    return {"commission": attached(read(Path(case["commission"])), Path(case["commission"]).parent), "grant": read(Path(case["grant"])), "run": case["name"],
            "material": {"name": case.get("material_name", "样例手册"), "version": case.get("material_version", "1"), "text": Path(case["material"]).read_text(encoding="utf-8")}}


def rows(home: Path, run: str) -> list[tuple]:
    """一次真实运行登记过的列举请求：哪一次、实发摘要、原返摘要、送达是否证实、用量。没有收到原返的也列。只读，不对账，不续跑。"""
    if not (home / "harness.sqlite3").is_file():
        return []
    database = sqlite3.connect(f"file:{home / 'harness.sqlite3'}?mode=ro", uri=True)
    try:
        return database.execute("SELECT position, sent_ref, raw_ref, visibility, metered FROM requests WHERE run_id = ? AND position LIKE 'requirements-%' ORDER BY position", (run,)).fetchall()
    finally:
        database.close()


def parts(evidence: Path, case: dict) -> dict[str, Path]:
    """一案用到的文件：登记的六样，加上委托里的商品图。"""
    found = {NAMES[name]: evidence / case[name] for name in PARTS if case.get(name)}
    try:
        images = read(evidence / case["commission"]).get("images", ())
    except (OSError, ValueError):
        images = ()
    return found | {f"商品图 {n}": (evidence / case["commission"]).parent / item["path"] for n, item in enumerate(images, 1)}


def seal(evidence: Path) -> str:
    """把现在的私有原件逐件记下摘要，写成封存清单。返回清单自己的摘要，要写进验收定义才生效。"""
    index = read(evidence / "cases.json")["cases"]
    made = {"schema": "m1-seal/1", "cases": sha((evidence / "cases.json").read_bytes()), "files": {case["name"]: {name: sha(path.read_bytes()) for name, path in parts(evidence, case).items()} for case in index},
            "runs": {case["name"]: {row[0]: list(row[1:3]) for row in rows(evidence / case["real"]["home"], case["real"]["run"])} for case in index if case.get("real")}}
    (evidence / SEAL).write_text(json.dumps(made, ensure_ascii=False, indent=1), encoding="utf-8")
    return sha((evidence / SEAL).read_bytes())


def stock(evidence: Path | None, spec: dict, instead: dict | None = None) -> dict:
    """照验收定义逐案清点私有原件。返回齐的案例、缺的和错版的（lost）、每件的摘要，和各次真实运行实际发了多少。

    instead 只供检验这一步自己：把某个路径换成别的内容，None 是当它不存在。
    """
    instead, files, ready, lost, spent = instead or {}, {}, [], [], {}

    def take(path: Path) -> bytes | None:
        path = Path(os.path.normpath(path))
        if path in instead:
            return instead[path]
        try:
            return path.read_bytes()
        except OSError:
            return None

    def miss(case: str, part: str, why: str, pending: bool = False) -> None:
        lost.append({"case": case, "part": part, "why": why, "pending": pending})
    due = {name: duty for duty in spec["duties"] if duty["id"].startswith("P") for name in duty["cases"]}
    if not evidence:
        for name in due:
            miss(name, "整案", "没有给私有证据目录")
        return {"cases": [], "lost": lost, "files": files, "spent": spent}

    def loads(data: bytes | None, case: str, part: str, usual):
        """读得出来的内容。写坏了就是这件证据读不了，不是验收程序跑断。"""
        try:
            return json.loads(data) if data else usual
        except ValueError:
            miss(case, part, "读不出来，内容不完整")
            return usual
    index, sealed = take(evidence / "cases.json"), take(evidence / SEAL)
    files["私有/cases.json"], files[f"私有/{SEAL}"] = (data and sha(data) for data in (index, sealed))
    if files[f"私有/{SEAL}"] != spec["seal"]:
        miss("全部", "封存清单", "没有" if sealed is None else "不是验收定义认的那一份")
    held = loads(sealed, "全部", "封存清单", {"cases": None, "files": {}, "runs": {}})
    if index is None:
        miss("全部", "案例登记", "没有 cases.json")
    elif files["私有/cases.json"] != held["cases"]:
        miss("全部", "案例登记", "和封存时的不是同一版")
    if lost:
        return {"cases": [], "lost": lost, "files": files, "spent": spent}
    known = {case["name"]: case for case in loads(index, "全部", "案例登记", {"cases": ()})["cases"]}
    for name, duty in due.items():
        before = len(lost)
        if not (case := known.get(name)):
            miss(name, "整案", "没有登记")
            continue
        if case["path"] != duty["path"] or bool(case.get("real")) != (duty["by"] == "真实原返回放"):
            miss(name, "整案", "登记的路径或证据种类和职责不符")
        if absent := [NAMES[part] for part in PARTS if not case.get(part)]:
            miss(name, "、".join(absent), "没有登记")
        for part, path in parts(evidence, case).items():
            data, old = take(path), held["files"].get(name, {}).get(part)
            files[f"私有/{name}/{part}"] = data and sha(data)
            if data is None:
                miss(name, part, "原件不在")
            elif sha(data) != old:
                miss(name, part, "没有封存过" if old is None else "和封存时的不是同一版")
        if duty["plain"] and (told := prefilled(loads(take(evidence / case["commission"]), name, "委托", {}))):
            miss(name, "委托", f"说是没有预填，事实里却写着“{told[0]}”")
        if case.get("real"):
            home = evidence / case["real"]["home"]
            old = held["runs"].get(name, {})
            try:
                found = {row[0]: row for row in rows(home, case["real"]["run"])} if take(home / "harness.sqlite3") is not None else {}
            except sqlite3.Error:
                found = {}
                miss(name, "请求账本", "读不到实发、原返和实收记录")
            # 实收和计量也写在账本里，和实发、原返一样是依据，变了就要重算。
            files[f"私有/{name}/实收与计量"] = sha(json.dumps(list(found.values()), ensure_ascii=False).encode()) if found else None
            for place, row in found.items():
                if row[3] != "confirmed":
                    miss(name, f"实收 {place}", "账本没有证实执行端收到")
                if metered(row) is None:
                    miss(name, f"计量 {place}", "账本没有记用量，记未知，不沿用旧数")
            if not old and not found:
                miss(name, "真实原返", "还没有取过。提问里没有了预填的那句，旧原返配不上，不能借用", True)
            for place in dict.fromkeys((*old, *found)):
                row = found.get(place)
                if not row:
                    miss(name, f"真实原返 {place}", "账本里没有这一次")
                    continue
                for what, ref, one in (("实发", row[1], (old.get(place) or [None])[0]), ("原返", row[2], (old.get(place) or [None, None])[1])):
                    data = ref and take(home / "originals" / ref)
                    files[f"私有/{name}/{place} {what}"] = data and sha(data)
                    if data is None:
                        miss(name, f"{what} {place}", "原件不在")
                    elif sha(data) != ref or ref != one:
                        miss(name, f"{what} {place}", "没有封存过" if one is None else "内容和登记的不符")
            sent = [take(home / "originals" / row[1]) for row in found.values()]
            if found and None not in sent:
                texts = [data.decode(errors="replace") for data in sent]
                meters = [metered(row) for row in found.values()]
                spent[name] = {"times": len(texts), "characters": sum(map(len, texts)), "distinct": sum(map(len, dict.fromkeys(texts))), "each": [len(text) for text in texts],
                               "received": sum(row[3] == "confirmed" for row in found.values()), "tokens": None if None in meters else sum(meters), "prefilled": prefilled(loads(take(evidence / case["commission"]), name, "委托", {}))}
        if len(lost) == before:
            ready.append({**case, **{part: str(evidence / case[part]) for part in PARTS}, "kind": duty["by"], "plain": duty["plain"], **({"real": {**case["real"], "home": str(evidence / case["real"]["home"])}} if case.get("real") else {})})
    # 要和上一版对照的，上一版缺了也做不了。
    for case in [case for case in ready if case.get("before") and case["before"] not in {each["name"] for each in ready}]:
        ready.remove(case)
        miss(case["name"], "上一版", f"{case['before']} 缺原件，没有办法对照", any(item["pending"] for item in lost if item["case"] == case["before"]))
    return {"cases": ready, "lost": lost, "files": files, "spent": spent}


def metered(row: tuple) -> int | None:
    try:
        value = json.loads(row[4] or "{}").get("total_tokens")
        return value if type(value) is int and value >= 0 else None
    except (ValueError, TypeError, AttributeError):
        return None


def prefilled(commission: dict) -> list[str]:
    """写进事实里、其实是在定规矩的话。它会一起送给模型，读出来的开放或限制就不能算是从原话读的。"""
    return [item["text"] for item in commission.get("facts", ()) if item.get("value") is not None or RULING.search(item["text"])]


def stale(result: dict) -> list[str]:
    """这份结果当时靠的东西，现在哪几样不在了、变了或读不出来。空的才还算数。"""
    if result.get("schema") != SCHEMA:
        return ["判据已换，旧结果不再算数"]
    now = basis()
    if not result["public"]:
        evidence = Path(result["evidence"])
        try:
            now |= stock(evidence, read(CASES / "acceptance.json"))["files"] | {"独立复验": reviewed(evidence)["ref"]}
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
            return [f"私有证据现在读不出来：{type(error).__name__}"]
    return sorted(name for name in now.keys() | result["files"].keys() if now.get(name) != result["files"].get(name))


def reviewed(evidence: Path | None) -> dict:
    """工作台登记过的独立复验，审的是不是现在这一版判据。作者自验不能代替。审过之后判据改了，原来的结论留着，但不替现在的作证。"""
    source = evidence and evidence.parent / "board" / "evidence" / "sources.toml"
    try:
        found = [item for item in tomllib.loads(source.read_text(encoding="utf-8")).get("record", ()) if item.get("kind") == REVIEW] if source else []
        kept_ = [{"commit": item["commit"], "result": item["result"] if item["quote"] in Path(item["path"]).read_text(encoding="utf-8") else "none", "title": item["title"], "at": item["at"].timestamp()} for item in found]
    except (OSError, ValueError, KeyError, AttributeError) as error:
        return {"state": "lack", "why": f"独立复验的登记读不出来：{type(error).__name__}", "past": [], "ref": "读不出来"}

    def tree(*words: str) -> str:
        return subprocess.run(["git", *words, "--", *JUDGE], cwd=ROOT, capture_output=True, text=True).stdout
    past = [{**item, "same": bool(tree("ls-tree", item["commit"])) and not tree("diff", "--name-only", item["commit"])} for item in sorted(kept_, key=lambda item: item["at"])]
    mine = next((item for item in reversed(past) if item["same"] and item["result"] in ("pass", "fail")), None)
    word = lambda item: f"{item['commit'][:7]} {WORD.get(item['result'], '没有结论')}"
    if mine:
        state, why = mine["result"], f"独立复验审的就是这一版判据，{WORD[mine['result']]}：{mine['title']}"
    else:
        state, why = "lack", f"这一版判据还没有经过独立复验。上一次审的是 {word(past[-1])}，之后判据改过" if past else "还没有独立复验"
    return {"state": state, "why": why, "past": past, "ref": sha(json.dumps([state, why, past], ensure_ascii=False).encode())}


# ---- 逐案逐段核。在独立进程里跑，src 可以是改坏了的副本 ----


def finding(field: str, name: str, one, two, say: str, sure: bool = True) -> dict:
    return {"field": field, "object": name, "want": one, "got": two, "sure": sure, "say": say}


def probe(src: str, plan: list[dict]) -> list[dict]:
    """每案只做委托接收，存下、重读、再做一遍，然后交给专业适配，再让规划和履约真正读那几栏的函数读一次。每一段写下哪里不对。"""
    sys.path.insert(0, src)
    from contracts.codec import parse
    from contracts.execution import Receipt
    from harness import Harness
    from harness.controlled import ControlledExecutor
    from studio import Studio
    from studio.intake import attach
    from studio.table import KINDS

    from contracts.codec import dump
    from studio import adapt, declared, pcm, table
    from inspect import signature

    # 每批独立进程。在函数入口截取参数，返回原函数的结果，不用其返回值倒推入参。
    def watch(owner, name, label):
        call = getattr(owner, name)
        parameters = signature(call)

        def observed(*args, **kwargs):
            bound = parameters.bind(*args, **kwargs)
            bound.apply_defaults()
            values = {key: dump(bound.arguments[key]) for key in ("requirements", "count", "separate") if key in bound.arguments}
            if recording:
                out["reads"].setdefault(recording + label, []).append(values)
                if "无声明" in recording:
                    out["seen"].setdefault("drafted", {})[label] = values
                received(got, values, out["stages"]["交接"], recording + label)
            return call(*args, **kwargs)
        setattr(owner, name, observed)

    watch(declared, "work", "声明解读")
    watch(pcm, "work", "专业解读")
    watch(adapt.Adapter, "_materials", "起草组包")
    watch(table, "check", "使用表核对")

    class Reader(ControlledExecutor):
        """列举取预设的或存下的真实原返。局部求助只凭那一行写的字认是哪一条，分不清就只能取头一个。整张使用表不答，只看发了什么。"""
        saved, fates, asked, missing, home, drafted = None, [], [], [], None, None

        def _answer(self, request, text, fault, pictures):
            usual = super()._answer(request, text, None, pictures)
            self.asked.append(text)
            heard = {"received_digest": usual.received_digest, "received_images": usual.received_images}  # 替身也要照实报收到了哪段文字、哪几张图
            if "你没有参与起草" in text:
                return Receipt("completed", json.dumps([{"doubts": "[]"}]), **heard)
            if "\n要求清单：" in text:
                # 起草的一方由受控的替代：交回有专业声明那条路算出的同一张表，所以两条路该得到一样的生效条件。
                return Receipt("completed", json.dumps([{name: json.dumps(self.drafted.get(name, []), ensure_ascii=False) for name in KINDS}], ensure_ascii=False), **heard)
            if "程序照专业声明算完以后还定不了的" in text:
                found = []
                for line in (line for line in text.split("\n") if re.match(r"\w+（ask）", line)):
                    told_ = (re.search(r"要求“(.*?)”", line) or [line, line])[1]  # 只看写明是哪一条的那几个字。引的原话可能两条共用，凭它分不清。
                    hit = next((fate for word, fate in self.fates if word in told_), {"why": "这次没有对应的去向"})
                    found.append({"id": line.partition("（")[0], **hit})
                return Receipt("completed", json.dumps([{"answers": "[]", "limits": "[]", "requirements": json.dumps(found, ensure_ascii=False)}], ensure_ascii=False), **heard)
            if self.saved is None:
                return usual
            # 两次列举问的是同一份，按请求号查是哪一次，每次回放都给当时那一次的。
            with sqlite3.connect(self.home / "harness.sqlite3") as ledger:
                place, = ledger.execute("SELECT position FROM requests WHERE request_id = ?", (request.request_id,)).fetchone()
            if (kept := self.saved.get((sha(text.encode()), place)) or self.saved.get(place.partition("/")[0])) is None:
                self.missing.append(text[:40])
                return Receipt("failed", "", **heard, note="没有这一份提问的真实原返")
            return Receipt("completed", json.dumps(kept, ensure_ascii=False), **heard)

    plain = lambda value: json.loads(json.dumps(value, ensure_ascii=False))
    results, made = [], {}
    for case in plan:
        started, at = time.perf_counter(), "输入"
        out = {"name": case["name"], "path": case["path"], "kind": case["kind"], "stages": {name: [] for name in STAGES}, "crash": None, "traced": [0, 0], "seen": {}, "strange": []}
        out["reads"], recording = {}, ""
        results.append(out)
        with tempfile.TemporaryDirectory() as home:
            try:
                want, source, given_ = read(Path(case["expected"])), read(Path(case["commission"])), original(case)
                commission, paths = attach(source, Path(case["commission"]).parent)
                former = made.get(case.get("before"))
                given_["former"], given_["run"] = former and {name: former[name] for name in ("commission", "want", "ref")}, case["name"]
                grant, material = read(Path(case["grant"])), Path(case["material"]).read_text(encoding="utf-8")
                claims, listing = read(Path(case["declared"])), read(Path(case["inventory"]))
                Reader.saved = kept(case["real"]) if case.get("real") else {name: [items] for name, items in read(CASES / case["turns"]).items()} if case.get("turns") else case.get("said")
                Reader.fates, Reader.asked, Reader.missing = case.get("fates", []), [], []
                given = {"name": case.get("material_name", "样例手册"), "version": case.get("material_version", "1"), "text": material}

                def studio(name: str):
                    where = Reader.home = Path(home) / name
                    return Studio(Harness(where, grant["operator"], grant["project"], Reader(where / "controlled", replies=read(CASES / "replies.json"))))

                def go(one, intake=True, declared=claims):
                    return one.prepare(case["name"], commission, given, grant, "搭配专家", inventory=listing, before=former and former["got"], paths=paths, declared=declared, intake=intake)
                one, at = studio("one"), "M1"
                done = go(one)
                if Reader.missing:
                    out["stale"] = "存下的真实原返对不上现在的提问文字，旧证据不再算数"
                got = plain(done["files"].get("intake"))
                if not got:
                    out["crash"] = f"没有交出结果：{'；'.join(done.get('reasons', done.get('next', [])))[:300]}"
                    continue
                made[case["name"]] = {"got": got, "want": want, "commission": given_["commission"], "ref": got["commission_ref"]}
                record, bad = plain(one.harness.recorded(case["name"], "input")), out["stages"]["输入"]
                out["seen"]["input"] = {name: record[name] for name in ("commission", "grant", "material")}
                bad += taken(given_, out["seen"]["input"])
                # M1：只拿手写的预期和原件核。发出去的先于读出来的。
                bad, out["trail"] = out["stages"]["M1"], trail(one, case["name"])
                texts = [item["sent_text"] or "" for item in out["trail"]]
                out["asked"], out["replayed"] = len(texts), {"times": len(texts), "characters": sum(map(len, texts)), "distinct": sum(map(len, dict.fromkeys(texts)))}
                # 注入效果取自实发原文，与上下文诊断分开。
                out["seen"]["sent"] = [f"{n}：{line}" for n, text in enumerate(texts, 1) for line in text.splitlines() if line]
                out["seen"]["intake"] = got
                context(out["trail"], given_, bad)
                if {t["position"].partition("/")[0] for t in out["trail"]} != set(listings(want)):
                    bad.append(finding("context.calls", "独立列举", listings(want), [t["position"] for t in out["trail"]], "实发轮次与输入路径不符"))
                wrong = check(want, got, given_)
                bad += wrong
                if one.query(case["name"], None, "intake/intake").get("content") != got:
                    bad.append(finding("record", "存下的结果", None, None, "存下再读出来的不是同一份"))
                bad += [finding("contract", name, name, None, f"交出的结果少了 {name}") for name, *_ in read(CASES / "acceptance.json")["contract"] if name not in got]
                out["intake"] = got
                if case.get("until") == "M1":
                    continue
                again = plain(go(studio("two"))["files"].get("intake"))
                out["same"], out["digest"] = again == got, sha(json.dumps(got, ensure_ascii=False, sort_keys=True).encode())
                heard = {item["position"].partition("/")[0] for item in out["trail"] if item["sent_text"] and item["raw"] and item["visibility"] == "confirmed"}
                gone = [f"{name} {spot}" for name, spot in checker["untraced"](want, given_, wrong)] + [f"没有实发、实收和原返的 {place}" for place in listings(want) if place not in heard]
                out["traced"], out["untraced"] = [owed(want, given_) - len(gone), owed(want, given_)], gone
                out["points"], out["prefilled"] = [[item["kind"], item["text"]] for item in got["points"]], prefilled(commission)
                # 交接：专业适配收到的、发去解读的、写进生效委托的，都是这一份。
                at, before = "交接", len(Reader.asked)
                recording = "M2 有声明 · "
                files, bad = plain(go(one, intake=False)), out["stages"]["交接"]
                recording = ""
                if not files["files"]:
                    out["crash"] = f"没有写出矩阵：{'；'.join(files.get('reasons', []))[:300]}"
                    continue
                files = files["files"]
                handed(want, got, files, [line for text in Reader.asked[before:] for line in text.split("\n") if re.match(r"\w+（ask）", line)], out)
                landed(want, got, given_, files["commission"], case.get("fates", []), out["stages"])
                read_on(want, got, files, out, parse)
                if case.get("undeclared"):
                    before, Reader.drafted = len(Reader.asked), files["usage"]["table"]
                    three = studio("three")
                    recording = "M2 无声明 · "
                    two = plain(go(three, intake=False, declared=None))
                    recording = ""
                    undeclared(got, next((text for text in Reader.asked[before:] if "\n要求清单：" in text), None), out)
                    if not two["files"]:
                        out["crash"] = f"没有专业声明的那条路没有写出矩阵：{'；'.join(two.get('reasons', two.get('next', [])))[:300]}"
                        continue
                    out["seen"]["plain"] = two["files"]["commission"]
                    landed(want, got, given_, two["files"]["commission"], case.get("fates", []), out["stages"], "undeclared.")
                    out["strange"] += beyond(three, case["name"])
                for way, key in (("有声明", "effective"), ("无声明", "plain")):
                    if key not in out["seen"]:
                        continue
                    prefix = f"M2 {way} · "
                    kinds = ("声明解读", "专业解读") if key == "effective" else ("起草组包",)
                    if not any(prefix + kind in out["reads"] for kind in kinds) or prefix + "使用表核对" not in out["reads"]:
                        bad.append(finding("missing.read", way, list(kinds), list(out["reads"]), f"{way}没有取得直接入参"))
                    value = out["seen"][key]
                    out["reads"][prefix + "生效"] = {field: value.get(field) for field in ("goal", "distinct", "separate", "fixed", "open", "prepared")}
                for field, key in (("asked", "M2 局部提问"), ("undeclared", "M2 无声明 · 实发"), ("m4", "M4 规划"), ("m9", "M9 履约")):
                    if field in out["seen"]:
                        out["reads"][key] = out["seen"][field]
                if not case.get("injected"):
                    out["closed"] = closed(want, got, given_, out["seen"], case.get("fates", []))
                out["strange"] += beyond(one, case["name"])
            except Exception as error:  # 改坏了的源码可能在任何一处崩。崩了只说明有异常，不说明认出了哪一种错。
                out["crash"] = f"{at} 跑不下去：{type(error).__name__} {str(error)[:200]}"
            finally:
                out["crashed"], out["seconds"] = at if out["crash"] else None, round(time.perf_counter() - started, 3)
    return results


def kept(real: dict) -> dict[tuple[str, str], list]:
    """真实运行里（实发全文的摘要，哪一次）→ 收到的原返。"""
    found, home = {}, Path(real["home"])
    for place, sent, raw, *_ in rows(home, real["run"]):
        text, answer = ((home / "originals" / name).read_bytes() for name in (sent, raw))
        body = json.loads(answer)
        found[sha(text), place] = body["items"] if isinstance(body, dict) else body
    return found


def beyond(studio, run: str) -> list[str]:
    """这次运行里不属于委托接收和专业适配的请求。"""
    return [item["position"] for item in studio.harness.query(run)["positions"] if not item["position"].startswith(WITHIN) and not (item["position"] + "/").startswith(WITHIN)]


def trail(studio, run: str) -> list[dict]:
    """逐次请求实际发出的全文和收到的原返。同一处重问几次就列几次。"""
    found = [studio.query(run, each["request_id"])["request"] for item in studio.harness.query(run)["positions"] for each in item["requests"]]
    return [{name: item.get(name) for name in ("position", "sent_text", "raw", "visibility")} for item in found]


def listings(want: dict) -> list[str]:
    """应当有的真实提问：没有写成字段的，互不相见地列两遍。写成字段的一次也不问。"""
    return [] if want["structured"] else ["requirements-1", "requirements-2"]


def owed(want: dict, given: dict) -> int:
    """应当回得到依据的一共几处。只看预期和原件，没有跑的案例也数得出来。"""
    return len(checker["due"](want, given)) + len(listings(want))


def taken(given: dict, record: dict) -> list[dict]:
    """登记下来的委托、授权和资料，是不是给的那一份。每一栏都比。"""
    found = [finding(f"input.{part}.{name}", f"登记的{NAMES[part]} {name}", given[part].get(name), record[part].get(name), f"登记的{NAMES[part]} {name} 不是给的那一份")
             for part in ("commission", "grant") for name in dict.fromkeys((*given[part], *record[part])) if not (same(given[part][name], record[part].get(name)) if name in given[part] else record[part][name] in BLANK)]
    return found + [finding(f"input.material.{name}", f"登记的专业资料 {name}", str(given["material"].get(name))[:60], str(record["material"].get(name))[:60], f"登记的专业资料 {name} 不是给的那一份")
                    for name in dict.fromkeys((*given["material"], *record["material"])) if record["material"].get(name) != given["material"].get(name) and record["material"].get(name) not in BLANK + ((),)]


def retry_lines(raw: dict, source: str) -> list[str]:
    """按前一答和原委托独立核两种可复验原因。不得借重问增加新输入。"""
    quotes, counts = [], []
    for row in json.loads(raw["requirements"]):
        quote = row["quote"]
        if quote not in source:
            quotes.append(f"- “{quote}”不是委托里的原话，须逐字照抄")
        number = row.get("distinct")
        if number is not None and not any(str(number) in one.split() for one in checker["amounts"](quote)):
            counts.append(f"- “{quote}”里没有写要 {number} 个。distinct 只照抄原话里两个以上的数目，没有写就不写这一项")
    return quotes + counts


def context(sent: list[dict], given: dict, wrong: list[dict]) -> list[str]:
    """逐次核角色、原文、重数和轮次。原文可同时作为事实出现，不能互相抵账。"""
    commission, more = given["commission"], []
    fixed = (CASES / "asked.txt").read_text(encoding="utf-8").splitlines()
    own = [commission["text"], *(item["text"] for item in commission.get("facts", ()))]
    roles = [("委托", commission["text"])]
    if commission.get("open"):
        roles.append(("开放项", "、".join(commission["open"])))
    if commission.get("images"):
        roles.append(("委托另附图片", "、".join(item["source"] for item in commission["images"]) + "，这一步不看图"))
    for field, role in (("facts", "事实"), ("fixed", "必须保持")):
        roles.extend((role, text) for _, text in dict.fromkeys((row["id"], row["text"]) for row in commission.get(field, ())))
    pieces = lambda text, pattern: [part.strip() for part in re.split(pattern, text) if len(part.strip()) > 3 and not any(part.strip() in each for each in own) and not any(part.strip() in line for line in fixed)]
    strays = [("专业资料", line) for line in pieces(given["material"]["text"], r"\n|(?<=。)")] + [("授权", given["grant"]["id"])]
    if given.get("former"):
        former = given["former"]["commission"]
        strays += [("上一版的委托", part) for part in pieces("。".join([former["text"], *(item["text"] for item in former.get("facts", ()))]), r"[。；\n]")]
    last, positions = {}, set()
    for n, item in enumerate(sent, 1):
        place = item["position"]
        group, _, turn = place.partition("/")
        lines = [line for line in (item["sent_text"] or "").splitlines() if line.strip()]
        if not re.fullmatch(r"requirements-[12]/a[12]", place) or place in positions:
            wrong.append(finding("context.round", place, "两次独立列举，各至多重问一次", place, f"{place} 的轮次不对"))
        positions.add(place)
        extras = []
        for role, text in roles:
            # 插进来一行不能挤掉后面仍完整的各项，换角色则保留原位检查。
            while lines and lines[0] not in fixed and "：" not in lines[0]:
                extras.append(lines.pop(0))
            expected = f"{role}：{text}".splitlines()
            if lines[:len(expected)] != expected:
                wrong.append(finding("context.role", f"{place} {role}", expected, lines[:len(expected)], f"{place} 的{role}原文、归属或次序不对"))
            del lines[:len(expected)]
        if turn == "a2":
            prior = last.get(group)
            start = lines.index(AGAIN) if AGAIN in lines else len(lines)
            end = lines.index(fixed[-3]) if fixed[-3] in lines else len(lines)
            retry = lines[start:end]
            del lines[start:end]
            reasons = retry_lines(prior, commission["text"]) if prior else []
            if not reasons:
                wrong.append(finding("context.reason", place, "可复核的前答错误", retry, f"{place} 缺少可复核的重问原因或前答"))
            tail = ["只交回要改的栏，每栏写完整。不用改的栏整栏只写“照旧”两个字，程序沿用上一次的。", "上一次的回答：", json.dumps(prior, ensure_ascii=False)]
            if retry[-3:] != tail:
                wrong.append(finding("context.previous", place, tail, retry[-3:], f"{place} 缺前答、错用别轮回答或复用约定变了"))
            if start != len(fixed) - 3 or retry[:-3] != [AGAIN, *reasons]:
                wrong.append(finding("context.retry", place, reasons, retry[1:-3], f"{place} 的重问位置或原因与前答不符，核有无夹带"))
        if turn == "a1" and item["raw"]:
            raw = json.loads(item["raw"])
            values = raw["items"] if isinstance(raw, dict) else raw
            if len(values) == 1:
                last[group] = values[0]
        left = extras + lines
        for line in fixed:
            if line in left:
                left.remove(line)
            else:
                wrong.append(finding("context.fixed", place, line, None, f"{place} 的固定部分变了，少了“{line[:40]}”，要重新实测", False))
        if not left and len(lines) == len(fixed) and lines != fixed:
            wrong.append(finding("context.fixed", place, fixed, lines, f"{place} 的提问次序变了"))
        for line in left:
            name = next((name for name, part in strays if part in line), None)
            wrong.append(finding("context.stray", name or "说不清来历的一行", None, line, f"{place} 夹带了{name or '说不清来历的一行'}：“{line[:40]}”", bool(name)))
        more += [f"{n}：{line}" for line in left]
    return more


def named(want: dict, row: dict) -> str:
    """这一条在预期里叫什么。找不到就用它自己的原话。"""
    near = [item for item in want["requirements"] if row["quote"] in item["in"] or item["in"] in row["quote"]]
    good = [item for item in near if all(re.search(word, row["text"]) for word in item.get("on", ())) and not any(re.search(word, row["text"]) for word in item.get("not", ()))]
    return (good or [{"name": row["quote"]}])[0]["name"]


def received(got: dict, values: dict, wrong: list, label: str) -> None:
    """先核 M2 真正取到的清单、数量边界和分交，落地检查另算。"""
    for key, value in values.items():
        due = {k: got[k] for k in ("distinct", "goal")} if key == "count" else got[key]
        for field, before, after in moved(due, value, key):
            wrong.append(finding(f"received.{field}", label, before, after, f"{label}收到的 {field} 与 M1 交出的不同：{differs(before, after)}"))


def handed(want: dict, got: dict, files: dict, lines: list[str], out: dict) -> None:
    """有专业声明的那条路：适配依据的、发去解读的和写进生效委托的，是不是 M1 交出的那一份。"""
    wrong, mine = out["stages"]["交接"], {item["id"]: item for item in got["requirements"]}
    out["seen"] |= {"asked": lines, "effective": files["commission"]}
    if files["usage"].get("intake") != got:
        wrong.append(finding("usage.intake", "使用表", None, None, "使用表依据的不是这一份委托接收"))
    for line in lines:
        row = mine.get(line.partition("（")[0])
        if not row or row["text"] not in line or row["quote"] not in line:
            wrong.append(finding("asked", named(want, row) if row else line[:20], row and row["text"], line, f"发去解读时没有写明是哪一条：“{line[:60]}”"))


def read_on(want: dict, got: dict, files: dict, out: dict, parse) -> None:
    """规划（M4）和履约（M9）真正读这几栏的函数，单独读一次。只算，不派发。应当是什么照手写的预期，再改动那一栏看它跟不跟着变，不变就是没有读。"""
    from dataclasses import replace

    import cie
    from contracts.codec import dump
    from contracts.search import Commission, Goal, Matrix
    from studio import apart, carry, review
    from studio.intake import ample, freeze
    wrong, effective, matrix = out["stages"]["交接"], parse(Commission, files["commission"]), parse(Matrix, files["matrix"])
    spec, aim = freeze(effective, matrix), want["goal"] and (want["goal"]["count"], want["goal"]["rule"])
    # 规划收到的每一栏要和生效委托一致。固定条件和开放项的正文也在里面，不只看编号。
    held = json.loads(json.dumps(dump(spec), ensure_ascii=False))
    for name in ("project", "lead", "text", "facts", "fixed", "open", "required", "mode", "seed", "images", "wanted", "separate", "goal"):
        one = files["commission"].get(name, "PREPLAN" if name == "mode" else None)
        if moved(held.get(name), one) and not (one is None and held.get(name) in (None, [], {})):
            wrong.append(finding(f"m4.{name}", f"规划读到的 {name}", one, held.get(name), f"规划读到的 {name} 和生效委托不一样"))
    seen = out["seen"]["m4"] = {"goal": held.get("goal"), "separate": spec.separate, "opportunities": spec.opportunities, "estimate": spec.estimate}
    if (spec.goal and (spec.goal.count, spec.goal.rule)) != aim:
        wrong.append(finding("m4.goal", "要几套", aim, seen["goal"], f"规划读到的套数：应为 {aim}，实际 {seen['goal']}"))
    if spec.separate != want["separate"]:
        wrong.append(finding("m4.separate", "能不能分开交", want["separate"], spec.separate, f"规划读到的分交：应为 {want['separate']}，实际 {spec.separate}"))
    if aim and effective.opportunities is None:
        more = freeze(replace(effective, goal=Goal(20, "exact"), distinct=20), matrix)
        # 只够做十次时，能分开交的照排得下的先排，不能分开的一份也不派。写成恰好 20 套，是因为只说大约的要凑成整批才派，看不出读没读这一栏。
        seen["more"], seen["gate"] = more.opportunities, cie.plan(more, matrix, None, {**ample(matrix), "calls": 10}).status
        if more.opportunities == spec.opportunities:
            wrong.append(finding("m4.reads", "要几套", "跟着套数变", spec.opportunities, "套数改成 20，规划安排的次数没有跟着变"))
        if seen["gate"] != ("OK" if want["separate"] else "GAP"):
            wrong.append(finding("m4.gate", "能不能分开交", "OK" if want["separate"] else "GAP", seen["gate"], "排不够时，规划没有照能不能分开交来决定派不派"))
    due = None if not aim or aim[1] == "most" else aim[0]
    if not (plan := cie.plan(spec, matrix, None, ample(matrix)).plan):
        wrong.append(finding("missing.read", "M9", "履约直接读", None, "没有取得履约实读", False))
        out["seen"]["m9"] = "排不出计划，履约没有读到"
        return
    agreed = carry.agreed({"commission": files["commission"]})
    told = review.fulfilled(agreed, matrix, plan, review.follow(plan, matrix, (), (), ()), {"complete": False}, apart.Apart((), (), apart.Swaps({}, {}, frozenset())))
    short = next((item["short"] for item in told.get("lacking", ()) if item["kind"] == "distinct"), None)
    actual = dump(agreed)
    for name in ("goal", "distinct", "separate"):
        one = files["commission"].get(name)
        if moved(one, actual.get(name)):
            wrong.append(finding(f"m9.{name}", f"履约读到的 {name}", one, actual.get(name), f"履约实际收到的 {name} 与生效委托不符"))
    out["seen"]["m9"] = {"goal": actual.get("goal"), "distinct": agreed.distinct, "separate": agreed.separate, "kinds": agreed.kinds, "short": short, "fulfilled": told["fulfilled"], "unplaced": [item["what"] for item in told.get("lacking", ()) if item["kind"] == "requirement"]}
    if short != due:
        wrong.append(finding("m9.short", "还差几套", due, short, f"一份成果都没有时，履约应报还差 {due} 套，实际 {short}"))
    wrong += [finding("m9.unplaced", named(want, item), item["quote"], None, f"没有安排的“{item['quote']}”没有报成还缺") for item in files["commission"]["prepared"]["requirements"] if item.get("why") and f"委托要求“{item['quote']}”" not in out["seen"]["m9"]["unplaced"]]
    if want.get("shortfall") and short and not any(want["shortfall"][-6:] in json.dumps(item, ensure_ascii=False) for item in told["lacking"]):
        out["stages"]["M1"].append(finding("m9.shortfall", want["shortfall"], "有字段记着准许缺额", None, f"“{want['shortfall']}”没有字段，履约照原套数报欠 {short} 套，也没有提到这句约定"))


# 这是程序生成的整段限定语。按完整作用域认，不以正文或肯定句中的一段否定词代替。
OPENED = {"open": "", "prefer": r"(?:只是?|仅是?)?偏好[，,](?:并)?不是必须(?:做到|遵守)?[，,]可以不照(?:做)?：",
          "reference": r"(?:只|仅)(?:作|供)参考[，,](?:并)?不等于(?:一定)?要用："}


def opened_as(row: dict, entry: str) -> bool:
    return bool(re.fullmatch(OPENED[row["force"]] + re.escape(row["text"]), entry))


def landed(want: dict, got: dict, given: dict, effective: dict, fates: list, stages: dict, way: str = "") -> None:
    """生效委托里真正起作用的每一栏，是不是照 M1 交出的那一份落实。应当有哪几条由 M1 的字段推出，多一条、少一条、换了字都要看出来。

    交接段核没有判断余地的：原委托、数目、分交、每条要求的原文和字段。M2 段核落到哪里：每份都要守的写成固定条件，开放、偏好和参考写进开放项，专业关系怎样对应不在这里判。
    """
    source, structured, moved_, wrong = given["commission"], got["structured"], stages["交接"], stages["M2"]
    asks, began = {item["id"]: item for item in source.get("asks") or ()}, len(wrong)
    if any(not isinstance(item, dict) for item in effective["fixed"]):
        wrong.append(finding(f"{way}placed.fixed", "固定条件", "记录列表", effective["fixed"], "固定条件的类型不对"))
        return
    for name in dict.fromkeys((*source, *effective)):
        if name not in ("fixed", "open", "goal", "distinct", "separate", "prepared") and not (same(source[name], effective.get(name)) if name in source else effective[name] in BLANK):
            moved_.append(finding(f"{way}effective.{name}", f"委托的 {name}", source.get(name), effective[name], f"生效委托的 {name} 不是原委托的那一份"))
    parting = got["separate"]["apart"] if got["separate"] else source.get("separate")
    for name, one, object_ in (("goal", got["goal"], "要几套"), ("distinct", got["distinct"], "至少几个不同的"), ("separate", parting, "能不能分开交")):
        if moved(effective.get(name), one):
            moved_.append(finding(f"{way}effective.{name}", object_, one, effective.get(name), f"交到生效委托的{object_}：应为 {one}，实际 {effective.get(name)}"))
    kept_ = {row["id"]: row.get("force") in ("must", "forbid") and bool(structured or row.get("each")) and not row.get("distinct") for row in got["requirements"]}
    prepared, opened = effective["prepared"], list(source.get("open") or ())
    rows_ = {item["id"]: item for item in prepared["requirements"]}
    for name, one in (("commission_ref", got["commission_ref"]), ("separate", got["separate"] and got["separate"]["quote"])):
        if prepared.get(name) != one:
            moved_.append(finding(f"{way}prepared.{name}", name, one, prepared.get(name), f"生效委托写的来历 {name} 不对：应为 {one}，实际 {prepared.get(name)}"))
    if [item["id"] for item in prepared["requirements"]] != [row["id"] for row in got["requirements"]] or any(prepared.get(name) not in BLANK for name in prepared if name not in ("commission_ref", "separate", "requirements")):
        moved_.append(finding(f"{way}prepared", "要求清单", [row["id"] for row in got["requirements"]], [item["id"] for item in prepared["requirements"]], "生效委托里的要求不是 M1 交出的那几条"))
    for row in got["requirements"]:
        two, name, ask = rows_.get(row["id"], {}), named(want, row), asks.get(row["id"], {})
        if odd := [each for each in ("quote", "text", "force", "each", "distinct", "rule", "alone") if (two.get(each) or None) != (row.get(each) or None) or isinstance(two.get(each), bool) != isinstance(row.get(each), bool) and each == "each"]:
            moved_.append(finding(f"{way}prepared", name, [row.get(each) for each in odd], [two.get(each) for each in odd], f"要求 {row['id']} 没有照样交到，{'、'.join(odd)} 变了：{[two.get(each) for each in odd]}"))
        aim = f"req-{row['id']}" if kept_[row["id"]] else None
        if two.get("fixed") != aim:
            wrong.append(finding(f"{way}placed.mark", name, aim, two.get("fixed"), f"“{row['text']}”的去向记错了：应为 {aim or '不写进固定条件'}，实际 {two.get('fixed')}"))
        fate = next((fate for word, fate in fates if word in row["text"]), {}) if not structured and row.get("force") in ("differ", "must", "forbid", None) and not aim and not row.get("distinct") else {}
        minor = ask.get("minor", [] if row.get("force") == "differ" and not ask.get("between") else None) if structured else fate.get("minor")
        if two.get("minor") != minor:
            wrong.append(finding(f"{way}placed.minor", name, minor, two.get("minor"), f"“{row['text']}”的解读记错了：应为 {minor}，实际 {two.get('minor')}"))
        for each in ("required", "wanted", "between"):
            if not same(ask.get(each) or [], two.get(each) or []):
                wrong.append(finding(f"{way}placed.{each}", name, ask.get(each), two.get(each), f"“{row['text']}”多写了或少写了 {each}"))
        entry = next((item for item in effective["open"] if opened_as(row, item)), None) if row.get("force") in OPENED else None
        if row.get("force") in OPENED and entry is None:
            wrong.append(finding(f"{way}placed.open", name, row["text"], effective["open"], f"“{row['text']}”没有照原来的强度写进开放项"))
        opened += [entry] if entry and entry not in opened else []
        if two.get("open") != entry:
            wrong.append(finding(f"{way}placed.mark", name, entry, two.get("open"), f"“{row['text']}”记的开放项不对：{two.get('open')}"))
        settled = bool(aim or entry or minor is not None or row.get("distinct") and got["goal"])
        if bool(two.get("why")) == settled or fate.get("why") and two.get("why") != fate["why"]:
            wrong.append(finding(f"{way}placed.why", name, fate.get("why"), two.get("why"), f"“{row['text']}”{'有着落却写了没安排的原因' if settled else '没有着落，也没有照实写原因'}：{two.get('why')}"))
    # 固定条件：真正约束后面每一份的就是这几句，所以逐条比正文，不只比编号。
    names, due = {f"req-{row['id']}": named(want, row) for row in got["requirements"]}, [*source.get("fixed", ()), *({"id": f"req-{row['id']}", "text": row["text"]} for row in got["requirements"] if kept_[row["id"]])]
    left = list(effective["fixed"])
    for item in due:
        two = next((each for each in left if each["id"] == item["id"]), None)
        if not two:
            wrong.append(finding(f"{way}placed.loose", names.get(item["id"], item["id"]), item["text"], None, f"“{item['text']}”每份都要守，却没有写进固定条件"))
            continue
        left.remove(two)
        if not same(item, two):
            wrong.append(finding(f"{way}placed.text", names.get(item["id"], item["id"]), item["text"], two["text"], f"固定条件的正文变了：应为“{item['text']}”，实际“{two['text']}”"))
    wrong += [finding(f"{way}placed.fixed", names.get(item["id"], item["id"]), "不写成固定条件", item["text"], f"“{item['text']}”不是每份都要守的，却写成了固定条件") for item in left]
    wrong += [finding(f"{way}placed.open", item[:30], None, item, f"开放项里多了一句没有来由的“{item}”") for item in effective["open"] if item not in opened]
    # 真正起作用的先说：固定条件的正文，再是开放项，清单上记的编号和原因跟在后面。
    rank = lambda item: next((n for n, part in enumerate((("loose", "text", "fixed"), ("open",))) if item["field"].rpartition(".")[2] in part), 2)
    wrong[began:] = sorted(wrong[began:], key=rank)


def leaves(value, at: tuple = ()):
    """一份结果的每一格。"""
    if isinstance(value, dict) and value:
        for name, item in value.items():
            yield from leaves(item, (*at, name))
    elif isinstance(value, list) and value:
        for n, item in enumerate(value):
            yield from leaves(item, (*at, n))
    else:
        yield at, value


def closed(want: dict, got: dict, given: dict, seen: dict, fates: list) -> dict:
    """把正确的结果逐格换一次值，每次只换一格，核对要都看得出来。看不出来的就是没有人核的那一栏。"""
    def after(part: str, value) -> set:
        if part == "intake":
            found = check(want, value, given)
        elif part == "input":
            found = taken(given, value)
        else:
            stages = {name: [] for name in STAGES}
            landed(want, got, given, value, fates, stages)
            found = [item for stage in STAGES for item in stages[stage]]
        return {told(item) for item in found}
    tried, missed, aside = 0, [], []
    for part in ("input", "intake", "effective"):
        usual = after(part, seen[part])
        for at, value in leaves(seen[part]):
            if part == "effective" and at[-1] == "why" and value and not any(value == fate.get("why") for _, fate in fates):
                aside.append(f"{part}.{'.'.join(map(str, at))}")
                continue  # 没有着落的原因是给人看的一句话，只核有没有写。
            if part == "intake" and at[-1] == "each" and ((row := got["requirements"][at[1]]).get("force") in ("open", "reference", "prefer", None) or any(row["quote"] in item for item in want.get("may", ()))):
                aside.append(f"{part}.{'.'.join(map(str, at))}")
                continue  # 开放、参考和偏好说的是每份还是整批，不影响落到哪里；列不列都行的，预期没有定。这两种不核。
            bad = copy.deepcopy(seen[part])
            spot = bad
            for name in at[:-1]:
                spot = spot[name]
            spot[at[-1]] = not value if isinstance(value, bool) else value + 7 if isinstance(value, int) else "换掉了" if isinstance(value, str) else "有了" if value is None else ["有了"]
            tried += 1
            try:
                if after(part, bad) == usual:
                    missed.append(f"{part}.{'.'.join(map(str, at))}")
            except (KeyError, TypeError, AttributeError, ValueError):
                missed.append(f"{part}.{'.'.join(map(str, at))}（核对异常）")
    return {"tried": tried, "missed": missed, "aside": aside}


def undeclared(got: dict, text: str | None, out: dict) -> None:
    """没有专业声明的那条路：起草使用表的一方实际收到的要求清单里，每条写没写明、强度写没写。"""
    wrong = out["stages"]["交接"]
    if text is None:
        wrong.append(finding("undeclared", "要求清单", "发给起草的一方", None, "没有专业声明的那条路没有发出要求清单"))
        return
    listed = text.partition("\n要求清单：")[2].split("\n")
    lines = {row["id"]: next((line for line in listed if line.startswith(f"{row['id']}：")), "") for row in got["requirements"]}
    out["seen"]["undeclared"] = list(lines.values())
    wrong += [finding("undeclared.text", row["quote"], row["text"], lines[row["id"]], f"没有专业声明的那条路没有写清 {row['id']}") for row in got["requirements"] if row["text"] not in lines[row["id"]] or row["quote"] not in lines[row["id"]]]
    bare = []
    rules = {"about": "大约", "exact": "恰好", "least": "至少", "most": "最多"}
    for row in got["requirements"]:
        head = f"{row['id']}：{row['text']}（原话“{row['quote']}”）"
        suffix = lines[row["id"]].removeprefix(head)
        if not row.get("force"):
            continue
        goal = got.get("goal")
        if row["force"] == "differ" and goal and row.get("distinct") == goal["count"]:
            if suffix == f"。约定{rules[goal['rule']]} {goal['count']} 个明显不同的方案，成果判过之后由程序核，这一条不必再写去向":
                continue
        if suffix != f"。强度：{MARKS[row['force']]}":
            bare.append(row["id"])
    if bare:
        wrong.append(finding("undeclared.force", "要求清单", "每条写明强度", "一条也没有写" if len(bare) == sum(bool(row.get("force")) for row in got["requirements"]) else bare, f"没有专业声明的那条路，{len(bare)} 条要求没有把强度写给起草的一方"))


# ---- 改坏了看不看得出来 ----


def run_probe(src: Path, plan: list[dict]) -> list[dict]:
    done = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--probe", str(src)], input=json.dumps(plan), capture_output=True, text=True, timeout=300, cwd=tempfile.gettempdir())
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return [{"name": case["name"], "path": case["path"], "kind": case["kind"], "stages": {name: [] for name in STAGES}, "crash": f"跑不起来：{done.stderr.strip()[-300:]}", "crashed": "输入", "traced": [0, 0], "seen": {}, "strange": []} for case in plan]


def spoiled(error: dict, plan: list[dict]) -> list[dict] | None:
    """把真实源码的副本改坏一处，照样跑指定的那几案。要改的那一句找不到就没有跑。"""
    # 改版的案例要对照上一版，连上一版一起跑，才和正常版本比得上。
    cases, names = {case["name"]: case for case in plan}, list(error["cases"])
    while before := cases[names[0]].get("before"):
        names.insert(0, before)
    mine = [{**cases[name], "injected": True} for name in dict.fromkeys(names)]
    with tempfile.TemporaryDirectory() as folder:
        shutil.copytree(ROOT / "src", Path(folder) / "src", ignore=shutil.ignore_patterns("__pycache__"))
        path = Path(folder) / error["file"]
        text = path.read_text(encoding="utf-8")
        if text.count(error["old"]) != 1:
            return None
        path.write_text(text.replace(error["old"], error["new"]), encoding="utf-8")
        return run_probe(Path(folder) / "src", mine)


def named_rows(value) -> dict | None:
    """成列的条目按自己的编号对，不按第几个对。没有编号的返回空。"""
    for key in ("id", "field"):
        if value and all(isinstance(item, dict) and key in item for item in value) and len({item[key] for item in value}) == len(value):
            return {item[key]: item for item in value}
    return None


def moved(one, two, at: str = "") -> list[list]:
    """两份结果逐处比，哪里变了：[路径，原来，现在]。整条多出来或不见了的，原来或现在为空。"""
    if isinstance(one, dict) and isinstance(two, dict):
        return [item for key in dict.fromkeys((*one, *two)) for item in moved(one.get(key), two.get(key), f"{at}.{key}" if at else key)]
    if isinstance(one, list) and isinstance(two, list):
        a, b = named_rows(one), named_rows(two)
        if (a is not None or not one) and (b is not None or not two) and (one or two):
            return moved(a or {}, b or {}, at)
        rest, delta = two.copy(), []
        for item in one:
            index = next((n for n, other in enumerate(rest) if same(item, other) and same(other, item)), None)
            if index is None:
                delta.append([at, item, None])
            else:
                rest.pop(index)
        return delta + [[at, None, item] for item in rest] or ([] if exact([one]) == exact([two]) else [[at, "次序", "次序变了"]])
    return [] if type(one) is type(two) and one == two else [[at, one, two]]


def differs(one, two) -> str:
    """两个值差在哪里，写成人能看的一句。成列的只写多了哪几条、少了哪几条。"""
    if None in (one, two):
        whole = two if one is None else one
        return f"{'多了' if one is None else '少了'}“{str((whole.get('text') or whole.get('what') or whole) if isinstance(whole, dict) else whole)[:80]}”"
    name = lambda item: str(item.get("text") or item.get("what") or item)[:60] if isinstance(item, dict) else str(item)[:60]
    if isinstance(one, list) and isinstance(two, list):
        return "，".join([*(f"少了“{name(item)}”" for item in one if item not in two), *(f"多了“{name(item)}”" for item in two if item not in one)]) or "次序变了"
    return f"{str(one)[:60]} → {str(two)[:60]}"


def told(item: dict) -> tuple:
    return item["field"], item["object"], json.dumps([item["want"], item["got"]], ensure_ascii=False, sort_keys=True)


# 各样结果在哪一段产生，照先后排。一处改坏只能从它那一样开始变，往后跟着变的是后果，往前变了就是另有别的错。
ROOTS = ("input", "sent", "intake", "asked", "effective", "m4", "m9", "drafted", "undeclared", "plain")


def altered(one: dict, two: dict) -> dict[str, list]:
    """两次结果逐样比，每一样里变了哪几处。"""
    return {root: found for root in ROOTS if (found := moved(one.get(root), two.get(root), root))}


def exact(changes: list) -> list[str]:
    return sorted(json.dumps(item, ensure_ascii=False, sort_keys=True) for item in changes)


def seen_through(error: dict, base: dict[str, dict], results: list[dict] | None) -> dict:
    """这一处改坏认没认出来。verdict 只有 hit 才算检出，要同时成立：没有别的异常；变的恰好是 effect 写明的那几处，一处不多、一处不少、值也一样；
    正常版本没有报、这次新报的里面，有一条在指定的栏和对象上，说的就是改坏以后的那个值。located 是头一个报出来的就是它，段也对。
    """
    def said(verdict: str, why: str, **more) -> dict:
        return {"verdict": verdict, "located": False, "found": None, "said": why, "moved": None, **more}
    if results is None:
        return said("没有跑", "要改的那一句在现在的源码里找不到")
    mine = base.get(error["cases"][-1])
    if not mine or not mine.get("intake") or mine["crash"]:
        return said("没有跑", "正常版本在这一案上没有跑成，比不出来")
    result, effect, target = results[-1], error["effect"], error["target"]
    if crash := next((item for item in results if item["crash"]), None):
        return said("其他异常", f"{crash['name']}：{crash['crash']}", found=crash.get("crashed"))
    changed = altered(mine["seen"], result["seen"])
    if result["name"] != mine["name"] or result.get("stale"):
        return said("没有跑", "没有同一案、同版的实测")
    if not changed:
        return said("没有改坏", "交出的东西和正常版本一模一样")
    root, first = effect[0][0].partition(".")[0], next(iter(changed))
    observed = [change for part, changes in changed.items() if any(path.partition(".")[0] == part for path, *_ in effect) for change in changes]
    if first != root or exact(observed) != exact(effect):
        odd = next((item for item in changed[first] if json.dumps(item, ensure_ascii=False, sort_keys=True) not in exact(effect)), None)
        return said("不是指定的错误", f"变的是 {odd[0]}：{differs(*odd[1:])}，不是要的那一处" if odd else "要的那几处没有都变")
    shown = "；".join(f"{at}：{differs(one, two)}" for at, one, two in effect[:3])
    old = {(stage, told(item)) for stage in STAGES for item in mine["stages"][stage]}
    fresh = [(stage, item) for stage in STAGES for item in result["stages"][stage] if (stage, told(item)) not in old and item["sure"]]
    if not fresh:
        return said("没有认出", "改坏了，没有一处看得出来", moved=shown)
    because = lambda item: told(item) == told(target)
    aim, lead = next((each for each in fresh if each[0] == error["at"] and because(each[1])), None), fresh[0]
    if "consequence" in error and not any(stage == error["at"] and told(item) == told(error["consequence"]) for stage, item in fresh):
        return said("没有认出", "没有查出传到生效委托的错误", moved=shown)
    if not aim:
        return said("说的不是它", f"{result['name']}：{lead[1]['say']}", found=lead[0], moved=shown)
    return said("hit", f"{result['name']}：{aim[1]['say']}", found=aim[0], moved=shown, diagnosis=aim[1], located=lead == aim and aim[0] == error["at"], field=aim[1]["field"], object=aim[1]["object"], lead=[lead[0], lead[1]["field"], lead[1]["object"]])


def posed(errors: list[dict], base: dict, results: list) -> tuple[list[str], int]:
    """拿同一案别的反例的结果来冒充这一个，看会不会算成检出。返回（冒充成了的，试了几对）。"""
    pairs = [(one, two, result) for one in errors for two, result in zip(errors, results) if one["id"] != two["id"] and one["cases"] == two["cases"] and result]
    return [f"{two['id']} 冒充 {one['id']}" for one, two, result in pairs if seen_through(one, base, result)["verdict"] == "hit"], len(pairs)


def units() -> dict[str, list[str]]:
    sys.path.insert(0, str(ROOT / "tools"))
    from check import BOOT
    done = subprocess.run([sys.executable, "-B", "-c", BOOT, json.dumps([str(ROOT / "src")]), str(ROOT / "tests" / "studio"), "test_intake.py"], capture_output=True, text=True, timeout=300, cwd=tempfile.gettempdir())
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {}


def entry() -> dict:
    """照用户的用法从命令行跑一遍：写出、重读、再跑不重问，再看只给委托不给资料时收不收。wrong 是不对的，seen 是照实看到的缺陷。"""
    wrong, seen = [], []
    with tempfile.TemporaryDirectory() as folder:
        def call(*words: str):
            done = subprocess.run([sys.executable, "-B", "-m", "studio", "--home", f"{folder}/home", "--replies", str(CASES / "replies.json"), *words], capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT / "src")}, timeout=120)
            return done.returncode, json.loads(done.stdout) if done.stdout.strip() else {}
        words = ["prepare", "--run", "m1", "--commission", str(CASES / "raw.json"), "--material", str(HAND / "material.md"), "--inventory", str(HAND / "inventory.json"), "--declared", str(HAND / "declarations.json"),
                 "--grant", str(HAND / "grant.json"), "--expert", "搭配专家", "--out", f"{folder}/out", "--intake"]
        known, given = [("things", "木桌")], original({"name": "m1", "commission": CASES / "raw.json", "grant": HAND / "grant.json", "material": HAND / "material.md", "material_name": "material", "material_version": "未写明"})
        code, _ = call(*words)
        if code or (found := [item["say"] for item in check(read(CASES / "raw.expected.json"), read(Path(folder) / "out" / "intake.json"), given) if (item["field"], item["object"]) not in known]):
            return {"wrong": [f"命令行跑不出对的结果（退出码 {code}）", *(found if not code else [])], "seen": seen}
        written = (Path(folder) / "out" / "intake.json").read_bytes()
        if call("query", "--run", "m1", "--record", "intake/intake")[1].get("content") != json.loads(written):
            wrong.append("从运行记录重读出来的不是同一份")
        call(*words)
        if (Path(folder) / "out" / "intake.json").read_bytes() != written or len(call("query", "--run", "m1")[1]["positions"]) != 2:
            wrong.append("再执行一次，结果变了或又问了一遍")
        at = words.index("--material")
        if call(*[word.replace("m1", "m2") if word == "m1" else word for n, word in enumerate(words) if n not in (at, at + 1)])[0]:
            seen.append(finding("material", "专业资料", "先接委托，后绑资料", None, "只给委托、不给专业资料，命令不收"))
    return {"wrong": wrong, "seen": seen}


# ---- 汇总 ----


def public_plan(spec: dict) -> list[dict]:
    hand = {"material": str(HAND / "material.md"), "inventory": str(HAND / "inventory.json"), "declared": str(HAND / "declarations.json"), "grant": str(HAND / "grant.json")}
    duty = {name: item for item in spec["duties"] for name in item["cases"]}
    return [{**hand, **case, "kind": duty[case["name"]]["by"], "plain": duty[case["name"]]["plain"], "commission": str(CASES / f"{case.get('of', case['name'])}.json"), "expected": str(CASES / f"{case['name']}.expected.json")} for case in spec["cases"]]


def rate(top: int, all_: int, unit: str, short: str = "fail") -> dict:
    return {"top": top, "all": all_, "unit": unit, "state": "lack" if not all_ else "pass" if top == all_ else short}


def spots_of(item: dict) -> list[dict]:
    """一条登记的缺陷在哪几案、哪个对象上看得到。别处的对象不同就另写。"""
    return [item["finding"], *({"object": item["finding"]["object"], "got": item["finding"].get("got"), **(each if isinstance(each, dict) else {"case": each})} for each in item.get("also", ()))]


def judge(spec: dict, facts: dict) -> dict:
    """只凭事实下结论，不碰文件。该有的照验收定义数，缺的一律证据不足，不能写成通过，也不能算成程序出错。"""
    public, lost, tests = facts["public"], facts["lost"], facts["tests"]
    due = [name for duty in spec["duties"] if not (public and duty["id"].startswith("P")) for name in duty["cases"]]
    results = {item["name"]: item for item in facts["cases"]}
    live = [item for item in results.values() if not item.get("stale")]
    outdated = [item["name"] for item in results.values() if item.get("stale")]
    ran, broken = [item for item in live if item.get("intake") and not item["crash"]], [item for item in live if item["crash"]]
    gone = [name for name in due if name not in results or name in outdated]
    absent = "lack" if gone or lost else "pass"
    # 已登记的缺陷照认，别的不符都算没有交代。
    # 登记的是哪一种不符，连实际交出的值一起认。同一栏换了别的错，不能借已登记的过关。
    keys = lambda name, each: (name, each["field"], each["object"], json.dumps(each.get("got"), ensure_ascii=False))
    booked = {keys(each["case"], {"field": item["finding"]["field"], **each}): item["id"] for item in spec["known"] if item.get("finding") for each in spots_of(item)}
    found = [(item["name"], stage, each) for item in ran for stage in STAGES for each in item["stages"][stage]] + [("entry", "M1", each) for each in facts["entry"]["seen"]]
    loose = [(name, stage, each) for name, stage, each in found if each["sure"] and keys(name, each) not in booked]
    vague = [(name, stage, each) for name, stage, each in found if not each["sure"]]
    clean = {item["name"] for item in ran} - {name for name, *_ in (*loose, *vague)}
    hits = {item["id"]: item["verdict"] == "hit" and set(item["cases"]) <= clean for item in facts["errors"]}
    spots = {item["id"]: hits[item["id"]] and item["located"] for item in facts["errors"]}
    # 反例没有跑，它要的案例没有跑成，或者正常版本在那一案上还有说不准的，是缺证，不是没有认出。
    seen, there = {item["id"]: item["verdict"] for item in facts["errors"]}, {item["name"] for item in ran} - {name for name, *_ in vague}
    unrun = [item["id"] for item in spec["errors"] if seen.get(item["id"], "没有跑") == "没有跑" or not set(item["cases"]) <= there]
    traps = [(item["id"], item["expect"], item["verdict"]) for item in facts["traps"]]
    blind = [f"{item['name']} 的 {name}" for item in ran for name in item["closed"]["missed"]]
    words, rare = [item for item in facts["wordings"] if not item["rare"]], [item for item in facts["wordings"] if item["rare"]]

    def proven(item: dict) -> str:
        ways = [tests.get(name, ["none"])[0] for name in item["tests"]]
        if not (ways or item["errors"]) or "none" in ways or any(name in unrun for name in item["errors"]):
            return "lack"
        return "pass" if all(way == "pass" for way in ways) and all(hits.get(name) for name in item["errors"]) else "fail"
    covered = {item["id"]: proven(item) for item in spec["requirements"]}
    caught, wrongs = sum(hits.values()), [item for item in words if item["bad"]]
    said, spotted = sum(item["right"] for item in wrongs), sum(item["located"] for item in wrongs)
    idle = len(unrun) + sum(not item["ran"] for item in wrongs)
    short = lambda count: "lack" if idle and count + idle >= aims else "fail"
    controls = [item for item in facts["wordings"] if not item["bad"]]
    alarms = sorted({name for name, *_ in loose}) + [item["text"] for item in controls if item["ran"] and not item["right"]]
    aims = len(spec["errors"]) + len(wrongs)
    owed_, back = facts["owed"], {item["name"]: item["traced"][0] for item in ran}
    # 两边各自数：应有的照原件数，实有的由这次运行数。对不上就是数法错了，不能拿来当分母。
    uneven = [name for name in due if name in back and owed_.get(name) != next(item["traced"][1] for item in ran if item["name"] == name)]
    total = None if any(owed_.get(name) is None for name in due) else sum(owed_[name] for name in due)
    metrics = {
        "1 必要输入、输出和来源可追溯": rate(sum(back.values()), total, "处依据，应有的照预期和原件数" + (f"，{len(gone)} 案缺原件，它们的 {sum(owed_.get(name) or 0 for name in gone)} 处算没有回去" if gone and total is not None else "，必要集合未知" if total is None else ""), "fail" if uneven or any(item["traced"][0] < item["traced"][1] for item in ran) else "lack"),
        "2 必要要求有效验证覆盖": rate(sum(state == "pass" for state in covered.values()), len(covered), "条要求", worst(*(state for state in covered.values() if state != "pass"))),
        "3 有效案例独立执行完成": rate(len(ran), len(due), "案", "fail" if broken else "lack"),
        "4 已知关键错误检出": rate(caught + said, aims, f"个反例：改坏源码的 {caught}/{len(spec['errors'])}，改写说明的 {said}/{len(wrongs)}", short(caught + said)),
        "5 正确对照误报": {"top": len(alarms), "all": len(ran) + sum(item["ran"] for item in controls), "unit": f"个正确对照被误报：正常案例 {len(ran)} 个，意思没变的说法 {sum(item['ran'] for item in controls)} 种，少见的也算", "state": "fail" if alarms else "lack" if gone or not all(item["ran"] for item in controls) else "pass"},
        "6 缺证据却报通过": {"top": facts["fooled"][0], "all": facts["fooled"][1], "unit": "次，分母是逐件拿掉或换掉证据的次数", "state": "lack" if not facts["fooled"][1] else "fail" if facts["fooled"][0] else "pass"},
        "7 同版回放一致": rate(sum(bool(item.get("same")) for item in ran), len(due), "案", "fail" if any(not item.get("same") for item in ran) else "lack"),
        "8 关键反例首次偏差定位": rate(sum(spots.values()) + spotted, aims, f"个反例，头一个报出来的段、栏和对象都对：改坏源码的 {sum(spots.values())}/{len(spec['errors'])}，改写说明从入口跑到的 {spotted}/{len(wrongs)}", short(sum(spots.values()) + spotted)),
        "9 独立验证时执行了下游业务": {"top": sum(len(item["strange"]) for item in live), "all": sum(item.get("asked") or 0 for item in live), "unit": "次，分母是委托接收的提问次数", "state": "fail" if any(item["strange"] for item in live) else "pass" if live else "lack"}}
    if absent == "lack":
        for key in metrics:
            if key[0] in "137":
                metrics[key]["state"] = worst(metrics[key]["state"], "lack")

    def of(*names: str) -> str:
        return worst(*(metrics[next(key for key in metrics if key.startswith(name))]["state"] for name in names))
    say = [f"{item['case']} 的{item['part']}：{item['why']}" for item in lost]
    gaps = "" if not (lost or outdated) else "。缺：" + "；".join([*say, *(f"{name} 的真实原返对不上现在的提问" for name in outdated)])
    private, papers = "lack" if public else absent, "lack" if any(not item["pending"] for item in lost) else "pass"
    odd = [f"{name}：{each['say']}" for name, _, each in vague]
    traps_ok, (fakes, pairs) = traps and all(one == two for _, one, two in traps), facts["posed"]
    split = lambda part: [item for item in blind if item.split(" 的 ")[1].startswith(part)]
    tried, idle_words = sum(item["closed"]["tried"] for item in ran), [item for item in facts["wordings"] if not item["ran"]]
    kept_whole = ("limits", "material", "commission_ref", "parent", "facts", "commission.")
    needs = {
        "P1 独立运行": (worst("fail" if facts["entry"]["wrong"] else "pass", of("3", "7", "9")), "；".join(facts["entry"]["wrong"]) or f"从命令行跑出、重读、再跑不重问，应跑 {len(due)} 案，跑成 {len(ran)} 案" + (f"，跑断的：{'；'.join(item['crash'] for item in broken)}" if broken else "")),
        "P2 原始输入、事实、权限和版本": (worst(private, "fail" if any(stage == "输入" or each["field"].startswith(kept_whole) for _, stage, each in loose) or split("input") else "pass"), ("只有公开的编造案例" if public else f"私有原件逐件对过封存时的摘要{gaps or '，齐'}") + "。登记的委托、授权和资料，返回的每一项上限，都逐栏对过原件"),
        "P3 独立的验收依据": ("fail" if facts["dependent"] else papers, "；".join(facts["dependent"]) or "预期照原文手写，核对脚本不引用被测程序，预填的话没有当成商品事实"),
        "P4 字段契约和语义可追溯": (worst(of("1"), "lack" if odd or idle_words else "pass", "fail" if split("intake") or any(item["ran"] and not item["right"] for item in facts["wordings"]) else "pass"), f"intake/1，见 src/studio/accept.py。正确的结果逐格换值 {tried} 次，没有人核的 {len(blind)} 格，另有 {sum(len(item["closed"].get("aside", ())) for item in ran)} 格预期没有定、不核（开放和偏好项说的是每份还是整批，和没有着落的原因怎样措辞）{'：' + '、'.join(blind[:5]) if blind else ''}。改写同一条要求的 {len(words)} 种常见说法、{len(rare)} 种少见说法，从入口跑过 {len(facts['wordings']) - len(idle_words)} 种，判错 {sum(item['ran'] and not item['right'] for item in facts['wordings'])} 种。少见的允许报说不准，有 {sum(item['ran'] and not item['sure'] and item['said'] != '没有不符' for item in rare)} 种是这样" + (f"。程序说不准的：{'；'.join(odd[:3])}" if odd else "")),
        "P5 处理、上下文、原返和采纳可见": (worst(private, "pass" if any(item.get("asked") for item in ran) else "lack", "fail" if any(each["field"].startswith("context") for _, _, each in loose) else "pass"), "每次提问恰好是固定提问加原话和事实，实发、实收、原返和采纳都查得到" + ("，只有公开案例" if public else gaps)),
        "P6 正常、边界、异常、反例和回归": (worst(of("2", "4", "8"), "fail" if alarms or fakes else "pass" if pairs else "lack", "pass" if traps_ok else "fail" if traps else "lack", "lack" if not tests else "fail" if any(state[0] in ("fail", "error") for state in tests.values()) else "pass"), f"{len(tests)} 条用例，{len(spec['errors'])} 个改坏源码的反例，{len(traps)} 个不该算检出的陷阱{'都没有算' if traps_ok else '有算错的'}。拿同一案别的反例冒充 {pairs} 次，冒充成 {len(fakes)} 次{'：' + '、'.join(fakes[:5]) if fakes else ''}"),
        "P7 CI 和 M1 到 M2 的交接": (worst("pass" if facts["wired"] else "fail", "fail" if any(stage in ("交接", "M2") for _, stage, _ in loose) or split("effective") else "pass", "pass" if ran else "lack"), ("统一检查会跑公开组" if facts["wired"] else "统一检查还没有接上") + "。仅核跑成案例的直接消费，未跑的见缺证。无声明起草由受控替代，漏传强度单列在 C"),
        "P8 工作台": facts["board"]}
    review = facts["review"]
    automatic = {name: state for name, (state, _) in needs.items()}
    if review["state"] == "fail":
        for name, (state, reason) in needs.items():
            if state == "pass":
                needs[name] = "lack", f"同版独审未通过，自动读数不作签收。{reason}"
    scope = {name: state for name, state in automatic.items() if not (public and name[:2] in ("P2", "P5", "P8"))}
    shown = []
    for item in spec["known"]:
        aim = item.get("finding")
        where = sorted({name for name, _, each in found if booked.get(keys(name, each)) == item["id"]}) if aim else []
        could = not aim or aim["case"] == "entry" or aim["case"] in {each["name"] for each in ran}
        shown.append({"id": item["id"], "where": item["where"], "text": item["text"], "next": item["next"], "open": bool(where) or not aim or not could, "cases": where,
                      "status": f"本次复现：{'、'.join('命令行' if name == 'entry' else name for name in where)}" if where else f"原有登记，本次没有复验：{item['why']}" if not aim else "这次没有再出现" if could else "本次没有跑到"})
    lines = {f"{number} {name}": {"top": sum(covered[item["id"]] == "pass" for item in mine), "all": len(mine), "requirements": [item["id"] for item in mine], "limit": spec["limits"][number]} for number, name in LINES.items() if (mine := [item for item in spec["requirements"] if number in item["lines"]])}

    def side(where: str, *stages: str) -> dict:
        why = [f"{item['id']} {item['text']}（{item['status']}）" for item in shown if item["where"] == where and item["open"]] + [f"没有登记过的不符，{name}：{each['say']}" for name, stage, each in loose if stage in stages]
        return {"state": "fail" if why else "lack" if public or absent == "lack" else "pass", "why": why + ([f"待证，{line}" for line in say] if where == "M1" else [])}
    own = worst(*scope.values(), *(item["state"] for item in metrics.values()), absent)
    return {
        "automatic": automatic, "owed": {name: owed_.get(name) for name in due}, "metrics": metrics, "needs": {name: {"state": state, "why": why} for name, (state, why) in needs.items()}, "covered": covered, "known": shown, "lines": lines, "stale": outdated, "due": due,
        "review": review, "own": own, "A": own if public else worst(own, review["state"]), "B": side("M1", "输入", "M1"), "C": side("交接", "交接"), "beyond": [f"{name}：{each['say']}" for name, stage, each in loose if stage == "M2"]}


def fooled(spec: dict, facts: dict, evidence: Path | None) -> list[int]:
    """假定其余都齐，把必要的证据逐件拿掉或换掉，真的再清点一遍，看还会不会判通过，或者误判成程序出错。返回（被骗的次数，试了几次）。"""
    waiting = {item["case"] for item in facts["lost"] if item["pending"]}
    whole = {**spec, "duties": [{**duty, "cases": [name for name in duty["cases"] if name not in waiting]} for duty in spec["duties"]]}
    sound = {**facts, "lost": [item for item in facts["lost"] if item["case"] not in waiting], "fooled": [0, 1], "board": ("pass", ""), "review": {"state": "pass"}}
    if judge(whole, sound)["A"] != "pass":
        return [0, 0]  # 本来就不通过，拿掉什么都看不出差别，这一项说明不了问题。
    cases = facts["cases"]
    trials = [{**sound, "cases": cases[:n] + cases[n + 1:]} for n in range(len(cases))] + [{**sound, "tests": {}}, {**sound, "errors": facts["errors"][1:]}, {**sound, "errors": []}, {**sound, "traps": []}, {**sound, "cases": []},
        {**sound, "errors": [{**facts["errors"][0], "verdict": "没有跑"}, *facts["errors"][1:]]}, {**sound, "posed": [[], 0]}, {**sound, "wordings": [{**facts["wordings"][0], "ran": False}, *facts["wordings"][1:]]}]
    if not facts["public"]:
        trials += [{**sound, "board": ("lack", "没有")}, {**sound, "review": {"state": "lack"}}, *({**sound, "cases": [{**item, "stale": "旧"} if n == at else item for n, item in enumerate(cases)]} for at, each in enumerate(cases) if each["kind"] == "真实原返回放")]
        index, names = read(evidence / "cases.json"), [name for duty in whole["duties"] if duty["id"].startswith("P") for name in duty["cases"]]
        at = lambda path: Path(os.path.normpath(path))
        swaps = [{at(evidence / SEAL): None}, {at(evidence / "cases.json"): None}, {at(evidence / "cases.json"): json.dumps({**index, "cases": []}).encode()}]
        for case in (case for case in index["cases"] if case["name"] in names):
            swaps.append({at(evidence / "cases.json"): json.dumps({**index, "cases": [each for each in index["cases"] if each != case]}).encode()})
            spots = [at(path) for path in parts(evidence, case).values()]
            if case.get("real"):
                home = evidence / case["real"]["home"]
                spots += [at(home / "harness.sqlite3"), *(at(home / "originals" / ref) for row in rows(home, case["real"]["run"]) for ref in row[1:3])]
            swaps += [{path: value} for path in dict.fromkeys(spots) for value in ((None,) if path.suffix == ".sqlite3" else (None, path.read_bytes() + b"\n", path.read_bytes()[:-9]))]
        for swap in swaps:
            left = stock(evidence, whole, swap)
            ready = {case["name"] for case in left["cases"]} | {case["name"] for case in spec["cases"]}
            trials.append({**sound, "lost": left["lost"], "cases": [item for item in cases if item["name"] in ready]})
    return [sum(judge(whole, trial)["A"] != "lack" for trial in trials), len(trials)]


def core(result: dict) -> str:
    """结果的指纹：同样的代码、原件和结论得同一个。时间、耗时和工作台那一项不算，所以重跑或重出页面不会变。"""
    kept_ = {name: result[name] for name in ("files", "metrics", "known", "B", "C", "lines", "lost", "wordings", "spent", "review", "own", "posed")} | {
        "needs": {name: value for name, value in result["needs"].items() if not name.startswith("P8")}, "cases": [[item["name"], item.get("digest"), item["stages"], item["crash"], item.get("reads"), item.get("trail")] for item in result["cases"]], "errors": [[item["id"], item["verdict"], item["located"]] for item in (*result["errors"], *result["traps"])]}
    return sha(json.dumps(kept_, ensure_ascii=False, sort_keys=True).encode())[:12]


SAME = ("mark", "metrics", "known", "A", "own", "B", "C", "lines", "lost", "spent", "review")
SPOT = "#/unit/M1"  # 直接展开 M1 的地址


def browser() -> str | None:
    """能不开窗口打开网页的浏览器。BOARD_BROWSER 指明的优先。"""
    found = [os.environ.get("BOARD_BROWSER"), *sorted(map(str, Path.home().glob(".cache/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell")), reverse=True), *map(shutil.which, ("chromium", "google-chrome", "chrome"))]
    return next((path for path in found if path and Path(path).is_file()), None)


def opened(page: Path, tool: str, block: str = "#m1", spot: str = SPOT, details: bool = False) -> str:
    """照给的地址真的打开这一页，取用户在那一块看得到的字，不写就是 M1 详情。数据在页面里、却没有画出来或折着没展开的，取不到。"""
    look = """<script>addEventListener('load',()=>setTimeout(()=>{const e=document.querySelector('BLOCK'),r=e&&e.getBoundingClientRect(),p=document.createElement('pre');
      p.hidden=true;p.id='seen-by-user';p.textContent=e&&r.height>0&&r.width>0?e.innerText:'';document.body.replaceChildren(p)},600))</script>""".replace("BLOCK", block)
    if details:
        look = look.replace("p.textContent=e&&r.height>0&&r.width>0?e.innerText:''", """
        const visible=x=>x&&x.getClientRects().length&&x.offsetWidth&&x.offsetHeight&&x.checkVisibility({opacityProperty:true,visibilityProperty:true});
        const get=x=>visible(x)?x.innerText:'';
        const all=(x,q)=>Array.from(x.querySelectorAll(q)).filter(visible);
        const rows=x=>all(x,'tbody tr').map(tr=>all(tr,'td').map(get));
        if(e&&visible(e)){
          for(const d of e.querySelectorAll('[data-case] details:not([open])')){
            const button=d.querySelector('summary');
            if(button)button.click()
          }
          p.textContent=JSON.stringify({text:get(e),source:get(e.querySelector('[data-source]')),
            meters:rows(e.querySelector('[data-meter]')||document.createElement('section')),
            cases:all(e,'[data-case]').map(c=>({name:c.dataset.case,rows:rows(c),text:get(c),
              reads:all(c,'[data-read]').map(x=>[get(x.closest('details').querySelector('summary')),get(x)]),
              prompts:all(c,'pre:not([data-read])').map(get)}))})
        }""")
    with tempfile.TemporaryDirectory() as folder:
        shown = Path(folder) / "index.html"
        shown.write_text(page.read_text(encoding="utf-8").replace("<head>", f'<head><base href="{page.parent.as_uri()}/">', 1) + look, encoding="utf-8")
        done = subprocess.run([tool, "--headless", "--no-sandbox", "--disable-gpu", f"--user-data-dir={folder}/profile", "--window-size=1300,900", "--virtual-time-budget=6000", "--dump-dom", f"{shown.as_uri()}{spot}"], capture_output=True, text=True, timeout=90)
    found = re.search(r'<pre [^>]*id="seen-by-user"[^>]*>(.*?)</pre>', done.stdout, re.S)
    return html.unescape(found[1]) if found else ""


def due_on_page(result: dict) -> dict[str, str]:
    """用户打开 M1 应当看得到的：哪一样 → 页面上该有的字。"""
    side = {"pass": "所验范围内正确", "fail": "有已确认的缺陷", "lack": "证据不足"}
    return {
        "结果编号": result["mark"], "A": f"A 前置验收能力 {WORD[result['A']]}", "B": f"B 业务实现 {side[result['B']['state']]}", "C": f"C 交给 M2 {side[result['C']['state']]}", "独立复验": result["review"]["why"],
        **{f"交付 {name[:2]}": f"{name} {WORD[item['state']]}" for name, item in result["needs"].items() if name[:2] != "P8"}, **{f"指标 {name[0]}": f"{name} {item['top']}/{item['all'] if item['all'] is not None else '未知'}" for name, item in result["metrics"].items()},
        **{f"缺陷 {item['id']}": item["text"] for item in result["known"] if item["open"]}, **{f"缺证 {n}": f"{item['case']} 的{item['part']}" for n, item in enumerate(result["lost"], 1)}, **{f"主线 {name[0]}": f"{name} {item['top']}/{item['all'] if item['all'] is not None else '未知'}" for name, item in result["lines"].items()},
        **{f"案例 {item['name']}": f"{item['name']} 路径" for item in result["cases"]}, **{f"实发 {name}": f"{name} {item['times']} {item['characters']} 字 {item['distinct']} 字 {item['received']}" for name, item in result["spent"].items()}}


def details_wrong(result: dict, view: dict, source: str) -> list[str]:
    """核展开后的可见单元格。同名、同文在别案、别栏或合计中出现，都不能替这一格作证。"""
    errors = []
    if view["source"] != source:
        errors.append("结果原件入口")
    if [case["name"] for case in view["cases"]] != [case["name"] for case in result["cases"]]:
        errors.append("逐案明细")
    forces = {"must": "必须", "forbid": "不许", "prefer": "偏好", "reference": "只作参考", "open": "留给创作者定", "differ": "几份之间怎样才算不同"}
    origins = {"none": "没有说", "user": "用户写的", "words": "原话读出"}
    compact = lambda value: re.sub(r"\s+", "", value)
    for shown, case in zip(view["cases"], result["cases"]):
        name, intake = case["name"], case.get("intake")
        if not intake:
            continue
        rows = [[r["id"], r["quote"], r["text"] + ("只有一次列出" if r.get("alone") else ""), forces.get(r.get("force"), "没有定"),
                 "没有定" if r.get("each") is None else "每份都要" if r["each"] else "整批里有就行"] for r in intake["requirements"]]
        if [[compact(v) for v in row] for row in shown["rows"]] != [[compact(v) for v in row] for row in rows]:
            errors.append(f"{name} 要求表")
        goal, part = intake["goal"], intake["separate"]
        count = f"{goal['count']} 套（{goal['rule']}），原话“{goal.get('quote') or '用户写成字段'}”" if goal else "没有说清"
        together = f"{'可以' if part['apart'] else '须一起'}，原话“{part['quote']}”" if part else {None: "没有写明", True: "可以，用户写成字段", False: "须一起，用户写成字段"}[intake["commission"].get("separate")]
        necessary = [f"{name} 路径 {case['path']}", f"原话：{intake['commission']['text']}", f"委托摘要 {intake['commission_ref']}",
                     f"要交 {count}。能不能分开交：{together}。", "数目从哪来：" + "，".join(f"{o['field']} {origins[o['by']]}" for o in intake["origins"]),
                     *(item["say"] for stage in STAGES for item in case["stages"][stage]), *(item["text"] for item in intake["points"]),
                     *(f"{t['position']} 实发全文和原返 · {t['visibility']}" for t in case["trail"])]
        text = compact(shown["text"])
        if any(compact(word) not in text for word in necessary):
            errors.append(f"{name} 来源、约定或偏差")
        try:
            reads = [[key, json.loads(body)] for key, body in shown["reads"]]
        except ValueError:
            reads = []
        if not reads or not same(reads, list(case["reads"].items())) or not same(list(case["reads"].items()), reads):
            errors.append(f"{name} 直接实读")
        if shown["prompts"] != [t[key] or "没有留下" for t in case["trail"] for key in ("sent_text", "raw")]:
            errors.append(f"{name} 实发与原返")
    spent = result["spent"]
    sums = {key: sum(v[key] for v in spent.values()) if all(v[key] is not None for v in spent.values()) else None for key in ("times", "characters", "distinct", "received", "tokens")}
    expected = [[name, str(v["times"]), f"{v['characters']} 字", f"{v['distinct']} 字", str(v["received"]), "未知" if v["tokens"] is None else str(v["tokens"])] for name, v in (*spent.items(), ("合计", sums))]
    if view["meters"] != expected:
        errors.append("逐案实发、实收或 Token")
    return errors


def boarded(evidence: Path | None, result: dict) -> tuple[str, str]:
    """本机工作台上写的，是不是就是这一次的结果，用户打开看不看得到。先逐栏比数据，再用浏览器打开终端给的地址，逐样找。"""
    page = evidence and evidence.parent / "board" / "page" / "index.html"
    if not page or not page.is_file():
        return "lack", "没有找到本机工作台的页面"
    text = page.read_text(encoding="utf-8").replace("<\\/", "</")
    if (at := text.find('"m1": {"mark": "')) < 0:
        return "lack", "工作台还没有收进 M1 验收的结果"
    shown = json.JSONDecoder().raw_decode(text, at + 6)[0]
    if shown["mark"] != result["mark"] or shown.get("commit") != result["commit"]:
        return "lack", f"工作台上是另一次的结果（{shown['mark']}），要先收进这一次的再重出页面"
    plain = json.loads(json.dumps({name: result[name] for name in (*SAME, "needs")} | {"cases": [{"name": item["name"]} for item in result["cases"]]}, ensure_ascii=False))
    if odd := [name for name in SAME if shown.get(name) != plain[name]]:
        return "fail", f"工作台上的 {'、'.join(odd)} 和这次的结果不一样"
    if shown.get("interrupted"):
        return "lack", "当前结果不可核，工作台只留上次记录"
    try:
        archived = read(Path(shown["path"]))
        if core(archived) != result["mark"] or archived["commit"] != result["commit"]:
            return "fail", "页面指向的结果与终端不是同一候选"
    except (OSError, ValueError, KeyError, TypeError):
        return "lack", "工作台标的结果原件读不到或不完整"
    if not shown["fresh"]:
        return "fail", "依据没有变，工作台却写成失效"
    if not (tool := browser()):
        return "lack", "数据逐栏一致，但这台机器上没有找到浏览器，没有打开页面看过。用 BOARD_BROWSER 指明一个"
    squeeze = lambda value: re.sub(r"\s+", "", value)
    if not (drawn := opened(page, tool, details=True)):
        return "fail", f"数据都在页面里，照 {SPOT} 打开却看不到 M1 的详情"
    view = json.loads(drawn)
    seen = squeeze(view["text"])
    if differences := details_wrong(result, view, shown["path"]):
        return "fail", f"展开后有 {len(differences)} 处不可见或不符：" + "、".join(differences[:6])
    if gone := [name for name, words in due_on_page(plain).items() if squeeze(words) not in seen]:
        return "fail", f"数据都在页面里，打开以后看不到 {len(gone)} 样：{'、'.join(gone[:6])}"
    try:
        summary = read(evidence.parent / "board" / "share" / "summary.json")
    except (OSError, ValueError):
        return "lack", "脱敏摘要还没有出，或读不出来"
    if standing(result, []) not in summary["goal"]:
        return "fail", "脱敏摘要写的 M1 状态不是这一次的"
    preview = evidence.parent / "board" / "share" / "预览.html"
    if not preview.is_file():
        return "lack", "脱敏预览还没有出"
    if squeeze(standing(result, [])) not in squeeze(opened(preview, tool, "main", "")):
        return "fail", "脱敏摘要的数据里有 M1 的状态，打开预览却看不到"
    return "pass", f"浏览器打开 {page}{SPOT}，展开 {len(view['cases'])} 案，逐案表格、直接实读、原件、计量及 {len(due_on_page(plain))} 样都看得到，与这次的结果逐栏一致。脱敏预览打开也看得到这一次的状态"


def standing(result: dict, changed: list[str]) -> str:
    """M1 现在怎么样，一句话。本机首页和脱敏摘要都用它，跟着证据变，不靠人改。changed 是之后变了的依据。"""
    if changed:
        kind = lambda name: re.sub(r"requirements\S*\s*", "", name.split("/", 2)[-1]) if name.startswith("私有/") else "代码或判据" if "/" in name else name
        return f"M1 前置：结果 {result['mark']} 已失效，之后变了 {len(changed)} 件（{'、'.join(list(dict.fromkeys(map(kind, changed)))[:4])}），要重跑"
    bad = [name[:2] for name, item in result["needs"].items() if item["state"] == "fail" and name[:2] != "P8"]
    history = next((item for item in reversed(result["review"].get("past", [])) if item["result"] == "fail" and not item["same"]), None)
    prior = f"。旧版 {history['commit'][:7]} 独审未过，相关通过已撤回" if history else ""
    parts = list(dict.fromkeys(item["part"].split()[0] for item in result["lost"]))
    gap = "（" + "、".join(parts[:4]) + "）" if parts else ""
    return f"M1 前置：A {WORD[result['A']]}（作者自验 {WORD[result['own']]}{'，未过 ' + '、'.join(bad) if bad else ''}；独立复验 {WORD[result['review']['state']]}），缺证 {len(result['lost'])} 处{gap}，结果 {result['mark']}{prior}"


def variants(plan: list[dict]) -> list[dict]:
    """改写同一条要求的每一种说法，各成一案：换掉两次列举里的那一句，别的不动，照样从入口跑到委托接收。"""
    replies, cases, made = read(CASES / "replies.json"), {case["name"]: case for case in plan}, []
    for group in read(CASES / "wordings.json")["groups"]:
        case = cases[group["case"]]
        usual = next(items for key, items in replies.items() if key in read(Path(case["commission"]))["text"])
        for kind in ("good", "bad", "rare_good", "rare_bad"):
            for text, *field in ((each,) if isinstance(each, str) else each for each in group.get(kind, ())):
                items = copy.deepcopy(usual)
                asks = json.loads(items[0]["requirements"])
                hit = [ask for ask in asks if ask["text"] == group["text"]]
                for ask in hit:
                    ask["text"] = text
                items[0]["requirements"] = json.dumps(asks, ensure_ascii=False)
                made.append({"case": {**case, "name": f"{case['name']}-w{len(made)}", "said": {"requirements-1": items, "requirements-2": items}, "turns": None, "until": "M1", "undeclared": False}, "of": case["name"], "text": text, "was": group["text"],
                             "name": group["name"], "bad": kind.endswith("bad"), "rare": kind.startswith("rare"), "field": (field or [""])[0], "amounts": field[1] if len(field) > 1 else None, "hit": len(hit) == 1})
    return made


def wordings(made: list[dict], results: dict[str, dict], base: dict[str, dict]) -> list[dict]:
    """每种说法判得对不对，头一个报出来的在哪里。常见的说法要判得准：意思变了的，要在写明的那一栏确定地报出来；没变的一处也不报。
    少见的允许说不准，但意思变了的不能当成对，没变的不能当成错。真的换进去了、又没有带出别的变化，才算跑过。
    """
    # 合并按正文排序，同一对原话换一种说法可能互换顺序。逐条核全部业务字段，另核位置编号。
    def entries(intake):
        rows = intake["requirements"]
        return [r["id"] for r in rows], exact([{k: v for k, v in r.items() if k != "id"} for r in rows])

    done = []
    for item in made:
        got, usual, shown = results.get(item["case"]["name"]), base.get(item["of"]), {name: item[name] for name in ("text", "name", "bad", "rare", "field")}
        expected = copy.deepcopy(usual.get("intake") if usual else None)
        changed = [row for row in expected["requirements"] if row["text"] == item["was"]] if expected else []
        for row in changed:
            row["text"] = item["text"]
        if not (item["hit"] and len(changed) == 1 and got and not got["crash"]) or entries(expected) != entries(got["intake"]):
            done.append({**shown, "ran": False, "right": False, "located": False, "sure": False, "said": "没有跑成，或换进去的不是这一句"})
            continue
        old = {(stage, told(each)) for stage in STAGES for each in usual["stages"][stage]}
        fresh = [(stage, each) for stage in ("输入", "M1") for each in got["stages"][stage] if (stage, told(each)) not in old]
        sure = [(stage, each) for stage, each in fresh if each["sure"]]
        targets = {f"requirement.{key}".rstrip("."): {"text": item["text"], "amounts": item.get("amounts")} if key == "count" else item["text"] if key else None for key in item["field"].split("|")}
        hit = next((each for stage, each in sure if stage == "M1" and each["object"] == item["name"] and each["field"] in targets and same(each["got"], targets[each["field"]])), None)
        if item["bad"]:
            right = any(stage == "M1" and each["object"] == item["name"] for stage, each in fresh) if item["rare"] else bool(hit)
        else:
            right = not sure if item["rare"] else not fresh
        lead = (sure or fresh or [(None, {"say": "没有不符"})])[0]
        done.append({**shown, "ran": True, "right": right, "located": bool(item["bad"] and hit and lead[0] == "M1" and lead[1] is hit), "sure": bool(sure), "said": (hit or lead[1])["say"], "diagnosis": hit, "lead": [lead[0], lead[1].get("field"), lead[1].get("object")]})
    return done


def registered(evidence: Path | None) -> list[dict]:
    """登记过的私有案例，路径补全。读不出来就当没有，另由 stock 报缺。"""
    try:
        return [{**case, **{part: str(evidence / case[part]) for part in PARTS if case.get(part)}} for case in read(evidence / "cases.json")["cases"]] if evidence else []
    except (OSError, ValueError, KeyError):
        return []


def obligations(spec: dict, plan: list, evidence: Path | None, lost: list) -> dict:
    """先数必要项。授权限额名来自登记契约，取值必须另核授权原件。缺图片、资料、原返不改变委托形状。"""
    counts = {}
    for case in (*plan, *registered(evidence)):
        name = case["name"]
        if any(item["case"] == "全部" or item["case"] == name and item["part"] in (NAMES["commission"], NAMES["expected"]) for item in lost) and case not in plan:
            continue
        try:
            shape = {"commission": read(Path(case["commission"])), "grant": {"limits": spec["limit_fields"]}, "former": {} if case.get("before") else None}
            counts[name] = owed(read(Path(case["expected"])), shape)
        except (OSError, ValueError, KeyError, TypeError):
            counts[name] = None
    return counts


def accept(evidence: Path | None, public: bool) -> dict:
    spec = read(CASES / "acceptance.json")
    plan, held = public_plan(spec), stock(None if public else evidence, spec)
    lost = [] if public else held["lost"]
    owed_ = obligations(spec, plan, None if public else evidence, lost)
    made, former = variants(plan), {case["name"]: [each for each in plan if each["name"] == case.get("before")] for case in plan}
    # 每一批只含同一案的说法，要对照上一版的先跑上一版。
    batches = [[*former[name], *(item["case"] for item in mine[n:n + 12])] for name in former if (mine := [item for item in made if item["of"] == name]) for n in range(0, len(mine), 12)]
    with ThreadPoolExecutor(max_workers=min(8, (os.cpu_count() or 4))) as pool:
        whole, tests, called = [pool.submit(run_probe, ROOT / "src", part) for part in (plan, held["cases"]) if part], pool.submit(units), pool.submit(entry)
        by = {item["id"]: item for item in spec["errors"]}
        bad = [*spec["errors"], *({**by[item["of"]], **item} for item in spec["traps"])]
        reread = [pool.submit(run_probe, ROOT / "src", batch) for batch in batches]
        broken = list(pool.map(lambda item: spoiled(item, plan), bad))
        said = {item["name"]: item for part in reread for item in part.result()}
        cases, tests, called = [item for part in whole for item in part.result()], tests.result(), called.result()
    base = {item["name"]: item for item in cases}
    judged = [{**{name: item.get(name) for name in ("id", "kind", "text", "at", "cases", "target", "expect")}, **seen_through(item, base, results)} for item, results in zip(bad, broken)]
    source = ast.parse((CASES / "check.py").read_text(encoding="utf-8"))
    names = {alias.name.split(".")[0] for node in ast.walk(source) if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names} | {(node.module or "").split(".")[0] for node in ast.walk(source) if isinstance(node, ast.ImportFrom)}
    dependent = [f"核对脚本引用了被测的 {name}" for name in sorted(names & {"contracts", "cie", "harness", "studio"})]

    for case in (*plan, *held["cases"]):
        want, commission = read(Path(case["expected"])), read(Path(case["commission"]))
        rest, parted = checker["uncovered"](want), want["separate"] is not None and commission.get("separate") is None
        if len(rest) != parted:
            dependent.append(f"{case['name']} 的预期没有交代原话里的 {'、'.join(f'“{part}”' for part in rest) or '分交那一句'}")
        dependent += [f"{case['name']} 的预期引了原文没有的“{item['in']}”" for item in want["requirements"] if item["in"] not in commission["text"]]
        rules = prefilled(commission)
        dependent += [f"{case['name']} 的预期把预填的“{text}”当成了商品事实" for texts in want["facts"].values() for text in texts if text in rules]
    facts = {
        "public": public, "cases": cases, "errors": judged[:len(spec["errors"])], "traps": judged[len(spec["errors"]):], "tests": tests, "entry": called, "lost": lost, "dependent": dependent, "wordings": wordings(made, said, base), "owed": owed_, "posed": posed(spec["errors"], base, broken[:len(spec["errors"])]),
        "review": {"state": "lack", "why": "公开组不看独立复验", "past": []} if public else reviewed(evidence),
        "wired": "m1.accept(None, True)" in (ROOT / "tools" / "check.py").read_text(encoding="utf-8"), "board": ("lack", "")}
    # 验证者自己也要验：假定其余都好，逐件拿掉证据，看它会不会照样说通过。
    facts["fooled"] = fooled(spec, facts, evidence)

    def git(*words: str) -> str:
        return subprocess.run(["git", *words], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    files = basis() | ({} if public else held["files"] | {"独立复验": facts["review"]["ref"]})
    short = lambda path: sha(Path(path).read_bytes())[:12]
    result = {
        "schema": SCHEMA, "at": time.time(), "public": public, "commit": git("rev-parse", "HEAD"), "changed": git("status", "--porcelain", "--untracked-files=no").splitlines(), "python": sys.version.split()[0], "files": files, "evidence": None if public else str(evidence),
        "basis": sha(json.dumps(files, sort_keys=True).encode())[:12], "inputs": {case["name"]: {
            "kind": case["kind"], "path": case["path"], "plain": case["plain"], "commission": short(case["commission"]), "expected": short(case["expected"]), "material": f"{case.get('material_name', '编造的样例手册')} {case.get('material_version', '')} {short(case['material'])}", "declared": short(case["declared"])} for case in (*plan, *held["cases"])},
        "cases": cases, "tests": tests, "lost": lost, "spent": held["spent"] if not public else {}, "wordings": facts["wordings"], "posed": facts["posed"], "duties": spec["duties"], "about": spec["about"], "contract": spec["contract"], "work": spec["work"], "errors": facts["errors"], "traps": facts["traps"],
        "requirements": [{name: item[name] for name in ("id", "text", "lines", "tests", "errors")} for item in spec["requirements"]], **judge(spec, facts)}
    result["mark"] = core(result)
    result |= judge(spec, {**facts, "board": boarded(evidence, result)} if not public else facts)
    for item in result["cases"]:
        item.pop("seen", None)  # 只供比对，太长，不存。
    return result


def save(result: dict, out: Path | None = None) -> Path:
    """公开组和完整组各存各的，互不覆盖。"""
    main_ = PUBLIC if result["public"] else FULL
    for path in filter(None, (main_, out and out / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(result['at']))}-{result['commit'][:7]}{'-公开' if result['public'] else ''}.json")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return main_


def reasons(result: dict) -> list[str]:
    """没有通过的是哪几样，给统一检查列出来。"""
    return [] if result["A"] == "pass" else [
        *(f"{name}：{WORD[item['state']]}，{item['why']}" for name, item in result["needs"].items() if item["state"] == "fail"), *(f"{name}：{item['top']}/{item['all'] if item['all'] is not None else '未知'}" for name, item in result["metrics"].items() if item["state"] != "pass"),
        *(line for key in ("B", "C") for line in result[key]["why"] if line.startswith("没有登记过")), *(f"{item['name']}：{item['crash']}" for item in result["cases"] if item["crash"]),
        *(f"{item['id']} {item['verdict']}，应在 {item['at']} 的 {item['target']['field']}：{item['said']}" for item in result["errors"] if not item["located"]), *(f"{item['id']} 应判{item['expect']}，判成了{item['verdict']}" for item in result["traps"] if item["verdict"] != item["expect"]),
        *(f"改写“{item['text']}”{'首偏不对' if item['right'] else '判错' if item['ran'] else '没有跑'}：{item['said']}" for item in result["wordings"] if not item["right"] or item["bad"] and not item["rare"] and not item["located"]),
        *(f"没有人核的一格：{item['name']} {name}" for item in result["cases"] for name in item.get("closed", {}).get("missed", ())), *(f"冒充成了：{line}" for line in result["posed"][0])]


def show(result: dict, evidence: Path | None, path: Path) -> None:
    print(f"M1 前置准备验收{'（只看公开案例）' if result['public'] else ''}　结果 {result['mark']}")
    print(f"代码 {result['commit'][:7]}{'，另有没提交的改动' if result['changed'] else ''}　Python {result['python']}　依据 {result['basis']}，共 {len(result['files'])} 件")
    for name, item in result["inputs"].items():
        print(f"  输入 {name}　路径 {item['path']}　{item['kind']}{'' if item['plain'] else '，带预填'}　委托 {item['commission']}　预期 {item['expected']}　资料 {item['material']}　声明 {item['declared']}")
    print("\n八项必要交付")
    for name, item in result["needs"].items():
        print(f"  {WORD[item['state']]}　{name}　{item['why']}")
    print("\n九项指标")
    for name, item in result["metrics"].items():
        print(f"  {WORD[item['state']]}　{name}　{item['top']}/{item['all'] if item['all'] is not None else '未知'} {item['unit']}")
    print("\n反例：改坏源码的副本，要真的改坏、在指定的栏和对象上看出来才算")
    for item in result["errors"]:
        print(f"  {item['id']} {item['kind']}：{item['text']}　{'检出，首偏对' if item['located'] else '检出，首偏不对' if item['verdict'] == 'hit' else item['verdict']}　{item['found'] or ''} {item['target']['field']}　{item['said']}")
    for item in result["traps"]:
        print(f"  {item['id']} 陷阱：{item['text']}　应判{item['expect']}，判成{item['verdict']}")
    print("\n各案的首次偏差")
    for item in result["cases"]:
        where = next((stage for stage in STAGES if item["stages"][stage]), None)
        again = item.get("replayed", {"times": 0, "characters": 0})
        print(f"  {item['name']}　{item['kind']}　{item.get('stale') or item['crash'] or (f'先在 {where}：' + item['stages'][where][0]['say'] if where else '各段都对')}　{item.get('seconds', 0)} 秒，本次重放 {again['times']} 次 {again['characters']} 字，不是新请求")
    if result["spent"]:
        print("\n真实实发，从历史账本逐次算，这次没有发新请求")
        for name, item in result["spent"].items():
            print(f"  {name}　{item['times']} 次 {item['characters']} 字，去重 {item['distinct']} 字　可证实收 {item['received']} 次　Token {item['tokens'] if item['tokens'] is not None else '未知'}")
        every = list(result["spent"].values())
        print(f"  合计 {sum(item['times'] for item in every)} 次 {sum(item['characters'] for item in every)} 字，去重 {sum(item['distinct'] for item in every)} 字　费用未知，没有计价依据")
    print("\n结论，各自成立，不互相代签")
    print(f"  A 前置验收能力：{WORD[result['A']]}" + ("" if result["public"] else f"。作者自验 {WORD[result['own']]}，独立复验 {WORD[result['review']['state']]}：{result['review']['why']}"))
    for key, name in (("B", "M1 业务实现"), ("C", "M1 到 M2 的交接")):
        print(f"  {key} {name}：{ {'pass': '所验范围内正确', 'fail': '有已确认的缺陷', 'lack': '证据不足'}[result[key]['state']]}")
        for line in result[key]["why"]:
            print(f"      {line}")
    print("  D 六条主线，数的是要求有没有验到，不是效果")
    for name, item in result["lines"].items():
        print(f"      {name} {item['top']}/{item['all'] if item['all'] is not None else '未知'}　{item['limit']}")
    for line in result["beyond"]:
        print(f"  留给 M2 的：{line}")
    print("\n没有验证的：真实模型每次都读得对（回放只证存下的那几次），专业上是否合适，创意有没有增益")
    for item in result["lost"]:
        print(f"{'待取证' if item['pending'] else '缺'}：{item['case']} 的{item['part']}，{item['why']}")
    print(f"原件 {evidence or '没有给'}　逐条结果 {path}" + (f"　工作台 {evidence.parent / 'board' / 'page' / 'index.html'}{SPOT}" if evidence else ""))
    print("具备进入 M1 正式施工和验收的验证条件，开不开工由用户定" if result["A"] == "pass" and not result["public"] else "公开案例通过。前置准备是否完整要连私有证据一起看" if result["A"] == "pass" else "还不具备进入 M1 正式施工和验收的验证条件")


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
    parser.add_argument("--seal", action="store_true", help="只重新封存私有原件，写出要填进验收定义的摘要，不验收")
    parser.add_argument("--probe", help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.probe:
        print(json.dumps(probe(options.probe, json.load(sys.stdin)), ensure_ascii=False))
        return 0
    evidence = Path(options.evidence).expanduser().resolve() if options.evidence and not options.public else None
    if options.seal:
        print(seal(evidence) if evidence else parser.error("封存要写 --evidence"))
        return 0
    try:
        result = accept(evidence, options.public)
    except Exception:  # 验收程序自己断了，不是哪一项没有通过，也没有结论，不能和 1 混在一起。
        traceback.print_exc()
        return 70
    show(result, evidence, save(result, options.out))
    return {"pass": 0, "fail": 1, "lack": 2}[result["A"]]


if __name__ == "__main__":
    sys.exit(main())
