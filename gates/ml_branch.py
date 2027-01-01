"""ML branch gates (ML branch contract v01).

Stage 3 (G3, design_checks): when the locked design's ml_mode is "A" or "B", the design file
artifacts/stage3_grok_design.json carries an `ml_design` object that decides whether a model is used, the
train / validation / test split, and the leakage rules. Checks are prefixed "ML design: ".

Stage 4 (G4c, execution_checks): the builders write artifacts/stage4/ml/ (ml_receipt.json, split_manifest.csv,
usage_log.csv, modeling_frame.csv, metrics.json, metrics_rerun.json, predictions.csv). The checks enforce the
Stage 3 decisions: split matches the design; no test rows in fitting or tuning; the test set is evaluated once;
leakage checks; metrics against a baseline; seed and rerun reproduce; Mode B leaves the judged decision output
unchanged. Checks are prefixed "ML run: ".

Project gates require explicit "None" for descriptive work and add no check on a clean run.

Fail closed: unreadable or malformed input FAILs the check that needs it with a clear detail; nothing here raises on
bad input and no check PASSes on missing input. Every referenced file is resolved with safe_rel (a path that leaves
the project FAILs) and checked against the hash of the bytes parsed.

Wiring: stage_gates.g3_core_checks calls design_checks; stage_gates.g4c_core_checks calls
execution_checks; ml_mode comes from artifacts/stage3_locked_design.json.

CLI: python3 -m gates.ml_branch design|execution <root>   prints the JSON record; exit 0 PASS, 1 FAIL, 2 usage.

Standard library only. Synthetic data only in the tests.
"""
from __future__ import annotations

import collections
import csv
import decimal
import datetime
import hashlib
import io
import json
import math
import re
import os
import stat
import sys

from gates import project_provenance as PP
from gates.common import HEX64, PASS, Gate, read_json_strict, ref_current, safe_rel, text

LOCKED_REL = "artifacts/stage3_locked_design.json"
DESIGN_REL = "artifacts/stage3_grok_design.json"
ML_DIR = "artifacts/stage4/ml"
BUILDERS = ("ra", "rb")                  # Q1: each builder writes ML_DIR/<builder>/; Mode A checks both
RECEIPT_NAME = "ml_receipt.json"
HELPER_REL = "gates/r/ml_usage_log.R"    # Q2: the shared usage-log helper every builder must use
HELPER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "r", "ml_usage_log.R")
LOCK_REL = "artifacts/stage3_technical_lock.json"      # written by gates.techlock; binds the locked design by hash
G4B_REL = "artifacts/gates/G4b.json"
OUTPUTS_REL = "artifacts/stage4/outputs.json"           # the Stage 4 outputs record G4b reads: impl -> name -> {path, sha256}

NONE_CHECK = "ML artifacts absent when ml_mode is None"

D_MODE = "ML design: ml_mode valid"
D_DECLARED = "ML design: ml_design declared"
D_DECISION = "ML design: model decision stated"
D_TARGET = "ML design: target and unit declared"
D_FEATURES = "ML design: features allowed and forbidden declared"
D_SPLIT = "ML design: split declared and consistent"
D_LEAKAGE = "ML design: leakage rules cover all kinds"
D_CONFINED = "ML design: preprocessing and tuning confined"
D_BASELINE = "ML design: baseline declared"
D_METRICS = "ML design: metrics declared"
D_REPRO = "ML design: reproducibility declared"
D_MODE_A = "ML design: Mode A lock fields"
D_MODE_B = "ML design: Mode B lock fields"

R_MODE = "ML run: ml_mode valid"
R_RECEIPT = "ML run: receipt present and design current"
R_SPLIT = "ML run: split matches design"
R_TIME = "ML run: time order respected"
R_GROUP = "ML run: group disjoint"
R_USAGE = "ML run: no test rows in fitting or tuning"
R_TEST_ONCE = "ML run: test evaluated exactly once"
R_FEATURES = "ML run: features within design"
R_LEAK = "ML run: no target leakage suspected"
R_METRICS = "ML run: metrics against baseline"
R_REPRO = "ML run: seed and rerun reproduce"
R_PRED = "ML run: predictions bound to rows"
R_GUARD = "ML run: decision output unchanged by model"
R_RECOMPUTE = "ML run: reported metrics recomputed"
R_SHARED = "ML run: Mode A builders share the locked split and features"

D_UNCERTAINTY = "ML design: uncertainty method locked"
D_IDENTIFICATION = "ML design: claim and identification locked"
D_MODEL_ONLY = "ML design: model-only outputs bounded"
R_PROVENANCE = "ML run: execution provenance bound"
R_UNCERTAINTY = "ML run: uncertainty evidence matches design"
R_CLAIM = "ML run: claim and fallback within the locked design"
REVIEW_CHECK = "Model review: validity and assumptions challenged"

DESIGN_CHECKS = [D_DECLARED, D_DECISION, D_TARGET, D_FEATURES, D_SPLIT, D_LEAKAGE, D_CONFINED, D_BASELINE, D_METRICS,
                 D_REPRO, D_MODE_A, D_MODE_B, D_UNCERTAINTY, D_IDENTIFICATION, D_MODEL_ONLY]
EXECUTION_CHECKS = [R_RECEIPT, R_SPLIT, R_TIME, R_GROUP, R_USAGE, R_TEST_ONCE, R_FEATURES, R_LEAK, R_METRICS, R_REPRO,
                    R_PRED, R_GUARD, R_RECOMPUTE, R_PROVENANCE, R_UNCERTAINTY, R_CLAIM]

SUPPORTED_METRICS = ("rmse", "mae", "accuracy", "auc", "log_loss", "brier")      # the gate can recompute these from predictions
RECOMPUTE_TOLERANCE_DEFAULT = 1e-6
TARGET_KINDS = ("binary", "continuous", "count")
SPLIT_KINDS = ("random", "temporal", "grouped", "temporal_grouped")
TEMPORAL_KINDS = ("temporal", "temporal_grouped")
GROUPED_KINDS = ("grouped", "temporal_grouped")
PARTITIONS = ("train", "validation", "test")
STRICT_ORDER = "train_before_validation_before_test"
LEAKAGE_KINDS = ("target", "time", "group", "preprocessing", "tuning")
TUNING_METHODS = ("none", "cv_on_train", "validation_set")
BASELINE_KINDS = ("majority_class", "train_mean", "train_prevalence", "prior_period", "locked_rule")
STEP_PARTITIONS = {
    "preprocess_fit": {"train"},
    "feature_select": {"train"},
    "model_fit": {"train"},
    "tuning": {"train", "validation"},
    "validation_eval": {"validation"},
    "final_test_eval": {"test"},
}
MANIFEST_COLS = ("row_id", "partition", "time_value", "group_id")
USAGE_COLS = ("step_id", "seq", "step_kind", "row_id")
PRED_COLS = ("row_id", ".pred", ".pred_baseline")      # Q4: the baseline is scored row by row too
SHARE_EPS = 1e-12
MAX_PROPORTION_TOLERANCE = 0.10          # a looser tolerance would switch the split check off
MAX_LEAK_CORR = 0.99                     # 1.0 would switch the target-leak screen off
TUNING_PARTITIONS = {"none": set(), "cv_on_train": {"train"}, "validation_set": {"train", "validation"}}
METRIC_TARGETS = {"rmse": ("continuous", "count"), "mae": ("continuous", "count"), "accuracy": ("binary",),
                  "auc": ("binary",), "log_loss": ("binary",), "brier": ("binary",)}
METRIC_HIGHER = {"rmse": False, "mae": False, "accuracy": True, "auc": True, "log_loss": False, "brier": False}
BASELINE_METRICS = {"train_mean": ("rmse", "mae"), "majority_class": ("accuracy", "auc"),
                    "train_prevalence": ("auc", "log_loss", "brier")}
LOG_LOSS_EPS = 1e-15
BOUNDARY_EPS = 1e-12                     # v01e: float guard on the inclusive minimum-improvement comparison only
BASELINE_TOL_SHARE = 0.01                 # v01g: with a positive minimum improvement m, the train_mean/train_prevalence
                                         # baseline column must be within min(recompute_tolerance, m / 100) of the constant
# v01e (MF-4): ceilings on recompute_tolerance and rerun_tolerance, by metric (bounded metrics are scores in [0, 1]
# or log loss; rmse and mae are in the target's units, so a design with very large units rescales the target)
MAX_TOLERANCE = {"accuracy": 1e-4, "auc": 1e-4, "log_loss": 1e-4, "brier": 1e-4, "rmse": 1e-3, "mae": 1e-3}
MAX_TOLERANCE_DEFAULT = 1e-4
PROB_METRICS = ("auc", "log_loss", "brier")
SIGNED_NONFINITE = {"+nan", "-nan", "+inf", "-inf", "+infinity", "-infinity"}   # v01f: bare "+" / "-" are labels
MISSING_TOKENS = {"", "na", "n/a", "nan", "null", "none", "inf", "-inf", "+inf", "infinity", "-infinity", "+infinity"}
FULL_COVERAGE_STEPS = {"model_fit": "train", "preprocess_fit": "train", "feature_select": "train",
                       "validation_eval": "validation"}
RECEIPT_KEYS = {"split_manifest": "split_manifest", "usage_log": "usage_log", "modeling_frame": "modeling_frame",
                "metrics": "metrics", "rerun.metrics": "rerun", "rerun.predictions": "rerun_predictions",
                "predictions": "predictions"}
NEW_EVIDENCE = ("uncertainty", "uncertainty_draws", "ml_provenance")
OPTIONAL_EVIDENCE = ("fitted_model", "rerun_usage_log")
RECEIPT_KEYS.update({k: k for k in NEW_EVIDENCE + OPTIONAL_EVIDENCE})
INVALID = object()          # marker for an unusable ml_mode value


# ----------------------------------------------------------------------------------------------- small helpers

