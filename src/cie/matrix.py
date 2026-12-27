"""C01 矩阵解析：把专业声明归一成规范关系，等义拆列、合列、换序都得到同一结果。"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace

from contracts.codec import ContractError, digest, parse
from contracts.review import ABSENT, UNKNOWN
from contracts.search import DeliveryDirection, Direction, Matrix, Relation, SharedDefault, TaskSpec, View

DIMENSION_TYPES = {"open", "number", "interval", "ordinal", "category", "set"}
OPERATORS = ("Vary", "Invert", "Relax", "Reframe", "Transfer", "Recombine")
PARAMETERS = {
    "viewpoint", "domain_distance", "abstraction", "mechanism",
    "open_value", "radicality", "temporal_shift", "system_boundary",
}


class Unsupported(Exception):
    """遇到本版不支持的必需能力。"""


@dataclass(frozen=True)
class CanonicalMatrix:
    relations: dict[str, Relation]
    directions: tuple[Direction, ...]
    defaults: dict[str, SharedDefault]
    delivery: dict[str, DeliveryDirection]
    views: dict[str, View]

    @property
    def key_relations(self) -> dict[str, Relation]:
        """声明了作用类的关系，候选之间只比较这些。"""
        return {key: item for key, item in self.relations.items() if item.effects}

    def needed(self, task: TaskSpec) -> tuple[str, ...]:
        """看清这项任务的结果所必需的视图。"""
        return self.views_of((task.relation, *task.links))

    def views_of(self, relations) -> tuple[str, ...]:
        """看清这些关键关系要用的视图，按矩阵声明的次序。"""
        used = {view for key in relations if key in self.key_relations for view in self.relations[key].views}
        return tuple(key for key in self.views if key in used)


def _index(items, kind: str) -> dict:
    repeated = [key for key, count in Counter(item.id for item in items).items() if count > 1]
    if repeated:
        raise ContractError(f"{kind}标识重复：{'、'.join(repeated)}")
    return {item.id: item for item in items}


def _known(ids, table, where: str) -> None:
    missing = sorted(set(ids) - set(table))
    if missing:
        raise ContractError(f"{where} 引用了不存在的 {'、'.join(missing)}")


def frozen(matrix, ref: str) -> CanonicalMatrix:
    """各入口都从这里取矩阵，只认本次搜索冻结的那份。"""
    matrix = parse(Matrix, matrix)
    if digest(matrix) != ref:
        raise ContractError("矩阵与本次搜索冻结的版本不一致")
    return normalize(matrix)


def normalize(matrix: Matrix) -> CanonicalMatrix:
    dimensions = _index(matrix.dimensions, "维度")
    relations = _index(matrix.relations, "关系")
    defaults = _index(matrix.shared_defaults, "共同默认")
    directions = _index(matrix.search_directions, "搜索方向")
    views = _index(matrix.views, "视图")
    if not directions:
        raise ContractError("矩阵没有搜索方向")

    types: dict[str, set[str]] = {}
    for item in dimensions.values():
        if item.same_as and getattr(dimensions.get(item.same_as), "same_as", None):
            raise ContractError(f"维度 {item.id} 的 same_as 应直接指向规范维度")
        types.setdefault(item.same_as or item.id, set()).add(item.type)

    canonical: dict[str, Relation] = {}
    for item in relations.values():
        if not item.dimensions:
            raise ContractError(f"关系 {item.id} 没有观察维度")
        _known(item.dimensions, dimensions, f"关系 {item.id}")
        merged = tuple(sorted({dimensions[d].same_as or d for d in item.dimensions}))
        for name in merged:
            if len(types[name]) > 1:
                raise ContractError(f"等义维度 {name} 的类型不一致：{'、'.join(sorted(types[name]))}")
            if not types[name] <= DIMENSION_TYPES:
                raise Unsupported(f"关系 {item.id} 需要的维度类型 {'、'.join(types[name])} 本版不支持")
        _known(item.views, views, f"关系 {item.id}")
        if item.views and (item.confirmed_by == "text" or not item.effects):
            raise ContractError(f"关系 {item.id} 写了 views，须同时声明作用类，并以画面确证")
        if views and item.effects and not item.views and item.confirmed_by != "text":
            raise ContractError(f"关系 {item.id} 要靠画面确证，却没有写明看清它要哪些 views。文字就能确证的，请写明 confirmed_by 为 text")
        canonical[item.id] = replace(item, dimensions=merged)
    for item in relations.values():
        if item.same_as:
            _known([item.same_as], relations, f"关系 {item.id} 的 same_as")
            target = canonical[item.same_as]
            if target.same_as or target.dimensions != canonical[item.id].dimensions:
                raise ContractError(f"关系 {item.id} 与 {item.same_as} 的观察维度不同，不能声明等义")
            if item.effects:
                raise ContractError(f"关系 {item.id} 与 {item.same_as} 等义，作用类只在后者声明")
        if {effect.id for effect in item.effects} & {UNKNOWN, ABSENT}:
            raise ContractError(f"关系 {item.id} 的作用类不能叫 {UNKNOWN} 或 {ABSENT}")
        _index(item.effects, f"关系 {item.id} 的作用类")

    for item in defaults.values():
        _known(item.directions, directions, f"共同默认 {item.id}")
    for direction in directions.values():
        _known([direction.relation], relations, f"搜索方向 {direction.id}")
        if not direction.operators:
            raise ContractError(f"搜索方向 {direction.id} 没有允许的操作")
        for use in direction.operators:
            _check_operator(direction, use, relations, defaults)

    def name(relation: str) -> str:
        return relations[relation].same_as or relation

    return CanonicalMatrix(
        relations={key: value for key, value in canonical.items() if not value.same_as},
        directions=tuple(
            replace(
                direction,
                relation=name(direction.relation),
                operators=tuple(
                    replace(use, links=tuple(sorted({name(link) for link in use.links}))) for use in direction.operators
                ),
            )
            for _, direction in sorted(directions.items())
        ),
        defaults=defaults,
        delivery=_delivery(matrix, relations, canonical, name),
        views=views,
    )


def _delivery(matrix, relations, canonical, name) -> dict[str, DeliveryDirection]:
    found = _index(matrix.delivery_directions, "交付方向")
    for item in found.values():
        where = f"交付方向 {item.id}"
        if len(item.level) != 2 or item.level[0] != "L" or not item.level[1].isdigit():
            raise ContractError(f"{where} 的层级应写作 L1、L2 等，实际是 {item.level}")
        if item.parent:
            _known([item.parent], found, where)
            if found[item.parent].level >= item.level:
                raise ContractError(f"{where} 的层级应比上级 {item.parent} 更细")
        _known(item.relations, relations, where)
        bare = [key for key in item.relations if not canonical[name(key)].effects]
        if bare or not item.relations:
            raise ContractError(f"{where} 引用的关系须声明作用类：{'、'.join(bare) or '没有引用关系'}")
    return {
        key: replace(item, relations=tuple(sorted({name(relation) for relation in item.relations})))
        for key, item in sorted(found.items())
    }


def _check_operator(direction, use, relations, defaults) -> None:
    where = f"搜索方向 {direction.id} 的 {use.op}"
    if use.op not in OPERATORS:
        raise Unsupported(f"{where} 不是本版支持的操作")
    if set(use.parameters) - PARAMETERS:
        raise Unsupported(f"{where} 含本版不支持的参数：{'、'.join(sorted(set(use.parameters) - PARAMETERS))}")
    if not all(use.parameters.values()):
        raise ContractError(f"{where} 有参数没有取值")
    if (use.op == "Relax") != bool(use.opens):
        raise ContractError(f"{where}：Relax 必须写明 opens，其他操作不得写")
    if use.opens:
        _known([use.opens], defaults, where)
        if direction.id not in defaults[use.opens].directions:
            raise ContractError(f"{where} 要打开的 {use.opens} 并不作用于该方向")
    _known(use.links, relations, where)
    if not use.outputs:
        raise ContractError(f"{where} 的 outputs 至少为 1")
    if "calls" in use.cost:
        raise ContractError(f"{where} 的 calls 由份数算出，不在 cost 中填写")
