"""CIE 独用时的最小输入。只依赖 contracts 和 cie。"""

import itertools
import json
from pathlib import Path

from cie import plan
from contracts.codec import digest, parse
from contracts.search import Commission, Matrix, SearchSpec


def direction(name, *operators, relation=None, **extra):
    return {"id": name, "relation": relation or f"r_{name}", "operators": list(operators), **extra}


def vary(text="任务", **extra):
    return {"op": "Vary", "text": text, "scope": "整身", **extra}


def matrix(directions, defaults=(), relations=None, dimensions=None):
    names = sorted({d["relation"] for d in directions})
    return {
        "schema": "matrix/2", "matrix": "m", "revision": "1",
        "dimensions": dimensions or [{"id": f"d_{n}", "type": "open"} for n in names],
        "relations": relations or [{"id": n, "dimensions": [f"d_{n}"], "observe": f"观察 {n}"} for n in names],
        "search_directions": list(directions), "shared_defaults": list(defaults),
    }


def spec(rules, **changes):
    base = {
        "schema": "search-spec/1", "commission_ref": "c" * 64, "matrix_ref": digest(parse(Matrix, rules)),
        "project": "p", "lead": "主责", "text": "委托", "facts": [], "fixed": [], "open": [], "required": [],
        "mode": "PREPLAN", "opportunities": 2, "max_outputs": 2, "max_candidates": 12, "discovery": 0, "seed": 0,
    }
    base.update(changes)
    if "opportunities" in changes and "max_outputs" not in changes:
        base["max_outputs"] = changes["opportunities"]
    return parse(SearchSpec, base)


def solve(directions, resources, judgments=(), defaults=(), **changes):
    rules = matrix(directions, defaults)
    return plan(spec(rules, **changes), rules, {}, {"calls": 99, **resources}, judgments)


def chosen(result):
    """入选行的（方向，操作）。"""
    tasks = {task.id: task for task in result.plan.tasks}
    return {(tasks[row.task_id].direction, tasks[row.task_id].operator) for row in result.plan.rows}


permutations = itertools.permutations


def four(change=None):
    """四选三样例的规范与矩阵。change 可在绑定版本前改动矩阵。"""
    folder = Path(__file__).resolve().parent.parent / "cases" / "four-pick-three"
    commission, rules, judgments = (
        json.loads((folder / f"{name}.json").read_text(encoding="utf-8")) for name in ("commission", "matrix", "judgments")
    )
    if change:
        change(rules)
    frozen = spec(
        rules, commission_ref=digest(parse(Commission, commission)), lead=commission["lead"], text=commission["text"],
        facts=commission["facts"], fixed=commission["fixed"], open=commission["open"], opportunities=3,
    )
    return frozen, rules, judgments


def split_boundary(rules, count=10):
    """把上下分界一列等义拆成多列。"""
    rules["dimensions"] = [
        {"id": f"boundary_{i}", "type": "open", "label": f"分界线索 {i}", "same_as": "boundary"} for i in range(count)
    ] + rules["dimensions"][1:]
    rules["relations"][0]["dimensions"] = [f"boundary_{i}" for i in reversed(range(count))]
