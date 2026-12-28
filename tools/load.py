"""量一个人在本机用时，程序自己要花多少时间和内存，出故障后多久恢复、有没有重复派发。不调用真实模型，不联网。

用法：先运行 tools/check.py 构建，再执行 python tools/load.py [--rounds 每种故障几轮] [--history 先存几次旧运行] [--out 结果.json]
每一步都是一条真实的命令，单独一个进程。图片按真实出图的大小现画（约 2 MB），执行端立即返回，所以量到的都是本地开销。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent.parent
PATHS = os.pathsep.join(str(ROOT / "build" / f"{name}.zip") for name in ("contracts", "cie", "harness", "studio"))
LEAD, EFFECTS, RELATIONS = "主责", ("a", "b", "c", "d"), ("outline", "focus", "place", "pose")
OPERATORS = ("Vary", "Invert", "Reframe", "Recombine")
VIEWS = (("full", "全身"), ("detail", "细节"))
# 名称、矩阵里有几种做法、做几版、每版几张图。峰值是一次委托允许的最多备选。
SIZES = (("典型", 4, 4, 1), ("峰值", 16, 12, 2))


def picture(path: Path, seed: int) -> None:
    """1024×1536 的 PNG，内容不同，大小与真实出图相近。"""
    source, width, height = random.Random(seed), 1024, 1536
    low = bytes(value & 15 for value in range(256))
    raw = b"".join(b"\0" + source.randbytes(width * 3).translate(low) for _ in range(height))

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b""))


class Case:
    """一份委托：矩阵有 ways 种做法，选 chances 种各做一版方案，每版 views 张图。"""

    def __init__(self, folder: Path, name: str, ways: int, chances: int, views: int, timeout_s: int = 60, project: str = "load", **limits):
        self.folder, self.name, self.ways, self.chances, self.views = folder / name, name, ways, chances, VIEWS[:views]
        self.folder.mkdir(parents=True)
        shown = [key for key, _ in self.views]
        self.write("matrix", {
            "schema": "matrix/2", "matrix": "load", "revision": "1",
            "dimensions": [{"id": f"d_{key}", "type": "open"} for key in RELATIONS],
            "views": [{"id": key, "label": label, "text": f"{label}看得清"} for key, label in self.views],
            "relations": [{"id": key, "dimensions": [f"d_{key}"], "observe": f"观察 {key}", "views": shown,
                           "effects": [{"id": effect, "text": f"{key} 的 {effect} 类作用"} for effect in EFFECTS]} for key in RELATIONS],
            "search_directions": [
                {"id": f"s{n}", "relation": RELATIONS[n % 4], "operators": [{"op": OPERATORS[n // 4], "text": f"第{n:02}种做法", "scope": "整幅"}]}
                for n in range(ways)],
            "delivery_directions": [{"id": f"by_{key}", "level": "L2", "relations": [key], "label": key} for key in RELATIONS]})
        self.write("commission", {
            "schema": "commission/1", "id": name, "version": "1", "project": project, "lead": LEAD, "text": f"负载样例 {name}",
            "facts": [], "fixed": [{"id": "goods", "text": "商品不变"}], "open": ["画面"], "opportunities": chances, "max_candidates": ways, "discovery": 0})
        self.write("grant", {
            "schema": "grant/1", "id": f"g-{name}", "operator": "local-user", "project": project, "uses": ["ideation", "preview", "review"],
            "limits": {"calls": 200, "images": 1000, **limits}, "concurrency": 3, "request_timeout_s": timeout_s, "reconcile_s": 60, "valid_s": 86400})
        self.write("replies", {f"第{n:02}种做法": [{
            "proposal": f"{name} 的方案{n:02}", "key_relations": ["关系"], "conditions": []}] for n in range(ways)})

    def write(self, name: str, content) -> None:
        (self.folder / f"{name}.json").write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")

    def draw(self, pool: list[Path]) -> None:
        self.write("pictures", {
            f"的方案{n:02} & 视图：{label}看得清": [str(pool[(n * len(self.views) + at) % len(pool)])]
            for n in range(self.ways) for at, (_, label) in enumerate(self.views)})

    def fake(self) -> list[str]:
        return ["--replies", str(self.folder / "replies.json"), "--pictures", str(self.folder / "pictures.json")]

    def inputs(self) -> list[str]:
        return [part for name in ("commission", "matrix", "grant") for part in (f"--{name}", str(self.folder / f"{name}.json"))]

    def reviews(self, asked: dict) -> list[str]:
        """按问题给出替代判断：第 n 案在三项关系上各属哪一类，由 n 决定，有同类也有不同类。"""
        works = {item["id"]: int(re.search(r"方案(\d+)", item["proposal"])[1]) for item in asked["candidates"]}
        found = {"schema": "reviews/1", "viewings": [], "observations": [], "appraisals": [], "interchanges": [], "rankings": []}
        for question in asked["needs"]:
            base = {"question_id": question["question_id"], "by": question["answer_by"], "stand_in": True}
            kind, number = question["kind"], works.get(question["subject"], 0)
            if kind == "viewing":
                found["viewings"].append({**base, "goods": "商品", "seen": {key: "看清了" for key in RELATIONS}})
            elif kind == "observation":
                effects = {key: EFFECTS[(number + at * (number // 4)) % 4] for at, key in enumerate(RELATIONS)}
                found["observations"].append({**base, "response": "full", "effects": effects, "basis": "看图"})
            elif kind == "appraisal":
                found["appraisals"].append({**base, "verdict": "qualified", "basis": "成立"})
            elif kind == "interchange":
                found["interchanges"].append({**base, "answer": "rejected", "basis": "不同"})
            else:
                names = sorted(set(re.findall(r"C-[0-9a-f]{16}", question["text"])))
                found["rankings"].append({**base, "order": [[name] for name in names], "reasons": {name: "理由" for name in names}})
        self.write("reviews", found)
        return ["--reviews", str(self.folder / "reviews.json")]


class Bench:
    def __init__(self, home: Path):
        self.home, self.steps, self.kind = home, [], None

    def start(self, *options: str, **more) -> subprocess.Popen:
        return subprocess.Popen(
            [sys.executable, "-B", "-m", "studio", "--home", str(self.home), *options], cwd=self.home.parent, env={**os.environ, "PYTHONPATH": PATHS},
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, **more)

    def finish(self, process: subprocess.Popen, began: float) -> tuple[dict, dict]:
        told = process.stdout.read()
        _, status, used = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
        process.stdout.close()
        cost = {"s": round(time.monotonic() - began, 3), "cpu_s": round(used.ru_utime + used.ru_stime, 3), "rss_mb": round(used.ru_maxrss / 1024)}
        return (json.loads(told) if told.strip() else {}), cost

    def run(self, step: str, *options: str) -> tuple[dict, dict]:
        began = time.monotonic()
        result, cost = self.finish(self.start(*options), began)
        self.steps.append({"step": step, **cost, "status": result.get("status")})
        return result, cost

    def deliver(self, case: Case, run: str) -> tuple[dict, int]:
        """一轮一轮作答，直到得到清单。返回清单和一共答了几条。"""
        done, _ = self.run("deliver 提问", "deliver", "--run", run)
        answered = 0
        while done["status"] == "NEEDS":
            answered += len(done["needs"])
            done, _ = self.run("deliver 收判断", "deliver", "--run", run, *case.reviews(done))
        assert done["status"] == "OK", done
        return done, answered

    def received(self) -> list[int]:
        """执行端对每笔请求实际收到几次。"""
        return [len(json.loads(path.read_text(encoding="utf-8"))["received"]) for path in (self.home / "controlled").glob("R-*.json")]


def normal(bench: Bench, case: Case) -> dict:
    """从委托走到清单、网页选定、接续，再查一遍。"""
    at, sent = len(bench.steps), len(bench.received())
    done, _ = bench.run("run", *case.fake(), "run", "--run", case.name, *case.inputs(), "--rehearse")
    assert done["complete"], done
    listed, answered = bench.deliver(case, case.name)
    began = time.monotonic()
    page = subprocess.Popen(
        [sys.executable, "-B", "-m", "studio", "--home", str(bench.home), "desk", "--run", case.name], env={**os.environ, "PYTHONPATH": PATHS},
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    url = page.stderr.readline().rsplit("：", 1)[1].strip()
    with urllib.request.urlopen(url + "state", timeout=60) as answer:
        state = json.load(answer)
    opened = time.monotonic() - began
    began = time.monotonic()
    body = json.dumps({"delivery": state["delivery"], "candidate": state["listed"][0], "chosen": True}).encode()
    urllib.request.urlopen(urllib.request.Request(url + "choose", body, {"Content-Type": "application/json"}), timeout=60).close()
    bench.steps += [{"step": "网页打开", "s": round(opened, 3)}, {"step": "网页选定", "s": round(time.monotonic() - began, 3)}]
    page.send_signal(signal.SIGINT)
    page.communicate()
    again, _ = bench.run("deliver 再开", "deliver", "--run", case.name)
    assert [item["candidate"] for item in again["choices"]] == [state["listed"][0]]
    for name in ("query", "shelf", "trace"):
        bench.run(name, name, "--run", case.name)
    more, _ = bench.run("extend", *case.fake(), "extend", "--run", f"{case.name}-next", "--from", case.name, "--grant", str(case.folder / "grant.json"))
    assert more["complete"], more
    steps = bench.steps[at:]
    return {
        "备选做法": case.ways, "方案": len(listed["list"]) + len(listed["not_listed"]), "图": case.chances * len(case.views), "判断": answered,
        "请求": len(bench.received()) - sent, "最多收到几次": max(bench.received()),
        "全程本地": round(sum(item["s"] for item in steps), 2), "首份清单": round(sum(item["s"] for item in steps[:next(
            n for n, item in enumerate(steps) if item["step"] == "网页打开")]), 2),
        "每步": {name: max(item["s"] for item in steps if item["step"] == name) for name in dict.fromkeys(item["step"] for item in steps)},
        "内存MB": max(item.get("rss_mb", 0) for item in steps)}


def broken(folder: Path, rounds: int, pool: list[Path]) -> dict:
    """每种故障各来几轮：先出故障，再执行一次 resume。每轮用新的数据目录。"""
    found, count = {}, threading.Lock()

    def attempt(kind: str, number: int, act, expect: str) -> None:
        home = folder / f"fault-{kind}-{number}" / "data"
        home.parent.mkdir()
        # 正好够做完是 8 次。照提示再做的也算次数，所以只有争额度的一种不留余地。
        bench, case = Bench(home), Case(home.parent, "case", 4, 4, 1, timeout_s=2 if kind == "迟到结果" else 60, calls=8 if kind == "争最后额度" else 16)
        case.draw(pool)
        bench.kind = kind
        cost, state = act(bench, case)
        times, item = bench.received(), found[kind]
        with count:
            item["轮数"] += 1
            item["符合预期"] += bool(state)
            item["恢复s"].append(round(cost, 2))
            item["请求"] += len(times)
            item["重复收下"] += sum(many > 1 for many in times)
        shutil.rmtree(home.parent)

    def start(bench, case, *fault):
        return bench.run("故障", *case.fake(), *fault, "run", "--run", "r", *case.inputs())

    def resume(bench, case):
        done, cost = bench.run("resume", *case.fake(), "resume", "--run", "r")
        return cost["s"], done

    def whole(done) -> bool:
        return done["complete"] and [item["state"] for item in done["positions"]] == ["received"] * 8

    def follow(bench, case):
        """先执行 resume，没有补齐就逐项照 next 写的去做，再执行 resume，直到补齐。返回用时和是不是真的补齐了。"""
        spent, done = resume(bench, case)
        for _ in range(4):
            told = [re.search(r"(R-[0-9a-f]+) 为前序再执行（(\w+)）", item["next"] or "") for item in done["positions"] if item["state"] != "received"]
            if whole(done) or not told or not all(told):
                break
            for one in told:
                spent += bench.run("redo", *case.fake(), "redo", "--run", "r", "--request", one[1], "--reason", one[2])[1]["s"]
            again, done = resume(bench, case)
            spent += again
        with count:
            found[bench.kind]["照提示再做"] += any(step["step"] == "redo" for step in bench.steps)
        return spent, whole(done)

    def interrupted(bench, case):
        start(bench, case, "--fault", "第01种做法=crash")
        return follow(bench, case)

    def killed(bench, case):
        """真的强行结束进程，时刻随机。"""
        process = bench.start(*case.fake(), "run", "--run", "r", *case.inputs())
        time.sleep(random.uniform(0.15, 0.6))
        process.kill()
        process.communicate()
        if not (bench.home / "harness.sqlite3").exists() or bench.run("query", "query", "--run", "r")[0].get("status") == "NOT_FOUND":
            # 还没登记就断了，提示要求用原来的输入重新执行 run。
            done, cost = start(bench, case)
            return cost["s"], whole(done)
        return follow(bench, case)

    def lost(bench, case):
        start(bench, case, "--fault", "第02种做法=lost")
        cost, done = resume(bench, case)
        return cost, whole(done)

    def late(bench, case):
        """超过单次时长仍没有返回：到时请执行端停止，之后不采用。再照提示做完。"""
        first, cost = start(bench, case, "--fault", "第03种做法=slow")
        held = [item for item in first["positions"] if item["state"] != "received"]
        stopped = len(held) == 1 and not held[0]["running"] and not held[0]["items"]
        spent, done = follow(bench, case)
        return cost["s"] + spent, stopped and done

    def twice(bench, case):
        """同一次运行同时由三个终端执行，抢着做。"""
        began = time.monotonic()
        rivals = [bench.start(*case.fake(), "run", "--run", "r", *case.inputs()) for _ in range(3)]
        done = [bench.finish(process, began) for process in rivals]
        return max(cost["s"] for _, cost in done), all(result["complete"] for result, _ in done) and len(bench.received()) == 8

    def quota(bench, case):
        """两次运行同时争同一份授权的最后几次额度，加起来不能超。"""
        began = time.monotonic()
        rivals = [bench.start(*case.fake(), "run", "--run", name, *case.inputs()) for name in ("r", "q")]
        done = [bench.finish(process, began) for process in rivals]
        return max(cost["s"] for _, cost in done), sum(bench.received()) <= 8

    kinds = (
        ("进程中断", interrupted, "照提示做能全部补齐"), ("随机强行结束", killed, "照提示做能全部补齐"), ("回执丢失", lost, "对账后全部做完"),
        ("迟到结果", late, "到时停止，只缺这一项，不占并发，照提示做能补齐"), ("三处同时执行", twice, "都得到同一结果，每笔只发一次"),
        ("争最后额度", quota, "发送总数不超过授权"))
    found |= {kind: {"轮数": 0, "符合预期": 0, "预期": expect, "恢复s": [], "请求": 0, "照提示再做": 0, "重复收下": 0} for kind, _, expect in kinds}
    with ThreadPoolExecutor(3) as crowd:
        for done in [crowd.submit(attempt, kind, number, act, expect) for number in range(rounds) for kind, act, expect in kinds]:
            done.result()
    for item in found.values():
        times = sorted(item.pop("恢复s"))
        item |= {"恢复s中位": round(median(times), 2), "恢复s最长": times[-1]}
    return found


# 承诺的指标，定在正式验收之前，硬件和版本见实施方案 3.3 节。都是本地开销，不含等模型和等人。
LOOKING = ("网页打开", "网页选定", "deliver 再开", "query", "shelf", "trace")


def judged(result: dict) -> dict[str, dict]:
    """逐条对照指标。"""
    loads = {name: item for name, item in result.items() if name.startswith(("典型", "峰值"))}

    def most(label: str, key: str) -> float:
        return max(item[key] for name, item in loads.items() if name.startswith(label))
    faults, single, sent = result["故障"], result["单独使用"], result["正常负载重复收下"]
    found = {
        "典型委托到首份清单s": (most("典型", "首份清单"), 10), "典型委托全程s": (most("典型", "全程本地"), 20),
        "峰值委托到首份清单s": (most("峰值", "首份清单"), 30), "峰值委托全程s": (most("峰值", "全程本地"), 45),
        "查看一次s": (max(item["每步"][step] for item in loads.values() for step in LOOKING), 3),
        "单个进程内存MB": (max(item["内存MB"] for item in (*loads.values(), *single.values())), 150),
        "只用 CIE 规划一次s": (single["只装 contracts、cie"]["16 种做法选 8 种，规划一次s"], 3),
        "只用 Harness 一笔中位s": (single["只装 contracts、harness"]["一笔中位s"], 1),
        "故障后恢复最长s": (max(item["恢复s最长"] for item in faults.values()), 10),
        "故障处置不符预期的轮数": (sum(item["轮数"] - item["符合预期"] for item in faults.values()), 0),
        "重复收下的请求": (sent + sum(item["重复收下"] for item in faults.values()), 0)}
    return {name: {"实测": value, "上限": limit, "达标": value <= limit} for name, (value, limit) in found.items()}


ALONE = {
    # CIE：最多备选时规划一次要多久。Harness：三路并发提交一批小任务，平均一笔要多久。都只装自己要的包。
    ("contracts", "cie"): """
