"""ML branch contract v01: Stage 3 design checks and Stage 4 execution checks (gates/ml_branch.py).

Every test builds a tiny synthetic project in a temp folder: 60 rows, 8 groups, a temporal_grouped split (train
2024-01 .. validation .. test), three numeric features and a continuous target. build_passing_project PASSes every
check; each broken variant carries ONE defect and must FAIL the named check (and, unless listed, no other check).
No R, no other repo file and no case data are needed.
"""
from __future__ import annotations

import contextlib
import copy
import csv
import datetime
import io
import math
import json
import os
import random
import re
import shutil
import tempfile
import unittest

from gates import ml_branch as M
from gates.common import FAIL, PASS, Gate, ref_of

LOCKED = "artifacts/stage3_locked_design.json"
DESIGN = "artifacts/stage3_grok_design.json"
ML_ROOT = "artifacts/stage4/ml"
ML = ML_ROOT + "/ra"          # builder ra; Mode A mirrors it to rb
ML_RB = ML_ROOT + "/rb"
RECEIPT = ML + "/ml_receipt.json"
DECISION_OUTPUT = "artifacts/stage4/decision_output.csv"
LOCK = "artifacts/stage3_technical_lock.json"
G4B = "artifacts/gates/G4b.json"
OUTPUTS = "artifacts/stage4/outputs.json"
OTHER_OUT = "artifacts/stage4/rb_summary.csv"
SEQ = {"P1": 1, "F1": 2, "M1": 3, "T1": 4, "V1": 5, "E1": 6, "E2": 7, "M2": 9}
GROUPS = [("G1", 9, "train"), ("G2", 9, "train"), ("G3", 9, "train"), ("G4", 9, "train"),
          ("G5", 6, "validation"), ("G6", 6, "validation"), ("G7", 6, "test"), ("G8", 6, "test")]


# ----------------------------------------------------------------------------------------------- fixture builder

def make_rows():
    rng = random.Random(20261208)
    start = datetime.date(2024, 1, 1)
    rows, i = [], 0
    for gid, n, part in GROUPS:
        for _ in range(n):
            i += 1
            x1, x2, x3 = rng.uniform(0, 10), rng.uniform(0, 5), rng.gauss(0, 1)
            y = 1.5 * x1 - 0.8 * x2 + 0.5 * x3 + rng.gauss(0, 3)
            rows.append({"row_id": f"R{i:03d}", "partition": part, "group_id": gid,
                         "time_value": (start + datetime.timedelta(days=i)).isoformat(),
                         "x1": f"{x1:.3f}", "x2": f"{x2:.3f}", "x3": f"{x3:.3f}", "y": f"{y:.3f}"})
    return rows


def make_design(mode):
    md = {
        "model_decision": {"use_model": True, "mode": mode,
                           "justification": "framing asks for a ranked score per synthetic unit",
                           "no_model_alternative": "a single-threshold rule was considered; it ignores x2 and x3"},
        "prediction_unit": "one row = one synthetic unit-day",
        "target": {"column": "y", "kind": "continuous"},
        "features": {"allowed": ["x1", "x2", "x3"],
                     "forbidden": [{"column": "customer_score", "reason": "computed after the outcome"}]},
        "split": {"kind": "temporal_grouped", "row_id_column": "row_id", "time_column": "time_value",
                  "group_column": "group_id", "proportions": {"train": 0.6, "validation": 0.2, "test": 0.2},
                  "proportion_tolerance": 0.03, "time_order": "train_before_validation_before_test",
                  "test_use": "final_evaluation_once"},
        "leakage_rules": [
            {"id": "LK1", "kind": "target", "statement": "no feature derived from y"},
            {"id": "LK2", "kind": "time", "statement": "train dates before validation dates before test dates"},
            {"id": "LK3", "kind": "group", "statement": "a group sits in one partition only"},
            {"id": "LK4", "kind": "preprocessing", "statement": "scaling fit on train rows only"},
            {"id": "LK5", "kind": "tuning", "statement": "tuning uses train and validation rows only"}],
        "preprocessing_fit": "train_only",
        "tuning": {"method": "validation_set", "uses": "train_and_validation_only"},
        "target_leak_abs_corr_max": 0.98,
        "baseline": {"kind": "train_mean", "description": "mean of y over the train rows"},
        "metrics": {"primary": "rmse", "higher_is_better": False, "secondary": ["mae"],
                    "min_improvement_over_baseline": 0.0},
        "reproducibility": {"seed": 4242, "rerun_tolerance": 1e-9},
        "model_class": "linear_reg",
        "fallback_when_no_lift": "the decision keeps the locked rule R1 unchanged",
        "fixtures": {"known_prediction_cases": ["F-ML-1", "F-ML-2"]},
    }
    md["uncertainty"] = dict(method="paired_bootstrap", statistic="improvement_over_baseline", unit="group",
                             level=.95, replicates=200, seed=4242, use="report_only")
    md["identification"] = dict(claim_type="predictive", statement="Forecast unit response", causal_rule=None,
                                assumptions=[dict(id="MA1", text="Stable scale", if_wrong="Withhold score", check="Compare units")])
    if mode == "A":
        md["model_only"] = dict(outputs=["scores"], fixtures=md["fixtures"]["known_prediction_cases"],
                                decision_inputs=[], score_fields=[".pred"])
    if mode == "B":
        for k in ("model_class", "fallback_when_no_lift", "fixtures"):
            del md[k]
        md["builder"] = "ra"
        md["decision_output"] = {"path": DECISION_OUTPUT, "reconciliation_output": "summary"}
    return md


def make_spec(mode="A"):
    """Everything the builder writes, as plain data; a broken variant edits one thing before write_project."""
    return {"mode": mode, "locked_mode": mode, "rows": make_rows(), "features": ["x1", "x2", "x3"], "target": "y",
            "design": make_design(mode), "extra_usage": [],
            "metrics": {"partition": "test", "n": None, "primary": "rmse", "model": {}, "baseline": {"kind": "train_mean"}},
            "rerun_primary": None, "seed": 4242, "claims": True, "disclosure": "",
            "predictions": True, "drop_predictions": 0, "pred_mode": "good"}


def add_feature(spec, name, fn, allow=True):
    """Add a feature column computed per row (fn(row, i) -> str) to the frame and the receipt's feature_list."""
    for i, r in enumerate(spec["rows"]):
        r[name] = fn(r, i)
    spec["features"].append(name)
    if allow:
        spec["design"]["features"]["allowed"].append(name)


