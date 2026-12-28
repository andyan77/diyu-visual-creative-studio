"""单独使用 CIE：从委托和矩阵规划，收下别处做出的方案，问主责，最后组织成清单。

只需要 contracts.zip 和 cie.zip。CIE 是纯计算，不联网、不存文件、不调用模型：方案由你自己的专家或系统去做，
判断由主责作。这里两者都用同目录旁边 two-branches 样例里备好的替代数据。
"""

import importlib.util
import json
from pathlib import Path

from cie import VERSION, advance, compare, deliver, observe, plan
from contracts.codec import digest, parse
from contracts.search import Commission, Matrix

CASE = Path(__file__).resolve().parent.parent / "two-branches"
commission, matrix, replies = (json.loads((CASE / f"{name}.json").read_text(encoding="utf-8")) for name in ("commission", "matrix", "replies"))
print(f"CIE {VERSION}，装了 Harness：{'是' if importlib.util.find_spec('harness') else '否'}")

# 1. 写明这次搜索的规范，交给 plan。resources 是现在的余量，由你的应用提供。
spec = {
    "schema": "search-spec/1", "commission_ref": digest(parse(Commission, commission)), "matrix_ref": digest(parse(Matrix, matrix)),
    **{name: commission[name] for name in ("project", "lead", "text", "facts", "fixed", "open")}, "required": [], "mode": "PREPLAN",
    "opportunities": 2, "max_outputs": 2, "max_candidates": 12, "discovery": 0, "seed": 0,
}
planned = plan(spec, matrix, {}, {"calls": 2})
assert planned.status == "OK", planned.reasons
tasks = {task.id: task for task in planned.plan.tasks}
for row in planned.plan.rows:
    print(f"任务 {row.opportunity}：{tasks[row.task_id].text}")

# 2. 把任务交给你自己的执行方。取回的每份方案写成一个候选，写明它回应的是哪项任务的哪一版。候选只收这三栏，执行方另写的说明不放进来。
SCHEME = ("proposal", "key_relations", "conditions")
candidates = [
    {"id": f"方案{number}", "task_id": task.id, "task_ref": digest(task), **{name: reply[name] for name in SCHEME},
     "request_id": f"外部请求{number}", "index": 0, "raw_ref": "外部原件"}
    for number, task in enumerate(tasks.values(), 1) for key, (reply,) in replies.items() if key in task.text
]

# 3. observe 列出要问主责的问题。先问看到了什么，再问是否合格。答案都要写明是谁作的、是不是替代数据。
SEEN = {"衬衫作为外露主层": "hem_line", "毛衣照常穿在外": "waist_line"}


def answer(question) -> dict:
    base = {"question_id": question.id, "by": commission["lead"], "stand_in": True}
    if question.kind == "observation":
        text = next(item["proposal"] for item in candidates if item["id"] == question.subject)
        boundary = next(effect for words, effect in SEEN.items() if words in text)
        return {**base, "response": "full", "effects": {"layer_boundary": boundary, "cuff_exposure": "uneven"}, "basis": "见方案原文"}
    if question.kind == "appraisal":
        return {**base, "verdict": "qualified", "basis": "两件商品都能实现"}
    if question.kind == "interchange":
        return {**base, "answer": "rejected", "basis": "焦点位置不同"}
    names = [item["id"] for item in candidates]
    return {**base, "order": [[name] for name in names], "reasons": {name: "替代理由" for name in names}}


observations = [answer(question) for question in observe(spec, matrix, planned.plan.tasks, candidates).needs]
appraisals = [answer(question) for question in observe(spec, matrix, planned.plan.tasks, candidates, observations).needs]
seen = observe(spec, matrix, planned.plan.tasks, candidates, observations, appraisals)
assert seen.status == "OK", seen.reasons

# 4. compare 说明两份方案在每项关系上同不同，advance 记下进展并给出下一步建议。
print("比较：" + "，".join(f"{item.relation} {item.result}" for item in compare(seen.features).assessments))
state = advance(None, {"start": {"plan": planned.plan, "matrix": matrix}}).state
for event in [{"feature": item} for item in seen.features] + [{"verdict": item} for item in seen.verdicts]:
    state = advance(state, event).state

# 5. deliver 按方向组织清单，缺排序或互换判断时同样先返回问题。
asked = deliver(spec, matrix, seen.features, seen.verdicts)
given = {kind: [answer(question) for question in asked.needs if question.kind == kind] for kind in ("interchange", "ranking")}
done = deliver(spec, matrix, seen.features, seen.verdicts, given["interchange"], given["ranking"])
assert done.status == "OK", done.reasons
for item in done.delivery.entries:
    print(f"列入 {item.candidate}：" + "，".join(f"{place.direction} 第 {place.rank}" for place in item.placements))
