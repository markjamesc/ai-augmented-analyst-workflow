"""Run the project model checks on the two isolated harness payloads."""
import json

from gates import ml_branch as ml, fragility
from gates.common import Gate, sha256_bytes, sha256_file, text
from .files import latest, read, require


def checked(g):
    errors = [c["check"] + " " + c["detail"] for c in g.checks if c["result"] != "PASS"]
    require(not errors, " / ".join(errors))


def flagged(score, record):
    if record.get("score_comparison", "ge") == "gt":
        return score > record["value"]
    return score >= record["value"]


CONDITIONS = {"require_every_group_improvement": "metrics", "require_lower_bound_gt_zero": "uncertainty"}


def agreed_conditions(record, md=None):
    """Hold the design to each acceptance condition named in the agreed decision."""
    for key in CONDITIONS.keys() & record.keys():
        require(type(record[key]) is bool, f"{key} must be true or false in model_decision")
        if md is not None:
            locked = md.get(CONDITIONS[key], {}).get(key, False)
            require(locked is record[key], f"ml_design.{CONDITIONS[key]}.{key} differs from the agreed rule")


def design(root, d, record):
    mode, md = d["ml_mode"], d["ml_design"]
    g = Gate("harness", root)
    ml.design_checks(g, mode, d, d["allowed_claim_types"])
    checked(g)
    require(md["metrics"]["min_improvement_over_baseline"] == record["minimum"]
            and md["metrics"].get("minimum_kind", "absolute") == record.get("minimum_kind", "absolute"),
            "Lock the same minimum improvement")
    agreed_conditions(record, md)
    require(md["baseline"]["kind"] in ml.BASELINE_METRICS, "Use a recomputable training baseline")
    require(md["identification"]["claim_type"] != "causal", "A predictive check cannot establish causality")
    digits = md.get("rounding_digits")
    require(type(digits) is int and 0 <= digits <= 14, "Lock rounding_digits for derived features and measured rates")
    split = md["split"]
    require(text(split.get("source_table")), "Declare split.source_table")
    if split["kind"] in ml.TEMPORAL_KINDS:
        start, end = ml._iso_date(split.get("train_end")), ml._iso_date(split.get("validation_end"))
        require(start and end and start < end, "Order ISO split dates")
    else:
        require(text(split.get("assignment_rule")) and text(split.get("partition_column")),
                "Document the deterministic partition rule and partition_column")
    engines = md["engines"]
    if mode == "A":
        require(set(engines) == {"track_a", "track_b"} and all(map(text, engines.values())),
                "Name both engines")
        if len({e.strip().lower() for e in engines.values()}) == 1:
            require(md["model_class"] in ("random_forest", "boosted_trees") and text(md.get("shared_engine_reason")),
                    "Use independent fitting engines or justify a shared seeded learner")
        require(record["above"] != record["below"], "Distinguish the two score actions")
        spec, = [x for x in d["reconciliation"]["outputs"] if x["name"] == "scores"]
        require(md["model_only"]["outputs"] == ["scores"] and md["model_only"]["score_fields"] == [".pred"]
                and len(spec["keys"]) == 1 and md["fallback_when_no_lift"] == record["fallback"]
                and d["decision_rule"]["fallback"] == record["fallback"], "Bind scores, unit key and fallback")
        require(md["metrics"]["primary"] != "accuracy", "Use numeric scores for threshold decisions")
    else:
        output = md["decision_output"]
        require(md["builder"] == "rb" and set(engines) == {"track_b"} and text(engines["track_b"])
                and output["path"] == "stage4/track_a_result.json"
                and output["reconciliation_output"] not in ("scores", "model_evidence"),
                "Mode B uses only Track B for fitting and a measured Track A decision output")
        if "tradeoffs" not in d["active_modes"]:
            ranges = fragility.declaration(root)
            require(ranges["status"] == "declared" and any("pointer" in i for i in ranges["rule"]["inputs"].values())
                    and all("pointer" not in item or
                    item["pointer"].startswith("/mode_outputs/"+output["reconciliation_output"]+"/")
                    for item in ranges["rule"]["inputs"].values()), "Bind the ordinary rule to measured rows")


