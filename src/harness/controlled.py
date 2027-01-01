"""H04 可控执行端：本地模拟，不调用模型、不产生费用。

自带落盘账本，记录收到几次、收到的全文和给出的回执，因此进程重启后仍能按请求号对账。
执行期间一直持有该请求 .alive 文件的锁，进程中断即由系统放开，据此证明执行已停止。
faults 按“待发全文包含的片段 → 故障”设定，每条只触发一次。
replies 按“待发全文包含的片段 → 返回的各项”预设内容，用来演练不同的返回，没有命中时返回占位文字。
pictures 按“待发全文包含的片段 → 本机图片路径”预设返回图，依次取用。没有命中时画一张纯色图。片段可用“ & ”连接几段，须都包含。
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import struct
import time
import uuid
import zlib
from contextlib import contextmanager
from pathlib import Path

from contracts.codec import dump, parse, text_digest
from contracts.execution import Capabilities, ImageLimits, Outbound, Receipt, ReturnedImage

FAULTS = {
    "reject": "确认未受理",
    "busy": "暂时限流，确认未受理",
    "fail": "受理后确认失败，照常计费",
    "partial": "最后一项缺字段",
    "garbled": "原返不是可拆分的内容",
    "truncate": "执行端只收到前半段全文",
    "lost": "已完成但回执丢失，可按请求号查到",
    "blind": "已受理但回执丢失，查询也没有结果",
    "dead": "受理后执行中断，没有结果，可按请求号核实已停止",
    "slow": "超过单次时长仍未完成，到时被停止",
    "crash": "受理并完成后进程中断",
    "drop_image": "执行端少收最后一张图",
    "swap_images": "执行端收图的次序颠倒",
    "bad_image": "最后一张返回图损坏",
    "no_image": "最后一项没有返回图",
    "stray_image": "没有要求出图却带回一张图",
}


def draw(seed: str, width: int = 96, height: int = 128) -> bytes:
    """画一张纯色 PNG，颜色由 seed 决定。只用来演练图像通道。"""
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    row = b"\0" + hashlib.sha256(seed.encode("utf-8")).digest()[:3] * width
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) + chunk(
        b"IDAT", zlib.compress(row * height)) + chunk(b"IEND", b"")


class ControlledExecutor:
    name = "controlled"
    capabilities = Capabilities(idempotent=False, lookup=True, cancel=True, images=ImageLimits(20, 6, 6000, 40_000_000))

    def __init__(
        self, folder, faults: dict[str, str] | None = None, usage: dict[str, int] | None = None,
        replies: dict[str, tuple[dict, ...]] | None = None, pictures: dict[str, tuple[str, ...]] | None = None,
    ):
        # 创建时不碰账本：查询和撤权不能因账本不可用而失败。
        self.folder = Path(folder)
        self.faults, self.usage, self.replies, self.pictures = dict(faults or {}), usage, replies or {}, pictures or {}
        unknown = set(self.faults.values()) - set(FAULTS)
        if unknown:
            raise ValueError(f"未知故障：{'、'.join(sorted(unknown))}，可用 {'、'.join(FAULTS)}")

    def ledger(self) -> dict[str, dict]:
        """请求号 → 收到的全文列表、收到的图与回执。供验收核对实际收到几次、收到什么。"""
        return {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted(self.folder.glob("R-*.json"))}

    @contextmanager
    def _locked(self, sending: bool = False):
        """账本由发送、查询和取消共用，可能来自不同进程。

        只有发送可以新建账本：账本不在时，查询和取消不能把“查无此请求”当成未受理。二者也不久等，占用超过半秒即报错。
        """
        if sending:
            self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / ".lock", "a" if sending else "r+") as lock:
            end = time.monotonic() + 0.5
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX if sending else fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= end:
                        raise TimeoutError("账本正被占用")
                    time.sleep(0.01)
            yield

    def _load(self, request_id: str) -> dict:
        path = self.folder / f"{request_id}.json"
        entry = {"arrived": False, "received": [], "receipt": None, "hidden": False, "cancelled": False, "dead": False, "images": []}
        if path.exists():
            entry.update(json.loads(path.read_text(encoding="utf-8")))
        entry["arrived"] = entry["arrived"] or bool(entry["received"])
        return entry

    def _save(self, request_id: str, entry: dict) -> None:
        draft = self.folder / f".{uuid.uuid4().hex}"
        draft.write_text(json.dumps(entry, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(draft, self.folder / f"{request_id}.json")

    def _take_fault(self, text: str) -> str | None:
        for fragment in self.faults:
            if fragment in text:
                return self.faults.pop(fragment)
        return None

    def _stopped(self, request_id: str) -> bool:
        """执行进程是否已不在。没有留下锁文件的不作结论。"""
        try:
            with open(self.folder / f"{request_id}.alive") as alive:
                fcntl.flock(alive, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except (FileNotFoundError, BlockingIOError):
            return False
        return True

    def send(self, request: Outbound, timeout_s: float, accepting) -> Receipt:
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / f"{request.request_id}.alive", "a") as alive:
            fcntl.flock(alive, fcntl.LOCK_EX)
            return self._execute(request, timeout_s, accepting)

    def _execute(self, request: Outbound, timeout_s: float, accepting) -> Receipt:
        with self._locked(sending=True):
            entry = self._load(request.request_id)
            if entry["cancelled"]:
                return Receipt("cancelled", reason="模拟：到达前已取消")
            fault = self._take_fault(request.text)
            if fault == "busy":
                return Receipt("not_accepted", reason="模拟：429 暂时限流，没有受理", limited=True)
            if fault == "reject":
                return Receipt("not_accepted", reason="模拟：执行端未受理")
            entry["arrived"] = True
            self._save(request.request_id, entry)
            text = request.text[: len(request.text) // 2] if fault == "truncate" else request.text
            entry["received"].append(text)
            pictures = [hashlib.sha256(Path(image.path).read_bytes()).hexdigest() for image in request.images]
            pictures = pictures[:-1] if fault == "drop_image" else pictures[::-1] if fault == "swap_images" else pictures
            entry["images"].append(pictures)
            entry["hidden"], entry["dead"] = fault == "blind", fault == "dead"
            with accepting():
                self._save(request.request_id, entry)
        if fault == "dead":
            raise ConnectionError("模拟：执行中断，没有回执")
        if fault == "slow":
            time.sleep(timeout_s + 0.3)
        with self._locked(sending=True):
            entry = self._load(request.request_id)
            if entry["cancelled"]:
                return Receipt("cancelled", reason="模拟：执行中被取消，未计费")
            receipt = self._answer(request, text, fault, pictures)
            entry["receipt"] = dump(receipt)
            self._save(request.request_id, entry)
        if fault == "crash":
            os._exit(9)
        if fault in ("lost", "blind"):
            raise ConnectionError("模拟：回执丢失")
        return receipt

    def _answer(self, request: Outbound, text: str, fault: str | None, pictures: list[str]) -> Receipt:
        seen = text_digest(text)
        received = {"received_images": tuple(pictures)} if request.images else {}
        metered = {"tokens": len(text)}
        if fault == "fail":
            return Receipt("failed", None, self.usage, metered, seen, "模拟：执行失败", **received)
        items = next(([dict(item) for item in items] for fragment, items in self.replies.items() if fragment in text), None) or [
            {name: f"【模拟】{name} {i}，依据收到的全文 {seen[:12]}" for name in request.returns.fields}
            for i in range(1, request.returns.items + 1)
        ]
        if fault == "partial":
            del items[-1][request.returns.fields[-1]]
        raw = json.dumps(items, ensure_ascii=False)
        return Receipt(
            "completed", raw[:-5] if fault == "garbled" else raw, self.usage, metered, seen,
            images=self._pictures(request, text, fault, len(items)), **received)

    def _pictures(self, request: Outbound, text: str, fault: str | None, items: int) -> tuple[ReturnedImage, ...]:
        """约定带图时每项留下一张返回图。"""
        if not request.returns.images and fault != "stray_image":
            return ()
        given = next((paths for key, paths in self.pictures.items() if all(part in text for part in key.split(" & "))), None)
        made = []
        for item in range(items - 1 if fault == "no_image" else items):
            data = Path(given[item % len(given)]).read_bytes() if given else draw(f"{request.request_id}/{item}")
            path = self.folder / f"{request.request_id}-{item + 1}.image"
            path.write_bytes(data[:len(data) * 2 // 3] if fault == "bad_image" and item == items - 1 else data)
            made.append(ReturnedImage(str(path), item))
        return tuple(made)

    def lookup(self, request_id: str) -> Receipt | None:
        with self._locked():
            entry = self._load(request_id)
        # 账本可能是移走后重建的，查无此请求不能证明没有受理过。
        if not entry["arrived"]:
            return None
        if entry["cancelled"]:
            return Receipt("cancelled", reason="模拟：已取消")
        if not entry["received"]:
            return Receipt("not_accepted", reason="模拟：到达后没有收下")
        if entry["dead"]:
            return Receipt("stopped", reason="模拟：已核实执行停止")
        if entry["hidden"]:
            return None
        if entry["receipt"]:
            return parse(Receipt, entry["receipt"])
        return Receipt("stopped", reason="模拟：执行进程已退出，没有结果") if self._stopped(request_id) else None

    def cancel(self, request_id: str) -> Receipt | None:
        with self._locked():
            entry = self._load(request_id)
            if entry["dead"]:
                return Receipt("stopped", reason="模拟：已核实执行停止")
            if entry["receipt"] or entry["hidden"]:
                return None
            # 没有到达过的也先记下取消，之后才到达就不收，由发送的一方带回结论。此刻不能说已停止。
            entry["cancelled"] = True
            self._save(request_id, entry)
            return Receipt("cancelled", reason="模拟：已取消") if entry["arrived"] else None