def _num(x):
    """A finite JSON number (bool is not a number here)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def _float(s):
    """A CSV cell as a finite float, else None."""
    try:
        v = float(s)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _norm_class(s):
    """v01g: class identity for binary targets and accuracy: exact decimal value (no float rounding), text as stripped."""
    d = _decimal(s)
    return ("d", d.normalize()) if d is not None else ("s", (s or "").strip())


def _norm_cell(s):
    """Normalised cell value for equality tests: numbers compare by value, other text by stripped content."""
    v = _float(s)
    return ("n", v) if v is not None else ("s", (s or "").strip())


def _iso_date(s):
    try:
        return datetime.date.fromisoformat(s) if isinstance(s, str) and len(s) == 10 else None
    except ValueError:
        return None


def _join(probs, ok_detail):
    return "; ".join(probs) if probs else ok_detail


def _short(items, n=5):
    items = sorted(str(i) for i in items)
    more = f" (+{len(items) - n} more)" if len(items) > n else ""
    return ", ".join(items[:n]) + more


def _dict(x):
    return x if isinstance(x, dict) else {}


def _fold(x):
    """Comparison key for names and ids: stripped and case-folded."""
    return x.strip().casefold() if isinstance(x, str) else x


def _dups(items):
    return {k for k, n in collections.Counter(items).items() if n > 1}


def _missing_cell(s):
    """Blank, NA or non-finite text: never a valid target, prediction or baseline cell (MF-8)."""
    t = (s or "").strip().casefold()
    return t in MISSING_TOKENS or t in SIGNED_NONFINITE


def _max_tol(md):
    return MAX_TOLERANCE.get(_dict(_dict(md).get("metrics")).get("primary"), MAX_TOLERANCE_DEFAULT)


def _read_bytes(full):
    """(bytes, stat, error): ONE read through one descriptor (MF-7); a symlinked last component is refused (MF-1)."""
    try:
        fd = os.open(full, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None, None, "missing"
    except OSError as e:
        return None, None, f"unreadable: {e}"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, st, "not a regular file"
        chunks = []
        while True:
            b = os.read(fd, 1 << 20)
            if not b:
                break
            chunks.append(b)
        return b"".join(chunks), st, None
    except OSError as e:
        return None, None, f"unreadable: {e}"
    finally:
        os.close(fd)


def _plain_path(root, rel):
    """True when no component of root/rel is a symlink (the resolved path is the lexical path)."""
    full = os.path.join(root, *rel.split("/"))
    return os.path.realpath(full) == os.path.join(os.path.realpath(root), *rel.split("/"))


def _evidence_path(root, rel, bdir=None):
    """(full path, error) for a builder evidence file: inside the project, inside the builder folder bdir (when
    given), no symlink in any component, an existing file (MF-1)."""
    if not text(rel):
        return None, "reference has no path"
    if "\x00" in rel:
        return None, "unsafe path (null byte)"
    full = safe_rel(root, rel)
    if full is None:
        return None, f"unsafe path {rel!r}"
    if bdir and not rel.startswith(bdir + "/"):
        return None, f"{rel} is outside this builder's folder {bdir}/"
    if not _plain_path(root, rel):
        return None, f"{rel}: a path component is a symlink (evidence must be plain files)"
    if not os.path.isfile(full):
        return None, f"{rel}: missing file"
    return full, None


def _snap(g, rel):
    """One exact-byte snapshot of a project file per gate invocation (MF-7): {data, sha, err}. The input record carries
    the hash of exactly these bytes, and every check that needs the file uses this snapshot."""
    cache = g.__dict__.setdefault("_ml_snap", {})
    if rel in cache:
        return cache[rel]
    out = {"data": None, "sha": None, "err": None}
    full = safe_rel(g.root, rel) if text(rel) and "\x00" not in rel else None
    if full is None:
        out["err"] = "unsafe path"
    elif not _plain_path(g.root, rel):
        out["err"] = "a path component is a symlink"
    else:
        data, out["stat"], err = _read_bytes(full)
        if err:
            out["err"] = err
        else:
            out["data"], out["sha"] = data, hashlib.sha256(data).hexdigest()
            r = {"path": rel, "sha256": out["sha"]}
            if r not in g.inputs:
                g.inputs.append(r)
    cache[rel] = out
    return out


def _snap_json(g, rel):
    """(object, error, sha256) from the one snapshot of rel."""
    s = _snap(g, rel)
    if s["err"]:
        return None, s["err"], None
    obj, err = parse_json(s["data"])
    if err is None and not isinstance(obj, dict):
        err = "not a JSON object"
    return (obj if err is None else None), err, s["sha"]


def _pins(rec, rel):
    """Every distinct sha256 a gate record lists for input rel."""
    return {i["sha256"].lower() for i in (rec.get("inputs") or []) if isinstance(i, dict) and i.get("path") == rel
            and isinstance(i.get("sha256"), str)}


def parse_json(data):
    """Strict JSON from bytes already hashed: duplicate keys and NaN/Infinity are errors. (obj, error)."""
    def hook(pairs):
        keys = [k for k, _ in pairs]
        dup = sorted({k for k in keys if keys.count(k) > 1})
        if dup:
            raise ValueError(f"duplicate keys {dup}")
        return dict(pairs)

    def bad_const(name):
        raise ValueError(f"non-finite number {name}")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=hook, parse_constant=bad_const), None
    except Exception as e:  # noqa: BLE001 - any parse problem fails the item
        return None, f"does not parse: {e}"


def helper_sha():
    """sha256 of the shipped usage-log helper, or None when it is missing."""
    try:
        with open(HELPER_PATH, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def normalise_mode(ml_mode):
    """'A' | 'B' | None (from "None" or JSON null); anything else is INVALID."""
    if ml_mode is None or ml_mode == "None":
        return None
    if ml_mode in ("A", "B"):
        return ml_mode
    return INVALID


def read_csv(full):
    """(rows as list of dicts, header, error). Never raises on bad input."""
    try:
        with open(full, "rb") as fh:
            data = fh.read()
    except FileNotFoundError:
        return None, None, "missing"
    except OSError as e:
        return None, None, f"unreadable: {e}"
    return parse_csv(data)


def parse_csv(data):
    """parse_csv(bytes) -> (rows, header, error); the bytes are the ones already hashed (RV-14: one read per file)."""
    try:
        lines = list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True))
    except (UnicodeDecodeError, csv.Error) as e:
        return None, None, f"unreadable: {e}"
    if not lines:
        return None, None, "empty file"
    header = [h.strip() for h in lines[0]]
    if any(h == "" for h in header):
        return None, header, "blank column name in header"
    if len(set(header)) != len(header):
        return None, header, f"duplicate column names {_short({h for h in header if header.count(h) > 1})}"
    rows = []
    for i, line in enumerate(lines[1:], start=2):
        if not line:
            continue
        if len(line) != len(header):
            return None, header, f"line {i}: {len(line)} fields but header has {len(header)}"
        rows.append(dict(zip(header, (v.strip() for v in line))))
    return rows, header, None


# ----------------------------------------------------------------------------------------------- Mode None

def check_mode_none(g, design):
    probs = []
    if os.path.lexists(os.path.join(g.root, ML_DIR)):
        probs.append(f"{ML_DIR}/ exists. Move it out of the project and rerun")
    if not isinstance(design, dict):
        probs.append("design not loaded, so ml_design cannot be confirmed absent")
    elif "ml_design" in design:
        probs.append("ml_design is present in the design")
    return g.add(NONE_CHECK, not probs, _join(probs, "no ML artifacts and no ml_design"))


# ----------------------------------------------------------------------------------------------- Stage 3 checks

def d_declared(g, design, md):
    if not isinstance(design, dict):
        return g.add(D_DECLARED, False, "design not loaded")
    if md is None:
        return g.add(D_DECLARED, False, "ml_design missing (required when ml_mode is A or B). "
                     "For a legacy V2 project, pin workflow_version explicitly to v2 or v2.x.")
    return g.add(D_DECLARED, isinstance(md, dict), "ml_design present" if isinstance(md, dict) else
                 f"ml_design is {type(md).__name__}, not an object")


def d_decision(g, mode, md):
    dec = _dict(md.get("model_decision"))
    probs = []
    if dec.get("use_model") is not True:
        probs.append("model_decision.use_model must be true")
    if dec.get("mode") != mode:
        probs.append(f"model_decision.mode {dec.get('mode')!r} != locked ml_mode {mode!r}")
    for k in ("justification", "no_model_alternative"):
        if not text(dec.get(k)):
            probs.append(f"model_decision.{k} blank")
    return g.add(D_DECISION, not probs, _join(probs, f"use_model true, mode {mode}"))


def d_target(g, md):
    tgt = _dict(md.get("target"))
    probs = []
    if not text(md.get("prediction_unit")):
        probs.append("prediction_unit blank")
    if not text(tgt.get("column")):
        probs.append("target.column blank")
    if tgt.get("kind") not in TARGET_KINDS:
        probs.append(f"target.kind {tgt.get('kind')!r} not in {list(TARGET_KINDS)}")
    return g.add(D_TARGET, not probs, _join(probs, f"target {tgt.get('column')} ({tgt.get('kind')})"))


def d_features(g, md):
    feats = _dict(md.get("features"))
    allowed, forbidden = feats.get("allowed"), feats.get("forbidden")
    target = _dict(md.get("target")).get("column")
    probs = []
    if not isinstance(allowed, list) or not allowed or not all(text(a) for a in allowed):
        probs.append("features.allowed must be a non-empty list of column names")
        allowed = []
    elif len(set(allowed)) != len(allowed) or len({_fold(a) for a in allowed}) != len(allowed):
        probs.append("features.allowed has duplicates (names are compared ignoring case)")
    if text(target) and _fold(target) in {_fold(a) for a in allowed}:
        probs.append(f"target {target!r} is in features.allowed")
    if not isinstance(forbidden, list):
        probs.append("features.forbidden must be a list (may be empty)")
        forbidden = []
    fcols = []
    for i, f in enumerate(forbidden):
        f = _dict(f)
        if not text(f.get("column")):
            probs.append(f"forbidden[{i}].column blank or not a name")
        else:
            fcols.append(f["column"])
        if not text(f.get("reason")):
            probs.append(f"forbidden[{i}] has no reason")
    both = {_fold(a) for a in allowed} & {_fold(f) for f in fcols}
    if both:
        probs.append(f"columns both allowed and forbidden: {_short(both)}")
    return g.add(D_FEATURES, not probs, _join(probs, f"{len(allowed)} allowed, {len(fcols)} forbidden"))


def _proportions(split):
    """(dict of partition -> share, error)."""
    props = split.get("proportions")
    if not isinstance(props, dict) or set(props) != set(PARTITIONS):
        return None, f"split.proportions must have exactly {list(PARTITIONS)}"
    if not all(_num(props[p]) and props[p] > 0 for p in PARTITIONS):
        return None, "split.proportions must all be numbers > 0"
    total = sum(props[p] for p in PARTITIONS)
    if abs(total - 1.0) > 1e-9:
        return None, f"split.proportions sum to {total!r}, not 1"
    return props, None


def d_split(g, md):
    split = _dict(md.get("split"))
    kind = split.get("kind")
    probs = []
    if kind not in SPLIT_KINDS:
        probs.append(f"split.kind {kind!r} not in {list(SPLIT_KINDS)}")
    if not text(split.get("row_id_column")):
        probs.append("split.row_id_column blank")
    _, err = _proportions(split)
    if err:
        probs.append(err)
    tol = split.get("proportion_tolerance")
    if not (_num(tol) and 0 <= tol <= MAX_PROPORTION_TOLERANCE):
        probs.append(f"split.proportion_tolerance must be a number in [0, {MAX_PROPORTION_TOLERANCE}]")
    if split.get("row_id_column") != "row_id":
        probs.append("split.row_id_column must be 'row_id' (the artifact column name is fixed)")
    if split.get("time_order") not in (STRICT_ORDER, None):
        probs.append(f"split.time_order {split.get('time_order')!r} not allowed")
    if kind in TEMPORAL_KINDS:
        if not text(split.get("time_column")):
            probs.append(f"split.kind {kind} needs time_column")
        if split.get("time_order") != STRICT_ORDER:
            probs.append(f"split.kind {kind} needs time_order {STRICT_ORDER!r}")
    if kind in GROUPED_KINDS and not text(split.get("group_column")):
        probs.append(f"split.kind {kind} needs group_column")
    if split.get("test_use") != "final_evaluation_once":
        probs.append("split.test_use must be 'final_evaluation_once'")
    return g.add(D_SPLIT, not probs, _join(probs, f"split {kind}"))


def d_leakage(g, md):
    rules = md.get("leakage_rules")
    probs = []
    if not isinstance(rules, list) or not rules:
        rules = []
        probs.append("leakage_rules must be a non-empty list")
    ids, kinds = [], set()
    for i, r in enumerate(rules):
        r = _dict(r)
        if not text(r.get("id")):
            probs.append(f"leakage_rules[{i}].id blank")
        else:
            ids.append(r["id"])
        if r.get("kind") not in LEAKAGE_KINDS:
            probs.append(f"leakage_rules[{i}].kind {r.get('kind')!r} not in {list(LEAKAGE_KINDS)}")
        elif not text(r.get("statement")):
            probs.append(f"leakage_rules[{i}] ({r.get('kind')}) has no statement")
        else:
            kinds.add(r["kind"])
    dup = {i for i in ids if ids.count(i) > 1}
    if dup:
        probs.append(f"duplicate leakage rule ids {_short(dup)}")
    missing = [k for k in LEAKAGE_KINDS if k not in kinds]
    if missing:
        probs.append(f"leakage kinds not covered: {missing} (use statement 'not applicable: <why>' when one does not apply)")
    cmax = md.get("target_leak_abs_corr_max")
    if not (_num(cmax) and 0 < cmax <= MAX_LEAK_CORR):
        probs.append(f"target_leak_abs_corr_max must be a number in (0, {MAX_LEAK_CORR}]")
    if "duplicate_profiles" in md:
        exemption = _dict(md["duplicate_profiles"])
        if exemption.get("expected") is not True or not text(exemption.get("reason")):
            probs.append("omit duplicate_profiles or declare expected true with a reason")
    return g.add(D_LEAKAGE, not probs, _join(probs, f"{len(ids)} rules cover all five kinds"))


def d_confined(g, md):
    tuning = _dict(md.get("tuning"))
    probs = []
    if md.get("preprocessing_fit") != "train_only":
        probs.append(f"preprocessing_fit {md.get('preprocessing_fit')!r} != 'train_only'")
    if tuning.get("method") not in TUNING_METHODS:
        probs.append(f"tuning.method {tuning.get('method')!r} not in {list(TUNING_METHODS)}")
    if tuning.get("uses") != "train_and_validation_only":
        probs.append(f"tuning.uses {tuning.get('uses')!r} != 'train_and_validation_only'")
    return g.add(D_CONFINED, not probs, _join(probs, "preprocessing train_only; tuning train and validation only"))


def d_baseline(g, md):
    b = _dict(md.get("baseline"))
    probs = []
    if b.get("kind") not in BASELINE_KINDS:
        probs.append(f"baseline.kind {b.get('kind')!r} not in {list(BASELINE_KINDS)}")
    if b.get("kind") == "locked_rule" and not text(b.get("rule_id")):
        probs.append("baseline.kind locked_rule needs rule_id")
    if not text(b.get("description")):
        probs.append("baseline.description blank")
    return g.add(D_BASELINE, not probs, _join(probs, f"baseline {b.get('kind')}"))


def d_metrics(g, md):
    m = _dict(md.get("metrics"))
    probs = []
    primary = m.get("primary")
    if primary not in SUPPORTED_METRICS:
        probs.append(f"metrics.primary must be one of {list(SUPPORTED_METRICS)} (the gate recomputes it)")
    else:
        tkind = _dict(md.get("target")).get("kind")
        if tkind in TARGET_KINDS and tkind not in METRIC_TARGETS[primary]:
            probs.append(f"metrics.primary {primary} needs target.kind in {list(METRIC_TARGETS[primary])}, not {tkind!r}")
        bkind = _dict(md.get("baseline")).get("kind")
        if bkind in BASELINE_METRICS and primary not in BASELINE_METRICS[bkind]:
            probs.append(f"baseline {bkind} cannot be scored with {primary} (use {list(BASELINE_METRICS[bkind])})")
    if not isinstance(m.get("higher_is_better"), bool):
        probs.append("metrics.higher_is_better must be true or false")
    elif primary in METRIC_HIGHER and m["higher_is_better"] != METRIC_HIGHER[primary]:
        probs.append(f"metrics.higher_is_better must be {str(METRIC_HIGHER[primary]).lower()} for {primary}")
    if m.get("minimum_kind", "absolute") not in ("absolute", "relative"):
        probs.append("metrics.minimum_kind must be absolute or relative")
    if type(m.get("require_every_group_improvement", False)) is not bool:
        probs.append("require_every_group_improvement must be boolean")
    elif m.get("require_every_group_improvement") and not text(_dict(md.get("split")).get("group_column")):
        probs.append("every-group improvement needs split.group_column")
    mi = m.get("min_improvement_over_baseline")
    if not (_num(mi) and mi >= 0):
        probs.append("metrics.min_improvement_over_baseline must be a number >= 0")
    sec = m.get("secondary", [])
    if not isinstance(sec, list) or not all(text(s) for s in sec):
        probs.append("metrics.secondary must be a list of metric names")
    return g.add(D_METRICS, not probs, _join(probs, f"primary {m.get('primary')}"))


def d_repro(g, md):
    r = _dict(md.get("reproducibility"))
    probs = []
    cap = _max_tol(md)
    if not _int(r.get("seed")):
        probs.append("reproducibility.seed must be an integer")
    rt = r.get("recompute_tolerance")
    if rt is not None and not (_num(rt) and 0 < rt <= cap):
        probs.append(f"reproducibility.recompute_tolerance must be a number in (0, {cap}] when present")
    tol = r.get("rerun_tolerance")
    if not (_num(tol) and 0 <= tol <= cap):
        probs.append(f"reproducibility.rerun_tolerance must be a number in [0, {cap}]")
    return g.add(D_REPRO, not probs, _join(probs, f"seed {r.get('seed')}"))


def d_mode_a(g, mode, md):
    if mode != "A":
        return g.add(D_MODE_A, True, f"not applicable (Mode {mode})")
    probs = []
    for k in ("model_class", "fallback_when_no_lift"):
        if not text(md.get(k)):
            probs.append(f"{k} blank")
    cases = _dict(md.get("fixtures")).get("known_prediction_cases")
    if not isinstance(cases, list) or not cases or not all(text(c) for c in cases):
        probs.append("fixtures.known_prediction_cases must be a non-empty list of fixture ids")
    return g.add(D_MODE_A, not probs, _join(probs, "model_class, fallback and fixtures declared"))


def d_mode_b(g, mode, md, design=None):
    if mode != "B":
        return g.add(D_MODE_B, True, f"not applicable (Mode {mode})")
    do = _dict(md.get("decision_output"))
    path = do.get("path")
    probs = []
    if not text(path) or "\x00" in path or path != path.strip() or safe_rel(g.root, path) is None:
        probs.append("decision_output.path must be a project-relative path to the judged decision output")
    if md.get("builder") not in BUILDERS:
        probs.append(f"builder must be one of {list(BUILDERS)} (the one builder who runs the model in Mode B)")
    # item 6: G4b records every reconciled output as an input, which is where the guard's 'before' hash comes from
    outs = _dict(_dict(design).get("reconciliation")).get("outputs")
    names = {_dict(o).get("name") for o in outs} if isinstance(outs, list) else set()
    if do.get("reconciliation_output") not in names or not text(do.get("reconciliation_output")):
        probs.append("decision_output.reconciliation_output must name one of the design's reconciliation.outputs "
                     "(G4b hashes it before any model work)")
    return g.add(D_MODE_B, not probs, _join(probs, f"decision output {path}"))


def _guard(g, name, fn, *args):
    """Run one check; an unexpected exception becomes a FAIL of that check (never a crash, never a PASS)."""
    before = len(g.checks)
    try:
        fn(g, *args)
    except Exception as e:  # noqa: BLE001 - fail closed
        if not any(c["check"] == name for c in g.checks[before:]):
            g.add(name, False, f"internal error: {type(e).__name__}: {e}")


def impls_for(design, kind, name):
    """Only explicitly scoped comparisons may omit SQL."""
    if (_dict(_dict(design).get("tradeoffs")).get("mode") == "net_benefit"
            and (kind, name) in (("outputs", "tradeoff_result"), ("fixtures", "F-TR-R"))):
        return BUILDERS
    exp = _dict(_dict(design).get("experiment"))
    only = _dict(exp.get("r_only")).get(kind)
    if exp.get("mode") == "randomized" and isinstance(only, list) and name in only:
        return BUILDERS
    md = _dict(_dict(design).get("ml_design"))
    items = _dict(md.get("model_only")).get(kind)
    if (_dict(md.get("model_decision")).get("mode") == "A"
            and isinstance(items, list) and name in items):
        return BUILDERS
    return PP.IMPLEMENTATIONS


def d_uncertainty(g, md):
    u = _dict(md.get("uncertainty"))
    grouped = _dict(md.get("split")).get("kind") in GROUPED_KINDS
    ok = (u.get("method") == "paired_bootstrap" and u.get("statistic") == "improvement_over_baseline"
          and u.get("unit") in (("group",) if grouped else ("row", "group"))
          and _num(u.get("level")) and .80 <= u["level"] <= .99
          and _int(u.get("replicates")) and 200 <= u["replicates"] <= 10000 and _int(u.get("seed"))
          and u.get("use") in ("report_only", "required_for_lift")
          and type(u.get("require_lower_bound_gt_zero", False)) is bool)
    g.add(D_UNCERTAINTY, ok, f"{DESIGN_REL}: lock paired_bootstrap improvement_over_baseline, row or group "
          "(group for grouped splits), level .80-.99, 200-10000 replicates, integer seed and lift use")


def d_identification(g, md, design, allowed=None):
    from gates.stage_gates import _valid_causal_design
    ident = _dict(md.get("identification"))
    if allowed is None:
        locked = PP.document(g.root, LOCKED_REL)
        allowed = _dict(_dict(locked.get("methodology")).get("analytical_target")).get("allowed_claim_types")
    claim = ident.get("claim_type")
    assumptions = ident.get("assumptions")
    ok = (claim in ("descriptive", "associational", "predictive", "causal")
          and isinstance(allowed, list) and claim in allowed and text(ident.get("statement"))
          and isinstance(assumptions, list) and assumptions
          and all(text(_dict(a).get(k)) for a in assumptions for k in ("id", "text", "if_wrong", "check"))
          and not _dups([a["id"] for a in assumptions]))
    if claim == "causal":
        rule_id = ident.get("causal_rule")
        ok = ok and text(rule_id) and any(_dict(r).get("id") == rule_id and _valid_causal_design(r)
                                          for r in design.get("judgment_rules") or [])
    g.add(D_IDENTIFICATION, ok, f"{DESIGN_REL}: declare an allowed claim, complete unique assumptions "
          "and a valid causal judgment rule for causal claims")


def d_model_only(g, mode, md, design):
    from gates.design_inputs import design_inputs, design_interval_methods
    model = md.get("model_only")
    if mode == "B":
        return g.add(D_MODEL_ONLY, model in (None, {}), f"{DESIGN_REL}: omit model_only for supplementary models")
    model = _dict(model)
    errors = []
    scores = model.get("score_fields")
    decision = _dict(_dict(design.get("owner_holds")).get("decision_output"))
    actions = {decision.get("final_action_field"), *(decision.get("rule_action_fields") or []),
               *(_dict(x).get("action_column") for x in design.get("design_choices") or [])}
    if (not isinstance(scores, list) or not scores or any(not text(k) or k in actions or
            re.search(r"(?:^|[_.-])(?:action|decision|hold)(?:$|[_.-])", k, re.I) for k in scores)):
        errors.append("declare score_fields excluding action fields")
        scores = []
    for kind, rows, key in (("outputs", _dict(design.get("reconciliation")).get("outputs"), "name"),
                            ("fixtures", design.get("fixtures"), "id")):
        names = model.get(kind)
        by_name = {_dict(row).get(key): row for row in rows or []}
        if (not isinstance(names, list) or not names or not all(text(n) for n in names)
                or not set(names) < set(by_name) or _dups(names)):
            errors.append(f"{kind} must resolve and leave a three-way comparison")
            continue
        if kind == "fixtures" and set(names) != set(_dict(md.get("fixtures")).get("known_prediction_cases") or []):
            errors.append("match known_prediction_cases to model_only.fixtures")
        for name in names:
            row = by_name[name]
            tol = row.get("tolerance") or {}
            width = tol.get("absolute_tolerance", 0)
            fields = tol.get("fields", [])
            if (not isinstance(fields, list) or not set(fields) <= set(scores)
                    or set(fields).intersection(row.get("keys") or []) or tol.get("relative_tolerance", 0) != 0
                    or not _num(width) or not 0 <= width <= _max_tol(md)
                    or (width and (not fields or not text(tol.get("rounding_reason"))))):
                errors.append(f"{name}: limit absolute rounding to non-key scores <= {_max_tol(md)}, zero relative")
    for kind, allowed in (("decision_inputs", design_inputs(design) or []),
                          ("interval_methods", [i for i, _ in design_interval_methods(design) or []])):
        names = model.get(kind, [])
        if not isinstance(names, list) or any(not text(n) or n not in allowed for n in names):
            errors.append(f"resolve model_only.{kind} against design")
    g.add(D_MODEL_ONLY, not errors, f"{DESIGN_REL}: " + _join(errors, "model-only comparisons bounded"))


def design_checks(g, ml_mode, design, allowed=None):
    """G3 checks. `design` is the parsed artifacts/stage3_grok_design.json object (or None if it did not load)."""
    mode = normalise_mode(ml_mode)
    if mode is INVALID:
        g.add(D_MODE, False, f"ml_mode {ml_mode!r} is not 'None', 'A' or 'B'")
        return g
    if mode is None:
        check_mode_none(g, design)
        return g
    raw = design.get("ml_design") if isinstance(design, dict) else None
    start = len(g.checks)
    _guard(g, D_DECLARED, d_declared, design, raw)
    md = _dict(raw)
    for name, fn, args in ((D_DECISION, d_decision, (mode, md)), (D_TARGET, d_target, (md,)),
                           (D_FEATURES, d_features, (md,)), (D_SPLIT, d_split, (md,)), (D_LEAKAGE, d_leakage, (md,)),
                           (D_CONFINED, d_confined, (md,)), (D_BASELINE, d_baseline, (md,)),
                           (D_METRICS, d_metrics, (md,)), (D_REPRO, d_repro, (md,)), (D_MODE_A, d_mode_a, (mode, md)),
                           (D_MODE_B, d_mode_b, (mode, md, design)), (D_UNCERTAINTY, d_uncertainty, (md,)),
                           (D_IDENTIFICATION, d_identification, (md, design, allowed)),
                           (D_MODEL_ONLY, d_model_only, (mode, md, design))):
        _guard(g, name, fn, *args)
    for row in g.checks[start:]:
        if row["result"] != PASS:
            row["detail"] += f". Correct {DESIGN_REL} before review and lock."
    return g


# ----------------------------------------------------------------------------------------------- Stage 4 loading

def _ref_full(root, ref):
    """(full path, error) for a {path, sha256} reference; the path must stay inside root."""
    if not isinstance(ref, dict):
        return None, "reference missing"
    rel = ref.get("path")
    if not text(rel):
        return None, "reference has no path"
    if "\x00" in rel:
        return None, "unsafe path (null byte)"
    full = safe_rel(root, rel)
    if full is None:
        return None, f"unsafe path {rel!r}"
    if not os.path.isfile(full):
        return None, f"{rel}: missing file"
    return full, None


def _receipt_refs(receipt, mode):
    """[(label, ref, required)] for every file the receipt references by hash."""
    rerun = _dict(receipt.get("rerun"))
    refs = [("split_manifest", receipt.get("split_manifest"), True),
            ("usage_log", receipt.get("usage_log"), True),
            ("modeling_frame", receipt.get("modeling_frame"), True),
            ("metrics", receipt.get("metrics"), True),
            ("rerun.metrics", rerun.get("metrics"), True),
            ("rerun.predictions", rerun.get("predictions"), True)]
    refs.extend((k, receipt.get(k), True) for k in NEW_EVIDENCE)
    refs.extend((k, receipt[k], True) for k in OPTIONAL_EVIDENCE if k in receipt)
    refs.append(("predictions", receipt.get("predictions"), True))
    return refs


class _Run:
    """Everything one builder's Stage 4 checks read, loaded once. Each item is a value or None plus an error text.
    RV-14: each referenced file is read once; the hash recorded and compared is the hash of exactly the bytes parsed."""

    def __init__(self, g, mode, design, builder, evidence=None, replay=None):
        self.g, self.root, self.mode, self.builder = g, g.root, mode, builder
        self.dir = f"{ML_DIR}/{builder}"
        self.receipt_rel = f"{self.dir}/{RECEIPT_NAME}"
        self.err, self.sha, self.empty = {}, {}, set()
        self.ident, self.paths = {}, {}          # MF-1: (st_dev, st_ino) and path of every evidence file read
        self.design_in = design
        self._sc = None
        self._headers = {}
        raw = design.get("ml_design") if isinstance(design, dict) else None
        self.md = raw if isinstance(raw, dict) else None
        if self.md is None:
            self.err["md"] = "ml_design missing or not an object in the design"
        if evidence is not None:
            self.receipt = evidence
            self.metrics, self.rerun = evidence["metrics"], replay["metrics"]
            self.uncertainty = evidence["uncertainty"]
            for attr, key, columns in (
                    ("manifest", "split_manifest", MANIFEST_COLS), ("usage", "usage_log", USAGE_COLS),
                    ("frame", "modeling_frame", ("row_id",)), ("predictions", "predictions", PRED_COLS),
                    ("draws", "uncertainty_draws", ("replicate", "improvement")),
                    ("rerun_pred", "predictions", PRED_COLS)):
                source = replay if attr == "rerun_pred" else evidence
                rows, header, err = parse_csv(source[key].encode())
                if err or not set(columns) <= set(header):
                    raise ValueError(f"{key}: {err or 'missing columns'}")
                setattr(self, attr, rows)
                if attr == "frame":
                    self.frame_header = header
            return
        self.receipt = self._load_receipt()
        self.lock, lerr, _ = _snap_json(g, LOCK_REL)           # MF-7: one read per gate run, shared by both builders
        if lerr:
            self.err["lock"] = f"{LOCK_REL}: {lerr} (the Stage 3 technical lock is required)"
        self.manifest = self._csv("split_manifest", MANIFEST_COLS)
        self.usage = self._csv("usage_log", USAGE_COLS)
        self.frame = self._csv("modeling_frame", ("row_id",))
        self.frame_header = self._headers.get("modeling_frame")
        self.metrics = self._json("metrics", lambda r: r.get("metrics"))
        self.rerun = self._json("rerun", lambda r: _dict(r.get("rerun")).get("metrics"))
        self.predictions = self._csv("predictions", PRED_COLS)
        self.provenance = self._json("ml_provenance", lambda r: r.get("ml_provenance"))
        self.uncertainty = self._json("uncertainty", lambda r: r.get("uncertainty"))
        self.draws = self._csv("uncertainty_draws", ("replicate", "improvement"))
        self.rerun_pred = self._csv("rerun_predictions", PRED_COLS)
        for key in OPTIONAL_EVIDENCE:
            if key in (self.receipt or {}):
                self._read(key, lambda r: r[key])

    def _load_receipt(self):
        rel = self.receipt_rel
        _, err = _evidence_path(self.root, rel, self.dir)
        if err:
            self.err["receipt"] = f"{rel}: {err}"
            return None
        snap = _snap(self.g, rel)
        if snap["err"]:
            self.err["receipt"] = f"{rel}: {snap['err']}"
            return None
        data, st = snap["data"], snap["stat"]
        if st.st_nlink != 1:
            self.err["receipt"] = f"{rel}: {st.st_nlink} hard links (evidence must be a single-link file)"
            return None
        self.ident["receipt"] = (st.st_dev, st.st_ino)
        obj, perr = parse_json(data)
        if perr is None and not isinstance(obj, dict):
            perr = "not a JSON object"
        if perr:
            self.err["receipt"] = f"{rel}: {perr}"
            return None
        return obj

    def pinned(self, rel):
        """sha256 the Stage 3 lock recorded for `rel` (lowercase hex), or None."""
        subs = self.lock.get("subjects") if isinstance(self.lock, dict) else None
        for sub in subs if isinstance(subs, list) else []:
            if isinstance(sub, dict) and sub.get("path") == rel and isinstance(sub.get("sha256"), str):
                return sub["sha256"].lower()
        return None

    def _read(self, key, pick):
        """The bytes of one referenced file, read once and hashed (the input record uses this same hash)."""
        if self.receipt is None:
            self.err[key] = "receipt not loaded"
            return None
        ref = pick(self.receipt)
        if not isinstance(ref, dict):
            self.err[key] = f"{key}: reference missing"
            return None
        _, err = _evidence_path(self.root, ref.get("path"), self.dir)
        if err:
            self.err[key] = f"{key}: {err}"
            return None
        snap = _snap(self.g, ref["path"])
        if snap["err"]:
            self.err[key] = f"{key}: {snap['err']}"
            return None
        data, st = snap["data"], snap["stat"]
        if st.st_nlink != 1:
            self.err[key] = f"{key}: {ref['path']} has {st.st_nlink} hard links (evidence must be a single-link file)"
            return None
        self.ident[key], self.paths[key] = (st.st_dev, st.st_ino), ref["path"]
        self.sha[key] = snap["sha"]
        if not data:
            self.empty.add(key)
            self.err[key] = f"{key}: empty file"
            return None
        return data

    def _csv(self, key, cols):
        data = self._read(key, (lambda r: _dict(r.get("rerun")).get("predictions")) if key == "rerun_predictions"
                          else (lambda r: r.get(key)))
        if data is None:
            return None
        rows, header, err = parse_csv(data)
        if err is None:
            miss = [c for c in cols if c not in header]
            if miss:
                err = f"missing columns {miss}"
        if err:
            self.err[key] = f"{key}: {err}"
            return None
        self._headers[key] = header
        return rows

    def _json(self, key, pick):
        data = self._read(key, pick)
        if data is None:
            return None
        obj, err = parse_json(data)
        if err is None and not isinstance(obj, dict):
            err = "not a JSON object"
        if err:
            self.err[key] = f"{key}: {err}"
            return None
        return obj

    def missing(self, *keys):
        """Detail text for the inputs among `keys` that did not load, or None when all loaded."""
        errs = []
        for k in keys:
            err_key, attr = self.ITEMS[k]
            if getattr(self, attr) is None:     # never use an item that did not load, whatever the error map says
                errs.append(self.err.get(err_key, f"{err_key}: not loaded"))
        return "; ".join(errs) if errs else None

    # check-facing name -> (error key used while loading, attribute holding the loaded value)
    ITEMS = {"md": ("md", "md"), "receipt": ("receipt", "receipt"), "manifest": ("split_manifest", "manifest"),
             "usage": ("usage_log", "usage"), "frame": ("modeling_frame", "frame"), "metrics": ("metrics", "metrics"),
             "rerun": ("rerun", "rerun"), "predictions": ("predictions", "predictions"),
             "rerun_pred": ("rerun_predictions", "rerun_pred")}

    # derived views (callers check missing() first)
    def partitions(self):
        return {r["row_id"]: r["partition"] for r in self.manifest}

    def ids_in(self, partition):
        return {r["row_id"] for r in self.manifest if r["partition"] == partition}

    def split(self):
        return _dict(self.md.get("split"))

    def target(self):
        return _dict(self.md.get("target")).get("column")


# ----------------------------------------------------------------------------------------------- Stage 4 checks

def r_receipt(g, c):
    from gates import techlock
    miss = c.missing("receipt")
    if miss:
        return g.add(R_RECEIPT, False, miss)
    r = c.receipt
    probs = []
    # MF-7: the design and locked design are each read once; the pins, design_ref and parsed rules use those bytes
    dobj, derr, dsha = _snap_json(g, DESIGN_REL)
    lobj, lerr, lsha = _snap_json(g, LOCKED_REL)
    snap_sha = {DESIGN_REL: dsha, LOCKED_REL: lsha}
    dref = r.get("design_ref")
    if derr:
        probs.append(f"{DESIGN_REL}: {derr}")
    elif dobj != c.design_in:
        probs.append("the design the checks judged is not the design file's current bytes")
    if not isinstance(dref, dict) or dref.get("path") != DESIGN_REL:
        probs.append(f"design_ref must reference {DESIGN_REL}")
    elif dsha is None or str(dref.get("sha256", "")).lower() != dsha:
        probs.append("design_ref sha256 is not the design's current hash")
    if lerr:
        probs.append(f"{LOCKED_REL}: {lerr}")
    elif normalise_mode(lobj.get("ml_mode")) != c.mode:
        probs.append(f"{LOCKED_REL} ml_mode {lobj.get('ml_mode')!r} != the ml_mode the checks ran under {c.mode!r}")
    # RV-01: the design the run is judged against is the one the Stage 3 technical lock pinned, not whatever is on disk now
    if c.lock is None:
        probs.append(c.err["lock"])
    else:
        if c.lock.get("tool") != "gates.techlock" or c.lock.get("actor") != techlock.ACTOR or str(c.lock.get("stage")) != "3":
            probs.append(f"{LOCK_REL} is not a Parent technical lock for stage 3")
        for rel in (DESIGN_REL, LOCKED_REL):
            pin = c.pinned(rel)
            if not pin:
                probs.append(f"{rel} is not bound by the Stage 3 technical lock")
            elif snap_sha[rel] != pin:
                probs.append(f"{rel} changed after the Stage 3 lock (locked hash {pin[:12]})")
            elif rel == DESIGN_REL and isinstance(dref, dict) and str(dref.get("sha256", "")).lower() != pin:
                probs.append("design_ref is not the locked design hash")
    if r.get("ml_mode") != c.mode:
        probs.append(f"receipt ml_mode {r.get('ml_mode')!r} != locked ml_mode {c.mode!r}")
    if r.get("builder") != c.builder:
        probs.append(f"receipt builder {r.get('builder')!r} != folder {c.builder!r}")
    for label, ref, required in _receipt_refs(r, c.mode):
        key = RECEIPT_KEYS[label]
        if ref is None:
            if required:
                probs.append(f"{label}: reference missing")
            continue
        _, err = _evidence_path(c.root, ref.get("path") if isinstance(ref, dict) else None, c.dir)
        if err:
            probs.append(f"{label}: {err}")
            continue
        sha = c.sha.get(key)
        if sha is None and key in c.err:
            probs.append(f"{label}: {c.err[key]}")
            continue
        if sha is None or key in c.empty or str(ref.get("sha256", "")).lower() != sha:
            probs.append(f"{label}: sha256 not current (stale, malformed or empty file)")
    # MF-1: every evidence file is a distinct file (main and rerun evidence never alias each other or the receipt)
    seen = {}
    for key, ident in c.ident.items():
        if ident in seen:
            probs.append(f"{key} and {seen[ident]} are the same file (each piece of evidence must be its own file)")
        else:
            seen[ident] = key
    return g.add(R_RECEIPT, not probs, _join(probs, "design is the locked design; every referenced file current"))


def r_split(g, c):
    miss = c.missing("md", "manifest", "frame")
    if miss:
        return g.add(R_SPLIT, False, miss)
    split = c.split()
    props, perr = _proportions(split)
    tol = split.get("proportion_tolerance")
    probs = [perr] if perr else []
    if not (_num(tol) and tol >= 0):
        probs.append("design proportion_tolerance unusable")
    ids = [r["row_id"] for r in c.manifest]
    if any(not i for i in ids):
        probs.append("manifest has blank row_id")
    dup = _dups(ids)
    if dup:
        probs.append(f"manifest row_ids repeated: {_short(dup)}")
    bad = {r["partition"] for r in c.manifest if r["partition"] not in PARTITIONS}
    if bad:
        probs.append(f"invalid partition values {_short(bad)}")
    fids = [r["row_id"] for r in c.frame]
    fdup = _dups(fids)
    if fdup:
        probs.append(f"modeling frame row_ids repeated: {_short(fdup)}")
    if set(fids) - set(ids):
        probs.append(f"frame rows not in manifest: {_short(set(fids) - set(ids))}")
    if set(ids) - set(fids):
        probs.append(f"manifest row_ids not in the modeling frame: {_short(set(ids) - set(fids))}")
    if not ids:
        probs.append("manifest has no rows")
    shares = {}
    if ids and props and not probs:
        for p in PARTITIONS:
            shares[p] = sum(1 for r in c.manifest if r["partition"] == p) / len(ids)
            if abs(shares[p] - props[p]) > tol + SHARE_EPS:
                probs.append(f"{p} share {shares[p]:.4f} vs design {props[p]} (tolerance {tol})")
    detail = ", ".join(f"{p} {shares[p]:.3f}" for p in shares)
    return g.add(R_SPLIT, not probs, _join(probs, f"{len(ids)} rows; {detail}"))


def _frame_agrees(c, col, manifest_col, label):
    """Problems when the modeling frame does not carry the design's time/group column or disagrees with the manifest."""
    if not text(col):
        return [f"design split.{label} unusable"]
    if col not in c.frame_header:
        return [f"modeling frame has no {label} column {col!r} (the manifest values cannot be cross-checked)"]
    by_id = {r["row_id"]: r[col] for r in c.frame}
    bad = [r["row_id"] for r in c.manifest if r["row_id"] in by_id and by_id[r["row_id"]].strip() != r[manifest_col].strip()]
    return [f"manifest {manifest_col} differs from frame column {col!r} for rows {_short(bad)}"] if bad else []


