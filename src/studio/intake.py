"""把用户委托补齐默认值，冻结成 SearchSpec。默认值见架构第 4.1 节。"""

from __future__ import annotations

import hashlib
from pathlib import Path

from contracts.codec import ContractError, digest
from contracts.search import Commission, Matrix, SearchSpec
from harness.images import inspect

OPPORTUNITIES = 4
MAX_CANDIDATES = 12
# 反馈改派最多等多久。够一个人看完图再决定，又不至于忘了确认就拖过一天。
WAIT_S = 4 * 3600


def freeze(commission: Commission, matrix: Matrix) -> SearchSpec:
    def default(value, fallback):
        return fallback if value is None else value

    opportunities = default(commission.opportunities, OPPORTUNITIES)
    max_outputs = default(commission.max_outputs, opportunities)
    return SearchSpec(
        schema="search-spec/1",
        commission_ref=digest(commission),
        matrix_ref=digest(matrix),
        project=commission.project,
        lead=commission.lead,
        text=commission.text,
        facts=commission.facts,
        fixed=commission.fixed,
        open=commission.open,
        required=commission.required,
        mode=commission.mode,
        opportunities=opportunities,
        max_outputs=max_outputs,
        max_candidates=default(commission.max_candidates, MAX_CANDIDATES),
        # 必保任务之外还有余量就预留 1 次。总共只有一次机会时留给定向任务，否则这次委托要的方向一个也不做。
        discovery=default(commission.discovery, int(min(opportunities, max_outputs) > max(len(commission.required), 1))),
        seed=commission.seed,
        images=commission.images,
        wanted=commission.wanted,
        wait_s=commission.wait_s if commission.mode == "PREPLAN" else default(commission.wait_s, WAIT_S),
    )


def attach(commission: dict, folder: Path) -> tuple[dict, dict[str, Path]]:
    """委托文件里的图片只写本机路径（path）。换成校验值，路径不进委托，另行返回“来源 → 路径”供登记。"""
    images, paths = [], {}
    for image in commission.get("images", ()):
        if not isinstance(image, dict) or "path" not in image:
            raise ContractError("委托的每张图片须写明 source、version、role 和 path")
        path = folder / image["path"]
        try:
            data = path.read_bytes()
        except OSError as error:
            raise ContractError(f"读不到图片 {image.get('source')}：{error.strerror}")
        paths[image.get("source")] = path
        images.append({**{key: value for key, value in image.items() if key != "path"},
                       "media_type": inspect(data)["media_type"], "ref": hashlib.sha256(data).hexdigest()})
    return ({**commission, "images": images} if images else commission), paths
