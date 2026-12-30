"""Hand-worked boundaries, disclosure defects and finish replay."""
import json
import os
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from gates import design_inputs, fragility as f, review_identity
from gates.common import Gate, ToolError
from gates.harness import tracks
from gates.harness.files import read
from gates.tests.test_hardened_harness import SyntheticRun, PYTHON, R


def fixture(name="small_flip"):
    return read(Path(__file__).parent / "data/v3/fragility" / (name + ".json"))


class Boundaries(unittest.TestCase):
    def setUp(self):
        self.d = fixture()["declaration"]
        self.rule = self.d["rule"]
        self.grid = self.d["ranges"][0]
        self.c = self.rule["branches"][0]["when"][0]
        del self.rule["action_pointer"]

    def row(self, rate, **extra):
        f.validate(self.d)
        return f.calculate(self.d, dict(rate=rate, **extra))["results"][0]

    def test_hand_worked(self):
        for name in ("small_flip", "no_flip"):
            data = fixture(name)
            d = data["declaration"]
            f.validate(d)
            report = f.calculate(d, data["stage4_result"])
            self.assertEqual(report["overall"], data["expected"]["result"])
            for k, v in data["expected"].items():
                self.assertEqual(report.get(k, report["results"][0].get(k)), v)
            self.assertEqual(f.calculate(d, dict(rate=80, action="expand"))["baseline_action"], "expand")

    def test_boundaries(self):
        for op, rate, delta in ((">=", 80, "-0.1"), (">=", 79.9, "0.1"), (">", 80.1, "-0.1"),
                                (">", 80, "0.1"), (">=", 81, None), (">", 81, "-1")):
            self.c["operator"] = op
            self.assertEqual((self.row(rate)["nearest_flip"] or {}).get("change"), delta)
        self.rule["inputs"]["rate"]["unit"] = "proportion"
        self.grid.update(unit="proportion", lower_change=-.1, upper_change=.1)
        self.c.update(operator=">=", threshold=.2)
        self.assertEqual(self.row(.3)["result"], "no_flip_in_range")
        self.grid.update(lower_change=0, upper_change=.3)
        self.c.update(operator=">", threshold=.3)
        self.assertEqual(self.row(0)["result"], "no_flip_in_range")

    def test_counts_and_rounding(self):
        inputs = self.rule["inputs"]
        inputs["rate"]["ratio_of"] = ["n", "total"]
        inputs.update(n=dict(unit="count", pointer="/n"), total=dict(unit="count", pointer="/total"))
        self.grid.update(id="n", unit="count", lower_change=-5, upper_change=5, step=1)
        self.assertEqual(self.row(80.1, n=801, total=1000)["nearest_flip"]["change"], "-2")
        self.grid.update(id="total", lower_change=-300)
        row = self.row(80.1, n=801, total=1000)
        self.assertEqual(row["nearest_flip"], dict(change="2", value="1002"))
        self.assertIn("101 infeasible points skipped", row["limitations"])
        self.grid.update(id="n", lower_change=0)
        self.assertIn("4 infeasible points skipped", self.row(99.9, n=999, total=1000)["limitations"])
        self.assertEqual(self.row(80.0, n=7996, total=10000)["reason"], "rounding_changes_baseline")
        for rate in (66.7, 67):
            self.row(rate, n=2, total=3)
        for args in ((66.6, 2, 3), (80.1, 801, 1200)):
            with self.assertRaisesRegex(ValueError, "FRAG_DENOMINATOR_MISMATCH"):
                self.row(args[0], n=args[1], total=args[2])
        self.assertEqual(self.row(0, n=0, total=0)["reason"], "baseline_infeasible")

    def test_priority_assumption_constraints(self):
        self.rule["inputs"]["missing"] = dict(unit="percent", locked_value=15)
        self.rule["branches"].insert(0, dict(action="pause", when=[dict(input="missing", operator=">", threshold=15)]))
        self.grid.update(id="missing", kind="assumption")
        self.assertEqual(self.row(85)["nearest_flip"]["change"], "0.1")
        self.rule["inputs"]["missing"]["locked_value"] = 20
        self.grid.update(id="rate", kind="input")
        self.assertEqual(self.row(80.1)["result"], "no_flip_in_range")
        self.grid["constraints"] = [dict(operator="==", value=0)]
        self.assertEqual(self.row(80.1)["reason"], "no_feasible_points")

    def test_ties_categories(self):
        self.grid.update(lower_change=-6, upper_change=6, step=1)
        self.c.update(operator="<", threshold=10)
        self.rule["branches"].append(dict(action="stop", when=[dict(input="rate", operator=">", threshold=20)]))
        row = self.row(15)
        self.assertEqual(row["nearest_flip"]["change"], "-6")
        self.assertEqual(row["tied_flip"], dict(change="6", value="21", alternative_action="stop"))
        self.rule["branches"].pop()
        self.c.update(operator="==", threshold=True)
        self.rule["inputs"]["rate"]["unit"] = "category"
        for k in ("lower_change", "upper_change", "step"):
            del self.grid[k]
        self.grid.update(kind="category", unit="category", alternatives=[1, True])
        self.assertIs(self.row(False)["nearest_flip"]["value"], True)

    def test_disagreement_missing_withdrawal(self):
        tracks.compare({"rate": 80}, {"rate": 79.95}, {"rate": .1}, "tracks")
        self.assertEqual(f.calculate(self.d, {"rate": 80}, {"rate": 79.95})["reason"], "tracks_disagree")
        self.assertEqual(f.calculate(self.d, {})["reason"], "input_missing")
        old = deepcopy(self.d)
        self.grid["upper_change"] = 2
        report = f.calculate(self.d, {"rate": 80}, original=old)
        self.assertTrue(report["results"][0]["post_hoc"])
        self.assertEqual(report["withdrawn"], old["ranges"])
        self.assertEqual(report["overall"], "not_assessable")
        self.assertEqual(f.calculate(f.DEFAULT, {}, original=old)["withdrawn"], old["ranges"])

    def test_schema_and_threshold(self):
        f.validate(self.d, {(80, "%")})
        with self.assertRaisesRegex(ValueError, "FRAG_THRESHOLD_UNSOURCED"):
            f.validate(self.d, {(82, "%")})
        for delta in (dict(step=True), dict(step=0), dict(step=float("inf")), dict(step=.3),
                      dict(step=.0001), dict(unexpected=1), dict(id=[])):
            with self.assertRaisesRegex(ValueError, "FRAG_RANGES_INVALID"):
                f.validate(dict(self.d, ranges=[dict(self.grid, **delta)]))
        with self.assertRaisesRegex(ValueError, "FRAG_RANGES_INVALID"):
            f.validate(dict(self.d, ranges=[self.grid]*2))

    def test_project_design(self):
        gate = Gate("G3", ".")
        design_inputs.plausible_ranges(gate, {})
        self.assertFalse(gate.checks)
        design_inputs.plausible_ranges(gate, dict(plausible_ranges=self.d))
        self.assertEqual(gate.checks[-1]["result"], "PASS")
        self.grid.update(step=False)
        design_inputs.plausible_ranges(gate, dict(plausible_ranges=self.d))
        self.assertIn("FRAG_RANGES_INVALID", gate.checks[-1]["detail"])

    def test_certainty(self):
        for line in ("The decision is guaranteed to hold.", "No plausible change would alter the recommendation.",
                     "The action cannot change under any scenario.", "The decision is robust."):
            with self.assertRaisesRegex(ValueError, "FRAG_UNSUPPORTED_CLAIM"):
                f.check_claims(line, "flip_found")
        for line in ("This does not guarantee the action holds.", "The action cannot change locked staffing floors.",
                     "The locked rule cannot be changed.", "Certain districts drive the recommendation."):
            f.check_claims(line, "flip_found")
        line = "The decision is robust within the tested range."
        f.check_claims(line, "no_flip_in_range")
        with self.assertRaisesRegex(ValueError, "FRAG_UNSUPPORTED_CLAIM"):
            f.check_claims(line, "not_assessable")


