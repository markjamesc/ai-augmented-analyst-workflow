"""Project-layout model verification, synthetic controls and end-to-end lock replay."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gates import ml_branch as ML, project_provenance as PP, stage_gates as SG, techlock
from gates.common import Gate, ref_of
from gates.run import run_gate
from gates.tests import fixture_project as F, test_ml_branch as T


def checked(root, gid):
    rec = run_gate(gid, str(root))
    if rec["result"] != "PASS":
        raise AssertionError((gid, rec.get("error"), [c for c in rec["checks"] if c["result"] == "FAIL"]))
    return rec


def prepare(root, mode, legacy=False):
    settings = {}
    extra = {}
    if mode != "None":
        settings = {"stage3_locked_design.json": {"ml_mode": mode},
                    "analytical_target": {"allowed_claim_types": ["descriptive", "recommendation", "predictive"]}}
    if mode != "None" and not legacy:
        md = extra["ml_design"] = T.make_design(mode)
        md["features"]["allowed"] = ["x1"]
        md["model_decision"].update(justification="Estimate the response to prioritize future units",
                                    no_model_alternative="A constant threshold ignores the pre-outcome trend")
        md["metrics"]["secondary"] = []
        md["tuning"]["method"] = "none"
        if mode == "A":
            md["fixtures"]["known_prediction_cases"] = md["model_only"]["fixtures"] = ["F-ML-1"]
        else:
            md["decision_output"]["path"] = "outputs/ra/summary.csv"
    F.build_r_project(str(root), last=3, extras=settings)
    F.add_stage2(str(root), str(root.parent / "pin"))
    if not legacy:
        T._edit_json(root, PP.PIN, lambda p: p.update(workflow_version="v3.0.0-dev"))
    F.add_feasibility(str(root))
    F.add_stage3(str(root), design_extra=extra)
    for gid in ("G1", "G2", "G2F", "G3S", "G3K"):
        checked(root, gid)
    if not F.lock_design(str(root)):
        problems, readiness = techlock.preconditions(str(root), "3")
        raise AssertionError(([x for x in problems if not x[1]],
                              [c for c in readiness["checks"] if c["result"] == "FAIL"]))
    checked(root, "G3")
    return settings


def build_model(root, mode, builder):
    directory = f"{ML.ML_DIR}/{builder}"
    work = root / directory
    work.mkdir(parents=True)
    sources = [builder + ".R", "config.R", "model.R", "ml_usage_log.R"]
    for filename in sources:
        origin = ML.HELPER_PATH if filename == "ml_usage_log.R" else Path(F.HERE) / "r/ml_e2e" / filename
        shutil.copyfile(origin, work / filename)
    if mode == "A":
        shutil.copyfile(root / "fixtures/unit.csv", work / "example.csv")
    snapshot = root / "data/snapshot.sqlite"
    before = F.sha(snapshot)
    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT * FROM units ORDER BY row_id")
        T._wcsv(root, directory + "/units.csv", [c[0] for c in rows.description], rows)
    guard = "outputs/ra/summary.csv"
    if mode == "B":
        prior = ref_of(root, guard)
    result = subprocess.run([F.rscript(), sources[0]], cwd=work, capture_output=True, text=True)
    if result.returncode:
        raise AssertionError(result.stderr)
    assert F.sha(snapshot) == before
    trace = directory + "/trace.txt"
    F.wt(root, trace, f"{sources[0]} read units.csv from {before}, exit {result.returncode}\n" + result.stderr)

    def ref(name):
        return ref_of(root, directory + "/" + name)

    receipt = dict(ml_mode=mode, builder=builder, design_ref=ref_of(root, ML.DESIGN_REL), seed=4242,
                   fitted_model=ref("fit.rds"), rerun_usage_log=ref("usage_log_rerun.csv"),
                   feature_list=["x1"], usage_helper=dict(path=ML.HELPER_REL, sha256=ML.helper_sha()),
                   claims_beats_baseline=True, lift_supported=True,
                   claim=dict(type="predictive", statement="Forecast unit response"),
                   assumptions_status=[dict(id="MA1", status="held", evidence="Same scale across all periods")],
                   rerun=dict(metrics=ref("metrics_rerun.json"), predictions=ref("predictions_rerun.csv")))
    for filename in ("split_manifest.csv", "usage_log.csv", "modeling_frame.csv", "predictions.csv",
                     "metrics.json", "uncertainty.json", "uncertainty_draws.csv"):
        receipt[filename.split(".")[0]] = ref(filename)
    if mode == "A":
        receipt["fallback_applied"] = False
    else:
        receipt["decision_output_guard"] = dict(path=guard, sha256_before_model=prior["sha256"],
                                                sha256_after_model=ref_of(root, guard)["sha256"])
    sources.append("units.csv")
    if mode == "A":
        sources.append("example.csv")
    T.bind_model(root, directory, receipt, [directory + "/" + p for p in sources], trace)
    F.wj(root, directory + "/ml_receipt.json", receipt)


def outputs(root, mode):
    F.add_stage4_outputs(root)
    o = F.rj(root, PP.OUTPUTS)
    manifests = {}
    for impl in PP.IMPLEMENTATIONS:
        fx, live = o["fixtures"][impl], o["outputs"][impl]
        if mode == "A" and impl != "sql":
            fx["F-ML-1"] = ref_of(root, f"{ML.ML_DIR}/{impl}/fixture.csv")
            live["scores"] = ref_of(root, f"{ML.ML_DIR}/{impl}/scores.csv")
        trace = f"outputs/{impl}/trace.txt"
        F.wt(root, trace, f"Synthetic summary and worked fixture for {impl}")
        sources = ["sql/g3s/counts.sql"] if impl == "sql" else ["data/orders.csv"]
        if mode == "A" and impl != "sql":
            sources.extend(f"{ML.ML_DIR}/{impl}/{p}" for p in (impl + ".R", "model.R", "config.R"))
        m = T.manifest(root, impl, sources, trace)
        m.update(fixtures=fx, outputs=live)
        manifests[impl] = F.wj(root, f"outputs/{impl}/manifest.json", m)
    o["provenance"] = dict(execution_id="execution", manifests=manifests)
    F.wj(root, PP.OUTPUTS, o)


def review(root, mode):
    F.add_g4c_review(root)
    if mode == "None":
        return
    rv = F.rj(root, ML.REVIEW_REL)
    for builder in ML.builders_for(mode, F.rj(root, ML.DESIGN_REL))[0]:
        for name in ("ml_receipt.json", "ml_provenance.json"):
            rv["subjects"].append(ref_of(root, f"{ML.ML_DIR}/{builder}/{name}"))
    rv["model_review"] = dict(reviewer=dict(tool="claude", model="synthetic-review"),
                              validity=dict(verdict="accepted", reason="Features precede the forecast window"),
                              assumptions=[dict(id="MA1", verdict="accepted", reason="Units are invariant by construction")])
    F.wj(root, ML.REVIEW_REL, rv)


def finish(root, mode, settings):
    if mode == "A":
        for builder in ML.BUILDERS:
            build_model(root, mode, builder)
    outputs(root, mode)
    checked(root, "G4a")
    checked(root, "G4b")
    if mode == "B":
        build_model(root, mode, "ra")
    F.build_r_project(str(root), last=4, extras=settings, first=4)
    review(root, mode)
    checked(root, "G4c")
    checked(root, "G4d")
    if not F.lock_stage4(str(root)):
        raise AssertionError([p for p in techlock.preconditions(str(root), "4")[0] if not p[1]])
    for stage in ("3", "4"):
        bad = [p for p in techlock.validate(str(root), stage) if not p[1]]
        if bad:
            raise AssertionError(bad)


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.base = Path(tmp.name)
        for mode in ("B", "A", "None"):
            root = cls.base / mode
            if mode == "None":
                # Create the lock with the pre-M7 check list, then replay with the hooks enabled.
                with (patch.object(ML, "project_design"), patch.object(ML, "impls_for", return_value=SG.IMPLS),
                      patch.object(SG.EXP, "project_design"), patch.object(SG.EXP, "agreement_checks")):
                    settings = prepare(root, mode)
            else:
                settings = prepare(root, mode)
            assert not (root / "artifacts/stage4").exists()
            finish(root, mode, settings)

    def test_bindings(self):
        for mode in ("A", "B"):
            root = self.base / mode
            subjects = F.rj(root, ML.LOCK_REL)["subjects"]
            for path in (ML.LOCKED_REL, ML.DESIGN_REL):
                self.assertIn(ref_of(root, path), subjects)
            b = F.rj(root, T.G4B)
            self.assertIn(ref_of(root, "outputs/ra/summary.csv"), b["inputs"])
            self.assertEqual(len(b["comparisons"]), 4 if mode == "A" else 3)
            self.assertEqual(b["mismatch_count"], 0)
            if mode == "A":
                self.assertIn("action", next(r for r in b["comparisons"] if r["output"] == "scores")["exact_fields"])
                self.assertIn("model", F.rj(root, "artifacts/stage4_validation_status.json")["evidence_receipts"])
            c = F.rj(root, "artifacts/gates/G4c.json")
            self.assertEqual(sum(row["check"].startswith("ML run:") for row in c["checks"]), 33 if mode == "A" else 16)
            for builder in ML.builders_for(mode, F.rj(root, ML.DESIGN_REL))[0]:
                receipt = F.rj(root, f"{ML.ML_DIR}/{builder}/ml_receipt.json")
                for _, ref, _ in ML._receipt_refs(receipt, mode):
                    self.assertIn(ref, c["inputs"])

    def copy(self, mode):
        return shutil.copytree(self.base / mode, self.base / self._testMethodName)

    def test_unversioned_pre_ml_lock_replays_only_while_current(self):
        root = self.base / self._testMethodName
        with patch.object(ML, "project_design"):
            prepare(root, "A", legacy=True)
        self.assertEqual(checked(root, "G3")["ml_status"], "unverified_v2")
        self.assertTrue(all(ok for _, ok, _ in techlock.validate(str(root), "3")))
        T._edit_json(root, ML.DESIGN_REL, lambda d: d.update(changed=True))
        self.assertIn(ML.D_DECLARED, T.failing(SG.g3(str(root))))

    def test_unversioned_pin_requires_ml_design(self):
        root = self.copy("None")
        (root / ML.LOCK_REL).unlink()
        T._edit_json(root, PP.PIN, lambda p: p.pop("workflow_version"))
        outputs = F.rj(root, PP.OUTPUTS)
        for mode in ("A", "B"):
            with self.subTest(mode=mode):
                T._edit_json(root, ML.LOCKED_REL, lambda d: d.update(ml_mode=mode))
                (root / PP.OUTPUTS).unlink()
                result = SG.g3(str(root))
                self.assertIn(ML.D_DECLARED, T.failing(result))
                self.assertIn("workflow_version", next(c["detail"] for c in result["checks"] if c["check"] == ML.D_DECLARED))
                F.wj(root, PP.OUTPUTS, outputs)
                self.assertIn("provenance", outputs)
                self.assertIn(ML.R_RECEIPT, T.failing(SG.g4c(str(root))))

    def test_design_changed_after_lock(self):
        root = self.copy("A")
        T._edit_json(root, ML.DESIGN_REL, lambda d: d.update(changed=True))
        self.assertIn(ML.R_RECEIPT, T.failing(SG.g4c(str(root))))
        self.assertFalse(all(ok for _, ok, _ in techlock.validate(str(root), "3")))

    def test_decision_changed_after_reconciliation(self):
        root = self.copy("B")
        F.wt(root, "outputs/ra/summary.csv", F.CSV_SUMMARY.replace("hold", "expand"))
        self.assertIn(ML.R_GUARD, T.failing(SG.g4c(str(root))))

    def test_stale_evidence_invalidates_release_and_lock(self):
        root = self.copy("B")
        F.wt(root, T.ML + "/uncertainty_draws.csv", "replicate,improvement\n1,0\n")
        self.assertIn("G4c PASS and current", T.failing(SG.g4d(str(root))))
        self.assertFalse(all(ok for _, ok, _ in techlock.validate(str(root), "4")))

    def test_agreement_does_not_validate_assumption(self):
        root = self.copy("A")
        self.assertEqual(SG.g4b(str(root))["result"], "PASS")
        T._edit_json(root, ML.REVIEW_REL, lambda r: r["model_review"]["assumptions"][0].update(
            verdict="rejected", reason="Both tracks assume stable units despite a scale change"))
        self.assertEqual(T.failing(SG.g4c(str(root))), {ML.REVIEW_CHECK})

    def test_review_coverage_and_disclosure(self):
        root = self.copy("A")
        rv = F.rj(root, ML.REVIEW_REL)
        model = rv["model_review"]
        model["validity"]["verdict"] = "uncertain"
        F.wj(root, ML.REVIEW_REL, rv)
        self.assertIn(ML.REVIEW_CHECK, T.failing(SG.g4c(str(root))))
        model["disclosure"] = "Limited extrapolation"
        F.wj(root, ML.REVIEW_REL, rv)
        self.assertEqual(SG.g4c(str(root))["result"], "PASS")
        rv["subjects"].pop()
        model["assumptions"] = []
        F.wj(root, ML.REVIEW_REL, rv)
        self.assertEqual(T.failing(SG.g4c(str(root))),
                         {ML.REVIEW_CHECK, "Risk Reviewer post-reconciliation review coverage"})

    def test_descriptive_difference_smaller_than_score_tolerance(self):
        root = self.copy("A")
        path = "outputs/rb/summary.csv"
        F.wt(root, path, F.CSV_SUMMARY.replace("15.5", "15.5000000001"))
        T._edit_json(root, PP.OUTPUTS, lambda o: o["outputs"]["rb"].update(summary=ref_of(root, path)))
        result = SG.g4b(str(root))
        self.assertIn("summary: ra vs rb exact match", T.failing(result))
        self.assertEqual(result["mismatch_count"], 2)

    def test_none_replays_without_any_additional_checks(self):
        root = str(self.base / "None")
        for path, body in F.DELIVERABLES.items():
            F.wt(root, path, body)
        F.claims_ledger(root)
        for gate in (SG.g1, SG.g2, SG.g3, SG.g4a, SG.g4b, SG.g4c, SG.g5p):
            actual = gate(root)
            with (patch.object(ML, "project_design"), patch.object(ML, "project_execution"),
                  patch.object(SG.EXP, "project_design"), patch.object(SG.EXP, "agreement_checks"),
                  patch.object(SG.EXP, "project_execution"), patch.object(SG.EXP, "finish_checks"),
                  patch.object(SG.TR, "project_design"), patch.object(SG.TR, "figure_checks"),
                  patch.object(SG.TR, "project_execution"), patch.object(SG.TR, "finish_checks", return_value=None),
                  patch.object(ML, "review_subjects", return_value=[]),
                  patch.object(ML, "impls_for", return_value=SG.IMPLS)):
                legacy = gate(root)
            for record in (actual, legacy):
                record.pop("checked_at_utc")
                self.assertEqual(record["result"], "PASS")
            self.assertEqual(actual, legacy)
        self.assertTrue(all(ok for _, ok, _ in techlock.validate(root, "3")))

    def test_stray_artifacts(self):
        root = self.copy("None")
        (root / ML.ML_DIR).mkdir()
        for gate in (SG.g3, SG.g4c):
            self.assertIn(ML.NONE_CHECK, T.failing(gate(str(root))))
        (root / ML.ML_DIR).rmdir()
        T._edit_json(root, ML.DESIGN_REL, lambda d: d.update(ml_design={}))
        self.assertIn(ML.NONE_CHECK, T.failing(SG.g3(str(root))))


class PlantedDefects(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        T.build_passing_project(self.root)
        self.assertEqual(T.run_design(self.root)["result"], "PASS")
        self.assertEqual(T.run_execution(self.root)["result"], "PASS")

    def test_shared_leakage_and_split_defects(self):
        def dirty(spec):
            T.add_feature(spec, "proxy", lambda row, i: row["y"] if i else "9999")

        def copied(spec):
            src, dst = T._last(spec, "test"), T._first(spec, "train")
            for key in spec["features"] + ["y"]:
                dst[key] = src[key]

        for change, expected in ((T.v_time_order, ML.R_TIME), (T.v_target_copy, ML.R_LEAK),
                                 (dirty, ML.R_LEAK), (copied, ML.R_LEAK), (T.v_test_in_model_fit, ML.R_USAGE),
                                 (T.v_test_twice, ML.R_TEST_ONCE), (T.v_forbidden_feature, ML.R_FEATURES)):
            with self.subTest(change=change.__name__):
                spec = T.make_spec()
                change(spec)
                T.write_project(self.root, spec)
                result = T.run_execution(self.root)
                self.assertEqual(T.res(result, ML.R_SHARED), "PASS")
                for builder in ML.BUILDERS:
                    self.assertEqual(T.res(result, f"{expected} [{builder}]"), "FAIL")

    def test_split_changed_then_rehashed(self):
        with (self.root / T.ML / "split_manifest.csv").open("a") as fh:
            fh.write("\n")
        self.assertIn(ML.R_RECEIPT, T.failing(T.run_execution(self.root)))
        T._rehash(self.root)
        self.assertIn(ML.R_PROVENANCE, T.failing(T.run_execution(self.root)))

    def test_invalid_claims(self):
        T._edit_json(self.root, T.LOCKED, lambda d: d["methodology"]["analytical_target"]["allowed_claim_types"].append("causal"))
        T._edit_json(self.root, T.DESIGN, lambda d: d["ml_design"]["identification"].update(claim_type="causal"))
        self.assertIn(ML.D_IDENTIFICATION, T.failing(T.run_design(self.root)))
        T.build_passing_project(self.root)
        T._edit_json(self.root, T.RECEIPT, lambda r: r["claim"].update(type="causal"))
        self.assertIn(ML.R_CLAIM, T.failing(T.run_execution(self.root)))

    def test_invalid_tolerances_and_fixture_ids(self):
        for field, relative in (("action", 0), (".pred", .0001)):
            tol = dict(fields=[field], absolute_tolerance=1e-6, relative_tolerance=relative, rounding_reason="Precision")
            T._edit_json(self.root, T.DESIGN, lambda d: d["reconciliation"]["outputs"][1].update(tolerance=tol))
            self.assertIn(ML.D_MODEL_ONLY, T.failing(T.run_design(self.root)))
        T.build_passing_project(self.root)
        T._edit_json(self.root, T.DESIGN, lambda d: d["fixtures"].pop())
        self.assertIn(ML.D_MODEL_ONLY, T.failing(T.run_design(self.root)))

    def test_mode_b_guard(self):
        for change in (T.p_decision_changed, T.p_guard_other_file):
            T.build_mode_b_project(self.root)
            self.assertEqual(T.run_execution(self.root)["result"], "PASS")
            change(self.root)
            self.assertIn(ML.R_GUARD, T.failing(T.run_execution(self.root)))

    def test_provenance(self):
        path = T.ML + "/ml_provenance.json"
        peer = F.rj(self.root, T.ML_RB + "/ml_provenance.json")

        def same_entry(m):
            m["entry"] = peer["entry"]
            m["sources"][0] = peer["sources"][0]

        for plant in (lambda m: m["snapshot"].update(opened_sha256="0"*64),
                      lambda m: m.update(mode="SIMULATED"), lambda m: m.update(stage3_lock={}),
                      lambda m: m["sources"].pop(), same_entry):
            T.build_passing_project(self.root)
            T._edit_json(self.root, path, plant)
            T._rehash_builder(self.root, T.ML)
            self.assertIn(ML.R_PROVENANCE, T.failing(T.run_execution(self.root)))

    def test_simulation(self):
        F.wj(self.root, "run_start.json", dict(simulation_mode=True))
        for directory in (T.ML, T.ML_RB):
            T._edit_json(self.root, directory + "/ml_provenance.json", lambda m: m.update(mode="SIMULATED"))
            T._rehash_builder(self.root, directory)
        self.assertEqual(T.run_execution(self.root)["result"], "PASS")

    def test_uncertainty_defects(self):
        for change in (dict(seed=1), dict(upper=0), dict(estimate=100), None):
            T.build_passing_project(self.root)
            path = T.ML + "/uncertainty.json"
            if change:
                T._edit_json(self.root, path, lambda u: u.update(change))
                T._rehash_builder(self.root, T.ML)
            else:
                (self.root / path).unlink()
            self.assertIn(ML.R_UNCERTAINTY, T.failing(T.run_execution(self.root)))

    def test_shifted_interval_and_recovery(self):
        directory = T.ML + "/v2"
        shutil.copytree(self.root / T.ML, self.root / "saved")
        shutil.copytree(self.root / "saved", self.root / directory)
        receipt = json.loads((self.root / T.RECEIPT).read_text().replace(T.ML + "/", directory + "/"))
        u = F.rj(self.root, directory + "/uncertainty.json")
        u.update(lower=u["estimate"] + .1, upper=u["estimate"] + 1.1)
        receipt["uncertainty"] = F.wj(self.root, directory + "/uncertainty.json", u)
        path = directory + "/uncertainty_draws.csv"
        T._wcsv(self.root, path, ["replicate", "improvement"],
                [[i, u["lower" if i % 2 else "upper"]] for i in range(1, 201)])
        receipt["uncertainty_draws"] = ref_of(self.root, path)
        T.bind_model(self.root, directory, receipt, ["src/ra.R", "src/helper.R"], "src/ra.R.trace")
        F.wj(self.root, T.RECEIPT, receipt)
        self.assertEqual(T.run_execution(self.root)["result"], "PASS")

    def test_fallback_and_duplicate_exemption(self):
        spec = T.make_spec()
        spec.update(pred_mode="bad", claims=False, disclosure="Use the locked rule")
        T.write_project(self.root, spec)
        self.assertEqual(T.run_execution(self.root)["result"], "PASS")
        T._edit_json(self.root, T.RECEIPT, lambda r: r.update(fallback_applied=False))
        self.assertIn(ML.R_CLAIM, T.failing(T.run_execution(self.root)))
        spec = T.make_spec()
        T.v_identical_row(spec)
        spec["design"]["duplicate_profiles"] = dict(expected=True, reason="Repeated discrete profiles")
        T.write_project(self.root, spec)
        result = T.run_execution(self.root)
        self.assertEqual(result["result"], "PASS")
        self.assertTrue(any("WARNING" in c["detail"] for c in result["checks"] if ML.R_LEAK in c["check"]))

    def test_missing_v3_design_is_never_legacy(self):
        F.wj(self.root, PP.PIN, dict(workflow_version="v3.0.0-dev"))
        gate = Gate("G3", str(self.root))
        ML.project_design(gate, "A", {})
        self.assertIn(ML.D_DECLARED, T.failing(gate.result()))

    def test_failed_assumption_requires_disclosed_fallback(self):
        T._edit_json(self.root, T.RECEIPT, lambda r: r["assumptions_status"][0].update(status="failed"))
        self.assertIn(ML.R_CLAIM, T.failing(T.run_execution(self.root)))
        T._edit_json(self.root, T.RECEIPT, lambda r: r.update(fallback_applied=True, disclosure="Scale shifted"))
        self.assertIn(ML.R_SHARED, T.failing(T.run_execution(self.root)))
        T._edit_json(self.root, T.ML_RB + "/ml_receipt.json", lambda r: r.update(
            assumptions_status=F.rj(self.root, T.RECEIPT)["assumptions_status"],
            fallback_applied=True, disclosure="Scale shifted"))
        self.assertEqual(T.run_execution(self.root)["result"], "PASS")

    def test_delivery_must_match_predictions_and_fallback(self):
        prediction = ML.read_csv(self.root / T.ML / "predictions.csv")[0][0]
        for score, flag, expected in ((prediction[".pred"], "FALSE", set()),
                                      ("999999", "FALSE", {ML.R_GUARD}),
                                      (prediction[".pred"], "TRUE", {ML.R_GUARD})):
            outputs = {}
            for builder in ML.BUILDERS:
                path = f"outputs/{builder}/scores.csv"
                T._wcsv(self.root, path, ["row_id", ".pred", "fallback_applied"],
                        [[prediction["row_id"], score, flag]])
                outputs[builder] = dict(scores=ref_of(self.root, path))
            T._edit_json(self.root, PP.OUTPUTS, lambda o: o.update(outputs=outputs))
            self.assertEqual(T.failing(T.run_execution(self.root)), expected)

    def test_delivery_rounding_and_coverage(self):
        prediction = ML.read_csv(self.root / T.ML / "predictions.csv")[0][0]
        value = ML._decimal(prediction[".pred"])
        design = F.rj(self.root, T.DESIGN)
        spec = design["reconciliation"]["outputs"][1]
        for key, rid, field, delta, count, ok in (
                ("row_id", prediction["row_id"], ".pred", "0.000001", 1, True),
                ("row_id", prediction["row_id"], ".pred", "0.0000011", 1, False),
                ("row_id", prediction["row_id"], "other", "0.000001", 1, False),
                ("row_id", "unseen", ".pred", "0", 0, False),
                ("segment", "all", ".pred", "0", 0, True)):
            spec.update(keys=[key], tolerance=dict(fields=[field], absolute_tolerance=1e-6))
            path = "outputs/ra/scores.csv"
            T._wcsv(self.root, path, [key, ".pred"], [[rid, str(value + ML._decimal(delta))]])
            F.wj(self.root, PP.OUTPUTS, dict(outputs=dict(ra=dict(scores=ref_of(self.root, path)))))
            gate = Gate("G4c", self.root)
            ML.r_guard(gate, ML._Run(gate, "A", design, "ra"))
            result = gate.result()
            self.assertEqual(result["result"] == "PASS", ok, result)
            self.assertIn(f"{count} rows compared", result["checks"][0]["detail"])
            self.assertIn(f"scores={count} of 1", result["checks"][0]["detail"])
            if rid == "unseen":
                self.assertIn("different key", result["checks"][0]["detail"])

    def test_v2_without_design(self):
        shutil.rmtree(self.root / ML.ML_DIR)
        (self.root / PP.OUTPUTS).unlink()
        F.wj(self.root, PP.PIN, dict(workflow_version="v2.0"))
        for mode in ("A", "B"):
            for fn in (ML.project_design, ML.project_execution):
                gate = Gate("G3", str(self.root))
                fn(gate, mode, {})
                self.assertEqual(gate.extra["ml_status"], "unverified_v2")
                self.assertFalse(gate.checks)
        F.wj(self.root, PP.OUTPUTS, dict(provenance={}))
        self.assertTrue(ML._active(gate, "B", {}))
        (self.root / PP.OUTPUTS).unlink()
        (self.root / ML.ML_DIR).mkdir()
        self.assertTrue(ML._active(gate, "A", {}))

    def test_auc_blank_draws(self):
        T.build_binary_project(self.root)
        T._edit_json(self.root, T.DESIGN, lambda d: d["ml_design"]["metrics"].update(
            primary="auc", higher_is_better=True, secondary=[]))
        T._edit_json(self.root, T.LOCK, lambda l: l.update(subjects=[ref_of(self.root, T.LOCKED),
                                                                    ref_of(self.root, T.DESIGN)]))
        frame = ML.read_csv(self.root / T.ML / "modeling_frame.csv")[0]
        pred = ML.read_csv(self.root / T.ML / "predictions.csv")[0]
        targets = {r["row_id"]: float(r["y"]) for r in frame}
        auc = ML._auc([targets[r["row_id"]] for r in pred], [float(r[".pred"]) for r in pred])
        for path in ("metrics.json", "metrics_rerun.json"):
            F.wj(self.root, T.ML + "/" + path, dict(partition="test", n=len(pred), primary="auc",
                 model=dict(auc=auc), baseline=dict(kind="train_prevalence", auc=.5)))
        T._rehash(self.root)
        r = F.rj(self.root, T.RECEIPT)
        T.synthetic_evidence(self.root, T.ML, r)
        F.wj(self.root, T.RECEIPT, r)
        T.mirror_builder(self.root)
        path = T.ML + "/uncertainty_draws.csv"
        for marker, missing in (("", 5), ("", 11), ("NA", 10), ("NA", 11)):
            T._wcsv(self.root, path, ["replicate", "improvement"],
                    [[i, marker if i <= missing else auc-.5 + (-1)**i] for i in range(1, 201)])
            r["uncertainty_draws"] = ref_of(self.root, path)
            T.bind_model(self.root, T.ML, r, ["src/ra.R", "src/helper.R"], "src/ra.R.trace")
            F.wj(self.root, T.RECEIPT, r)
            self.assertEqual(T.failing(T.run_execution(self.root)), set() if missing <= 10 else {ML.R_UNCERTAINTY})

    def test_uncertainty_commitments(self):
        for key, value in (("unit", "row"), ("level", 1), ("replicates", 199), ("seed", True),
                           ("method", "posthoc"), ("use", "ignore")):
            spec = T.make_spec()
            spec["design"]["uncertainty"][key] = value
            T.write_project(self.root, spec)
            self.assertIn(ML.D_UNCERTAINTY, T.failing(T.run_design(self.root)))

    def test_mode_b_discloses_unsupported_lift(self):
        spec = T.make_spec("B")
        spec["design"]["uncertainty"]["use"] = "required_for_lift"
        T.write_project(self.root, spec)
        estimate = F.rj(self.root, T.ML + "/uncertainty.json")["estimate"]
        spec["design"]["metrics"]["min_improvement_over_baseline"] = estimate - .1
        T.write_project(self.root, spec)
        T._edit_json(self.root, T.RECEIPT, lambda r: r.update(lift_supported=False))
        self.assertEqual(T.failing(T.run_execution(self.root)), {ML.R_CLAIM})
        T._edit_json(self.root, T.RECEIPT, lambda r: r.update(disclosure="Lower bound below minimum"))
        self.assertEqual(T.run_execution(self.root)["result"], "PASS")

    def test_lower_bound_required_for_lift(self):
        spec = T.make_spec()
        spec["design"]["uncertainty"]["use"] = "required_for_lift"
        T.write_project(self.root, spec)
        estimate = F.rj(self.root, T.ML + "/uncertainty.json")["estimate"]
        spec["design"]["metrics"]["min_improvement_over_baseline"] = estimate - .1
        T.write_project(self.root, spec)
        self.assertIn(ML.R_CLAIM, T.failing(T.run_execution(self.root)))
        for directory in (T.ML, T.ML_RB):
            T._edit_json(self.root, directory + "/ml_receipt.json",
                         lambda r: r.update(lift_supported=False, fallback_applied=True,
                                            disclosure="Lower bound below minimum, use locked rule"))
        self.assertEqual(T.run_execution(self.root)["result"], "PASS")
