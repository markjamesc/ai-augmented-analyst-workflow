"""Evaluate the locked, ordered decision rule on exact single-input and optional pair grids."""
import json
import math
import operator
import re
from decimal import Decimal
from fractions import Fraction

from gates.harness.files import (base, latest, newest, next_path, read, ref, require,
                                 save, versions, v31)
from gates.harness.tracks import is_live_result, live_paths

MAX_PAIRS = 10
MAX_AXIS = 101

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
    fields(d, "schema_version status rule_id rule ranges combination_policy", "pairs")
    valid(d["status"] == "declared" and identifier(d["rule_id"])
          and d["combination_policy"] in ("one_at_a_time", "one_at_a_time_and_pairs"),
          "status, rule or combination_policy")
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
            if isinstance(c, dict) and "compare_to" in c:
                validate_comparison(c, inputs, allowed)
                continue
            fields(c, "input operator threshold")
            valid(identifier(c["input"]) and c["input"] in inputs, "input")
            unit = inputs[c["input"]]["unit"]
            valid(c["operator"] in (("==", "!=") if unit == "category" else tuple(OPS)), "operator")
            parameter(c["threshold"], unit, allowed)
    # Comparisons still report their current gap when no change has a sourced size.
    if d["ranges"] != [] or not comparisons(rule):
        validate_ranges(d["ranges"], inputs, allowed)
    pairs = d.get("pairs")
    if d["combination_policy"] == "one_at_a_time":
        valid("pairs" not in d, f"remove pairs {pairs} or set combination_policy to one_at_a_time_and_pairs")
        return
    valid(isinstance(pairs, list) and 1 <= len(pairs) <= MAX_PAIRS,
          f"declare 1 to {MAX_PAIRS} pairs or use one_at_a_time, got {pairs}")
    ids = {r["id"] for r in d["ranges"]}
    seen = set()
    for pair in pairs:
        valid(isinstance(pair, list) and len(pair) == 2 and pair[0] != pair[1]
              and all(identifier(k) and k in ids for k in pair), f"pair {pair} needs two distinct range ids")
        valid(frozenset(pair) not in seen, f"duplicate pair {pair}")
        seen.add(frozenset(pair))
        for key in pair:
            valid(inputs[key]["unit"] != "category", f"{pair} categories are tested alone")
            valid(not set(pair).intersection(inputs[key].get("ratio_of", [])),
                  f"{pair} pair the two counts instead")


def validate_comparison(c, inputs, allowed):
    """One input against another, optionally scaled by a ratio or shifted by a margin."""
    fields(c, "input operator compare_to", "margin ratio")
    pair = c["input"], c["compare_to"]
    valid(all(identifier(k) and k in inputs for k in pair) and pair[0] != pair[1],
          f"compare_to needs two different inputs, got {pair}")
    unit = inputs[pair[0]]["unit"]
    valid(unit != "category" and unit == inputs[pair[1]]["unit"],
          f"{pair[0]} and {pair[1]} need the same numeric unit")
    valid(c["operator"] in tuple(OPS), "operator")
    valid(not {"margin", "ratio"} <= c.keys(), "use margin or ratio, not both")
    if "margin" in c:
        valid(numeric(c["margin"]) and c["margin"], "margin must be a nonzero number, or omit it")
        parameter(abs(c["margin"]), unit, allowed)
    if "ratio" in c:
        valid(numeric(c["ratio"]) and c["ratio"] > 0, "ratio must be positive")
        parameter(c["ratio"], "ratio", allowed)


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
    require(paths, "FRAG_RANGES_MISSING stage3/plausible_ranges.json must declare movement ranges"
            if v31(root) else "FRAG_RANGES_MISSING " + json.dumps(DEFAULT))
    try:
        d = read(newest(paths))
    except ValueError as exc:
        raise ValueError(f"FRAG_RANGES_INVALID {exc}") from exc
    from gates.harness.checks import numeric_parameters
    validate(d, numeric_parameters(root))
    if v31(root):
        valid(d["status"] == "declared", "v3.1 requires declared plausible ranges")
        missing = set(d["rule"]["inputs"]) - {r["id"] for r in d["ranges"]}
        valid(not missing, "missing movement range for " + ", ".join(sorted(missing)))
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
            if isinstance(c.get("threshold"), str):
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