def _write(root, rel, data):
    full = os.path.join(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(full, mode, **({} if mode == "wb" else {"encoding": "utf-8", "newline": ""})) as fh:
        fh.write(data)


def _wj(root, rel, obj):
    _write(root, rel, json.dumps(obj, indent=2) + "\n")


def _rj(root, rel):
    with open(os.path.join(root, rel), encoding="utf-8") as fh:
        return json.load(fh)


def _wcsv(root, rel, header, rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    _write(root, rel, buf.getvalue())


TRAIN_MEAN_PLACEHOLDER = [0.0]


def _predict(row, pred_mode):
    """The 'fitted model' of the synthetic project: the true signal (good) or a constant far from y (bad)."""
    if pred_mode == "bad":
        return 100.0
    if pred_mode == "train_mean":
        return TRAIN_MEAN_PLACEHOLDER[0]
    return 1.5 * float(row["x1"]) - 0.8 * float(row["x2"]) + 0.5 * float(row["x3"])


def true_metrics(spec, preds):
    """Plain-Python test-set rmse / mae of the written predictions and of the train-mean baseline (test side)."""
    rows = spec["rows"]
    test = [r for r in rows if r["partition"] == "test"]
    train_mean = sum(float(r["y"]) for r in rows if r["partition"] == "train") / sum(
        1 for r in rows if r["partition"] == "train")
    err_m = [float(r["y"]) - float(preds[r["row_id"]]) for r in test]
    err_b = [float(r["y"]) - train_mean for r in test]
    n = len(test)
    return {"model": {"rmse": (sum(e * e for e in err_m) / n) ** 0.5, "mae": sum(abs(e) for e in err_m) / n},
            "baseline": {"rmse": (sum(e * e for e in err_b) / n) ** 0.5, "mae": sum(abs(e) for e in err_b) / n}}


def usage_rows(spec):
    rows = spec["rows"]
    by = {p: [r["row_id"] for r in rows if r["partition"] == p] for p in ("train", "validation", "test")}
    out = []
    for sid, kind, parts in [("P1", "preprocess_fit", ["train"]), ("F1", "feature_select", ["train"]),
                             ("M1", "model_fit", ["train"]), ("T1", "tuning", ["train", "validation"]),
                             ("V1", "validation_eval", ["validation"]), ("E1", "final_test_eval", ["test"])]:
        out += [[sid, SEQ[sid], kind, rid] for p in parts for rid in by[p]]
    return out + [[sid, SEQ[sid], kind, rid] for sid, kind, rid in spec["extra_usage"]]


def source(root, path):
    digest = ref_of(root, path)["sha256"]
    return dict(path=path, reviewed_sha256=digest, staged_sha256=digest, after_sha256=digest)


def manifest(root, builder, sources, trace):
    snap = _rj(root, "artifacts/gates/G3S.json")["snapshot"]["sha256"]
    return dict(track=builder, execution_id="execution", stage3_lock=ref_of(root, LOCK), mode="REAL",
                verdict="PASS", signals=[], sources=[source(root, path) for path in sources],
                trace=ref_of(root, trace), snapshot={k+"_sha256": snap for k in ("expected", "before", "opened", "after")})


def bind_model(root, directory, receipt, sources, trace):
    prov = manifest(root, receipt["builder"], sources, trace)
    prov.update(kind="ml", entry=ref_of(root, sources[0]), evidence=M.evidence_map(receipt))
    path = directory + "/ml_provenance.json"
    _wj(root, path, prov)
    receipt["ml_provenance"] = ref_of(root, path)


def synthetic_evidence(root, directory, r):
    md = _rj(root, DESIGN)["ml_design"]
    metrics = _rj(root, directory + "/metrics.json")
    primary = metrics["primary"]
    sign = 1 if md["metrics"].get("higher_is_better") else -1
    estimate = sign * (metrics["model"][primary] - metrics["baseline"][primary])
    u = md["uncertainty"]
    _wj(root, directory + "/uncertainty.json", dict(u, estimate=estimate, lower=estimate-1, upper=estimate+1))
    _wcsv(root, directory + "/uncertainty_draws.csv", ["replicate", "improvement"],
          [[i, estimate + (-1)**i] for i in range(1, u["replicates"]+1)])
    for key, ext in (("uncertainty", ".json"), ("uncertainty_draws", ".csv")):
        r[key] = ref_of(root, directory + "/" + key + ext)
    r.update(lift_supported=r["claims_beats_baseline"], claim=dict(type="predictive", statement="Forecast unit response"),
             assumptions_status=[dict(id="MA1", status="held", evidence="Stable measurement scale")])
    if r["ml_mode"] == "A":
        r["fallback_applied"] = not r["lift_supported"]
    entry = "src/" + r["builder"] + ".R"
    _write(root, entry, "# Synthetic entry " + r["builder"])
    _write(root, entry + ".trace", "synthetic trace")
    bind_model(root, directory, r, [entry, "src/helper.R"], entry + ".trace")


def write_project(root, spec):
    """Write a full synthetic project for `spec` with correct hashes; returns root."""
    mode, rows = spec["mode"], spec["rows"]
    _wj(root, LOCKED, {"design_id": "D-SYN-1", "ml_mode": spec["locked_mode"],
                       "methodology": {"analytical_target": {"allowed_claim_types": ["predictive"]}}})
    _wj(root, DESIGN, {"design_id": "D-SYN-1", "ml_design": spec["design"],
                       "fixtures": [{"id": i} for i in ("F1", "F-ML-1", "F-ML-2")],
                       "reconciliation": {"outputs": [{"name": "summary", "keys": ["unit_id"]}, {"name": "scores"}]}})
    _write(root, "snapshot", "synthetic")
    _wj(root, "artifacts/gates/G3S.json", dict(result=PASS, gate="G3S", snapshot=ref_of(root, "snapshot"),
                                               inputs=[ref_of(root, "snapshot")]))
    _wj(root, OUTPUTS, dict(provenance=dict(execution_id="execution")))
    os.makedirs(os.path.join(root, "src"), exist_ok=True)
    shutil.copyfile(M.HELPER_PATH, os.path.join(root, "src/helper.R"))
    if spec.get("lock", True):
        _wj(root, LOCK, {"tool": "gates.techlock", "stage": "3", "actor": "parent",
                         "subjects": [ref_of(root, LOCKED), ref_of(root, DESIGN)]})
    _wcsv(root, ML + "/split_manifest.csv", ["row_id", "partition", "time_value", "group_id"],
          [[r["row_id"], r["partition"], r["time_value"], r["group_id"]] for r in rows])
    _wcsv(root, ML + "/usage_log.csv", ["step_id", "seq", "step_kind", "row_id"], usage_rows(spec))
    cols = ["row_id", spec["target"]] + spec["features"] + ["time_value", "group_id"]
    _wcsv(root, ML + "/modeling_frame.csv", cols, [[r[c] for c in cols] for r in rows])
    test = [r for r in rows if r["partition"] == "test"]
    TRAIN_MEAN_PLACEHOLDER[0] = sum(float(r["y"]) for r in rows if r["partition"] == "train") / sum(
        1 for r in rows if r["partition"] == "train")
    preds = {r["row_id"]: f"{_predict(r, spec['pred_mode']):.6f}" for r in test}
    truth = true_metrics(spec, preds)
    metrics = copy.deepcopy(spec["metrics"])
    metrics["model"] = {**truth["model"], **metrics["model"]}              # an explicit value overrides the true one
    metrics["baseline"] = {**truth["baseline"], **metrics["baseline"]}
    if metrics["n"] is None:
        metrics["n"] = len(test)
    _wj(root, ML + "/metrics.json", metrics)
    rerun = copy.deepcopy(metrics)
    if spec["rerun_primary"] is not None:
        rerun["model"]["rmse"] = spec["rerun_primary"]
    _wj(root, ML + "/metrics_rerun.json", rerun)
    receipt = {"design_ref": ref_of(root, DESIGN), "ml_mode": mode, "seed": spec["seed"],
               "split_manifest": ref_of(root, ML + "/split_manifest.csv"),
               "usage_log": ref_of(root, ML + "/usage_log.csv"),
               "modeling_frame": ref_of(root, ML + "/modeling_frame.csv"),
               "feature_list": list(spec["features"]),
               "metrics": ref_of(root, ML + "/metrics.json"),
               "rerun": {"metrics": ref_of(root, ML + "/metrics_rerun.json")},
               "claims_beats_baseline": spec["claims"], "disclosure": spec["disclosure"],
               "builder": "ra", "usage_helper": {"path": M.HELPER_REL, "sha256": M.helper_sha()}}
    base = spec.get("baseline_cell") or f"{TRAIN_MEAN_PLACEHOLDER[0]:.10f}"
    kept = test[:len(test) - spec["drop_predictions"]]
    _wcsv(root, ML + "/predictions.csv", ["row_id", ".pred", ".pred_baseline"],
          [[r["row_id"], preds[r["row_id"]], base] for r in kept])
    receipt["predictions"] = ref_of(root, ML + "/predictions.csv")
    shift = spec.get("rerun_pred_shift", 0.0)
    _wcsv(root, ML + "/predictions_rerun.csv", ["row_id", ".pred", ".pred_baseline"],
          [[r["row_id"], f"{float(preds[r['row_id']]) + shift:.6f}", base] for r in kept])
    receipt["rerun"]["predictions"] = ref_of(root, ML + "/predictions_rerun.csv")
    if mode == "B":
        _write(root, DECISION_OUTPUT, "unit_id,rule_action\nU1,keep\nU2,review\nU3,keep\n")
        sha = ref_of(root, DECISION_OUTPUT)["sha256"]
        _write(root, OTHER_OUT, "unit_id,rule_action\nU1,keep\nU2,review\nU3,keep\n")
        _wj(root, OUTPUTS, {"provenance": {"execution_id": "execution"}, "outputs": {"ra": {"summary": ref_of(root, DECISION_OUTPUT)},
                                        "rb": {"summary": ref_of(root, OTHER_OUT)}}})
        _wj(root, G4B, {"gate": "G4b", "result": "PASS", "inputs": [ref_of(root, OUTPUTS), ref_of(root, DECISION_OUTPUT),
                                                                   ref_of(root, OTHER_OUT)]})
        receipt["decision_output_guard"] = {"path": DECISION_OUTPUT, "sha256_before_model": sha,
                                            "sha256_after_model": sha}
    synthetic_evidence(root, ML, receipt)
    _wj(root, RECEIPT, receipt)
    if mode == "A":
        mirror_builder(root)
    return root


def mirror_builder(root):
    """Mode A: builder rb writes its own folder (here the same synthetic results) with its own receipt."""
    shutil.rmtree(os.path.join(root, ML_RB), ignore_errors=True)
    shutil.copytree(os.path.join(root, ML), os.path.join(root, ML_RB))
    r = _rj(root, RECEIPT)

    def move(o):
        if isinstance(o, dict):
            if isinstance(o.get("path"), str) and o["path"].startswith(ML + "/"):
                o["path"] = ML_RB + o["path"][len(ML):]
            for v in o.values():
                move(v)
    move(r)
    r["builder"] = "rb"
    synthetic_evidence(root, ML_RB, r)
    _wj(root, ML_RB + "/ml_receipt.json", r)


def build_passing_project(root):
    """Mode A project that PASSes every design and execution check."""
    return write_project(root, make_spec("A"))


def build_mode_b_project(root):
    """Mode B project (post-validation diagnostics only, decision output guarded) that PASSes every check."""
    return write_project(root, make_spec("B"))


def build_leaky_project(root):
    """Mode A project with two leaks: a test row used in model_fit AND a feature that is a copy of the target."""
    spec = make_spec("A")
    test_id = next(r["row_id"] for r in spec["rows"] if r["partition"] == "test")
    spec["extra_usage"].append(("M1", "model_fit", test_id))
    add_feature(spec, "y_copy", lambda r, i: r["y"])
    return write_project(root, spec)


# ----------------------------------------------------------------------------------------------- broken variants
# Each mutator edits a spec (before writing) and/or the written project (after); one defect each.

def _first(spec, part):
    return next(r for r in spec["rows"] if r["partition"] == part)


def _last(spec, part):
    return [r for r in spec["rows"] if r["partition"] == part][-1]


def _edit_json(root, rel, fn):
    d = _rj(root, rel)
    fn(d)
    _wj(root, rel, d)


def _rehash(root):
    """Rewrite every {path, sha256} reference in the receipt (what a builder who edited files can always do)."""
    def fix(o):
        if isinstance(o, dict):
            if "path" in o and "sha256" in o and isinstance(o["sha256"], str) and os.path.isfile(os.path.join(root, o["path"])):
                o["sha256"] = ref_of(root, o["path"])["sha256"]
            for v in o.values():
                fix(v)
    r = _rj(root, RECEIPT)
    for k in ("design_ref", "split_manifest", "usage_log", "modeling_frame", "metrics", "predictions"):
        if k in r:
            fix(r[k])
    fix(r.get("rerun"))
    _wj(root, RECEIPT, r)


def _edit_csv(root, rel, fn):
    with open(os.path.join(root, rel), encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    rows = fn(rows)
    _wcsv(root, rel, rows[0], rows[1:])


def v_test_in_model_fit(spec):
    spec["extra_usage"].append(("M1", "model_fit", _first(spec, "test")["row_id"]))


def v_test_in_tuning(spec):
    spec["extra_usage"].append(("T1", "tuning", _first(spec, "test")["row_id"]))


def v_test_twice(spec):
    spec["extra_usage"] += [("E2", "final_test_eval", r["row_id"]) for r in spec["rows"] if r["partition"] == "test"]


def v_preprocess_on_test(spec):
    spec["extra_usage"].append(("P1", "preprocess_fit", _last(spec, "test")["row_id"]))


def v_proportions_off(spec):
    for r in spec["rows"]:            # group G5 moves to train: 0.7 / 0.1 / 0.2 against 0.6 / 0.2 / 0.2
        if r["group_id"] == "G5":
            r["partition"] = "train"


def v_time_order(spec):
    _first(spec, "train")["time_value"] = "2024-12-31"     # a train row later than every test row


def v_group_shared(spec):
    _last(spec, "test")["group_id"] = "G1"                 # G1 is a train group


def v_forbidden_feature(spec):
    rng = random.Random(1)
    add_feature(spec, "customer_score", lambda r, i: f"{rng.uniform(0, 1):.3f}", allow=False)


def v_feature_not_allowed(spec):
    rng = random.Random(2)
    add_feature(spec, "x9", lambda r, i: f"{rng.uniform(0, 1):.3f}", allow=False)


def v_target_copy(spec):
    add_feature(spec, "y_copy", lambda r, i: r["y"])


def v_high_corr(spec):
    rng = random.Random(3)
    add_feature(spec, "y_proxy", lambda r, i: f"{float(r['y']) * 1.01 + rng.uniform(-0.01, 0.01):.4f}")


def v_identical_row(spec):
    src, dst = _first(spec, "train"), _last(spec, "test")
    for k in spec["features"] + [spec["target"]]:
        dst[k] = src[k]


def v_baseline_kind(spec):
    spec["metrics"]["baseline"]["kind"] = "majority_class"


def v_false_claim(spec):
    spec["pred_mode"] = "bad"                               # predictions far worse than the baseline; claims stays True
    spec["disclosure"] = "model does not beat the train-mean baseline"   # disclosure present, so only the claim is wrong


def v_no_disclosure(spec):
    spec["pred_mode"] = "bad"
    spec["claims"], spec["disclosure"] = False, "   "


def v_inflated_model_metric(spec):
    spec["metrics"]["model"]["rmse"] = 0.5                  # better than the predictions deliver; claim stays true


def v_inflated_baseline_metric(spec):
    spec["metrics"]["baseline"]["rmse"] = 50.0              # a baseline made to look bad


def d_unsupported_metric(spec):
    spec["design"]["metrics"]["primary"] = "r_squared"


def v_metrics_n(spec):
    spec["metrics"]["n"] = 11


def v_seed(spec):
    spec["seed"] = 1


def v_rerun(spec):
    spec["rerun_primary"] = 2.95            # the true rmse of the synthetic model is not 2.95


def v_prediction_missing(spec):
    spec["drop_predictions"] = 1


def p_stale_hash(root):
    with open(os.path.join(root, ML, "metrics.json"), "a", encoding="utf-8") as fh:
        fh.write("\n")                                      # same JSON, different bytes


def p_path_escape(root):
    _write(os.path.dirname(root), "x", "row_id,.pred\n")   # a real file outside the project
    _edit_json(root, RECEIPT, lambda r: r["predictions"].update(path="../x"))


def p_decision_changed(root):
    _write(root, DECISION_OUTPUT, "unit_id,rule_action\nU1,keep\nU2,expand\nU3,keep\n")


def d_missing_leakage_kind(spec):
    spec["design"]["leakage_rules"] = [r for r in spec["design"]["leakage_rules"] if r["kind"] != "group"]


def d_proportions_sum(spec):
    spec["design"]["split"]["proportions"]["test"] = 0.3


def d_temporal_no_time_column(spec):
    spec["design"]["split"]["time_column"] = None


def d_mode_a_no_fallback(spec):
    del spec["design"]["fallback_when_no_lift"]



# ----------------------------------------------------------------------------------------------- review-round variants
# One regression per review finding (RV-nn): each reproduces the cheat and must FAIL the named check.

def p_design_edited_after_lock(root):        # RV-01: loosen the locked leak limit, then rehash the receipt
    _edit_json(root, DESIGN, lambda d: d["ml_design"].update(target_leak_abs_corr_max=0.99))
    _rehash(root)


def p_lock_missing(root):                    # RV-01: no Stage 3 technical lock receipt
    os.remove(os.path.join(root, LOCK))


def p_locked_design_edited(root):            # RV-01: the locked design (ml_mode lives here) changed after the lock
    _edit_json(root, LOCKED, lambda d: d.update(note="edited after lock"))


def p_lock_wrong_actor(root):                # RV-01: a lock-shaped file not written by the Parent
    _edit_json(root, LOCK, lambda d: d.update(actor="gate_runner"))


def p_lock_without_design(root):             # RV-01: lock does not bind the design file
    _edit_json(root, LOCK, lambda d: d.update(subjects=[x for x in d["subjects"] if x["path"] != DESIGN]))


def v_blank_cell_proxy(spec):                # RV-02: a copy of the target with one blank cell
    add_feature(spec, "y_proxy", lambda r, i: "" if i == 0 else r["y"])


def v_monotone_proxy(spec):                  # RV-02: exp(y / 3) is a monotone transform of the target
    add_feature(spec, "y_exp", lambda r, i: f"{math.exp(float(r['y']) / 3):.6f}")


def p_target_blank_in_frame(root):           # RV-02: a blank target cell must not switch the screen off
    def f(rows):
        col = rows[0].index("y")
        rows[1][col] = ""
        return rows
    _edit_csv(root, ML + "/modeling_frame.csv", f)
    _rehash(root)


def p_train_target_not_numeric(root):        # RV-03: baseline cannot be derived from the train rows
    def f(rows):
        col, part = rows[0].index("y"), None
        rows[1][col] = "NA"                  # R001 is a train row
        return rows
    _edit_csv(root, ML + "/modeling_frame.csv", f)
    _rehash(root)


def p_usage_thin(root):                      # RV-04: one model_fit line instead of the whole train partition
    def f(rows):
        seen, out = False, [rows[0]]
        for r in rows[1:]:
            if r[2] == "model_fit":
                if seen:
                    continue
                seen = True
            out.append(r)
        return out
    _edit_csv(root, ML + "/usage_log.csv", f)
    _rehash(root)


def p_step_two_kinds(root):                  # RV-04: the final test step also logged as a fit
    def f(rows):
        return rows + [["E1", "6", "model_fit", r[3]] for r in rows[1:] if r[2] == "model_fit"]
    _edit_csv(root, ML + "/usage_log.csv", f)
    _rehash(root)


def v_test_duplicate_lines(spec):            # RV-04: the same test rows logged a second time under the same step id
    spec["extra_usage"] += [("E1", "final_test_eval", r["row_id"]) for r in spec["rows"] if r["partition"] == "test"]


def v_fit_after_test(spec):                  # RV-04: a fit step that runs after the final test evaluation
    spec["extra_usage"].append(("M2", "model_fit", _first(spec, "train")["row_id"]))


def v_tuning_none(spec):                     # RV-05: design says no tuning, the log still has a tuning step
    spec["design"]["tuning"]["method"] = "none"


def v_tuning_train_only(spec):               # RV-05: cv_on_train, but tuning read validation rows
    spec["design"]["tuning"]["method"] = "cv_on_train"


def v_group_case(spec):                      # RV-06: g1 vs G1
    _last(spec, "test")["group_id"] = "g1"


def p_frame_time_differs(root):              # RV-07: manifest time_value no longer matches the data column
    def f(rows):
        col = rows[0].index("time_value")
        rows[1][col] = "2023-01-01"
        return rows
    _edit_csv(root, ML + "/modeling_frame.csv", f)
    _rehash(root)


def p_frame_group_differs(root):             # RV-07: manifest group_id no longer matches the data column
    def f(rows):
        col = rows[0].index("group_id")
        rows[1][col] = "G9"
        return rows
    _edit_csv(root, ML + "/modeling_frame.csv", f)
    _rehash(root)


def p_frame_without_time_column(root):       # RV-07: the frame does not carry the design's time column at all
    def f(rows):
        col = rows[0].index("time_value")
        return [r[:col] + r[col + 1:] for r in rows]
    _edit_csv(root, ML + "/modeling_frame.csv", f)
    _rehash(root)


def p_guard_other_file(root):                # RV-08: guard aimed at a stable file that is not the decision output
    sha = ref_of(root, LOCKED)["sha256"]
    _edit_json(root, RECEIPT, lambda r: r.update(decision_output_guard={
        "path": LOCKED, "sha256_before_model": sha, "sha256_after_model": sha}))
    _write(root, DECISION_OUTPUT, "unit_id,rule_action\nU1,keep\nU2,expand\nU3,keep\n")


def p_guard_before_not_g4b(root):            # RV-08: decision output rewritten, both hashes set to the new content
    _write(root, DECISION_OUTPUT, "unit_id,rule_action\nU1,keep\nU2,expand\nU3,keep\n")
    sha = ref_of(root, DECISION_OUTPUT)["sha256"]
    _edit_json(root, RECEIPT, lambda r: r["decision_output_guard"].update(sha256_before_model=sha, sha256_after_model=sha))


def p_receipt_mode_mismatch(root):           # coverage: receipt ml_mode differs from the locked ml_mode
    _edit_json(root, RECEIPT, lambda r: r.update(ml_mode="B"))


def v_no_lift_train_mean_predictions(spec):  # RV-10: the model is the baseline; a claim of lift must not pass
    spec["pred_mode"] = "train_mean"
    spec["disclosure"] = "no lift"


def v_val_test_duplicate(spec):              # RV-13: a validation row copied into the test partition
    src, dst = _first(spec, "validation"), _last(spec, "test")
    for k in spec["features"] + [spec["target"]]:
        dst[k] = src[k]


def v_rerun_predictions_shifted(spec):       # RV-12: rerun predictions disagree with the main run
    spec["rerun_pred_shift"] = 0.5


def d_tolerance_too_loose(spec):             # RV-15
    spec["design"]["split"]["proportion_tolerance"] = 0.5


def d_leak_limit_disabled(spec):             # RV-15
    spec["design"]["target_leak_abs_corr_max"] = 1.0


def d_metric_target_mismatch(spec):          # RV-15
    spec["design"]["metrics"]["primary"] = "accuracy"


def d_baseline_metric_mismatch(spec):        # RV-15: train_mean baseline with an accuracy primary on a binary target
    spec["design"]["target"]["kind"] = "binary"
    spec["design"]["metrics"]["primary"] = "accuracy"


def d_case_collision(spec):                  # RV-06: the same column allowed and forbidden, spelled in a different case
    spec["design"]["features"]["forbidden"].append({"column": "X1", "reason": "test"})


def d_decision_blank(spec):                  # Mode A coverage: the model decision is not stated
    spec["design"]["model_decision"]["justification"] = " "


def d_target_kind(spec):
    spec["design"]["target"]["kind"] = "ordinal"


# (test name, mode, spec mutator, project mutator, check that must FAIL, other checks allowed to FAIL)
EXECUTION_CASES = [
    ("test_rows_in_model_fit", "A", v_test_in_model_fit, None, M.R_USAGE, ()),
    ("test_rows_in_tuning", "A", v_test_in_tuning, None, M.R_USAGE, ()),
    ("test_evaluated_twice", "A", v_test_twice, None, M.R_TEST_ONCE, ()),
    ("preprocessing_fit_on_test_rows", "A", v_preprocess_on_test, None, M.R_USAGE, ()),
    ("split_proportions_off", "A", v_proportions_off, None, M.R_SPLIT, ()),
    ("time_order_violated", "A", v_time_order, None, M.R_TIME, ()),
    ("group_in_two_partitions", "A", v_group_shared, None, M.R_GROUP, ()),
    ("forbidden_feature_used", "A", v_forbidden_feature, None, M.R_FEATURES, ()),
    ("feature_not_in_allowed_list", "A", v_feature_not_allowed, None, M.R_FEATURES, ()),
    ("feature_identical_to_target", "A", v_target_copy, None, M.R_LEAK, ()),
    ("high_correlation_leak_feature", "A", v_high_corr, None, M.R_LEAK, ()),
    ("identical_row_in_train_and_test", "A", v_identical_row, None, M.R_LEAK, ()),
    ("baseline_kind_mismatch", "A", v_baseline_kind, None, M.R_METRICS, (M.R_REPRO,)),   # v01e: the rerun metrics copy the wrong kind
    ("claims_beats_baseline_not_true", "A", v_false_claim, None, M.R_METRICS, ()),
    ("missing_disclosure_without_lift", "A", v_no_disclosure, None, M.R_METRICS, (M.R_CLAIM,)),
    ("metrics_n_not_test_size", "A", v_metrics_n, None, M.R_METRICS, ()),
    ("model_metric_inflated_vs_predictions", "A", v_inflated_model_metric, None, M.R_RECOMPUTE, (M.R_REPRO, M.R_UNCERTAINTY,)),   # the rerun file copies the lie
    ("model_metric_inflated_mode_b", "B", v_inflated_model_metric, None, M.R_RECOMPUTE, (M.R_REPRO, M.R_UNCERTAINTY,)),
    ("baseline_metric_not_from_train_rows", "A", v_inflated_baseline_metric, None, M.R_RECOMPUTE, (M.R_REPRO, M.R_UNCERTAINTY,)),   # v01e: rerun baseline checked
    ("rv01_design_edited_after_lock", "A", None, p_design_edited_after_lock, M.R_RECEIPT, (M.R_SHARED,)),
    ("rv01_lock_missing", "A", None, p_lock_missing, M.R_RECEIPT, (M.R_PROVENANCE,)),
    ("rv01_locked_design_edited_after_lock", "A", None, p_locked_design_edited, M.R_RECEIPT, ()),
    ("rv01_lock_not_written_by_gate_runner", "A", None, p_lock_wrong_actor, M.R_RECEIPT, (M.R_PROVENANCE,)),
    ("rv01_lock_does_not_bind_the_design", "A", None, p_lock_without_design, M.R_RECEIPT, (M.R_PROVENANCE,)),
    ("rv02_blank_cell_proxy", "A", v_blank_cell_proxy, None, M.R_LEAK, ()),
    ("rv02_monotone_transform_proxy", "A", v_monotone_proxy, None, M.R_LEAK, ()),
    ("rv02_target_blank_cell", "A", None, p_target_blank_in_frame, M.R_LEAK, (M.R_RECOMPUTE, M.R_METRICS, M.R_SHARED, M.R_REPRO, M.R_PROVENANCE, M.R_UNCERTAINTY,)),   # v01f: rerun baseline needs the train rows   # v01e: only ra edited
    ("rv03_train_target_not_numeric", "A", None, p_train_target_not_numeric, M.R_RECOMPUTE, (M.R_LEAK, M.R_METRICS, M.R_SHARED, M.R_REPRO, M.R_PROVENANCE, M.R_UNCERTAINTY,)),
    ("rv04_usage_log_thin", "A", None, p_usage_thin, M.R_USAGE, (M.R_PROVENANCE,)),
    ("rv04_step_with_two_kinds", "A", None, p_step_two_kinds, M.R_USAGE, (M.R_PROVENANCE,)),
    ("rv04_test_lines_duplicated", "A", v_test_duplicate_lines, None, M.R_TEST_ONCE, (M.R_USAGE,)),
    ("rv04_fit_after_final_test", "A", v_fit_after_test, None, M.R_USAGE, ()),
    ("rv05_tuning_logged_but_design_says_none", "A", v_tuning_none, None, M.R_USAGE, ()),
    ("rv05_tuning_read_validation_under_cv_on_train", "A", v_tuning_train_only, None, M.R_USAGE, ()),
    ("rv06_group_ids_differ_by_case", "A", v_group_case, None, M.R_GROUP, ()),
    ("rv07_frame_time_differs_from_manifest", "A", None, p_frame_time_differs, M.R_TIME, (M.R_PROVENANCE,)),
    ("rv07_frame_group_differs_from_manifest", "A", None, p_frame_group_differs, M.R_GROUP, (M.R_PROVENANCE,)),
    ("rv07_frame_lacks_time_column", "A", None, p_frame_without_time_column, M.R_TIME, (M.R_PROVENANCE,)),
    ("rv08_guard_aimed_at_other_file", "B", None, p_guard_other_file, M.R_GUARD, ()),
    ("rv08_guard_before_hash_not_from_g4b", "B", None, p_guard_before_not_g4b, M.R_GUARD, ()),
    ("receipt_ml_mode_mismatch", "A", None, p_receipt_mode_mismatch, M.R_RECEIPT, ()),
    ("rv10_no_lift_claimed", "A", v_no_lift_train_mean_predictions, None, M.R_METRICS, ()),
    ("rv13_validation_row_copied_into_test", "A", v_val_test_duplicate, None, M.R_LEAK, ()),
    ("rv12_rerun_predictions_disagree", "A", v_rerun_predictions_shifted, None, M.R_REPRO, ()),
    ("seed_mismatch", "A", v_seed, None, M.R_REPRO, (M.R_SHARED,)),   # v01e: shared check requires the design seed
    ("rerun_differs", "A", v_rerun, None, M.R_REPRO, ()),
    ("prediction_missing_test_row_mode_a", "A", v_prediction_missing, None, M.R_PRED, (M.R_RECOMPUTE, M.R_METRICS, M.R_REPRO, M.R_UNCERTAINTY,)),   # v01e: lift is recomputed
    ("mode_b_decision_output_changed", "B", None, p_decision_changed, M.R_GUARD, ()),
    ("stale_hash_on_referenced_file", "A", None, p_stale_hash, M.R_RECEIPT, ()),
    ("path_escape_in_reference", "A", None, p_path_escape, M.R_RECEIPT, (M.R_PRED, M.R_RECOMPUTE, M.R_REPRO, M.R_METRICS, M.R_PROVENANCE, M.R_UNCERTAINTY,)),
]

DESIGN_CASES = [
    ("design_missing_leakage_kind", d_missing_leakage_kind, M.D_LEAKAGE),
    ("design_proportions_not_summing_to_one", d_proportions_sum, M.D_SPLIT),
    ("design_temporal_without_time_column", d_temporal_no_time_column, M.D_SPLIT),
    ("design_mode_a_missing_fallback", d_mode_a_no_fallback, M.D_MODE_A),
    ("design_unsupported_primary_metric", d_unsupported_metric, M.D_METRICS),
    ("rv15_split_tolerance_too_loose", d_tolerance_too_loose, M.D_SPLIT),
    ("rv15_leak_limit_disabled", d_leak_limit_disabled, M.D_LEAKAGE),
    ("rv15_metric_needs_binary_target", d_metric_target_mismatch, M.D_METRICS),
    ("rv15_baseline_cannot_be_scored_by_metric", d_baseline_metric_mismatch, M.D_METRICS),
    ("rv06_feature_names_compared_ignoring_case", d_case_collision, M.D_FEATURES),
    ("model_decision_not_stated", d_decision_blank, M.D_DECISION),
    ("target_kind_invalid", d_target_kind, M.D_TARGET),
]


# ----------------------------------------------------------------------------------------------- helpers

def run_design(root):
    locked, design = _rj(root, LOCKED), _rj(root, DESIGN)
    return M.design_checks(Gate("G3ML", root), locked["ml_mode"], design).result()


def run_execution(root):
    locked, design = _rj(root, LOCKED), _rj(root, DESIGN)
    return M.execution_checks(Gate("G4ML", root), locked["ml_mode"], design).result()


def _base(check):
    """Check name without the per-builder suffix (" [ra]" / " [rb]")."""
    return re.sub(r" \[(ra|rb)\]$", "", check)


def res(rec, name):
    """FAIL when the check FAILs for any builder; PASS when it PASSes for every builder it ran for."""
    hit = [c for c in rec["checks"] if c["check"] == name or _base(c["check"]) == name]
    assert hit, f"check {name!r} not in {[c['check'] for c in rec['checks']]}"
    return FAIL if any(c["result"] != PASS for c in hit) else PASS


def failing(rec):
    return {_base(c["check"]) for c in rec["checks"] if c["result"] != PASS}


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = M.main(list(argv))
    return code, out.getvalue()


class _TempProject(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ml_branch_")
        self.root = os.path.join(self.tmp, "proj")
        os.makedirs(self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def assertOnlyFails(self, rec, name, also=()):
        self.assertEqual(res(rec, name), FAIL, f"{name} should FAIL: {rec['checks']}")
        self.assertEqual(rec["result"], FAIL)
        extra = failing(rec) - {name} - set(also)
        self.assertFalse(extra, f"unexpected failing checks {extra}: "
                                f"{[c for c in rec['checks'] if c['check'] in extra]}")


# ----------------------------------------------------------------------------------------------- tests

class PassingProjects(_TempProject):
    def test_passing_project_mode_a_passes_every_check(self):
        build_passing_project(self.root)
        d, e = run_design(self.root), run_execution(self.root)
        self.assertEqual([c["check"] for c in d["checks"]], M.DESIGN_CHECKS)
        self.assertEqual([c["check"] for c in e["checks"]], M.execution_check_names("A", list(M.BUILDERS)))
        self.assertEqual(failing(d) | failing(e), set(), d["checks"] + e["checks"])
        self.assertEqual((d["result"], e["result"]), (PASS, PASS))

    def test_mode_b_project_passes_every_check(self):
        build_mode_b_project(self.root)
        d, e = run_design(self.root), run_execution(self.root)
        self.assertEqual(failing(d) | failing(e), set(), d["checks"] + e["checks"])
        self.assertIn("not applicable", [c for c in d["checks"] if _base(c["check"]) == M.D_MODE_A][0]["detail"])
        self.assertIn("unchanged", [c for c in e["checks"] if _base(c["check"]) == M.R_GUARD][0]["detail"])

    def test_inputs_recorded_with_hashes(self):
        build_passing_project(self.root)
        e = run_execution(self.root)
        paths = {i["path"] for i in e["inputs"]}
        self.assertTrue({RECEIPT, ML + "/usage_log.csv", ML + "/split_manifest.csv"} <= paths, paths)
        self.assertTrue(all(i["sha256"] for i in e["inputs"]))

    def test_mode_none_without_artifacts_passes(self):
        _wj(self.root, LOCKED, {"ml_mode": "None"})
        _wj(self.root, DESIGN, {"design_id": "D-SYN-0"})
        for rec in (run_design(self.root), run_execution(self.root)):
            self.assertEqual([c["check"] for c in rec["checks"]], [M.NONE_CHECK])
            self.assertEqual(rec["result"], PASS)


class LeakyProject(_TempProject):
    def test_leaky_project_fails_usage_and_leakage(self):
        build_leaky_project(self.root)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_USAGE), FAIL)
        self.assertEqual(res(e, M.R_LEAK), FAIL)
        self.assertEqual(failing(e), {M.R_USAGE, M.R_LEAK}, e["checks"])
        self.assertEqual(run_design(self.root)["result"], PASS)


def _make_exec_test(mode, spec_fn, proj_fn, name, also):
    def test(self):
        spec = make_spec(mode)
        if spec_fn:
            spec_fn(spec)
        write_project(self.root, spec)
        if proj_fn:
            proj_fn(self.root)
        self.assertEqual(run_design(self.root)["result"], PASS, "the design itself is not the defect")
        self.assertOnlyFails(run_execution(self.root), name, also)
    return test


def _make_design_test(spec_fn, name):
    def test(self):
        spec = make_spec("A")
        spec_fn(spec)
        write_project(self.root, spec)
        self.assertOnlyFails(run_design(self.root), name)
    return test


class BrokenExecution(_TempProject):
    pass


class BrokenDesign(_TempProject):
    pass


for _n, _mode, _sf, _pf, _check, _also in EXECUTION_CASES:
    setattr(BrokenExecution, "test_" + _n, _make_exec_test(_mode, _sf, _pf, _check, _also))
for _n, _sf, _check in DESIGN_CASES:
    setattr(BrokenDesign, "test_" + _n, _make_design_test(_sf, _check))


class ModeNoneWithArtifacts(_TempProject):
    def test_ml_mode_none_with_artifacts_present_fails(self):
        build_passing_project(self.root)
        _edit_json(self.root, LOCKED, lambda d: d.update(ml_mode="None"))
        for rec in (run_design(self.root), run_execution(self.root)):
            self.assertOnlyFails(rec, M.NONE_CHECK)
            self.assertIn("exists", rec["checks"][0]["detail"])

    def test_ml_mode_none_with_only_ml_design_fails(self):
        _wj(self.root, LOCKED, {"ml_mode": None})
        _wj(self.root, DESIGN, {"ml_design": make_design("A")})
        self.assertOnlyFails(run_design(self.root), M.NONE_CHECK)


class FailClosed(_TempProject):
    """Bad or missing input FAILs with a detail; nothing raises; nothing PASSes on missing input."""

    def test_invalid_ml_mode_fails(self):
        build_passing_project(self.root)
        design = _rj(self.root, DESIGN)
        for bad in ("C", "a", 1, ""):
            self.assertEqual(M.design_checks(Gate("G3ML", self.root), bad, design).result()["result"], FAIL)
            self.assertEqual(M.execution_checks(Gate("G4ML", self.root), bad, design).result()["result"], FAIL)

    def test_mode_a_without_any_artifacts_fails_every_run_check(self):
        _wj(self.root, LOCKED, {"ml_mode": "A"})
        _wj(self.root, DESIGN, {"ml_design": make_design("A")})
        e = run_execution(self.root)
        must_fail = set(M.EXECUTION_CHECKS) - {M.R_GUARD}          # guard is not applicable in Mode A
        self.assertTrue(must_fail <= failing(e), e["checks"])

    def test_missing_ml_design_fails_design_and_run(self):
        build_passing_project(self.root)
        _edit_json(self.root, DESIGN, lambda d: d.pop("ml_design"))
        self.assertEqual(res(run_design(self.root), M.D_DECLARED), FAIL)
        self.assertEqual(run_execution(self.root)["result"], FAIL)
        self.assertEqual(M.design_checks(Gate("G3ML", self.root), "A", None).result()["result"], FAIL)

    def test_malformed_receipt_fails_without_raising(self):
        build_passing_project(self.root)
        _write(self.root, RECEIPT, '{"ml_mode": "A", "ml_mode": "A"}')     # duplicate key
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECEIPT), FAIL)
        self.assertIn("duplicate", [c for c in e["checks"] if _base(c["check"]) == M.R_RECEIPT][0]["detail"])

    def test_garbage_csv_fails_without_raising(self):
        build_passing_project(self.root)
        _write(self.root, ML + "/split_manifest.csv", b"\xff\xfe\x00garbage")
        _write(self.root, ML + "/usage_log.csv", "step_id,step_kind\nM1\n")
        e = run_execution(self.root)
        for name in (M.R_RECEIPT, M.R_SPLIT, M.R_TIME, M.R_GROUP, M.R_USAGE, M.R_TEST_ONCE):
            self.assertEqual(res(e, name), FAIL, name)

    def test_wrong_types_in_design_fail_without_raising(self):
        build_passing_project(self.root)
        design = {"ml_design": {"split": "temporal", "features": [], "leakage_rules": {"x": 1}, "metrics": 3,
                                "reproducibility": {"seed": True, "rerun_tolerance": "0"},
                                "target_leak_abs_corr_max": float("nan")}}
        d = M.design_checks(Gate("G3ML", self.root), "A", design).result()
        self.assertEqual(failing(d), set(M.DESIGN_CHECKS) - {M.D_DECLARED, M.D_MODE_B})   # Mode B lock fields: n/a under A
        e = M.execution_checks(Gate("G4ML", self.root), "A", design).result()
        self.assertEqual(e["result"], FAIL)

    def test_absolute_path_reference_fails(self):
        build_passing_project(self.root)
        abs_path = os.path.join(self.root, ML, "usage_log.csv")
        _edit_json(self.root, RECEIPT, lambda r: r["usage_log"].update(path=abs_path))
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECEIPT), FAIL)
        self.assertEqual(res(e, M.R_USAGE), FAIL)


