"""Bounded synthetic replay and Stakeholder threshold history."""
import unittest
from pathlib import Path

from gates import fragility, sensitivity as s, review_identity
from gates.harness.files import read
from gates.tests.test_hardened_harness import SyntheticRun
from gates.tests.test_v3_fragility import fixture


def add_priority_hold(d):
    rule = d["rule"]
    rule["inputs"]["roster"] = dict(unit="category", pointer="/roster")
    rule["branches"].insert(0, dict(action="hold", when=[
        dict(input="roster", operator="!=", threshold="met")]))


class Sweep(unittest.TestCase):
    def setUp(self):
        self.d = fixture()["declaration"]
        self.rows = {"edge": fixture()["stage4_result"]}
        self.order = ["hold_steady", "expand"]

    def sweep(self):
        return s.sweep(self.d, self.rows, {"expected_order": {"rate": self.order}})

    def test_worked(self):
        result = self.sweep()
        self.assertEqual(result["tested_values"][0]["points"], 21)
        self.assertEqual(result["branch_transitions"], [{"fixture_id": "edge", "range_id": "rate",
                                                         "at": "80", "from": "hold_steady", "to": "expand"}])
        self.assertFalse(result["unexpected_transitions"])
        self.order.reverse()
        self.assertTrue(self.sweep()["unexpected_transitions"])
        self.order.reverse()
        self.d["rule"]["branches"].insert(0, dict(action="expand", when=[
            dict(input="rate", operator="<", threshold=79.5)]))
        self.assertEqual(len(self.sweep()["unexpected_transitions"]), 1)

    def test_constant_priority_hold(self):
        add_priority_hold(self.d)
        self.rows["edge"].update(roster="failed", action="hold")
        result = self.sweep()
        self.assertFalse(result["branch_transitions"])
        self.assertEqual(result["unexpected_transitions"][0]["to"], "hold")
        self.order.insert(0, "hold")
        self.assertFalse(self.sweep()["unexpected_transitions"])

    def test_coarse(self):
        self.d["ranges"][0].update(lower_change=-1, upper_change=.9999, step=.0001)
        fragility.validate(self.d)
        result = self.sweep()
        self.assertLessEqual(result["tested_values"][0]["points"], 401)
        self.assertEqual(result["branch_transitions"][0]["at"], "80")
        self.assertIn("coarsened", str(result["limitations"]))
        rows = {i: self.rows["edge"] for i in "abcdef"}
        coverage = {"classes": {"boundary_flip": {"fixtures": ["f"]}}}
        self.assertEqual(s.sweep(self.d, rows, coverage)["fixture_ids"], ["f", "a", "b"])


class Replay(SyntheticRun, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.root = self.home/"sweep"
        self.note.write_text("Require 95% in June 2026. Require 80%.")
        self.cli("init", "--brief", self.note, "--db", self.home/"db", "--case-id", "sweep")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        self.design()
        self.d = fixture()["declaration"]
        self.put("stage3/plausible_ranges.json", self.d)
        self.put("stage3/fixtures.json", {"edge": fixture()["stage4_result"]})

    def test_condition_vocabulary_before_lock(self):
        add_priority_hold(self.d)
        self.put("stage3/plausible_ranges_v2.json", self.d)
        rows = {"edge": dict(rate=85, roster="not_met", action="hold")}
        self.put("stage3/fixtures_v2.json", rows)
        self.assertIn("FRAG_RULE_FIXTURE_MISMATCH requires condition status", str(self.gate(3, 1)))
        rows["edge"]["roster"] = "unknown"
        self.put("stage3/fixtures_v3.json", rows)
        self.cli("sensitivity")
        self.review(review_identity.subjects(self.root, 3))
        self.close(3)

    def test_missing_and_unexpected(self):
        with self.fork_run():
            self.assertIn("SENS_MISSING", str(self.gate(3, 1)))
        coverage = dict(schema_version=1, status="declared",
                        classes={k: dict(fixtures=["edge"]) for k in s.adv.INVARIANTS},
                        expected_order={"rate": ["expand", "hold_steady"]})
        self.put("stage3/adversarial.json", coverage)
        self.assertIn("SENS_UNEXPECTED_TRANSITION", self.cli("sensitivity", code=2))
        self.assertIn("SENS_UNEXPECTED_TRANSITION", str(self.gate(3, 1)))
        coverage["expected_order"]["rate"].reverse()
        self.put("stage3/adversarial_v2.json", coverage)
        self.assertIn("SENS_STALE", str(self.gate(3, 1)))
        self.cli("sensitivity")
        self.review(review_identity.subjects(self.root, 3))
        self.close(3)

    def test_replay(self):
        def snapshot():
            return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        before = snapshot()
        path = Path(self.cli("sensitivity").strip())
        self.assertEqual(snapshot(), {**before, path: path.read_bytes()})
        with self.fork_run():
            self.put("stage4/track_a_result.json", "not JSON")
            self.assertEqual(read(path), s.report(self.root))
        self.put("stage3/sensitivity_v2.json", "{")
        self.assertIn("SENS_STALE", str(self.gate(3, 1)))
        self.cli("sensitivity")
        self.review(review_identity.subjects(self.root, 3))
        self.close(3)

    def test_relock(self):
        self.cli("sensitivity")
        self.review(review_identity.subjects(self.root, 3))
        self.close(3)
        with self.fork_run():
            self.d["rule"]["branches"][0]["when"][0]["operator"] = ">"
            self.put("stage3/plausible_ranges_v2.json", self.d)
            self.assertIn("changed", s.check_design(self.root))
            self.d["rule"]["inputs"]["missing"] = dict(locked_value=95, unit="percent")
            self.put("stage3/plausible_ranges_v3.json", self.d)
            self.assertIn("95", s.check_design(self.root))
        self.put("stage3/plausible_ranges_v2.json", fragility.DEFAULT)
        self.cli("sensitivity")
        self.review(review_identity.subjects(self.root, 3), 2)
        self.close(3)
        d = fixture()["declaration"]
        d["rule"]["branches"][0]["when"][0]["threshold"] = 95
        self.put("stage3/plausible_ranges_v3.json", d)
        self.put("stage3/fixtures_v2.json", {"edge": dict(rate=80.1, action="hold_steady")})
        self.cli("sensitivity")
        self.review(review_identity.subjects(self.root, 3), 3)
        self.assertIn("SENS_THRESHOLD_RELOCK", str(self.gate(3, 1)))
        self.put("stage1/stage1_decision_v2.md", "Consider waiting. Required field: id\nRequire 95%.")
        self.note.write_text("Use 95%.")
        self.stakeholder(1)
        self.close(1)
        s.check_design(self.root)