def limit(c, values):
    """The value an input is compared with. Comparisons take it from another input."""
    if "compare_to" not in c:
        return c["threshold"]
    return number(c.get("ratio", 1)) * values[c["compare_to"]] + number(c.get("margin", 0))


def condition_matches(rule, c, values):
    if "compare_to" in c:
        return OPS[c["operator"]](values[c["input"]], limit(c, values))
    return matches(values[c["input"]], c["operator"], c["threshold"],
                   rule["inputs"][c["input"]]["unit"] == "category")


def condition_text(c):
    if "compare_to" not in c:
        return f"{c['input']} {c['operator']} {c['threshold']}"
    scale = f"{c['ratio']} * " if "ratio" in c else ""
    margin = c.get("margin", 0)
    shift = f" {'+' if margin > 0 else '-'} {abs(margin)}" if margin else ""
    return f"{c['input']} {c['operator']} {scale}{c['compare_to']}{shift}"


def comparisons(rule):
    """Distinct conditions between two inputs, in rule order."""
    found = {}
    for branch in rule["branches"]:
        for c in branch["when"]:
            if "compare_to" in c:
                found.setdefault(condition_text(c), c)
    return found


def flip_points(rule, key, values):
    """Values of one input where a numeric condition can change, holding the others."""
    for branch in rule["branches"]:
        for c in branch["when"]:
            if c["input"] == key:
                yield number(limit(c, values))
            elif c.get("compare_to") == key:
                yield (values[c["input"]] - number(c.get("margin", 0))) / number(c.get("ratio", 1))


def branch_matches(rule, branch, values):
    return all(condition_matches(rule, c, values) for c in branch["when"])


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
            if spec["unit"] == "category" and c.get("threshold") == "met" and "pointer" in spec:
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
        notes = [] if exercised else ["rule not exercised by fixtures"]
        grids = [r for r in d["ranges"] if r["kind"] != "category"]
        paired = {key for pair in d.get("pairs", []) for key in pair}
        if len(grids) >= 2 and not paired:
            notes.append("no pairs declared, joint changes will not be tested")
        if any(number(r["upper_change"]) - number(r["lower_change"]) >= MAX_AXIS * number(r["step"])
               for r in grids if r["id"] in paired):
            notes.append("pair grid will be coarser than the declared step")
        ids = {r["id"] for r in d["ranges"]}
        notes.extend(f"only the current gap will be reported for {name}"
                     for name, c in comparisons(d["rule"]).items() if not ids & {c["input"], c["compare_to"]})
        return "; ".join(notes) or None


def binding_conditions(rule, values, trial):
    return [condition_text(c) for branch in rule["branches"] for c in branch["when"]
            if condition_matches(rule, c, values) != condition_matches(rule, c, trial)]


def gaps(rule, values, post_hoc):
    """Exact distance of each comparison from its limit, and the attainable actions at and past it."""
    tiny = Fraction(1, 10**30)
    for name, c in comparisons(rule).items():
        key = c["input"]
        unit = rule["inputs"][key]["unit"]
        value, target = values[key], limit(c, values)

        def action_at(x):
            trial = {**values, key: x}
            return decide(rule, trial) if feasible(unit, x) and ratios(rule, trial, key) else None
        met = condition_matches(rule, c, values)
        # From a tie, move to the side where the comparison changes.
        up = value < target or value == target and OPS[c["operator"]](target + tiny, target) != met
        if unit == "count":  # The limit can fall between counts. Only a whole number can be reached.
            past = Fraction(math.floor(target) + 1 if up else math.ceil(target) - 1)
        else:
            past = target + tiny if up else target - tiny
        yield dict(condition=name, input=key, compare_to=c["compare_to"], met=met,
                   unit="percentage_points" if unit == "percent" else unit, input_value=plain(value),
                   limit_value=plain(target), gap=plain(value - target),
                   action_at_limit=action_at(target), action_past_limit=action_at(past), post_hoc=post_hoc)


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
            result["binding_condition"] = binding_conditions(rule, values, trial)
        elif not category and abs(delta) == abs(best):
            result["tied_flip"] = dict(flip, alternative_action=other)
    if skipped:
        limits.append(f"{skipped} infeasible points skipped")
    if not tested:
        result["reason"] = "no_feasible_points"
    elif result["nearest_flip"] is None:
        result["result"] = "no_flip_in_range"
    return result


