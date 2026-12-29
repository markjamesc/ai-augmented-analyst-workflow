"""Evaluate the locked, ordered decision rule on an exact one-input grid."""
import json
import math
import operator
import re
from decimal import Decimal
from fractions import Fraction

from gates.harness.files import (base, latest, newest, next_path, read, ref, require,
                                 save, versions)
from gates.harness.tracks import is_live_result, live_paths

DEFAULT = {"schema_version": 1, "status": "not_assessable",
           "reason": "No quantitative range applies to this decision."}
OPS = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le,
       "==": operator.eq, "!=": operator.ne}
UNITS = ("percent", "proportion", "count", "ratio", "number", "category")


def numeric(x):
    return type(x) is int or (type(x) is float and math.isfinite(x)) or (
        isinstance(x, Decimal) and x.is_finite())


def number(x):
    return Fraction(str(x))


def plain(x):
    if not isinstance(x, Fraction):
        return x
    # Grid positions are finite decimals. Derived fractions are only compared.
    n, d = x.numerator, x.denominator
    places = 0
    while d > 1:
        factor = math.gcd(d, 10)
        require(factor > 1, "non-decimal grid position")
        n, d, places = n * (10 // factor), d // factor, places + 1
    digits = str(abs(n)).zfill(places + 1)
    return ("-" if n < 0 else "") + (digits[:-places] + "." + digits[-places:] if places else digits)


def valid(condition, detail):
    require(condition, "FRAG_RANGES_INVALID " + str(detail))


def text(x):
    return isinstance(x, str) and bool(x.strip())


def identifier(x):
    return text(x) and re.fullmatch("[a-z][a-z0-9_]*", x)


def pointer_ok(x):
    return isinstance(x, str) and (not x or x.startswith("/")) and not re.search(r"~(?![01])", x)


def fields(obj, required, optional=""):
    keys = set(required.split())
    valid(isinstance(obj, dict) and keys <= obj.keys() <= keys.union(optional.split()), required)


def parameter(value, unit, allowed):
    valid(numeric(value) or unit == "category" and (text(value) or type(value) is bool), "parameter")
    if numeric(value) and allowed is not None:
        x = Decimal(str(value))
        require((x, "") in allowed or unit == "percent" and (x, "%") in allowed
                or unit == "proportion" and (100*x, "%") in allowed
                or unit == "ratio" and (x, "x") in allowed,
                f"FRAG_THRESHOLD_UNSOURCED {value}")


def validate(declaration, allowed=None):
    d = declaration
    valid(isinstance(d, dict) and type(d.get("schema_version")) is int and d["schema_version"] == 1,
          "schema_version")
    if d.get("status") == "not_assessable":
        fields(d, "schema_version status reason")
        valid(text(d["reason"]), "reason")
        return
    fields(d, "schema_version status rule_id rule ranges combination_policy")
    valid(d["status"] == "declared" and identifier(d["rule_id"])
          and d["combination_policy"] == "one_at_a_time", "status, rule or policy")
    rule = d["rule"]
    fields(rule, "inputs branches otherwise", "action_pointer")
    valid(identifier(rule["otherwise"]) and pointer_ok(rule.get("action_pointer", "")), "action")
    inputs = rule["inputs"]
    valid(isinstance(inputs, dict) and inputs, "inputs")
    for name, spec in inputs.items():
        fields(spec, "unit", "pointer locked_value ratio_of")
        unit = spec["unit"]
        valid(identifier(name) and unit in UNITS and ("pointer" in spec) != ("locked_value" in spec), name)
        if "pointer" in spec:
            valid(pointer_ok(spec["pointer"]), name)
        else:
            parameter(spec["locked_value"], unit, allowed)
        if "ratio_of" in spec:
            pair = spec["ratio_of"]
            valid(unit in ("ratio", "percent", "proportion") and isinstance(pair, list)
                  and len(pair) == 2 and pair[0] != pair[1] and all(
                      identifier(k) and isinstance(inputs.get(k), dict) and inputs[k].get("unit") == "count"
                      for k in pair), "ratio_of")
    valid(isinstance(rule["branches"], list) and rule["branches"], "branches")
    for branch in rule["branches"]:
        fields(branch, "action when")
        valid(identifier(branch["action"]) and isinstance(branch["when"], list) and branch["when"], "branch")
        for c in branch["when"]:
            fields(c, "input operator threshold")
            valid(identifier(c["input"]) and c["input"] in inputs, "input")
            unit = inputs[c["input"]]["unit"]
            valid(c["operator"] in (("==", "!=") if unit == "category" else tuple(OPS)), "operator")
            parameter(c["threshold"], unit, allowed)
    validate_ranges(d["ranges"], inputs, allowed)


def validate_ranges(ranges, inputs, allowed):
    valid(isinstance(ranges, list) and 0 < len(ranges) <= 50, "ranges")
    seen = set()
    for r in ranges:
        common = "id kind unit basis source_ref constraints "
        category = isinstance(r, dict) and r.get("kind") == "category"
        fields(r, common + ("alternatives" if category else "lower_change upper_change step"))
        key = r["id"]
        valid(identifier(key) and key in inputs and key not in seen, "range id")
        seen.add(key)
        unit = inputs[key]["unit"]
        valid(r["unit"] == ("percentage_points" if unit == "percent" else unit)
              and text(r["source_ref"]) and text(r["basis"]) and isinstance(r["constraints"], list), key)
        if category:
            alts = r["alternatives"]
            valid(unit == "category" and not r["constraints"] and isinstance(alts, list)
                  and 0 < len(alts) <= 20000 and all(text(a) or numeric(a) or type(a) is bool for a in alts)
                  and len({(type(a), a) for a in alts}) == len(alts), "alternatives")
            continue
        valid(unit != "category" and r["kind"] in ("input", "assumption"), "kind")
        values = [r[k] for k in ("lower_change", "upper_change", "step")]
        valid(all(map(numeric, values)), "grid")
        lo, hi, step = map(number, values)
        valid(lo <= 0 <= hi and lo < hi and step > 0 and not lo % step and not hi % step
              and (hi-lo)/step < 20000 and (unit != "count" or step.denominator == 1), "grid")
        for c in r["constraints"]:
            fields(c, "operator value")
            valid(c["operator"] in tuple(OPS) and numeric(c["value"]), "constraint")
            if c["value"] not in (0, 1, 100):
                parameter(c["value"], unit, allowed)


def declaration(root):
    paths = versions(root / "stage3/plausible_ranges.json")
    require(paths, "FRAG_RANGES_MISSING " + json.dumps(DEFAULT))
    try:
        d = read(newest(paths))
    except ValueError as exc:
        raise ValueError(f"FRAG_RANGES_INVALID {exc}") from exc
    from gates.harness.checks import numeric_parameters
    validate(d, numeric_parameters(root))
    return d


def strings(x):
    if isinstance(x, dict):
        for k, v in x.items():
            yield k
            yield from strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from strings(v)
    elif isinstance(x, str):
        yield x


def disclosure(d):
    """Keep prose outside the catalog's PARAM and TOLERANCE syntax."""
    if d["status"] == "not_assessable":
        yield d["reason"]
        return
    rule = d["rule"]
    yield d["rule_id"]
    yield rule["otherwise"]
    for name, spec in rule["inputs"].items():
        yield name
        if isinstance(spec.get("locked_value"), str):
            yield spec["locked_value"]
    for branch in rule["branches"]:
        yield branch["action"]
        for c in branch["when"]:
            if isinstance(c["threshold"], str):
                yield c["threshold"]
    for r in d["ranges"]:
        yield r["basis"]
        yield r["source_ref"]
        yield from strings(r.get("alternatives", []))


def resolve(data, pointer):
    for token in pointer.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        if isinstance(data, list) and re.fullmatch("0|[1-9][0-9]*", key) and len(key) < 16 and int(key) < len(data):
            data = data[int(key)]
        elif isinstance(data, dict) and key in data:
            data = data[key]
        else:
            raise KeyError(pointer)
    return data


def matches(x, op, y, category=False):
    if category:
        equal = type(x) is type(y) and x == y
        return equal if op == "==" else not equal
    return OPS[op](x, number(y))


def branch_matches(rule, branch, values):
    return all(matches(values[c["input"]], c["operator"], c["threshold"],
                       rule["inputs"][c["input"]]["unit"] == "category") for c in branch["when"])


def decide(rule, values):
    for branch in rule["branches"]:
        if branch_matches(rule, branch, values):
            return branch["action"]
    return rule["otherwise"]


def feasible(unit, x):
    if unit == "count":
        return x >= 0 and x.denominator == 1
    if unit in ("percent", "proportion"):
        return 0 <= x <= (100 if unit == "percent" else 1)
    return True


def ratios(rule, values, changed=None, raw=None):
    for key, spec in rule["inputs"].items():
        pair = spec.get("ratio_of")
        if not pair or changed is not None and changed not in pair:
            continue
        a, b = (values[k] for k in pair)
        if not 0 <= a <= b or b <= 0:
            return False
        exact = a / b * (100 if spec["unit"] == "percent" else 1)
        if raw is not None:
            precision = Decimal(str(raw[key])).as_tuple().exponent
            require(abs(values[key]-exact) <= max(Fraction(1, 10**9), Fraction(10)**precision / 2),
                    f"FRAG_DENOMINATOR_MISMATCH {key}")
        values[key] = exact
    return True


def normalized(value):
    return re.sub("[^a-z0-9]+", "_", value.lower()).strip("_") if isinstance(value, str) else ""


def baseline(rule, data, fixture=False):
    try:
        raw = {k: resolve(data, s["pointer"]) if "pointer" in s else s["locked_value"]
               for k, s in rule["inputs"].items()}
        expected = resolve(data, rule["action_pointer"]) if "action_pointer" in rule else None
    except KeyError:
        return {}, None, "input_missing"
    values = {}
    for k, value in raw.items():
        unit = rule["inputs"][k]["unit"]
        if unit == "category" and (text(value) or numeric(value) or type(value) is bool):
            values[k] = float(value) if isinstance(value, Decimal) else value
        elif unit != "category" and numeric(value) and feasible(unit, number(value)):
            values[k] = number(value)
        else:
            return {}, None, "baseline_infeasible"
    exact = values.copy()
    if not ratios(rule, exact, raw=raw):
        return {}, None, "baseline_infeasible"
    action = decide(rule, values)
    if "action_pointer" in rule:
        require(normalized(expected) == action, "FRAG_RULE_FIXTURE_MISMATCH" if fixture else
                "FRAG_ACTION_MISMATCH Stage 4 action")
    return values, action, "rounding_changes_baseline" if decide(rule, exact) != action else None


def check_conditions(rule, data, fixture=False):
    for branch in rule["branches"]:
        for c in branch["when"]:
            spec = rule["inputs"][c["input"]]
            if spec["unit"] == "category" and c["threshold"] == "met" and "pointer" in spec:
                try:
                    status = resolve(data, spec["pointer"])
                except KeyError:
                    if fixture:  # Partial fixtures can still be skipped by baseline.
                        continue
                    raise
                signal = "FRAG_RULE_FIXTURE_MISMATCH" if fixture else "FRAG_ACTION_MISMATCH Stage 4 action"
                require(status in ("met", "failed", "unknown"), signal + " requires condition status")


def check_design(root, fixtures):
    d = declaration(root)
    if d["status"] == "declared":
        exercised = False
        for row in fixtures.values():
            check_conditions(d["rule"], row, fixture=True)
            _, action, _ = baseline(d["rule"], row, fixture=True)
            exercised |= action is not None and "action_pointer" in d["rule"]
        if not exercised:
            return "rule not exercised by fixtures"


def search(rule, r, values, action, reason, post_hoc):
    key = r["id"]
    category = r["kind"] == "category"
    x = values.get(key)
    limits = ["one_at_a_time"]
    result = dict(variable_id=key, baseline_value=plain(x), unit=r["unit"],
                  tested_range=r["alternatives"] if category else [plain(number(r[k])) for k in ("lower_change", "upper_change")],
                  search_method="alternatives" if category else "grid",
                  resolution=None if category else plain(number(r["step"])), nearest_flip=None,
                  tied_flip=None, alternative_action=None, binding_condition=[], result="not_assessable",
                  post_hoc=post_hoc, limitations=limits)
    if reason:
        return dict(result, reason=reason)
    if category:
        limits.append("unordered alternatives, first listed flip")
        points = ((None, a) for a in r["alternatives"] if not matches(x, "==", a, True))
    else:
        step = number(r["step"])
        lo, hi = (int(number(r[k])/step) for k in ("lower_change", "upper_change"))
        points = ((i*step, x+i*step) for j in range(1, max(-lo, hi)+1) for i in (-j, j) if lo <= i <= hi)
    skipped = tested = 0
    best = None
    for delta, value in points:
        trial = {**values, key: value}
        if (not feasible(rule["inputs"][key]["unit"], value) or not ratios(rule, trial, key)
                or not all(matches(value, c["operator"], c["value"]) for c in r["constraints"])):
            skipped += 1
            continue
        tested += 1
        other = decide(rule, trial)
        if other == action:
            continue
        flip = dict(change=plain(delta), value=plain(value))
        if result["nearest_flip"] is None:
            best = delta
            result.update(nearest_flip=flip, alternative_action=other, result="flip_found")
            for branch in rule["branches"]:
                for c in branch["when"]:
                    k, op, t = c["input"], c["operator"], c["threshold"]
                    cat = rule["inputs"][k]["unit"] == "category"
                    if matches(values[k], op, t, cat) != matches(trial[k], op, t, cat):
                        result["binding_condition"].append(f"{k} {op} {t}")
        elif not category and abs(delta) == abs(best):
            result["tied_flip"] = dict(flip, alternative_action=other)
    if skipped:
        limits.append(f"{skipped} infeasible points skipped")
    if not tested:
        result["reason"] = "no_feasible_points"
    elif result["nearest_flip"] is None:
        result["result"] = "no_flip_in_range"
    return result


def calculate(d, a, b=None, original=None, extra=()):
    original = d if original is None else original
    same = (d.get("rule_id") == original.get("rule_id") and identical(d.get("rule"), original.get("rule")))
    prior = original.get("ranges", [])
    retained = {r["id"] for r in prior if same and any(identical(r, new) for new in d.get("ranges", []))}
    withdrawn = [r for r in prior if r["id"] not in retained]
    report = dict(baseline_action=None, overall="not_assessable", reason="declared_not_assessable",
                  results=[], withdrawn=withdrawn)
    if d["status"] != "declared":
        return dict(report, limitations=[d["reason"]])
    rule = d["rule"]
    values, action, reason = baseline(rule, a)
    if b is not None:
        # Track A supplies the locked action. Parity already checked any saved
        # action field. Re-evaluate B's inputs independently near a tolerance.
        comparison = {k: v for k, v in rule.items() if k != "action_pointer"}
        _, other, problem = baseline(comparison, b)
        if action and other != action:
            reason = problem if other is None else "tracks_disagree"
    rows = [search(rule, r, values, action, reason, r["id"] not in retained)
            for r in [*d["ranges"], *extra]]
    outcomes = {r["result"] for r in rows if not r["post_hoc"]}
    overall = ("flip_found" if "flip_found" in outcomes else "no_flip_in_range"
               if outcomes == {"no_flip_in_range"} else "not_assessable")
    if not reason and overall == "not_assessable":
        reason = next((r["reason"] for r in rows if not r["post_hoc"] and "reason" in r), None)
    return dict(report, baseline_action=action, reason=reason, results=rows, overall=overall)


def locked_path(root, lock, family):
    paths = [root / a["path"] for a in lock["artifacts"] if base(root / a["path"]) == root / family]
    return newest(paths)


def evidence_values(path):
    # Preserve trailing decimal places for the half-unit ratio consistency check.
    read(path)  # duplicate keys and non-standard constants

    def decimal(token):
        value = Decimal(token)
        require(math.isfinite(float(value)) and abs(value.as_tuple().exponent) <= 4096,
                "FRAG_RANGES_INVALID unsupported evidence precision")
        return value
    return json.loads(path.read_bytes(), parse_float=decimal)


def pre_execution_declaration(root, tracks):
    first = min(p.stat().st_mtime_ns for paths in tracks for p in paths)
    # Both saved results are required before execution. Their input snapshots
    # survive partial runs that discard manifests and later identical rewrites.
    for stage in (4, 5):
        for path in versions(root / f"gates/stage{stage}_gate.json"):
            receipt = read(path)
            started = receipt["gate_started_epoch_ns"]
            if stage == 4 and receipt["stage4"]["provenance"]["manifests"]:
                first = min(first, started)
            for item in receipt["inputs"]:
                if is_live_result(item["path"]):
                    first = min(first, started, item["mtime_ns"])
    original = {}
    for path in versions(root / "stage3/lock.json"):
        lock = read(path)
        if lock["locked_at_epoch_ns"] < first:
            original = read(locked_path(root, lock, "stage3/plausible_ranges.json"))
    return original


def report(root):
    d = declaration(root)
    tracks = [live_paths(root / "stage4", "track_" + t) for t in "ab"]
    original = pre_execution_declaration(root, tracks)
    extra = []
    if versions(root / "stage5/post_hoc_ranges.json"):
        from gates.harness.checks import numeric_parameters
        post = read(latest(root / "stage5", "post_hoc_ranges.json"))
        fields(post, "schema_version ranges")
        valid(type(post["schema_version"]) is int and post["schema_version"] == 1
              and isinstance(post["ranges"], list), "post hoc")
        extra = post["ranges"]
        # An empty successor retracts an erroneous optional file without deleting evidence.
        if extra:
            valid(d["status"] == "declared", "post hoc ranges require a declared rule")
            validate_ranges(d["ranges"] + extra, d["rule"]["inputs"], numeric_parameters(root))
    paths = list(map(newest, tracks))
    return dict(schema_version=1, case_id=read(root / "run_start.json")["case_id"],
                rule_ref=ref(root, latest(root / "stage3", "stage3_design.md")),
                stage3_ranges_ref=ref(root, latest(root / "stage3", "plausible_ranges.json")),
                stage4_evidence_refs=[ref(root, p) for p in paths + [latest(root / "stage4", "lock.json")]],
                **calculate(d, *map(evidence_values, paths), original, extra))


def identical(a, b):
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def write_current(path, data):
    prior = versions(path)
    if prior and not prior[-1].is_symlink():
        try:
            if identical(read(prior[-1]), data):
                return prior[-1]
        except ValueError:
            pass
    return save(next_path(path), data)


CLAIM = re.compile(r"\b(guarantee[sd]?|with certainty|certain to|cannot flip|will (?:not|never) change|"
                   r"no (?:plausible|possible) change|(?:fully|proven) robust|"
                   r"cannot change(?=\s*(?:$|[.,!?]|(?:under|with|regardless)\b)))\b|"
                   r"\b(robust|insensitive|not sensitive|does not flip)\b", re.I)


def check_claims(body, overall):
    for line in re.split(r"(?<=[.!?])\s+|\n", body.lower()):
        if not re.search(r"\b(decision|action|recommendation|conclusion|rule)\b", line):
            continue
        for m in CLAIM.finditer(line):
            if re.search(r"\b(?:not|never|no|without|cannot|\w+n['’]t)\b(?:\W+\w+){0,2}\W*$", line[:m.start()]):
                continue
            require(m[2] and overall == "no_flip_in_range" and re.search(r"\b(tested|declared range)\b", line),
                    "FRAG_UNSUPPORTED_CLAIM " + line)


def check_finish(root, conclusion, submission):
    data = report(root)
    path = root / "stage5/fragility.json"
    require(versions(path), "FRAG_RECORD_MISSING")
    try:
        saved = read(newest(versions(path)))
    except ValueError as exc:
        raise ValueError("FRAG_RECORD_STALE") from exc
    errors = []
    if not identical(saved, data):
        errors.append("FRAG_RECORD_STALE")
    submitted = submission.get("decision_action", submission.get("decision"))
    if data["baseline_action"] and normalized(submitted) != data["baseline_action"]:
        errors.append("FRAG_ACTION_MISMATCH set decision_action to the locked action")
    if data["withdrawn"] or any(r["post_hoc"] for r in data["results"]):
        if not re.search(r"\bpost[-_ ]hoc\b", conclusion, re.I):
            errors.append("FRAG_POST_HOC_UNDISCLOSED")
    try:
        check_trace(root, conclusion, submission, data["baseline_action"])
    except ValueError as exc:
        errors.append(str(exc))
    try:
        check_claims(conclusion + "\n" + "\n".join(strings(submission)), data["overall"])
    except ValueError as exc:
        errors.append(str(exc))
    require(not errors, "\n".join(errors))


def action_lines(body, actions):
    for line in body.replace("**", "").splitlines():
        match = re.match(r"^[#\s*+-]*Operational\s+Action\s*:\s*(.*)", line, re.I)
        if match:
            value = normalized(match[1])
            yield max((a for a in actions if value == a or value.startswith(a + "_")), key=len, default=None)


def check_trace(root, conclusion, submission, action):
    if not action:
        return
    rule = declaration(root)["rule"]
    values, _, _ = baseline(rule, evidence_values(newest(live_paths(root / "stage4", "track_a"))))
    branches = rule["branches"]
    hits = [i for i, branch in enumerate(branches) if branch_matches(rule, branch, values)]
    applied = hits[0] if hits else len(branches)
    rejected = next((branches[i]["action"] for i in hits if branches[i]["action"] != action), None)
    actions = {rule["otherwise"], *(b["action"] for b in branches)}
    lines = list(action_lines(conclusion, actions))
    errors = []
    if (rejected and not lines) or any(a != action for a in lines):
        errors.append("FALLBACK_ACTION_LINE Operational Action: " + action)
    if rejected or "decision_trace" in submission:
        inputs = list(dict.fromkeys(c["input"] for c in branches[applied]["when"])) if hits else []
        template = dict(action=action, applied_branch=applied, rejected_alternative=rejected,
                        decisive_inputs=inputs, reason="Explain the decisive evidence here.")
        trace = submission.get("decision_trace")
        if "decision_trace" not in submission:
            errors.append("FALLBACK_TRACE_REQUIRED " + json.dumps({"decision_trace": template}))
        elif (not isinstance(trace, dict) or not text(trace.get("reason"))
              or " ".join(trace["reason"].split()) not in " ".join(conclusion.split())
              or not identical(trace, dict(template, reason=trace["reason"]))):
            errors.append("FALLBACK_TRACE_MISMATCH")
    require(not errors, "\n".join(errors))
