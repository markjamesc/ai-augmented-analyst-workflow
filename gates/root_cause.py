"""Optional, predeclared decomposition of a change in one metric."""
from collections import defaultdict
from datetime import date, timedelta
from math import fsum, isfinite
from pathlib import Path
import re

from gates import experiment as E, ml_branch, project_provenance as PP
from gates.common import gate_record_read, ref_current, safe_rel, text
from gates.experiment import check, number, read_rows, require

COVERAGE = "root_cause_coverage"
RESULT = "root_cause_result"
PERIODS = ("baseline", "comparison")
COUNTS = ["numerator", "denominator"]
BASES = [p + "_" + k for p in PERIODS for k in COUNTS]
EFFECTS = ["mix_effect", "rate_effect", "contribution"]
ALL = ("all", "all")
RUN = "Root cause run: "
FINISH = "Root cause finish: "


def active(d):
    return isinstance(d.get("root_cause"), dict) and d["root_cause"].get("mode") == "decompose"


def iso(s):
    day = date.fromisoformat(s)
    require(day.isoformat() == s, "Use ISO calendar dates")
    return day


def calendar(p):
    """Map period and bucket to expected activity, including explicit closures."""
    windows = p["periods"]
    monthly = windows["grain"] == "month"
    require(monthly or windows["grain"] == "day", "Choose day or month")
    closed = p.get("closed", {})
    days, dates = closed.get("weekdays", []), closed.get("dates", [])
    require(("closed" not in p or text(closed["reason"])) and isinstance(days, list)
            and all(type(i) is int and 1 <= i <= 7 and not monthly for i in days)
            and isinstance(dates, list) and all(iso(s) for s in dates), "Explain closed buckets")
    buckets, spans = {}, {}
    for name in (*PERIODS, "check"):
        window = windows[name]
        if name == "check" and "not_available" in window:
            require(set(window) == {"not_available"} and text(window["not_available"]), "Explain missing check")
            continue
        start, end = iso(window["start"]), iso(window["end"])
        require(start <= end and text(window["basis"]), "Give ordered dates and a basis")
        spans[name] = start, end
        if monthly:
            require(start.day == end.day == 1, "Use first-of-month bucket keys")
        day = start
        while True:
            buckets[name, day.isoformat()] = day.isoweekday() not in days and day.isoformat() not in dates
            if day == end:
                break
            day = (day.replace(day=28) + timedelta(days=4)).replace(day=1) if monthly else day + timedelta(days=1)
        require(any(v for (n, _), v in buckets.items() if n == name), "Each period needs an open bucket")
    start, end = spans["comparison"]
    require(spans["baseline"][1] < start, "Baseline must precede comparison")
    if "check" in spans:
        a, b = spans["check"]
        require((a, b) != spans["baseline"] and (b < start or a > end), "Use a distinct, nonoverlapping check")
    return buckets


def identifiers(items):
    ids = {x["id"] for x in items}
    require(isinstance(items, list) and ids and len(ids) == len(items)
            and all(text(i) and i == i.strip() and "\n" not in i for i in ids), "Use unique written ids")
    return ids


def checklist(g, d, ref):
    require(ref_current(g.root, ref) and re.fullmatch(r"artifacts/stage3/root_cause_plan(?:_v\d+)?\.json", ref["path"])
            and isinstance(d["review_subjects"], list) and ref["path"] in d["review_subjects"]
            and g.use(ref["path"]) == ref, "Bind the reviewed plan")
    return validate_plan(d, PP.document(g.root, ref["path"]))


