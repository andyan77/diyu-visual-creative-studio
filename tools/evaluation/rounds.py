"""从封存试验的匿名双判原件重算 3.5 D，不执行旧脚本。"""
import hashlib
import json
from collections import Counter
from pathlib import Path

from evaluation.measures import signal


def classify(first, second):
    if set(first["items"]) != set(second["items"]):
        raise ValueError("两次归类的成员不同")
    # 新类只有两次互为最大交集才能认同，平局沿用冻结时的编号顺序。
    def new(panel):
        return {c["id"]: {i for i, v in panel["items"].items() if v["class"] == c["id"]}
                for c in panel["new"]}

    def closest(ids, groups):
        return max((k for k in groups if ids & groups[k]), key=lambda k: (len(ids & groups[k]), k), default=None)

    left, right = new(first), new(second)
    classes, unknown = {}, Counter()
    for key, a in first["items"].items():
        b = second["items"][key]
        x, y = a["class"], b["class"]
        agreed = (x == y and x != "unknown" and x not in left and x not in right)
        if x in left and y in right:
            agreed = closest(left[x], right) == y and closest(right[y], left) == x
        if a["qualified"] == b["qualified"] == "no":
            continue
        ok = a["qualified"] == b["qualified"] == "yes"
        if not agreed:
            unknown[key[0]] += 1
        else:
            classes.setdefault((key[0], x), []).append(ok)
    return {arm: [sum(any(v) for (a, _), v in classes.items() if a == arm),
                  sum(a == arm for a, _ in classes) + unknown[arm]] for arm in "cba"}


def replay(folder: Path):
    used = {}

    def raw(name):
        data = (folder / name).read_bytes()
        used[name] = hashlib.sha256(data).hexdigest()
        return data

    def read(name):
        return json.loads(raw(name))

    for line in raw("frozen.sha256").decode().splitlines():
        if not line.strip() or len(line.split()[0]) != 64:
            continue
        digest, name = line.split(maxsplit=1)
        if Path(name).is_absolute() or ".." in Path(name).parts:
            raise ValueError("封存清单越界")
        raw(name)
        if used[name] != digest:
            raise ValueError(f"封存内容不符 {name}")
    if not {"rules.md", "frozen/book.json", "total.py"} <= used.keys():
        raise ValueError("缺封存依据")
    rows = []
    for pair in read("frozen/book.json"):
        if Path(pair).name != pair:
            raise ValueError("无效组名")
        ids = set()
        for arm, label in zip("cba", "丙乙甲"):
            for n in ([0] if arm == "a" else range(1, 7)):
                gen = read(f"gen/{pair}-{arm}-{n}.json")
                if (gen["pair"], gen["arm"], gen["row"]) != (pair, label, n):
                    raise ValueError("生成版本不符")
                if len(gen["items"]) > (6 if arm == "a" else 1):
                    raise ValueError("每行生成数量超出封存约定")
                ids.update(arm + str(n or i) for i, _ in enumerate(gen["items"], 1))
        panels = [read(f"judge/pool-{pair}-{i}.json") for i in (1, 2)]
        if set(panels[0]["items"]) != ids:
            raise ValueError("评判对象与生成不符")
        wins = [read(f"judge/best-{pair}-cb-{i}.json")["winner"] for i in (1, 2)]
        best = wins[0] if wins[0] == wins[1] and wins[0] in ("c", "b") else "?"
        rows.append({"id": pair, "best": best, "orders": wins, "received": len(ids), **classify(*panels)})
    result = signal(rows)
    old = read("total.json")
    matches = all(row[arm] == [old["pairs"][row["id"]][label][k] for k in ("classes", "classes_high")]
                  for row in rows for arm, label in zip("cba", "丙乙甲"))
    return {**result, "pairs": rows, "historical": old["result"], "classes_match": matches, "sources": used}