def pair_axis(rule, r, values):
    """Return nonzero changes, regular spacing and coverage. Keep ratio checks joint."""
    key = r["id"]
    x = values.get(key)
    step = number(r["step"])
    lower, upper = (number(r[k]) for k in ("lower_change", "upper_change"))
    lo, hi = lower // step, upper // step
    stride = 1
    positions = {lo, 0, hi}
    if hi - lo >= MAX_AXIS:
        neighbours = set()
        for point in flip_points(rule, key, values) if x is not None else ():
            n = (point - x) // step
            neighbours.update(i for i in (n-1, n, n+1) if lo <= i <= hi)
        positions.update(sorted(neighbours, key=lambda i: (abs(i), i))[:40])
        stride = math.ceil(Fraction(hi - lo, MAX_AXIS - len(positions)))
    positions.update(range(0, lo - 1, -stride))
    positions.update(range(0, hi + 1, stride))
    moves = []
    if x is not None:
        for i in sorted(positions - {0}):
            change = i * step
            value = x + change
            if feasible(rule["inputs"][key]["unit"], value) and all(
                    matches(value, c["operator"], c["value"]) for c in r["constraints"]):
                moves.append((change, value, change / (lower if i < 0 else upper)))
    return moves, plain(stride * step), len(positions) - 1


def search_pair(rule, pair, ranges, values, action, reason, post_hoc):
    axes = [pair_axis(rule, ranges[k], values) for k in pair]
    bounds = {k: [plain(number(ranges[k][field])) for field in ("lower_change", "upper_change")]
              for k in pair}
    full = all(size == (number(ranges[k]["upper_change"]) - number(ranges[k]["lower_change"]))
               / number(ranges[k]["step"]) for k, (_, _, size) in zip(pair, axes))
    row = dict(pair=pair, baseline_values={k: plain(values.get(k)) for k in pair},
               units={k: ranges[k]["unit"] for k in pair}, tested_range=bounds,
               resolution={k: axis[1] for k, axis in zip(pair, axes)}, full_grid=full,
               tested_points=0, skipped_points=0, nearest_flip=None, alternative_action=None,
               each_alone=None, tied_flips=[], binding_condition=[], result="not_assessable",
               post_hoc=post_hoc, limitations=["smallest tested joint change, not a proven minimum"])
    if reason:
        return dict(row, reason=reason)

    a, b = pair
    best = None
    winners = []
    for da, va, sa in axes[0][0]:
        for db, vb, sb in axes[1][0]:
            trial = {**values, a: va, b: vb}
            if not ratios(rule, trial, a) or not ratios(rule, trial, b):
                continue
            row["tested_points"] += 1
            other = decide(rule, trial)
            if other == action:
                continue
            distance = max(sa, sb), sa + sb
            if best is None or distance < best:
                best = distance
                winners.clear()
            if distance == best:
                flip = dict(changes={a: plain(da), b: plain(db)}, values={a: plain(va), b: plain(vb)},
                            range_shares={a: str(sa), b: str(sb)}, largest_share=str(best[0]))
                winners.append(((sa, da > 0, db > 0), flip, other, trial))

    row["skipped_points"] = axes[0][2] * axes[1][2] - row["tested_points"]
    if not row["tested_points"]:
        return dict(row, reason="no_feasible_points")
    if not winners:
        return dict(row, result="no_flip_in_range" if full else "no_flip_at_tested_points")
    winners.sort(key=lambda w: w[0])
    _, flip, other, trial = winners[0]
    alone = {}
    for key in pair:
        single = {**values, key: trial[key]}
        alone[key] = decide(rule, single) if ratios(rule, single, key) else None
    return dict(row, result="flip_found", nearest_flip=flip, alternative_action=other, each_alone=alone,
                binding_condition=binding_conditions(rule, values, trial),
                tied_flips=[dict(f, alternative_action=alt) for _, f, alt, _ in winners[1:]])