class MalformedInputNeverRaises(_TempProject):
    """RV-09: inputs that used to raise now FAIL the check that reads them."""

    def test_design_target_column_not_in_frame(self):
        spec = make_spec("A")
        spec["design"]["target"]["column"] = "Y"
        write_project(self.root, spec)
        e = run_execution(self.root)
        for name in (M.R_FEATURES, M.R_LEAK, M.R_RECOMPUTE):
            self.assertEqual(res(e, name), FAIL, name)

    def test_forbidden_column_is_a_list(self):
        spec = make_spec("A")
        spec["design"]["features"]["forbidden"] = [{"column": ["a"], "reason": "x"}]
        write_project(self.root, spec)
        self.assertEqual(res(run_design(self.root), M.D_FEATURES), FAIL)
        self.assertEqual(res(run_execution(self.root), M.R_FEATURES), PASS)        # the bad entry is ignored, never raised on

    def test_huge_feature_value(self):
        spec = make_spec("A")
        add_feature(spec, "x_big", lambda r, i: "1e200" if i % 2 else "-1e200")
        write_project(self.root, spec)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_LEAK), FAIL)
        self.assertIn("not computable", [c for c in e["checks"] if _base(c["check"]) == M.R_LEAK][0]["detail"])

    def test_null_byte_in_a_receipt_path(self):
        build_passing_project(self.root)
        _edit_json(self.root, RECEIPT, lambda r: r["usage_log"].update(path="artifacts/stage4/ml/pre\u0000d.csv"))
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECEIPT), FAIL)
        self.assertEqual(res(e, M.R_USAGE), FAIL)

    def test_a_check_that_raises_becomes_a_fail_and_the_rest_still_run(self):
        build_passing_project(self.root)
        original = M.r_split

        def boom(g, c):
            raise RuntimeError("synthetic crash")
        M.r_split = boom
        try:
            e = run_execution(self.root)
        finally:
            M.r_split = original
        self.assertEqual(res(e, M.R_SPLIT), FAIL)
        self.assertIn("synthetic crash", [c for c in e["checks"] if _base(c["check"]) == M.R_SPLIT][0]["detail"])
        self.assertEqual([c["check"] for c in e["checks"]], M.execution_check_names("A", list(M.BUILDERS)))
        self.assertEqual(failing(e), {M.R_SPLIT})


