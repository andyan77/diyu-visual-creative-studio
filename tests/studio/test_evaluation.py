"""离线用原观察独立列预期。只读显示与专业取舍、主类与 Yield 各算各的。"""
import copy
from itertools import combinations, permutations
from pathlib import Path
import sys
import unittest

from test_between import asked, matrix, works
from contracts.codec import dump

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from evaluation.measures import choices, proof, signal, unit_cost
from evaluation.rounds import classify
from evaluation.snapshot import scopes


def packet(values):
    state = works(**values)
    rows = [{"id": k, "task_id": f"t-{k}", "observed": {"effects": dump(v.traits), "response": v.response, "by": v.by, "basis": v.basis, "stand_in": True},
             "verdict": {"verdict": "qualified"}} for k, v in state.features.items()]
    comparisons = [{"pair": [a, b], "relation": key, "level": "confirmed",
                    "result": "same" if x == y else "different"}
                   for a, b in combinations(values, 2)
                   for key, x, y in zip(("front", "layers", "waist"), values[a], values[b])]
    return {"complete": False, "list": rows, "not_listed": [], "comparisons": comparisons,
            "directions": [{"shown": list(values)}], "compared": [{"what": "joint", "pair": ["u", "v"]}]}


class OfflineTest(unittest.TestCase):
    def setUp(self):
        self.values = dict(u=("open", "much", "high"), v=("shut", "little", "low"),
                           w=("shut", "little", "natural"), x=("shut", "little", "low"))
        self.report = packet(self.values)

    def test_same_size_distinct_evidence_and_no_side_effect(self):
        original = copy.deepcopy(self.report)
        for members in permutations(self.values, 3):
            result = scopes(asked(), matrix(), self.report, [], members)
            group = result["visible"]["joint"][0]
            truth = {tuple(sorted((a, b))) for a, b in combinations(members, 2)
                     if all(x != y for x, y in zip(self.values[a], self.values[b]))}
            self.assertEqual(truth, {tuple(x["pair"]) for x in group["witnesses"]})
            self.assertEqual(bool(truth), bool(result["visible"]["studio_between"]))
            self.assertEqual(bool({"u", "v"} - set(members)), bool(result["visible"]["warnings"]))
            for k in ("pool", "delivered"):
                self.assertEqual(len(result[k]["joint"][0]["witnesses"]), 3)
        self.assertEqual(self.report, original)

    def test_actual_list_cannot_borrow_from_pool(self):
        self.report["not_listed"].append(self.report["list"].pop(0))
        found = scopes(asked(), matrix(), self.report, [])
        self.assertEqual(found["delivered"]["joint"][0]["status"], "absent")
        self.assertEqual(found["pool"]["joint"][0]["status"], "confirmed")

    def test_only_possible_pair_and_wrong_version(self):
        def status(**kw):
            return proof(asked(), matrix(), self.report, ["u", "w", "w"], **kw)["joint"][0]["status"]
        self.assertEqual(status(hidden={("u", "waist")}), "unknown")
        self.assertEqual(status(broken={"u"}), "unknown")
        self.assertEqual(status(broken={"x"}), "confirmed")
        self.assertEqual(status(), "confirmed")
        self.report["comparisons"] = []
        self.assertEqual(status(), "unknown")

    def test_unrelated_explanations_do_not_prove_facts(self):
        self.report["list"][0]["proposal"] = "no change"
        self.report["list"][0]["observed"]["basis"] = "all same"
        self.assertEqual(proof(asked(), matrix(), self.report, "uv")["joint"][0]["status"], "confirmed")
        self.report["list"][0]["observed"]["effects"]["waist"]["level"] = "claimed"
        self.assertEqual(proof(asked(), matrix(), self.report, "uv")["joint"][0]["status"], "unknown")

    def test_no_stitching_pairs(self):
        report = packet(dict(a=("open", "much", "low"), b=("shut", "little", "low"),
                             c=("open", "little", "high")))
        self.assertEqual(proof(asked(), matrix(), report, "abc")["joint"][0]["status"], "absent")

    def test_bounds_substitutes_and_history(self):
        quality = dict(a=True, b=True, c=None, d=False)
        edges = {("a", "b"): False, ("a", "c"): True, ("b", "c"): True}
        result = choices(quality, edges)
        self.assertEqual((result["low"], result["high"]), (1, 2))
        self.assertTrue(choices(quality, edges, limit=0)["limited"])
        self.assertIsNone(unit_cost(10, choices(quality, edges, ["a"]))["max"])
        self.assertIsNone(unit_cost(10, choices({}, {}))["min"])
        quality["c"] = True
        self.assertEqual(choices(quality, edges, ["a"])["witness"], ["c"])
        self.assertEqual(unit_cost(12, choices(quality, edges))["min"], 6)

    def test_all_four_conditions_and_unknowns(self):
        def row(c, b, win):
            return {"c": [c, c], "b": [b, b], "a": [5, 5], "best": win}
        rows = [row(2, 1, "?") for _ in range(4)] + [row(1, 1, "c"), row(1, 2, "b")]
        self.assertTrue(signal(rows)["signal"])
        self.assertIsNone(signal(rows[:-1])["signal"])
        rows[0]["b"][1] = 2
        self.assertTrue(signal(rows)["can_flip"])
        self.assertFalse(signal(rows)["signal"])
        rows[0]["b"][1] = 1
        for i, change in ((4, row(1, 2, "c")), (4, row(1, 1, "b")),
                          (5, row(1, 5, "b")), (0, row(1, 1, "?"))):
            self.assertFalse(signal(rows[:i] + [change] + rows[i+1:])["signal"])

    def test_disagreed_class_stays_unknown(self):
        a = {"items": {"c1": {"class": "x", "qualified": "yes"}}, "new": [{"id": "x"}]}
        b = {"items": {"c1": {"class": "y", "qualified": "yes"}}, "new": [{"id": "y"}]}
        self.assertEqual(classify(a, b)["c"], [1, 1])
        b["new"] = []
        self.assertEqual(classify(a, b)["c"], [0, 1])

    def test_unchanged_count_is_not_retention(self):
        from evaluation.measures import retention
        facts = {("a", "b"): True, ("b", "a"): False, ("a", "c"): False}
        self.assertEqual(retention("ac", "bc", facts)["a"], "not_selected")
        self.assertEqual(retention("ac", "bc", facts, mistaken="a")["a"], "loss")
        facts.pop(("b", "a"))
        self.assertEqual(retention("ac", "bc", facts)["a"], "unknown")
        facts["b", "a"] = True
        self.assertEqual(retention("ac", "bc", facts)["a"], "substituted")

    def test_missing_observation_is_not_a_negative(self):
        self.report["list"][0].pop("observed")
        result = proof(asked(), matrix(), self.report, "uv")
        self.assertEqual(result["joint"][0]["status"], "unknown")

    def test_check_actual_receipt(self):
        from tempfile import TemporaryDirectory
        from hashlib import sha256
        import json
        from evaluation.snapshot import endpoint
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            row = dict(id="x", sent="ok", sent_ref=sha256(b"ok").hexdigest(),
                       raw_ref=sha256(b"reply").hexdigest(), asked_images=["a", "b"], got_images=["a", "b"])
            self.assertIsNone(endpoint(home, row))
            path = home / "codex" / "x" / "receipt.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps(dict(received_digest=row["sent_ref"], raw="reply", received_images=["b", "a"])))
            found = endpoint(home, row)
            self.assertTrue(found["text"] and found["answer"])
            self.assertFalse(found["images"])