def r_time(g, c):
    miss = c.missing("md")
    if miss:
        return g.add(R_TIME, False, miss)
    split = c.split()
    kind = split.get("kind")
    if kind not in SPLIT_KINDS:
        return g.add(R_TIME, False, f"design split.kind {kind!r} invalid")
    if kind not in TEMPORAL_KINDS:
        return g.add(R_TIME, True, f"not applicable (split kind {kind})")
    miss = c.missing("manifest", "frame")
    if miss:
        return g.add(R_TIME, False, miss)
    tcol = split.get("time_column")
    probs = _frame_agrees(c, tcol, "time_value", "time_column")
    times = {p: [] for p in PARTITIONS}
    for r in c.manifest:
        d = _iso_date(r["time_value"])
        if d is None:
            probs.append(f"{r['row_id']}: time_value {r['time_value']!r} missing or not an ISO date")
        elif r["partition"] in times:
            times[r["partition"]].append(d)
    if probs:
        return g.add(R_TIME, False, "; ".join(probs[:5]) + (f" (+{len(probs) - 5} more)" if len(probs) > 5 else ""))
    empty = [p for p in PARTITIONS if not times[p]]
    if empty:
        return g.add(R_TIME, False, f"no dated rows in {empty}")
    tr_max, va_min, va_max, te_min = max(times["train"]), min(times["validation"]), max(times["validation"]), \
        min(times["test"])
    for a_name, a, b_name, b in [("train max", tr_max, "validation min", va_min), ("validation max", va_max, "test min", te_min)]:
        if a >= b:                                   # design check 5 forces the strict order for temporal kinds
            probs.append(f"{a_name} {a} not before {b_name} {b}")
    return g.add(R_TIME, not probs, _join(probs, f"train <= {tr_max} < validation {va_min}..{va_max} < test {te_min}"))