import json, resource, sys, time
from cie import plan
from contracts.codec import digest, parse
from contracts.search import Matrix
rules = json.load(open(sys.argv[1] + "/matrix.json"))
spec = {"schema": "search-spec/1", "commission_ref": "c" * 64, "matrix_ref": digest(parse(Matrix, rules)), "project": "p", "lead": "主责", "text": "委托",
        "facts": [], "fixed": [], "open": [], "required": [], "mode": "PREPLAN", "opportunities": 8, "max_outputs": 8, "max_candidates": 16, "discovery": 0, "seed": 0}
began = time.monotonic()
found = plan(spec, rules, {}, {"calls": 99})
assert found.status == "OK" and len(found.plan.rows) == 8, found
print(json.dumps({"16 种做法选 8 种，规划一次s": round(time.monotonic() - began, 2), "内存MB": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024}))
""",
    ("contracts", "harness"): """
import json, resource, sys, time
from concurrent.futures import ThreadPoolExecutor
from harness import Harness
from harness.controlled import ControlledExecutor
home, many = sys.argv[1] + "/alone", 60
harness = Harness(home, "me", "p", ControlledExecutor(home + "/controlled"))
harness.open_run("r", "standalone", {"schema": "grant/1", "id": "g", "operator": "me", "project": "p", "uses": ["text_task"], "limits": {"calls": many},
                                      "concurrency": 3, "request_timeout_s": 60, "reconcile_s": 60, "valid_s": 3600})
