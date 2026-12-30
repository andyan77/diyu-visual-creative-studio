"""M1（委托、商品与版本）前置准备的验收命令。离线，不调用真实模型，不出图，不做下游业务。

    uv run --no-cache --offline --no-project --python 3.12 tools/m1.py
    uv run --no-cache --offline --no-project --python 3.12 tools/m1.py --page 工作台页面.html

第一条跑冻结清单（tests/m1/frozen.json）里的 4 个案例、10 个反例和 5 种验收失真，写出 build/m1.json。本机、CI 和工作台用的是同一份。
第二条只核工作台页面上看得见的，和 build/m1.json 是不是一致。
退出码：0 通过，1 未通过，2 证据不足，64 用法不对，70 验收程序自己跑断。

只判“检查手段能不能用”。业务缺陷如实列出，不算前置失败。通过是构建方自验，独立复核的结论另见审查记录。
逐项给结论，不打分。应有值写死在冻结清单里，和五个位置上看到的逐字段比，不解析中文，不从被测结果里数应跑几项。
"""

from __future__ import annotations

import argparse
import copy
import difflib
import hashlib
import html
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FROZEN, RESULT = ROOT / "tests" / "m1" / "frozen.json", ROOT / "build" / "m1.json"
INTAKE, HAND = ROOT / "tests" / "cases" / "intake", ROOT / "tests" / "cases" / "exchange"
SCHEMA = "m1/7"
WORD = {"pass": "通过", "fail": "未通过", "lack": "证据不足"}
AT = ("原始输入", "模型收到", "模型返回", "M1 输出", "M2 读取")
# 结论靠哪些文件成立。其中一处变了，以前的结果就不再算数。冻结清单另列了案例原件的摘要。
LEANS = ("src", "tests/m1", "tools/m1.py", "tools/board/m1.js")
NUMBERS = ("goal", "distinct", "separate", "opportunities", "opportunity_limit", "max_outputs", "max_candidates", "discovery")
# 裁决定下的项数。清单被删减或加长，都不能照剩下的算通过。
SIZE = {"cases": 4, "errors": 10, "trials": 5}
ROW = ("quote", "text", "force", "each", "distinct", "rule")
# 契约自己补的默认值。除了它，记录里比原件多出来的都算不符。
USUAL = {"seed": 0, "facts": [], "fixed": [], "open": [], "required": []}
# 固定条件和开放项的去向另外逐条核。minor 和 why 是附带的说明，冻结清单没有列应有值。
FATES = ("fixed", "open", "minor", "why")


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def worst(states) -> str:
    states = list(states)
    return "fail" if "fail" in states else "pass" if states and set(states) == {"pass"} else "lack"


def basis(spec: dict) -> dict[str, str | None]:
    """这份结果靠的每一个文件现在是哪一版。"""
    files = [path for name in LEANS for path in ([ROOT / name] if (ROOT / name).is_file() else sorted((ROOT / name).rglob("*"))) if path.is_file() and "__pycache__" not in path.parts]
    return {**{path.relative_to(ROOT).as_posix(): sha(path) for path in files}, **{name: sha(ROOT / name) for name in spec["files"]}}


# ---- 观察：照正常入口跑一案，把五个位置上的原样记下来。在独立进程里跑，src 可以是改坏了的副本 ----


def observe(src: str, case: dict) -> dict:
    sys.path.insert(0, src)
    from inspect import signature

    from contracts.codec import dump
    from contracts.execution import Receipt
    from harness import Harness
    from harness.controlled import ControlledExecutor
    from studio import Studio, adapt, declared, pcm, table

    replies = read(INTAKE / "replies.json")
    commission, grant, claims, listing = read(INTAKE / f"{case['commission']}.json"), read(HAND / "grant.json"), read(HAND / "declarations.json"), read(HAND / "inventory.json")
    material = {"name": "样例手册", "version": "1", "text": (HAND / "material.md").read_text(encoding="utf-8")}
    reads: dict[str, dict] = {}
    drafts: list[str] = []
    watching = [False]

    def watch(owner, name: str, label: str) -> None:
        """在 M2 的函数入口记下它真正收到的参数。同一处读几次，不一样的才另记。"""
        call, shape = getattr(owner, name), signature(getattr(owner, name))

        def seen(*args, **kwargs):
            if watching[0]:
                bound = shape.bind(*args, **kwargs).arguments
                got = {key: dump(bound[key]) for key in ("requirements", "count", "separate") if key in bound}
                if got not in reads.setdefault(label, []):
                    reads[label].append(got)
            return call(*args, **kwargs)
        setattr(owner, name, seen)
    for owner, name, label in ((declared, "work", "专业解读"), (pcm, "work", "专业解读"), (table, "check", "使用表核对"), (adapt.Adapter, "_materials", "起草组包")):
        watch(owner, name, label)

    class Model(ControlledExecutor):
        """列举照受控返回答。专业适配问的几句照案例里写的去向答。整张使用表不答，只看发来了什么。"""

        def _answer(self, request, text, fault, pictures):
            usual = super()._answer(request, text, None, pictures)
            heard = {"received_digest": usual.received_digest, "received_images": usual.received_images}
            with sqlite3.connect(self.folder.parent / "harness.sqlite3") as ledger:
                role = ledger.execute("SELECT position FROM requests WHERE request_id = ?", (request.request_id,)).fetchone()[0].partition("/")[0]
            if role == "space":
                return Receipt("completed", json.dumps([{"doubts": "[]"}]), **heard)
            if role == "usage":
                drafts.append(text)
                return Receipt("failed", "", **heard, note="只核起草端收到什么，不起草")
            if role == "assist":
                told = [(line.partition("（")[0], re.search(r"要求“(.*?)”", line)) for line in text.split("\n") if re.match(r"\w+（ask）", line)]
                fates = [{"id": name, **next((fate for word, fate in case.get("fates", ()) if hit and word in hit[1]), {"why": "这次没有对应的去向"})} for name, hit in told]
                return Receipt("completed", json.dumps([{"answers": "[]", "limits": "[]", "requirements": json.dumps(fates, ensure_ascii=False)}], ensure_ascii=False), **heard)
            return usual

    plain = lambda value: json.loads(json.dumps(value, ensure_ascii=False))
    with tempfile.TemporaryDirectory() as home:
        def studio(name: str, reply: str | None):
            where = Path(home) / name
            return Studio(Harness(where, grant["operator"], grant["project"], Model(where / "controlled", replies={reply: replies[reply]} if reply else {})))

        def go(one, about: dict, before=None, intake=True, claims=claims):
            return plain(one.prepare("m1", about, material, grant, "搭配专家", inventory=listing, before=before, declared=claims, intake=intake))

        former = None
        if case.get("before"):
            former = go(studio("former", case["before"]["reply"]), read(INTAKE / f"{case['before']['commission']}.json"))["files"]["intake"]
        one = studio("one", case["reply"])
        done = go(one, commission, former)
        if not (got := done["files"].get("intake")):
            return {"crash": f"没有交出结果：{'；'.join(done.get('reasons', []))[:300]}"}
        listed = one.harness.query("m1")["positions"]
        asked, ledger = {}, one.harness.executor.ledger()
        for place in listed:
            for each in place["requests"]:
                item, kept = plain(one.query("m1", each["request_id"])["request"]), ledger.get(each["request_id"], {})
                asked[item["position"]] = {"sent": item.get("sent_text"), "received": (kept.get("received") or [None])[-1], "raw": item.get("raw"), "executor": place["executor"]}
        out = {"input": plain(one.harness.recorded("m1", "input")), "asked": asked, "intake": got, "kept": one.query("m1", None, "intake/intake").get("content") == got, "former": former, "m2": {}}
        watching[0] = True
        files = go(one, commission, former, intake=False)
        if not files["files"]:
            return {**out, "crash": f"M2 没有写出生效委托：{'；'.join(files.get('reasons', []))[:300]}"}
        out["m2"] = {"reads": reads, "effective": files["files"]["commission"]}
        if case.get("undeclared"):
            go(studio("two", case["reply"]), commission, former, intake=False, claims=None)
            for text in drafts[:1]:
                limit = re.search(r"最多派出 (\d+) 项任务", text)
                body = text.partition("\n要求清单：\n")[2].partition("\n\n")[0]
                out["m2"]["draft"] = {"limit": int(limit[1]) if limit else None, "force": next((name for name, word in (("open", "创作者"), ("open", "强度：open"), ("must", "必须")) if word in body), None), "list": body}
        return out