class Cli(_TempProject):
    def test_cli_passing_exit_zero_and_json_record(self):
        build_passing_project(self.root)
        for stage, gate in (("design", "G3ML"), ("execution", "G4ML")):
            code, out = cli(stage, self.root)
            rec = json.loads(out)
            self.assertEqual((code, rec["gate"], rec["result"]), (0, gate, PASS), rec["checks"])

    def test_cli_leaky_exit_one(self):
        build_leaky_project(self.root)
        code, out = cli("execution", self.root)
        self.assertEqual((code, json.loads(out)["result"]), (1, FAIL))

    def test_cli_empty_folder_fails_closed(self):
        for stage in ("design", "execution"):
            code, out = cli(stage, self.root)
            self.assertEqual((code, json.loads(out)["result"]), (1, FAIL))

    def test_cli_locked_design_without_ml_mode_fails(self):
        build_passing_project(self.root)
        _edit_json(self.root, LOCKED, lambda d: d.pop("ml_mode"))
        code, out = cli("design", self.root)
        self.assertEqual(code, 1)
        self.assertIn(M.D_MODE, failing(json.loads(out)))

    def test_cli_bad_arguments(self):
        self.assertEqual(cli("train", self.root)[0], 2)
        self.assertEqual(cli("design")[0], 2)


class MetricRecomputation(unittest.TestCase):
    def test_auc_rank_equivalence_and_scale(self):
        rng = random.Random(41)
        for size in range(2, 60):
            labels = [0, 1] + rng.choices([0, 1], k=size)
            scores = rng.choices(range(8), k=len(labels))
            pos, neg = [[s for y, s in zip(labels, scores) if y == cls] for cls in (1, 0)]
            wins = sum((a > b) + .5 * (a == b) for a in pos for b in neg)
            self.assertEqual(M._auc(labels, scores), wins / (len(pos) * len(neg)))
        self.assertEqual(M._auc([0, 1] * 50000, [1, 1] * 50000), .5)

    """The gate's own metric functions against hand-worked values (no project needed)."""

    def test_rmse_and_mae(self):
        self.assertAlmostEqual(M._rmse([1, 2, 3], [1, 2, 5]), (4 / 3) ** 0.5)
        self.assertAlmostEqual(M._mae([1, 2, 3], [1, 2, 5]), 2 / 3)

    def test_accuracy_compares_cells_as_written(self):
        self.assertAlmostEqual(M._accuracy(["a", "b", "b", "a"], ["a", "b", "a", "a"]), 0.75)
        self.assertAlmostEqual(M._accuracy(["1", "0"], ["1.0", "0"]), 1.0)

    def test_auc_perfect_reversed_tied_and_undefined(self):
        self.assertEqual(M._auc([0.0, 0.0, 1.0, 1.0], [0.1, 0.2, 0.8, 0.9]), 1.0)
        self.assertEqual(M._auc([0.0, 0.0, 1.0, 1.0], [0.9, 0.8, 0.2, 0.1]), 0.0)
        self.assertEqual(M._auc([0.0, 1.0], [0.5, 0.5]), 0.5)
        self.assertIsNone(M._auc([1.0, 1.0], [0.1, 0.9]))
        self.assertIsNone(M._auc([0.0, 2.0], [0.1, 0.9]))

    def test_baseline_candidates(self):
        self.assertEqual(M._baseline_candidates("majority_class", ["a", "a", "b"]), ["a"])
        self.assertEqual(M._baseline_candidates("majority_class", ["a", "b"]), ["a", "b"])      # a tie accepts either class
        self.assertEqual(M._baseline_candidates("majority_class", ["1", "1.0", "0"]), ["1"])    # "1" and "1.0" are one class
        self.assertEqual(M._baseline_candidates("locked_rule", ["a", "a"]), [])                  # not recomputed by the gate
        self.assertEqual([float(v) for v in M._baseline_candidates("train_mean", ["1", "2", "3"])], [2.0])
        self.assertIsNone(M._baseline_candidates("train_mean", ["1", "NA", "3"]))                # cannot be derived: FAIL
        self.assertIsNone(M._baseline_candidates("train_mean", []))
        self.assertIsNone(M._baseline_candidates("majority_class", []))

    def test_beats_needs_more_than_the_tolerance(self):
        self.assertFalse(M._beats(4.0 - 5e-7, 4.0, False, 0.0, 1e-6))
        self.assertTrue(M._beats(3.9, 4.0, False, 0.0, 1e-6))
        self.assertFalse(M._beats(3.9, 4.0, False, 0.2, 1e-6))          # below min_improvement
        self.assertTrue(M._beats(0.8, 0.7, True, 0.1, 1e-6))

    def test_spearman_catches_monotone_transforms_pearson_misses(self):
        ys = [float(i) for i in range(1, 41)]
        xs = [math.exp(y / 3) for y in ys]
        self.assertLess(abs(M.pearson(xs, ys)), 0.9)
        self.assertAlmostEqual(M.spearman(xs, ys), 1.0)
        self.assertEqual(M._ranks([3.0, 1.0, 3.0, 2.0]), [3.5, 1.0, 3.5, 2.0])

    def test_pearson_overflow_is_an_error_not_a_wrong_number(self):
        with self.assertRaises(OverflowError):
            M.pearson([1e200, -1e200, 0.0], [1.0, 2.0, 3.0])



# ----------------------------------------------------------------------------------------------- Q1-Q5 decisions (v01d)

def _rehash_builder(root, builder_dir):
    rel = builder_dir + "/ml_receipt.json"
    r = _rj(root, rel)

    def fix(o):
        if isinstance(o, dict):
            if isinstance(o.get("path"), str) and isinstance(o.get("sha256"), str) and os.path.isfile(os.path.join(root, o["path"])):
                o["sha256"] = ref_of(root, o["path"])["sha256"]
            for v in o.values():
                fix(v)
    fix(r)
    _wj(root, rel, r)


def _log_loss(y, p):
    q = [min(max(v, 1e-15), 1 - 1e-15) for v in p]
    return -sum(a * math.log(b) + (1 - a) * math.log(1 - b) for a, b in zip(y, q)) / len(y)