def r_group(g, c):
    miss = c.missing("md")
    if miss:
        return g.add(R_GROUP, False, miss)
    kind = c.split().get("kind")
    if kind not in SPLIT_KINDS:
        return g.add(R_GROUP, False, f"design split.kind {kind!r} invalid")
    if kind not in GROUPED_KINDS:
        return g.add(R_GROUP, True, f"not applicable (split kind {kind})")
    miss = c.missing("manifest", "frame")
    if miss:
        return g.add(R_GROUP, False, miss)
    probs = _frame_agrees(c, c.split().get("group_column"), "group_id", "group_column")
    blank = [r["row_id"] for r in c.manifest if not r["group_id"]]
    if blank:
        probs.append(f"group_id missing for rows {_short(blank)}")
    seen, spellings = {}, {}
    for r in c.manifest:
        key = _fold(r["group_id"])
        seen.setdefault(key, set()).add(r["partition"])
        spellings.setdefault(key, set()).add(r["group_id"])
    probs += [f"group {k} spelled {sorted(v)} (ids differ only by case)" for k, v in sorted(spellings.items()) if len(v) > 1]
    probs += [f"group {k} in {sorted(v)}" for k, v in sorted(seen.items()) if len(v) > 1]
    return g.add(R_GROUP, not probs, _join(probs, f"{len(seen)} groups, each in one partition"))


def r_usage(g, c):
    miss = c.missing("md", "receipt", "manifest", "usage")
    if miss:
        return g.add(R_USAGE, False, miss)
    part = c.partitions()
    helper = _dict(c.receipt.get("usage_helper"))
    shipped = _dict(g.extra.get("ml_usage_helper")).get("sha256") or helper_sha()
    if shipped is None:
        return g.add(R_USAGE, False, f"shipped usage helper {HELPER_REL} missing")
    if helper.get("path") != HELPER_REL or str(helper.get("sha256", "")).lower() != shipped:
        return g.add(R_USAGE, False, f"receipt usage_helper must reference {HELPER_REL} at its shipped hash "
                     "(the usage log is written only by the shared helper)")
    method = _dict(c.md.get("tuning")).get("method")
    if method not in TUNING_PARTITIONS:
        return g.add(R_USAGE, False, f"design tuning.method {method!r} unusable")
    allowed = dict(STEP_PARTITIONS)
    allowed["tuning"] = TUNING_PARTITIONS[method]              # the locked method decides which rows tuning may read
    rec = {"path": HELPER_REL, "sha256": shipped}            # SF-1: the helper digest is gate evidence
    g.extra["ml_usage_helper"] = rec
    probs, by_kind, step_kinds, step_seqs, seen = [], {}, {}, {}, set()
    by_step, last_seq, order_flagged = {}, None, False
    for i, u in enumerate(c.usage, start=2):
        kind, rid, sid = u["step_kind"], u["row_id"], u["step_id"]
        if kind not in allowed:
            probs.append(f"line {i}: unknown step_kind {kind!r}")
            continue
        if not sid:
            probs.append(f"line {i}: blank step_id")
        try:
            seq = int(u["seq"])
            if seq < 0:
                raise ValueError
        except ValueError:
            probs.append(f"line {i}: seq {u['seq']!r} is not a non-negative integer")
            seq = None
        step_kinds.setdefault(sid, set()).add(kind)
        step_seqs.setdefault(sid, set()).add(seq)
        by_step.setdefault(sid, set()).add(rid)
        if seq is not None:
            if last_seq is not None and seq < last_seq and not order_flagged:
                probs.append(f"line {i}: seq {seq} after seq {last_seq} (the helper writes steps in increasing seq order)")
                order_flagged = True
            last_seq = seq if last_seq is None else max(last_seq, seq)
        if (sid, rid) in seen:
            probs.append(f"line {i}: step {sid} lists row {rid} twice")
        seen.add((sid, rid))
        by_kind.setdefault(kind, set()).add(rid)
        if rid not in part:
            probs.append(f"line {i}: row {rid!r} not in the manifest")
        elif part[rid] not in allowed[kind]:
            probs.append(f"line {i}: {kind} step {sid} used {part[rid]} row {rid}"
                         + (" (design tuning.method none: no tuning step allowed)" if kind == "tuning" and not allowed[kind] else ""))
    probs += [f"step {sid} has several step_kinds {sorted(k)}" for sid, k in sorted(step_kinds.items()) if len(k) > 1]
    probs += [f"step {sid} has several seq values" for sid, q in sorted(step_seqs.items()) if len(q) > 1]
    if not c.usage:
        probs.append("usage log has no rows")
    train, valid = c.ids_in("train"), c.ids_in("validation")
    # SF-2: one step per seq number; full-coverage steps each cover their whole partition; a declared tuning method tunes
    owners = {}
    for sid, qs in step_seqs.items():
        for q in qs:
            if q is not None:
                owners.setdefault(q, set()).add(sid)
    probs += [f"seq {q} is shared by steps {sorted(v)}" for q, v in sorted(owners.items()) if len(v) > 1]
    parts = {"train": train, "validation": valid}
    for sid, kinds in sorted(step_kinds.items()):
        for kind in kinds:
            if kind in FULL_COVERAGE_STEPS and by_step.get(sid, set()) != parts[FULL_COVERAGE_STEPS[kind]]:
                probs.append(f"{kind} step {sid} does not cover exactly the {FULL_COVERAGE_STEPS[kind]} partition")
    if method != "none" and "tuning" not in by_kind:
        probs.append(f"design tuning.method {method} but no tuning step logged")
    if "model_fit" not in by_kind:
        probs.append("no model_fit step logged")
    elif by_kind["model_fit"] != train:
        probs.append(f"model_fit rows are not exactly the train partition (missing {len(train - by_kind['model_fit'])}, "
                     f"extra {len(by_kind['model_fit'] - train)})")
    for kind in ("preprocess_fit", "feature_select"):
        if kind in by_kind and by_kind[kind] != train:
            probs.append(f"{kind} rows are not exactly the train partition")
    if by_kind.get("validation_eval") != valid:
        probs.append("validation_eval must cover exactly the validation partition")
    # the final test evaluation is the last thing that happens: nothing is fit, tuned or selected at or after it
    test_seqs = {q for sid, k in step_kinds.items() if "final_test_eval" in k for q in step_seqs[sid] if q is not None}
    other = {q for sid, k in step_kinds.items() if "final_test_eval" not in k for q in step_seqs[sid] if q is not None}
    if test_seqs and other and max(other) >= min(test_seqs):
        probs.append(f"a step runs at or after the final test evaluation (seq {max(other)} >= {min(test_seqs)})")
    shown = probs[:6] + ([f"(+{len(probs) - 6} more)"] if len(probs) > 6 else [])
    return g.add(R_USAGE, not probs, _join(shown, f"{len(c.usage)} usage rows within partition rules, fit steps cover the train partition"))


