"""单独使用 Harness：交一项不需要创意探索的图文任务，取回结果，重开再查，最后撤权。用法：harness_alone.py 数据目录

只需要 contracts.zip 和 harness.zip。执行端是本地模拟的，不联网、不调用模型。
换成真实 Codex 时，只把 ControlledExecutor 换成 harness.codex 里的 CodexExecutor(运行目录, 专用的 CODEX_HOME)，其余不变，会消耗订阅额度。
"""

import importlib.util
import sys
from pathlib import Path

from harness import VERSION, Harness
from harness.controlled import ControlledExecutor, draw

data = Path(sys.argv[1]).resolve()
data.mkdir(parents=True, exist_ok=True)
coat, mood = data / "外套.png", data / "氛围.png"
coat.write_bytes(draw("外套"))
mood.write_bytes(draw("氛围"))
print(f"Harness {VERSION}，装了 CIE：{'是' if importlib.util.find_spec('cie') else '否'}")


def attach() -> Harness:
    return Harness(data / "data", "me", "p", ControlledExecutor(data / "data" / "controlled"))


# 1. 用授权登记一次运行。次数、张数、并发和时长都是硬限。
harness = attach()
harness.open_run("r1", "standalone", {
    "schema": "grant/1", "id": "g1", "operator": "me", "project": "p", "uses": ["image_task"],
    "limits": {"calls": 2, "images": 2}, "concurrency": 1, "request_timeout_s": 60, "reconcile_s": 600, "valid_s": 86400,
})

# 2. 登记图片，提交任务。相同的任务重复提交只会取回原来那一笔。
images = []
for path, source, role in ((coat, "商品:外套", "product"), (mood, "参考:氛围", "reference")):
    found = harness.admit_image("r1", path, source, "1")["image"]
    images.append({"source": source, "version": "1", "role": role, "media_type": found["media_type"], "ref": found["ref"]})
task = {
    "schema": "execution-task/1", "run_id": "r1", "project": "p", "operator": "me", "grant_id": "g1", "use": "image_task",
    "executor": harness.executor.name, "task_id": "t1", "version": "1", "slot": "s1",
    "segments": [{"source": "brief", "text": "第一张是商品，第二张是氛围参考。出一张海报，并写明标题。"}],
    "visible": ["brief", "商品:外套", "参考:氛围"], "must_carry": ["出一张海报"], "images": images,
    "returns": {"items": 1, "fields": ["title"], "images": 1}, "cost": {"images": 1},
}
done = harness.submit(task)
print(f"提交：{done['request']['state']}，送达 {done['request']['visibility']}，余量 {done['balance']}")

# 3. 重新打开，凭运行 ID 查回结果和图片。
again = attach()
(item,) = again.query("r1")["positions"][0]["items"]
print(f"重开后查到：{item['item']['title']}，图片可读：{again.open_image('r1', item['images'][0])['status']}")
print(f"重复提交是同一笔：{again.submit(task)['request']['request_id'] == done['request']['request_id']}")

# 4. 撤权。之后不再有新的派发，已有结果照样能查。
again.revoke("r1", "me", "样例结束")
refused = again.submit({**task, "task_id": "t2"})
print(f"撤权后再提交：{refused['status']}，{refused['reason']}")
print(f"执行端一共收到 {len(again.executor.ledger())} 次")