def _brier(y, p):
    return sum((b - a) ** 2 for a, b in zip(y, p)) / len(y)


def build_binary_project(root, tweak=None, design_tweak=None):
    """Mode A binary project: log_loss primary, brier secondary, train_prevalence baseline, .pred = P(class 1)."""
    spec = make_spec("A")
    ys = sorted(float(r["y"]) for r in spec["rows"])
    cut = ys[len(ys) // 2]
    for r in spec["rows"]:
        r["signal"] = 1.5 * float(r["x1"]) - 0.8 * float(r["x2"]) + 0.5 * float(r["x3"])
        r["y"] = "1" if float(r["y"]) >= cut else "0"
    d = spec["design"]
    d["target"]["kind"] = "binary"
    d["metrics"] = {"primary": "log_loss", "higher_is_better": False, "secondary": ["brier"],
                    "min_improvement_over_baseline": 0.0}
    d["baseline"] = {"kind": "train_prevalence", "description": "share of class 1 over the train rows"}
    if design_tweak:
        design_tweak(d)
    write_project(root, spec)
    train = [float(r["y"]) for r in spec["rows"] if r["partition"] == "train"]
    prev = sum(train) / len(train)
    test = [r for r in spec["rows"] if r["partition"] == "test"]
    preds = {r["row_id"]: f"{1 / (1 + math.exp(-(r['signal'] - cut / 1.0) / 2)):.6f}" for r in test}
    base = {r["row_id"]: f"{prev:.10f}" for r in test}
    if tweak:
        tweak(preds, base)
    y = [float(r["y"]) for r in test]
    p, b = [float(preds[r["row_id"]]) for r in test], [float(base[r["row_id"]]) for r in test]
    ok = all(0 <= v <= 1 for v in p)
    m = {"partition": "test", "n": len(test), "primary": "log_loss",
         "model": {"log_loss": _log_loss(y, p) if ok else 0.1, "brier": _brier(y, p)},
         "baseline": {"kind": "train_prevalence", "log_loss": _log_loss(y, b), "brier": _brier(y, b)}}
    rows = [[r["row_id"], preds[r["row_id"]], base[r["row_id"]]] for r in test]
    for f in ("predictions.csv", "predictions_rerun.csv"):
        _wcsv(root, ML + "/" + f, ["row_id", ".pred", ".pred_baseline"], rows)
    for f in ("metrics.json", "metrics_rerun.json"):
        _wj(root, ML + "/" + f, m)
    _edit_json(root, RECEIPT, lambda r: r.update(claims_beats_baseline=m["model"]["log_loss"] < m["baseline"]["log_loss"]))
    _rehash_builder(root, ML)
    receipt = _rj(root, RECEIPT)
    synthetic_evidence(root, ML, receipt)
    _wj(root, RECEIPT, receipt)
    mirror_builder(root)
    return m


class DecisionsQ1ToQ5(_TempProject):
    # Q1: each Mode A builder is checked on its own folder, and the two must share the locked split and features
    def test_q1_mode_a_check_names_carry_the_builder(self):
        build_passing_project(self.root)
        e = run_execution(self.root)
        self.assertEqual(e["result"], PASS, failing(e))
        self.assertEqual(len(e["checks"]), 2 * len(M.EXECUTION_CHECKS) + 1)
        self.assertIn(M.R_RECEIPT + " [rb]", [c["check"] for c in e["checks"]])

    def test_q1_mode_b_checks_only_the_locked_builder(self):
        build_mode_b_project(self.root)
        e = run_execution(self.root)
        self.assertEqual([c["check"] for c in e["checks"]], M.execution_check_names("B", ["ra"]))
        self.assertEqual(e["result"], PASS, failing(e))

    def test_q1_second_builder_missing_fails(self):
        build_passing_project(self.root)
        shutil.rmtree(os.path.join(self.root, ML_RB))
        e = run_execution(self.root)
        self.assertEqual(e["result"], FAIL)
        bad = {c["check"] for c in e["checks"] if c["result"] != PASS}
        self.assertIn(M.R_RECEIPT + " [rb]", bad)
        self.assertIn(M.R_SHARED, bad)
        self.assertFalse(any(x.endswith("[ra]") for x in bad), bad)

    def test_q1_builder_reusing_the_other_builders_file_fails(self):
        build_passing_project(self.root)
        _edit_json(self.root, ML_RB + "/ml_receipt.json", lambda r: r.update(predictions=ref_of(self.root, ML + "/predictions.csv")))
        e = run_execution(self.root)
        hit = [c for c in e["checks"] if c["check"] == M.R_RECEIPT + " [rb]"][0]
        self.assertEqual(hit["result"], FAIL)
        self.assertIn("outside this builder's folder", hit["detail"])

    def test_q1_builders_with_different_splits_fail_the_shared_check(self):
        build_passing_project(self.root)
        rel = ML_RB + "/split_manifest.csv"
        with open(os.path.join(self.root, rel), encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        rid = lines[1].split(",")[0]
        lines[1] = lines[1].replace(",train,", ",validation,")
        _write(self.root, rel, "\n".join(lines) + "\n")
        _rehash_builder(self.root, ML_RB)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_SHARED), FAIL, rid)

    def test_q1_receipt_builder_label_must_match_folder(self):
        build_passing_project(self.root)
        _edit_json(self.root, ML_RB + "/ml_receipt.json", lambda r: r.update(builder="ra"))
        self.assertOnlyFails(run_execution(self.root), M.R_RECEIPT)

    def test_q1_mode_b_design_needs_builder_and_reconciliation_output(self):
        spec = make_spec("B")
        del spec["design"]["builder"]
        spec["design"]["decision_output"]["reconciliation_output"] = "not_declared"
        write_project(self.root, spec)
        d = run_design(self.root)
        self.assertEqual(failing(d), {M.D_MODE_B})
        detail = [c for c in d["checks"] if c["check"] == M.D_MODE_B][0]["detail"]
        self.assertIn("builder", detail)
        self.assertIn("reconciliation_output", detail)

    # Q2: the usage log comes from the shared helper, declared by hash
    def test_q2_usage_helper_hash_wrong_fails(self):
        build_passing_project(self.root)
        _edit_json(self.root, RECEIPT, lambda r: r["usage_helper"].update(sha256="0" * 64))
        self.assertOnlyFails(run_execution(self.root), M.R_USAGE)

    def test_q2_usage_helper_missing_fails(self):
        build_passing_project(self.root)
        _edit_json(self.root, RECEIPT, lambda r: r.pop("usage_helper"))
        self.assertOnlyFails(run_execution(self.root), M.R_USAGE)

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript not on PATH")
    def test_q2_r_helper_writes_a_log_the_gate_accepts_and_refuses_misuse(self):
        import subprocess
        build_passing_project(self.root)
        script = os.path.join(self.tmp, "use_helper.R")
        _write(self.tmp, "use_helper.R", f'''
suppressPackageStartupMessages(source("{M.HELPER_PATH}"))
invisible(file.remove("{self.root}/{ML}/usage_log.csv"))
manifest <- readr::read_csv(
  "{self.root}/{ML}/split_manifest.csv",
  col_types = readr::cols(row_id = "c", partition = "c", time_value = "c", group_id = "c")
) %>% janitor::clean_names()
frame <- readr::read_csv(
  "{self.root}/{ML}/modeling_frame.csv",
  col_types = readr::cols(row_id = "c", y = "c", x1 = "c", x2 = "c", x3 = "c", time_value = "c", group_id = "c")
) %>% janitor::clean_names()
st <- ml_usage_new(manifest, "validation_set")
steps <- c(P1 = "preprocess_fit", F1 = "feature_select", M1 = "model_fit", T1 = "tuning",
           V1 = "validation_eval", E1 = "final_test_eval")
purrr::iwalk(steps, function(kind, id) ml_rows(st, frame, id, kind))
ml_usage_write(st, "{self.root}/{ML}/usage_log.csv")
refused <- function(expr) tryCatch({{ expr; "ran" }}, error = function(e) "refused")
cat(refused(ml_rows(st, frame, "E2", "final_test_eval")), "\\n")
cat(refused(ml_rows(st, frame, "M2", "model_fit")), "\\n")
st2 <- ml_usage_new(manifest, "none")
cat(refused(ml_rows(st2, frame, "T1", "tuning")), "\\n")
st3 <- ml_usage_new(manifest, "cv_on_train")
cat(nrow(ml_rows(st3, frame, "T1", "tuning")), "\\n")
''')
        out = subprocess.run(["Rscript", script], capture_output=True, text=True, timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.split()[:3], ["refused", "refused", "refused"])
        self.assertEqual(int(out.stdout.split()[3]), sum(1 for r in make_rows() if r["partition"] == "train"))
        _rehash_builder(self.root, ML)
        mirror_builder(self.root)
        e = run_execution(self.root)
        self.assertEqual(e["result"], PASS, [c for c in e["checks"] if c["result"] != PASS])

    # Q3: log_loss and brier on a binary target, train_prevalence baseline
    def test_q3_binary_log_loss_project_passes(self):
        m = build_binary_project(self.root)
        self.assertEqual(run_design(self.root)["result"], PASS)
        e = run_execution(self.root)
        self.assertEqual(e["result"], PASS, [c for c in e["checks"] if c["result"] != PASS])
        self.assertLess(m["model"]["log_loss"], m["baseline"]["log_loss"])

    def test_q3_inflated_log_loss_fails_recompute(self):
        build_binary_project(self.root)
        _edit_json(self.root, ML + "/metrics.json", lambda m: m["model"].update(log_loss=0.01))
        _rehash_builder(self.root, ML)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECOMPUTE), FAIL)

    def test_q3_probability_outside_unit_interval_fails(self):
        build_binary_project(self.root, tweak=lambda p, b: p.update({next(iter(p)): "1.5"}))
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECOMPUTE), FAIL)
        self.assertIn("probabilities", [c for c in e["checks"] if c["check"] == M.R_RECOMPUTE + " [ra]"][0]["detail"])

    def test_q3_direction_must_match_the_metric(self):
        build_binary_project(self.root, design_tweak=lambda d: d["metrics"].update(higher_is_better=True))
        self.assertEqual(failing(run_design(self.root)), {M.D_METRICS})

    def test_q3_metric_values(self):
        self.assertAlmostEqual(M._metric("brier", ["1", "0"], ["0.8", "0.4"])[0], (0.04 + 0.16) / 2)
        self.assertAlmostEqual(M._metric("log_loss", ["1", "0"], ["0.8", "0.4"])[0],
                               -(math.log(0.8) + math.log(0.6)) / 2)
        self.assertTrue(math.isfinite(M._metric("log_loss", ["1"], ["0"])[0]))      # clipped, never infinite
        self.assertIsNotNone(M._metric("brier", ["2", "0"], ["0.5", "0.5"])[1])

    # Q4: .pred_baseline is required, scored, and checked against the train-derived constant
    def test_q4_baseline_column_not_the_train_mean_fails(self):
        spec = make_spec("A")
        spec["baseline_cell"] = "0.0"
        write_project(self.root, spec)
        self.assertOnlyFails(run_execution(self.root), M.R_RECOMPUTE, (M.R_REPRO, M.R_UNCERTAINTY))   # v01e: rerun baseline also checked

    def test_q4_baseline_column_missing_fails(self):
        build_passing_project(self.root)
        for f in ("predictions.csv", "predictions_rerun.csv"):
            with open(os.path.join(self.root, ML, f), encoding="utf-8") as fh:
                rows = [ln.rsplit(",", 1)[0] for ln in fh.read().splitlines()]
            _write(self.root, ML + "/" + f, "\n".join(rows) + "\n")
        _rehash_builder(self.root, ML)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_PRED), FAIL)
        self.assertIn(".pred_baseline", [c for c in e["checks"] if c["check"] == M.R_PRED + " [ra]"][0]["detail"])

    def test_q4_prevalence_column_wrong_fails(self):
        build_binary_project(self.root, tweak=lambda p, b: b.update({k: "0.5" for k in b}))
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECOMPUTE), FAIL)

    # Q5: the minimum improvement stays absolute, in the metric's own units
    def test_q5_min_improvement_is_absolute(self):
        self.assertTrue(M._beats(0.85, 1.00, False, 0.10))
        self.assertFalse(M._beats(0.95, 1.00, False, 0.10))
        self.assertTrue(M._beats(0.0001, 0.0002, False, 0.0))     # a relative rule would call this a 50% gain

    # deferred items closed in v01d
    def test_outlier_corrupted_target_copy_is_flagged(self):
        spec = make_spec("A")
        add_feature(spec, "y_dirty", lambda r, i: "9999" if i == 0 else r["y"])
        write_project(self.root, spec)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_LEAK), FAIL)
        self.assertIn("equals the target in", [c for c in e["checks"] if c["check"] == M.R_LEAK + " [ra]"][0]["detail"])

    def test_rv14_input_hash_is_the_hash_of_the_bytes_parsed(self):
        build_passing_project(self.root)
        e = run_execution(self.root)
        rec = {i["path"]: i["sha256"] for i in e["inputs"]}
        for f in ("split_manifest.csv", "usage_log.csv", "predictions.csv", "metrics.json"):
            self.assertEqual(rec[ML + "/" + f], ref_of(self.root, ML + "/" + f)["sha256"])
        self.assertIn(ML_RB + "/usage_log.csv", rec)



# ----------------------------------------------------------------------------------------------- v01e fixes (Codex v01d review)

def _redo(root, builder_dir=ML, mirror=True):
    _rehash_builder(root, builder_dir)
    if mirror and builder_dir == ML:
        mirror_builder(root)


def _detail(rec, name):
    return " | ".join(c["detail"] or "" for c in rec["checks"] if _base(c["check"]) == name and c["result"] != PASS)


