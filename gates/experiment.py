"""Optional two-arm experiments in the project gates. No launch or monitoring."""
import csv
from datetime import datetime, timezone
import math
from pathlib import Path
import re
import sqlite3
from statistics import NormalDist

from gates import fragility, handoff, project_provenance as PP, sql_select_only, stakeholder as SH, techlock
from gates.common import csv_records, gate_record_read, ref_current, safe_rel, sha256_file, text

SUMMARY = "experiment_summary"
RESULT = "experiment_result"
COMPARE = "artifacts/stage3/reviews/second_designer_compare.json"
MANIFEST = "artifacts/stage3/source_gates/manifest.json"
ARMS = ("control", "treatment")
FIELDS = ["estimate", "lower", "upper"]
R_ONLY = dict(outputs=[RESULT], fixtures=["F-EXP-R"], interval_methods=["primary_effect"], decision_inputs=FIELDS)
NORMAL = NormalDist()
INVALID = (KeyError, ValueError, TypeError, ArithmeticError, AttributeError, IndexError, OSError, csv.Error, sqlite3.Error, handoff.Stop)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def number(x):
    return type(x) in (float, int) and math.isfinite(x)


def timestamp(s):
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    require(t.tzinfo is not None, "Use an ISO timestamp with zone")
    return t.astimezone(timezone.utc)


def check(g, label, fn, *args):
    try:
        value = fn(*args)
        require(value, "Missing or inconsistent declaration")
    except INVALID as exc:
        g.add(label, False, str(exc))
        return None
    g.add(label, True, "verified")
    return value


def agreement(doc, conv, lock):
    a = doc["experiment_agreement"]
    sid = a["statement"]
    cap = conv.captures[conv.statements[sid]["capture"]]
    return (set(a) == {"agreed", "statement"} and type(a["agreed"]) is bool
            and any(s.get("statement") == sid for s in doc["sources"])
            and cap["speaker"] == "stakeholder"
            and timestamp(cap["timestamp"]) < timestamp(conv.captures[lock["capture"]]["timestamp"]))


def agreement_checks(g, doc, conv, lock):
    if "experiment_agreement" in doc:
        check(g, "Experiment agreement in cited Stakeholder reply before lock", agreement, doc, conv, lock)


def locked_conversation(g, stage):
    ok, _, ref, record = gate_record_read(g.root, "G" + stage)
    require(ok, "Refresh the agreement stage")
    g.use(ref["path"])
    for path in (SH.SUBJECT[stage], SH.record_rel(stage), SH.lock_rel(stage)):
        require(g.use(path) in record["inputs"], "Agreement evidence must be locked")
    lock = PP.document(g.root, SH.lock_rel(stage))
    conv = SH.Conversation(PP.document(g.root, SH.record_rel(stage)), {}, "")
    require(lock["subject"] == g.use(SH.SUBJECT[stage]), "Refresh the subject lock")
    return conv, lock


def confirmed(g, stage, doc):
    conv, lock = locked_conversation(g, stage)
    return (agreement(doc, conv, lock)
            and doc["experiment_agreement"]["agreed"] is True)


def guards(p):
    return p["guardrails"] if isinstance(p["guardrails"], list) else []


def measures(p):
    return [p["primary_metric"], *guards(p), *p["balance"].get("covariates", [])]


def method(metric):
    return {"binary": "wald_unpooled", "continuous": "welch_t"}[metric["kind"]]


