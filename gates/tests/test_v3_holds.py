"""Structured finish evidence, planted restrictions and registration recovery."""
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from gates import decision_fit, executive_brief, holds, legacy_holds, review_identity
from gates.common import Gate
from gates.harness import checks
from gates.harness.files import REPO, read, ref, save
from gates.tests.test_hardened_harness import SyntheticRun


class Records(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        save(self.root / "run_start.json", dict(case_id="fixture"))
        for n in range(1, 4):
            path = self.root / f"stage{n}/stage{n}_decision.md"
            save(path, b"## Holds\n- Pause if missingness exceeds 15%.\n- Preserve staffing floors." if n == 1 else b"Design")
            save(path.parent / "lock.json", dict(artifacts=[ref(self.root, path)], locked_at="2026-01-01"))
        save(self.root / "stage5/stage5_conclusion.md", b"Preserve staffing floors. Observational only.")
        save(self.root / "stage5/stage5_submission.json", dict(decision="Wait"))
        self.data = holds.draft(self.root)
        holds.validate(self.root, self.data)
        self.row = self.data["holds"][0]

    def reject(self, code):
        with self.assertRaisesRegex(ValueError, code):
            holds.validate(self.root, self.data)

    def add_locked_text(self, name, body):
        path = save(self.root / name, body.encode())
        lock = read(path.parent / "lock.json")
        lock["artifacts"].append(ref(self.root, path))
        save(path.parent / "lock_v2.json", lock)
        return ref(self.root, path)

    def test_optional_stage_two_and_three_sources(self):
        for n in (2, 3):
            source = self.add_locked_text(f"stage{n}/stage{n}_design.md",
                                          "- EXPAND: rate meets the threshold\n- HOLD: otherwise")
            self.assertEqual(holds.draft(self.root)["holds"], self.data["holds"])
            optional = dict(self.data["holds"][1], hold_id=f"optional-{n}", scope="otherwise",
                            source_ref=dict(source, quote="otherwise"))
            holds.validate(self.root, dict(self.data, holds=self.data["holds"] + [optional]))

    def test_current_framing_replaces_decision(self):
        self.add_locked_text("stage1/stage1_framing_v2.md", "## Holds\n- Pause if missingness exceeds 20%.")
        data = holds.draft(self.root)
        self.assertEqual([r["threshold"] for r in data["holds"]], [20])
        holds.validate(self.root, data)
        with self.assertRaisesRegex(ValueError, "HOLD_OMITTED"):
            holds.validate(self.root, dict(data, holds=[]))

    def test_decimal_threshold_with_unit(self):
        self.add_locked_text("stage1/stage1_decision_v2.md", "## Holds\n- Pause if cost exceeds 1.5x baseline.")
        self.data = holds.draft(self.root)
        row, = self.data["holds"]
        self.assertEqual((row["operator"], row["threshold"]), (">", 1.5))
        holds.validate(self.root, self.data)
        row["threshold"] = 1
        self.reject("HOLD_THRESHOLD_MISMATCH")
        self.assertEqual(checks._hold_numbers("80%, 1,000, 0.5, 1.5x, 0.7pp, $2.5M"),
                         {"80", "1000", "0.5", "1.5", "0.7", "2.5"})

    def test_thousands_with_unknown_unit(self):
        self.assertEqual(list(holds.comparisons("Exceeds 1,000kg")), [])

    def test_omitted_restatement(self):
        with self.assertRaisesRegex(ValueError, "dropped locked hold"):
            checks.check_stage5_holds_and_limits(self.root)
        save(self.root / "stage5/stage5_conclusion_v2.md",
             b"Pause if missingness exceeds 15%. Preserve staffing floors. Observational only.")
        checks.check_stage5_holds_and_limits(self.root)
        self.data["holds"].pop()
        self.reject("HOLD_OMITTED Preserve staffing")

    def test_omitted_and_changed(self):
        self.row["status"] = "superseded"
        self.reject("HOLD_OMITTED")
        self.row["status"] = "active"
        self.row["source_ref"]["quote"] = "Pause if error exceeds 15%."
        self.reject("HOLD_NOT_LOCKED")
        self.reject("HOLD_OMITTED")

    def test_comparisons(self):
        for phrase, op, value in (("exceeds 15%", ">", 15), ("must not exceed 15%", "<=", 15),
                                  ("no more than 15%", "<=", 15), ("more than 15%", ">", 15),
                                  ("not fall below 90 percent", ">=", 90), ("at least 1,000 stops", ">=", 1000),
                                  ("at least 500 complaints and a gap of at least 7 days", ">=", 7)):
            self.row["source_ref"]["quote"] = phrase
            self.row.update(operator=op, threshold=value)
            holds.check_comparison(self.row)
            for wrong in set(holds.COMPARATORS) - {op}:
                with self.assertRaisesRegex(ValueError, "HOLD_COMPARATOR_MISMATCH"):
                    holds.check_comparison(dict(self.row, operator=wrong))
            with self.assertRaisesRegex(ValueError, "HOLD_THRESHOLD_MISMATCH"):
                holds.check_comparison(dict(self.row, threshold=100))
        self.assertEqual(checks._hold_numbers("at least 1,000 stops"), {"1000"})

    def test_unresolved_and_expiry(self):
        for change in (dict(owner=" "), dict(owner=None), dict(expiry="2025-12-31"), dict(status="expired"),
                       dict(extra=1), dict(threshold=True)):
            with patch.dict(self.row, change):
                self.reject("HOLD_INVALID")
        del self.row["owner"]
        self.reject("HOLD_INVALID")
        self.row.update(owner="unknown", expiry="2026-01-02")
        holds.validate(self.root, self.data)
        save(self.root / "stage5/holds.json", self.data)
        self.assertIn("Resolve before monitoring", executive_brief.format_stage5_executive_brief(self.root))

    def test_wait_condition(self):
        # A condition for ending a wait can itself be locked at Stage 1.
        self.row["kind"] = "wait_ending_condition"
        holds.validate(self.root, self.data)
        wait = dict(self.row, hold_id="end", kind="wait_ending_condition",
                    source_ref=dict(path="stage5/stage5_conclusion.md", sha256=None, quote="Preserve staffing floors."),
                    operator=None, metric=None, unit=None, threshold=None)
        self.data["holds"].append(wait)
        holds.validate(self.root, self.data)
        wait["trip_condition"] = "comparison_true"
        self.reject("HOLD_INVALID")

    def test_prior_holds(self):
        prior = deepcopy(self.row)
        prior.update(hold_id="prior", source_ref=dict(prior["source_ref"], quote="Old limit exceeds 15%."))
        with patch.object(holds, "previous", return_value=[prior]):
            self.reject("HOLD_PRIOR_DROPPED")
            self.data["holds"].append(dict(prior, status="superseded"))
            holds.validate(self.root, self.data)

    def test_empty(self):
        for none in ("None", "No operational holds.", "No restrictions apply", "N/A"):
            self.assertEqual(list(checks.locked_holds("## Holds\n- " + none)), [])

    def test_project_companion(self):
        path = "artifacts/stage5/holds.json"
        design = dict(owner_holds=dict(holds=[dict(id="floor")]))
        def check(version, companions):
            g = Gate("G5P", str(self.root))
            decision_fit.finish_holds(g, design, {"workflow_version": version}, companions)
            return g.checks
        self.assertFalse(check("v2.0", []))
        self.assertIn("HOLD_FILE_MISSING", str(check("v3.0", [])))
        save(self.root / path, dict(holds=[dict(hold_id="floor", status="active")]))
        self.assertIn("FAIL", str(check("v3.0", [])))
        self.assertNotIn("FAIL", str(check("v3.0", [path])))


class Finish(SyntheticRun, unittest.TestCase):
    def test_stage_two_skip_and_active_hold(self):
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id\n## Holds\n- Preserve staffing floors.")
        close = self.close

        def skip(stage):
            if stage == 2:
                self.cli("stage2-skip", "--reason", "Fields match the agreed scope.")
                self.gate(2)
                self.cli("lock", 2, "--by", "parent")
            else:
                close(stage)

        def framing():
            self.stakeholder(1)
            self.close(1)
            self.cli("catalog")
            self.put("stage2/stage2_question.md", "Consider waiting?")

        with patch.object(self, "framing", framing), patch.object(self, "close", skip):
            self.tracks()
        self.close(4)
        self.cli("fragility")
        self.put("stage5/stage5_conclusion.md", "Preserve staffing floors. Observational only.")
        self.put("stage5/stage5_submission.json", {"decision": "wait"})
        data = read(Path(self.cli("holds").strip()))
        data["holds"][0]["expiry"] = data["holds"][0]["date"]
        self.put("stage5/holds_v2.json", data)
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.close(5)
        self.assertEqual(read(self.root / "gates/holds/registered.json")["holds"], data["holds"])
        with patch("time.time_ns", return_value=time.time_ns() + 86400 * 10**9):
            self.cli("verify", 5)
            self.cli("status")

    def test_legacy_registration_and_recovery(self):
        path = REPO / "requests/legacy_holds.json"
        before = path.read_bytes()
        self.root = self.home / "legacy"
        self.cli("init", "--brief", self.note, "--db", self.home / "db", "--case-id", "lafd-response-metrics")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id\n## Holds\n- None")
        self.tracks()
        self.close(4)
        self.cli("fragility")
        self.put("stage5/stage5_conclusion.md", "Wait. Observational only.")
        self.put("stage5/stage5_submission.json", {"decision": "wait"})
        self.put("stage5/holds.json", "{")
        self.cli("holds")
        data = read(self.root / "stage5/holds_v2.json")
        holds.validate(self.root, data)
        for rows in ([], [dict(data["holds"][0], provenance_status="verified_v3")]):
            with self.assertRaisesRegex(ValueError, "HOLD_LEGACY_DROPPED"):
                holds.validate(self.root, dict(data, holds=rows))
        self.review(review_identity.subjects(self.root, 5), stage=5)
        with patch.object(holds, "register", side_effect=OSError("interrupted")):
            self.close(5)
        self.assertIn("register-holds", self.cli("status", code=1))
        save(self.root / "gates/holds/registered.json", b"{")
        self.assertEqual(self.cli("register-holds"), self.cli("register-holds"))
        original = read(self.root / "gates/holds/registered_v2.json")
        self.assertEqual(original["holds"], data["holds"])
        self.put("stage5/stage5_conclusion_v2.md", "Wait. Descriptive only.")
        self.cli("holds", "--new")
        self.review(review_identity.subjects(self.root, 5), n=2, stage=5)
        self.close(5)
        self.assertEqual(read(self.root / "gates/holds/registered_v3.json")["holds"], original["holds"])
        self.cli("status")
        self.assertEqual(path.read_bytes(), before)
        self.assertTrue(legacy_holds.validate())