class _FakeRun:
    """Just enough of a builder run for r_leak on a hand-made frame (one partition, so no cross-partition rows)."""
    def __init__(self, ys, feats, kind="binary", cmax=0.98, primary="accuracy"):
        self.frame = [{"row_id": f"R{i}", "y": y, **{k: v[i] for k, v in feats.items()}} for i, y in enumerate(ys)]
        self.frame_header = ["row_id", "y"] + list(feats)
        self.md = {"target": {"column": "y", "kind": kind}, "target_leak_abs_corr_max": cmax,
                   "split": {"kind": "random"}, "metrics": {"primary": primary}}
        self.receipt = {"feature_list": list(feats)}
        self.manifest = [{"row_id": r["row_id"], "partition": "train"} for r in self.frame]

    def missing(self, *keys):
        return None

    def target(self):
        return "y"

    def split(self):
        return self.md["split"]

    def partitions(self):
        return {r["row_id"]: r["partition"] for r in self.manifest}


class V01eMustFix(_TempProject):
    # MF-1: aliases between builders and between main and rerun evidence
    def test_mf1_file_symlink_from_rb_to_ra_fails(self):
        build_passing_project(self.root)
        p = os.path.join(self.root, ML_RB, "predictions.csv")
        os.remove(p)
        os.symlink(os.path.join("..", "ra", "predictions.csv"), p)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECEIPT), FAIL)
        self.assertIn("symlink", _detail(e, M.R_RECEIPT))

    def test_mf1_builder_directory_symlink_fails(self):
        build_passing_project(self.root)
        real = os.path.join(self.root, ML_ROOT, "rb_real")
        os.rename(os.path.join(self.root, ML_RB), real)
        os.symlink("rb_real", os.path.join(self.root, ML_RB))
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECEIPT), FAIL)
        self.assertIn("symlink", _detail(e, M.R_RECEIPT))

    def test_mf1_hard_link_between_builders_fails(self):
        build_passing_project(self.root)
        p = os.path.join(self.root, ML_RB, "predictions.csv")
        os.remove(p)
        os.link(os.path.join(self.root, ML, "predictions.csv"), p)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECEIPT), FAIL)
        self.assertIn("hard links", _detail(e, M.R_RECEIPT))

    def test_mf1_rerun_references_the_main_files_fails(self):
        build_passing_project(self.root)
        _edit_json(self.root, RECEIPT, lambda r: r.update(rerun={"metrics": ref_of(self.root, ML + "/metrics.json"),
                                                                 "predictions": ref_of(self.root, ML + "/predictions.csv")}))
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECEIPT), FAIL)
        self.assertIn("same file", _detail(e, M.R_RECEIPT))

    # MF-2: Mode B binds the reconciliation output name to the guarded path, from a PASS G4b record
    def _mode_b_two_outputs(self):
        spec = make_spec("B")
        write_project(self.root, spec)
        _write(self.root, "artifacts/stage4/detail.csv", "unit_id,score\nU1,1\n")
        _edit_json(self.root, DESIGN, lambda d: d["reconciliation"]["outputs"].append({"name": "detail", "keys": ["unit_id"]}))
        _edit_json(self.root, OUTPUTS, lambda o: o["outputs"]["ra"].update(detail=ref_of(self.root, "artifacts/stage4/detail.csv")))
        _edit_json(self.root, G4B, lambda g: g.update(inputs=[ref_of(self.root, OUTPUTS), ref_of(self.root, DECISION_OUTPUT),
                                                              ref_of(self.root, "artifacts/stage4/detail.csv")]))
        _edit_json(self.root, LOCK, lambda d: d.update(subjects=[ref_of(self.root, LOCKED), ref_of(self.root, DESIGN)]))
        _rehash(self.root)
        receipt = _rj(self.root, RECEIPT)
        synthetic_evidence(self.root, ML, receipt)
        _wj(self.root, RECEIPT, receipt)

    def test_mf2_two_outputs_baseline_passes(self):
        self._mode_b_two_outputs()
        e = run_execution(self.root)
        self.assertEqual(e["result"], PASS, [c for c in e["checks"] if c["result"] != PASS])

    def test_mf2_guarded_path_exchanged_with_another_output_fails(self):
        self._mode_b_two_outputs()
        other = "artifacts/stage4/detail.csv"
        _edit_json(self.root, DESIGN, lambda d: d["ml_design"]["decision_output"].update(path=other))   # name stays summary
        _edit_json(self.root, LOCK, lambda d: d.update(subjects=[ref_of(self.root, LOCKED), ref_of(self.root, DESIGN)]))
        sha = ref_of(self.root, other)["sha256"]
        _edit_json(self.root, RECEIPT, lambda r: r.update(decision_output_guard={"path": other, "sha256_before_model": sha,
                                                                                 "sha256_after_model": sha}))
        _rehash(self.root)
        _write(self.root, DECISION_OUTPUT, "unit_id,rule_action\nU1,keep\nU2,expand\nU3,keep\n")   # judged output changes
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_GUARD), FAIL)
        self.assertIn("not the locked decision output", _detail(e, M.R_GUARD))

    def test_mf2_g4b_record_not_pass_fails(self):
        build_mode_b_project(self.root)
        _edit_json(self.root, G4B, lambda g: g.update(result="FAIL"))
        self.assertOnlyFails(run_execution(self.root), M.R_GUARD)

    def test_mf2_record_of_another_gate_fails(self):
        build_mode_b_project(self.root)
        _edit_json(self.root, G4B, lambda g: g.update(gate="G4a"))
        self.assertOnlyFails(run_execution(self.root), M.R_GUARD)

    def test_mf2_conflicting_pins_fail(self):
        build_mode_b_project(self.root)
        _edit_json(self.root, G4B, lambda g: g["inputs"].append({"path": DECISION_OUTPUT, "sha256": "0" * 64}))
        e = run_execution(self.root)
        self.assertOnlyFails(e, M.R_GUARD)
        self.assertIn("different hashes", _detail(e, M.R_GUARD))

    def test_mf2_outputs_record_not_the_one_g4b_read_fails(self):
        build_mode_b_project(self.root)
        _edit_json(self.root, OUTPUTS, lambda o: o.update(note="edited after G4b"))
        self.assertOnlyFails(run_execution(self.root), M.R_GUARD)

    # MF-3: lift comes from recomputed scores, so opposite rounding cannot fake a beat on a tie
    def test_mf3_tie_with_opposite_rounding_cannot_claim_lift(self):
        build_binary_project(self.root, tweak=lambda p, b: p.update({k: b[k] for k in p}))      # model == baseline exactly

        def fudge(m):
            m["model"]["log_loss"] -= 9e-7
            m["baseline"]["log_loss"] += 9e-7
        for f in ("metrics.json", "metrics_rerun.json"):
            _edit_json(self.root, ML + "/" + f, fudge)
        _edit_json(self.root, RECEIPT, lambda r: r.update(claims_beats_baseline=True))
        _redo(self.root)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECOMPUTE), PASS, _detail(e, M.R_RECOMPUTE))
        self.assertEqual(res(e, M.R_METRICS), FAIL)

    def test_mf3_beats_boundaries(self):
        self.assertFalse(M._beats(0.25, 0.25, False, 0.0))                       # exact tie never beats
        self.assertTrue(M._beats(0.7, 0.6, True, 0.1))                          # SF-6: 0.7 - 0.6 meets 0.1
        self.assertTrue(M._beats(0.6, 0.7, False, 0.1))
        self.assertFalse(M._beats(0.7 - 1e-9, 0.6, True, 0.1))
        self.assertFalse(M._beats(0.6 + 1e-9, 0.7, False, 0.1))
        self.assertTrue(M._beats(0.7 + 1e-9, 0.6, True, 0.1))
        self.assertFalse(M._beats(1e12, 1e12 + 0.25, False, 1.0))           # v01e recheck finding 1: no scaled slack
        self.assertTrue(M._beats(1e12, 1e12 + 1.0, False, 1.0))
        self.assertFalse(M._missing_cell("x") or not M._missing_cell("+NaN") or not M._missing_cell("-inf"))

    # MF-4: exact baseline classes / genuinely constant columns; tolerance ceilings at G3
    def test_mf4_baseline_matching_is_exact(self):
        self.assertFalse(M._baseline_matches("majority_class", ["0.9999999", "0.9999999"], "1", 1e-6))
        self.assertTrue(M._baseline_matches("majority_class", ["1.0", "1"], "1", 1e-6))
        self.assertFalse(M._baseline_matches("train_prevalence", ["0.4999999", "0.5000001"], "0.5", 1e-6))
        self.assertTrue(M._baseline_matches("train_prevalence", ["0.5", "0.5"], "0.5", 1e-6))

    def test_mf4_non_constant_prevalence_column_fails(self):
        def t(p, b):
            for i, k in enumerate(sorted(b)):
                b[k] = f"{float(b[k]) + (1e-7 if i % 2 else -1e-7):.10f}"
        build_binary_project(self.root, tweak=t)
        self.assertEqual(res(run_execution(self.root), M.R_RECOMPUTE), FAIL)

    def test_mf4_tolerance_ceilings_at_g3(self):
        for key, val in (("recompute_tolerance", 0.5), ("rerun_tolerance", 1.0)):
            spec = make_spec("A")
            spec["design"]["reproducibility"][key] = val
            write_project(self.root, spec)
            self.assertOnlyFails(run_design(self.root), M.D_REPRO)

    # MF-5: rerun baseline values and duplicate rerun rows
    def _edit_rerun_pred(self, fn):
        _edit_csv(self.root, ML + "/predictions_rerun.csv", fn)
        _redo(self.root)

    def test_mf5_duplicate_rerun_row_fails(self):
        build_binary_project(self.root)
        self._edit_rerun_pred(lambda rows: rows + [[rows[1][0], "2", rows[1][2]]])
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_REPRO), FAIL)
        self.assertIn("repeats row_ids", _detail(e, M.R_REPRO))

    def test_mf5_nan_rerun_baseline_fails(self):
        build_passing_project(self.root)
        def f(rows):
            rows[1][2] = "NaN"
            return rows
        self._edit_rerun_pred(f)
        self.assertOnlyFails(run_execution(self.root), M.R_REPRO, (M.R_PROVENANCE,))

    def test_mf5_rerun_baseline_metric_missing_or_wrong_kind_fails(self):
        for fn in (lambda m: m["baseline"].pop("rmse"), lambda m: m["baseline"].update(kind="majority_class")):
            build_passing_project(self.root)
            _edit_json(self.root, ML + "/metrics_rerun.json", fn)
            _redo(self.root)
            self.assertOnlyFails(run_execution(self.root), M.R_REPRO, (M.R_PROVENANCE,))

    # MF-6: the R helper cannot be fooled by a modelling column named ids
    @unittest.skipUnless(shutil.which("Rscript"), "Rscript not on PATH")
    def test_mf6_r_helper_ignores_a_column_named_ids_and_writes_once(self):
        import subprocess
        build_passing_project(self.root)
        _write(self.tmp, "ids.R", f'''
suppressPackageStartupMessages(source("{M.HELPER_PATH}"))
manifest <- readr::read_csv(
  "{self.root}/{ML}/split_manifest.csv",
  col_types = readr::cols(row_id = "c", partition = "c", time_value = "c", group_id = "c")
) %>% janitor::clean_names()
frame <- readr::read_csv(
  "{self.root}/{ML}/modeling_frame.csv",
  col_types = readr::cols(row_id = "c", y = "c", x1 = "c", x2 = "c", x3 = "c", time_value = "c", group_id = "c")
) %>% janitor::clean_names()
frame$ids <- frame$row_id
frame$allowed <- "x"
frame$partition <- "train"
st <- ml_usage_new(manifest, "validation_set")
fit <- ml_rows(st, frame, "M1", "model_fit")
cat(nrow(fit), all(fit$row_id %in% manifest$row_id[manifest$partition == "train"]), "\\n")
refused <- function(expr) tryCatch({{ expr; "ran" }}, error = function(e) "refused")
p <- file.path("{self.tmp}", "usage_log.csv")
ml_usage_write(st, p)
cat(refused(ml_usage_write(st, p)), refused(ml_usage_write(st, file.path("{self.tmp}", "other.csv"))), "\\n")
bad <- manifest
bad$row_id[2] <- bad$row_id[1]
cat(refused(ml_usage_new(bad, "none")), "\\n")
st4 <- ml_usage_new(manifest, "none")
invisible(ml_rows(st4, frame, "E1", c(k = "final_test_eval")))
cat(refused(ml_rows(st4, frame, "E2", "final_test_eval")), "\\n")
''')
        out = subprocess.run(["Rscript", os.path.join(self.tmp, "ids.R")], capture_output=True, text=True, timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr)
        words = out.stdout.split()
        self.assertEqual(int(words[0]), sum(1 for r in make_rows() if r["partition"] == "train"))
        self.assertEqual(words[1:], ["TRUE", "refused", "refused", "refused", "refused"])

    # MF-7: one read per authoritative file, and the verdict uses the bytes it hashed
    def _count_reads(self):
        counts = {}
        orig = M._read_bytes

        def counting(full):
            rel = os.path.relpath(full, self.root).replace(os.sep, "/")
            counts[rel] = counts.get(rel, 0) + 1
            return orig(full)
        return counts, orig, counting

    def test_mf7_each_authoritative_file_read_once_mode_b(self):
        build_mode_b_project(self.root)
        counts, orig, counting = self._count_reads()
        M._read_bytes = counting
        try:
            e = run_execution(self.root)
        finally:
            M._read_bytes = orig
        self.assertEqual(e["result"], PASS, failing(e))
        for rel in (LOCK, DESIGN, LOCKED, G4B, OUTPUTS, DECISION_OUTPUT, RECEIPT):
            self.assertEqual(counts.get(rel), 1, (rel, counts))

    def test_mf7_lock_read_once_for_both_mode_a_builders(self):
        build_passing_project(self.root)
        counts, orig, counting = self._count_reads()
        M._read_bytes = counting
        try:
            run_execution(self.root)
        finally:
            M._read_bytes = orig
        self.assertEqual(counts.get(LOCK), 1, counts)
        self.assertEqual(counts.get(DESIGN), 1, counts)

    def test_mf7_substituted_design_object_fails(self):
        build_passing_project(self.root)
        design = _rj(self.root, DESIGN)
        design["ml_design"]["target_leak_abs_corr_max"] = 0.99          # loosened rules judged, locked bytes on disk
        e = M.execution_checks(Gate("G4ML", self.root), "A", design).result()
        self.assertEqual(res(e, M.R_RECEIPT), FAIL)
        self.assertIn("not the design file's current bytes", _detail(e, M.R_RECEIPT))

    def test_mf7_replacement_after_the_read_is_not_recorded_twice(self):
        build_mode_b_project(self.root)
        orig = M._read_bytes

        def swap(full):
            out = orig(full)
            if full.endswith("decision_output.csv"):
                _write(self.root, DECISION_OUTPUT, "unit_id,rule_action\nU1,expand\n")   # replaced right after the read
            return out
        M._read_bytes = swap
        try:
            e = run_execution(self.root)
        finally:
            M._read_bytes = orig
        recs = [i for i in e["inputs"] if i["path"] == DECISION_OUTPUT]
        self.assertEqual(len(recs), 1, recs)
        g4b = _rj(self.root, G4B)
        self.assertEqual(recs[0]["sha256"], [i for i in g4b["inputs"] if i["path"] == DECISION_OUTPUT][0]["sha256"])

    # MF-8: the whole binary target is validated
    def test_mf8_target_check_rejects_blank_nan_and_extra_classes(self):
        frame = lambda ys: [{"row_id": f"R{i}", "y": y} for i, y in enumerate(ys)]
        self.assertIsNotNone(M._target_check(frame(["0", ""]), "y", "binary")[1])
        self.assertIsNotNone(M._target_check(frame(["0", "NaN", "1"]), "y", "binary")[1])
        self.assertIsNotNone(M._target_check(frame(["0", "1", "2"]), "y", "binary")[1])
        self.assertIsNotNone(M._target_check(frame(["yes", "no"]), "y", "binary", "brier")[1])
        self.assertIsNone(M._target_check(frame(["yes", "no"]), "y", "binary", "accuracy")[1])

    def test_mf8_invalid_target_only_in_validation_fails(self):
        build_binary_project(self.root)
        val = next(r["row_id"] for r in make_rows() if r["partition"] == "validation")
        def f(rows):
            col = rows[0].index("y")
            for r in rows[1:]:
                if r[0] == val:
                    r[col] = "NaN"
            return rows
        _edit_csv(self.root, ML + "/modeling_frame.csv", f)
        _redo(self.root)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_LEAK), FAIL)
        self.assertEqual(res(e, M.R_RECOMPUTE), FAIL)
        self.assertEqual(res(e, M.R_METRICS), FAIL)


