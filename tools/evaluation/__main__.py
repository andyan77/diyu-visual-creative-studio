"""只向本机标准输出给出可追溯的离线结果。输入须为已获准的静止运行目录。"""
import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from contracts.codec import digest, parse
from contracts.search import Commission, Matrix
from studio.intake import attach
from evaluation.measures import choices, unit_cost
from evaluation.rounds import replay
from evaluation.snapshot import Snapshot, continuation, costs, endpoint, read_run
from evaluation.replay import consumers


def project_cost(db, project, operator):
    """截止账本快照。累计按请求实结，未知占用单列。历史清单不相加。"""
    runs = {}
    for run, opened in db.execute("SELECT run_id,opened_at FROM runs WHERE project=? AND operator=? ORDER BY opened_at",
                                  (project, operator)):
        rows = db.execute("SELECT request_id,state,attempts,settled,metered,hold FROM requests WHERE run_id=?", (run,)).fetchall()
        events = db.execute("SELECT kind,at FROM events WHERE run_id=?", (run,)).fetchall()
        counted = Counter(requests=len(rows))
        for rid, state, attempts, settled, metered, hold in rows:
            counted.update(json.loads(settled or "{}"))
            counted["attempts"] += attempts
            counted["tokens"] += json.loads(metered or "{}").get("total_tokens", 0)
        runs[run] = dict(actual=counted, opened=opened, last=max((x[1] for x in events), default=opened),
                         unresolved={rid: json.loads(hold) for rid, _, _, s, _, hold in rows if s is None},
                         events=Counter(x[0] for x in events))
    return {"runs": runs, "actual": sum((v["actual"] for v in runs.values()), Counter()),
            "cutoff": max(v["last"] for v in runs.values())}


def increment(db, view, row):
    """历史只排除确证已交同一来源的选择。专业判异待证，不能以新编号认新增。"""
    earlier = db.execute("""SELECT r.ref FROM records r JOIN runs a USING(run_id)
        JOIN runs b ON b.run_id=? AND b.operator=a.operator AND a.project=b.project
        WHERE a.opened_at < b.opened_at AND r.kind=?""",
        (view.run, "rehearsal-delivery" if row["rehearsal"] else "delivery"))
    past, sources, missing = set(), set(), []
    for ref, in earlier:
        report = view.store.json(ref)
        if not report:
            missing.append(ref)
            continue
        for item in report["list"] + report["not_listed"]:
            source = (item["raw_ref"], item["index"])
            sources.add(source)
        past.update((i["raw_ref"], i["index"]) for i in report["list"])
    members = {k: tuple(v["source"]) for k, v in row["members"].items()}
    delivered = set(row["verified"])
    uncertain = set(row["scopes"]["delivered"]["members"]) - delivered
    new = {n: members[n] for n in sorted(delivered) if members[n] not in past}
    bounds = choices({members[n]: None for n in delivered | uncertain}, {}, history=past)
    spent = Counter()
    for cost in (row["costs"], row.get("preparation", {}).get("cost", {})):
        spent.update(cost.get("settled", {}))
        spent["tokens"] += cost.get("tokens", 0)
    return {"unverified": sorted(uncertain), "earlier_listed_sources": len(past), "unread_history": missing,
            "first_listed_in_records": list(new), "previously_unlisted": [n for n, v in new.items() if v in sources],
            "reused": sorted(delivered - new.keys()), "new_yield": bounds, "with_preparation": spent,
            "per_new": {k: unit_cost(v, bounds) for k, v in spent.items()}}


def evaluate(root, original, operator, cases, rounds=(), scratch=None, visible=None):
    path = root / "data" / "harness.sqlite3"
    if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal")):
        raise ValueError("需要静止且已合并日志的账本")
    refs = {}

    def load(p):
        data = p.read_bytes()
        refs[str(p.relative_to(root))] = sha256(data).hexdigest()
        return json.loads(data)

    commission = parse(Commission, attach(load(original), original.parent)[0])
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        result = {"reader": {p.name: sha256(p.read_bytes()).hexdigest()
                             for p in sorted(Path(__file__).parent.glob("*.py"))},
                  "ledger": sha256(path.read_bytes()).hexdigest(), "original": digest(commission), "sources": refs, "runs": {}, "continuations": {},
                  "13-2": [], "13-3": "未启动同资源实交对照", "independent_review": None,
                  "independent_professional": None, "evaluation": {"calls": 0, "images": 0}}
        views = []
        for run, version, prepared in cases:
            if any(not word or word == ".." or Path(word).name != word for word in (run, prepared)):
                raise ValueError("运行名或适配名无效")
            view = Snapshot(db, path.parent, operator, run)
            if view.case["project"] != commission.project:
                raise ValueError("项目不一致")
            views.append(view)
            report = load(root / "log" / f"{run}-deliver2.json")
            across = load(root / "log" / f"{run}-across2.json")
            row = read_run(view, report, across, commission, (visible or {}).get(run))
            row["version"] = version
            folder = root / "out" / prepared
            row["matrix_matches"] = load(folder / "matrix.json") == view.inputs["matrix"]
            if not row["parent"]:
                adapted = attach(load(folder / "commission.json"), folder)[0]
                row["commission_matches"] = parse(Commission, adapted) == parse(Commission, view.inputs["commission"])
                usage = load(folder / "usage.json")
                if usage["commission_ref"] != digest(commission):
                    raise ValueError("适配来源委托不一致")
                prepare = Snapshot(db, path.parent, operator, usage["run"])
                if prepare.case["project"] != commission.project:
                    raise ValueError("适配项目不一致")
                row["preparation"] = {"run": usage["run"], "cost": costs(prepare.case["requests"])}
                row["preparation"]["endpoint"] = {r["id"]: endpoint(path.parent, r) for r in prepare.case["requests"]}
            row["13-5"] = increment(db, view, row)
            result["runs"][run] = row
            if row["parent"] in result["runs"]:
                result["continuations"][run] = continuation(result["runs"][row["parent"]], row)
        project = result["project"] = project_cost(db, commission.project, operator)
        if scratch:
            result["consumers"] = consumers(db, views, scratch)
        # 当前约定集合按调用方最后指定的运行。累计实耗包含同项目早先失败和适配。
        last = views[-1].run
        project["scope"] = last
        project["unit"] = {k: unit_cost(v, result["runs"][last]["independent_yield"]["delivered"])
                           for k, v in project["actual"].items() if k in ("calls", "images", "tokens")}
    for folder in rounds:
        try:
            result["13-2"].append(replay(folder))
        except (ValueError, KeyError, OSError, TypeError) as error:
            result["13-2"].append({"valid": False, "signal": None, "reason": str(error)})
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("live", type=Path)
    cli.add_argument("original", type=Path)
    cli.add_argument("--operator", required=True)
    cli.add_argument("--case", nargs=3, action="append", required=True, metavar=("RUN", "COMMIT", "PREPARED"))
    cli.add_argument("--round", type=Path, action="append", default=[])
    cli.add_argument("--scratch", type=Path, help="另在私有临时副本调用 query 与 Desk，核后释放")
    args = cli.parse_args()
    print(json.dumps(evaluate(args.live.resolve(), args.original.resolve(), args.operator,
                              args.case, args.round, args.scratch), ensure_ascii=False, indent=2))