def r_test_once(g, c):
    miss = c.missing("manifest", "usage")
    if miss:
        return g.add(R_TEST_ONCE, False, miss)
    steps = {}
    for u in c.usage:
        if u["step_kind"] == "final_test_eval":
            steps.setdefault(u["step_id"], []).append(u["row_id"])
    if len(steps) != 1:
        return g.add(R_TEST_ONCE, False, f"{len(steps)} distinct final_test_eval step_ids ({_short(steps)}); need exactly 1")
    (sid, lines), = steps.items()
    rows, test = set(lines), c.ids_in("test")
    probs = []
    if len(lines) != len(rows):
        probs.append(f"{sid} lists test rows more than once ({_short(_dups(lines))}): the test set was evaluated twice")
    if not test:
        probs.append("manifest has no test rows")
    if test - rows:
        probs.append(f"{sid} misses test rows {_short(test - rows)}")
    if rows - test:
        probs.append(f"{sid} touches non-test rows {_short(rows - test)}")
    return g.add(R_TEST_ONCE, not probs, _join(probs, f"{sid} evaluated the {len(test)} test rows once"))


def r_features(g, c):
    miss = c.missing("md", "receipt", "frame")
    if miss:
        return g.add(R_FEATURES, False, miss)
    feats = _dict(c.md.get("features"))
    allowed = {_fold(a) for a in feats.get("allowed") or [] if text(a)} if isinstance(feats.get("allowed"), list) else set()
    forbidden = {_fold(_dict(f).get("column")) for f in feats.get("forbidden") or [] if text(_dict(f).get("column"))} \
        if isinstance(feats.get("forbidden"), list) else set()
    target = c.target()
    fl = c.receipt.get("feature_list")
    probs = []
    if not isinstance(fl, list) or not fl or not all(text(f) for f in fl):
        return g.add(R_FEATURES, False, "receipt feature_list must be a non-empty list of column names")
    if len({_fold(f) for f in fl}) != len(fl):
        probs.append("feature_list has duplicates")
    if not allowed:
        probs.append("design features.allowed unusable")
    exact = {a for a in feats.get("allowed") or [] if text(a)} if isinstance(feats.get("allowed"), list) else set()
    if set(fl) - exact:                      # SF-3: R column names are case-sensitive, so the spelling must match
        probs.append(f"not in the allowed list (exact spelling): {_short(set(fl) - exact)}")
    if {_fold(f) for f in fl} & forbidden:
        probs.append(f"forbidden features used: {_short({f for f in fl if _fold(f) in forbidden})}")
    if not text(target):
        probs.append("design target.column unusable")
    elif _fold(target) in {_fold(f) for f in fl}:
        probs.append(f"target {target!r} is in feature_list")
    if text(target) and target not in c.frame_header:
        probs.append(f"modeling frame has no target column {target!r}")
    split = c.split()
    exempt = {x for x in (split.get("time_column"), split.get("group_column")) if text(x)} - set(fl)
    frame_feats = set(c.frame_header) - {"row_id", target} - exempt
    if frame_feats != set(fl):
        probs.append(f"frame feature columns {_short(frame_feats)} != feature_list {_short(fl)}")
    return g.add(R_FEATURES, not probs, _join(probs, f"{len(fl)} features within design"))


def pearson(xs, ys):
    """Pearson correlation of two equal-length float lists, or None when undefined (fewer than 3 rows or no variance).
    Raises OverflowError when the values are too large to square (callers treat that as 'not computable')."""
    n = len(xs)
    if n < 3 or n != len(ys):
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    dx, dy = [x - mx for x in xs], [y - my for y in ys]
    sxx, syy = sum(d * d for d in dx), sum(d * d for d in dy)
    if not (math.isfinite(sxx) and math.isfinite(syy)):
        raise OverflowError("values too large")
    if sxx <= 0 or syy <= 0:
        return None
    return sum(a * b for a, b in zip(dx, dy)) / math.sqrt(sxx * syy)


def _ranks(vals):
    """Average ranks (ties share the mean rank)."""
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    ranks, i = [0.0] * len(vals), 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(xs, ys):
    return pearson(_ranks(xs), _ranks(ys)) if len(xs) == len(ys) and len(xs) >= 3 else None


def _target_check(frame, target, kind, primary=None):
    """(numeric target values, problem) after validating the WHOLE target column, every partition (MF-8). No cell may be
    blank, NA or non-finite; a binary target has exactly two classes and, for auc, log_loss and brier, is 0/1."""
    cells = [r[target] for r in frame]
    bad = [frame[i]["row_id"] for i, v in enumerate(cells) if _missing_cell(v)]
    if bad:
        return None, f"target has blank, NA or non-finite cells (rows {_short(bad)})"
    if kind == "binary":
        classes = sorted({_norm_class(v) for v in cells}, key=str)
        if len(classes) != 2:
            return None, f"binary target has {len(classes)} distinct values (need exactly 2)"
        if primary in PROB_METRICS:
            off = [frame[i]["row_id"] for i, v in enumerate(cells) if _decimal(v) not in (decimal.Decimal(0), decimal.Decimal(1))]
            if off:
                return None, f"{primary} needs a 0/1 target in every partition (rows {_short(off)})"
        index = {k: float(i) for i, k in enumerate(classes)}
        return [index[_norm_class(v)] for v in cells], None
    vals = [_float(v) for v in cells]
    bad = [frame[i]["row_id"] for i, v in enumerate(vals) if v is None]
    if bad:
        return None, f"target has blank or non-numeric cells (rows {_short(bad)}); the leakage screen needs a complete target"
    return vals, None


def _target_numeric(frame, target, kind):
    return _target_check(frame, target, kind)


def r_leak(g, c):
    miss = c.missing("md", "frame", "manifest")
    if miss:
        return g.add(R_LEAK, False, miss)
    target, cmax = c.target(), c.md.get("target_leak_abs_corr_max")
    kind = _dict(c.md.get("target")).get("kind")
    if not text(target) or target not in c.frame_header:
        return g.add(R_LEAK, False, f"target column {target!r} not in the modeling frame")
    if not (_num(cmax) and 0 < cmax <= MAX_LEAK_CORR):
        return g.add(R_LEAK, False, "design target_leak_abs_corr_max unusable")
    if not c.frame:
        return g.add(R_LEAK, False, "modeling frame has no rows")
    fl = c.receipt.get("feature_list") if isinstance(c.receipt, dict) else None
    exempt = {x for x in (c.split().get("time_column"), c.split().get("group_column")) if text(x)} - set(fl or [])
    feats = [h for h in c.frame_header if h not in ("row_id", target) and h not in exempt]
    tnum, perr = _target_check(c.frame, target, kind, _dict(c.md.get("metrics")).get("primary"))
    probs, notes = ([perr] if perr else []), []
    tvals = [_norm_cell(r[target]) for r in c.frame]
    for f in feats:
        cells = [r[f] for r in c.frame]
        normed = [_norm_cell(v) for v in cells]
        same = sum(1 for v, t in zip(normed, tvals) if v == t)
        if same == len(cells):
            probs.append(f"feature {f} is identical to the target")
            continue
        # a target copy with a few corrupted cells (outliers) still equals the target. SF-4: a constant feature carries
        # no target information and is not screened by equality (a near-constant one still is: Risk Reviewer residual)
        if len(set(normed)) > 1 and same / len(cells) >= cmax:
            probs.append(f"feature {f} equals the target in {same}/{len(cells)} rows (share >= {cmax}; non-constant feature)")
            continue
        # v01g: a copy present only on held-out rows (blank elsewhere) is screened on the populated cells
        pop = [(v, t) for v, t, raw in zip(normed, tvals, cells) if not _missing_cell(raw)]
        psame = sum(1 for v, t in pop if v == t)
        if pop and len(pop) < len(cells) and len({v for v, _ in pop}) > 1 and psame / len(pop) >= cmax:
            probs.append(f"feature {f} equals the target in {psame}/{len(pop)} populated rows (share >= {cmax}); "
                         "a target copy present only on some rows")
            continue
        if tnum is None:
            continue
        pairs = [(_float(v), t) for v, t in zip(cells, tnum) if _float(v) is not None]
        if len(pairs) < 0.5 * len(cells):
            notes.append(f"{f}: mostly non-numeric, correlation screen not applicable")
            continue
        xs, ys = [a for a, _ in pairs], [b for _, b in pairs]
        try:
            rhos = {"pearson": pearson(xs, ys), "spearman": spearman(xs, ys)}
        except OverflowError:
            probs.append(f"feature {f}: values too large to screen (not computable)")
            continue
        for name, rho in rhos.items():
            if rho is not None and abs(rho) >= cmax:
                probs.append(f"|{name}({f}, {target})| = {abs(rho):.4f} >= {cmax}")
    part = c.partitions()
    cols = feats + [target]
    keys = {p: {tuple(_norm_cell(r[k]) for k in cols) for r in c.frame if part.get(r["row_id"]) == p} for p in PARTITIONS}
    for a, b in (("train", "test"), ("validation", "test"), ("train", "validation")):
        n = len(keys[a] & keys[b])
        if n:
            exemption = _dict(c.md.get("duplicate_profiles"))
            if exemption.get("expected") is True and text(exemption.get("reason")):
                notes.append(f"WARNING: {n} duplicate profiles in {a}/{b}: {exemption['reason']}")
                continue
            probs.append(f"{n} {b} row(s) identical to a {a} row (all features and target)")
    return g.add(R_LEAK, not probs, _join(probs, "; ".join([f"{len(feats)} features screened (Pearson and Spearman)"] + notes)))


def _tol(md):
    """The validated recompute tolerance (default 1e-6), or None when the design's value is unusable or above the cap."""
    t = _dict(md.get("reproducibility")).get("recompute_tolerance", RECOMPUTE_TOLERANCE_DEFAULT)
    if t is None:                                  # v01g: explicit null means the default, as G3 reads it
        t = RECOMPUTE_TOLERANCE_DEFAULT
    return t if _num(t) and 0 < t <= _max_tol(md) else None


def _beats(model, base, higher, min_imp, tol=0.0, minimum_kind="absolute"):
    """The model beats the baseline when it improves on it by more than tol and by at least min_improvement (absolute,
    in the metric's own units). G4c passes RECOMPUTED scores (MF-3). The inclusive minimum carries a tiny float guard so
    0.7 - 0.6 meets a minimum of 0.1 (SF-6); an exact tie never beats."""
    if minimum_kind == "relative":
        if base == 0:
            return False
        # Keep the rounding guard and tolerance in metric units.
        min_imp *= abs(base)
    imp = (model - base) if higher else (base - model)
    eps = 8 * math.ulp(max(abs(model), abs(base), abs(min_imp), 1e-300))   # rounding of one subtraction
    if min_imp > 0:                        # v01f: never a material share of the declared minimum (1e15 case)
        eps = min(eps, min_imp * 1e-9)
    return imp > tol and imp >= min_imp - eps


def r_metrics(g, c):
    miss = c.missing("md", "receipt", "metrics", "manifest", "frame", "predictions")
    if miss:
        return g.add(R_METRICS, False, miss)
    dm, db, m = _dict(c.md.get("metrics")), _dict(c.md.get("baseline")), c.metrics
    primary, higher, min_imp = dm.get("primary"), dm.get("higher_is_better"), dm.get("min_improvement_over_baseline")
    if not text(primary) or not isinstance(higher, bool) or not (_num(min_imp) and min_imp >= 0):
        return g.add(R_METRICS, False, "design metrics unusable (primary, higher_is_better, min_improvement_over_baseline)")
    probs = []
    if m.get("partition") != "test":
        probs.append(f"metrics.partition {m.get('partition')!r} != 'test'")
    n_test = len(c.ids_in("test"))
    if not _int(m.get("n")) or m.get("n") != n_test:
        probs.append(f"metrics.n {m.get('n')!r} != test partition size {n_test}")
    if m.get("primary") != primary:
        probs.append(f"metrics.primary {m.get('primary')!r} != design primary {primary!r}")
    model, base = _dict(m.get("model")).get(primary), _dict(m.get("baseline")).get(primary)
    if not _num(model):
        probs.append(f"model {primary} missing or not a number")
    if not _num(base):
        probs.append(f"baseline {primary} missing or not a number")
    if _dict(m.get("baseline")).get("kind") != db.get("kind"):
        probs.append(f"baseline kind {_dict(m.get('baseline')).get('kind')!r} != design {db.get('kind')!r}")
    claims = c.receipt.get("claims_beats_baseline")
    if not isinstance(claims, bool):
        probs.append("claims_beats_baseline must be true or false")
    sc = _scores(c)
    if sc["probs"]:
        probs.append("lift cannot be decided from recomputed scores: " + "; ".join(sc["probs"]))
    if probs:
        return g.add(R_METRICS, False, _join(probs, ""))
    # MF-3: the lift decision uses the gate's recomputed scores, never the reported ones
    rm, rb = sc["model"], sc["base"]
    truth = _beats(rm, rb, higher, min_imp, _tol(c.md), dm.get("minimum_kind", "absolute"))
    if claims != truth:
        probs.append(f"claims_beats_baseline {claims} but recomputed {truth} (model {rm:.9g}, baseline {rb:.9g})")
    if not truth and not text(c.receipt.get("disclosure")):
        probs.append("model does not beat the baseline and the disclosure is blank")
    return g.add(R_METRICS, not probs, _join(probs, f"{primary} (recomputed): model {rm:.9g} vs baseline {rb:.9g}; beats {truth}"))