class V01eShouldFix(_TempProject):
    def _edit_usage(self, fn):
        _edit_csv(self.root, ML + "/usage_log.csv", fn)
        _redo(self.root)

    def test_sf2_model_fit_split_across_two_steps_fails(self):
        build_passing_project(self.root)
        def f(rows):
            fit = [r for r in rows[1:] if r[2] == "model_fit"]
            half = {r[3] for r in fit[: len(fit) // 2]}
            out = [rows[0]]
            for r in rows[1:]:
                if r[2] == "model_fit" and r[3] in half:
                    r = ["M1b", "3", "model_fit", r[3]]
                out.append(r)
            return out
        self._edit_usage(f)
        self.assertOnlyFails(run_execution(self.root), M.R_USAGE, (M.R_PROVENANCE,))

    def test_sf2_two_steps_share_a_seq_fails(self):
        build_passing_project(self.root)
        self._edit_usage(lambda rows: [r if r[0] != "F1" else ["F1", "1", r[2], r[3]] for r in rows])
        e = run_execution(self.root)
        self.assertOnlyFails(e, M.R_USAGE, (M.R_PROVENANCE,))
        self.assertIn("shared by steps", _detail(e, M.R_USAGE))

    def test_sf2_declared_tuning_without_tuning_step_fails(self):
        build_passing_project(self.root)
        self._edit_usage(lambda rows: [r for r in rows if r[2] != "tuning"])
        e = run_execution(self.root)
        self.assertOnlyFails(e, M.R_USAGE, (M.R_PROVENANCE,))
        self.assertIn("no tuning step", _detail(e, M.R_USAGE))

    def test_sf3_reordered_feature_list_fails_shared_check(self):
        build_passing_project(self.root)
        _edit_json(self.root, ML_RB + "/ml_receipt.json", lambda r: r.update(feature_list=list(reversed(r["feature_list"]))))
        self.assertOnlyFails(run_execution(self.root), M.R_SHARED)

    def test_sf3_feature_values_differ_between_builders_fails(self):
        build_passing_project(self.root)
        def f(rows):
            col = rows[0].index("x1")
            rows[1][col] = "123.456"
            return rows
        _edit_csv(self.root, ML_RB + "/modeling_frame.csv", f)
        _rehash_builder(self.root, ML_RB)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_SHARED), FAIL)
        self.assertIn("values differ", _detail(e, M.R_SHARED))

    def test_sf3_feature_spelling_must_be_exact(self):
        spec = make_spec("A")
        spec["features"] = ["X1", "x2", "x3"]
        for r in spec["rows"]:
            r["X1"] = r["x1"]
        write_project(self.root, spec)
        self.assertEqual(res(run_execution(self.root), M.R_FEATURES), FAIL)

    def test_sf4_constant_feature_on_imbalanced_target_is_not_a_leak(self):
        ys = ["1"] + ["0"] * 99
        g = Gate("G4ML", self.tmp)
        M.r_leak(g, _FakeRun(ys, {"flag": ["0"] * 100}))
        self.assertEqual(g.checks[-1]["result"], PASS, g.checks[-1])

    def test_sf4_corrupted_copy_of_imbalanced_target_is_still_flagged(self):     # v01e recheck finding 3
        ys = ["1"] + ["0"] * 99
        g = Gate("G4ML", self.tmp)
        M.r_leak(g, _FakeRun(ys, {"copy": ["1", "2"] + ["0"] * 98}))
        self.assertEqual(g.checks[-1]["result"], FAIL, g.checks[-1])

    def test_sf4_cutoff_share_flags_a_corrupted_continuous_copy(self):
        ys2 = [f"{i * 1.37:.2f}" for i in range(50)]
        g2 = Gate("G4ML", self.tmp)
        M.r_leak(g2, _FakeRun(ys2, {"copy": ys2[:-1] + ["9999"]}, kind="continuous", primary="rmse"))   # 49/50 = 0.98 cutoff
        self.assertEqual(g2.checks[-1]["result"], FAIL)
        self.assertIn("equals the target in 49/50", g2.checks[-1]["detail"])

    def test_sf5_unittest_main_is_the_last_statement(self):
        with open(__file__, encoding="utf-8") as fh:
            tail = [ln for ln in fh.read().splitlines() if ln.strip()][-2:]
        self.assertTrue(tail[0].startswith('if __name__ == "__main__"'), tail)
        self.assertIn("unittest.main()", tail[1])

    def test_sf1_helper_digest_is_recorded_as_gate_evidence(self):
        build_passing_project(self.root)
        e = run_execution(self.root)
        self.assertEqual({"path": M.HELPER_REL, "sha256": M.helper_sha()}, e["ml_usage_helper"])


# ----------------------------------------------------------------------------------------------- v01f edge cases (Codex v01e-r2 recheck)

class V01fEdgeCases(_TempProject):
    def test_v01f_beats_large_magnitude(self):
        self.assertFalse(M._beats(1e15, 1e15 + 0.25, False, 1.0))
        self.assertFalse(M._beats(1e15 + 0.25, 1e15, True, 1.0))
        self.assertTrue(M._beats(1e15, 1e15 + 1.0, False, 1.0))
        self.assertFalse(M._beats(1e12, 1e12 + 0.25, False, 1.0))
        self.assertTrue(M._beats(0.7, 0.6, True, 0.1))
        self.assertTrue(M._beats(0.6, 0.7, False, 0.1))

    def test_v01f_bare_plus_minus_are_labels(self):
        for v in ("+", "-"):
            self.assertFalse(M._missing_cell(v), v)
        for v in ("+NaN", "-nan", "-inf", "+Infinity", "NaN"):
            self.assertTrue(M._missing_cell(v), v)
        frame = [{"row_id": "R1", "y": "+"}, {"row_id": "R2", "y": "-"}, {"row_id": "R3", "y": "+"}]
        self.assertIsNone(M._target_check(frame, "y", "binary", "accuracy")[1])

    def test_v01f_shared_values_exact(self):
        self.assertFalse(M._close("9007199254740992", "9007199254740993"))
        self.assertTrue(M._close("1.50", "1.5"))
        self.assertTrue(M._close("A", " A "))   # equal only because the CSV reader strips cells before comparison (documented)
        self.assertTrue(M._close("A", "A"))

    def test_v01f_shared_check_sees_big_integers(self):
        build_passing_project(self.root)
        for d, val in ((ML, "9007199254740992"), (ML_RB, "9007199254740993")):
            _edit_csv(self.root, d + "/modeling_frame.csv", (lambda rows, val=val: [rows[0]] + [[val if (k == rows[0].index("x1") and n == 1) else v for k, v in enumerate(r)] for n, r in enumerate(rows[1:], start=1)]))
            _rehash_builder(self.root, d)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_SHARED), FAIL)
        self.assertIn("values differ", _detail(e, M.R_SHARED))

    def test_v01f_text_whitespace_is_normalised_by_the_csv_reader(self):
        # Documented behaviour: parse_csv strips every cell, so " A " and "A" are the same value before any comparison.
        rows, _, err = M.parse_csv(b"row_id,tier\nR1, A \n")
        self.assertIsNone(err)
        self.assertEqual(rows[0]["tier"], "A")
        self.assertTrue(M._close("A", "A"))

    def test_v01f_rerun_recompute_uses_recompute_tolerance(self):
        build_passing_project(self.root)
        _edit_json(self.root, DESIGN, lambda d: d["ml_design"]["reproducibility"].update(rerun_tolerance=1e-3))
        _edit_json(self.root, LOCK, lambda d: d.update(subjects=[ref_of(self.root, LOCKED), ref_of(self.root, DESIGN)]))
        _rehash(self.root)
        m = _rj(self.root, ML + "/metrics_rerun.json")
        _edit_json(self.root, ML + "/metrics_rerun.json", lambda x: x["model"].update(rmse=x["model"]["rmse"] + 1e-4))
        _redo(self.root)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_REPRO), FAIL, m["model"])
        self.assertIn("not what the rerun predictions give", _detail(e, M.R_REPRO))

    def test_v01f_rerun_baseline_column_must_be_the_canonical_constant(self):
        build_passing_project(self.root)
        for d in (ML,):
            for f in ("predictions.csv", "predictions_rerun.csv"):
                _edit_csv(self.root, d + "/" + f, lambda rows: [rows[0]] + [[r[0], r[1], "0.0"] for r in rows[1:]])
        _redo(self.root)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_REPRO), FAIL)
        self.assertIn("rerun .pred_baseline is not the constant", _detail(e, M.R_REPRO))


# ----------------------------------------------------------------------------------------------- v01g (Codex v01f review)

class V01gReview(_TempProject):
    def test_v01g_baseline_tolerance_capped_by_minimum_improvement(self):
        self.assertAlmostEqual(M._baseline_tol({"metrics": {"min_improvement_over_baseline": 0.1}}, 1e-6), 1e-6)
        self.assertAlmostEqual(M._baseline_tol({"metrics": {"min_improvement_over_baseline": 1e-5}}, 1e-6), 1e-7)
        self.assertAlmostEqual(M._baseline_tol({"metrics": {"min_improvement_over_baseline": 0.0}}, 1e-6), 1e-6)
        build_passing_project(self.root)
        _edit_json(self.root, DESIGN, lambda d: d["ml_design"]["metrics"].update(min_improvement_over_baseline=1e-5))
        _edit_json(self.root, LOCK, lambda d: d.update(subjects=[ref_of(self.root, LOCKED), ref_of(self.root, DESIGN)]))
        mean = TRAIN_MEAN_PLACEHOLDER[0]
        for f in ("predictions.csv", "predictions_rerun.csv"):
            _edit_csv(self.root, ML + "/" + f, lambda rows: [rows[0]] + [[r[0], r[1], repr(mean + 5e-7)] for r in rows[1:]])
        _rehash(self.root)
        _redo(self.root)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECOMPUTE), FAIL)
        self.assertIn("not the constant", _detail(e, M.R_RECOMPUTE))

    def test_v01g_rerun_recomputed_scores_respect_rerun_tolerance(self):
        build_binary_project(self.root, tweak=lambda p, b: p.update({k: "0.001" for k in p}))
        _edit_json(self.root, DESIGN, lambda d: d["ml_design"]["reproducibility"].update(rerun_tolerance=1e-9))
        _edit_json(self.root, LOCK, lambda d: d.update(subjects=[ref_of(self.root, LOCKED), ref_of(self.root, DESIGN)]))
        _edit_csv(self.root, ML + "/predictions_rerun.csv", lambda rows: [rows[0]] + [[r[0], "0.0010000009", r[2]] for r in rows[1:]])
        _rehash(self.root)
        _redo(self.root)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_REPRO), FAIL)
        self.assertIn("recomputed rerun model", _detail(e, M.R_REPRO))

    def test_v01g_target_copy_only_on_held_out_rows_is_flagged(self):
        rows = make_rows()
        part = {r["row_id"]: r["partition"] for r in rows}
        g = Gate("G4ML", self.tmp)
        fr = _FakeRun([r["y"] for r in rows], {"copy": [r["y"] if part[r["row_id"]] != "train" else "" for r in rows]},
                      kind="continuous", primary="rmse")
        fr.manifest = [{"row_id": r["row_id"], "partition": r["partition"]} for r in rows]
        M.r_leak(g, fr)
        self.assertEqual(g.checks[-1]["result"], FAIL, g.checks[-1])
        self.assertIn("populated rows", g.checks[-1]["detail"])

    def test_v01g_non_numeric_prediction_on_train_row_fails(self):
        build_passing_project(self.root)
        train = next(r["row_id"] for r in make_rows() if r["partition"] == "train")
        for f in ("predictions.csv", "predictions_rerun.csv"):
            _edit_csv(self.root, ML + "/" + f, lambda rows: rows + [[train, "garbage", "garbage"]])
        _redo(self.root)
        e = run_execution(self.root)
        self.assertOnlyFails(e, M.R_PRED, (M.R_PROVENANCE,))
        self.assertIn("non-numeric", _detail(e, M.R_PRED))

    def test_v01g_underscore_text_is_not_numeric(self):
        self.assertFalse(M._close("1__2", "12"))
        self.assertFalse(M._close("_1", "1"))
        self.assertTrue(M._close("1.50", "1.5"))
        self.assertFalse(M._close("9007199254740992", "9007199254740993"))

    def test_v01g_binary_class_identity_is_exact(self):
        f = [{"row_id": "a", "y": "9007199254740992"}, {"row_id": "b", "y": "9007199254740993"}]
        self.assertIsNone(M._target_check(f, "y", "binary", "accuracy")[1])
        f = [{"row_id": "a", "y": "0"}, {"row_id": "b", "y": "1"}, {"row_id": "c", "y": "1.00000000000000001"}]
        self.assertIsNotNone(M._target_check(f, "y", "binary", "brier")[1])
        self.assertNotEqual(M._metric("accuracy", ["1"], ["1.000001"])[0], 1.0)

    def test_v01g_null_recompute_tolerance_means_default(self):
        build_passing_project(self.root)
        _edit_json(self.root, DESIGN, lambda d: d["ml_design"]["reproducibility"].update(recompute_tolerance=None))
        _edit_json(self.root, LOCK, lambda d: d.update(subjects=[ref_of(self.root, LOCKED), ref_of(self.root, DESIGN)]))
        _rehash(self.root)
        receipt = _rj(self.root, RECEIPT)
        synthetic_evidence(self.root, ML, receipt)
        _wj(self.root, RECEIPT, receipt)
        _redo(self.root)
        self.assertEqual(run_design(self.root)["result"], PASS)
        e = run_execution(self.root)
        self.assertEqual(e["result"], PASS, [c for c in e["checks"] if c["result"] != PASS])

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript not on PATH")
    def test_v01g_r_helper_factor_tuning_method(self):
        import subprocess
        _write(self.tmp, "f.R", f"""
suppressPackageStartupMessages(source("{M.HELPER_PATH}"))
m <- data.frame(row_id = paste0("R", 1:6), partition = rep(c("train", "validation", "test"), each = 2))
st <- ml_usage_new(m, factor("cv_on_train", levels = c("none", "validation_set", "cv_on_train")))
cat(paste(st$tuning, collapse = ","), "\\n")
""")
        out = subprocess.run(["Rscript", os.path.join(self.tmp, "f.R")], capture_output=True, text=True, timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "train")