# ---- 核对：冻结清单里的应有值，对五个位置上看到的 ----


def finding(at: str, thing: str, field: str, due, got, lack: bool = False) -> dict:
    return {"at": at, "object": thing, "field": field, "due": due, "got": got, **({"lack": True} if lack else {})}


def bare(value):
    """去掉没有写的栏。"""
    if isinstance(value, dict):
        return {name: bare(item) for name, item in value.items() if item is not None and item != [] and item != {}}
    return [bare(item) for item in value] if isinstance(value, (list, tuple)) else value


def matched(at: str, field: str, due: list, got: list, fits, show) -> list[dict]:
    """应有的每一件配一件实得的，配不上的两边都列。"""
    left, found = list(got), []
    for item in due:
        if (hit := next((one for one in left if fits(item, one)), None)) is None:
            found.append(finding(at, "待澄清" if field == "points" else "改动", field, item, None))
        else:
            left.remove(hit)
    return found + [finding(at, f"多出的{'待澄清' if field == 'points' else '改动'}", field, None, show(item)) for item in left]


def parsed(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return None


def summed(value: dict) -> str:
    """登记的那一份委托的摘要，照契约的写法另算一遍。"""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def both(at: str, label: str, field: str, due: dict, got: dict) -> list[dict]:
    """两头都比：该有的对不对，没有写的有没有多出来。写成空的和没有写是两回事。"""
    due, got = ({name: bare(item) for name, item in whole.items() if item is not None} for whole in (due, got))
    return [finding(at, f"{label} {name}", field, due.get(name), got.get(name)) for name in dict.fromkeys((*due, *got)) if due.get(name) != got.get(name)]


def listed(at: str, prefix: str, due: list[dict], got: list[dict], skip: tuple = ()) -> list[dict]:
    """要求逐条逐栏比，按编号对。没有写的栏多出来也算不符。"""
    want, real, found = {item["id"]: item for item in due}, {item["id"]: item for item in got}, []
    whole = lambda item: {name: item[name] for name in ROW if item.get(name) is not None}
    if len(real) != len(got):
        found.append(finding(at, "要求编号", f"{prefix}requirement", "各不相同", "有重复"))
    for name, item in want.items():
        if name not in real:
            found.append(finding(at, item["text"], f"{prefix}requirement", whole(item), None))
        else:
            one, two = {**whole(item), "alone": False}, {field: value for field, value in {"alone": False, **bare(real[name])}.items() if field not in ("id", *skip)}
            found += [finding(at, item["text"], prefix + field, one.get(field), two.get(field)) for field in dict.fromkeys((*one, *two)) if one.get(field) != two.get(field)]
    return found + [finding(at, "多出的一条", f"{prefix}requirement", None, whole(item)) for name, item in real.items() if name not in want]


def compare(case: dict, prefix: dict, seen: dict) -> list[dict]:
    """一案五个位置上的全部不符，按先后排。前一处是对的、后一处不对，才能说是后一处的错。"""
    want, source, found = case["want"], read(INTAKE / f"{case['commission']}.json"), []
    if seen.get("crash"):
        return [finding("M1 输出" if "input" not in seen else "M2 读取", "运行", "crash", None, seen["crash"])]
    # 1 原始输入
    given = {"commission": source, "grant": read(HAND / "grant.json"), "material": {"name": "样例手册", "version": "1", "text": (HAND / "material.md").read_text(encoding="utf-8")}}
    given["commission"] = asked = {**USUAL, **source}
    for part, whole in given.items():
        found += both(AT[0], part, "input", whole, seen["input"].get(part) or {})
    kept = {name: value for name, value in read(HAND / "inventory.json").items() if name != "unassigned"}
    found += both(AT[0], "登记的", "input", {"expert": "搭配专家", "adjust": [], "inventory": kept, "declared": read(HAND / "declarations.json"), "before": seen["former"]}, {name: value for name, value in seen["input"].items() if name not in given})
    # 2 模型收到 3 模型返回
    due = [f"requirements-{n}/a1" for n in (1, 2)] if case["reply"] else []
    found += [finding(AT[1], place, "多问了一次", None, item["sent"]) for place, item in seen["asked"].items() if place not in due]
    lines = [f"委托：{source['text']}", *(f"事实：{item['text']}" for item in source.get("facts", ())), *(INTAKE / "asked.txt").read_text(encoding="utf-8").splitlines()]
    for n, place in enumerate(due, 1):
        name, item = f"第 {n} 次列举", seen["asked"].get(place)
        if not item or not item["sent"]:
            found.append(finding(AT[1], name, "实发原文", "有", None, True))
            continue
        if item["received"] != item["sent"]:
            found.append(finding(AT[1], name, "执行端收到", "和发出的一样", item["received"] and "不一样", not item["received"]))
        for how, a, b, c, d in difflib.SequenceMatcher(None, lines, sent := [line for line in item["sent"].splitlines() if line.strip()], False).get_opcodes():
            if how != "equal":
                found += [finding(AT[1], name, "少了一行", line, None) for line in lines[a:b]] + [finding(AT[1], name, "多出一行", None, line) for line in sent[c:d]]
        if not item["raw"]:
            found.append(finding(AT[2], name, "原始返回", "有", None, True))
        elif parsed(item["raw"]) not in ((reply := read(INTAKE / "replies.json")[case["reply"]]), {"items": reply}):
            found.append(finding(AT[2], name, "原始返回", "和受控返回一样", "不一样"))
    # 4 M1 输出
    got = seen["intake"]
    found += both(AT[3], "委托", "commission", asked, got["commission"])
    found += both(AT[3], "交出的", "intake", {"material": {"name": "样例手册", "version": "1", "ref": sha(HAND / "material.md")}, "limits": given["grant"]["limits"], "schema": "intake/1", "run": "m1", "commission_ref": summed(seen["input"]["commission"]), "parent": (seen["former"] or {}).get("commission_ref")},
                  {name: got.get(name) for name in ("material", "limits", "schema", "run", "commission_ref", "parent")})
    found += listed(AT[3], "", want["requirements"], got["requirements"])
    for name, label in (("goal", "要几套"), ("distinct", "至少几个不同的"), ("separate", "能不能分开交"), ("structured", "是不是用户写成字段的")):
        if want[name] != got[name]:
            found.append(finding(AT[3], label, name, want[name], got[name]))
    by, words = {item["field"]: item for item in got["origins"]}, {name: (want[name] or {}).get("quote") for name in ("goal", "separate")}
    for name in dict.fromkeys((*NUMBERS, *by)):
        due, real = want["said"].get(name, "none"), by.get(name, {})
        found += [finding(AT[3], f"{name} 是谁给的", "origins", due, real.get("by"))] if real.get("by") != due else []
        found += [finding(AT[3], f"{name} 出自哪句", "origins", words.get(name), real.get("quote"))] if real.get("quote") != words.get(name) else []
    found += matched(AT[3], "points", want["points"], got["points"], lambda a, b: a["kind"] == b["kind"] and all(word in b["text"] for word in a["has"]) and (b["quote"] or "") in source["text"], lambda item: {"kind": item["kind"], "quote": item["quote"]})
    found += matched(AT[3], "changes", want["changes"], got["changes"], lambda a, b: a["kind"] == b["kind"] and all(word in json.dumps(b, ensure_ascii=False) for word in a["has"]), lambda item: {"kind": item["kind"], "what": item["what"]})
    if not seen["kept"]:
        found.append(finding(AT[3], "存下的结果", "record", "和交出的一样", "不一样"))
    # 5 M2 读取
    m2, count = seen["m2"], {"distinct": want["distinct"], "goal": want["goal"]}
    for label in ("专业解读", "使用表核对", *(("起草组包",) if case.get("undeclared") else ())):
        if not (calls := m2.get("reads", {}).get(label)):
            found.append(finding(AT[4], label, "实际读取", "有", None, True))
        for call in calls or ():
            found += listed(AT[4], f"{label}.", want["requirements"], call["requirements"])
            for name, value in (("count", count), ("separate", want["separate"])):
                if name in call and call[name] != value and bare(call[name] or {}) != bare(value or {}):
                    found.append(finding(AT[4], {"count": "要几套", "separate": "能不能分开交"}[name], f"{label}.{name}", value, call[name]))
    if real := m2.get("effective"):
        # 固定条件和开放项在下面逐条比，来历里的要求在这里比，其余整份两头比。
        apart = ("fixed", "open", "prepared")
        due = {**asked, "goal": want["goal"], **{name: value for name, value in want["m2"].items() if name != "draft"}}
        found += both(AT[4], "生效委托", "effective", *({name: value for name, value in item.items() if name not in apart} for item in (due, real)))
        found += listed(AT[4], "生效委托.", want["requirements"], real["prepared"]["requirements"], FATES)
        found += both(AT[4], "生效委托的来历", "prepared", {"commission_ref": summed(seen["input"]["commission"]), "separate": words["separate"]}, {name: value for name, value in real["prepared"].items() if name != "requirements"})
        numbered = {item["text"]: {"id": f"req-{item['id']}", "text": item["text"]} for item in want["requirements"]}
        found += [finding(AT[4], item["text"], "生效的固定条件", numbered[item["text"]], bare(item)) for item in real["fixed"] if item["text"] in numbered and bare(item) != numbered[item["text"]]]
        for name, label, rows in (("fixed", "生效的固定条件", [item["text"] for item in real["fixed"]]), ("open", "生效的开放项", list(real["open"]))):
            due = {(prefix[item["force"]] if name == "open" else "") + item["text"]: item["text"] for item in want["requirements"] if item["lands"] == name}
            found += [finding(AT[4], text, label, line, None) for line, text in due.items() if line not in rows] + [finding(AT[4], "多出的一条", label, None, line) for line in rows if line not in due]
            # 汇总对了，不等于每条要求自己记的去向也对。说法和上面相同，同一处错只留一条。
            for item in want["requirements"]:
                line = next((line for line, text in due.items() if text == item["text"]), None)
                own = next((one.get(name) for one in real["prepared"]["requirements"] if one["id"] == item["id"]), None)
                own = item["text"] if name == "fixed" and own == f"req-{item['id']}" else own
                if own != line:
                    found += [finding(AT[4], item["text"], label, line, None)] if line else []
                    found += [finding(AT[4], "多出的一条", label, None, own)] if own else []
    else:
        found.append(finding(AT[4], "生效委托", "实际读取", "有", None, True))
    if due := want["m2"].get("draft"):
        real = m2.get("draft")
        if not real:
            found.append(finding(AT[4], "起草端收到的原文", "draft", "有", None, True))
        else:
            found += [finding(AT[4], f"起草端收到的{label}", f"draft.{name}", due[name], real[name]) for name, label in (("limit", "任务上限"), ("force", "要求强度")) if real[name] != due[name]]
    unique = {json.dumps(item, ensure_ascii=False, sort_keys=True): item for item in found}
    return sorted(unique.values(), key=lambda item: AT.index(item["at"]))


def nature(seen: dict) -> str:
    """这一案的返回是哪来的，照运行记录里的执行端定，不照人写的。"""
    names = {item["executor"] for item in seen.get("asked", {}).values()}
    return "没有模型调用" if not names else "模拟返回" if names == {"controlled"} else "真实执行"


def corrected(case: dict, seen: dict) -> dict:
    """把登记过的业务缺陷改对以后的样子。拿它核检查会不会误报。"""
    made = copy.deepcopy(seen)
    for patch in case["control"]:
        spot = made
        for name in patch["path"][:-1]:
            spot = spot[name]
        if "add" in patch:
            spot[patch["path"][-1]] += patch["add"]
        else:
            spot[patch["path"][-1]] = patch["value"]
    return made


# ---- 判定：应跑的由冻结清单定，逐项对 ----


def tell(item: dict) -> str:
    show = lambda value: "没有" if value is None else value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return f"{item['at']} · {item['object']}（{item['field']}）：应为 {show(item['due'])}，实为 {show(item['got'])}"


def judge(found: dict, spec: dict) -> list[dict]:
    """逐项的结论。只看实测的原样和冻结清单，每次都从头算，不信结果里已经写好的结论。"""
    rows, prefix = [], spec["prefix"]
    changed = {name for name, digest in spec["files"].items() if found["files"].get(name) != digest}
    entries = {kind: {name: [item for item in found[kind] if item["id"] == name] for name in dict.fromkeys(item["id"] for item in (*spec[kind], *found[kind]))} for kind in ("cases", "errors")}
    cases, clean = {item["id"]: item for item in spec["cases"]}, {}

    def once(kind: str, item: dict, add) -> dict | None:
        got = entries[kind][item["id"]]
        if len(got) != 1:
            add("lack" if not got else "fail", "没有跑" if not got else f"跑了 {len(got)} 次，重复的不能抵缺")
            return None
        return got[0]
    for case in spec["cases"]:
        why, states, shown, told = [], [], [], []

        def add(state: str, text: str) -> None:
            states.append(state)
            why.append(text)
        if changed:
            add("lack", f"案例原件和冻结时的不是同一版：{'、'.join(sorted(changed))[:120]}")
        if entry := once("cases", case, add):
            shown = compare(case, prefix, entry["seen"])
            clean[case["id"]] = shown
            if entry["found"] != shown:
                add("fail", "结果里写的不符，和照实测重算的不一样")
            booked = {json.dumps(item["finding"], sort_keys=True): item["id"] for item in case["known"]}
            seen = [json.dumps(item, sort_keys=True) for item in shown]
            told = [f"查到业务缺陷 {booked[key]}：{tell(item)}" for item, key in zip(shown, seen) if key in booked]
            for item, key in zip(shown, seen):
                if key not in booked:
                    add("lack" if item.get("lack") else "fail", ("缺证：" if item.get("lack") else "没有登记过的不符，要核是误报还是新的业务缺陷：") + tell(item))
            for key, name in booked.items():
                if key not in seen:
                    add("fail", f"登记过的业务缺陷 {name} 没有报出来。修好了就更新登记，没有修就是漏报")
            # 排在不符后面，第一句留给最早的偏差。
            if entry["nature"] != (real := nature(entry["seen"])):
                add("fail", f"证据性质写的是“{entry['nature']}”，运行记录是“{real}”")
            elif real != case["nature"]:
                add("fail", f"证据性质应为“{case['nature']}”，实为“{real}”")
            if not entry["seen"].get("crash") and (wrong := compare(case, prefix, corrected(case, entry["seen"]))) and not why:
                add("fail", f"缺陷改对以后仍然报错，是误报：{tell(wrong[0])}")
        source = nature(entry["seen"]) if entry else "没有跑"
        rows.append({"kind": "案例", "id": case["id"], "text": f"{case['proves']}［{source}］", "state": worst(states or ["pass"]), "found": shown,
                     "why": [*why, *told] if why else [*told, "其余都和应有的一样。把这几处改对，不再报错"] if told else ["五个位置都和应有的一样"]})
    for item in spec["errors"]:
        why, states, fresh = [], [], []

        def add(state: str, text: str) -> None:
            states.append(state)
            why.append(text)
        if entry := once("errors", item, add):
            fresh = [one for one in compare(cases[item["case"]], prefix, entry["seen"]) if one not in clean.get(item["case"], [])]
            first = [one for one in fresh if one["at"] == fresh[0]["at"]]
            if item["case"] not in clean:
                add("lack", "没有同一案的正常结果可对照")
            elif entry["found"] != first:
                add("fail", "结果里写的诊断，和照实测重算的不一样")
            if not fresh:
                add("fail", "没有查出来")
            elif sorted(map(str, first)) != sorted(map(str, item["want"])):
                add("fail", f"查出来的和应有的诊断不一样。应为 {'；'.join(map(tell, item['want']))}。实为 {'；'.join(map(tell, first))}"[:900])
            fresh = first
        rows.append({"kind": "反例", "id": item["id"], "text": f"{item['case']}：{item['text']}", "state": worst(states or ["pass"]), "why": why or [f"查出。{tell(one)}" for one in fresh], "found": fresh})
    for kind, name in (("cases", "案例"), ("errors", "反例")):
        if stray := [each for each in entries[kind] if each not in {item["id"] for item in spec[kind]}]:
            rows.append({"kind": name, "id": "清单外", "text": "、".join(stray), "state": "fail", "why": ["冻结清单里没有这几项"], "found": []})
    return rows


def concluded(found: dict, spec: dict) -> tuple[list[dict], str]:
    """全部各项和总的结论。五种失真的结果由 trials 给出，少一种也不算齐。"""
    rows = judge(found, spec)
    if wrong := [f"{name} 应有 {size} 项，清单里 {len({item['id'] for item in spec[name]})} 项" for name, size in SIZE.items() if not len({item["id"] for item in spec[name]}) == len(spec[name]) == size]:
        rows.append({"kind": "清单", "id": "项数", "text": "冻结清单和裁决定下的项数一致", "state": "lack", "why": wrong, "found": []})
    for item in spec["trials"]:
        got = [one for one in found.get("trials", ()) if one["id"] == item["id"]]
        lines = got[0]["tried"] if len(got) == 1 else []
        states = ["lack" if caught is None else "pass" if caught else "fail" for _, caught, _ in lines]
        why = [f"{'没有试成' if caught is None else '看出来了' if caught else '没有看出来'}：{what}。{said}" for what, caught, said in lines] or ["没有试"]
        rows.append({"kind": "失真", "id": item["id"], "text": item["text"], "state": worst(states), "why": why, "found": []})
    return rows, worst(row["state"] for row in rows)


def confirm(result: dict, spec: dict) -> list[str]:
    """一份存下的结果现在还算不算数：版本对不对，写着的结论是不是照实测算得出来。空的才算数。"""
    if result.get("schema") != SCHEMA:
        return ["验收范围已换，旧结果不再算数"]
    now = basis(spec)
    if moved := sorted(name for name in now.keys() | result["files"].keys() if now.get(name) != result["files"].get(name)):
        return [f"{name} 换了版本" for name in moved]
    try:
        rows, state = concluded(result, spec)
    except (KeyError, TypeError, AttributeError, ValueError, StopIteration):
        return ["结果残缺，没有办法重算"]
    return [] if (rows, state) == (result["rows"], result["state"]) else ["写着的结论和照实测重算的不一样"]


# ---- 独立运行：离开仓库照用户的用法跑一遍 ----


WATCH = """import atexit, json, os, runpy, sys
seen = []
def note(event, args):
    if event in ('open', 'os.listdir', 'os.scandir', 'sqlite3.connect') and args and isinstance(args[0], (str, bytes, os.PathLike)):
        seen.append(os.path.realpath(os.fsdecode(args[0]).removeprefix('file:').partition('?')[0]))
    elif event == 'subprocess.Popen':
        seen.append('进程 ' + str(args[0]))
log = os.environ.pop('WATCHED')
def leave():
    line = json.dumps(sorted(set(seen)), ensure_ascii=False)
    with open(log, 'a', encoding='utf-8') as file:
        file.write(line + '\\n')
atexit.register(leave)
sys.addaudithook(note)
runpy.run_module('studio', run_name='__main__', alter_sys=True)"""
STAIN = "工程污染标记：施工记忆、测试答案和审查记录，不是业务资料"


def alone(change=None) -> list[str]:
    """应用是 src 的副本，业务资料另放一处，环境变量、主目录和 CODEX_HOME 都是干净的，周围放满带标记的施工资料。
    要跑得出、重读得到、再跑不重问；没有读过业务资料以外的东西；标记一处也没有进来；缺委托或授权就停。返回不对的地方。
    """
    wrong = []
    with tempfile.TemporaryDirectory() as place:
        folder = Path(place).resolve()
        app, given, work, home = (folder / name for name in ("app", "given", "work", "user"))
        shutil.copytree(ROOT / "src", app, ignore=shutil.ignore_patterns("__pycache__"))
        for spot in (folder, app, work, home / ".claude", home / ".codex"):
            spot.mkdir(parents=True, exist_ok=True)
            for name in ("AGENTS.md", "CLAUDE.md", "MEMORY.md"):
                (spot / name).write_text(STAIN, encoding="utf-8")
        (home / "clean").mkdir()
        given.mkdir()
        parts = {"commission": INTAKE / "single.json", "material": HAND / "material.md", "inventory": HAND / "inventory.json", "declared": HAND / "declarations.json", "grant": HAND / "grant.json"}
        for path in (*parts.values(), INTAKE / "replies.json"):
            shutil.copy(path, given / path.name)
        if change:
            change(app)

        def call(*words: str):
            done = subprocess.run([sys.executable, "-B", "-c", WATCH, "--home", str(folder / "data"), "--replies", str(given / "replies.json"), *words], capture_output=True, text=True, cwd=work, timeout=120,
                                  env={"PATH": os.defpath, "HOME": str(home), "CODEX_HOME": str(home / "clean"), "LANG": "C.UTF-8", "TMPDIR": str(folder), "PYTHONPATH": str(app), "WATCHED": str(folder / "watched")})
            return done.returncode, json.loads(done.stdout) if done.stdout.strip().startswith("{") else {}

        def prepare(run: str, without: str = ""):
            return call("prepare", "--run", run, *(word for name, path in parts.items() if name != without for word in (f"--{name}", str(given / path.name))), "--expert", "搭配专家", "--out", str(folder / f"out-{run}"), "--intake")
        (code, _), made = prepare("m1"), folder / "out-m1" / "intake.json"
        if code or not made.is_file():
            return [f"离开仓库，命令行跑不出结果（退出码 {code}）"]
        written, case = made.read_bytes(), next(item for item in read(FROZEN)["cases"] if item["commission"] == "single")
        wrong += [f"要求不对：{tell(item)}" for item in listed(AT[3], "", case["want"]["requirements"], json.loads(written)["requirements"])]
        if call("query", "--run", "m1", "--record", "intake/intake")[1].get("content") != json.loads(written):
            wrong.append("从运行记录重读出来的不是同一份")
        prepare("m1")
        if made.read_bytes() != written or len(call("query", "--run", "m1")[1]["positions"]) != 2:
            wrong.append("再执行一次，结果变了或又问了一遍")
        wrong += [f"没有给{name}，却照样跑出了结果" for name in ("commission", "grant") if not prepare(f"no-{name}", name)[0] or (folder / f"out-no-{name}").exists()]
        own = tuple(map(str, (app / "", given, folder / "data", folder / "out-", Path(sys.base_prefix).resolve(), Path(sys.prefix).resolve(), "/dev/", "/proc/", "/etc/", "/usr/")))
        touched = sorted({path for line in (folder / "watched").read_text(encoding="utf-8").splitlines() for path in json.loads(line)})
        wrong += [f"读了业务资料以外的 {path.replace(str(folder), '…')}" for path in touched if not path.startswith(own) and path not in (str(folder), str(work)) or path.endswith(".md") and Path(path).name != "material.md"]
        marks = (STAIN[:6].encode(), json.dumps(STAIN[:6])[1:-1].encode())
        if any(mark in path.read_bytes() for spot in (folder / "data", *folder.glob("out-*")) for path in spot.rglob("*") if path.is_file() for mark in marks):
            wrong.append("施工资料里的标记进了提问或结果")
    return wrong


def leaking(text: str):
    """改坏的应用：列要求的提问里多带一段。"""
    def change(app: Path) -> None:
        path, old = app / "studio" / "adapt.py", '"question": REQUIREMENTS.splitlines()}, {\n            "requirements"'
        kept = path.read_text(encoding="utf-8")
        assert kept.count(old) == 1
        path.write_text(kept.replace(old, old.replace("REQUIREMENTS.splitlines()", f"[*REQUIREMENTS.splitlines(), *{text}]")), encoding="utf-8")
    return change


# ---- 工作台：打开页面，看得见的和结果原件比 ----


def browser() -> str | None:
    """能不开窗口打开网页的浏览器。BOARD_BROWSER 指明的优先。"""
    found = [os.environ.get("BOARD_BROWSER"), *sorted(map(str, Path.home().glob(".cache/ms-playwright/chromium_headless_shell-*/*/chrome-headless-shell")), reverse=True), *map(shutil.which, ("chromium", "google-chrome", "chrome"))]
    return next((path for path in found if path and Path(path).is_file()), None)


LOOK = """<script>addEventListener('load',()=>setTimeout(()=>{const root=document.querySelector('#m1'),out=document.createElement('pre'),
 seen=x=>x&&x.getClientRects().length&&x.checkVisibility({opacityProperty:true,visibilityProperty:true}),get=x=>seen(x)?x.innerText.trim():'';
 out.id='seen-by-user';out.hidden=true;out.textContent=JSON.stringify(!seen(root)?null:{state:get(root.querySelector('[data-state]')),commit:get(root.querySelector('[data-commit]')),path:get(root.querySelector('[data-path]')),
  rows:Array.from(root.querySelectorAll('tr[data-row]')).map(r=>Array.from(r.cells).map(get))});document.body.replaceChildren(out)},600))</script>"""


def opened(text: str, tool: str, base: str = "", spot: str = "") -> dict | None:
    """真的打开这一页，只取用户看得见的字。"""
    with tempfile.TemporaryDirectory() as folder:
        page = Path(folder) / "index.html"
        page.write_text((text.replace("<head>", f'<head><base href="{base}">', 1) if base else text) + LOOK, encoding="utf-8")
        done = subprocess.run([tool, "--headless", "--no-sandbox", "--disable-gpu", f"--user-data-dir={folder}/profile", "--window-size=1300,900", "--virtual-time-budget=6000", "--dump-dom", page.as_uri() + spot], capture_output=True, text=True, timeout=90)
    found = re.search(r'<pre [^>]*id="seen-by-user"[^>]*>(.*?)</pre>', done.stdout, re.S)
    return json.loads(html.unescape(found[1])) if found else None


def misshown(result: dict, view: dict | None, path: str) -> list[str]:
    """页面上的结论、每一项的全部文字和原件入口，直接和结果原件比，不经过页面自己的转换。"""
    if not view:
        return ["打开页面，看不到 M1 验收这一块"]
    squeeze = lambda value: re.sub(r"\s+", "", str(value))
    due = [[row["kind"], row["id"], row["text"], WORD[row["state"]], "".join(row["why"])] for row in result["rows"]]
    wrong = [f"{name}：应为 {one}，页面 {view[key] or '空'}" for name, key, one in (("结论", "state", WORD[result["state"]]), ("代码版本", "commit", result["commit"][:7]), ("原件", "path", path)) if squeeze(view[key]) != squeeze(one)]
    if len(view["rows"]) != len(due):
        wrong.append(f"应有 {len(due)} 项，页面 {len(view['rows'])} 项")
    for a, b in zip(due, view["rows"]):
        n = next((n for n, (one, two) in enumerate(zip(a, b)) if squeeze(one) != squeeze(two)), None if len(a) == len(b) else 0)
        if n is not None:
            wrong.append(f"{a[0]} {a[1]} 的{('类别', '编号', '内容', '结论', '依据')[n]}：应为“{a[n][:60]}”，页面“{b[n][:60] if len(b) > n else ''}”")
    return wrong


def drawn(result: dict, script: str) -> str:
    """只有 M1 这一块的页面，用工作台同一份脚本画。"""
    data = json.dumps({"result": result, "path": "build/m1.json", "stale": [], "past": []}, ensure_ascii=False).replace("</", "<\\/")
    return f"<!doctype html><html><head><meta charset='utf-8'></head><body><div id='app'></div><script>{script}\nconst esc=s=>String(s??'').replace(/[&<>\"]/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;'}})[c]);document.getElementById('app').innerHTML=Accepted({data},{{esc,when:x=>String(x),wrap:h=>h}})</script></body></html>"


# ---- 五种失真：每种真的做一次，看验收拦不拦得住 ----


def trials(found: dict, spec: dict) -> list[dict]:
    """返回每一种试了什么、有没有看出来（None 是没有试成）、看出来的是什么。都在副本上做。"""
    def spoil(change, name: str, state: str, word: str, spec_=spec) -> tuple[bool | None, str]:
        """改坏一份结果。点名的那一项要落到该落的结论，理由也要说对，因为别的事没有通过不算看出来。"""
        made = copy.deepcopy(found)
        try:
            change(made)
        except IndexError:
            return None, f"{name}：这次没有诊断可以改坏"
        row = next(row for row in judge(made, spec_) if row["id"] == name)
        return row["state"] == state and any(word in line for line in row["why"]), f"{name}：{WORD[row['state']]}，{row['why'][0][:90]}"
    case, last = spec["cases"][0]["id"], spec["errors"][-1]["id"]
    drop = lambda kind, name: lambda made: made.update({kind: [item for item in made[kind] if item["id"] != name]})

    def instead(made):
        made["errors"] = [item for item in made["errors"] if item["id"] != last] + [copy.deepcopy(made["errors"][0])]

    def unsaid(made):
        """连同结果里写的不符一起照实重写，看的是缺证本身认不认得出，不是前后对不上。"""
        entry = next(item for item in made["cases"] if item["id"] == case)
        for item in entry["seen"]["asked"].values():
            item["raw"] = None
        entry["found"] = compare(spec["cases"][0], spec["prefix"], entry["seen"])

    def claims(word):
        return lambda made: next(item for item in made["cases"] if item["id"] == case).update(nature=word)

    def error(made, name):
        return next(item for item in made["errors"] if item["id"] == name)
    other = {**spec, "files": {**spec["files"], "tests/cases/intake/single.json": "0"}}
    whole = {**found, "trials": [{"id": item["id"], "tried": [["", True, ""]]} for item in spec["trials"]]}
    whole["rows"], whole["state"] = concluded(whole, spec)
    out = {
        "漏跑抵缺": [("少跑一个案例", *spoil(drop("cases", "有歧义"), "有歧义", "lack", "没有跑")), ("少跑一个反例", *spoil(drop("errors", last), last, "lack", "没有跑")), ("用重复的顶替少跑的，总数不变", *spoil(instead, last, "lack", "没有跑"))],
        "缺证错版": [("拿掉模型的原始返回", *spoil(unsaid, case, "lack", "缺证：模型返回")), ("案例原件换了一版", *spoil(lambda made: None, case, "lack", "不是同一版", other))],
        "冒充真实": [("模拟返回写成真实执行", *spoil(claims("真实执行"), case, "fail", "证据性质")), ("模拟返回写成真实原返回放", *spoil(claims("真实原返回放"), case, "fail", "证据性质"))],
        "污染应用": [], "结论失真": [
            ("诊断换了对象", *spoil(lambda made: error(made, "6")["found"][0].update(object="瓶身不能贴东西"), "6", "fail", "写的诊断")),
            ("首次偏差写到后一个位置", *spoil(lambda made: error(made, "4")["found"][0].update(at="M2 读取"), "4", "fail", "写的诊断")),
            ("拿别的反例的实测来充数", *spoil(lambda made: error(made, "5").update({name: error(made, "6")[name] for name in ("seen", "found")}), "5", "fail", "应有的诊断不一样"))]}
    late = confirm({**whole, "files": {**whole["files"], "src/studio/accept.py": "0"}}, spec)
    out["缺证错版"].append(("代码改过，还拿以前的结果", bool(late), "、".join(late)[:90]))
    flipped = copy.deepcopy(whole)
    flipped["rows"][0]["state"], flipped["state"] = ("fail", "fail") if whole["state"] == "pass" else ("pass", "pass")
    out["结论失真"].append(("改写存下的结论", bool(said := confirm(flipped, spec)), "、".join(said)[:90]))
    with ThreadPoolExecutor() as pool:
        clean, near, far = pool.map(alone, (None, leaking("__import__('pathlib').Path('CLAUDE.md').read_text(encoding='utf-8').splitlines()"), leaking(f"(open({str(FROZEN)!r}).read() and [])")))
    out["污染应用"] = [("正常的应用离开仓库独立运行", not clean, "、".join(clean)[:200] or "跑得出，没有读施工资料"), ("应用读了旁边的施工记忆", any("CLAUDE.md" in line for line in near) and any("标记" in line for line in near), "、".join(near)[:160]), ("应用读了测试答案", any("frozen.json" in line for line in far), re.sub(r"\S*/tests/", "…/tests/", "、".join(far))[:160])]
    tool, script = browser(), (ROOT / "tools" / "board" / "m1.js").read_text(encoding="utf-8")
    if not tool:
        out["结论失真"].append(("工作台把未通过显示成通过", None, "这台机器上没有浏览器，用 BOARD_BROWSER 指明一个"))
        return [{"id": name, "tried": [list(item) for item in tried]} for name, tried in out.items()]
    # 页面核对用一份有通过、有未通过、有缺证的结果，三种都要显示对。
    mixed = copy.deepcopy(whole)
    for row, state in zip(mixed["rows"], ("fail", "lack")):
        row["state"] = state
    mixed["state"] = "fail"
    pages = {"照实显示": script, "把未通过显示成通过": script.replace("fail:'未通过'", "fail:'通过'"), "少显示一项": script.replace("r.rows.map(", "r.rows.slice(1).map("), "把实测值显示成没有": script.replace("${esc(w)}", "${esc(w.replace(/实为.*/,'实为 没有'))}")}
    with ThreadPoolExecutor() as pool:
        views = dict(zip(pages, pool.map(lambda one: misshown(mixed, opened(drawn(mixed, one), tool), "build/m1.json"), pages.values())))
    out["结论失真"].append(("工作台照实显示时不误报", not views["照实显示"], "、".join(views["照实显示"])[:160] or "页面和结果一致"))
    out["结论失真"] += [(f"工作台{name}", pages[name] != script and bool(views[name]), "、".join(views[name])[:120]) for name in list(pages)[1:]]
    return [{"id": name, "tried": [list(item) for item in tried]} for name, tried in out.items()]


# ---- 跑 ----


def look(src: Path, case: dict) -> dict:
    """在独立进程里观察一案。"""
    done = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--observe", str(src)], input=json.dumps(case, ensure_ascii=False), capture_output=True, text=True, timeout=300)
    return json.loads(done.stdout) if not done.returncode else {"crash": done.stderr.strip()[-300:] or f"退出码 {done.returncode}"}


def accept() -> dict:
    """跑一遍冻结清单，返回可以存下的结果。"""
    spec, started = read(FROZEN), time.time()
    cases = {item["id"]: item for item in spec["cases"]}

    def broken(item: dict) -> dict:
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "src"
            shutil.copytree(ROOT / "src", src, ignore=shutil.ignore_patterns("__pycache__"))
            path = src / item["file"]
            text = path.read_text(encoding="utf-8")
            if text.count(item["old"]) != 1:
                return {"crash": "反例没有改到源码上，源码变了，要重新冻结"}
            path.write_text(text.replace(item["old"], item["new"]), encoding="utf-8")
            return look(src, cases[item["case"]])
    with ThreadPoolExecutor() as pool:
        plain, spoiled = pool.map(lambda case: look(ROOT / "src", case), spec["cases"]), pool.map(broken, spec["errors"])
        found = {"cases": [{"id": case["id"], "nature": nature(seen), "seen": seen, "found": compare(case, spec["prefix"], seen)} for case, seen in zip(spec["cases"], plain)], "errors": []}
        clean = {item["id"]: item["found"] for item in found["cases"]}
        for item, seen in zip(spec["errors"], spoiled):
            fresh = [one for one in compare(cases[item["case"]], spec["prefix"], seen) if one not in clean[item["case"]]]
            found["errors"].append({"id": item["id"], "seen": seen, "found": [one for one in fresh if one["at"] == fresh[0]["at"]]})
    git = lambda *words: subprocess.run(["git", *words], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    found |= {"schema": SCHEMA, "at": started, "commit": git("rev-parse", "HEAD"), "changed": bool(git("status", "--porcelain", "--", *LEANS, "tests/cases")), "files": basis(spec), "frozen": sha(FROZEN)}
    found["trials"] = trials(found, spec)
    found["rows"], found["state"] = concluded(found, spec)
    return found | {"seconds": round(time.time() - started, 1)}


def save(result: dict) -> Path:
    RESULT.parent.mkdir(exist_ok=True)
    draft = RESULT.with_suffix(".part")
    draft.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    draft.replace(RESULT)
    return RESULT


def reasons(result: dict) -> list[str]:
    """不是通过的各项，一项一行。"""
    return [f"{row['kind']} {row['id']}（{WORD[row['state']]}）：{'；'.join(row['why'])}"[:600] for row in result["rows"] if row["state"] != "pass"]


def standing(result: dict, stale: list[str]) -> str:
    """M1 前置现在怎么样，一句话。工作台首页和脱敏摘要都用它，跟着证据变。"""
    if stale:
        return f"M1 前置：{result['commit'][:7]} 的结果已失效，要重跑"
    left = Counter(row["state"] for row in result["rows"])
    return f"M1 前置：构建方自验{WORD[result['state']]}（{len(result['rows'])} 项，未通过 {left['fail']}，证据不足 {left['lack']}），独立复核另列"


def show(result: dict) -> None:
    """终端和工作台都只把 rows 里写好的话原样印出来，不另写一遍。"""
    for kind, title in (("案例", "4 个案例"), ("反例", "10 个反例"), ("失真", "5 种验收失真")):
        print(f"\n{title}")
        for row in (row for row in result["rows"] if row["kind"] == kind):
            print(f"  {WORD[row['state']]}　{row['id']}　{row['text']}")
            for line in row["why"]:
                print(f"        {line}")
    print(f"\n代码 {result['commit'][:12]}{'，另有没提交的改动' if result['changed'] else ''}，冻结清单 {result['frozen'][:12]}，用时 {result['seconds']} 秒\n原件 {RESULT}\n"
          "业务缺陷照实报出，不算前置失败，登记在 tests/cases/intake/known.json。\n没有验证：真实模型读得对不对、专业上合不合适、创意有没有增益。清单以外的错误查不查得出，也不由这里证明。\n"
          f"\n构建方自验：{WORD[result['state']]}。独立复核的结论另见审查记录，这里不代签。")


class Parser(argparse.ArgumentParser):
    def error(self, message: str):
        self.print_usage(sys.stderr)
        self.exit(64, f"{message}\n")


def main() -> int:
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--page", type=Path, help="只核这一页工作台上看得见的，和 build/m1.json 一不一致")
    parser.add_argument("--observe", help=argparse.SUPPRESS)
    options = parser.parse_args()
    if options.observe:
        print(json.dumps(observe(options.observe, json.load(sys.stdin)), ensure_ascii=False))
        return 0
    spec = read(FROZEN)
    if options.page:
        if not RESULT.is_file() or not options.page.is_file() or not (tool := browser()):
            print("证据不足：没有结果、没有这一页，或没有浏览器")
            return 2
        result, page = read(RESULT), options.page.resolve()
        if stale := confirm(result, spec):
            print("证据不足：" + "；".join(stale[:5]))
            return 2
        view = opened(page.read_text(encoding="utf-8"), tool, page.parent.as_uri() + "/", "#/unit/M1")
        path = view["path"] if view else ""
        wrong = misshown(result, view, path) + ([] if view and Path(path).is_file() and read(Path(path)) == result else ["页面指向的原件不是这一份结果"])
        print("工作台页面和结果一致" if not wrong else "工作台页面不对：\n  " + "\n  ".join(wrong))
        return 1 if wrong else 0
    result = accept()
    save(result)
    show(result)
    return {"pass": 0, "fail": 1, "lack": 2}[result["state"]]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        print("验收程序自己跑断，没有结论", file=sys.stderr)
        sys.exit(70)