class Workflow(SyntheticRun, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.root = self.home / "rates"
        self.note.write_text("Require 95% in June 2026. Require 80%.")
        self.cli("init", "--brief", self.note, "--db", self.home / "db", "--case-id", "rates")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")

    def design(self):
        subjects = super().design()
        d = fixture()["declaration"]
        d["rule"]["inputs"]["quality"] = dict(unit="percent", pointer="/rate")
        subjects[-1].write_text(json.dumps(d))
        subjects.insert(-1, Path(self.cli("sensitivity").strip()))
        return subjects

    def test_disclosure_and_repair(self):
        subjects = self.design()
        path = subjects.pop()
        d = read(path)
        path.write_text("{")
        self.assertIn("FRAG_RANGES_INVALID", str(self.gate(3, 1)))
        bad = deepcopy(d)
        bad["ranges"][0]["basis"] = "Observed 54.3%"
        self.put("stage3/plausible_ranges_v2.json", bad)
        self.assertIn("possible live statistic", str(self.gate(3, 1)))
        subjects.append(self.put("stage3/plausible_ranges_v3.json", d))
        subjects[-2] = Path(self.cli("sensitivity").strip())
        self.review(subjects)
        self.assertIn("rule not exercised", str(self.gate(3)))
        self.put("stage3/extra.json", {"x": -1, "rate": "54.3%"})
        self.assertIn("possible live statistic", str(self.gate(3, 1)))

    def test_invalid_numbers_fail_gate(self):
        subjects = self.design()
        d = read(subjects[-1])
        self.review(subjects)
        self.gate(3)
        for n, value in enumerate(("1e400", "true", "0", "0.3", "0.0001"), 2):
            self.put(f"stage3/plausible_ranges_v{n}.json", json.dumps(d).replace('"step": 0.1', '"step": ' + value))
            rec = self.gate(3, 1)
            self.assertEqual(rec["verdict"], "FAIL")
            self.assertIn("FRAG_RANGES_INVALID", str(rec))
        d["rule"]["branches"][0]["when"][0]["threshold"] = 82
        self.put("stage3/plausible_ranges_v7.json", d)
        self.assertIn("FRAG_THRESHOLD_UNSOURCED", str(self.gate(3, 1)))

    def test_fixture_inversion(self):
        d = fixture()["declaration"]
        records = {"at": dict(rate=80, action="expand"), "below": dict(rate=79.9, action="hold_steady")}
        with patch.object(f, "declaration", return_value=d):
            f.check_design(self.root, records)
            for op in ("<", "<=", ">"):
                d["rule"]["branches"][0]["when"][0]["operator"] = op
                with self.assertRaisesRegex(ValueError, "FRAG_RULE_FIXTURE_MISMATCH"):
                    f.check_design(self.root, records)
                with self.assertRaisesRegex(ValueError, "FRAG_ACTION_MISMATCH"):
                    f.calculate(d, records["below" if op == "<=" else "at"])

    def finish(self, name):
        data = fixture(name)
        live = json.dumps(data["stage4_result"])
        self.tracks(PYTHON.replace('{"answer":1}', live, 1), R.replace('{"answer":1}', live, 1))
        for t in "ab":
            self.put(f"stage4/track_{t}_result.json", live)
        self.cli("fragility", code=2)
        self.assertFalse((self.root / "stage5/fragility.json").exists())
        self.close(4)
        self.assertEqual(self.cli("fragility"), self.cli("fragility"))
        self.put("stage5/stage5_conclusion.md", "Expand. Observational only.")
        self.put("stage5/stage5_submission.json", {"decision": "Expand"})
        self.assertEqual(self.cli("holds"), self.cli("holds"))
        report = read(self.root / "stage5/fragility.json")
        self.assertEqual(report["overall"], data["expected"]["result"])
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.close(5)
        self.assertEqual(report["baseline_action"], "expand")
        return report

    def test_tolerance_and_repaired_declaration(self):
        original = self.design

        def repaired():
            subjects = original()
            d = read(subjects[-1])
            subjects[-1].write_text("{")
            subjects[-1] = self.put("stage3/plausible_ranges_v2.json", d)
            subjects[-2] = Path(self.cli("sensitivity").strip())
            with subjects[0].open("a") as design:
                design.write("\nTOLERANCE rate 0.1 rounding")
            return subjects

        a, b = '{"rate":80.0,"action":"expand"}', '{"rate":79.95,"action":"expand"}'
        with patch.object(self, "design", repaired):
            self.tracks(PYTHON.replace('{"answer":1}', a, 1), R.replace('{"answer":1}', b, 1))
        self.put("stage4/track_a_result.json", a)
        self.put("stage4/track_b_result.json", b)
        self.close(4)
        self.put("stage5/fragility.json", "{")
        report = read(Path(self.cli("fragility").strip()))
        self.assertEqual(report["reason"], "tracks_disagree")
        self.put("stage5/stage5_conclusion.md", "Expand. Observational only.")
        self.put("stage5/stage5_submission.json", {"decision_action": "expand"})
        self.cli("holds")
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.close(5)
        self.cli("verify", 5)

    def test_unexecuted_attempt_before_design(self):
        early = self.gate(4, 1)["stage4"]
        self.assertEqual(early["parity"]["verdict"], "NOT_RUN")
        self.assertFalse(early["provenance"]["manifests"])
        report = self.finish("small_flip")
        self.assertFalse(report["results"][0]["post_hoc"])
        self.assertEqual(report["overall"], "flip_found")

    def test_missing_saved_result_before_lock(self):
        current = self.put("stage4/track_a_result.json", {"rate": 80})
        declaration = fixture()["declaration"]
        path = "stage3/plausible_ranges.json"
        self.put(path, declaration)
        self.put("stage3/lock.json", dict(locked_at_epoch_ns=20, artifacts=[dict(path=path)]))
        receipt = dict(gate_started_epoch_ns=30, stage4=dict(provenance=dict(manifests=[])))
        for name in ("track_a_live_v2.json", "track_b/results_v12.json", "track_a/result.json",
                     "track_b_results.json", "track_b/live.json", "track_a_result_v3.json",
                     "runners.json", "track_a.sql"):
            with self.subTest(name=name):
                item = dict(path="stage4/" + name, mtime_ns=10)
                self.put("gates/stage4_gate.json", dict(receipt, inputs=[item]))
                expected = declaration if name in ("runners.json", "track_a.sql") else {}
                self.assertEqual(f.pre_execution_declaration(self.root, [[current]]), expected)

    def test_stage5_receipt_before_any_stage4_attempt(self):
        current = self.put("stage4/track_a_result.json", {"rate": 80})
        path = "stage3/plausible_ranges.json"
        self.put(path, fixture()["declaration"])
        self.put("stage3/lock.json", dict(locked_at_epoch_ns=20, artifacts=[dict(path=path)]))
        self.put("gates/stage5_gate.json", dict(gate_started_epoch_ns=30,
                 inputs=[dict(path="stage4/track_a_result.json", mtime_ns=10)]))
        self.assertEqual(f.pre_execution_declaration(self.root, [[current]]), {})

    def test_aborted_execution_before_relock(self):
        live = json.dumps(fixture()["stage4_result"])
        self.tracks(PYTHON.replace('{"answer":1}', live, 1), R.replace('{"answer":1}', live, 1))
        results = [self.put(f"stage4/track_{t}_result.json", live) for t in "ab"]
        runtime = tracks.runtime_identity

        def missing_r(root, command, tools):
            if command[0] == "Rscript":
                raise ToolError("Rscript unavailable")
            return runtime(root, command, tools)

        with patch.object(tracks, "runtime_identity", missing_r), patch.object(
                tracks, "invoke", wraps=tracks.invoke) as invoked:
            failed = self.gate(4, 2)
        self.assertIn("Rscript unavailable", str(failed))
        self.assertEqual([(c.args[2]["track"], c.args[3]) for c in invoked.call_args_list],
                         [("track_a", "fixture"), ("track_a", "live")])
        self.assertEqual(failed["stage4"]["provenance"]["manifests"], [])
        d = read(self.root / "stage3/plausible_ranges.json")
        d["ranges"][0]["upper_change"] = 2
        self.put("stage3/plausible_ranges_v2.json", d)
        self.cli("sensitivity")
        self.review(review_identity.subjects(self.root, 3), n=2)
        self.close(3)
        for path in results:
            path.write_text(live)
        self.close(4)
        report = read(Path(self.cli("fragility").strip()))
        self.assertTrue(report["results"][0]["post_hoc"])
        self.assertEqual(report["overall"], "not_assessable")

    def test_failed_execution_before_relock(self):
        live = json.dumps(fixture()["stage4_result"])
        self.tracks(PYTHON.replace('{"answer":1}', live, 1), R.replace('{"answer":1}', live, 1))
        # Both tracks execute, but the saved answers disagree with the live results.
        failed = self.gate(4, 1)
        self.assertTrue(failed["stage4"]["provenance"]["manifests"])
        d = read(self.root / "stage3/plausible_ranges.json")
        d["ranges"][0]["upper_change"] = 2
        self.put("stage3/plausible_ranges_v2.json", d)
        self.cli("sensitivity")
        self.review(review_identity.subjects(self.root, 3), n=2)
        self.close(3)
        # Use only the corrected files so earlier mtimes cannot mask a skipped receipt.
        tracks = [[self.put(f"stage4/track_{t}_result_v2.json", live)] for t in "ab"]
        original = f.pre_execution_declaration(self.root, tracks)
        report = f.calculate(d, json.loads(live), original=original)
        self.assertTrue(report["results"][0]["post_hoc"])
        self.assertEqual(report["overall"], "not_assessable")

    def test_flip_and_defects(self):
        report = self.finish("small_flip")
        with self.assertRaisesRegex(ValueError, "FRAG_ACTION_MISMATCH"):
            f.check_finish(self.root, "", {"decision": "hold steady"})
        for i, key in enumerate(("nearest_flip", "resolution", "overall", "sha256", "post_hoc"), 2):
            bad = deepcopy(report)
            target = bad if key == "overall" else bad["rule_ref"] if key == "sha256" else bad["results"][0]
            target[key] = "edited"
            self.put(f"stage5/fragility_v{i}.json", bad)
            with self.assertRaisesRegex(ValueError, "FRAG_RECORD_STALE"):
                f.check_finish(self.root, "", {"decision": "expand"})
        self.cli("fragility")
        f.check_finish(self.root, "", {"decision": "expand"})

    def test_post_hoc_and_reentry(self):
        self.finish("small_flip")
        d = read(self.root / "stage3/plausible_ranges.json")
        d["ranges"][0]["upper_change"] = 2
        self.put("stage3/plausible_ranges_v2.json", d)
        self.cli("sensitivity")
        self.review(review_identity.subjects(self.root, 3), n=2)
        self.close(3)
        self.close(4)
        self.assertFalse((self.root / "logs/track_b_codex_v2.json").exists())
        self.put("stage5/post_hoc_ranges.json", dict(schema_version=1, ranges=[dict(d["ranges"][0], id="quality")]))
        report = read(Path(self.cli("fragility").strip()))
        self.assertEqual(report["overall"], "not_assessable")
        self.assertEqual(report["withdrawn"][0]["upper_change"], 1)
        self.assertTrue(all(row["post_hoc"] for row in report["results"]))
        with self.assertRaisesRegex(ValueError, "FRAG_POST_HOC_UNDISCLOSED"):
            f.check_finish(self.root, "Expand.", {"decision": "Expand"})
        with self.fork_run():
            bad = deepcopy(report)
            bad["results"][0]["post_hoc"] = False
            self.put("stage5/fragility_v3.json", bad)
            with self.assertRaisesRegex(ValueError, "FRAG_RECORD_STALE"):
                f.check_finish(self.root, "Post hoc.", {"decision": "Expand"})
        self.put("stage5/stage5_conclusion_v2.md", "Expand. Post hoc sensitivity. Observational only.")
        self.review(review_identity.subjects(self.root, 5), n=2, stage=5)
        self.close(5)
        self.assertIn("Post hoc", self.cli("exec-brief", "--stage", 5))
        self.cli("verify", 5)

    def test_no_flip(self):
        self.finish("no_flip")
        self.assertIn("No action change", self.cli("exec-brief", "--stage", 5))
        for name in ("holds", "fragility"):
            with self.fork_run():
                path = self.root / f"stage5/{name}.json"
                new = self.put(f"stage5/{name}_v2.json", path.read_text() + " ")
                os.utime(new, ns=(path.stat().st_mtime_ns,)*2)
                self.assertIn("critique missing hash", str(self.gate(5, 1)))
