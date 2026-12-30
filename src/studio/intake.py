"""把用户委托补齐默认值，冻结成 SearchSpec。默认值见架构第 4.1 节。"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from pathlib import Path

import cie
from contracts.codec import ContractError, digest
from contracts.search import Commission, Matrix, OperatorUse, SearchSpec
from harness.images import inspect

OPPORTUNITIES = 4
# 自动估算的机会再多也不超过规划一次能比较的行数。
MOST_OPPORTUNITIES = 16
MAX_CANDIDATES = 12
# 反馈改派最多等多久。够一个人看完图再决定，又不至于忘了确认就拖过一天。
WAIT_S = 4 * 3600
# 试排只看排不排得下，资源按足量给，不派发也不占额度。
AMPLE = 10**6


def uses(matrix: Matrix, discovery: bool = True) -> list[OperatorUse]:
    """这次可能派出的全部操作：搜索方向的，和开放发现的。discovery 为假是委托写明不留开放发现。"""
    return [*(use for item in matrix.search_directions for use in item.operators), *(matrix.discovery if discovery else ())]


def ample(matrix: Matrix) -> dict[str, int]:
    """试排用的资源，每一种都按足量给。"""
    return dict.fromkeys({"calls", "images", *(name for use in uses(matrix) for name in use.cost)}, AMPLE)


def freeze(commission: Commission, matrix: Matrix) -> SearchSpec:
    def default(value, fallback):
        return fallback if value is None else value

    # 自动定次数的，份数按每行最大份数留够，免得一行要几份时把机会挤掉。
    each = max((use.outputs for use in uses(matrix, commission.discovery != 0)), default=1)
    if commission.goal and not commission.goal.count:
        raise ContractError("要交付的套数（goal）至少为 1")

    def fixed(opportunities: int, estimate: str | None = None) -> SearchSpec:
        return _spec(commission, matrix, default, opportunities, estimate, default(commission.max_outputs, opportunities * max(each if estimate else 1, 1)))
    if commission.goal and commission.opportunities is None:
        amount, told = arranged(commission, matrix)
        return fixed(amount, told)
    if commission.opportunity_limit is None:
        return fixed(default(commission.opportunities, OPPORTUNITIES))
    if commission.opportunities is not None:
        raise ContractError("机会上限（opportunity_limit）和确定的机会数（opportunities）只能写一个")
    if not commission.opportunity_limit:
        raise ContractError("机会上限至少为 1")
    most = min(commission.opportunity_limit, MOST_OPPORTUNITIES)
    found = cie.wished(matrix, commission.required, default(commission.discovery, 1), commission.seed)
    if not found:
        return fixed(min(OPPORTUNITIES, most))
    amount = start = min(max(found[0], OPPORTUNITIES), most)
    # 各项操作放在一起再试排一次：还有做得成的状态没轮到，就加一次。
    while amount < most and _left(replace(fixed(amount, "试排"), max_outputs=amount * max(each, 1)), matrix):
        amount += 1
    return fixed(amount, (
        f"{found[1]}{f'，合在一起试排再加 {amount - start} 次' if amount > start else ''}。最少 {OPPORTUNITIES} 次，"
        f"委托的上限 {commission.opportunity_limit} 次，规划一次最多 {MOST_OPPORTUNITIES} 次，定为 {amount} 次"))


def arranged(commission: Commission, matrix: Matrix) -> tuple[int, str]:
    """用户只说要交付几套时，安排几次，和怎样算出来的。套数、机会和每次出几份是三件事，不直接互相当。

    不自动补做：全部做完仍不够的照实报缺，要不要再投由用户定。
    """
    goal, least = commission.goal, min((use.outputs for use in uses(matrix, False)), default=1)
    kinds = max(goal.count, commission.kinds or 0)
    enough = -(-kinds // max(least, 1))
    told = f"委托要{cie.RULES[goal.rule]} {goal.count} 套{f'，另约定要有 {kinds} 个实质不同的可选' if kinds > goal.count else ''}，每次至少交 {least} 份，要 {enough} 次"
    if goal.rule == "about" and enough > cie.STAGE:
        enough = -(-enough // cie.STAGE) * cie.STAGE
        told += f"。只说了一个数目，按每批 {cie.STAGE} 次取整批，取达到它又离它最近的一档"
    amount = max(enough, 1 if goal.rule in ("exact", "most") else min(OPPORTUNITIES, MOST_OPPORTUNITIES))
    if amount > enough:
        told += f"，太少不成一轮比较，最少 {amount} 次"
    if commission.opportunity_limit is not None and amount > commission.opportunity_limit:
        amount = commission.opportunity_limit
        told += f"。委托的机会上限只有 {amount} 次，不够做到这个数"
    return amount, f"{told}，定为 {amount} 次"


def chances(commission: Commission) -> str:
    """这份委托最多探索几次，写给起草使用表的一方，免得必保写得比机会还多。"""
    kinds = max(commission.goal.count, commission.kinds or 0) if commission.goal else 0
    most = commission.opportunities or (min(kinds, commission.opportunity_limit or kinds) if commission.goal else min(
        commission.opportunity_limit or OPPORTUNITIES, MOST_OPPORTUNITIES))
    kept = 0 if commission.discovery == 0 else commission.discovery or 1
    return f"这次最多派出 {most} 项任务，每项交给一位创作者" + (f"，有余量时其中 {kept} 项留给开放发现" if kept else "") + f"。必保任务合起来不能超过 {most} 项。"


def _left(spec: SearchSpec, matrix: Matrix) -> bool:
    """资源给足时按这些机会试排，还有没有做得成的状态没轮到。缺判断、排不出的，由规划去说明。"""
    result = cie.plan(spec, matrix, None, ample(matrix))
    return bool(result.plan) and any(item.kind != "infeasible" for item in result.plan.amounts.untried)


def _spec(commission: Commission, matrix: Matrix, default, opportunities: int, estimate: str | None, max_outputs: int) -> SearchSpec:
    names = {item.id: item.same_as or item.id for item in matrix.relations}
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
        separate=commission.separate,
        goal=commission.goal,
        pool=commission.kinds if commission.goal and (commission.kinds or 0) > commission.goal.count else None,
        minor=tuple(sorted({names.get(key, key) for item in (commission.prepared.requirements if commission.prepared else ()) for key in item.minor or ()})),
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