def calculate(d, a, b=None, original=None, extra=()):
    original = d if original is None else original
    same = (d.get("rule_id") == original.get("rule_id") and identical(d.get("rule"), original.get("rule")))
    prior = original.get("ranges", [])
    retained = {r["id"] for r in prior if same and any(identical(r, new) for new in d.get("ranges", []))}
    withdrawn = [r for r in prior if r["id"] not in retained]
    report = dict(baseline_action=None, overall="not_assessable", reason="declared_not_assessable",
                  results=[], withdrawn=withdrawn)
    old_rule = original.get("rule")
    if not same and old_rule and comparisons(old_rule):
        report["withdrawn_comparisons"] = list(comparisons(old_rule))
    pairs = d.get("pairs", [])
    old_pairs = original.get("pairs", [])
    if pairs or old_pairs:
        kept = {frozenset(p) for p in pairs if retained.issuperset(p)} & set(map(frozenset, old_pairs))
        combined = dict(overall="not_assessable", results=[],
                        withdrawn=[p for p in old_pairs if frozenset(p) not in kept])
        report["combined"] = combined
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
    if pairs:
        ranges = {r["id"]: r for r in d["ranges"]}
        combined["results"] = [search_pair(rule, p, ranges, values, action, reason, frozenset(p) not in kept)
                               for p in pairs]
        statuses = {r["result"] for r in combined["results"] if not r["post_hoc"]}
        if "flip_found" in statuses:
            combined["overall"] = "flip_found"
        elif statuses and "not_assessable" not in statuses:
            combined["overall"] = ("no_flip_at_tested_points" if "no_flip_at_tested_points" in statuses
                                   else "no_flip_in_range")
    rows = [search(rule, r, values, action, reason, r["id"] not in retained)
            for r in [*d["ranges"], *extra]]
    if comparisons(rule):
        report["comparisons"] = [] if reason else list(gaps(rule, values, not same))
        if not d["ranges"]:
            reason = reason or "no_ranges_declared"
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


def pre_execution_lock(root, tracks):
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
            original = lock
    return original


def pre_execution_declaration(root, tracks):
    lock = pre_execution_lock(root, tracks)
    return read(locked_path(root, lock, "stage3/plausible_ranges.json")) if lock else {}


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
    data = dict(schema_version=1, case_id=read(root / "run_start.json")["case_id"],
                rule_ref=ref(root, latest(root / "stage3", "stage3_design.md")),
                stage3_ranges_ref=ref(root, latest(root / "stage3", "plausible_ranges.json")),
                stage4_evidence_refs=[ref(root, p) for p in paths + [latest(root / "stage4", "lock.json")]],
                **calculate(d, *map(evidence_values, paths), original, extra))
    from gates.harness import modes
    fallback = modes.fallback(root)
    if fallback:
        data["mode_fallback"] = dict(fallback, scope=MEASURED_ONLY)
        if any(reason in fallback["reasons"] for reason in modes.DISAGREEMENT_REASONS):
            split = disagreement(*(sweep_results(d, evidence_values(p))[1] for p in paths))
            if split:
                data["track_disagreement"] = split
    return data


MEASURED_ONLY = "These changes test the measured rule only. The verified mode fallback set the action."


def rule_action(data):
    """The action the measured rule must account for. A mode fallback answers to its own checks."""
    return None if data.get("mode_fallback") else data["baseline_action"]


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


