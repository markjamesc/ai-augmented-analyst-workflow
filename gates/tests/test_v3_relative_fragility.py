"""Comparisons between two inputs, from hand-worked gaps to Stage 5 replay in both modes."""
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from gates import fragility as f, monitor, review_identity, sensitivity
from gates.executive_brief import finish_limits
from gates.harness.files import read
from gates.tests.test_hardened_harness import PYTHON, R, SyntheticRun
from gates.tests.test_v3_fragility import fixture

PLAIN = dict(input="own", operator=">", compare_to="peer")


def branch(action, *conditions):
    return dict(action=action, when=list(conditions))


def grid(key, unit="percentage_points", **changes):
    return dict(dict(id=key, kind="input", unit=unit, lower_change=-1, upper_change=1, step=0.1,
                     basis="Correction", source_ref="Note", constraints=[]), **changes)


def design(*branches, unit="percent", ranges=()):
    return dict(schema_version=1, status="declared", rule_id="shift", combination_policy="one_at_a_time",
                rule=dict(inputs={k: dict(unit=unit, pointer="/" + k) for k in ("own", "peer")},
                          branches=list(branches) or [branch("shift", PLAIN)], otherwise="wait"),
                ranges=list(ranges))


def gap(d, own, peer):
    f.validate(d)
    row, = f.calculate(d, dict(own=own, peer=peer))["comparisons"]
    assert not row["post_hoc"]
    return row["met"], row["limit_value"], row["gap"], row["action_at_limit"], row["action_past_limit"]