def complete(p, mode):
    require(mode == "None" and p["timing"] in ("planned", "already_run"), "Use a standalone experiment")
    a = p["assignment"]
    columns = [a[k] for k in ("table", "unit_column", "arm_column", "assigned_at_column")]
    if "filter" in a:
        columns.append(a["filter"]["column"])
        require(text(a["filter"]["value"]), "Specify the cohort value")
    require(len(set(columns[1:4])) == 3 and text(a["unit"]) and text(a["method"]) and all(re.fullmatch(r"[A-Za-z_]\w*", c) for c in columns),
            "Name the assignment unit, method, table and columns")
    arms = p["arms"]
    require(len(arms) == 2 and {r["id"] for r in arms} == set(ARMS)
            and all(text(r["value"]) and number(r["share"]) and 0 < r["share"] < 1 for r in arms)
            and len({r["value"] for r in arms}) == 2 and abs(sum(r["share"] for r in arms)-1) < 1e-12,
            "Declare distinct arms and allocation shares")
    m = p["primary_metric"]
    require(text(m["definition"]) and (m["missing_outcome"] == "unresolved" or
            (m["missing_outcome"] == "nonevent" and m["kind"] == "binary" and text(m["coverage_check"]))),
            "Define the metric and missing outcome treatment")
    require(method(m) == p["analysis"]["method"] and .8 <= p["analysis"]["interval_level"] <= .99,
            "Lock the method and interval")
    guard_spec = p["guardrails"]
    if not guards(p):
        require((guard_spec == [] and text(p.get("none_reason"))) or
                (isinstance(guard_spec, dict) and text(guard_spec.get("none_reason"))), "Explain absent guardrails")
    for row in guards(p):
        require(text(row["label"]) and number(row["max_harm"]) and row["max_harm"] > 0
                and row["on_breach"] in ("fallback", "report"), "Set each guardrail limit and response")
    b = p["balance"]
    if b.get("covariates"):
        require(isinstance(b["covariates"], list) and number(b["max_smd"]) and b["max_smd"] > 0
                and 0 < b["alpha"] < 1, "Set balance limits")
    else:
        require(text(b["not_available"]), "List baseline covariates or explain why unavailable")
    require(0 < p.get("srm_alpha", .001) < 1, "Invalid SRM level")
    ids = [x["id"] for x in measures(p)]
    require(all(text(i) for i in ids) and len(set(ids)) == len(ids)
            and all(method(x) for x in measures(p)) and all(type(x["higher_is_better"]) is bool for x in [m, *guards(p)]),
            "Use unique measure identifiers and explicit directions")
    segments = p["segments"]
    require(isinstance(segments, list) and all(text(s) for s in segments)
            and len(set(segments + ["all"])) == len(segments)+1, "Lock unique secondary segments")
    e = p["exclusions"]
    return e == {"policy": "itt"} or (e["policy"] == "pre_assignment" and isinstance(e["rules"], list)
                                        and e["rules"] and all(text(x) for x in e["rules"]))


def stopping(p):
    s = p["stopping"]
    require(timestamp(s["planned_start"]) < timestamp(s["planned_end"]), "Invalid observation window")
    if s["kind"] != "sequential":
        return s["kind"] in ("fixed_sample", "fixed_duration") and "looks" not in s
    require(s.get("boundary", "alpha_split") == "alpha_split" and isinstance(s["looks"], list),
            "Declare alpha-split sequential looks")
    last, alpha = 0, 0
    for look in s["looks"]:
        n, level = look["min_units"], look["interval_level"]
        require(type(n) is int and n >= 2 and n > last and .8 <= level < 1, "Increase per-arm look sizes")
        last, alpha = n, alpha + 1-level
    return (last >= max(p["sample_size"]["minimum_per_arm"].values())
            and alpha <= 1-p["analysis"]["interval_level"]+1e-12)


def power(p):
    size, metric = p["sample_size"], p["primary_metric"]
    base, minimum = size["baseline"], size["minimum_per_arm"]
    mde, target = size["mde"], size["power"]
    gap = mde - p["thresholds"][p["decision_bar"]["win"]["lower_above"]]
    estimate_cut = p["decision_bar"]["win"].get("estimate_at_least")
    if estimate_cut is not None:
        require(p["thresholds"][estimate_cut] < mde, "MDE must exceed the point estimate hurdle")
    require(text(base["source"]) and number(base["value"]) and number(mde) and mde > 0
            and gap > 0 and .8 <= target < 1 and set(minimum) == set(ARMS), "Check baseline, MDE minus bar and power")
    shares = {x["id"]: x["share"] for x in p["arms"]}
    ratio = shares["treatment"]/shares["control"]
    if metric["kind"] == "binary":
        c = base["value"]
        t = c + (mde if metric["higher_is_better"] else -mde)
        require(0 < c < 1 and 0 <= t <= 1, "Invalid event probability")
        variance = c*(1-c) + t*(1-t)/ratio
    else:
        require(number(base["sd"]) and base["sd"] > 0, "Supply baseline SD")
        variance = base["sd"]**2 * (1+1/ratio)
    level = (p["stopping"]["looks"][-1]["interval_level"] if p["stopping"]["kind"] == "sequential"
             else p["analysis"]["interval_level"])
    need = (NORMAL.inv_cdf((1+level)/2)+NORMAL.inv_cdf(target))**2 * variance/gap**2
    for arm, n in zip(ARMS, (need, need*ratio)):
        require(type(minimum[arm]) is int and minimum[arm] >= max(2, .95*n), f"{arm} needs about {math.ceil(n)}")
    return True


