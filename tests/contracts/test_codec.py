import unittest
from dataclasses import replace

from contracts.codec import ContractError, digest, dump, parse
from contracts.execution import Grant
from contracts.search import Commission

COMMISSION = {
    "schema": "commission/1", "id": "c", "version": "1", "project": "p", "lead": "主责", "text": "委托",
    "fixed": [{"id": "logo", "text": "标识不变"}],
}


class CodecTest(unittest.TestCase):
    def test_round_trip_keeps_content_and_digest(self):
        first = parse(Commission, COMMISSION)
        again = parse(Commission, dump(first))
        self.assertEqual(first, again)
        self.assertEqual(digest(first), digest(again))
        self.assertEqual(first.fixed[0].text, "标识不变")

    def test_rejects_with_location(self):
        bad = {
            "未知或本版不支持的字段：stop_after": {**COMMISSION, "stop_after": 2},
            "缺少字段：text": {k: v for k, v in COMMISSION.items() if k != "text"},
            "Commission.text 应为非空文本": {**COMMISSION, "text": "  "},
            "Commission.opportunities 应为非负整数": {**COMMISSION, "opportunities": -1},
            "Commission.seed 应为非负整数": {**COMMISSION, "seed": True},
            "Commission.schema 应为 commission/1": {**COMMISSION, "schema": "commission/9"},
            "Commission.fixed[0] 缺少字段：text": {**COMMISSION, "fixed": [{"id": "logo"}]},
        }
        for message, data in bad.items():
            with self.subTest(message), self.assertRaises(ContractError) as caught:
                parse(Commission, data)
            self.assertIn(message, str(caught.exception))

    def test_objects_are_checked_like_json(self):
        """直接传入已构造的对象，与传 JSON 走同一套校验，嵌套的也不例外。"""
        good = parse(Commission, COMMISSION)
        self.assertEqual(parse(Commission, good), good)
        for message, data in {
            "Commission.seed 应为非负整数": replace(good, seed=-1),
            "Commission.fixed[0].text 应为非空文本": replace(good, fixed=(replace(good.fixed[0], text=" "),)),
            "Commission.fixed[0].id 应为非空文本": {**COMMISSION, "fixed": [replace(good.fixed[0], id="")]},
        }.items():
            with self.subTest(message), self.assertRaises(ContractError) as caught:
                parse(Commission, data)
            self.assertIn(message, str(caught.exception))

    def test_limits_must_be_whole_numbers(self):
        grant = {
            "schema": "grant/1", "id": "g", "operator": "o", "project": "p", "uses": ["ideation"],
            "limits": {"calls": 1.5}, "concurrency": 1, "request_timeout_s": 1, "reconcile_s": 1, "valid_s": 1,
        }
        with self.assertRaisesRegex(ContractError, "Grant.limits.calls"):
            parse(Grant, grant)
