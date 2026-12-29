"""RC2 views and controls. The sealed run is only ever opened for reading."""
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from gates import executive_brief as brief, stage1_advisor, stakeholder
from gates.harness import catalog, checks, evidence
from gates.tests import test_hardened_harness as harness

LAFD = Path(os.environ["V2_LAFD_RUN_DIR"]) if os.environ.get("V2_LAFD_RUN_DIR") else Path("__unavailable__")


class ExecutiveTests(unittest.TestCase):
    def test_plain_recap(self):
        text = brief.format_stage1_executive_brief(
            ["[BRIEF] Compare Frame A", "It preserves Option A", "[SOURCE: memo] Check the scope"],
            ["[PROPOSED from BRIEF] Keep the cap", "[INDEX: case] Exclude Canada"],
            "Frame A: Review expansion", "8% PARAM limit 8%", "Canada", "Frame B: Wait")
        self.assertNotRegex(text, r"\[|PARAM|Frame [AB]")
        self.assertIn("Option A", text)
        self.assertIn("Alternative approach: Wait", text)
        recap = stage1_advisor.Recap.read(text.splitlines()[-4:])
        self.assertEqual(recap.details, "8%")
        self.assertEqual(recap.frame, "Recommended approach: Review expansion")
        stage1_advisor.validate_frame(recap, {}, "Review expansion.")
        with self.assertRaises(ValueError):
            stage1_advisor.validate_frame(recap, {}, "Review staffing.")
        with self.assertRaises(ValueError):
            stage1_advisor.Recap.read(text.replace("Review expansion", "I recommend firing staff").splitlines()[-4:])

    def test_sanity_check(self):
        text = brief.format_stage2_executive_check("[BRIEF] Region missing", "Frame B cannot work",
                                                   "Use country\ninstead")
        self.assertNotRegex(text, r"\n|Frame B|BRIEF")
        self.assertIn("Use country instead", text)

    def test_confirmation(self):
        for stage in (1, 2, 5):
            for words in ("Let's lock it in", "Looks good, go ahead", "Confirmed", "Yes, lock it",
                          "Approved, proceed", "That matches, go ahead", "Looks good, lock it in",
                          "Sounds good, go ahead", "Go ahead and lock it in", "Yes, confirmed", "Approved — proceed"):
                self.assertTrue(stakeholder.plain_lock(words, stage), (stage, words))
            for words in ("Looks good, except...", "Maybe", "Let me think", "Hold on", "Wait", "Not yet",
                          "Yes, but...", "Looks good if...", "Approved pending...", "Confirmed?",
                          "Wait a second, lock it", "Approved, but wait", "Maybe lock it"):
                self.assertFalse(stakeholder.plain_lock(words, stage), (stage, words))
        with patch.object(evidence, "validate_run"), patch.object(evidence, "current", return_value=({}, {})):
            with self.assertRaisesRegex(ValueError, "signed off"):
                evidence.signoff(Path("."), "Approved, proceed")

    def test_schema(self):
        schema = {"objects": [{"type": "table", "name": "sales", "columns": [{"name": "price"}]}]}
        detect = checks.detect_stage2_material_surprise
        self.assertFalse(detect("Required table: sales\nRequired field: sales.price", schema, "No surprises"))
        for text in ("Required table: orders", "Required fields: price, units", "Required column: orders.price"):
            self.assertTrue(detect(text, schema), text)
        self.assertTrue(detect("", schema, "Unexpected grain"))
        self.assertTrue(detect("Required field: price", {"objects": []}))
        self.assertFalse(detect("Required table: sales", {"tables": {"sales": ["price"]}}))

    @unittest.skipUnless(LAFD.is_dir(), "sealed LAFD evidence unavailable")
    def test_sealed_run(self):
        def snapshot():
            return {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in LAFD.rglob("*")}
        before = snapshot()
        checks.check_stage5_holds_and_limits(LAFD)
        text = brief.format_analyst_signoff_brief(LAFD)
        for expected in ("6 recorded attempts", "SHA-256 verified unchanged", "Stage 4 FAIL",
                         "invalid track_b command", "design revised", "5 fixtures per track", "live parity passed",
                         "Blocking defects: 0", "Non-blocking notes: 12", "Option C", "signed off"):
            self.assertIn(expected, text)
        self.assertEqual(text.count("strace present"), 2)
        executive = brief.format_stage5_executive_brief(LAFD)
        for expected in ("15%", "100%", "172,112", "Life-safety", "stage5/stage5_conclusion.md"):
            self.assertIn(expected, executive)
        self.assertNotRegex(executive, r"PARAM|Frame [AB]|\[BRIEF\]")
        self.assertEqual(snapshot(), before)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.h = harness.Harness()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.root = self.h.root

    def test_skip_gate_lock_replay(self):
        h = self.h
        h.stakeholder(1)
        h.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        h.close(1)
        h.cli("catalog")
        h.put("stage2/stage2_question.md", "Consider waiting?")
        h.cli("stage2-skip", "--reason", "Fields and grain match the agreed scope.")
        h.gate(2)
        h.cli("lock", 2, "--by", "stakeholder", "--approval", "Approved", code=2)
        h.cli("lock", 2, "--by", "parent")
        h.cli("verify", 2)
        timing = (self.root / "timings.log").read_bytes()
        self.assertIn("No executive check", h.cli("exec-brief", "--stage", 2))
        self.assertIn("Recommended approach", h.cli("exec-brief", "--stage", 1))
        self.assertEqual(timing, (self.root / "timings.log").read_bytes())

    def test_surprise_requires_exchange(self):
        h = self.h
        h.framing()
        h.put("stage2/notes.md", "Structural surprise: missing required column")
        with self.assertRaisesRegex(ValueError, "earlier Stage 2 log exists"):
            checks.record_stage2_no_surprise_skip(self.root, "Matches")
        h.put("logs/stakeholder/stage2_v2.md", checks.SKIP + "\nSchema confirmed: Matches")
        self.assertIn("earlier Stage 2 log exists", str(h.gate(2, 1)))
        h.put("logs/stakeholder/stage2_v3.md", "Surprise: Missing region\nImpact: Cannot split\nHandling: Pool")
        h.gate(2)
        h.cli("lock", 2, "--by", "parent", code=2)
        h.cli("lock", 2, "--by", "stakeholder", "--approval", "Approved — proceed")
        self.assertIn("Cannot split", h.cli("exec-brief", "--stage", 2))
        with self.assertRaises(ValueError):
            checks.stage2_skip(checks.SKIP)

    def test_blind_scan(self):
        h = self.h
        h.stakeholder(1)
        h.cli("catalog")
        h.put("stage2/stage2_question.md", "Consider waiting?")
        h.put("stage1/stage1_decision.md", "PARAM budget 1000\nPARAM threshold 15\nPARAM ratio 1.5\nPARAM days 90")
        ids = "claude-opus-5-6 claude-sonnet-4-5 gpt-5.4 gpt-4o o3-mini v2.0.0 v2.0.0-rc2 v2.0.0-stage1-rc1 rc24.1"
        for name in ("stage1/notes.md", "stage2/notes.md", "stage3/notes.md", "logs/notes.md"):
            h.put(name, ids + "\n1,000 $1,000 15% 15-day 1.5x 1.50 1.50x 90-day 90-days 95.00%")
        def validate():
            catalog.validate(checks.catalog_root(self.root, 3), 3)
        validate()
        for leak in ("867,984", "172,112", "0.93%", "342.5", "42 rows", "count | 500", "15 rows",
                     "count | 15", "90.01", "1,50", "15.5x", "gpt-4o and 12345",
                     "90% of incidents lack arrival times", "95 incidents", "gpt-867984", "rc172112", "o867984"):
            h.put("logs/extra.md", leak)
            with self.assertRaisesRegex(ValueError, "possible live statistic", msg=leak):
                validate()

    def test_model_names_in_decision(self):
        h = self.h
        h.stakeholder(1)
        h.put("stage1/stage1_decision.md", "Consider waiting. Reviewed by claude-opus-5-6 and gpt-5.4.")
        h.gate(1)

    def test_descriptive_frame_and_natural_lock(self):
        h = self.h
        log = h.advisor(h.note.read_text()).replace("A — Consider", "Recommended approach: Consider")
        h.put("logs/stakeholder/stage1.md", log)
        h.gate(1)
        h.cli("lock", 1, "--by", "stakeholder", "--approval", "Let's lock it in")
        h.cli("verify", 1)

    def test_holds_and_limits(self):
        h = self.h
        h.put("stage1/stage1_decision.md", "## Holds\n- Preserve dispatch priority\n## Scope\nHOLD: Keep staffing floors")
        h.put("stage5/stage5_submission.json", {"holds": ["dispatch_priority_untouched"]})
        h.put("stage5/stage5_conclusion.md", "Staffing floors remain unchanged. Non-causal.")
        checks.check_stage5_holds_and_limits(self.root)
        h.put("stage5/stage5_conclusion_v2.md", "Non-causal.")
        with self.assertRaisesRegex(ValueError, "staffing floors"):
            checks.check_stage5_holds_and_limits(self.root)
        h.put("stage5/stage5_conclusion_v3.md", "Keep staffing floors.")
        with self.assertRaisesRegex(ValueError, "limits"):
            checks.check_stage5_holds_and_limits(self.root)

    def test_substantive_conclusion_without_holds(self):
        h = self.h
        h.put("stage5/stage5_submission.json", {"decision_action": "Expand"})
        h.put("stage5/stage5_conclusion.md", "We recommend expanding to all sites. " * 4)
        with self.assertRaisesRegex(ValueError, "limits"):
            checks.check_stage5_holds_and_limits(self.root)
        h.put("stage5/stage5_conclusion_v2.md", "We recommend expanding. This does not establish causation.")
        checks.check_stage5_holds_and_limits(self.root)

    def test_synthetic_signoff(self):
        h = self.h
        h.put("stage5/stage5_submission.json", {"decision_action": "PAUSE_PILOT", "results": {"calls": 23, "days": 4}})
        h.put("stage5/stage5_conclusion.md", "Limits: This is descriptive only.")
        h.put("stage5/stage5_claude_critique.md", "VERDICT: PASS\n## Minor notes\n- Fix wording")
        h.put("logs/track_b_codex.json", {"tool": "Grok"})
        h.put("logs/track_b_codex.strace", 'openat(AT_FDCWD, "track_a.sql", O_RDONLY) = 3')
        h.put("gates/stage1_gate.json", {"verdict": "FAIL", "manual_override": True})
        timing = (self.root / "timings.log").read_bytes()
        text = h.cli("signoff-brief")
        for expected in ("Stage 1 FAIL", "overrides recorded: 1", "Grok fallback recorded", "cross-access",
                         "Non-blocking notes: 1", "Fix wording", "Pause pilot"):
            self.assertIn(expected, text)
        self.assertIn("Calls — 23", h.cli("exec-brief", "--stage", 5))
        self.assertEqual(timing, (self.root / "timings.log").read_bytes())
        db = self.root / "input/data.sqlite"
        db.chmod(0o644)
        db.write_bytes(b"changed")
        self.assertIn("mismatch", h.cli("signoff-brief"))

    def test_claude_review_regressions(self):
        h = self.h
        # 1. Stage 2 skip refuses when zero Stage 1 schema tables/fields are declared
        h.put("stage1/stage1_decision.md", "Consider waiting.")
        h.stakeholder(1)
        h.close(1)
        h.cli("catalog")
        h.put("stage2/stage2_question.md", "Consider waiting?")
        with self.assertRaisesRegex(ValueError, "declared Stage 1 table or field"):
            checks.record_stage2_no_surprise_skip(self.root, "Schema matches")

        # 2. Holds check catches reversal verbs, changed hold numbers, exact short restatements, and empty/negated limits
        h.put("stage1/stage1_decision.md",
              "## Operational Holds\n- Keep staffing floors above 90 percent\n- Preserve the locked rules")
        h.put("stage5/stage5_submission.json", {"decision_action": "HOLD"})
        # Reversal verb fails
        h.put("stage5/stage5_conclusion.md", "We recommend cutting staffing floors above 90 percent. Preserve the locked rules. Doesn't prove causation.")
        with self.assertRaisesRegex(ValueError, "staffing floors"):
            checks.check_stage5_holds_and_limits(self.root)
        # Changed number fails
        h.put("stage5/stage5_conclusion_v2.md", "Keep staffing floors above 120 percent. Preserve the locked rules. Doesn't prove causation.")
        with self.assertRaisesRegex(ValueError, "staffing floors"):
            checks.check_stage5_holds_and_limits(self.root)
        # Negated limits fails
        h.put("stage5/stage5_conclusion_v3.md", "Keep staffing floors above 90 percent. Preserve the locked rules. There are no limitations.")
        with self.assertRaisesRegex(ValueError, "limits"):
            checks.check_stage5_holds_and_limits(self.root)
        # Empty ## Limits heading fails
        h.put("stage5/stage5_conclusion_v4.md", "Keep staffing floors above 90 percent. Preserve the locked rules.\n## Limits\n")
        with self.assertRaisesRegex(ValueError, "limits"):
            checks.check_stage5_holds_and_limits(self.root)
        with self.assertRaisesRegex(ValueError, "empty limits section"):
            brief.format_stage5_executive_brief(self.root)
        # Bulleted ## Limits section passes and is carried into Stage 5 executive brief
        h.put("stage5/stage5_conclusion_v5.md",
              "Keep staffing floors above 90 percent. Preserve the locked rules.\n## Limits\n- Observational data doesn't prove causation.\n- Missing dates prevent timing estimates.")
        checks.check_stage5_holds_and_limits(self.root)
        exec5 = brief.format_stage5_executive_brief(self.root)
        self.assertIn("Observational data doesn't prove causation", exec5)
        self.assertIn("Missing dates prevent timing estimates", exec5)

        # 3. Sign-Off Brief uses latest track_b_codex_v2.json, handles '- None', and withholds sign-off on flagged trace
        h.put("stage5/stage5_claude_critique.md", "VERDICT: PASS\n## Blocking defects\n- None\n## Minor notes\n- Check note")
        h.put("logs/track_b_codex.json", {"tool": "codex"})
        h.put("logs/track_b_codex.strace", 'openat(AT_FDCWD, "data.sqlite", O_RDONLY) = 3')
        h.put("logs/track_b_codex_v2.json", {"tool": "codex"})
        h.put("logs/track_b_codex_v2.strace", 'openat(AT_FDCWD, "track_a.sql", O_RDONLY) = 3')
        h.put("gates/stage5_gate.json", {"verdict": "PASS", "checks": [{"status": "PASS"}]})
        signoff = h.cli("signoff-brief")
        self.assertIn("track_b_codex_v2 strace inspect possible cross-access", signoff)
        self.assertIn("Blocking defects: 0", signoff)
        self.assertIn("Hold sign-off", signoff)
        self.assertNotIn("Reply 'signed off'", signoff)

    def test_claude_rereview_edge_cases(self):
        h = self.h
        # 1. PARAM with explicit % unit does NOT allow unitless number; threshold_days does NOT allow %
        h.stakeholder(1)
        h.cli("catalog")
        h.put("stage2/stage2_question.md", "Consider waiting?")
        h.put("stage1/stage1_decision.md", "PARAM threshold 95%\nPARAM threshold_days 90")
        h.put("logs/extra.md", "95 incidents")
        with self.assertRaisesRegex(ValueError, "possible live statistic"):
            catalog.validate(checks.catalog_root(self.root, 3), 3)
        h.put("logs/extra.md", "90% of incidents lack arrival times")
        with self.assertRaisesRegex(ValueError, "possible live statistic"):
            catalog.validate(checks.catalog_root(self.root, 3), 3)

        # 2. Bulleted Required fields list catches missing field
        schema = {"objects": [{"type": "table", "name": "sales", "columns": [{"name": "id"}]}]}
        self.assertTrue(checks.detect_stage2_material_surprise("Required fields:\n- id\n- region", schema))
        self.assertFalse(checks.detect_stage2_material_surprise("Required fields:\n- id", schema))

        # 3. Negated limits under heading, '- None.', '## What isn't proven' bullets, and reversed/lowered holds
        h.put("stage1/stage1_decision.md",
              "## Operational Holds\n- Do not cut staffing floors\n- Keep staffing floors above 90 percent")
        h.put("stage5/stage5_submission.json", {"decision_action": "HOLD"})
        # Reversed negated hold fails
        h.put("stage5/stage5_conclusion.md", "We will cut staffing floors. Keep staffing floors above 90 percent.\n## Limits\n- Observational only.")
        with self.assertRaisesRegex(ValueError, "staffing floors"):
            checks.check_stage5_holds_and_limits(self.root)
        # Lowered number fails
        h.put("stage5/stage5_conclusion_v2.md", "Do not cut staffing floors. Lowering staffing floors from 90 to 80 percent.\n## Limits\n- Observational only.")
        with self.assertRaisesRegex(ValueError, "staffing floors"):
            checks.check_stage5_holds_and_limits(self.root)
        # Negated limits under heading fails
        h.put("stage5/stage5_conclusion_v3.md", "Do not cut staffing floors. Keep staffing floors above 90 percent.\n## Limits\nThere are no limitations.")
        with self.assertRaisesRegex(ValueError, "limits"):
            checks.check_stage5_holds_and_limits(self.root)
        # '- None.' under heading fails
        h.put("stage5/stage5_conclusion_v4.md", "Do not cut staffing floors. Keep staffing floors above 90 percent.\n## Limits\n- None.")
        with self.assertRaisesRegex(ValueError, "limits"):
            checks.check_stage5_holds_and_limits(self.root)
        # '## What isn't proven' bullets pass AND appear in Stage 5 executive brief
        h.put("stage5/stage5_conclusion_v5.md",
              "Do not cut staffing floors. Keep staffing floors above 90 percent.\n## What isn't proven\n- Causal effect is unproven.")
        checks.check_stage5_holds_and_limits(self.root)
        self.assertIn("Causal effect is unproven", brief.format_stage5_executive_brief(self.root))

        # 4. Sign-Off Brief withholds sign-off when critique has a blocking defect even if verdict says PASS
        h.put("stage5/stage5_claude_critique.md", "VERDICT: PASS\n## Blocking defects\n- Fix parity bug")
        h.put("gates/stage5_gate.json", {"verdict": "PASS", "checks": [{"status": "PASS"}]})
        signoff = h.cli("signoff-brief")
        self.assertIn("Blocking defects: 1", signoff)
        self.assertIn("Hold sign-off", signoff)
        self.assertNotIn("Reply 'signed off'", signoff)

    def test_claude_final_hardening(self):
        h = self.h
        # Heading-style Required fields without colon catches missing field
        schema = {"objects": [{"type": "table", "name": "sales", "columns": [{"name": "id"}]}]}
        self.assertTrue(checks.detect_stage2_material_surprise("## Required fields\n- `id`\n- `region`", schema))
        self.assertFalse(checks.detect_stage2_material_surprise("## Required fields\n- `id`", schema))

        # 4a: separate sentence negation cannot rescue reversed hold on same line
        h.put("stage1/stage1_decision.md",
              "## Operational Holds\n- Do not cut staffing floors\n- Keep staffing floors above 90 percent")
        h.put("stage5/stage5_submission.json", {"decision_action": "HOLD"})
        h.put("stage5/stage5_conclusion.md",
              "We will cut staffing floors. The data cannot establish causation.\nKeep staffing floors above 90 percent.")
        with self.assertRaisesRegex(ValueError, "staffing floors"):
            checks.check_stage5_holds_and_limits(self.root)
        # 4b: from 90 percent to 80 percent caught
        h.put("stage5/stage5_conclusion_v2.md",
              "We will not cut staffing floors.\nStaffing floors lowered from 90 percent to 80 percent.\n## Limits\n- Observational.")
        with self.assertRaisesRegex(ValueError, "staffing floors"):
            checks.check_stage5_holds_and_limits(self.root)
        # 4c: CUT_STAFFING_FLOORS in submission does NOT satisfy 'Do not cut staffing floors'
        h.put("stage5/stage5_submission_v2.json", {"decision_action": "CUT_STAFFING_FLOORS"})
        h.put("stage5/stage5_conclusion_v3.md", "Keep staffing floors above 90 percent.\n## Limits\n- Observational.")
        with self.assertRaisesRegex(ValueError, "staffing floors"):
            checks.check_stage5_holds_and_limits(self.root)
        # 4d: plain 'Limits: None.' without heading rejected; 'We will not cut staffing floors.' accepted
        h.put("stage5/stage5_submission_v3.json", {"decision_action": "HOLD"})
        h.put("stage5/stage5_conclusion_v4.md",
              "We will not cut staffing floors.\nKeep staffing floors above 90 percent.\nLimits: None.")
        with self.assertRaisesRegex(ValueError, "limits"):
            checks.check_stage5_holds_and_limits(self.root)
        h.put("stage5/stage5_conclusion_v5.md",
              "We will not cut staffing floors.\nKeep staffing floors above 90 percent.\nLimits: Observational only.")
        checks.check_stage5_holds_and_limits(self.root)