def bar(p, values):
    est, lo, hi = (round(values[k], 12) for k in FIELDS)
    if not p["primary_metric"]["higher_is_better"]:
        est, lo, hi = -est, -hi, -lo
    win, loss = p["decision_bar"]["win"], p["decision_bar"]["loss"]
    cuts = p["thresholds"]
    if lo > cuts[win["lower_above"]] and ("estimate_at_least" not in win or est >= cuts[win["estimate_at_least"]]):
        return "win"
    return "loss" if hi < cuts[loss["upper_below"]] else "inconclusive"


def read_rows(g, ref):
    require(ref_current(g.root, ref) and g.use(ref["path"]) == ref, "Stale experiment CSV")
    with open(safe_rel(g.root, ref["path"]), encoding="utf-8-sig", newline="") as stream:
        try:
            _, rows = csv_records(stream)
        except ValueError as exc:
            raise ValueError(f"Malformed experiment CSV: {exc}") from exc
    require(rows, "Malformed experiment CSV")
    return rows


def mapping(g, d, p):
    rule, cuts = d["decision_rule"], p["thresholds"]
    th = {x["id"]: x.get("value", x.get("number")) for x in d["decision_thresholds"]}
    win, loss = p["decision_bar"]["win"], p["decision_bar"]["loss"]
    require(set(rule["branches"]) == {"win", "loss", "fallback"} and rule["branches"] == p["actions"]
            and rule["fallback"] == p["actions"]["fallback"] != p["actions"]["win"]
            and set(win) <= {"lower_above", "estimate_at_least"} and set(loss) == {"upper_below"}
            and set(cuts) == set(win.values()) | set(loss.values())
            and all(number(v) and th[k] == v for k, v in cuts.items())
            and cuts[win["lower_above"]] >= 0 >= cuts[loss["upper_below"]], "Bind thresholds and Stage 1 actions")
    ranges = d.get("plausible_ranges")
    if ranges and ranges["status"] == "declared":
        rule = ranges["rule"]
        require({x["action"] for x in rule["branches"]} == {"win", "loss"} and rule["otherwise"] == "fallback"
                and {x["pointer"] for x in rule["inputs"].values()} == {"/"+k for k in FIELDS}
                and "action_pointer" not in rule, "Use the three primary fields and experiment branches")
        fixture = next((x for x in d["fixtures"] if x["id"] == "F-EXP-R"), {})
        rows = read_rows(g, fixture["worked_answer"])
        row = next((r for r in rows if r["measure"] == p["primary_metric"]["id"] and r["segment"] == "all"), {})
        values = {k: float(row[k]) for k in FIELDS}
        outcome = bar(p, values)
        return fragility.calculate(ranges, values)["baseline_action"] == ("fallback" if outcome == "inconclusive" else outcome)
    return True


def causal(d, exp, valid):
    rules = [r for r in d["judgment_rules"] if r["id"] == exp["effect_rule"]]
    return (len(rules) == 1 and valid(rules[0]) and rules[0]["causal_design"]["kind"] == "randomized"
            and {SUMMARY, RESULT} <= {x["output"] for x in rules[0]["applies_when"]})


def contracts(d, exp, p):
    outputs = d["reconciliation"]["outputs"]
    by_name = {x["name"]: x for x in outputs}
    fx = {x["id"]: x for x in d["fixtures"]}
    declared = [x for x in d["interval_methods"] if x["id"] == "primary_effect"]
    require(len(by_name) == len(outputs) and exp["r_only"] == R_ONLY and not d.get("ml_design")
            and len(declared) == 1 and declared[0]["estimate"] == p["primary_metric"]["id"]
            and p["analysis"]["method"] == declared[0]["method"]
            and set(FIELDS) <= set(d["decision_rule"]["inputs"]), "Bound R-only items and declare interval and inputs")
    for name, fid, keys, fields in [(SUMMARY, "F-EXP-S", ["arm", "segment", "measure"], ["total", "sum_squares"]),
                                    (RESULT, "F-EXP-R", ["measure", "segment"], FIELDS)]:
        for item in (by_name[name], fx[fid]):
            require(item["keys"] == keys, f"Check {name} keys")
            tol = item.get("tolerance", {})
            continuous = name == SUMMARY and any(m["kind"] == "continuous" for m in measures(p))
            if not tol and name == SUMMARY and not continuous:
                continue
            require(set(tol["fields"]) == set(fields) and 0 <= tol["absolute_tolerance"] <= 1e-9
                    and 0 <= tol.get("relative_tolerance", 0) <= (1e-12 if continuous else 0), f"Check {name} tolerance")
    return fx["F-EXP-S"]["applies_when_fails"] is True


def accepted(review, mode=None):
    r = review["experiment_review"]
    return r["verdict"] == "accepted" and text(r["reason"]) and (mode is None or r["mode"] == mode)