def _pred_cell_problems(rows, label):
    """Uniqueness and completeness of a predictions file (MF-5: duplicates are rejected before any dict is built)."""
    probs = []
    ids = [p["row_id"] for p in rows]
    dup = _dups(ids)
    if dup:
        probs.append(f"{label} repeats row_ids {_short(dup)}")
    for col in (".pred", ".pred_baseline"):
        bad = [p["row_id"] for p in rows if _missing_cell(p[col])]
        if bad:
            probs.append(f"{label} has blank, NA or non-finite {col} for {_short(bad)}")
    return probs


def _cells_agree(v, w, tol):
    x, y = _float(v), _float(w)
    if x is not None and y is not None:
        return abs(x - y) <= tol
    return x is None and y is None and _norm_cell(v) == _norm_cell(w)


def r_repro(g, c):
    miss = c.missing("md", "receipt", "metrics", "rerun", "rerun_pred", "predictions", "frame", "manifest")
    if miss:
        return g.add(R_REPRO, False, miss)
    rp = _dict(c.md.get("reproducibility"))
    seed, tol = rp.get("seed"), rp.get("rerun_tolerance")
    primary = _dict(c.md.get("metrics")).get("primary")
    bkind = _dict(c.md.get("baseline")).get("kind")
    probs = []
    if not _int(seed) or not (_num(tol) and 0 <= tol <= _max_tol(c.md)) or primary not in SUPPORTED_METRICS \
            or _tol(c.md) is None:
        return g.add(R_REPRO, False, "design reproducibility (seed, tolerances within their caps) or metrics.primary unusable")
    if not _int(c.receipt.get("seed")) or c.receipt.get("seed") != seed:
        probs.append(f"receipt seed {c.receipt.get('seed')!r} != design seed {seed}")
    a, b = _dict(c.metrics.get("model")).get(primary), _dict(c.rerun.get("model")).get(primary)
    main_score = rerun_score = main_bscore = rerun_bscore = None
    if not (_num(a) and _num(b)):
        probs.append(f"model {primary} missing in metrics or rerun metrics")
    elif abs(a - b) > tol:
        probs.append(f"rerun {primary} {b} differs from {a} by more than {tol}")
    for k in ("partition", "n"):
        if c.rerun.get(k) != c.metrics.get(k):
            probs.append(f"rerun metrics {k} {c.rerun.get(k)!r} != {c.metrics.get(k)!r}")
    if not _int(c.rerun.get("n")):
        probs.append("rerun metrics n must be an integer")
    if c.rerun.get("primary") != primary:
        probs.append(f"rerun metrics primary {c.rerun.get('primary')!r} != design primary {primary!r}")
    # MF-5: the rerun baseline is checked too: kind, score, and the row-level column
    if _dict(c.rerun.get("baseline")).get("kind") != bkind:
        probs.append(f"rerun baseline kind {_dict(c.rerun.get('baseline')).get('kind')!r} != design {bkind!r}")
    ba, bb = _dict(c.metrics.get("baseline")).get(primary), _dict(c.rerun.get("baseline")).get(primary)
    if not (_num(ba) and _num(bb)):
        probs.append(f"baseline {primary} missing in metrics or rerun metrics")
    elif abs(ba - bb) > tol:
        probs.append(f"rerun baseline {primary} {bb} differs from {ba} by more than {tol}")
    cell_probs = _pred_cell_problems(c.rerun_pred, "rerun predictions")
    main_dups = _dups([p["row_id"] for p in c.predictions])
    probs += cell_probs
    if main_dups:
        probs.append(f"main predictions repeat row_ids {_short(main_dups)}")
    if cell_probs or main_dups:
        return g.add(R_REPRO, False, _join(probs, ""))
    if primary == "accuracy" and text(c.target()) and c.target() in c.frame_header:     # MF-8: rerun cells are classes too
        classes = {_norm_class(r[c.target()]) for r in c.frame}
        off = [p["row_id"] for p in c.rerun_pred for col in (".pred", ".pred_baseline") if _norm_class(p[col]) not in classes]
        if off:
            return g.add(R_REPRO, False, _join(probs + [f"rerun accuracy cells are not target classes for {_short(off)}"], ""))
    first = {p["row_id"]: p for p in c.predictions}
    second = {p["row_id"]: p for p in c.rerun_pred}
    if primary == "accuracy":        # v01g: class labels reproduce only when they are the same class
        agree = lambda v, w: _norm_class(v) == _norm_class(w)
    else:
        agree = lambda v, w: _cells_agree(v, w, tol)
    if set(first) != set(second):
        probs.append("rerun predictions cover different rows than the main predictions")
    else:
        off = [rid for rid in first if not agree(first[rid][".pred"], second[rid][".pred"])]
        if off:
            probs.append(f"rerun predictions differ from the main run for rows {_short(off)}")
        boff = [rid for rid in first if not agree(first[rid][".pred_baseline"], second[rid][".pred_baseline"])]
        if boff:
            probs.append(f"rerun .pred_baseline differs from the main run for rows {_short(boff)}")
        target = c.target()
        by_id = {r["row_id"]: r for r in c.frame}
        test_ids = sorted(c.ids_in("test"))
        if text(target) and target in c.frame_header and test_ids and all(i in second and i in by_id for i in test_ids):
            y = [by_id[i][target] for i in test_ids]
            got, prob = _metric(primary, y, [second[i][".pred"] for i in test_ids])
            rerun_score = None if prob else got
            mgot, mprob = _metric(primary, y, [first[i][".pred"] for i in test_ids])
            main_score = None if mprob else mgot
            if prob or not _num(b) or abs(got - b) > _tol(c.md):
                probs.append(f"rerun metrics.json {primary} is not what the rerun predictions give ({prob or round(got, 6)})")
            bgot, bprob = _metric(primary, y, [second[i][".pred_baseline"] for i in test_ids])
            rerun_bscore = None if bprob else bgot
            mbgot, mbprob = _metric(primary, y, [first[i][".pred_baseline"] for i in test_ids])
            main_bscore = None if mbprob else mbgot
            if bprob or not _num(bb) or abs(bgot - bb) > _tol(c.md):
                probs.append(f"rerun baseline {primary} is not what the rerun .pred_baseline gives ({bprob or round(bgot, 6)})")
            # v01f (MF-5): the rerun baseline column is checked against the official train-derived constant, as the main one
            rcells = [second[i][".pred_baseline"] for i in test_ids]
            part = c.partitions()
            train_y = [by_id[i][target] for i in by_id if part.get(i) == "train"]
            cands = _baseline_candidates(bkind, train_y)
            if cands is None:
                probs.append(f"rerun baseline {bkind} cannot be derived from the train rows")
            elif cands:
                chosen = next((k for k in cands if _baseline_matches(bkind, rcells, k, _baseline_tol(c.md, _tol(c.md)))), None)
                if chosen is None:
                    probs.append(f"rerun .pred_baseline is not the constant {bkind} baseline from the train rows ({_short(cands)})")
                elif not bprob:
                    canon, cprob = _metric(primary, y, [chosen] * len(rcells))
                    if cprob or abs(canon - bgot) > _tol(c.md):
                        probs.append(f"rerun baseline column score != score of the canonical {bkind} constant ({cprob or round(canon, 6)})")
        else:
            probs.append("rerun predictions do not cover every test row of the modeling frame")
    # v01g: the locked rerun tolerance applies to the independently recomputed scores too (a nonlinear metric can move
    # more than the row-level prediction difference)
    for label, x, z in (("model", main_score, rerun_score), ("baseline", main_bscore, rerun_bscore)):
        if x is not None and z is not None and abs(x - z) > tol + BOUNDARY_EPS * max(1e-300, abs(x), abs(z)) * 1e3:
            probs.append(f"recomputed rerun {label} {primary} {z:.9g} differs from the recomputed main {x:.9g} by more "
                         f"than rerun_tolerance {tol}")
    return g.add(R_REPRO, not probs, _join(probs, f"seed {seed}; rerun predictions, baseline and metrics within {tol}"))


def r_predictions(g, c):
    miss = c.missing("manifest", "predictions")
    if miss:
        return g.add(R_PRED, False, miss)
    ids = [p["row_id"] for p in c.predictions]
    part = c.partitions()
    probs = []
    dup = _dups(ids)
    if dup:
        probs.append(f"repeated row_ids {_short(dup)}")
    unknown = set(ids) - set(part)
    if unknown:
        probs.append(f"row_ids not in the manifest {_short(unknown)}")
    blank = [p["row_id"] for p in c.predictions if _missing_cell(p[".pred"])]
    if blank:
        probs.append(f"blank, NA or non-finite .pred for {_short(blank)}")
    bblank = [p["row_id"] for p in c.predictions if _missing_cell(p[".pred_baseline"])]
    if bblank:
        probs.append(f"blank, NA or non-finite .pred_baseline for {_short(bblank)}")
    uncovered = c.ids_in("test") - set(ids)           # both modes: the gate recomputes the metrics from these
    if uncovered:
        probs.append(f"test rows without a prediction {_short(uncovered)}")
    # v01g: every prediction row is checked, not only test rows
    primary = _dict(_dict(c.md).get("metrics")).get("primary") if c.md is not None else None
    if primary in SUPPORTED_METRICS and primary != "accuracy":
        for col in (".pred", ".pred_baseline"):
            bad = [p["row_id"] for p in c.predictions if not _missing_cell(p[col]) and _float(p[col]) is None]
            if bad:
                probs.append(f"non-numeric {col} for {_short(bad)} ({primary} needs numeric predictions)")
    elif primary == "accuracy" and c.frame is not None and text(c.target()) and c.target() in c.frame_header:
        classes = {_norm_class(r[c.target()]) for r in c.frame}
        test = c.ids_in("test")
        for col in (".pred", ".pred_baseline"):
            bad = [p["row_id"] for p in c.predictions if p["row_id"] in test and not _missing_cell(p[col])
                   and _norm_class(p[col]) not in classes]
            if bad:
                probs.append(f"{col} is not a target class for {_short(bad)}")
    return g.add(R_PRED, not probs, _join(probs, f"{len(ids)} predictions bound to manifest rows"))


def _score_matches(actual, expected, tolerance):
    if _close(actual, expected):
        return True
    width = tolerance.get("absolute_tolerance", 0)
    if ".pred" not in (tolerance.get("fields") or []) or not _num(width) or width <= 0:
        return False
    a, b = _decimal(actual), _decimal(expected)
    return a is not None and b is not None and abs(a-b) <= decimal.Decimal(str(width))


def _delivery_problems(g, c):
    """Compare each builder's delivered model scores with its own prediction evidence."""
    outputs, _, _ = _snap_json(g, OUTPUTS_REL)
    if g.gate_id == "G4ML" and "outputs" not in _dict(outputs):
        # Standalone ML evidence can precede reconciliation. G4c requires a current G4b.
        return [], "0 rows compared (delivery pending)"
    delivered = _dict(_dict(_dict(outputs).get("outputs")).get(c.builder))
    predictions = {r["row_id"]: r[".pred"] for r in c.predictions or []}
    fallback = _dict(c.receipt).get("fallback_applied")
    model = _dict(_dict(c.md).get("model_only"))
    specs = _dict(_dict(c.design_in).get("reconciliation")).get("outputs") or []
    problems, counts, totals = [], {}, {}
    for name in model.get("outputs") or []:
        totals[name] = counts[name] = 0
        spec = next((s for s in specs if _dict(s).get("name") == name), {})
        tolerance = _dict(spec.get("tolerance"))
        ref = _dict(delivered.get(name))
        snap = _snap(g, ref.get("path"))
        if snap["err"] or snap["sha"] != ref.get("sha256"):
            problems.append(f"{name}: missing or changed score output")
            continue
        rows, header, err = parse_csv(snap["data"])
        if err:
            problems.append(f"{name}: {err}")
            continue
        totals[name] = len(rows)
        for row in rows:
            if "fallback_applied" in header and row["fallback_applied"].lower() != str(fallback).lower():
                problems.append(f"{name}: fallback_applied contradicts receipt")
                break
            rid = row.get("row_id")
            if rid not in predictions or ".pred" not in header:
                continue
            counts[name] += 1
            if not _score_matches(row[".pred"], predictions[rid], tolerance):
                problems.append(f"{name}: .pred differs from predictions.csv for row_id {rid!r}")
                break
        expected = "row_id" in (spec.get("keys") or header) and ".pred" in (model.get("score_fields") or [])
        if expected and not counts[name]:
            problems.append(f"{name}: expected .pred for shared row_id values. Use a different key for a disjoint scoring population")
    return problems, f"{sum(counts.values())} rows compared" + "".join(f", {k}={v} of {totals[k]}" for k, v in counts.items())


def r_guard(g, c):
    if c.mode == "A":
        problems, detail = _delivery_problems(g, c)
        return g.add(R_GUARD, not problems, "; ".join([detail, *problems]))
    miss = c.missing("md", "receipt")
    if miss:
        return g.add(R_GUARD, False, miss)
    do = _dict(c.md.get("decision_output"))
    design_path, name = do.get("path"), do.get("reconciliation_output")
    guard = c.receipt.get("decision_output_guard")
    if not isinstance(guard, dict):
        return g.add(R_GUARD, False, "decision_output_guard missing (required in Mode B)")
    before, after = guard.get("sha256_before_model"), guard.get("sha256_after_model")
    probs = []
    if not text(design_path) or guard.get("path") != design_path:
        probs.append(f"guard path {guard.get('path')!r} is not the locked decision output {design_path!r}")
    # the 'before' hash comes from the Gate Runner's G4b record (written before any model work), not from the builder.
    # MF-2: the record must be a PASS of G4b, and the locked reconciliation output NAME must map to the guarded PATH in
    # the outputs record G4b read, with one unambiguous pin for that path. MF-7: each file is read once.
    g4b, gerr, _ = _snap_json(g, G4B_REL)
    pin = None
    if gerr:
        probs.append(f"{G4B_REL}: {gerr}")
    else:
        if g4b.get("gate") != "G4b" or g4b.get("result") != PASS:
            probs.append(f"{G4B_REL} is not a PASS record of gate G4b (gate {g4b.get('gate')!r}, result {g4b.get('result')!r})")
        outs, oerr, osha = _snap_json(g, OUTPUTS_REL)
        opins = _pins(g4b, OUTPUTS_REL)
        if oerr:
            probs.append(f"{OUTPUTS_REL}: {oerr}")
        elif len(opins) != 1 or osha not in opins:
            probs.append(f"{OUTPUTS_REL} is not the one outputs record the G4b record read")
        else:
            entry = _dict(_dict(_dict(outs.get("outputs")).get(c.builder)).get(name)) if text(name) else {}
            if entry.get("path") != design_path:
                probs.append(f"reconciliation output {name!r} of builder {c.builder} is {entry.get('path')!r} in "
                             f"{OUTPUTS_REL}, not the locked decision output {design_path!r}")
            dpins = _pins(g4b, design_path) if text(design_path) else set()
            if len(dpins) > 1:
                probs.append(f"the G4b record pins {design_path} with {len(dpins)} different hashes")
            elif not dpins:
                probs.append(f"{design_path} is not among the G4b record's inputs")
            else:
                pin = next(iter(dpins))
                if str(entry.get("sha256", "")).lower() != pin:
                    probs.append(f"{OUTPUTS_REL} hash for {name!r} is not the hash the G4b record pinned")
    if not (isinstance(before, str) and HEX64.match(before) and isinstance(after, str) and HEX64.match(after)):
        probs.append("sha256_before_model and sha256_after_model must be 64-character lowercase hex")
    elif before != after:
        probs.append("sha256_before_model != sha256_after_model: the model changed the decision output")
    else:
        if pin is None:
            probs.append("no G4b hash to compare sha256_before_model with")
        elif before != pin:
            probs.append("sha256_before_model is not the hash the G4b record saw")
        if text(design_path):
            cur = _snap(g, design_path)
            if cur["err"]:
                probs.append(f"decision output {design_path}: {cur['err']}")
            elif cur["sha"] != after:
                probs.append("decision output's current hash != sha256_after_model")
    return g.add(R_GUARD, not probs, _join(probs, f"{guard.get('path')} unchanged by the model (G4b hash, output {name!r})"))


