"""给看图选稿样例画图：一张商品原图、五张预览图和一张改正后的图，都是程序画的示意图，不是真实商品。

用法：python draw.py 目录。同时写出引用这些图的委托 commission.json 和模拟出图用的 pictures.json。
"""

import json
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIDTH, HEIGHT = 240, 320
PAPER, SKIN, SHIRT, KNIT, PANTS, BUTTON = (244, 241, 235), (222, 184, 160), (120, 160, 205), (128, 126, 122), (62, 64, 74), (30, 40, 70)


def paint(shapes) -> bytes:
    """按次序画矩形：左、上、右、下、颜色。自己写不压缩的数据块，换 Python 或 zlib 版本画出的文件也逐字节相同。"""
    rows = [bytearray(bytes(PAPER) * WIDTH) for _ in range(HEIGHT)]
    for left, top, right, bottom, color in shapes:
        for row in rows[top:bottom]:
            row[left * 3:right * 3] = bytes(color) * (right - left)

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    raw = b"".join(b"\0" + row for row in rows)
    parts = [raw[at:at + 65535] for at in range(0, len(raw), 65535)]
    blocks = b"".join(struct.pack("<BHH", part is parts[-1], len(part), 65535 - len(part)) + part for part in parts)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0)) + chunk(
        b"IDAT", b"\x78\x01" + blocks + struct.pack(">I", zlib.adler32(raw))) + chunk(b"IEND", b"")


def buttons(count: int, top: int, step: int):
    return [(117, top + step * n, 123, top + step * n + 6, BUTTON) for n in range(count)]


def full(hem: int, knit_bottom: int, left: int, right: int, count: int = 6, shirt_on_top: bool = False) -> bytes:
    """全身图。hem 是衬衫下摆，knit_bottom 是毛衣下沿，left、right 是两侧袖口露出的长度。"""
    shapes = [(100, 20, 140, 62, SKIN), (85, 170, 155, 300, PANTS), (75, 62, 165, hem, SHIRT)]
    if not shirt_on_top:
        shapes.append((72, 62, 168, knit_bottom, KNIT))
    else:
        shapes.append((92, 62, 148, 84, KNIT))
    shapes += [(50, 66, 74, 180, SHIRT if shirt_on_top else KNIT), (166, 66, 190, 180, SHIRT if shirt_on_top else KNIT)]
    shapes += [(50, 180 - left, 74, 180, SHIRT), (166, 180 - right, 190, 180, SHIRT)]
    return paint(shapes + (buttons(count, 90, 20) if shirt_on_top else []))


def cuffs(left: int, right: int) -> bytes:
    return paint([(30, 20, 100, 250, KNIT), (140, 20, 210, 250, KNIT), (30, 250 - left, 100, 250, SHIRT), (140, 250 - right, 210, 250, SHIRT),
                  (45, 250, 85, 300, SKIN), (155, 250, 195, 300, SKIN)])


# 文件名 → 画面。wrong 把六粒扣画成四粒，fixed 是改正后的。
PICTURES = {
    "product": lambda: paint([(20, 60, 110, 260, SHIRT), (135, 60, 225, 180, KNIT)] + [(62, 80 + 28 * n, 68, 86 + 28 * n, BUTTON) for n in range(6)]),
    "invert-full": lambda: full(230, 0, 6, 6, shirt_on_top=True),
    "rhythm-full": lambda: full(172, 160, 30, 4), "rhythm-cuffs": lambda: cuffs(80, 10),
    "fold-full": lambda: full(174, 160, 26, 6), "fold-cuffs": lambda: cuffs(70, 16),
    "invert-wrong": lambda: full(230, 0, 6, 6, count=4, shirt_on_top=True),
}
# 待发全文里的片段 → 返回哪张图。先命中先用。
SHOTS = {
    "衬衫作为外露主层 & 视图：全身": "invert-full", "左袖翻出两折 & 视图：全身": "rhythm-full", "左袖翻出两折 & 视图：两侧袖口": "rhythm-cuffs",
    "一侧袖口外翻 & 视图：全身": "fold-full", "一侧袖口外翻 & 视图：两侧袖口": "fold-cuffs",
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
