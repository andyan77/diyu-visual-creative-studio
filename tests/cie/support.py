"""CIE 独用时的最小输入。只依赖 contracts 和 cie。"""

import itertools

from cie import plan
from contracts.codec import digest, parse
from contracts.search import Matrix, SearchSpec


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