def project_design(g, d, mode, valid):
    docs = {s: PP.document(g.root, SH.SUBJECT[s]) for s in ("1", "2")}
    records = [s for s in docs if "experiment_agreement" in docs[s]]
    if "experiment" not in d:
        if any(isinstance(docs[s]["experiment_agreement"], dict)
               and docs[s]["experiment_agreement"].get("agreed") is True for s in records):
            g.add("Experiment: choice recorded", False, "Select randomized or explain none")
        return
    exp = d["experiment"]
    if not isinstance(exp, dict) or exp.get("mode") not in ("none", "randomized"):
        g.add("Experiment: design complete", False, "Choose none or randomized")
        return
    check(g, "Second Designer compare experiment choice", accepted, PP.document(g.root, COMPARE), exp["mode"])
    if exp["mode"] == "none":
        g.add("Experiment: choice recorded", text(exp.get("reason")) and set(exp) == {"mode", "reason"}, "Explain none")
        return
    stage = records[-1] if records else "2"
    check(g, "Experiment: Stakeholder agreement precedes a Stage 1 or 2 lock", confirmed, g, stage, docs[stage])
    ref = exp.get("design")
    if not (ref_current(g.root, ref) and re.fullmatch(r"artifacts/stage3/experiment_design(?:_v\d+)?\.json", ref["path"])
            and isinstance(d.get("review_subjects"), list) and ref["path"] in d["review_subjects"] and g.use(ref["path"]) == ref):
        g.add("Experiment: design complete", False, "Bind and review the current experiment design")
        return
    g.extra["experiment_plan"] = ref
    p = PP.document(g.root, ref["path"])
    check(g, "Experiment: design complete", complete, p, mode)
    check(g, "Experiment: sample size supports the decision bar", power, p)
    check(g, "Experiment: stopping rule locked", stopping, p)
    check(g, "Experiment: randomized causal rule", causal, d, exp, valid)
    check(g, "Experiment: decision bar maps to the locked decision rule", mapping, g, d, p)
    check(g, "Experiment: outputs and R-only comparisons bounded", contracts, d, exp, p)


