"""需要主责回答的问题，以及各入口共用的核对。"""

from __future__ import annotations

import functools

from cie.matrix import Unsupported
from contracts.codec import ContractError, digest
from contracts.search import Question, SearchSpec


def question(kind: str, subject: str, text: str, spec: SearchSpec, *contents, by: str | None = None) -> Question:
    """ID 由问题种类、对象和材料算出。委托和材料不变就是同一个问题，换运行也不必再问。by 缺省为主责。"""
    materials = (spec.commission_ref, *(item if isinstance(item, str) else digest(item) for item in contents))
    return Question("Q-" + digest([kind, subject, materials])[:16], kind, subject, text, by or spec.lead, materials)


class Answers:
    """按问题取判断。只认 by 作出的，取不到就记入 needs，用到的记入 used。by 为空时由调用方核对是谁作出的。"""

    def __init__(self, by: str | None, answers):
        self.known, self._needs, self._used = {}, {}, {}
        for item in answers:
            if by and item.by != by:
                raise ContractError(f"判断 {item.question_id} 应由{by}作出，实际是 {item.by}")
            if self.known.setdefault(item.question_id, item) != item:
                raise ContractError(f"问题 {item.question_id} 给了两份不同的判断")

    def get(self, asked: Question):
        found = self.known.get(asked.id)
        (self._needs if found is None else self._used)[asked.id] = asked
        return found

    @property
    def needs(self) -> tuple[Question, ...]:
        return tuple(self._needs.values())

    @property
    def used(self) -> tuple[str, ...]:
        return tuple(self._used)


def answered(result):
    """输入不合约或不支持时，按约定返回状态和原因。"""
    def wrap(function):
        @functools.wraps(function)
        def call(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except ContractError as error:
                return result("INVALID_INPUT", reasons=(str(error),))
            except Unsupported as error:
                return result("UNSUPPORTED", reasons=(str(error),))
        return call
    return wrap