def validate_plan(d, p):
    m = p["metric"]
    require(text(m["id"]) and text(m["definition"]) and m["kind"] in ("total", "ratio")
            and m["direction"] in ("increase", "decrease") and p["method"] == "midpoint_mix_rate", "Define the change")
    calendar(p)
    dims = identifiers(p["dimensions"])
    require("all" not in dims and all(text(x["definition"]) for x in p["dimensions"]), "Define dimensions")
    identifiers(p["explanations"])
    testable = False
    for e in p["explanations"]:
        require(text(e["statement"]), "State each candidate explanation")
        if "untestable_reason" in e:
            require(text(e["untestable_reason"]) and "predicts" not in e and "branch" not in e, "Explain the limit")
            continue
        testable = True
        require(text(e["branch"]) and e["branch"] != "unexplained" and isinstance(e["predicts"], list)
                and e["predicts"] and all(x["dimension"] in dims and text(x["value"])
                                          and x["component"] in ("mix", "rate") for x in e["predicts"]), "Predict locked cells")
    bar, q, c = p["min_contribution"], p["data_checks"], p["causal_claim"]
    threshold, = [r.get("value", r.get("number")) for r in d["decision_thresholds"]
                  if r["id"] == bar["threshold"]]
    require(testable and text(bar["threshold"]) and number(bar["value"]) and number(threshold)
            and threshold == bar["value"] > 0,
            "Lock a positive decision threshold and a testable explanation")
    require(type(q["min_records"]) is int and q["min_records"] >= 1 and number(q["max_unknown_share"])
            and 0 <= q["max_unknown_share"] < 1 and number(q["max_volume_shift"]) and q["max_volume_shift"] > 0
            and q["on_volume_shift"] in ("fallback", "report"), "Specify data quality limits")
    require(type(c["supported"]) is bool and text(c["rule" if c["supported"] else "reason"])
            and (c["supported"] or "rule" not in c), "State causal support")
    return p


def rules(d, p, valid):
    rid = d["root_cause"]["rule"]
    causal = p["causal_claim"].get("rule") if p["causal_claim"]["supported"] else None
    for key in {rid, causal} - {None}:
        rule, = [r for r in d["judgment_rules"] if r["id"] == key]
        require({RESULT, COVERAGE} <= {a["output"] for a in rule["applies_when"]}, "Check both outputs")
        require(valid(rule) if key == causal else "causal" not in rule["claim_types"], "Check the causal design")
    return text(rid)


def mapping(decision, p):
    branches = decision["branches"]
    return branches["unexplained"] == decision["fallback"] and all(
        text(branches[e["branch"]]) for e in p["explanations"] if "branch" in e)


def contracts(g, d, p):
    return validate_contracts(d, p, lambda fx: read_rows(g, fx["worked_answer"]))


def validate_contracts(d, p, worked):
    outputs = d["reconciliation"]["outputs"]
    identifiers(d["fixtures"])
    require(len({x["name"] for x in outputs}) == len(outputs), "Use distinct outputs")
    cap = min(1e-6, p["min_contribution"]["value"] / 1000)
    for name, fid, keys, fields in [(RESULT, "F-RC-R", ["dimension", "value"], BASES + EFFECTS),
                                    (COVERAGE, "F-RC-D", ["period", "bucket"], COUNTS)]:
        out, = [x for x in outputs if x["name"] == name]
        fx, = [x for x in d["fixtures"] if x["id"] == fid]
        for item in (out, fx):
            require(item["keys"] == keys, "Check keys for " + name)
            if "tolerance" in item:
                tol = item["tolerance"]
                require(isinstance(tol["fields"], list) and set(tol["fields"]) <= set(fields)
                        and 0 <= tol["absolute_tolerance"] <= cap and 0 <= tol.get("relative_tolerance", 0) <= 1e-9,
                        "Bound numeric tolerance for " + name)
        rows = worked(fx)
        if name == RESULT:
            table = dimensions(rows, {r["dimension"] for r in rows} - {"all"})
            require(len(table) > 1 and reconcile(table, p["metric"]["kind"]) and method(table), "Check worked effects")
        else:
            closed = p.get("closed", {})
            require(fx["applies_when_fails"] is True and any(
                int(r["records"]) == int(r["unknown"]) == 0 and float(r["numerator"]) == 0
                and float(r["denominator"]) == (p["metric"]["kind"] == "total")
                and iso(r["bucket"]).isoweekday() not in closed.get("weekdays", [])
                and r["bucket"] not in closed.get("dates", []) for r in rows), "Exercise an empty expected bucket")
    return True


