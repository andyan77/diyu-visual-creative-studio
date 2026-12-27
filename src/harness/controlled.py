"""H04 可控执行端：本地模拟，不调用模型、不产生费用。

自带落盘账本，记录收到几次、收到的全文和给出的回执，因此进程重启后仍能按请求号对账。
faults 按“待发全文包含的片段 → 故障”设定，每条只触发一次。
replies 按“待发全文包含的片段 → 返回的各项”预设内容，用来演练不同的返回，没有命中时返回占位文字。
"""

from __future__ import annotations

import fcntl
import json
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from contracts.codec import dump, parse, text_digest
from contracts.execution import Capabilities, Outbound, Receipt

FAULTS = {
    "reject": "确认未受理",
    "fail": "受理后确认失败，照常计费",
    "partial": "最后一项缺字段",
    "garbled": "原返不是可拆分的内容",
    "truncate": "执行端只收到前半段全文",
    "lost": "已完成但回执丢失，可按请求号查到",
    "blind": "已受理但回执丢失，查询也没有结果",
    "dead": "受理后执行中断，没有结果，可按请求号核实已停止",
    "slow": "超过单次时长仍未完成，到时被停止",
    "crash": "受理并完成后进程中断",
}


class ControlledExecutor:
    name = "controlled"
    capabilities = Capabilities(idempotent=False, lookup=True, cancel=True)

    def __init__(
        self, folder, faults: dict[str, str] | None = None, usage: dict[str, int] | None = None,
        replies: dict[str, tuple[dict, ...]] | None = None,
    ):
        # 创建时不碰账本：查询和撤权不能因账本不可用而失败。
        self.folder = Path(folder)
        self.faults, self.usage, self.replies = dict(faults or {}), usage, replies or {}
        unknown = set(self.faults.values()) - set(FAULTS)
        if unknown:
            raise ValueError(f"未知故障：{'、'.join(sorted(unknown))}，可用 {'、'.join(FAULTS)}")

    def ledger(self) -> dict[str, dict]:
        """请求号 → 收到的全文列表与回执。供验收核对实际收到几次、收到什么。"""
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
        if not path.exists():
            return {"received": [], "receipt": None, "hidden": False, "cancelled": False, "dead": False}
        return {"dead": False, **json.loads(path.read_text(encoding="utf-8"))}

    def _save(self, request_id: str, entry: dict) -> None:
        draft = self.folder / f".{uuid.uuid4().hex}"
        draft.write_text(json.dumps(entry, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(draft, self.folder / f"{request_id}.json")

    def _take_fault(self, text: str) -> str | None:
        for fragment in self.faults:
            if fragment in text:
                return self.faults.pop(fragment)
        return None

    def send(self, request: Outbound, timeout_s: float, accepting) -> Receipt:
        with self._locked(sending=True):
            entry = self._load(request.request_id)
            if entry["cancelled"]:
                return Receipt("cancelled", reason="模拟：到达前已取消")
            fault = self._take_fault(request.text)
            if fault == "reject":
                return Receipt("not_accepted", reason="模拟：执行端未受理")
            text = request.text[: len(request.text) // 2] if fault == "truncate" else request.text
            entry["received"].append(text)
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
            receipt = self._answer(request, text, fault)
            entry["receipt"] = dump(receipt)
            self._save(request.request_id, entry)
        if fault == "crash":
            os._exit(9)
        if fault in ("lost", "blind"):
            raise ConnectionError("模拟：回执丢失")
        return receipt

    def _answer(self, request: Outbound, text: str, fault: str | None) -> Receipt:
        seen = text_digest(text)
        metered = {"tokens": len(text)}
        if fault == "fail":
            return Receipt("failed", None, self.usage, metered, seen, "模拟：执行失败")
        items = next(([dict(item) for item in items] for fragment, items in self.replies.items() if fragment in text), None) or [
            {name: f"【模拟】{name} {i}，依据收到的全文 {seen[:12]}" for name in request.returns.fields}
            for i in range(1, request.returns.items + 1)
        ]
        if fault == "partial":
            del items[-1][request.returns.fields[-1]]
        raw = json.dumps(items, ensure_ascii=False)
        return Receipt("completed", raw[:-5] if fault == "garbled" else raw, self.usage, metered, seen)

    def lookup(self, request_id: str) -> Receipt | None:
        with self._locked():
            entry = self._load(request_id)
        # 账本可能是移走后重建的，查无此请求不能证明没有受理过。
        if not entry["received"]:
            return None
        if entry["cancelled"]:
            return Receipt("cancelled", reason="模拟：已取消")
        if entry["dead"]:
            return Receipt("stopped", reason="模拟：已核实执行停止")
        if entry["hidden"] or not entry["receipt"]:
            return None
        return parse(Receipt, entry["receipt"])

    def cancel(self, request_id: str) -> Receipt | None:
        with self._locked():
            entry = self._load(request_id)
            if entry["dead"]:
                return Receipt("stopped", reason="模拟：已核实执行停止")
            if entry["receipt"] or entry["hidden"]:
                return None
            # 没有收到过的也先记下取消，之后才到达就不收，由发送的一方带回结论。此刻不能说已停止。
            entry["cancelled"] = True
            self._save(request_id, entry)
            return Receipt("cancelled", reason="模拟：已取消") if entry["received"] else None
