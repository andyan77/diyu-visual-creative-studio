"""只算已提供的证据。缺失的专业结论保留 None，不用线上标签填补。"""
from itertools import combinations
from types import SimpleNamespace

from contracts.review import ABSENT, UNKNOWN, Feature, Trait
from studio import review
from cie import usable


def choices(quality, differences, history=(), limit=100000):
    """键为去重后的来源版本。history 为需判异的历史合格项，已交同版不得重复计。"""
    old = set(history)
    names = sorted(quality.keys() - old)
    def solve(possible):
        def holds(value):
            return value is True or (possible and value is None)

        def distinct(a, b):
            return holds(differences.get(tuple(sorted((a, b)))))

        allowed = [x for x in names if holds(quality[x]) and all(distinct(x, y) for y in old)]
        # 小池从大往小找，限额耗尽时不把近似值当上限。
        left = limit
        for n in range(len(allowed), 0, -1):
            for group in combinations(allowed, n):
                if left <= 0:
                    return [], n, False
                left -= 1
                if all(distinct(a, b) for a, b in combinations(group, 2)):
                    return list(group), n, True
        return [], 0, True

    sure, _, exact = solve(False)
    _, high, bounded = solve(True)
    return dict(low=len(sure), high=high, witness=sure, limited=not (exact and bounded))


def unit_cost(spent, bounds):
    low, high = bounds["low"], bounds["high"]
    return {"total": spent, "min": spent / high if high else None,
            "max": spent / low if low else None,
            "reason": "没有新增" if not high else "无可证有限上界" if not low and spent else None}


def proof(commission, matrix, report, members, broken=(), hidden=()):
    """复用 Studio 对委托原句的归组和 between，另按原比较逐对列出同组见证。
    hidden 仅用于在内存中撤去 (版本, 关系) 的图证。成员必须来自同一份清单快照。
    """
    selected = set(members)
    rows = {x["id"]: x for x in report["list"] + report["not_listed"]}
    features, verdicts = {}, {}
    for name in sorted(selected):
        row = rows.get(name, {})
        if (row.get("verdict") or {}).get("verdict") != "qualified":
            continue
        seen = row.get("observed") or {}
        traits = {k: Trait(**v) for k, v in (seen.get("effects") or {}).items() if v}
        if not seen.get("by") or not seen.get("basis"):
            continue
        features[name] = Feature(name, row["task_id"], seen.get("response", UNKNOWN), traits,
                                 seen.get("by", ""), seen.get("stand_in", False), seen.get("basis", ""))
        verdicts[name] = SimpleNamespace(verdict="qualified")
    aliases = {r.id: r.same_as or r.id for r in matrix.relations}
    available = {r.id for r in usable(matrix).relations}
    keys = {aliases.get(k, k) for r in (commission.prepared.requirements if commission.prepared else ())
            for k in r.between or ()}
    keys.update(k for f in features.values() for k in f.traits)
    pairs = {(*sorted(c["pair"]), c["relation"]): c for c in report["comparisons"]}
    for name, f in features.items():
        for k in keys:
            if k not in f.traits or k not in available or name in broken or (name, k) in hidden:
                f.traits[k] = Trait(UNKNOWN, "claimed")
    state = SimpleNamespace(features=features, verdicts=verdicts)
    yes, no = review.between(commission, matrix, state, report["complete"])
    # 独立反证只看同一对中每个必要关系的原观察和已存比较，不解析提示文字。
    groups = []
    for req in commission.prepared.requirements if commission.prepared else ():
        if req.between:
            group = {aliases.get(k, k) for k in req.between}
            for other in groups.copy():
                if group & other:
                    groups.remove(other)
                    group.update(other)
            groups.append(group)
    evidence = []
    for group in groups:
        known, possible, excluded = [], [], []
        for a, b in combinations(features, 2):
            facts = {}
            for k in sorted(group):
                x, y = features[a].traits[k], features[b].traits[k]
                check = pairs.get((a, b, k), {})
                result = "same" if x.effect == y.effect else "different"
                if (any(t.level != "confirmed" or t.effect in (UNKNOWN, ABSENT) for t in (x, y))
                        or check.get("level") != "confirmed" or check.get("result") != result):
                    result = "unknown"
                facts[k] = result
            which = excluded if "same" in facts.values() else possible if "unknown" in facts.values() else known
            which.append({"pair": [a, b], "facts": facts})
        missing = (selected - rows.keys()) | {k for k in selected & rows.keys()
                  if (rows[k].get("verdict") or {}).get("verdict") == "qualified" and k not in features}
        status = "confirmed" if known else "unknown" if possible or missing else "absent"
        evidence.append(dict(keys=sorted(group), status=status, witnesses=known, unknown=possible, excluded=excluded))
    return {"members": sorted(selected), "warnings": review.unlisted_proof(report, selected),
            "joint": evidence, "studio_between": yes, "studio_gaps": no}


def signal(rows):
    """冻结的文字对照。分不出不算任何一方赢。只对主类未知作上下界。"""
    if len(rows) != 6:
        return {"valid": False, "signal": None}
    wins = [x["best"] for x in rows]
    best = wins.count("c") >= wins.count("b")

    def test(left, right):
        diff = [r["c"][left] - r["b"][right] for r in rows]
        up, down = sum(x > 0 for x in diff), sum(x < 0 for x in diff)
        return dict(delta=diff, total=sum(diff), up=up, down=down, equal=6-up-down,
                    passes=sum(diff) > 0 and up >= 4 and down <= 1 and best)
    point, low, high = test(0, 0), test(0, 1), test(1, 0)
    return dict(valid=True, totals={a: sum(x[a][0] for x in rows) for a in "cba"},
                wins={a: wins.count(a) for a in ("c", "b", "?")}, best_ok=best,
                point=point, adverse=low, favorable=high, can_flip=low["passes"] != high["passes"],
                signal=point["passes"] and low["passes"])


def retention(required, selected, substitutes, mistaken=()):
    """一项用途内按事先标记的双向替代核对。mistaken 仅接受另有原证的错误决定。"""
    kept = set(selected)
    result = {}
    for name in required:
        pairs = [(substitutes.get((name, other)), substitutes.get((other, name))) for other in kept]
        if name in kept:
            result[name] = "retained"
        elif (True, True) in pairs:
            result[name] = "substituted"
        elif any(False not in pair for pair in pairs):
            result[name] = "unknown"
        else:
            result[name] = "loss" if name in mistaken else "not_selected"
    return result
