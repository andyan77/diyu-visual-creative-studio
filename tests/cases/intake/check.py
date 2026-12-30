"""拿一份照委托原文手写的预期，核一份委托接收（intake.json）。只用标准库，不引用被测的程序。

用法：python3 check.py 预期.json intake.json
预期写的是：原话里每条要求在哪一句、说了什么（says 都要有，not 都不能有，用来核条件、对象和否定范围，竖线隔开的有一个就算）、什么强度（原文有合理歧义的写成几种）；要几套；能不能分开交；委托没有说的有哪些；不许凭空多出哪些词。
核的是有没有漏、有没有错绑、有没有多出来、强度和数目对不对，以及与上一版比变了哪几处。对不上就逐条列出并返回非零。
"""

import json
import sys


def check(want: dict, got: dict) -> list[str]:
    wrong, commission, rows = [], got["commission"], got["requirements"]
    said = got["separate"]["apart"] if got["separate"] else commission.get("separate")
    spare = want.get("background", [])  # 背景句，引不引都行
    goal = got["goal"] and {name: got["goal"][name] for name in ("count", "rule")}
    facts: dict[str, list[str]] = {}
    for item in commission["facts"]:
        facts.setdefault(item["id"], []).append(item["text"])
    for what, one, two in (
            ("委托原文", want["text"], commission["text"]), ("委托版本", want["version"], commission["version"]), ("要求是不是用户写成字段的", want["structured"], got["structured"]),
            ("要几套", want["goal"], goal), ("能不能分开交", want["separate"], said), ("商品事实", want["facts"], facts),
            ("没有归入要求的原话", want["loose"], [item["quote"] for item in got["points"] if item["kind"] == "loose" and item["quote"] not in spare]),
            ("还没有澄清的几类", want["points"], sorted({item["kind"] for item in got["points"] if item["kind"] != "loose" or item["quote"] not in spare}))):
        if one != two:
            wrong.append(f"{what}：应为 {one}，实际 {two}")
    used = set()
    for item in want["requirements"]:
        forces = item["force"] if isinstance(item["force"], list) else [item["force"]]
        near = [row for row in rows if (row["quote"] in item["in"] or item["in"] in row["quote"]) and all(any(one in row["text"] for one in word.split("|")) for word in item["says"]) and not any(word in row["text"] for word in item.get("not", ()))]
        used |= {row["id"] for row in near}
        name = f"“{item['in']}”里说{'、'.join(item['says'])}的那条"
        if not near:
            wrong.append(f"漏了或错绑了：{name}")
        elif len(forces) > 1 and any(not row.get("force") and any(each["kind"] == "force" and f"要求 {row['id']}“" in each["text"] for each in got["points"]) for row in near):
            continue  # 原文有合理歧义，程序没有硬定，列成了待澄清，这样是对的。
        elif not any(row.get("force") in forces for row in near):
            wrong.append(f"强度不对：{name}应为 {item['force']}，实际 {[row.get('force') for row in near]}")
        elif not got["structured"] and "each" in item and not any(row.get("each") == item["each"] for row in near):
            wrong.append(f"范围不对：{name}应为{'每份都要' if item['each'] else '整批里有就行'}")
    wrong += [f"多出一条：{row['id']}“{row['text']}”" for row in rows if row["id"] not in used and not any(row["quote"] in item for item in want.get("may", ()))]  # may 是原文里有、列不列都行的
    wrong += [f"引的不是原话：{row['id']}“{row['quote']}”" for row in rows if row["quote"] not in want["text"]]
    told = "".join(row["text"] for row in rows)
    wrong += [f"凭空多出“{word}”" for word in want["absent"] if word in told]
    given = {item["field"]: item["by"] for item in got["origins"]}
    wrong += [f"委托没有说 {name}，却记成有" for name in want["untold"] if given.get(name) != "none" or commission.get(name) is not None]
    changes = [(item["what"], item["kind"]) for item in got.get("changes", [])]
    for part, kind in want["changes"]:
        if not (found := next((item for item in changes if part in item[0] and item[1] == kind), None)):
            wrong.append(f"没有认出变化：{part}（{kind}）")
        else:
            changes.remove(found)
    if "was" in want:
        # 换了问法各引各的，算不出每一处。只要求真改的都认出来，两版都有的原句不能算成变了。
        changes = [item for item in changes if "“" not in item[0] or (quote := item[0].partition("“")[2].partition("”")[0]) in want["text"] and quote in want["was"]]
    return wrong + [f"没有变的被算成变了：{what}（{kind}）" for what, kind in changes]


if __name__ == "__main__":
    found = check(*(json.load(open(path, encoding="utf-8")) for path in sys.argv[1:3]))
    print("\n".join(found) or "全部对上")
    sys.exit(bool(found))
