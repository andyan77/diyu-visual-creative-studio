"""从接收者一侧核对实交：每一项都能从图片查到同版 CEA，从 CEA 打开同一组图片，才算交齐。

只看清单里写的引用能不能打开、是不是指向同一版，不相信组织清单的一方。引用错了只报缺口，不重新出图。
"""

from __future__ import annotations

from contracts.codec import digest, dump
from harness import Harness
from harness.core import DRAWN
from harness.images import inspect
from studio.express import FIELDS


CEA = "cea/1"


def dossier(spec, item, view: dict, pictures, unresolved) -> dict:
    """一版方案的 CEA：委托、方案与成立条件、图片、观察与评价、待复验的问题。"""
    return {
        "schema": CEA, "commission": {
            "ref": spec.commission_ref, "text": spec.text, "facts": dump(spec.facts), "fixed": dump(spec.fixed), "open": list(spec.open)},
        "candidate": dump(item), "task": view["task"], "images": dump(pictures),
        "observed": view["observed"], "verdict": view["verdict"], "unresolved": list(unresolved),
    }


def cea_id(content: dict | None) -> str | None:
    return content and "A-" + digest(content)[:16]


class Receiver:
    def __init__(self, harness: Harness, run_id: str):
        self.harness, self.run_id = harness, run_id
        self.ceas = harness.recorded(run_id, "cea")
        # 每张图是为哪一版的哪个视图出的，或经主责准许沿用到哪一版，或接续时随哪一版带来。
        self.owners: dict[str, set[str]] = {}
        for image in harness.recorded(run_id, "image").values():
            if image["source"].startswith(DRAWN):
                self.owners.setdefault(image["ref"], set()).add(image["source"].removeprefix(DRAWN))
        for name, item in harness.recorded(run_id, "revision").items():
            for view, image in item["previews"].items():
                self.owners.setdefault(image["ref"], set()).add(f"{name}/{view}")
        for item in (harness.recorded(run_id, "input").get("continuation") or {"candidates": ()})["candidates"]:
            for image in item["previews"]:
                self.owners.setdefault(image["ref"], set()).add(f"{image['candidate']}/{image['view']}")

    def check(self, content: dict) -> dict:
        """入选几项、交齐几项，没交齐的写明原因。"""
        short = [{"candidate": item["id"], "reasons": found} for item in content["list"] if (found := self.problems(item))]
        return {"listed": len(content["list"]), "delivered": len(content["list"]) - len(short), "short": short}

    def problems(self, item: dict) -> list[str]:
        cea = self.ceas.get(item.get("cea"))
        if not cea:
            return ["CEA 打不开"]
        found, mine = [], cea["candidate"]
        if mine["id"] != item["id"] or any(mine[name] != item[name] for name in FIELDS):
            found.append(f"打开的 CEA 属于 {mine['id']}，不是这一版")
        if {image["view"]: image["ref"] for image in cea["images"]} != item["images"]:
            found.append("图片与 CEA 登记的不是同一组")
        if any(cea[name] != item[name] for name in ("observed", "verdict")):
            found.append("观察或评价与 CEA 登记的不一致")
        if not item["images"]:
            found.append("没有图片")
        for view, ref in item["images"].items():
            if f"{item['id']}/{view}" not in self.owners.get(ref, ()):
                found.append(f"{view} 图不是这一版方案的")
            elif not self._readable(ref):
                found.append(f"{view} 图打不开")
        return found

    def _readable(self, ref: str) -> bool:
        opened = self.harness.open_image(self.run_id, ref)
        try:
            return opened["status"] == "OK" and bool(inspect(opened["data"]))
        except ValueError:
            return False
