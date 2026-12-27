"""给人物与场景样例画图：一张商品原图，和五个场景各一张全景、一张近景，都是程序画的示意图，不是真实商品。

用法：python draw.py 目录。同时写出引用这些图的委托 commission.json 和模拟出图用的 pictures.json。画法与看图选稿样例共用。
"""

import json
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
paint = runpy.run_path(str(HERE.parent / "visual-boundary" / "draw.py"))["paint"]
BAG, CLASP, SKIN, COAT = (120, 80, 50), (215, 180, 90), (222, 184, 160), (70, 74, 90)
# 场景 → 背景和地面的颜色，以及方案原文里能认出它的一句。
SCENES = {
    "home": ((236, 220, 190), (170, 130, 95), "坐在窗边"), "street": ((150, 160, 172), (92, 94, 98), "在街头快步走过"),
    "studio": ((226, 226, 228), (206, 206, 210), "立在纯色背景前"), "stage": ((30, 28, 44), (96, 40, 44), "站在舞台追光里"),
    "field": ((176, 206, 226), (120, 160, 84), "走在田野小路上")}


def bag(left: int, top: int, size: int) -> list:
    return [(left, top, left + size, top + size * 3 // 4, BAG), (left + size // 2 - 4, top + 8, left + size // 2 + 4, top + 16, CLASP)]


def full(wall, floor) -> bytes:
    return paint([(0, 0, 240, 230, wall), (0, 230, 240, 320, floor), (104, 90, 136, 122, SKIN), (94, 122, 146, 250, COAT), *bag(150, 200, 44)])


def face(wall, _) -> bytes:
    return paint([(0, 0, 240, 320, wall), (76, 40, 164, 150, SKIN), (50, 150, 190, 320, COAT), *bag(70, 210, 100)])


# 文件名 → 画面。
PICTURES = {"product": lambda: paint(bag(50, 100, 140))} | {
    f"{name}-{view}": (lambda draw=draw, wall=wall, floor=floor: draw(wall, floor))
    for name, (wall, floor, _) in SCENES.items() for view, draw in (("full", full), ("face", face))}
# 待发全文里的片段 → 返回哪张图。
SHOTS = {
    f"{text} & 这一张的视图：{words}": f"{name}-{view}"
    for name, (*_, text) in SCENES.items() for view, words in (("full", "全景，环境"), ("face", "人物近景"))}


def prepare(folder: Path) -> tuple[dict, dict]:
    """把图画进 folder，返回带本机路径的委托，和片段 → 图片路径。"""
    folder.mkdir(parents=True, exist_ok=True)
    for name, draw in PICTURES.items():
        (folder / f"{name}.png").write_bytes(draw())
    commission = json.loads((HERE / "commission.json").read_text(encoding="utf-8"))
    for image in commission["images"]:
        image["path"] = str(folder / image["path"])
    return commission, {fragment: [str(folder / f"{name}.png")] for fragment, name in SHOTS.items()}


if __name__ == "__main__":
    target = Path(sys.argv[1]).resolve()
    for name, content in zip(("commission", "pictures"), prepare(target)):
        (target / f"{name}.json").write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已画好，在 {target}")