def project_design(g, d, mode, valid):
    if "root_cause" not in d:
        return
    choice = d["root_cause"]
    declined = (isinstance(choice, dict) and choice.get("mode") == "none"
                and set(choice) == {"mode", "reason"} and text(choice["reason"]))
    if not g.add("Root cause: choice recorded", active(d) or declined, "Choose decompose or explain none"):
        return
    check(g, "Second Designer compare root-cause choice", accepted, PP.document(g.root, E.COMPARE), choice["mode"])
    if not active(d):
        return
    exp = d.get("experiment", {})
    g.add("Root cause: runs alone", mode == "None" and not d.get("ml_design") and isinstance(exp, dict)
          and exp.get("mode", "none") == "none", "Use a standalone decomposition")
    p = check(g, "Root cause: checklist complete", checklist, g, d, choice.get("design"))
    if p:
        g.extra["root_cause_plan"] = choice["design"]
        check(g, "Root cause: contribution and causal rules", rules, d, p, valid)
        check(g, "Root cause: explanations map to the decision rule", mapping, d.get("decision_rule"), p)
        check(g, "Root cause: outputs and fixtures bounded", contracts, g, d, p)


def accepted(review, mode=None):
    r = review["root_cause_review"]
    return r["verdict"] == "accepted" and text(r["reason"]) and (
        r["mode"] == mode if mode else type(r["definitions_stable"]) is bool)


def numeric(row, fields):
    values = [float(row[k]) for k in fields]
    require(all(map(isfinite, values)), "Use finite numbers")
    return values


def dimensions(rows, dims):
    table = {}
    for r in rows:
        k = dim, value = r["dimension"], r["value"]
        require(text(dim) and text(value) and k not in table and (dim != "all" or k == ALL)
                and r["status"] == ("locked" if dim in dims or k == ALL else "exploratory"), "Check dimension status")
        table[k] = numeric(r, BASES + EFFECTS)
    require(ALL in table and dims <= {k[0] for k in table}, "Include all locked dimensions and all/all")
    return table


def reconcile(table, kind, totals=None):
    overall = table[ALL]
    groups = defaultdict(list)
    for key, row in table.items():
        for i in (0, 2):
            require(row[i+1] >= 0 and (row[i+1] or not row[i]), "Invalid denominator")
            if kind == "total":
                require(row[i+1] == overall[i+1] > 0, "Normalize by open buckets")
        if key != ALL:
            groups[key[0]].append(row)
    indices = [0, 2, 6] if kind == "total" else [0, 1, 2, 3, 6]
    if totals is not None:
        require(all(abs(a-b) <= 1e-9 * max(1, abs(b)) for a, b in zip(overall, totals)), "Coverage totals differ")
    expected = overall[:6] + [effects(overall, overall)[2]]
    return all(abs(fsum(row[i] for row in group) - expected[i]) <= 1e-9 * max(1, abs(expected[i]))
               for group in groups.values() for i in indices)


def effects(row, overall):
    n0, d0, n1, d1 = row[:4]
    a, b, c, d = overall[:4]
    if not b or not d or not (d0 or d1):
        return [0, 0, 0]
    r0 = n0/d0 if d0 else n1/d1
    r1 = n1/d1 if d1 else r0
    # Center on the midpoint so a change of composition credits the right cells.
    mix = (d1/d - d0/b) * ((r0 + r1) - (a/b + c/d)) / 2
    rate = (d0/b + d1/d) * (r1 - r0) / 2
    return [mix, rate, mix + rate]


def method(table):
    a, b, c, d = table[ALL][:4]
    tol = 1e-9 * max(1, abs(a/b) if b else 0, abs(c/d) if d else 0)
    return all(abs(x-y) <= tol for row in table.values() for x, y in zip(row[4:], effects(row, table[ALL])))


WATCH = "keep current policy and watch"


