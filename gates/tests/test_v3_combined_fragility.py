"""Hand-worked joint grids and Stage 5 replay in both lock modes."""
import json
import unittest
from copy import deepcopy
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from gates import fragility as f, review_identity
from gates.executive_brief import finish_limits, pair_limit
from gates.harness.files import read
from gates.tests.test_hardened_harness import PYTHON, R, SyntheticRun
from gates.tests.test_v3_fragility import fixture


class Workflow(SyntheticRun, unittest.TestCase):
    def design(self):
        subjects = super().design()
        subjects[-1].write_text(json.dumps(self.data["declaration"]))
        subjects.append(Path(self.cli("sensitivity").strip()))
        return subjects

    def run_pair(self, *flags):
        self.data = fixture("pair_flip")
        self.root = self.home / "pairs"
        self.note.write_text("Require 95% in June 2026. Require 80%. Require volume 100.")
        self.cli("init", *flags, "--brief", self.note, "--db", self.home / "db", "--case-id", "pairs")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id")
        live = json.dumps(self.data["stage4_result"])
        self.tracks(PYTHON.replace('{"answer":1}', live, 1), R.replace('{"answer":1}', live, 1))
        for track in "ab":
            self.put(f"stage4/track_{track}_result.json", live)
        self.close(4)
        report = read(Path(self.cli("fragility").strip()))
        self.assertEqual(report["combined"], self.data["expected"]["combined"])
        self.put("stage5/stage5_conclusion.md", "Expand. Observational only.")
        self.put("stage5/stage5_submission.json", {"decision": "Expand"})
        self.cli("holds")
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.close(5)
        self.cli("verify", 5)
        self.assertIn("Moving rate by -0.4 percentage points and volume by -4 count together would select "
                      "hold steady. Neither change does so alone. Smallest tested joint change. "
                      "This is an evidence limit.", self.cli("exec-brief", "--stage", 5))
        report["combined"]["results"][0]["tested_points"] += 1
        self.put("stage5/fragility_v2.json", report)
        with self.assertRaisesRegex(ValueError, "FRAG_RECORD_STALE"):
            f.check_finish(self.root, "", {"decision": "expand"})

    def test_real(self):
        self.run_pair()

    def test_simulation(self):
        self.run_pair("--simulation")


def branch(action, *conditions):
    return dict(action=action, when=[dict(input=k, operator=op, threshold=t) for k, op, t in conditions])


def numeric_design(names="xy", unit="number"):
    d = fixture("pair_flip")["declaration"]
    d["pairs"] = [list(pair) for pair in combinations(names, 2)]
    d["ranges"] = [dict(d["ranges"][1], id=k, unit=unit, lower_change=-2, upper_change=2) for k in names]
    d["rule"] = dict(inputs={k: dict(unit=unit, pointer="/"+k) for k in names},
                     branches=[branch("stop", ("x", "!=", 0), ("y", "!=", 0))], otherwise="go")
    return d


def combined(d, data, original=None):
    f.validate(d)
    return f.calculate(d, data, original=original)["combined"]


def row(d, **data):
    return combined(d, data)["results"][0]