def check_claims(body, overall, combined=None, measured_only=False):
    for line in re.split(r"(?<=[.!?])\s+|\n", body.lower()):
        if not re.search(r"\b(decision|action|recommendation|conclusion|rule)\b", line):
            continue
        for m in CLAIM.finditer(line):
            if re.search(r"\b(?:not|never|no|without|cannot|\w+n['’]t)\b(?:\W+\w+){0,2}\W*$", line[:m.start()]):
                continue
            require(m[2] and overall == "no_flip_in_range" and re.search(r"\b(tested|declared range)\b", line),
                    "FRAG_UNSUPPORTED_CLAIM " + line)
            require(not measured_only or "measured rule" in line,
                    "FRAG_UNSUPPORTED_CLAIM the mode fallback set the action, so limit this to the measured rule")
            # A withdrawn pair may have flipped, so it limits the claim as well.
            if combined and (combined["withdrawn"]
                             or any(r["result"] != "no_flip_in_range" for r in combined["results"])):
                require(re.search(r"\b(alone|individually|one at a time|single-input)\b", line),
                        "FRAG_UNSUPPORTED_CLAIM limit to inputs moving alone, individually, "
                        "one at a time or single-input changes")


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
    submitted = normalized(submission.get("decision_action", submission.get("decision")))
    fallback = data.get("mode_fallback")
    if fallback and submitted != normalized(fallback["decision_action"]):
        errors.append("FRAG_ACTION_MISMATCH set decision_action to the verified mode fallback")
    action = rule_action(data)
    if action and submitted != action:
        errors.append("FRAG_ACTION_MISMATCH set decision_action to the locked action")
    if data.get("withdrawn_comparisons") or any(r["post_hoc"] for r in data.get("comparisons", ())) or any(
            block["withdrawn"] or any(r["post_hoc"] for r in block["results"])
            for block in (data, data.get("combined")) if block):
        if not re.search(r"\bpost[-_ ]hoc\b", conclusion, re.I):
            errors.append("FRAG_POST_HOC_UNDISCLOSED")
    split = data.get("track_disagreement")
    if split and not re.search(r"\btracks_disagree\b", conclusion):
        errors.append("FRAG_DISAGREEMENT_UNDISCLOSED state tracks_disagree and what each track found")
    try:
        check_trace(root, conclusion, submission, action)
    except ValueError as exc:
        errors.append(str(exc))
    try:
        # One track's quiet range cannot support a claim that the other track contradicts.
        check_claims(conclusion + "\n" + "\n".join(strings(submission)), "not_assessable" if split else data["overall"],
                     data.get("combined"), measured_only=bool(fallback))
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
        inputs = list(dict.fromkeys(k for c in branches[applied]["when"]
                                    for k in (c["input"], c.get("compare_to")) if k)) if hits else []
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


def replay_sweep(root, script, inputs, design):
    """Give each implementation only its own measured inputs and the locked rule."""
    import sqlite3
    import tempfile
    from contextlib import closing
    from pathlib import Path
    from gates.harness import isolation

    if script.suffix == ".sql":
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("PRAGMA query_only=ON")
            db.set_authorizer(lambda op, *_: sqlite3.SQLITE_DENY if op in (
                sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_PRAGMA) else sqlite3.SQLITE_OK)
            db.set_progress_handler(lambda: 1, 50_000_000)
            try:
                query = script.read_text()
                require(":inputs" in query and ":design" in query, "SQL must use :inputs and :design")
                rows = db.execute(query, dict(inputs=json.dumps(inputs), design=json.dumps(design))).fetchmany(2)
                require(len(rows) == 1 and len(rows[0]) == 1, "Expected one SQL fragility result")
                return json.loads(rows[0][0])
            except sqlite3.Error as exc:
                raise ValueError(f"Fragility SQL failed: {exc}") from exc
    require(all(name in script.read_text() for name in ("inputs.json", "design.json")),
            "R must read inputs.json and design.json")
    tools = isolation.canary(root)
    binary, mounts, env, _ = isolation.runtime(root, "Rscript", tools)
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        (tmp / "work").mkdir()
        binds = {"/work/sweep.R": script}
        for key, obj in (("inputs", inputs), ("design", design)):
            binds[f"/work/{key}.json"] = save(tmp / key, obj)
        cmd = isolation.command(tools, tmp, mounts, binds, [binary["path"], "--vanilla", "sweep.R"])
        return json.loads(isolation.probe(cmd, env=env))