def chance_design(framing, plan=None, decision=None):
    lines = framing.lower().splitlines()
    require("chance test: interval excludes zero" in lines, "Root cause requires a chance test: interval excludes zero")
    require("minimum meaningful change: contribution threshold" in lines,
            "Root cause requires a minimum meaningful change")
    require("root cause unexplained: " + WATCH in lines, "Root cause fallback must be " + WATCH)
    if plan is not None:
        require(plan.get("chance_test") == "bucket_jackknife_95", "Declare chance_test bucket_jackknife_95")
        require(number(plan.get("minimum_meaningful_change"))
                and plan["minimum_meaningful_change"] == plan["min_contribution"]["value"] > 0,
                "Lock minimum meaningful change at the contribution threshold")
        require(decision.get("fallback") == WATCH and decision["branches"].get("unexplained") == WATCH,
                "Root cause fallback must be " + WATCH)


def jackknife_variance(group):
    """Delete one open bucket at a time, preserving numerator/denominator pairing."""
    n = len(group)
    a, b = (fsum(row[i] for row in group) for i in (2, 3))
    if n < 2 or any(b <= row[3] for row in group):
        return None
    estimates = [(a - x) / (b - y) for _, _, x, y in group]
    mean = fsum(estimates) / n
    return (n - 1) / n * fsum((x - mean)**2 for x in estimates)


def coverage(p, rows):
    expected = calendar(p)
    groups = defaultdict(list)
    for row in rows:
        period = row["period"]
        opened = expected.pop((period, row["bucket"]))
        n, u = int(row["records"]), int(row["unknown"])
        a, b = numeric(row, COUNTS)
        require(0 <= u <= n and b >= 0 and (opened or not (n or a or b))
                and (n > u or not a) and (b or not a), "Impossible coverage")
        if p["metric"]["kind"] == "total":
            require(b == int(opened), "Use open bucket counts")
        else:
            require(n > u or not b, "Exclude unknown records")
        if opened:
            groups[period].append((n, u, a, b))
    require(not expected, "Include empty buckets")
    summary = {}
    for period, group in groups.items():
        records, unknown, numerators, denominators = zip(*group)
        summary[period] = dict(n=fsum(numerators), d=fsum(denominators), minimum=min(records),
                               volume=sum(records)/len(records), unknown=sum(unknown)/max(1, sum(records)))
        if p.get("chance_test") == "bucket_jackknife_95":
            summary[period]["variance"] = jackknife_variance(group)
    return summary


def evaluate(p, summary, table, stable, late):
    q = p["data_checks"]
    bar = p["min_contribution"]["value"]
    sign = 1 if p["metric"]["direction"] == "increase" else -1
    reasons, flags = [], []
    base, comp = (summary[k] for k in PERIODS)

    def usable(s):
        return s["minimum"] >= q["min_records"] and s["d"] > 0

    def delta(s):
        if comp["d"] and s["d"]:
            return round(comp["n"]/comp["d"] - s["n"]/s["d"], 12)

    change = delta(base)
    if late:
        reasons.append("plan_locked_late")
    if not usable(base) or not usable(comp):
        reasons.append("missing_data")
    if max(base["unknown"], comp["unknown"]) > q["max_unknown_share"]:
        reasons.append("unknown_values")
    if not stable:
        reasons.append("definition_changed")
    if "missing_data" not in reasons:
        if round(abs(comp["volume"]/base["volume"] - 1), 12) > q["max_volume_shift"]:
            (flags if q["on_volume_shift"] == "report" else reasons).append("volume_shift")
        if sign * change < bar:
            reasons.append("change_not_confirmed")
    if p.get("chance_test") == "bucket_jackknife_95":
        if (change is None or any(s.get("variance") is None for s in (base, comp))
                or sign * change <= 1.96 * (base["variance"] + comp["variance"])**0.5):
            reasons.append("within_chance")
    blocked = bool(reasons)
    dims = {x["id"] for x in p["dimensions"]}
    cells = {}
    for (dim, value), row in sorted(table.items()):
        if dim not in dims:
            continue
        if bool(row[1]) != bool(row[3]):
            flags.append("one_period_values")
        if value == "(missing)":
            flags.append("missing_labels")
        for component, effect in zip(("mix", "rate"), effects(row, table[ALL])):
            if not blocked and sign * round(effect, 12) >= bar:
                cells[dim, value, component] = round(effect, 12)
    if "check" in summary:
        other = summary["check"]
        if (not usable(other) or other["unknown"] > q["max_unknown_share"] or
                delta(other) is None or sign * delta(other) < bar):
            flags.append("baseline_sensitive")
    verdicts = {}
    state, leading, best = "unexplained", None, 0
    for e in p["explanations"]:
        predictions = [(x["dimension"], x["value"], x["component"]) for x in e.get("predicts", [])]
        present = [k for k in predictions if k[:2] in table]
        if len(present) < len(predictions):
            flags.append("predicted_value_absent")
        verdict = "undetermined"
        if present and not blocked and not any((d, "(missing)", c) in cells for d, _, _ in predictions for c in ("mix", "rate")):
            score = max(abs(cells.get(k, 0)) for k in present)
            verdict = "supported" if score else "weakened"
            if score > best:
                best, leading, state = score, e["id"], e["branch"]
        verdicts[e["id"]] = verdict
    if not blocked and not leading:
        reasons.append("no_candidate_supported" if cells else "no_contributor")
    contributors = [dict(dimension=d, value=v, component=c, effect=x) for (d, v, c), x in cells.items()]
    return dict(state=state, leading=leading, reasons=reasons, flags=sorted(set(flags)),
                total_change=change, contributors=contributors, explanations=verdicts)


