"""把用户委托补齐默认值，冻结成 SearchSpec。默认值见架构第 4.1 节。"""

from __future__ import annotations

from contracts.codec import digest
from contracts.search import Commission, Matrix, SearchSpec

OPPORTUNITIES = 4
MAX_CANDIDATES = 12


def freeze(commission: Commission, matrix: Matrix) -> SearchSpec:
    def default(value, fallback):
        return fallback if value is None else value

    opportunities = default(commission.opportunities, OPPORTUNITIES)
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
        mode="PREPLAN",
        opportunities=opportunities,
        max_outputs=default(commission.max_outputs, opportunities),
        max_candidates=default(commission.max_candidates, MAX_CANDIDATES),
        # 架构默认留 1 次开放发现。该能力在 I3 接入，此前默认按 0。
        discovery=default(commission.discovery, 0),
        seed=commission.seed,
    )