def partition(day, split):
    return ("train" if day <= split["train_end"] else
            "validation" if day <= split["validation_end"] else "test")


def split_column(split):
    return split["time_column" if split["kind"] in ml.TEMPORAL_KINDS else "partition_column"]


def check_shares(db, split):
    from gates.feasibility import quote
    temporal = split["kind"] in ml.TEMPORAL_KINDS
    table = split["source_table"]
    column = split_column(split)
    require(column in {r[1] for r in db.execute(f"PRAGMA table_info({quote(table)})")},
            "Unknown split source column")
    counts = dict.fromkeys(ml.PARTITIONS, 0)
    for value, in db.execute(f"SELECT {quote(column)} FROM {quote(table)}"):
        if temporal:
            require(ml._iso_date(value), "Use ISO dates in the split source")
            value = partition(value, split)
        require(value in counts, "Unknown split partition")
        counts[value] += 1
    total = sum(counts.values())
    require(all(n and abs(n / total - split["proportions"][k]) <= split["proportion_tolerance"] + ml.SHARE_EPS
                for k, n in counts.items()), "Source split shares outside the design tolerance")


def sources(root, d, manifest):
    track = manifest["track"]
    helper = "stage4/"+track+"/ml_usage_log.R"
    paths = {r["path"]: r["reviewed_sha256"] for r in manifest["sources"]}
    if track == "track_a" and d["ml_mode"] == "B":
        require(not any(p.endswith("ml_usage_log.R") for p in paths), "Mode B helper forbidden on A")
        return
    opened = any(r["path"] == helper and r["class"] == "source"
                 for r in manifest["invocations"]["live"]["reads"])
    require(manifest["command"][0] == "Rscript" and paths.get(helper) == ml.helper_sha() and opened,
            "Stage and read shipped " + helper)


def looks(root, track):
    from .tracks import live_paths
    paths = live_paths(root / "stage4", track)
    paths += list((root / "gates/provenance").glob(f"*/{track}.live.output.json"))
    distinct = set()
    for path in paths:
        try:
            item = read(path)
            if isinstance(item, dict) and "model_evidence" in item:
                distinct.add(sha256_bytes(json.dumps(item["model_evidence"], sort_keys=True).encode()))
        except ValueError:
            continue  # A failed attempt may have produced no parseable evidence.
    return len(distinct)