def sweep_inputs(rule, data, values, reason):
    """Give a sweep the evidence behind its baseline, including what made one unavailable."""
    if reason == "input_missing":
        return {}
    if reason != "baseline_infeasible":
        return {k: plain(v) for k, v in values.items()}
    raw = {k: resolve(data, s["pointer"]) if "pointer" in s else s["locked_value"] for k, s in rule["inputs"].items()}
    return {k: plain(number(v)) if numeric(v) and rule["inputs"][k]["unit"] != "category"
            else json.loads(json.dumps(v, default=float)) for k, v in raw.items()}


def sweep_results(d, data):
    """Return one track's inputs and the results they support under the locked rule."""
    values, action, reason = baseline(d["rule"], data)
    result = calculate(d, data)
    rows = result["results"] + result.get("combined", {}).get("results", [])
    # The baseline is the locked action on the saved values, exactly as fragility.json and Gate 5 read it.
    # It is null only when the evidence supports none. A rounding conflict keeps it and gives the reason.
    expected = dict(baseline_action=action,
                    nearest_change_actions=[r["alternative_action"] for r in rows],
                    nearest_changes=[r["nearest_flip"] for r in rows])
    if reason:
        expected["reason"] = reason
    return sweep_inputs(d["rule"], data, values, reason), expected


def disagreement(a, b):
    """Return what each track found when the sweeps differ, else None."""
    a, b = ({k: r[k] for k in ("baseline_action", "reason", "nearest_change_actions") if k in r} for r in (a, b))
    return None if identical(a, b) else dict(track_a=a, track_b=b)


def sweep_precision(results):
    """Discard only fractional padding from numeric grid coordinates, never category labels."""
    if not isinstance(results, dict) or not isinstance(results.get("nearest_changes"), list):
        return results

    def unpad(value):
        if isinstance(value, str) and re.fullmatch(r"-?[0-9]+\.[0-9]+", value):
            return value.rstrip("0").rstrip(".")
        return value

    flips = []
    for item in results["nearest_changes"]:
        if isinstance(item, dict):
            item = item.copy()
            # Category flips have a null change, even for numeric-looking labels.
            if isinstance(item.get("change"), str) and "value" in item:
                for key in ("change", "value"):
                    item[key] = unpad(item[key])
            for key in ("changes", "values"):
                if isinstance(item.get(key), dict):
                    item[key] = {name: unpad(v) for name, v in item[key].items()}
        flips.append(item)
    return dict(results, nearest_changes=flips)


def check_independence(root, rerun=True):
    """Compare both saved sweeps with the locked rule. Only the replay of an old run may skip rerunning the scripts."""
    from gates.harness import modes
    d = declaration(root)
    directory = root / "stage5"
    found = []
    for track, language, ext in (("a", "SQL", "sql"), ("b", "R", "R")):
        stem = "fragility_track_" + track
        record = read(latest(directory, stem + ".json"))
        script = latest(directory, stem + "." + ext)
        source = newest(live_paths(root / "stage4", "track_" + track))
        inputs, expected = sweep_results(d, evidence_values(source))
        if isinstance(record, dict) and "results" in record:
            record["results"] = sweep_precision(record["results"])
        require(identical(record, dict(track=track.upper(), language=language, source=ref(root, source),
                                       script=ref(root, script), inputs=inputs, results=expected)),
                f"{stem}: supply independent {language} inputs and nearest-change results matching the locked rule")
        require(not rerun or identical(sweep_precision(replay_sweep(root, script, inputs, d)), expected),
                f"{stem}: {language} replay disagrees")
        found.append(expected)
    split = disagreement(*found)
    if split:
        # Builds on opposite sides of a controlling bar must differ. No other fallback excuses it,
        # and neither does a track without a baseline. Finish checks require the disclosure.
        fallback = modes.fallback(root)
        require(fallback and any(reason in fallback["reasons"] for reason in modes.DISAGREEMENT_REASONS)
                and all(r["baseline_action"] for r in found),
                "Fragility tracks disagree on baseline, its reason or nearest-change action")