def timing(g, ref, key="root_cause_plan"):
    locks = E.design_locks(g, ref, key)
    mode = PP.document(g.root, PP.LOCK)["mode"]
    passes = []
    for path in (Path(g.root)/"artifacts/gates/history").glob("G4b-*.json"):
        rel = path.relative_to(g.root).as_posix()
        rec = PP.document(g.root, rel)
        if rec.get("result") == "PASS" and rec.get("mode", "REAL") == mode:
            g.use(rel)
            digest = next((i["sha256"] for i in rec["inputs"] if i["path"] == PP.LOCK), None)
            passes.append((E.timestamp(rec["checked_at_utc"]), digest))
    require(passes, "Need G4b PASS history")
    first = min(t for t, _ in passes)
    # G4b binds the exact receipt. This also disambiguates same-second relocks.
    histories = {i["sha256"]: i["path"] for i in g.inputs if i["path"].startswith("artifacts/techlock/history/stage3_")}
    eligible = [entry for entry in locks if entry[0] <= first]
    late = not eligible
    for t, digest in passes:
        if t == first:
            if digest:
                late |= PP.document(g.root, histories[digest]).get(key) != ref
            else:
                late |= not eligible or not max(eligible)[2]
    return dict(late=late)


def decision(state):
    """Ignore numeric differences already covered by parity tolerances."""
    cells = [(x["dimension"], x["value"], x["component"]) for x in state["contributors"]]
    return dict(state, contributors=cells, total_change=None)


def compute_rows(p, rows, stable, late, verify):
    dims = {x["id"] for x in p["dimensions"]}
    summary = verify("locked periods covered", coverage, p, rows(COVERAGE))
    table = verify("locked dimensions only", dimensions, rows(RESULT), dims)
    if not summary or not table:
        return
    totals = [summary[k][field] for k in PERIODS for field in ("n", "d")]
    sums = verify("contributions reconcile to the total change", reconcile, table, p["metric"]["kind"], totals)
    if not verify("contributions follow the locked method", method, table) or not sums:
        return
    return table, evaluate(p, summary, table, stable, late)


def compute(g, d, outputs, review):
    ref = d["root_cause"]["design"]
    require(ref_current(g.root, ref) and g.use(ref["path"]) == ref, "Stale plan")
    p = PP.document(g.root, ref["path"])
    lock = check(g, RUN+"plan lock history found", timing, g, ref)
    if not lock or not check(g, RUN+"reviewer verdict", accepted, review):
        return
    refs = outputs["outputs"]
    for name in (COVERAGE, RESULT):
        paths = {Path(safe_rel(g.root, refs[i][name]["path"])).resolve() for i in PP.IMPLEMENTATIONS}
        require(len(paths) == 3, "Use independent output files")
    states = []
    for track in PP.IMPLEMENTATIONS:
        result = compute_rows(p, lambda name: read_rows(g, refs[track][name]),
                              review["root_cause_review"]["definitions_stable"], lock["late"],
                              lambda label, fn, *args: check(g, RUN+label, fn, *args))
        if not result:
            return
        table, state = result
        states.append(state)
    require(decision(states[0]) == decision(states[1]) == decision(states[2]), "Builds disagree on attribution")
    return p, table, states[0]


