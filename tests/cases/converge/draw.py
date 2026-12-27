"""给反馈改派样例画图：一张商品原图、各案的预览图和一张对照图，都是程序画的示意图，不是真实商品。

用法：python draw.py 目录。同时写出引用这些图的委托 commission.json 和模拟出图用的 pictures.json。画法与看图选稿样例共用。
"""

import json
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_shared = runpy.run_path(str(HERE.parent / "visual-boundary" / "draw.py"))
full, cuffs = _shared["full"], _shared["cuffs"]

# 文件名 → 画面。roles 和 length 的分界都在腰部，drape 的落到下摆。
PICTURES = {
    "product": _shared["PICTURES"]["product"],
    "roles-full": lambda: full(170, 0, 6, 6, count=4, shirt_on_top=True),
    "length-full": lambda: full(166, 150, 8, 8),
    "drape-full": lambda: full(236, 0, 6, 6, shirt_on_top=True),
    "rhythm-cuffs": lambda: cuffs(80, 10),
    "back-full": lambda: full(200, 90, 12, 12, count=0, shirt_on_top=True), "back-cuffs": lambda: cuffs(20, 20),
    "roles-contrast": lambda: full(170, 0, 6, 6, count=0, shirt_on_top=True),
}
# 待发全文里的片段 → 返回哪张图。先命中先用。
SHOTS = {
    "只改这一处": "roles-contrast",
    "罩在毛衣外面 & 视图：全身": "roles-full", "向上收短一截 & 视图：全身": "length-full", "一直垂到胯下 & 视图：全身": "drape-full",
    "左袖翻出两折 & 视图：两侧袖口": "rhythm-cuffs", "前后反穿 & 视图：全身": "back-full", "前后反穿 & 视图：两侧袖口": "back-cuffs",
}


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