class Comparisons(unittest.TestCase):
    def test_hand_worked(self):
        data = fixture("relative")
        d, expected = data["declaration"], data["expected"]
        f.validate(d, set())  # A plain comparison states no number, so nothing needs a source.
        report = f.calculate(d, data["stage4_result"])
        self.assertEqual(report["baseline_action"], expected["baseline_action"])
        # Neither rate can close a gap of 1.2 alone, but 0.6 from each reaches a tie.
        self.assertEqual([r["result"] for r in report["results"]], [expected["result"]] * 2)
        self.assertEqual(report["comparisons"], expected["comparisons"])
        joint, = report["combined"]["results"]
        self.assertEqual(joint["nearest_flip"]["changes"], expected["nearest_joint_flip"])
        self.assertEqual(joint["binding_condition"], ["own_rate > peer_rate"])
        self.assertEqual(min((max(i, j), i + j) for i in range(1, 11) for j in range(1, 11)
                             if 814 - i <= 802 + j), (6, 12))

    def test_margin_ratio_and_ties(self):
        for change, own, peer, expected in (
                ({}, 86.6, 78.2, (True, "78.2", "8.4", "wait", "wait")),
                (dict(margin=2), 86.6, 78.2, (True, "80.2", "6.4", "wait", "wait")),
                (dict(margin=-2), 77, 78.2, (True, "76.2", "0.8", "wait", "wait")),
                (dict(ratio=1.1), 86.6, 78.2, (True, "86.02", "0.58", "wait", "wait")),
                (dict(ratio=1.1), 86, 78.2, (False, "86.02", "-0.02", "wait", "shift")),
                ({}, 80, 80, (False, "80", "0", "wait", "shift")),
                (dict(operator=">="), 80, 80, (True, "80", "0", "shift", "wait")),
                (dict(operator="<"), 80, 80, (False, "80", "0", "wait", "shift")),
                (dict(margin=2), 90, 99, (False, "101", "-11", None, None))):
            with self.subTest(change=change, own=own):
                self.assertEqual(gap(design(branch("shift", dict(PLAIN, **change))), own, peer), expected)

    def test_other_action_past_the_limit(self):
        d = design(branch("shift", PLAIN), branch("avoid", dict(PLAIN, operator="<")))
        f.validate(d)
        rows = f.calculate(d, dict(own=81, peer=80))["comparisons"]
        self.assertEqual([(r["condition"], r["action_at_limit"], r["action_past_limit"]) for r in rows],
                         [("own > peer", "wait", "avoid"), ("own < peer", "wait", "avoid")])

    def test_ranges_on_either_side(self):
        d = design(ranges=[grid("own"), grid("peer")])
        f.validate(d)
        report = f.calculate(d, dict(own=80.3, peer=80))
        self.assertEqual([r["nearest_flip"]["change"] for r in report["results"]], ["-0.3", "0.3"])
        self.assertEqual([r["binding_condition"] for r in report["results"]], [["own > peer"]] * 2)
        self.assertEqual(report["overall"], "flip_found")

    def test_counts_move_a_compared_rate(self):
        d = design(ranges=[grid("n", "count", lower_change=-5, upper_change=5, step=1)])
        d["rule"]["inputs"].update({k: dict(unit="count", pointer="/" + k) for k in ("n", "total")})
        d["rule"]["inputs"]["own"]["ratio_of"] = ["n", "total"]
        f.validate(d)
        report = f.calculate(d, dict(own=80.2, peer=80, n=802, total=1000))
        self.assertEqual(report["results"][0]["nearest_flip"]["change"], "-2")

    def test_count_actions_are_attainable(self):
        def count(operator, own, peer, ratio=1.5):
            return gap(design(branch("shift", dict(PLAIN, operator=operator, ratio=ratio)), unit="count"), own, peer)
        # No count reaches a limit of 4.5, so there is no tie and the next whole number decides.
        self.assertEqual(count(">", 5, 3), (True, "4.5", "0.5", None, "wait"))
        self.assertEqual(count(">", 4, 3), (False, "4.5", "-0.5", None, "shift"))
        self.assertEqual(count("==", 5, 3), (False, "4.5", "0.5", None, "wait"))
        self.assertEqual(count("==", 7, 4), (False, "6", "1", "shift", "wait"))
        self.assertEqual(count(">", 6, 4), (False, "6", "0", "wait", "shift"))
        self.assertEqual(count(">=", 1, 0), (True, "0", "1", "shift", None))
        # The action past the limit comes from the count itself, not from a point between counts.
        d = design(branch("audit", dict(input="own", operator=">=", threshold=5)), branch("shift", dict(PLAIN, ratio=1.5)),
                   unit="count")
        self.assertEqual(gap(d, 4, 3)[3:], (None, "audit"))

    def test_unassessable_inputs_have_no_gap(self):
        report = f.calculate(design(), dict(own=80))
        self.assertEqual((report["comparisons"], report["reason"]), ([], "input_missing"))
        report = f.calculate(design(), dict(own=81, peer=80), dict(own=79, peer=80))
        self.assertEqual((report["comparisons"], report["reason"]), ([], "tracks_disagree"))

    def test_gap_without_ranges(self):
        d = design()
        f.validate(d)
        report = f.calculate(d, dict(own=81, peer=80))
        self.assertEqual((report["overall"], report["reason"], report["comparisons"][0]["gap"]),
                         ("not_assessable", "no_ranges_declared", "1"))
        with self.assertRaisesRegex(ValueError, "FRAG_UNSUPPORTED_CLAIM"):
            f.check_claims("The decision is robust within the tested range.", report["overall"])
        with patch.object(f, "declaration", return_value=d):
            self.assertIn("only the current gap will be reported for own > peer", f.check_design(None, {}))
        # A rule with only fixed thresholds still needs a range.
        fixed = design(branch("shift", dict(input="own", operator=">", threshold=80)))
        with self.assertRaisesRegex(ValueError, "FRAG_RANGES_INVALID ranges"):
            f.validate(fixed)

    def test_changes_after_execution_are_disclosed(self):
        old, values = design(), dict(own=81, peer=80)
        changed = design(branch("shift", dict(PLAIN, operator=">=")))
        for current, original, withdrawn, rows in (
                (old, old, None, [False]), (changed, old, ["own > peer"], [True]), (old, {}, None, [True]),
                (old, f.DEFAULT, None, [True]), (f.DEFAULT, old, ["own > peer"], None)):
            report = f.calculate(current, values, original=original)
            self.assertEqual(report.get("withdrawn_comparisons"), withdrawn)
            self.assertEqual("comparisons" in report and [r["post_hoc"] for r in report["comparisons"]] or None, rows)
            with tempfile.TemporaryDirectory() as tmp, patch.object(f, "report", return_value=report), patch.object(
                    f, "check_trace"):
                directory = Path(tmp) / "stage5"
                directory.mkdir()
                (directory / "fragility.json").write_text(json.dumps(report))
                submission = {"decision": "shift"}
                f.check_finish(Path(tmp), "Post hoc.", submission)
                changes = bool(withdrawn or rows and any(rows))
                self.assertEqual(any("Post hoc" in line for line in finish_limits(directory)), changes)
                if changes:
                    with self.assertRaisesRegex(ValueError, "FRAG_POST_HOC_UNDISCLOSED"):
                        f.check_finish(Path(tmp), "", submission)
                else:
                    f.check_finish(Path(tmp), "", submission)

    def test_coarse_pair_keeps_the_break_even(self):
        d = design(unit="count", ranges=[
            grid(k, "count", lower_change=-1000, upper_change=1000, step=1) for k in ("own", "peer")])
        values = dict(own=f.number(1537), peer=f.number(1000))
        for r, change in zip(d["ranges"], (-537, 537)):
            moves, _, _ = f.pair_axis(d["rule"], r, values)
            self.assertIn(change, [m[0] for m in moves])

    def test_refused_forms(self):
        for change in (dict(compare_to="own"), dict(compare_to="absent"), dict(threshold=80), dict(operator="~"),
                       dict(margin=2, ratio=1.1), dict(margin=0), dict(margin="2"), dict(ratio=0), dict(ratio=True),
                       dict(expression="peer * 2")):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "FRAG_RANGES_INVALID"):
                f.validate(design(branch("shift", dict(PLAIN, **change))))
        for unit in ("category", "count"):
            d = design()
            d["rule"]["inputs"]["peer"]["unit"] = unit
            with self.assertRaisesRegex(ValueError, "same numeric unit"):
                f.validate(d)

    def test_margin_and_ratio_need_a_source(self):
        margin = design(branch("shift", dict(PLAIN, margin=-2)))
        ratio = design(branch("shift", dict(PLAIN, ratio=1.1)))
        f.validate(margin, {(2, "%")})
        f.validate(ratio, {(f.Decimal("1.1"), "x")})
        for d in (margin, ratio):
            with self.assertRaisesRegex(ValueError, "FRAG_THRESHOLD_UNSOURCED"):
                f.validate(d, {(3, "%")})

    def test_existing_reports_are_unchanged(self):
        for name in ("small_flip", "pair_flip"):
            data = fixture(name)
            self.assertNotIn("comparisons", f.calculate(data["declaration"], data["stage4_result"]))