# ----------------------------------------------------------------------------------------------- v01h: SF-5 coverage projects

def _binary_rows(spec):
    ys = sorted(float(r["y"]) for r in spec["rows"])
    cut = ys[len(ys) // 2]
    for r in spec["rows"]:
        r["signal"] = 1.5 * float(r["x1"]) - 0.8 * float(r["x2"]) + 0.5 * float(r["x3"])
        r["y"] = "1" if float(r["y"]) >= cut else "0"
    spec["design"]["target"]["kind"] = "binary"
    return cut


def build_brier_project(root, tweak=None):
    """Mode A binary project with BRIER as the primary metric and a train_prevalence baseline."""
    spec = make_spec("A")
    cut = _binary_rows(spec)
    d = spec["design"]
    d["metrics"] = {"primary": "brier", "higher_is_better": False, "secondary": ["log_loss"],
                    "min_improvement_over_baseline": 0.0}
    d["baseline"] = {"kind": "train_prevalence", "description": "share of class 1 over the train rows"}
    write_project(root, spec)
    train = [float(r["y"]) for r in spec["rows"] if r["partition"] == "train"]
    prev = sum(train) / len(train)
    test = [r for r in spec["rows"] if r["partition"] == "test"]
    preds = {r["row_id"]: f"{1 / (1 + math.exp(-(r['signal'] - cut) / 2)):.6f}" for r in test}
    base = {r["row_id"]: f"{prev:.10f}" for r in test}
    if tweak:
        tweak(preds, base)
    y = [float(r["y"]) for r in test]
    p, b = [float(preds[r["row_id"]]) for r in test], [float(base[r["row_id"]]) for r in test]
    m = {"partition": "test", "n": len(test), "primary": "brier",
         "model": {"brier": _brier(y, p), "log_loss": _log_loss(y, [min(max(v, 1e-12), 1 - 1e-12) for v in p])},
         "baseline": {"kind": "train_prevalence", "brier": _brier(y, b)}}
    rows = [[r["row_id"], preds[r["row_id"]], base[r["row_id"]]] for r in test]
    for f in ("predictions.csv", "predictions_rerun.csv"):
        _wcsv(root, ML + "/" + f, ["row_id", ".pred", ".pred_baseline"], rows)
    for f in ("metrics.json", "metrics_rerun.json"):
        _wj(root, ML + "/" + f, m)
    _edit_json(root, RECEIPT, lambda r: r.update(claims_beats_baseline=m["model"]["brier"] < m["baseline"]["brier"]))
    _rehash_builder(root, ML)
    receipt = _rj(root, RECEIPT)
    synthetic_evidence(root, ML, receipt)
    _wj(root, RECEIPT, receipt)
    mirror_builder(root)
    return m


def build_accuracy_project(root, tweak=None, labels=("1", "0")):
    """Mode A binary project with ACCURACY as primary and a majority_class baseline; class labels configurable."""
    spec = make_spec("A")
    cut = _binary_rows(spec)
    for r in spec["rows"]:
        r["y"] = labels[0] if r["y"] == "1" else labels[1]
    d = spec["design"]
    d["metrics"] = {"primary": "accuracy", "higher_is_better": True, "secondary": [],
                    "min_improvement_over_baseline": 0.0}
    d["baseline"] = {"kind": "majority_class", "description": "most common class over the train rows"}
    write_project(root, spec)
    train = [r["y"] for r in spec["rows"] if r["partition"] == "train"]
    major = max(set(train), key=train.count)
    test = [r for r in spec["rows"] if r["partition"] == "test"]
    preds = {r["row_id"]: (labels[0] if r["signal"] >= cut else labels[1]) for r in test}
    if tweak:
        tweak(preds)
    acc_m = sum(1 for r in test if preds[r["row_id"]] == r["y"]) / len(test)
    acc_b = sum(1 for r in test if major == r["y"]) / len(test)
    m = {"partition": "test", "n": len(test), "primary": "accuracy", "model": {"accuracy": acc_m},
         "baseline": {"kind": "majority_class", "accuracy": acc_b}}
    rows = [[r["row_id"], preds[r["row_id"]], major] for r in test]
    for f in ("predictions.csv", "predictions_rerun.csv"):
        _wcsv(root, ML + "/" + f, ["row_id", ".pred", ".pred_baseline"], rows)
    for f in ("metrics.json", "metrics_rerun.json"):
        _wj(root, ML + "/" + f, m)
    _edit_json(root, RECEIPT, lambda r: r.update(claims_beats_baseline=acc_m > acc_b, disclosure="" if acc_m > acc_b else "no lift"))
    _rehash_builder(root, ML)
    receipt = _rj(root, RECEIPT)
    synthetic_evidence(root, ML, receipt)
    _wj(root, RECEIPT, receipt)
    mirror_builder(root)
    return m


def build_mode_b_rb_project(root):
    """Mode B project whose locked builder is rb (folder artifacts/stage4/ml/rb/)."""
    spec = make_spec("B")
    spec["design"]["builder"] = "rb"
    write_project(root, spec)
    shutil.rmtree(os.path.join(root, ML_RB), ignore_errors=True)
    shutil.move(os.path.join(root, ML), os.path.join(root, ML_RB))
    r = _rj(root, ML_RB + "/ml_receipt.json")

    def move(o):
        if isinstance(o, dict):
            if isinstance(o.get("path"), str) and o["path"].startswith(ML + "/"):
                o["path"] = ML_RB + o["path"][len(ML):]
            for v in o.values():
                move(v)
    move(r)
    r["builder"] = "rb"
    synthetic_evidence(root, ML_RB, r)
    _wj(root, ML_RB + "/ml_receipt.json", r)
    _edit_json(root, OUTPUTS, lambda o: o["outputs"].update(rb={"summary": ref_of(root, DECISION_OUTPUT)}))   # rb's judged summary is the locked decision output
    _edit_json(root, G4B, lambda g: g.update(inputs=[ref_of(root, OUTPUTS), ref_of(root, DECISION_OUTPUT), ref_of(root, OTHER_OUT)]))
    return root


class V01hCoverage(_TempProject):
    # (a) Brier primary
    def test_v01h_brier_primary_project_passes(self):
        m = build_brier_project(self.root)
        self.assertEqual(run_design(self.root)["result"], PASS, run_design(self.root)["checks"])
        e = run_execution(self.root)
        self.assertEqual(e["result"], PASS, [c for c in e["checks"] if c["result"] != PASS])
        self.assertLess(m["model"]["brier"], m["baseline"]["brier"])

    def test_v01h_brier_primary_inflated_report_fails(self):
        build_brier_project(self.root)
        for f in ("metrics.json", "metrics_rerun.json"):
            _edit_json(self.root, ML + "/" + f, lambda x: x["model"].update(brier=0.001))
        _rehash_builder(self.root, ML)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECOMPUTE), FAIL)
        self.assertIn("brier", _detail(e, M.R_RECOMPUTE))

    def test_v01h_brier_primary_probability_out_of_range_fails(self):
        build_brier_project(self.root, tweak=lambda p, b: p.update({next(iter(p)): "1.2"}))
        self.assertEqual(res(run_execution(self.root), M.R_RECOMPUTE), FAIL)

    # (b) Mode B with rb
    def test_v01h_mode_b_rb_project_passes(self):
        build_mode_b_rb_project(self.root)
        self.assertEqual(run_design(self.root)["result"], PASS)
        e = run_execution(self.root)
        self.assertEqual([c["check"] for c in e["checks"]], M.execution_check_names("B", ["rb"]))
        self.assertEqual(e["result"], PASS, [c for c in e["checks"] if c["result"] != PASS])

    def test_v01h_mode_b_rb_decision_output_changed_fails(self):
        build_mode_b_rb_project(self.root)
        _write(self.root, DECISION_OUTPUT, "unit_id,rule_action\nU1,keep\nU2,expand\nU3,keep\n")
        self.assertOnlyFails(run_execution(self.root), M.R_GUARD)

    def test_v01h_mode_b_rb_guard_on_ra_output_fails(self):
        build_mode_b_rb_project(self.root)
        _edit_json(self.root, DESIGN, lambda d: d["ml_design"]["decision_output"].update(path=OTHER_OUT))   # locked path moved
        _edit_json(self.root, LOCK, lambda d: d.update(subjects=[ref_of(self.root, LOCKED), ref_of(self.root, DESIGN)]))
        sha = ref_of(self.root, OTHER_OUT)["sha256"]       # guard aimed at a stable file that rb's summary is not
        _edit_json(self.root, ML_RB + "/ml_receipt.json", lambda r: r.update(design_ref=ref_of(self.root, DESIGN),
            decision_output_guard={"path": OTHER_OUT, "sha256_before_model": sha, "sha256_after_model": sha}))
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_GUARD), FAIL)

    def test_v01h_mode_b_rb_design_but_ra_folder_only_fails(self):
        build_mode_b_project(self.root)
        _edit_json(self.root, DESIGN, lambda d: d["ml_design"].update(builder="rb"))
        _edit_json(self.root, LOCK, lambda d: d.update(subjects=[ref_of(self.root, LOCKED), ref_of(self.root, DESIGN)]))
        _rehash(self.root)
        e = run_execution(self.root)
        self.assertEqual(e["result"], FAIL)
        self.assertTrue(any(c["check"].endswith("[rb]") for c in e["checks"]), e["checks"])

    # (c) accuracy
    def test_v01h_accuracy_project_passes(self):
        m = build_accuracy_project(self.root)
        self.assertEqual(run_design(self.root)["result"], PASS, run_design(self.root)["checks"])
        e = run_execution(self.root)
        self.assertEqual(e["result"], PASS, [c for c in e["checks"] if c["result"] != PASS])
        self.assertGreater(m["model"]["accuracy"], m["baseline"]["accuracy"])

    def test_v01h_accuracy_big_integer_labels_pass(self):
        build_accuracy_project(self.root, labels=("9007199254740993", "9007199254740992"))
        e = run_execution(self.root)
        self.assertEqual(e["result"], PASS, [c for c in e["checks"] if c["result"] != PASS])

    def test_v01h_accuracy_prediction_not_a_class_fails(self):
        build_accuracy_project(self.root, tweak=lambda p: p.update({next(iter(p)): "0.9999999"}))
        e = run_execution(self.root)
        self.assertEqual(e["result"], FAIL)
        self.assertTrue({M.R_RECOMPUTE, M.R_PRED} & failing(e), e["checks"])

    def test_v01h_accuracy_inflated_report_fails(self):
        build_accuracy_project(self.root)
        for f in ("metrics.json", "metrics_rerun.json"):
            _edit_json(self.root, ML + "/" + f, lambda x: x["model"].update(accuracy=1.0))
        _rehash_builder(self.root, ML)
        e = run_execution(self.root)
        self.assertEqual(res(e, M.R_RECOMPUTE), FAIL)

    def test_v01h_accuracy_rerun_class_switch_fails(self):
        build_accuracy_project(self.root)
        def f(rows):
            rows[1][1] = "0" if rows[1][1] == "1" else "1"
            return rows
        _edit_csv(self.root, ML + "/predictions_rerun.csv", f)
        _rehash_builder(self.root, ML)
        self.assertEqual(res(run_execution(self.root), M.R_REPRO), FAIL)


if __name__ == "__main__":      # SF-5: last, so every test class above runs when the file is run directly
    unittest.main()