# --- independent recomputation of the reported metrics

def _rmse(y, p):
    return math.sqrt(sum((a - b) * (a - b) for a, b in zip(y, p)) / len(y))


def _mae(y, p):
    return sum(abs(a - b) for a, b in zip(y, p)) / len(y)


def _accuracy(y, p):
    return sum(1 for a, b in zip(y, p) if _norm_cell(a) == _norm_cell(b)) / len(y)


def _auc(y, s):
    """Rank-based AUC (ties count one half). None when y is not 0/1 with both classes present."""
    if any(v not in (0.0, 1.0) for v in y):
        return None
    positives = sum(v == 1 for v in y)
    negatives = len(y) - positives
    if not positives or not negatives:
        return None
    rank_sum = sum(rank for v, rank in zip(y, _ranks(s)) if v == 1)
    return (rank_sum - positives * (positives + 1) / 2) / (positives * negatives)


def _metric(name, y_cells, p_cells):
    """(value, problem). Numeric metrics need numeric cells; accuracy compares cells as written."""
    if name == "accuracy":
        return sum(1 for a, b in zip(y_cells, p_cells) if _norm_class(a) == _norm_class(b)) / len(y_cells), None
    y, p = [_float(v) for v in y_cells], [_float(v) for v in p_cells]
    if any(v is None for v in y) or any(v is None for v in p):
        return None, f"{name} needs numeric target and prediction cells"
    if name == "rmse":
        return _rmse(y, p), None
    if name == "mae":
        return _mae(y, p), None
    if name in ("log_loss", "brier"):
        if any(v not in (0.0, 1.0) for v in y):
            return None, f"{name} needs a 0/1 target"
        if any(not 0.0 <= v <= 1.0 for v in p):
            return None, f"{name} needs predictions that are probabilities in [0, 1]"
        if name == "brier":
            return sum((b - a) ** 2 for a, b in zip(y, p)) / len(y), None
        q = [min(max(v, LOG_LOSS_EPS), 1 - LOG_LOSS_EPS) for v in p]
        return -sum(a * math.log(b) + (1 - a) * math.log(1 - b) for a, b in zip(y, q)) / len(y), None
    v = _auc(y, p)
    return v, (None if v is not None else "auc needs a 0/1 target with both classes present")


def _baseline_candidates(kind, train_target):
    """Constant cells a train-derived baseline may predict. [] for kinds the gate does not recompute; None when the kind
    is recomputable but cannot be derived from the train rows (that FAILs). A tied majority gives every tied class."""
    if kind not in ("train_mean", "majority_class", "train_prevalence"):
        return []
    if not train_target:
        return None
    if kind == "train_prevalence":
        vals = [_float(v) for v in train_target]
        return None if any(v not in (0.0, 1.0) for v in vals) else [repr(sum(vals) / len(vals))]
    if kind == "train_mean":
        vals = [_float(v) for v in train_target]
        return None if any(v is None for v in vals) else [repr(sum(vals) / len(vals))]
    counts, rep_cell = collections.Counter(), {}
    for v in train_target:
        counts[_norm_class(v)] += 1
        rep_cell.setdefault(_norm_class(v), v)
    top = max(counts.values())
    return [rep_cell[k] for k in sorted(counts, key=str) if counts[k] == top]


def _scores(c):
    """The gate's own test-set scores for the model and the baseline column (cached per builder run). MF-3: the lift
    decision uses these; MF-8: the whole target is validated first and accuracy cells must be target classes."""
    if getattr(c, "_sc", None) is not None:
        return c._sc
    out = {"model": None, "base": None, "probs": [], "y_test": None, "test_ids": None, "base_cells": None}
    c._sc = out
    primary = _dict(c.md.get("metrics")).get("primary")
    if primary not in SUPPORTED_METRICS:
        out["probs"].append(f"design primary metric {primary!r} is not one the gate can recompute")
        return out
    if _tol(c.md) is None:
        out["probs"].append(f"design reproducibility.recompute_tolerance unusable (must be in (0, {_max_tol(c.md)}])")
        return out
    target = c.target()
    if not text(target) or target not in c.frame_header:
        out["probs"].append(f"target column {target!r} not in the modeling frame")
        return out
    _, terr = _target_check(c.frame, target, _dict(c.md.get("target")).get("kind"), primary)
    if terr:
        out["probs"].append(terr)
        return out
    dup = _dups([p["row_id"] for p in c.predictions])
    if dup:
        out["probs"].append(f"predictions repeat row_ids {_short(dup)}")
        return out
    by_id = {r["row_id"]: r for r in c.frame}
    pred = {p["row_id"]: p for p in c.predictions}
    test_ids = sorted(c.ids_in("test"))
    if not test_ids or any(i not in by_id or i not in pred for i in test_ids):
        out["probs"].append("test rows are missing from the modeling frame or the predictions")
        return out
    y = [by_id[i][target] for i in test_ids]
    pcells = [pred[i][".pred"] for i in test_ids]
    bcells = [pred[i][".pred_baseline"] for i in test_ids]
    if primary == "accuracy":
        classes = {_norm_class(r[target]) for r in c.frame}
        for col, cells in ((".pred", pcells), (".pred_baseline", bcells)):
            off = [i for i, v in zip(test_ids, cells) if _norm_class(v) not in classes]
            if off:
                out["probs"].append(f"accuracy: {col} is not a target class for rows {_short(off)}")
        if out["probs"]:
            return out
    got, prob = _metric(primary, y, pcells)
    if prob:
        out["probs"].append(prob)
    bv, bprob = _metric(primary, y, bcells)
    if bprob:
        out["probs"].append(f"baseline: {bprob}")
    if not out["probs"]:
        out.update(model=got, base=bv, y_test=y, test_ids=test_ids, base_cells=bcells)
    return out


def _baseline_tol(md, tol):
    """v01g: tolerance for a numeric train-derived baseline column. A column off the constant by up to the recompute
    tolerance shifts the baseline score and could manufacture lift near the minimum, so it is also capped at 1% of a
    positive minimum improvement."""
    m = _dict(_dict(md).get("metrics")).get("min_improvement_over_baseline")
    return min(tol, m * BASELINE_TOL_SHARE) if _num(m) and m > 0 else tol


def _baseline_matches(kind, cells, const, tol):
    """MF-4: a majority_class column is exactly the class (normalised; 0.9999999 is not 1); a train_mean or
    train_prevalence column is one constant number within tol of the train-derived value."""
    if kind == "majority_class":
        return bool(cells) and all(_norm_class(x) == _norm_class(const) for x in cells)
    vals = {_float(x) for x in cells}
    b = _float(const)
    return len(vals) == 1 and None not in vals and b is not None and abs(next(iter(vals)) - b) <= tol


def r_recompute(g, c):
    miss = c.missing("md", "frame", "manifest", "metrics", "predictions")
    if miss:
        return g.add(R_RECOMPUTE, False, miss)
    primary = _dict(c.md.get("metrics")).get("primary")
    sc = _scores(c)
    if sc["probs"]:
        return g.add(R_RECOMPUTE, False, "; ".join(sc["probs"]))
    tol, target, part = _tol(c.md), c.target(), c.partitions()
    probs, notes = [], []
    reported = _dict(c.metrics.get("model")).get(primary)
    if not _num(reported) or abs(reported - sc["model"]) > tol:
        probs.append(f"reported model {primary} {reported!r} != recomputed {sc['model']:.6f} from predictions.csv")
    else:
        notes.append(f"model {primary} recomputed {sc['model']:.6f}")
    rep_b = _dict(c.metrics.get("baseline")).get(primary)
    if not _num(rep_b) or abs(rep_b - sc["base"]) > tol:
        probs.append(f"reported baseline {primary} {rep_b!r} != recomputed {sc['base']:.6f} from .pred_baseline")
    else:
        notes.append(f"baseline {primary} recomputed {sc['base']:.6f}")
    kind = _dict(c.md.get("baseline")).get("kind")
    by_id = {r["row_id"]: r for r in c.frame}
    train_y = [by_id[i][target] for i in by_id if part.get(i) == "train"]
    cands = _baseline_candidates(kind, train_y)
    cells = sc["base_cells"]
    if cands is None:
        probs.append(f"baseline {kind} cannot be derived from the train rows (blank or non-numeric target, or no train rows)")
    elif not cands:
        notes.append(f".pred_baseline values for {kind} verified by the Risk Reviewer")
    else:
        chosen = next((k for k in cands if _baseline_matches(kind, cells, k, _baseline_tol(c.md, tol))), None)
        if chosen is None:
            probs.append(f".pred_baseline is not the constant {kind} baseline from the train rows ({_short(cands)})")
        else:          # MF-4: the canonical constant, scored independently, must give the column's score
            canon, cprob = _metric(primary, sc["y_test"], [chosen] * len(cells))
            if cprob or abs(canon - sc["base"]) > tol:
                probs.append(f"baseline column score {sc['base']:.6f} != score of the canonical {kind} constant "
                             f"({cprob or round(canon, 6)})")
    return g.add(R_RECOMPUTE, not probs, _join(probs, "; ".join(notes)))


def _same_cell(x, const, tol):
    """Kept for callers of v01d; v01e checks baselines with _baseline_matches."""
    return _baseline_matches("majority_class" if _float(const) is None else "train_mean", [x], const, tol)


NUMERIC_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$")


def _decimal(s):
    """Exact decimal value of a numeric cell, or None (no float rounding; NaN/Infinity are not numbers here).
    v01g: only plain decimal syntax counts as numeric, so text such as "1_2" or "_1" stays text."""
    if not isinstance(s, str) or not NUMERIC_RE.match(s.strip()):
        return None
    try:
        d = decimal.Decimal((s or "").strip())
    except (decimal.InvalidOperation, TypeError, ValueError, AttributeError):
        return None
    return d if d.is_finite() else None


def _close(v, w):
    """v01f: exact identity of a shared input cell. Numeric cells compare by exact Decimal value (so integers above
    2^53 stay distinct; 1.5 == 1.50); anything else compares as text. The CSV reader strips every cell, so surrounding whitespace is normalised before this comparison (unchanged loader behaviour)."""
    a, b = _decimal(v), _decimal(w)
    if a is not None and b is not None:
        return a == b
    return a is None and b is None and (v or "").strip() == (w or "").strip()   # the CSV reader has already stripped cells


def r_shared(g, runs, *, check_fallback=True):
    """Mode A: both builders used the same locked split, exact ordered feature list, seed, design and input values, and
    share no evidence file (MF-1, SF-3)."""
    probs = []
    for b, c in runs.items():
        miss = c.missing("receipt", "manifest", "frame")
        if miss:
            probs.append(f"[{b}] {miss}")
    if probs:
        return g.add(R_SHARED, False, "; ".join(probs))
    (_, ca), (_, cb) = runs.items()
    if check_fallback and ca.receipt.get("fallback_applied") is not cb.receipt.get("fallback_applied"):
        probs.append("the builders disagree on fallback_applied")
    if ca.partitions() != cb.partitions():
        probs.append("the builders' split manifests assign rows to different partitions")
    fa, fb = ca.receipt.get("feature_list"), cb.receipt.get("feature_list")
    if not (isinstance(fa, list) and isinstance(fb, list) and all(isinstance(x, str) for x in fa + fb)) or fa != fb:
        probs.append("the builders' feature lists differ (exact names and order)")
    sa, sb = ca.receipt.get("seed"), cb.receipt.get("seed")
    dseed = _dict(_dict(ca.md).get("reproducibility")).get("seed")
    if not (_int(sa) and _int(sb) and sa == sb == dseed):
        probs.append(f"the builders' seeds are not both the design seed ({sa!r}, {sb!r}, design {dseed!r})")
    da, db = _dict(ca.receipt.get("design_ref")).get("sha256"), _dict(cb.receipt.get("design_ref")).get("sha256")
    if not (isinstance(da, str) and isinstance(db, str) and HEX64.match(da.lower()) and da.lower() == db.lower()):
        probs.append("the builders' design_ref hashes differ")
    shared = set(ca.ident.values()) & set(cb.ident.values())
    if shared:
        probs.append(f"the builders share {len(shared)} evidence file(s) (same device and inode)")
    target = ca.target() if ca.md is not None else None
    if not probs and text(target):
        cols = list(fa) + [target]
        if not all(col in ca.frame_header and col in cb.frame_header for col in cols):
            probs.append("a builder's modeling frame lacks a shared feature or the target")
        else:
            ra = {r["row_id"]: r for r in ca.frame}
            rb = {r["row_id"]: r for r in cb.frame}
            off = sorted({f"{rid}:{col}" for rid in ra if rid in rb for col in cols if not _close(ra[rid][col], rb[rid][col])})
            if set(ra) != set(rb):
                probs.append("the builders' modeling frames cover different rows")
            if off:
                probs.append(f"the builders' feature or target values differ ({_short(off)})")
    return g.add(R_SHARED, not probs, _join(probs, "both builders used the same split, features, seed, design and inputs"))


def evidence_map(receipt):
    return {label: ref for label, ref, _ in _receipt_refs(receipt, receipt.get("ml_mode"))
            if label != "ml_provenance"}