class Sensitivity(unittest.TestCase):
    def test_transition_and_coarse_grid(self):
        d = design(ranges=[grid("peer", lower_change=-1, upper_change=1, step=0.001)])
        f.validate(d)
        result = sensitivity.sweep(d, {"edge": dict(own=80.337, peer=80)}, {"expected_order": {"peer": ["shift", "wait"]}})
        self.assertIn("coarsened", str(result["limitations"]))
        self.assertEqual([(t["at"], t["to"]) for t in result["branch_transitions"]], [("80.337", "wait")])
        self.assertFalse(result["unexpected_transitions"])
        self.assertIn("No ranges declared", str(sensitivity.sweep(design(), {}, {})["limitations"]))

    def test_changed_margin_needs_relock(self):
        def figures(**change):
            return {t[:2] for t in sensitivity.thresholds(design(branch("shift", dict(PLAIN, **change)))["rule"])}
        self.assertEqual(figures(margin=2), {("percent comparison margin", 2)})
        for change in (dict(margin=3), dict(ratio=1.1), {}):
            self.assertTrue(figures(margin=2) - figures(**change), change)


class Monitoring(unittest.TestCase):
    def test_hold_that_states_a_comparison_is_refused(self):
        rule = design(branch("shift", dict(PLAIN, ratio=0.9)), branch("wait", dict(PLAIN, margin=2)))["rule"]
        for number, refused in ((10, True), (2, True), (0.9, True), (70, False)):
            hold = dict(threshold=number, unit="percent", **dict.fromkeys(monitor.holds.UNRESOLVED, "none"))
            with self.subTest(number=number), patch.object(monitor, "metric", return_value=80), self.assertRaises(
                    ValueError) as caught:
                monitor.settings(dict(metric_pointer="/own", unit="percent"), hold, None, dict(rule=rule))
            self.assertEqual("compared with another input" in str(caught.exception), refused)
        self.assertEqual(monitor.relative_figures(rule, "/gap"), set())
        manual = dict(status="active", provenance_status="verified_v3", trip_condition="manual", operator=None,
                      unit=None, metric=None, threshold=None)
        self.assertIn("review a comparison between inputs manually", monitor.eligible(manual))