def project_execution(g, d, outputs, review):
    if not active(d):
        return
    check(g, RUN+"execution provenance verified", E.verified_builds, g, outputs)
    result = check(g, RUN+"locked inputs", compute, g, d, outputs, review)
    if result:
        g.extra["root_cause"] = result[2]


def verified(g, d, outputs):
    ok, _, ref, record = gate_record_read(g.root, "G4c")
    require(ok and g.use(PP.OUTPUTS) in record["inputs"] and g.use(ml_branch.REVIEW_REL) in record["inputs"]
            and record.get("provenance_verdict") == "PASS", "Refresh G4c")
    g.use(ref["path"])
    result = compute(g, d, outputs, PP.document(g.root, ml_branch.REVIEW_REL))
    require(result and result[2] == record["root_cause"], "G4c state changed")
    return result


def recommendations(claims, state, decision, results):
    findings = {c["id"] for c in claims if c["type"] != "recommendation"
                and any(r in c.get("evidence", []) for r in results)}
    traces = [c["trace"] for c in claims if c["type"] == "recommendation"]
    return traces and all(t["applied_branch"] == state and t["action"] == decision["branches"][state]
                          and findings.intersection(t["findings"]) for t in traces)


def keys(c):
    rows = c["result_rows"]
    require(isinstance(rows, list) and rows, "Identify result rows")
    return {(x["dimension"], x["value"]) for x in rows}


CONTRIBUTOR = re.compile(r"\b(?P<likely>likely\s+)?contributors?\b", re.I)
CAUSE = re.compile(
    r"\b(causes?|caused|causing|due to|because|drives?|drivers?|drove|driven by|responsible for|"
    r"led to|resulted in|root[- ]causes?)\b", re.I)
LIMIT = re.compile(
    r"\b(?:(?:does not|did not|cannot|can't|doesn't|didn't|could not|not enough evidence to)"
    r"(?: (?:prove|establish|show|conclude|infer|determine|say|confirm)\b[^,]*)?"
    r"|no evidence\b[^,]*|(?:not|isn't|wasn't|aren't|weren't|no)(?: a| the)?"
    r"(?: proven| established| main| primary| key| major| direct)?)\s*$", re.I)


PROCEDURE = (
    r"(?:fallback (?:applies|applied|will apply|(?:is|was|will be) (?:required|used|applied))|"
    r"(?:use|apply|take|choose|recommend) (?:the )?(?:locked )?fallback|"
    r"(?:check|gate) (?:fails?|failed)|result (?:is|was) unexplained)")
BEFORE = re.compile(r"(?:\b" + PROCEDURE + r"|^\s*hold)\s+$", re.I)
AFTER = re.compile(r"^[^,]+,\s*(?:(?:the )?(?:locked )?" + PROCEDURE + r"|hold)\s*$", re.I)


def assertions(pattern, quote):
    # Keep a coordinated subject inside a single explicit evidence disclaimer.
    quote = re.sub(r"(\bno evidence that (?:the )?\w+) and (?=(?:the )?\w+ (?:caused|drove|led to)\b)",
                   r"\1 or ", quote, flags=re.I)
    for clause in re.split(r"[.;!?]|\b(?:and|but|however|yet)\b", quote, flags=re.I):
        clause = re.sub(r"\broot[- ]cause (?:analysis|mode|review|plan|checklist)\b", "", clause, flags=re.I)
        clause = re.sub(r"\b(?:ride[- ]hailing drivers?|project contributors?)\b", "", clause, flags=re.I)
        for match in pattern.finditer(clause):
            if match.group().lower() == "because" and (
                    BEFORE.search(clause[:match.start()]) or
                    (not clause[:match.start()].strip() and AFTER.fullmatch(clause[match.end():]))):
                continue
            if not LIMIT.search(clause[:match.start()]):
                yield match