class Search(unittest.TestCase):
    def setUp(self):
        data = fixture("pair_flip")
        self.d = data["declaration"]
        self.data = data["stage4_result"]

    def test_fixtures(self):
        for name in ("pair_flip", "pair_no_flip"):
            data = fixture(name)
            expected = data["expected"]
            f.validate(data["declaration"])
            report = f.calculate(data["declaration"], data["stage4_result"])
            self.assertEqual(report["baseline_action"], expected["baseline_action"])
            self.assertEqual(report["overall"], expected["result"])
            self.assertEqual([r["result"] for r in report["results"]], [expected["result"]]*2)
            self.assertEqual(report["combined"], expected["combined"])
        flips = [(i, j) for i in range(-10, 11) for j in range(-20, 21)
                 if i and j and 803+i < 800 and 103+j < 100]
        self.assertEqual(len(flips), 119)
        self.assertEqual(min(flips, key=lambda p: (max(-2*p[0], -p[1]), -2*p[0]-p[1])), (-4, -4))

    def test_distance(self):
        d = numeric_design()
        for r, bound in zip(d["ranges"], (10, 5)):
            r.update(lower_change=-bound, upper_change=bound)
        d["rule"]["branches"] = [branch("wait", ("x", ">=", 2), ("y", ">=", 3)),
                                 branch("stop", ("x", ">=", 5), ("y", ">=", 2))]
        result = row(d, x=0, y=0)
        self.assertEqual(result["alternative_action"], "stop")
        self.assertEqual(result["nearest_flip"]["changes"], dict(x="5", y="2"))
        self.assertEqual(result["nearest_flip"]["largest_share"], "1/2")

    def test_ties(self):
        result = row(numeric_design(), x=0, y=0)
        self.assertEqual(result["nearest_flip"]["changes"], dict(x="-1", y="-1"))
        self.assertEqual([(t["changes"], t["alternative_action"]) for t in result["tied_flips"]],
                         [(dict(x=x, y=y), "stop") for x, y in [("-1", "1"), ("1", "-1"), ("1", "1")]])

    def counts(self):
        d = numeric_design(["n", "total"], "count")
        d["rule"]["inputs"]["rate"] = dict(unit="percent", pointer="/rate", ratio_of=["n", "total"])
        d["rule"]["branches"] = [branch("recount", ("n", ">=", 1001))]
        d["rule"]["otherwise"] = "expand"
        for r in d["ranges"]:
            r.update(lower_change=0)
        return d

    def test_counts(self):
        d = self.counts()
        d["rule"].update(branches=[branch("expand", ("rate", ">=", 80))], otherwise="hold")
        for r in d["ranges"]:
            r.update(lower_change=-1, upper_change=1)
        result = row(d, n=801, total=1000, rate=80.1)
        self.assertEqual(result["nearest_flip"]["changes"], dict(n="-1", total="1"))
        self.assertEqual(result["each_alone"], dict(n="expand", total="expand"))
        self.assertEqual(result["binding_condition"], ["rate >= 80"])
        self.assertFalse(result["tied_flips"])

    def test_joint_feasibility(self):
        result = row(self.counts(), n=999, total=1000, rate=99.9)
        self.assertEqual(result["nearest_flip"]["changes"], dict(n="2", total="1"))
        self.assertEqual(result["each_alone"], dict(n=None, total="expand"))
        self.assertIn("infeasible alone", pair_limit(result))
        self.assertNotIn("Neither", pair_limit(result))

    def test_no_feasible_points(self):
        d = self.counts()
        d["ranges"][1].update(lower_change=-2, upper_change=0)
        result = row(d, n=999, total=1000, rate=99.9)
        self.assertEqual((result["result"], result["reason"], result["skipped_points"]),
                         ("not_assessable", "no_feasible_points", 4))
        self.assertEqual(row(d)["reason"], "input_missing")

    def test_constraints(self):
        self.d["ranges"][1]["constraints"] = [dict(operator=">=", value=100)]
        result = row(self.d, **self.data)
        self.assertEqual((result["result"], result["tested_points"], result["skipped_points"]),
                         ("no_flip_in_range", 460, 340))
        self.assertIn("within the tested range", pair_limit(result))

    def test_priority(self):
        rule = self.d["rule"]
        rule["inputs"].update(missing=dict(unit="percent", pointer="/missing"),
                              late=dict(unit="count", pointer="/late"))
        rule["branches"].insert(0, branch("pause", ("missing", ">", 15), ("late", ">", 10)))
        rate, volume = self.d["ranges"]
        self.d["ranges"] += [dict(rate, id="missing"), dict(volume, id="late", lower_change=-5, upper_change=5)]
        self.d["pairs"] = [["missing", "late"]]
        result = row(self.d, **dict(self.data, rate=85, missing=14.8, late=9))
        self.assertEqual(result["nearest_flip"]["changes"], dict(missing="0.3", late="2"))
        self.assertEqual(result["alternative_action"], "pause")
        self.d["pairs"] = [["rate", "volume"]]
        result = row(self.d, **dict(self.data, missing=16, late=12, action="pause"))
        self.assertEqual(result["result"], "no_flip_in_range")

    def test_coarse(self):
        self.d["rule"]["branches"][1]["when"][0]["threshold"] = 1000
        self.d["ranges"][1].update(lower_change=-1000, upper_change=1000)
        result = row(self.d, **dict(self.data, volume=1500))
        self.assertFalse(result["full_grid"])
        self.assertEqual(result["resolution"]["volume"], "22")
        self.assertEqual(result["tested_points"], 1900)
        self.assertEqual(result["nearest_flip"]["changes"], dict(rate="-0.4", volume="-501"))
        self.assertEqual(result["nearest_flip"]["largest_share"], "501/1000")
        result = combined(self.d, dict(self.data, volume=2100))
        self.assertEqual(result["overall"], "no_flip_at_tested_points")
        self.assertIn("at the tested points", pair_limit(result["results"][0]))

    def test_validation(self):
        d = numeric_design("xyzab")
        f.validate(d)
        self.assertEqual(len(d["pairs"]), 10)
        bad = numeric_design("xyzabc")
        bad["pairs"] = bad["pairs"][:11]
        single = dict(d, combination_policy="one_at_a_time")
        missing = deepcopy(d)
        del missing["pairs"]
        for invalid in [bad, single, missing, *(dict(d, pairs=p) for p in (
                [], None, "xy", ["xy"], [["x"]], [["x", "y", "z"]], [["x", []]], [["x", "x"]],
                [["x", "unknown"]], [["x", "y"], ["y", "x"]], [["x", "y"]]*2))]:
            with self.subTest(pairs=invalid.get("pairs")), self.assertRaisesRegex(ValueError, "FRAG_RANGES_INVALID"):
                f.validate(invalid)
        d = self.counts()
        d["ranges"].append(self.d["ranges"][0])
        for name in ("n", "total"):
            with self.assertRaisesRegex(ValueError, "pair the two counts instead"):
                f.validate(dict(d, pairs=[[name, "rate"]]))
        d["rule"]["inputs"]["status"] = dict(unit="category", pointer="/status")
        d["ranges"].append(dict(id="status", kind="category", unit="category", alternatives=["ok"],
                                basis="test", source_ref="note", constraints=[]))
        with self.assertRaisesRegex(ValueError, "categories are tested alone"):
            f.validate(dict(d, pairs=[["status", "n"]]))

    def test_legacy(self):
        # Complete single-input report fields from 5a560ea.
        common = dict(variable_id="rate", unit="percentage_points", tested_range=["-1", "1"],
                      search_method="grid", resolution="0.1", tied_flip=None,
                      post_hoc=False, limitations=["one_at_a_time"])
        for name, expected in [
                ("small_flip", dict(common, baseline_value="80.1", nearest_flip=dict(change="-0.2", value="79.9"),
                                    alternative_action="hold_steady", binding_condition=["rate >= 80"], result="flip_found")),
                ("no_flip", dict(common, baseline_value="85", nearest_flip=None, alternative_action=None,
                                 binding_condition=[], result="no_flip_in_range"))]:
            old = fixture(name)
            report = f.calculate(old["declaration"], old["stage4_result"])
            self.assertEqual(report, dict(baseline_action="expand", overall=expected["result"], reason=None,
                                          results=[expected], withdrawn=[]))
            with TemporaryDirectory() as tmp:
                (Path(tmp) / "fragility.json").write_text(json.dumps(report))
                self.assertEqual(len(list(finish_limits(Path(tmp)))), 1)

    def test_post_hoc(self):
        singles = dict(self.d, combination_policy="one_at_a_time")
        del singles["pairs"]
        changed = deepcopy(self.d)
        changed["ranges"][1]["upper_change"] = 21
        reverse = dict(self.d, pairs=[["volume", "rate"]])
        self.assertFalse(combined(reverse, self.data, self.d)["results"][0]["post_hoc"])
        for current, prior in [(self.d, singles), (singles, self.d), (changed, self.d), (f.DEFAULT, self.d)]:
            report = f.calculate(current, self.data, original=prior)
            block = report["combined"]
            self.assertEqual(block["overall"], "not_assessable")
            self.assertEqual(block["withdrawn"], prior.get("pairs", []))
            self.assertEqual([r["post_hoc"] for r in block["results"]], [True]*len(current.get("pairs", [])))
            with TemporaryDirectory() as tmp, patch.object(f, "report", return_value=report), patch.object(f, "check_trace"):
                directory = Path(tmp) / "stage5"
                directory.mkdir()
                (directory / "fragility.json").write_text(json.dumps(report))
                self.assertTrue(any("Post hoc" in line and "volume" in line for line in finish_limits(directory)))
                with self.assertRaisesRegex(ValueError, "FRAG_POST_HOC_UNDISCLOSED"):
                    f.check_finish(Path(tmp), "", {"decision": "expand"})
                f.check_finish(Path(tmp), "Post hoc.", {"decision": "expand"})

    def test_claims(self):
        claim = "The decision is robust within the tested range"
        block = combined(self.d, self.data)
        with self.assertRaisesRegex(ValueError, "FRAG_UNSUPPORTED_CLAIM.*alone"):
            f.check_claims(claim, "no_flip_in_range", block)
        f.check_claims(claim + " when inputs move alone.", "no_flip_in_range", block)
        f.check_claims(claim, "no_flip_in_range", combined(self.d, dict(self.data, volume=120)))

    def test_withdrawn_pair_limits_claims(self):
        # The declared pair flips. Dropping it after execution must not allow a broader claim.
        singles = dict(self.d, combination_policy="one_at_a_time")
        del singles["pairs"]
        report = f.calculate(singles, self.data, original=self.d)
        self.assertEqual((report["overall"], report["combined"]["results"]), ("no_flip_in_range", []))
        claim = "The decision is robust within the tested range"
        with TemporaryDirectory() as tmp, patch.object(f, "report", return_value=report), patch.object(f, "check_trace"):
            directory = Path(tmp) / "stage5"
            directory.mkdir()
            (directory / "fragility.json").write_text(json.dumps(report))
            with self.assertRaisesRegex(ValueError, "FRAG_UNSUPPORTED_CLAIM.*alone"):
                f.check_finish(Path(tmp), "Post hoc. " + claim + ".", {"decision": "expand"})
            f.check_finish(Path(tmp), "Post hoc. " + claim + " when inputs move alone.", {"decision": "expand"})
        # A pair dropped before execution was never part of the locked design.
        self.assertNotIn("combined", f.calculate(singles, self.data, original=singles))

    def test_notes_and_single_flip(self):
        with patch.object(f, "declaration", return_value=self.d):
            self.d["ranges"][1]["upper_change"] = 100
            self.assertIn("rule not exercised by fixtures; pair grid will be coarser", f.check_design(None, {}))
            del self.d["pairs"]
            self.d["combination_policy"] = "one_at_a_time"
            self.assertIn("no pairs declared", f.check_design(None, {}))
        d = numeric_design()
        d["rule"]["branches"] = [branch("stop", ("x", ">=", 1))]
        self.assertIn("The change to x does so alone.", pair_limit(row(d, x=0, y=0)))

    def test_full_cap_and_mixed_outcomes(self):
        d = numeric_design("xyzab")
        for r in d["ranges"]:
            r.update(lower_change=-50, upper_change=50)
        data = dict.fromkeys("xyzab", 0)
        result = combined(d, data)
        self.assertEqual(result["overall"], "flip_found")
        self.assertEqual([r["tested_points"] for r in result["results"]], [10000]*10)
        self.assertTrue(all(r["full_grid"] for r in result["results"]))
        d["pairs"] = [["x", "z"], ["y", "z"]]
        d["ranges"][0]["upper_change"] = 500
        result = combined(d, data)
        self.assertEqual(result["overall"], "no_flip_at_tested_points")
        d["ranges"][1]["constraints"] = [dict(operator="==", value=0)]
        self.assertEqual(combined(d, data)["overall"], "not_assessable")

    def test_asymmetric_ranges_and_assumptions(self):
        d = numeric_design()
        d["rule"]["inputs"]["x"] = dict(unit="number", locked_value=0)
        d["ranges"][0].update(kind="assumption", lower_change=-3, upper_change=1)
        d["ranges"][1].update(lower_change=-1, upper_change=3)
        result = row(d, y=0)
        self.assertEqual(result["nearest_flip"]["changes"], dict(x="-1", y="1"))
        self.assertEqual(result["nearest_flip"]["range_shares"], dict(x="1/3", y="1/3"))