def send(number):
    began = time.monotonic()
    done = harness.submit({"schema": "execution-task/1", "run_id": "r", "project": "p", "operator": "me", "grant_id": "g", "use": "text_task",
        "executor": "controlled", "task_id": f"t{number}", "version": "1", "slot": "s1", "segments": [{"source": "brief", "text": "写标题"}],
        "visible": ["brief"], "must_carry": ["写标题"], "returns": {"items": 1, "fields": ["title"]}})
    assert done["request"]["state"] == "received", done
    return time.monotonic() - began
began = time.monotonic()
with ThreadPoolExecutor(3) as pool:
    times = sorted(pool.map(send, range(many)))
assert all(len(entry["received"]) == 1 for entry in harness.executor.ledger().values())
print(json.dumps({"笔数": many, "每秒几笔": round(many / (time.monotonic() - began), 1), "一笔中位s": round(times[many // 2], 3), "一笔最长s": round(times[-1], 3),
                  "内存MB": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024}))
"""}


def alone(folder: Path) -> dict:
    found = {}
    for packages, script in ALONE.items():
        paths = os.pathsep.join(str(ROOT / "build" / f"{name}.zip") for name in packages)
        done = subprocess.run([sys.executable, "-B", "-c", script, str(folder)], env={**os.environ, "PYTHONPATH": paths}, capture_output=True, text=True, check=True)
        found[f"只装 {'、'.join(packages)}"] = json.loads(done.stdout)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--history", type=int, default=20)
    parser.add_argument("--faults", action="store_true", help="只量故障，用来多跑几轮")
    parser.add_argument("--out", type=Path)
    options = parser.parse_args()
    if not (ROOT / "build" / "manifest.json").exists():
        raise SystemExit("先运行 tools/check.py 构建")
    began = time.monotonic()
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        pool = [folder / f"{n}.png" for n in range(24)]
        for number, path in enumerate(pool):
            picture(path, number)
        if options.faults:
            found = broken(folder, options.rounds, pool)
            print(json.dumps(found, ensure_ascii=False, indent=2))
            return 0 if all(item["轮数"] == item["符合预期"] and not item["重复收下"] for item in found.values()) else 1
        bench = Bench(folder / "data")
        result = {
            "环境": {"处理器": next((line.split(":")[1].strip() for line in open("/proc/cpuinfo") if line.startswith("model name")), "未知"),
                   "核": os.cpu_count(), "内存GB": round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1),
                   "系统": platform.release(), "python": platform.python_version(), "每张图MB": round(pool[0].stat().st_size / 2**20, 2)},
            "版本": {key: item["digest"][:12] for key, item in json.loads((ROOT / "build" / "manifest.json").read_text())["packages"].items()}}
        for label, ways, chances, views in SIZES:
            case = Case(folder, f"{label}-空", ways, chances, views)
            case.draw(pool)
            result[f"{label}，新数据目录"] = normal(bench, case)
        result["单独使用"] = alone(case.folder)

        def older(number: int) -> None:
            case = Case(folder, f"旧-{number}", 4, 4, 1)
            case.draw(pool)
            done, _ = bench.run("旧运行", *case.fake(), "run", "--run", case.name, *case.inputs(), "--rehearse")
            assert done["complete"], done
            bench.deliver(case, case.name)
        clock = time.monotonic()
        with ThreadPoolExecutor(4) as crowd:
            list(crowd.map(older, range(options.history)))
        result["四个终端同时做典型委托"] = {"次数": options.history, "每分钟几次": round(options.history / (time.monotonic() - clock) * 60, 1)}
        for label, ways, chances, views in SIZES:
            case = Case(folder, f"{label}-满", ways, chances, views)
            case.draw(pool)
            result[f"{label}，已有 {options.history + 4} 次旧运行"] = normal(bench, case)
        result["数据目录MB"] = round(sum(path.stat().st_size for path in bench.home.rglob("*") if path.is_file()) / 2**20)
        result["正常负载重复收下"] = sum(count > 1 for count in bench.received())
        result["故障"] = broken(folder, options.rounds, pool)
    result["用时s"], result["验收"] = round(time.monotonic() - began), judged(result)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if options.out:
        options.out.write_text(text, encoding="utf-8")
    return 0 if all(item["达标"] for item in result["验收"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
