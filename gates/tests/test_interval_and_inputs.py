"""gates/interval-and-inputs-v01: two Stage 4 checks in G4c (interval method match; printed decision inputs).
Synthetic projects only (fixture_project); no case data."""
from __future__ import annotations

import shutil
import unittest

from gates import design_inputs as DI
from gates import readiness as RD
from gates.run import run_gate
from gates.tests import fixture_project as F
from gates.tests.slim_bases import Copies, build_through_g4d, tmpdir

DESIGN = "artifacts/stage3_grok_design.json"
OUTPUTS = "artifacts/stage4/outputs.json"
METHOD, INPUTS = DI.METHOD_CHECK, DI.INPUTS_CHECK
IMPLS = ("ra", "rb", "sql")
D_METHODS = [{"id": "share_ci", "estimate": "share of active customers", "method": "Wilson"}]
D_INPUTS = ["n_customers", "n_active", "share_lower"]
GOOD_METHODS = {i: {"share_ci": "wilson score interval"} for i in IMPLS}
GOOD_INPUTS = {i: {"n_customers": 3, "n_active": 0, "share_lower": 0.31} for i in IMPLS}


def _edit(r, rel, fn):
    d = F.rj(r, rel)
    fn(d)
    F.wj(r, rel, d)


def res(rec, name):
    hit = [c for c in rec["checks"] if c["check"] == name]
    assert len(hit) == 1, name
    return hit[0]


class Canon(unittest.TestCase):
    def test_families(self):
        for a, b in [("Wilson", "wilson score interval"), ("Clopper-Pearson", "exact"), ("exact binomial", "Clopper Pearson exact CI"),
                     ("Wald", "normal approximation"), ("bootstrap", "BCa bootstrap"), ("percentile bootstrap", "Percentile Bootstrap")]:
            self.assertTrue(DI.methods_match(a, b), (a, b))

    def test_mismatches(self):
        for a, b in [("Wilson", "Wald"), ("Wilson", "exact"), ("bootstrap", "wilson"), ("percentile bootstrap", "bca bootstrap"),
                     ("percentile bootstrap", "bootstrap"), ("Wilson", ""), ("Wilson", None), ("Wilson", "TBD"), ("", "Wilson")]:
            self.assertFalse(DI.methods_match(a, b), (a, b))

    def test_design_inputs_union_and_malformed(self):
        d = {"decision_rule": {"inputs": ["a", {"name": "b"}], "applies_when": [{"inputs": ["c", "a"]}], "conditions": [{"inputs": [{"id": "d"}]}]}}
        self.assertEqual(DI.design_inputs(d), ["a", "b", "c", "d"])
        self.assertIsNone(DI.design_inputs({"decision_rule": {}}))
        for bad in ({"inputs": "a"}, {"inputs": [1]}, {"inputs": [{}]}):
            with self.assertRaises(ValueError):
                DI.design_inputs({"decision_rule": bad})