def evaluate(root, d, saved, fresh, review, record, late):
    mode, md = d["ml_mode"], d["ml_design"]
    g = Gate("harness", root)
    ml.model_review(g, d, review)
    checked(g)
    rv = review["model_review"]
    reasons, disclosures, runs, reports = set(), set(), {}, {}
    if any(x["verdict"] != "accepted" for x in [rv["validity"], *rv["assumptions"]]):
        reasons.add("review_uncertain")
        disclosures.add(rv["disclosure"])
    if late:
        reasons.add("plan_locked_late")
    if md.get("shared_engine_reason"):
        disclosures.add(md["shared_engine_reason"])
    for track, engine in md["engines"].items():
        evidence = saved[track]["model_evidence"]
        require(evidence["engine"] == engine, "Use the locked engine")
        receipt = dict(evidence, design_ref=dict(sha256=sha256_file(latest(root / "stage3", "modes.json"))),
                       usage_helper=dict(path=ml.HELPER_REL, sha256=ml.helper_sha()))
        c = runs[track] = ml._Run(g, mode, d, track, receipt, fresh[track]["model_evidence"])
        for fn in (ml.r_split, ml.r_time, ml.r_group, ml.r_usage, ml.r_test_once, ml.r_features, ml.r_leak,
                   ml.r_predictions, ml.r_metrics, ml.r_repro, ml.r_recompute, ml.r_uncertainty, ml.r_claim):
            fn(g, c)
            checked(g)
        if c.split()["kind"] in ml.TEMPORAL_KINDS:
            for row in c.manifest:
                day = row["time_value"]
                expected = partition(day, c.split())
                require(row["partition"] == expected, "Wrong locked split date")
        if not receipt["lift_supported"]:
            reasons.add("no_lift")
        if any(s["status"] != "held" for s in receipt["assumptions_status"]):
            reasons.add("assumption_unresolved")
        if text(receipt.get("disclosure")):
            disclosures.add(receipt["disclosure"])
        count = looks(root, track)
        if count > 1:
            disclosures.add(f"Test looks {track}: {count}")
        sc = ml._scores(c)
        reports[track] = dict(engine=engine, primary=md["metrics"]["primary"], model=sc["model"],
                              baseline=sc["base"], interval=c.uncertainty, looks=count,
                              lift_supported=receipt["lift_supported"], assumptions=receipt["assumptions_status"])
    result = dict(reports=reports, disclosures=sorted(disclosures), reasons=sorted(reasons))
    if mode == "B":
        require("model_evidence" not in saved["track_a"], "Mode B forbids model evidence on A")
        result.update(state="supplementary")
        if "tradeoffs" not in d["active_modes"]:
            rule = fragility.declaration(root)["rule"]
            _, action, problem = fragility.baseline(rule, saved["track_a"])
            require(action and not problem, "Cannot determine ordinary action")
            result.update(action=action)
        return result
    ml.r_shared(g, runs, check_fallback=False)
    checked(g)
    spec, = [x for x in d["reconciliation"]["outputs"] if x["name"] == "scores"]
    key, = spec["keys"]
    tol = spec.get("tolerance", {})
    choices = []
    predictions = []
    for track, c in runs.items():
        pred = {r["row_id"]: r[".pred"] for r in c.predictions}
        predictions.append(pred)
        units = {}
        for row in saved[track]["mode_outputs"]["scores"]:
            require(type(row[key]) is int or text(row[key]), "Use stable integer or text unit keys")
            rid = str(row[key])
            require(set(row) == {key, ".pred"} and ml._num(row[".pred"]) and rid not in units,
                    "Supply one numeric score per unit")
            if rid in pred or key == "row_id":
                require(rid in pred and ml._score_matches(str(row[".pred"]), pred[rid], tol),
                        "Unverified score. Use a different key for a disjoint scoring population")
            high = flagged(row[".pred"], record)
            if rid in pred and flagged(float(pred[rid]), record) != high:
                reasons.add("builds_straddle_bar")
            units[rid] = record["above" if high else "below"]
        checked_count = len(units.keys() & pred.keys())
        reports[track].update(scores_checked=checked_count, scores_total=len(units))
        if checked_count != len(units):
            acceptance = rv.get("unchecked_scores", {}).get(track, {})
            require(acceptance.get("verdict") == "accepted" and text(acceptance.get("reason")),
                    "Require model_review.unchecked_scores acceptance for " + track)
            disclosures.add(f"{track}: {checked_count} of {len(units)} scores checked against test predictions. "
                            + acceptance["reason"])
        choices.append(units)
    a, b = predictions
    require(a.keys() == b.keys() and all(ml._score_matches(a[k], b[k], tol) for k in a),
            "Independent prediction mismatch")
    if choices[0] != choices[1]:
        reasons.add("builds_straddle_bar")
    fallback = bool(reasons)
    result.update(disclosures=sorted(disclosures), reasons=sorted(reasons), state="fallback" if fallback else "verified",
                  action=record["fallback"] if fallback else record["action"],
                  unit_actions=[dict(unit=k, action=record["fallback"] if fallback else v)
                                for k, v in choices[0].items()])
    return result