def design_locks(g, ref, key="experiment_plan"):
    current = PP.document(g.root, PP.LOCK)
    require(ref == current[key] and ref in current["subjects"] and g.use(PP.LOCK)["sha256"], "Current lock must bind this plan")
    withdrawals = {}
    if key == "experiment_plan":
        for path in (Path(g.root) / "artifacts/techlock/superseded").glob("stage3_*.json"):
            # Supersede preserves the receipt bytes and records UTC in the filename.
            withdrawals[sha256_file(path)] = path
    candidates = []
    for path in (Path(g.root) / "artifacts/techlock/history").glob("stage3_*.json"):
        rel = path.relative_to(g.root).as_posix()
        r = PP.document(g.root, rel)
        if (r.get("history") != {"path": rel} or r.get("stage") != "3" or r.get("run") != current["run"]
                or r.get("mode") != current["mode"]):
            continue
        digest = sha256_file(path)
        line = techlock._ledger_line_for(handoff.ledger_path(g.root), digest, r["mode"])
        if line:
            g.use(rel)
            binds = r.get(key) == ref and ref in r.get("subjects", [])
            withdrawn = None
            if digest in withdrawals:
                copy = withdrawals[digest]
                g.use(copy.relative_to(g.root).as_posix())
                withdrawn = datetime.strptime(copy.name.split("_")[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            candidates.append((timestamp(r["locked_at_utc"]), line, binds, withdrawn))
    require(any(lock[2] for lock in candidates), "No completed Stage 3 lock binds these commitments")
    return candidates


def external_assignments(g, p, outputs):
    """External connectors cannot be reopened here. Reconcile and review the raw SQL census."""
    summary = read_rows(g, outputs["outputs"]["sql"][SUMMARY])
    rows = [r for r in summary if r["segment"] == "all" and r["measure"] == p["primary_metric"]["id"]]
    require(len(rows) == 2 and {r["arm"] for r in rows} == set(ARMS), "Missing external assignment counts")
    counts = {r["arm"]: int(r["source_assigned"]) for r in rows}
    require(min(counts.values()) > 0 and all(int(r["source_distinct"]) == sum(counts.values())
            and int(r["source_invalid"]) == 0 for r in rows), "Check distinct units, blank keys and unknown arms")
    starts, ends = [timestamp(r["first_assigned_at"]) for r in rows], [timestamp(r["last_assigned_at"]) for r in rows]
    require(all(a <= b for a, b in zip(starts, ends)), "Invalid assignment window")
    enrollment = []
    if p["stopping"]["kind"] == "sequential":
        for i, _ in enumerate(looks(outputs)[:-1], 1):
            seen = {r["arm"]: int(r[f"assigned_at_look_{i}"]) for r in rows}
            require(all(0 <= seen[k] <= counts[k] for k in ARMS), "Invalid look counts")
            enrollment.append(seen)
    g.extra["experiment_assignment_source"] = "reviewed_sql"
    return counts, min(starts), max(ends), enrollment


def assignments(g, p, outputs):
    db = PP.document(g.root, MANIFEST)["database"]
    g.use(MANIFEST)
    snap = db["snapshot"]
    require(all(snap[k] == outputs["snapshot"][k] for k in ("id", "sha256")), "Wrong assignment snapshot")
    if db["engine"] == "external":
        return external_assignments(g, p, outputs)
    require(db["engine"] == "sqlite" and g.use(snap["path"])["sha256"] == snap["sha256"],
            "Use the verified SQLite assignment snapshot")
    query = assignment_query(p)
    _, rows, total, identity = sql_select_only.run_sqlite_identified(
        safe_rel(g.root, snap["path"]), query, snap["id"], max_rows=1000000)
    require(identity == dict(id=snap["id"], sha256=snap["sha256"]) and rows and total == len(rows),
            "Verify assignment query coverage")
    return assignment_rows(p, outputs, rows)


def assignment_query(p):
    a = p["assignment"]
    table, unit, arm, at = (a[k] for k in ("table", "unit_column", "arm_column", "assigned_at_column"))
    where = ""
    if "filter" in a:
        f = a["filter"]
        value = f["value"].replace("'", "''")
        where = f" WHERE [{f['column']}] = '{value}'"
    # Group by timestamp as well as arm so offsets and invalid dates cannot hide behind a lexical minimum.
    query = f"""SELECT [{arm}], [{at}], count(*), count(distinct [{unit}]),
               sum(case when length(trim([{unit}])) > 0 then 1 else 0 end),
               (SELECT count(distinct [{unit}]) FROM [{table}]{where})
               FROM [{table}]{where} GROUP BY [{arm}], [{at}]"""
    return query


def assignment_rows(p, outputs, rows):
    require(rows, "Missing assignments")
    names = {r["value"]: r["id"] for r in p["arms"]}
    counts, times = dict.fromkeys(ARMS, 0), []
    prior_looks = looks(outputs)[:-1] if p["stopping"]["kind"] == "sequential" else []
    enrollment = [dict.fromkeys(ARMS, 0) for _ in prior_looks]
    for value, at, n, unique, filled, distinct in rows:
        require(n == unique == filled and str(value) in names, "Unknown arm or duplicate/blank unit")
        counts[names[str(value)]] += n
        times.append(timestamp(at))
        for t, seen in zip(prior_looks, enrollment):
            if times[-1] <= t:
                seen[names[str(value)]] += n
    require(sum(counts.values()) == distinct and min(counts.values()) > 0, "Check both arms and unique assignment")
    return counts, min(times), max(times), enrollment


def looks(outputs):
    times = []
    for row in outputs["experiment_looks"]:
        t = timestamp(row["at"])
        require(text(row["by"]) and row["purpose"] in ("safety", "effect") and t <= datetime.now(timezone.utc),
                "Identify each completed look")
        if row["purpose"] == "effect":
            times.append(t)
    require(times and times == sorted(times), "Record effect looks in order")
    return times


def layout(p, summary, results):
    primary = p["primary_metric"]["id"]
    expected = {(m["id"], "all") for m in measures(p)} | {(primary, s) for s in p["segments"]}
    data = {(r["measure"], r["segment"], r["arm"]): r for r in summary}
    require(len(data) == len(summary) and set(data) == {(*k, arm) for k in expected for arm in ARMS},
            "Supply exactly the locked arm summaries")
    expected -= {(m["id"], "all") for m in p["balance"].get("covariates", [])}
    rows = {(r["measure"], r["segment"]): r for r in results}
    require(len(rows) == len(results) and expected <= rows.keys(), "Missing or duplicate results")
    for key, row in rows.items():
        require(row["status"] == ("locked" if key in expected else "exploratory")
                and (key == (primary, "all") or row["bar_result"] == "not_applicable"),
                "Only the locked primary can determine the action")
    return data, rows


def moments(row, kind):
    assigned, excluded, n = (int(row[k]) for k in ("units_assigned", "units_excluded", "units_known"))
    total, squares = float(row["total"]), float(row["sum_squares"])
    require(0 <= n <= assigned-excluded <= assigned and number(total) and number(squares)
            and squares >= 0 and (n or total == squares == 0), "Impossible summary")
    mean = total/max(n, 1)
    residual = squares - total*mean
    require(residual >= -1e-10*max(1, squares), "Negative variance")
    if kind == "binary":
        require(total.is_integer() and 0 <= total <= n and squares == total, "Invalid event counts")
        variance = mean*(1-mean)
    else:
        variance = max(0, residual)/max(1, n-1)
    return n, mean, variance


def account(g, p, outputs, data):
    return account_rows(p, data, assignments(g, p, outputs))


def account_rows(p, data, assigned):
    counts, start, end, enrollment = assigned
    primary = p["primary_metric"]
    retained = {}
    stats = {}
    kinds = {m["id"]: m["kind"] for m in measures(p)}
    for (measure, segment, arm), row in data.items():
        n, e = int(row["units_assigned"]), int(row["units_excluded"])
        if segment == "all":
            require(n == counts[arm] and retained.setdefault(arm, n-e) == n-e, "Dropped or inconsistent assignments")
        else:
            require(n <= counts[arm], "Segment exceeds population")
        require(e == 0 or p["exclusions"]["policy"] == "pre_assignment", "ITT excludes no units")
        stat = moments(row, kinds[measure])
        if measure == primary["id"] and primary["missing_outcome"] == "nonevent":
            require(stat[0] == n-e, "Check absence coverage")
        stats[measure, segment, arm] = stat
    return counts, retained, stats, start, end, enrollment


def t_critical(level, df):
    """Invert the central t probability by Simpson quadrature on a bounded angle."""
    # At large df the angular density concentrates near zero. The t quantile
    # expansion avoids both under-sampling that peak and subtracting large logs.
    if df >= 10000:
        z = NORMAL.inv_cdf((1+level)/2)
        return (z + (z**3+z)/(4*df) + (5*z**5+16*z**3+3*z)/(96*df**2)
                + (3*z**7+19*z**5+17*z**3-15*z)/(384*df**3))
    norm = math.exp(math.lgamma((df+1)/2)-math.lgamma(df/2))/math.sqrt(math.pi)
    low, high = 0., math.pi/2
    steps = 512
    for _ in range(52):
        mid = (low+high)/2
        h = mid/steps
        area = sum((1 if i in (0, steps) else 4 if i % 2 else 2) *
                   math.cos(i*h)**(df-1) for i in range(steps+1))
        if 2*norm*h*area/3 < level:
            low = mid
        else:
            high = mid
    return math.sqrt(df)*math.tan((low+high)/2)


def interval(pair, kind, level):
    (nc, c, vc), (nt, t, vt) = pair
    if min(nc, nt) < (1 if kind == "binary" else 2):
        return None
    a, b = vc/nc, vt/nt
    z = NORMAL.inv_cdf((1+level)/2)
    if kind == "continuous" and a+b:
        df = (a+b)**2 / (a*a/(nc-1)+b*b/(nt-1))
        z = t_critical(level, df)
    margin = z * math.sqrt(a+b)
    return dict(estimate=t-c, lower=t-c-margin, upper=t-c+margin)


def mismatch(counts, share, alpha):
    n = sum(counts.values())
    return not n or math.erfc(abs(counts["treatment"]-n*share)/math.sqrt(2*n*share*(1-share))) < alpha


def imbalance(pair, balance):
    (n, c, a), (m, t, b) = pair
    diff = abs(t-c)
    se = math.sqrt(a/n+b/m)
    return (diff > balance["max_smd"] * math.sqrt((a+b)/2)
            and (not se or math.erfc(diff/(math.sqrt(2)*se)) < balance["alpha"]/len(balance["covariates"])))


def evaluate(p, account_data, rows, times, locks, outputs):
    counts, retained, stats, start, end, enrollment = account_data
    reasons, breaches = [], []
    s = p["stopping"]
    level = p["analysis"]["interval_level"]
    minimum = p["sample_size"]["minimum_per_arm"]
    early, late = timestamp(s["planned_start"]), timestamp(s["planned_end"])
    if start < early or end > late:
        reasons.append("assignment_outside_window")
    peek = times[-1] < end or times[0] < start
    if s["kind"] == "sequential":
        plan = s["looks"]
        look = plan[min(len(times), len(plan))-1]
        minimum = dict.fromkeys(ARMS, look["min_units"])
        level = look["interval_level"]
        peek |= len(times) > len(plan) or times[-1] > late or len(set(times)) != len(times)
        peek |= any(min(seen.values()) < step["min_units"] for seen, step in zip(enrollment, plan))
    else:
        peek |= len(times) != 1 or (s["kind"] == "fixed_duration" and times[0] < late)
    # A later pre-launch lock can withdraw a plan. Ledger order breaks timestamp ties.
    cutoff = min(start, times[0])
    last = max((lock for lock in locks if lock[0] < cutoff), default=None)
    # Supersede records whole seconds. A same-second copy may be the
    # post-assignment snapshot freeze, so count only clearly earlier withdrawals.
    withdrawn = last and len(last) > 3 and last[3] and last[3] < cutoff.replace(microsecond=0)
    if p["timing"] == "already_run" or not last or not last[2] or withdrawn:
        reasons.append("design_locked_late")
    if peek:
        reasons.append("peeked")
    if any(retained[a] < minimum[a] for a in ARMS):
        reasons.append("underpowered")
    share = next(r["share"] for r in p["arms"] if r["id"] == "treatment")
    if any(mismatch(c, share, p.get("srm_alpha", .001)) for c in (counts, retained)):
        reasons.append("srm")
    if not p["balance"].get("covariates"):
        reasons.append("balance")
    primary = p["primary_metric"]["id"]
    for metric in measures(p):
        key = metric["id"], "all"
        pair = [stats[metric["id"], "all", a] for a in ARMS]
        missing = any(stat[0] != retained[a] for stat, a in zip(pair, ARMS))
        if key not in rows:
            if missing or min(retained.values()) < 2 or imbalance(pair, p["balance"]):
                reasons.append("balance")
            continue
        if missing:
            reasons.append("outcomes_incomplete")
        for segment in (["all", *p["segments"]] if key[0] == primary else ["all"]):
            row = rows[key[0], segment]
            values = interval([stats[key[0], segment, a] for a in ARMS], metric["kind"], level)
            require(row["method"] == method(metric) and float(row["interval_level"]) == level,
                    "Wrong interval method or level")
            if values is None:
                require(all(row[k] == "NA" for k in FIELDS), "Unavailable intervals must be NA")
                if segment == "all":
                    reasons.append("outcomes_incomplete")
            else:
                require(all(abs(float(row[k])-v) <= 1e-9 for k, v in values.items()), "Effect or interval differs")
            if segment != "all":
                continue
            if key[0] == primary:
                decision = bar(p, values) if values else "inconclusive"
                require(row["bar_result"] == decision, "Incorrect primary bar result")
                for impl in ("ra", "rb"):
                    printed = outputs["decision_inputs"][impl]
                    require(all(abs(float(printed[k])-v) <= 1e-9 for k, v in (values or {}).items()),
                            "Printed inputs differ from the primary result")
            elif values:
                harm = round(values["estimate"] * (-1 if metric["higher_is_better"] else 1), 12)
                if harm > metric["max_harm"]:
                    breaches.append(metric["id"])
                    if metric["on_breach"] == "fallback":
                        reasons.append("guardrail:" + metric["id"])
    if not reasons and decision == "inconclusive":
        reasons.append("inconclusive")
    return dict(state="fallback" if reasons else decision, reasons=list(dict.fromkeys(reasons)), breaches=breaches)


def read_tables(g, p, outputs):
    refs = outputs["outputs"]
    for name, tracks in ((RESULT, ("ra", "rb")), (SUMMARY, PP.IMPLEMENTATIONS)):
        paths = {Path(safe_rel(g.root, refs[i][name]["path"])).resolve() for i in tracks}
        require(len(paths) == len(tracks), "Use independent output files")
    return layout(p, *(read_rows(g, refs["ra"][name]) for name in (SUMMARY, RESULT)))


def compute(g, d, outputs):
    ref = d["experiment"]["design"]
    require(ref_current(g.root, ref) and g.use(ref["path"]) == ref, "Stale experiment plan")
    p = PP.document(g.root, ref["path"])
    prefix = "Experiment run: "
    times = check(g, prefix+"looks recorded", looks, outputs)
    locks = check(g, prefix+"design lock history found", design_locks, g, ref)
    tables = check(g, prefix+"locked metrics and segments only", read_tables, g, p, outputs)
    if not tables:
        return
    data, rows = tables
    counted = check(g, prefix+"every assigned unit accounted for", account, g, p, outputs, data)
    if times and locks and counted:
        state = check(g, prefix+"effect and interval recomputed", evaluate, p, counted, rows, times, locks, outputs)
        if state:
            return p, rows, state


def active(d):
    return isinstance(d.get("experiment"), dict) and d["experiment"].get("mode") == "randomized"


def verified_builds(g, outputs):
    require(g.extra.get("provenance_verdict") == "PASS", "Supply verified manifests for all tracks")
    sources = []
    for impl in ("ra", "rb"):
        ref = outputs["provenance"]["manifests"][impl]
        manifest = PP.document(g.root, ref["path"])
        sources.append({s["reviewed_sha256"] for s in manifest["sources"] if s["path"].lower().endswith(".r")})
    require(sources[0] - sources[1] and sources[1] - sources[0], "Bind each independent R implementation")
    return True


def project_execution(g, d, outputs, review):
    if not active(d):
        return
    check(g, "Experiment run: execution provenance verified", verified_builds, g, outputs)
    result = check(g, "Experiment run: locked inputs", compute, g, d, outputs)
    check(g, "Experiment run: reviewer verdict", accepted, review)
    if g.extra.get("experiment_assignment_source") == "reviewed_sql":
        g.add("Experiment run: external census reviewed",
              isinstance(review, dict) and isinstance(review.get("experiment_review"), dict)
              and review["experiment_review"].get("sql_assignment_confirmed") is True,
              "Confirm the SQL assignment counts against the external source")
    if result:
        p, rows, state = result
        g.extra["experiment"] = state
        if "plausible_ranges" in d:
            row = rows[p["primary_metric"]["id"], "all"]
            values = {k: float(row[k]) for k in FIELDS if row[k] != "NA"}
            g.extra["experiment_fragility"] = fragility.calculate(d["plausible_ranges"], values)


def findings(claims, rule, rows, primary, state, evidence, extra=()):
    main = set()
    unsafe = {"srm", "balance", "outcomes_incomplete", "design_locked_late"} & set(state["reasons"])
    for c in claims:
        if c.get("type") == "recommendation":
            continue
        ground = c.get("ground", {})
        if (c.get("rule") != rule and ground.get("ref") != rule and "result_row" not in c
                and evidence not in c.get("evidence", []) and c.get("type") != "causal"):
            continue
        ref = c["result_row"]
        key = ref["measure"], ref["segment"]
        row = rows[key]
        require(c["rule"] == rule and evidence in c["evidence"], "Cite the verified result and effect rule")
        if c["type"] == "causal":
            require(not unsafe and ground["type"] == "locked-rule" and ground["ref"] == rule
                    and {RESULT, SUMMARY} <= set(ground["applies_when_checked"])
                    and row["status"] == "locked", "Causal premise not met")
        if row["status"] == "exploratory":
            require(re.search(r"exploratory|post hoc", c["quote"], re.I), "Label exploratory findings")
        if key == (primary, "all"):
            main.add(c["id"])
    traces = [set(c["trace"]["findings"]) for c in claims if c["type"] == "recommendation"]
    return all(ids <= main.union(extra) and ids.intersection(main) for ids in traces)


def disclosures(p, state, texts):
    body = "\n".join(t or "" for t in texts.values()).lower()
    lines = {re.sub(r"^[-*+]\s+", "", line.strip()).replace("**", "").rstrip(".") for line in body.splitlines()}
    return (all(re.search(r"(?<!\w)"+re.escape(r.lower())+r"(?!\w)", body) for r in state["reasons"])
            and all(f"breach: {m['label'].lower()}".rstrip(".") in lines
                    for m in guards(p) if m["id"] in state["breaches"])
            and (p["timing"] != "already_run" or "locked after the experiment ran" in body))


def finish_checks(g, d, claims, texts, tradeoff=None):
    if not active(d):
        return
    outputs = PP.document(g.root, PP.OUTPUTS)
    ok, _, ref, record = gate_record_read(g.root, "G4c")
    result = check(g, "Experiment finish: verified inputs", compute, g, d, outputs)
    if not result:
        return
    p, rows, state = result
    branch, extra = tradeoff or (state["state"], ())
    if ok:
        g.use(ref["path"])
    recs = [c for c in claims if isinstance(c, dict) and c.get("type") == "recommendation"]
    g.add("Experiment finish: recommendation follows the experiment state",
          ok and g.use(PP.OUTPUTS) in record["inputs"] and record.get("experiment") == state and recs
          and all(isinstance(c.get("trace"), dict) and c["trace"].get("applied_branch") == branch
                  and c["trace"].get("action") == p["actions"][branch] for c in recs), str(state))
    check(g, "Experiment finish: findings use the locked primary result", findings, claims, d["experiment"]["effect_rule"],
          rows, p["primary_metric"]["id"], state, outputs["outputs"]["ra"][RESULT], extra)
    check(g, "Experiment finish: required disclosures present", disclosures, p, state, texts)