class Stage4Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tmpdir("ivi-")
        cls.c = Copies(build_through_g4d(cls.tmp))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def project(self, methods=GOOD_METHODS, inputs=GOOD_INPUTS, design_methods=D_METHODS, design_inputs=D_INPUTS):
        r = self.c.copy()

        def d(x):
            if design_methods is not None:
                x["interval_methods"] = design_methods
            if design_inputs is not None:
                x["decision_rule"]["inputs"] = design_inputs
        _edit(r, DESIGN, d)

        def o(x):
            if methods is not None:
                x["interval_methods"] = methods
            if inputs is not None:
                x["decision_inputs"] = inputs
        _edit(r, OUTPUTS, o)
        return r

    def g4c(self, r):
        return run_gate("G4c", r, record=False)

    # ---------------------------------------------------------------- legacy: field absent -> WARN, never FAIL
    def test_absent_design_fields_warn_and_pass(self):
        rec = self.g4c(self.c.copy())
        for n in (METHOD, INPUTS):
            c = res(rec, n)
            self.assertEqual(c["result"], "PASS", n)
            self.assertTrue(c["detail"].startswith("WARN:"), c["detail"])
        self.assertEqual(len(rec["warnings"]), 2)

    def test_gate_without_the_new_fields_still_passes(self):
        # the unmodified good-path project (G4c already recorded PASS in build_through_g4d) stays PASS
        self.assertEqual(self.g4c(self.c.copy())["result"], "PASS")

    # ---------------------------------------------------------------- 1. interval method
    def test_method_match_passes(self):
        c = res(self.g4c(self.project()), METHOD)
        self.assertEqual(c["result"], "PASS", c["detail"])
        self.assertFalse(c["detail"].startswith("WARN"))

    def test_method_mismatch_fails_with_clear_message(self):
        bad = {**GOOD_METHODS, "rb": {"share_ci": "Wald"}}
        c = res(self.g4c(self.project(methods=bad)), METHOD)
        self.assertEqual(c["result"], "FAIL")
        self.assertIn("share_ci/rb", c["detail"])
        self.assertIn("'Wald'", c["detail"])
        self.assertIn("'Wilson'", c["detail"])

    def test_method_missing_in_results_fails(self):
        for methods in (None, {"ra": GOOD_METHODS["ra"], "rb": GOOD_METHODS["rb"]}, {**GOOD_METHODS, "sql": {}},
                        {**GOOD_METHODS, "ra": {"share_ci": ""}}, {**GOOD_METHODS, "ra": {"share_ci": "TBD"}}):
            r = self.project(methods=methods)
            if methods is None:
                _edit(r, OUTPUTS, lambda x: x.pop("interval_methods", None))
            c = res(self.g4c(r), METHOD)
            self.assertEqual(c["result"], "FAIL", methods)
            self.assertIn("no method recorded", c["detail"])

    def test_malformed_design_method_row_fails(self):
        c = res(self.g4c(self.project(design_methods=[{"id": "share_ci"}])), METHOD)
        self.assertEqual(c["result"], "FAIL")
        self.assertIn("needs an id and a written method", c["detail"])

    def test_method_failure_blocks_stage4_readiness(self):
        r = self.project(methods={i: {"share_ci": "Wald"} for i in IMPLS})
        self.assertEqual(res(RD.design_readiness_checks(r, "prelock", "4"), METHOD)["result"], "FAIL")

    # ---------------------------------------------------------------- 2. printed decision inputs
    def test_inputs_all_printed_passes_including_zero(self):
        c = res(self.g4c(self.project()), INPUTS)
        self.assertEqual(c["result"], "PASS", c["detail"])   # n_active is 0: a value
        self.assertFalse(c["detail"].startswith("WARN"))

    def test_missing_inputs_fail_and_are_listed(self):
        bad = {**GOOD_INPUTS, "sql": {"n_customers": 3}, "ra": {**GOOD_INPUTS["ra"], "share_lower": None}}
        c = res(self.g4c(self.project(inputs=bad)), INPUTS)
        self.assertEqual(c["result"], "FAIL")
        for s in ("share_lower", "n_active", "'sql'", "'ra'"):
            self.assertIn(s, c["detail"])
        self.assertNotIn("'rb'", c["detail"])

    def test_empty_or_placeholder_value_and_absent_record_fail(self):
        for inputs in ({**GOOD_INPUTS, "rb": {**GOOD_INPUTS["rb"], "n_customers": ""}},
                       {**GOOD_INPUTS, "rb": {**GOOD_INPUTS["rb"], "n_customers": "PENDING"}},
                       {i: GOOD_INPUTS[i] for i in ("ra", "rb")}):
            self.assertEqual(res(self.g4c(self.project(inputs=inputs)), INPUTS)["result"], "FAIL", inputs)
        r = self.project()
        _edit(r, OUTPUTS, lambda x: x.pop("decision_inputs"))
        self.assertEqual(res(self.g4c(r), INPUTS)["result"], "FAIL")

    def test_applies_when_and_conditions_inputs_are_required_too(self):
        r = self.project()
        _edit(r, DESIGN, lambda x: x["decision_rule"].update(applies_when=[{"inputs": ["window_days"]}],
                                                              conditions=[{"inputs": [{"name": "snapshot_id"}]}]))
        c = res(self.g4c(r), INPUTS)
        self.assertEqual(c["result"], "FAIL")
        self.assertIn("window_days", c["detail"])
        self.assertIn("snapshot_id", c["detail"])

    def test_malformed_design_inputs_fail(self):
        c = res(self.g4c(self.project(design_inputs="n_customers")), INPUTS)
        self.assertEqual(c["result"], "FAIL")
        self.assertIn("malformed", c["detail"])

    def test_inputs_failure_blocks_stage4_readiness_and_is_stage4_only(self):
        r = self.project(inputs={i: {"n_customers": 3} for i in IMPLS})
        self.assertEqual(res(RD.design_readiness_checks(r, "prelock", "4"), INPUTS)["result"], "FAIL")
        # no Stage 5 gate reads these fields: G5P/G5 check names never mention them
        import inspect
        from gates import stage_gates as SG
        src = inspect.getsource(SG.g5) + inspect.getsource(SG.claim_checks) + inspect.getsource(SG.recommendation_trace_checks)
        self.assertNotIn("decision_inputs", src)
        self.assertNotIn("interval_methods", src)


if __name__ == "__main__":
    unittest.main()