def asserted(pattern, quote):
    return any(assertions(pattern, quote))


def findings(claims, ruleset, table, contributors, evidence):
    reported = set()
    for c in claims:
        labels = list(assertions(CONTRIBUTOR, c["quote"]))
        if c["type"] != "causal":
            for match in labels:
                require(match.group("likely"), f"{c.get('id', 'Claim')}: use likely contributor for descriptive attribution "
                        f"(matched {match.group()!r})")
        if c["type"] == "recommendation" and not labels:
            continue
        cites = any(r in c.get("evidence", []) for r in evidence)
        if not (labels or cites or "result_rows" in c or c.get("rule") in ruleset
                or c.get("ground", {}).get("ref") in ruleset or c["type"] == "causal"):
            continue
        rows = keys(c)
        require(cites and rows <= table.keys(), "Cite verified rows")
        if any(table[k] == "exploratory" for k in rows):
            require(re.search(r"\bexploratory\b", c["quote"], re.I), "Label exploratory results")
        if labels or c["type"] == "causal":
            require(rows <= contributors, "Label only verified contributors")
            if c["type"] != "recommendation":
                reported.update(rows)
    return reported == contributors


def causal(claims, p, d, contributors):
    for c in claims:
        if c["type"] != "causal":
            condition = c.get("trace", {}).get("condition", {}).get("statement", "")
            for statement in (c["quote"], condition):
                match = next(assertions(CAUSE, statement), None)
                if match:
                    raise ValueError(f"{c['id']}: use descriptive wording (matched {match.group()!r})")
            continue
        support = p["causal_claim"]
        ground = c["ground"]
        require(support["supported"] and keys(c) <= contributors and ground["type"] == "locked-rule"
                and ground["ref"] == c["rule"] == support["rule"], "Causal premise not met")
        rule, = [r for r in d["judgment_rules"] if r["id"] == support["rule"]]
        require({a["output"] for a in rule["applies_when"]} <= set(ground["applies_when_checked"]), "Check all premises")
    return True


def disclosures(state, texts, claims):
    body = "\n".join(t or "" for t in texts.values())
    lines = [line.strip() for line in body.splitlines()]
    for key, verdict in state["explanations"].items():
        prefix = f"Explanation {key}:"
        matches = [s for s in lines if s.startswith(prefix)]
        require(matches == [prefix+" "+verdict], "Report " + key)
    if state["state"] == "unexplained":
        require("Result: unexplained" in lines, "Disclose unexplained change")
    if state["contributors"] and not any(c["type"] == "causal" for c in claims):
        require("not proven causes" in body.lower(), "State the causal limit")
    return all(re.search(r"\b"+code+r"\b", body) for code in state["reasons"] + state["flags"])


def finish_checks(g, d, claims, texts):
    if not active(d):
        return
    outputs = PP.document(g.root, PP.OUTPUTS)
    result = check(g, FINISH+"verified inputs", verified, g, d, outputs)
    if not result:
        return
    p, table, state = result
    results = [outputs["outputs"][i][RESULT] for i in PP.IMPLEMENTATIONS]
    evidence = results + [outputs["outputs"][i][COVERAGE] for i in PP.IMPLEMENTATIONS]
    contributors = {(x["dimension"], x["value"]) for x in state["contributors"]}
    dims = {x["id"] for x in p["dimensions"]}
    status = {k: "locked" if k == ALL or k[0] in dims else "exploratory" for k in table}
    ruleset = {d["root_cause"]["rule"]}
    if p["causal_claim"]["supported"]:
        ruleset.add(p["causal_claim"]["rule"])
    check(g, FINISH+"recommendation follows the root-cause state", recommendations, claims, state["state"],
          d["decision_rule"], results)
    check(g, FINISH+"contributors labeled and supported", findings, claims, ruleset, status, contributors, evidence)
    check(g, FINISH+"no causal overclaim", causal, claims, p, d, contributors)
    check(g, FINISH+"explanations, reasons and flags disclosed", disclosures, state, texts, claims)