def r_provenance(g, c):
    m = c.provenance or {}
    issues = set()

    def bind(ref, code):
        path = _dict(ref).get("path")
        snap = _snap(g, path) if text(path) else {}
        if not snap.get("data") or snap["sha"] != ref.get("sha256"):
            issues.add(code)

    checked, err, _ = _snap_json(g, "artifacts/gates/G3S.json")
    snapshot = _dict(_dict(checked).get("snapshot"))
    lock = dict(path=LOCK_REL, sha256=_snap(g, LOCK_REL)["sha"])
    if err or checked.get("result") != PASS or not snapshot.get("sha256") or not lock["sha256"]:
        issues.add("PROV_LOCK_MISMATCH")
    outputs, _, _ = _snap_json(g, OUTPUTS_REL)
    execution = _dict(_dict(outputs).get("provenance")).get("execution_id")
    issues.update(PP.manifest_signals(g.root, m, c.builder, execution, lock, snapshot, bind))
    if not text(execution) or m.get("kind") != "ml" or m.get("evidence") != evidence_map(c.receipt or {}):
        issues.add("PROV_OUTPUT_MISMATCH")
    sources = {(_dict(s).get("path"), _dict(s).get("reviewed_sha256")) for s in m.get("sources") or []}
    entry = _dict(m.get("entry"))
    shipped = _dict(g.extra.get("ml_usage_helper")).get("sha256") or helper_sha()
    if ((entry.get("path"), entry.get("sha256")) not in sources or not shipped
            or shipped not in {h for _, h in sources} or entry.get("sha256") == shipped):
        issues.add("PROV_SOURCE_MISMATCH")
    if c.mode == "A":
        other = _dict(c.peer_entry)
        if any(entry.get(k) == other.get(k) for k in ("path", "sha256")):
            issues.add("independent entry paths and hashes required")
    g.add(R_PROVENANCE, not issues, f"{c.dir}/ml_provenance.json: " +
          (", ".join(sorted(issues)) + ". Rebuild from locked sources and evidence." if issues else "current"))


def r_uncertainty(g, c):
    import statistics
    u = _dict(_dict(c.md).get("uncertainty"))
    report = c.uncertainty or {}
    rows = c.draws or []
    detail = f"{c.dir}/uncertainty.json and uncertainty_draws.csv: "
    missing = c.missing("md", "frame", "manifest", "predictions")
    if missing:
        return g.add(R_UNCERTAINTY, False, detail + "restore inputs for recomputation. " + missing)
    if not u or any(report.get(k) != v or isinstance(report.get(k), bool) != isinstance(v, bool)
                    for k, v in u.items()):
        return g.add(R_UNCERTAINTY, False, detail + "regenerate using locked settings")
    n = u["replicates"]
    values = [_float(r["improvement"]) for r in rows if r["improvement"] not in ("", "NA")]
    if (len(rows) != n or {r["replicate"] for r in rows} != {str(i) for i in range(1, n+1)}
            or len(values)*20 < n*19 or None in values):
        return g.add(R_UNCERTAINTY, False, detail + f"write ids 1..{n} with at least 95% finite draws")
    values.sort()

    def percentile(p):
        index = p * (len(values)-1)
        lo, hi = math.floor(index), math.ceil(index)
        return values[lo] + (values[hi]-values[lo]) * (index-lo)

    sc = _scores(c)
    if sc["probs"]:
        return g.add(R_UNCERTAINTY, False, detail + "repair predictions before computing improvement")
    estimate = sc["model"] - sc["base"]
    if not c.md["metrics"]["higher_is_better"]:
        estimate = -estimate
    tail = (1-u["level"])/2
    lower, upper = percentile(tail), percentile(1-tail)
    tol = _tol(c.md)
    expected = dict(estimate=estimate, lower=lower, upper=upper)
    ok = (all(_num(report.get(k)) and abs(report[k]-v) <= tol for k, v in expected.items())
          and abs(statistics.mean(values)-estimate) <= upper-lower+tol)
    c.lower = lower if ok else None
    g.add(R_UNCERTAINTY, ok, detail + f"expected {expected}, mean within one interval width")


def _statuses(rows, ident, key, values, reason):
    ids = {a["id"] for a in ident.get("assumptions") or []}
    return (bool(ids) and isinstance(rows, list) and len(rows) == len(ids)
            and {_dict(r).get("id") for r in rows} == ids
            and all(r.get(key) in values and text(r.get(reason)) for r in rows))


def _every_group_improves(c):
    metrics = c.md["metrics"]
    column = c.split()["group_column"]
    frame = {row["row_id"]: row for row in c.frame}
    predictions = {row["row_id"]: row for row in c.predictions}
    groups = {}
    for key in sorted(c.ids_in("test")):
        group = frame[key].get(column)
        if group is None or _missing_cell(group):
            return False
        groups.setdefault(group, []).append(key)
    for keys in groups.values():
        actual = [frame[k][c.target()] for k in keys]
        scores = []
        for field in (".pred", ".pred_baseline"):
            score, error = _metric(metrics["primary"], actual, [predictions[k][field] for k in keys])
            if error:
                return False
            scores.append(score)
        if not _beats(*scores, metrics["higher_is_better"], 0):
            return False
    return bool(groups)


def r_claim(g, c):
    r = c.receipt or {}
    md = c.md or {}
    ident = _dict(md.get("identification"))
    statuses = r.get("assumptions_status")
    claim = _dict(r.get("claim"))
    ok = (_statuses(statuses, ident, "status", ("held", "failed", "uncertain"), "evidence")
          and claim.get("type") in ("descriptive", ident.get("claim_type")) and text(claim.get("statement")))
    lift = r.get("claims_beats_baseline")
    if _dict(md.get("uncertainty")).get("use") == "required_for_lift":
        lower = getattr(c, "lower", None)
        minimum = md["metrics"]["min_improvement_over_baseline"]
        if md["metrics"].get("minimum_kind") == "relative":
            minimum *= abs(_scores(c)["base"])
        lift = lift and lower is not None and lower > 0 and lower >= minimum
    if _dict(md.get("uncertainty")).get("require_lower_bound_gt_zero"):
        lower = getattr(c, "lower", None)
        lift = lift and lower is not None and lower > 0
    if _dict(md.get("metrics")).get("require_every_group_improvement"):
        lift = lift and _every_group_improves(c)
    fallback = c.mode == "A" and (not lift or any(_dict(s).get("status") == "failed" for s in statuses or []))
    ok = (ok and isinstance(lift, bool) and r.get("lift_supported") is lift
          and (c.mode != "A" or r.get("fallback_applied") is fallback)
          and (lift and not fallback and all(s["status"] == "held" for s in statuses) or text(r.get("disclosure"))))
    g.add(R_CLAIM, ok, f"{c.receipt_rel}: use locked claim, document each assumption, lift_supported={lift}, "
          f"fallback={fallback}. Disclose unsupported lift, fallback or unresolved assumptions.")


REVIEW_REL = "artifacts/stage4/reviews/risk_reviewer_g4c.json"


def model_review(g, design, record):
    from gates.review_identity import valid_label
    review = _dict(_dict(record).get("model_review"))
    reviewer = _dict(review.get("reviewer"))
    ident = _dict(_dict(design.get("ml_design")).get("identification"))
    rows = review.get("assumptions")
    verdicts = ("accepted", "uncertain")
    validity = _dict(review.get("validity"))
    ok = (reviewer.get("tool") == "claude" and valid_label(reviewer.get("model"))
          and _statuses(rows, ident, "verdict", verdicts, "reason")
          and validity.get("verdict") in verdicts and text(validity.get("reason"))
          and (all(r["verdict"] == "accepted" for r in [validity, *rows]) or text(review.get("disclosure"))))
    g.add(REVIEW_CHECK, ok, f"{REVIEW_REL}: have Claude review validity and every assumption with reasons, "
          "resolve rejections and disclose uncertainty")


def _legacy_lock(root):
    """Replay an unversioned pre-ML lock only for the pin and designs it covered."""
    from gates import techlock
    lock = PP.document(root, LOCK_REL)
    pin, ready = _dict(lock.get("pin")), _dict(lock.get("readiness"))
    if (lock.get("tool") != techlock.TOOL or lock.get("actor") != techlock.ACTOR
            or str(lock.get("stage")) != "3" or pin.get("path") != PP.PIN
            or not ref_current(root, pin) or not ref_current(root, ready)):
        return False
    subjects = lock.get("subjects")
    if not isinstance(subjects, list):
        return False
    subjects = {r["path"]: r for r in subjects if text(_dict(r).get("path"))}
    record = PP.document(root, ready["path"])
    checks = record.get("checks")
    return (record.get("tool") == "readiness" and str(record.get("stage")) == "3"
            and record.get("result") == PASS and isinstance(checks, list) and bool(checks)
            and all(ref_current(root, subjects.get(path)) for path in (DESIGN_REL, LOCKED_REL))
            and all(_dict(row).get("result") == PASS and text(row.get("check"))
                    and not row["check"].startswith("ML design:") for row in checks))


def _active(g, mode, design):
    if mode not in ("A", "B"):
        return False
    if ("ml_design" in _dict(design) or os.path.lexists(os.path.join(g.root, ML_DIR))
            or "provenance" in PP.document(g.root, PP.OUTPUTS)):
        return True
    pin = PP.document(g.root, PP.PIN)
    version = pin.get("workflow_version")
    if (version == "v2" or str(version).startswith("v2.")
            or ("workflow_version" not in pin and _legacy_lock(g.root))):
        g.extra["ml_status"] = "unverified_v2"
        return False
    return True


def project_design(g, mode, design):
    if _active(g, mode, design):
        design_checks(g, mode, design)
    elif mode == "None" and ("ml_design" in design or os.path.lexists(os.path.join(g.root, ML_DIR))):
        check_mode_none(g, design)


def review_subjects(g, mode, design):
    files = []
    if _active(g, mode, design):
        for builder in builders_for(mode, design)[0]:
            rel = f"{ML_DIR}/{builder}/{RECEIPT_NAME}"
            receipt, _, digest = _snap_json(g, rel)
            files.append(dict(path=rel, sha256=digest))
            path = _dict(_dict(receipt).get("ml_provenance")).get("path")
            if text(path) and path.startswith(f"{ML_DIR}/{builder}/"):
                files.append(dict(path=path, sha256=_snap(g, path)["sha"]))
    return files


def project_execution(g, mode, design, review=None):
    if _active(g, mode, design):
        _guard(g, REVIEW_CHECK, model_review, design, review)
        execution_checks(g, mode, design)
    elif mode == "None" and ("ml_design" in design or os.path.lexists(os.path.join(g.root, ML_DIR))):
        check_mode_none(g, design)


def builders_for(mode, design):
    """([builder folders], error): Mode A checks ra and rb; Mode B the one builder the design locks."""
    if mode == "A":
        return list(BUILDERS), None
    b = _dict(_dict(design).get("ml_design")).get("builder")
    return ([b], None) if b in BUILDERS else ([], f"ml_design.builder {b!r} not in {list(BUILDERS)}")


def execution_check_names(mode, builders):
    names = [f"{n} [{b}]" for b in builders for n in EXECUTION_CHECKS]
    return names + ([R_SHARED] if mode == "A" else [])


def execution_checks(g, ml_mode, design):
    """G4c checks. `design` is the parsed artifacts/stage3_grok_design.json object (or None if it did not load)."""
    mode = normalise_mode(ml_mode)
    if mode is INVALID:
        g.add(R_MODE, False, f"ml_mode {ml_mode!r} is not 'None', 'A' or 'B'")
        return g
    if mode is None:
        check_mode_none(g, design)
        return g
    checks = ((R_RECEIPT, r_receipt), (R_SPLIT, r_split), (R_TIME, r_time), (R_GROUP, r_group), (R_USAGE, r_usage),
              (R_TEST_ONCE, r_test_once), (R_FEATURES, r_features), (R_LEAK, r_leak), (R_METRICS, r_metrics),
              (R_REPRO, r_repro), (R_PRED, r_predictions), (R_GUARD, r_guard), (R_RECOMPUTE, r_recompute),
              (R_PROVENANCE, r_provenance), (R_UNCERTAINTY, r_uncertainty), (R_CLAIM, r_claim))
    builders, berr = builders_for(mode, design)
    if berr:
        g.add(R_RECEIPT, False, berr)
        return g
    runs = {}
    for b in builders:
        try:
            c = _Run(g, mode, design, b)
        except Exception as e:  # noqa: BLE001 - fail closed: every check of this builder FAILs
            for name, _ in checks:
                g.add(f"{name} [{b}]", False, f"internal error while loading: {type(e).__name__}: {e}")
            continue
        runs[b] = c
    for b, c in runs.items():
        peer = runs.get("rb" if b == "ra" else "ra")
        c.peer_entry = _dict(getattr(peer, "provenance", None)).get("entry")
        for name, fn in checks:
            _guard(g, f"{name} [{b}]", _named(fn, name, f"{name} [{b}]"), c)
    if mode == "A":
        if len(runs) == 2:
            _guard(g, R_SHARED, r_shared, runs)
        else:
            g.add(R_SHARED, False, "a builder's artifacts did not load")
    return g


def _named(fn, name, label):
    """Run a check written against its plain name and record it under the per-builder label."""
    def run(g, c):
        before = len(g.checks)
        try:
            fn(g, c)
        finally:
            for rec in g.checks[before:]:
                if rec["check"] == name:
                    rec["check"] = label
                    if rec["result"] != PASS:
                        rec["detail"] += f". Check {c.receipt_rel} and submit corrected evidence for review."
    return run


# ----------------------------------------------------------------------------------------------- CLI

USAGE = "usage: python3 -m gates.ml_branch design|execution <root>"


def run(stage, root):
    """Build the gate record for `stage` ('design' -> G3ML, 'execution' -> G4ML)."""
    g = Gate("G3ML" if stage == "design" else "G4ML", root)
    locked, lerr, _ = _snap_json(g, LOCKED_REL)            # MF-7: the same single read the checks use
    g.add("locked design parses", lerr is None, f"{LOCKED_REL}: {lerr}" if lerr else LOCKED_REL)
    design, derr, _ = _snap_json(g, DESIGN_REL)
    g.add("design parses", derr is None, f"{DESIGN_REL}: {derr}" if derr else DESIGN_REL)
    if locked is None:
        return g.result()
    if "ml_mode" not in locked:
        g.add(D_MODE if stage == "design" else R_MODE, False, f"{LOCKED_REL} has no ml_mode")
        return g.result()
    (design_checks if stage == "design" else execution_checks)(g, locked["ml_mode"], design)
    return g.result()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if len(argv) != 2 or argv[0] not in ("design", "execution") or not os.path.isdir(argv[1]):
        print(USAGE, file=sys.stderr)
        return 2
    rec = run(argv[0], argv[1])
    print(json.dumps(rec, indent=2))
    return 0 if rec["result"] == PASS else 1


if __name__ == "__main__":
    sys.exit(main())
