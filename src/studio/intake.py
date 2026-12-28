"""把用户委托补齐默认值，冻结成 SearchSpec。默认值见架构第 4.1 节。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import cie
from contracts.codec import ContractError, digest
from contracts.search import Commission, Matrix, SearchSpec
from harness.images import inspect

OPPORTUNITIES = 4
# 自动估算的机会再多也不超过规划一次能比较的行数。
MOST_OPPORTUNITIES = 16
MAX_CANDIDATES = 12
# 反馈改派最多等多久。够一个人看完图再决定，又不至于忘了确认就拖过一天。
WAIT_S = 4 * 3600


def freeze(commission: Commission, matrix: Matrix) -> SearchSpec:
    def default(value, fallback):
        return fallback if value is None else value

    opportunities, estimate = _chances(commission, matrix)
    # 自动估算机会的，份数按每行最大份数留够，免得一行要几份时把机会挤掉。
    each = max((use.outputs for item in matrix.search_directions for use in item.operators), default=1) if estimate else 1
    max_outputs = default(commission.max_outputs, opportunities * max(each, 1))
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
        max_candidates=default(commission.max_candidates, min(max(MAX_CANDIDATES, opportunities), MOST_OPPORTUNITIES)),
        # 没有写明就想留 1 次，放不放得下由规划按必保任务实际占用的机会、份数和资源判断。
        discovery=default(commission.discovery, 1),
        discovery_spare=commission.discovery is None,
        seed=commission.seed,
        images=commission.images,
        wanted=commission.wanted,
        wait_s=commission.wait_s if commission.mode == "PREPLAN" else default(commission.wait_s, WAIT_S),
        estimate=estimate,
    )


def _chances(commission: Commission, matrix: Matrix) -> tuple[int, str | None]:
    """几次机会，和怎样估算的。写明的照办，写了机会上限的按状态数估算，都没有就是 4 次。状态变多不会自动多花钱。"""
    limit = commission.opportunity_limit
    if commission.opportunities is not None or limit is None:
        return OPPORTUNITIES if commission.opportunities is None else commission.opportunities, None
    if not limit:
        raise ContractError("机会上限至少为 1")
    found = cie.wished(matrix, len(commission.required))
    if not found:
        return min(OPPORTUNITIES, limit), None
    amount = min(max(found[0], OPPORTUNITIES), limit, MOST_OPPORTUNITIES)
    return amount, f"{found[1]}，共 {found[0]} 次。最少 {OPPORTUNITIES} 次，委托的上限 {limit} 次，规划一次最多 {MOST_OPPORTUNITIES} 次，定为 {amount} 次"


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