class Workflow(SyntheticRun, unittest.TestCase):
    def design(self):
        subjects = super().design()
        subjects[-1].write_text(json.dumps(self.data["declaration"]))
        subjects.append(Path(self.cli("sensitivity").strip()))
        return subjects

    def run_relative(self, *flags):
        self.data = fixture("relative")
        # Put a lower-priority match behind the comparison so the trace is exercised.
        self.data["declaration"]["rule"]["branches"].append(branch(
            "hold_steady", dict(input="own_rate", operator=">", compare_to="peer_rate")))
        self.root = self.home / "relative"
        self.cli("init", *flags, "--brief", self.note, "--db", self.home / "db", "--case-id", "relative")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        live = json.dumps(self.data["stage4_result"])
        self.tracks(PYTHON.replace('{"answer":1}', live, 1), R.replace('{"answer":1}', live, 1))
        for track in "ab":
            self.put(f"stage4/track_{track}_result.json", live)
        self.close(4)
        report = read(Path(self.cli("fragility").strip()))
        self.assertEqual(report["comparisons"], self.data["expected"]["comparisons"])
        reason = "It leads its peers on both measures."
        trace = dict(action="shift_volume", applied_branch=0, rejected_alternative="hold_steady", reason=reason,
                     decisive_inputs=["own_rate", "peer_rate", "own_delay", "peer_delay"])
        self.put("stage5/stage5_conclusion.md",
                 f"Operational Action: Shift volume\n\n{reason} Observational only.")
        self.put("stage5/stage5_submission.json", {"decision_action": "shift_volume", "decision_trace": trace})
        self.cli("holds")
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.close(5)
        self.cli("verify", 5)
        brief = self.cli("exec-brief", "--stage", 5)
        for line in ("Own rate (81.4) is 1.2 percentage points above peer rate (80.2). "
                     "Crossing that limit would select hold steady.",
                     "Own delay (6.5) is 2.5 below peer delay (9).",
                     "Moving own rate by -0.6 percentage points and peer rate by 0.6 percentage points together"):
            self.assertEqual(brief.count(line), 1, brief)
        edited = deepcopy(report)
        edited["comparisons"][0]["gap"] = "5"
        self.put("stage5/fragility_v2.json", edited)
        with self.assertRaisesRegex(ValueError, "FRAG_RECORD_STALE"):
            f.check_finish(self.root, "", {"decision": "shift_volume"})

    def test_real(self):
        self.run_relative()

    def test_simulation(self):
        self.run_relative("--simulation")
