"""The Analyst receives one request, after the finish gate passes."""
import unittest

from gates.harness.files import REPO
from gates.tests.test_v31_plumbing import Current


class Procedure(Current, unittest.TestCase):
    def test_corrected_threshold_is_a_stakeholder_choice(self):
        self.stakeholder(1)
        self.put("stage1/stage1_decision.md", "Consider waiting. Require 87%.\nSIDE_METRIC none")
        receipt = self.gate(1, 1)
        self.assertIn("Stakeholder's corrected value", str(receipt))

    def test_contact_and_command_order(self):
        docs = REPO / "docs"
        prompts = (docs / "orchestration_templates.md").read_text().split("## Confirmations")[1]
        self.assertNotIn("owner", prompts.split("After Stage 5")[0].lower())
        guide = (docs / "hardened_harness.md").read_text().split("```sh")[1].split("```")[0]
        for n in (3, 4):
            self.assertLess(guide.index(f'identity "$run" --stage {n}'), guide.index(f'gate "$run" {n}'))
            self.assertLess(guide.index(f'gate "$run" {n}'), guide.index(f'lock "$run" {n}'))
        for file in ("stages", "judgment_checks", "roles/parent", "roles/coordinator", "roles/lead-designer"):
            with self.subTest(file=file):
                self.assertNotRegex((docs / (file + ".md")).read_text(),
                                    r"(?i)ask(?:ing)? the owner|escalate to the owner|go to the owner|"
                                    r"open question to the owner|put to the owner at Stage 2|for the parent to put to the owner|"
                                    r"hand the escalation to the parent for the owner")

    def test_repair_cap_stops_with_parent(self):
        from gates import repair
        from gates.common import Gate
        (self.root / "artifacts").mkdir()
        repair.open_defect(self.root, "d", "G3", "Missing definition")
        for _ in range(repair.CAP):
            repair.record_attempt(self.root, "d", "builder", False)
        gate = Gate("G3", self.root)
        repair.cap_checks(gate)
        self.assertEqual(gate.extra["escalate"], ["d"])
        self.assertIn("Parent", str(gate.checks))
        with self.assertRaisesRegex(repair.RepairCapExceeded, "Parent"):
            repair.record_attempt(self.root, "d", "builder", True)

    def test_missing_mapping_returns_to_parent_with_evidence(self):
        from gates import derivability
        from gates.common import Gate, ref_of
        (self.root / "artifacts").mkdir()
        item = dict(id="zone", stage="2", item="Time zone", search_terms=["June"], derivable=False,
                    resolution="returned_to_parent", not_derivable_reason="No local zone in the dictionary",
                    escalated_at="2026-06-01T12:00:00Z",
                    term_hits_reviewed=[dict(path="input/brief.md", why_not_derivable="Month only")])

        def checked(**changes):
            self.put(derivability.INDEX, dict(public_sources=[ref_of(self.root, "input/brief.md")],
                                              items=[dict(item, **changes)]))
            gate = Gate("GD", self.root)
            derivability.derivability_checks(gate, self.root)
            return gate.result()["result"]
        self.assertEqual(checked(), "PASS")
        for invalid in (dict(term_hits_reviewed=[]), dict(escalated_at=""), dict(not_derivable_reason=""),
                        dict(resolution="continued")):
            self.assertEqual(checked(**invalid), "FAIL")

    def test_new_runs_use_stakeholder_locks(self):
        guide = (REPO / "docs/hardened_harness.md").read_text()
        self.assertNotIn('lock "$run" 2 --by parent', guide)
        self.assertIn('lock "$run" 2 --by stakeholder', guide)
