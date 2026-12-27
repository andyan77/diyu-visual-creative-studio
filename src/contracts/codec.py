"""严格读取、规范序列化和内容摘要。

读取时多一个字段、少一个字段或类型不符都报出位置，不静默丢弃。
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import json
import types
import typing


# 外部给出的原文，照收照存，可以为空。
Verbatim = typing.NewType("Verbatim", str)


# 类型声明在运行中不变，解析一次就够。
_hints = functools.cache(typing.get_type_hints)


class ContractError(ValueError):
    """输入不合契约。"""


def added(default):
    """后来增加的可选字段。取默认值时不写出，已保存的旧记录因此仍得到原来的摘要。"""
    return dataclasses.field(default=default, metadata={"added": True})


def dump(value):
    if dataclasses.is_dataclass(value):
        return {
            f.name: dump(getattr(value, f.name)) for f in dataclasses.fields(value)
            if not (f.metadata.get("added") and getattr(value, f.name) == f.default)
        }
    if isinstance(value, (list, tuple)):
        return [dump(item) for item in value]
    if isinstance(value, dict):
        return {key: dump(item) for key, item in value.items()}
    return value


def canonical(value) -> str:
    return json.dumps(dump(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def text_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def digest(value) -> str:
    return text_digest(canonical(value))


def parse(kind, data, path: str = ""):
    """按类型声明读取 data。整数一律非负，文本一律非空。已构造的对象与 JSON 走同一套校验。"""
    where = path or getattr(kind, "__name__", "输入")
    origin, args = typing.get_origin(kind), typing.get_args(kind)
    if origin in (typing.Union, types.UnionType):
        if data is None:
            return None
        return parse(next(a for a in args if a is not type(None)), data, path)
    if origin is typing.Literal:
        if data not in args:
            raise ContractError(f"{where} 应为 {'、'.join(map(str, args))} 之一，实际是 {data!r}")
        return data
    if origin is tuple:
        if not isinstance(data, (list, tuple)):
            raise ContractError(f"{where} 应为列表")
        return tuple(parse(args[0], item, f"{where}[{i}]") for i, item in enumerate(data))
    if origin is dict:
        if not isinstance(data, dict):
            raise ContractError(f"{where} 应为键值对象")
        return {parse(str, k, f"{where} 的键"): parse(args[1], v, f"{where}.{k}") for k, v in data.items()}
    if dataclasses.is_dataclass(kind):
        if isinstance(data, kind):
            data = {f.name: getattr(data, f.name) for f in dataclasses.fields(kind)}
        if not isinstance(data, dict):
            raise ContractError(f"{where} 应为键值对象")
        hints, fields = _hints(kind), dataclasses.fields(kind)
        unknown = sorted(set(data) - {f.name for f in fields})
        if unknown:
            raise ContractError(f"{where} 有未知或本版不支持的字段：{'、'.join(unknown)}")
        missing = [
            f.name for f in fields
            if f.name not in data and f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING
        ]
        if missing:
            raise ContractError(f"{where} 缺少字段：{'、'.join(missing)}")
        return kind(**{k: parse(hints[k], v, f"{where}.{k}") for k, v in data.items()})
    if kind is int and (not isinstance(data, int) or isinstance(data, bool) or data < 0):
        raise ContractError(f"{where} 应为非负整数，实际是 {data!r}")
    if kind is bool and not isinstance(data, bool):
        raise ContractError(f"{where} 应为 true 或 false，实际是 {data!r}")
    if kind is Verbatim and not isinstance(data, str):
        raise ContractError(f"{where} 应为文本")
    if kind is str and (not isinstance(data, str) or not data.strip()):
        raise ContractError(f"{where} 应为非空文本")
    return data
