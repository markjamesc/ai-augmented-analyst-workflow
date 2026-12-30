"""Stage 3 synthetic-only coverage, sweep replay and threshold history."""
import json

from gates import adversarial as adv, adversarial_oracle, fragility as f
from gates.harness.files import latest, read, ref, require, versions
from gates.harness.tracks import expected

DEFAULT = dict(schema_version=1, status="not_applicable", reason="No quantitative comparison applies.")


def ids(items):
    return isinstance(items, list) and items and all(map(f.text, items)) and len(set(items)) == len(items)


def validate(data, truth, packet=None):
    require(isinstance(data, dict) and type(data.get("schema_version")) is int
            and data["schema_version"] == 1, "ADV_INVALID schema")
    if data.get("status") == "not_applicable":
        require(data.keys() == DEFAULT.keys() and f.text(data.get("reason")), "ADV_INVALID reason")
        return list(adv.INVARIANTS)
    classes = data.get("classes")
    require(data.get("status") == "declared" and isinstance(classes, dict)
            and classes.keys() == adv.INVARIANTS.keys()
            and data.keys() <= {"schema_version", "status", "classes", "expected_order", "generated"},
            "ADV_INVALID classes")
    skipped = []
    for name, row in classes.items():
        require(isinstance(row, dict), "ADV_INVALID " + name)
        if set(row) == {"not_applicable"} and f.text(row["not_applicable"]):
            skipped.append(name)
        else:
            require(set(row) == {"fixtures"} and ids(row["fixtures"]), "ADV_INVALID " + name)
            require(set(row["fixtures"]) <= truth.keys(), "ADV_UNKNOWN_FIXTURE " + name)
    orders = data.get("expected_order", {})
    require(isinstance(orders, dict) and all(f.identifier(k) and ids(v) and all(map(f.identifier, v))
                                            for k, v in orders.items()), "ADV_INVALID expected_order")
    if "generated" in data:
        g = data["generated"]
        require(isinstance(g, dict) and set(g) == {"generator_version", "seed", "case_ids"}
                and type(g["seed"]) is int and type(g["generator_version"]) is int
                and g["generator_version"] == adv.VERSION and ids(g["case_ids"]), "ADV_INVALID generated")
        suite = adv.generate(g["seed"])
        require(suite == adv.generate(g["seed"]), "ADV_SEED_MISMATCH replay")
        rows = {c["id"]: c for c in suite["cases"]}
        actual = {c.get("id"): c for c in (packet or [])}
        for k in g["case_ids"]:
            require(k in truth, "ADV_UNKNOWN_FIXTURE " + k)
            require(k in rows and f.identical(actual.get(k), rows[k]), "ADV_SEED_MISMATCH " + k)
            require(f.identical(truth[k], adversarial_oracle.evaluate(rows[k]["inputs"])),
                    "ADV_ORACLE_MISMATCH " + k)
    return skipped


def declaration(root):
    directory = root / "stage3"
    require(versions(directory / "adversarial.json"), "ADV_MISSING " + json.dumps(DEFAULT))
    try:
        data = read(latest(directory, "adversarial.json"))
    except ValueError as exc:
        raise ValueError(f"ADV_INVALID {exc}") from exc
    path = latest(directory, "fixtures.json", "stage3_fixtures_expected.json")
    truth = expected(path)
    rows = read(path)
    if isinstance(rows, dict):
        rows = rows.get("fixtures", rows.get("expected", rows))
    packet = [{k: r[k] for k in ("id", "inputs") if k in r} for r in rows] if isinstance(rows, list) else []
    skipped = validate(data, truth, packet)
    return data, skipped


def disclosure(data):
    if "reason" in data:
        yield data["reason"]
    for row in data.get("classes", {}).values():
        if "not_applicable" in row:
            yield row["not_applicable"]
    yield from f.strings(data.get("expected_order", {}))


def grid(rule, r, values, limits):
    key = r["id"]
    x = values[key]
    if r["kind"] == "category":
        choices = [x] + [v for v in r["alternatives"] if not f.matches(x, "==", v, True)]
        if len(choices) > 401:
            limits.append(key + " coarsened alternatives")
            choices = [choices[i*(len(choices)-1)//400] for i in range(401)]
        return choices, None
    step = f.number(r["step"])
    lo, hi = (int(f.number(r[k])/step) for k in ("lower_change", "upper_change"))
    if hi-lo <= 400:
        return [x+i*step for i in range(lo, hi+1)], step
    limits.append(key + " coarsened grid with boundary points")
    indices = {lo, hi, 0}
    for point in f.flip_points(rule, key, values):
        n = (point-x) // step
        indices.update(i for i in (n-1, n, n+1) if lo <= i <= hi)
    if len(indices) > 401:
        limits.append(key + " threshold neighborhoods exceed cap")
        indices = {lo, hi, 0, *sorted(indices - {lo, hi, 0})[:398]}
    stride = (hi-lo)//max(1, 402-len(indices)) + 1
    indices.update(range(lo+stride, hi, stride))
    return [x+i*step for i in sorted(indices)], stride*step


def sweep(d, fixtures, coverage):
    limits, tested, transitions, unexpected = [], [], [], []
    report = dict(schema_version=1, seed=coverage.get("generated", {}).get("seed"),
                  fixture_ids=[], tested_values=tested, branch_transitions=transitions,
                  unexpected_transitions=unexpected, limitations=limits)
    if d["status"] != "declared":
        limits.append("No assessable rule")
        return report
    rule = d["rule"]
    orders = coverage.get("expected_order", {})
    require(orders.keys() <= {r["id"] for r in d["ranges"]}, "ADV_INVALID unknown range")
    boundary = coverage.get("classes", {}).get("boundary_flip", {}).get("fixtures", [])
    eligible = []
    for fid in sorted(fixtures, key=lambda k: (k not in boundary, k)):
        values, _, reason = f.baseline(rule, fixtures[fid], fixture=True)
        if reason:
            limits.append(f"{fid} skipped {reason}")
        elif len(eligible) < 3:
            eligible.append((fid, values))
        else:
            limits.append(f"{fid} skipped fixture cap")
    report["fixture_ids"] = [fid for fid, _ in eligible]
    if not d["ranges"]:
        limits.append("No ranges declared, so only current gaps are reported at Stage 5")
    for r in d["ranges"]:
        key = r["id"]
        order = orders.get(key)
        if not order:
            limits.append(key + " no order declared")
        for fid, values in eligible:
            points, step = grid(rule, r, values, limits)
            previous = None
            count = 0
            for value in points:
                trial = {**values, key: value}
                if (not f.feasible(rule["inputs"][key]["unit"], value) or not f.ratios(rule, trial, key)
                        or not all(f.matches(value, c["operator"], c["value"]) for c in r["constraints"])):
                    continue
                count += 1
                action = f.decide(rule, trial)
                if previous != action:
                    change = {"range_id": key, "fixture_id": fid, "at": f.plain(value),
                              "from": previous, "to": action}
                    if previous is not None:
                        transitions.append(change)
                    if order and (action not in order or previous in order and order.index(action) <= order.index(previous)):
                        unexpected.append(change)
                previous = action
            if count < len(points):
                limits.append(f"{key} {fid} skipped {len(points)-count} infeasible points")
            tested.append(dict(range_id=key, fixture_id=fid, lower=f.plain(points[0]), upper=f.plain(points[-1]),
                               step=f.plain(step), points=count))
    return report


def report(root):
    directory = root / "stage3"
    coverage, _ = declaration(root)
    fixtures = latest(directory, "fixtures.json", "stage3_fixtures_expected.json")
    return dict(sweep(f.declaration(root), expected(fixtures), coverage), fixtures_ref=ref(root, fixtures),
                range_ref=ref(root, latest(directory, "plausible_ranges.json")),
                adversarial_ref=ref(root, latest(directory, "adversarial.json")))


def check_record(root):
    try:
        saved = read(latest(root / "stage3", "sensitivity.json"))
    except ValueError as exc:
        raise ValueError("SENS_STALE") from exc
    require(f.identical(saved, report(root)), "SENS_STALE")
    require(not saved["unexpected_transitions"], "SENS_UNEXPECTED_TRANSITION " + str(saved["unexpected_transitions"][:3]))


def thresholds(rule):
    units = rule["inputs"]
    relative = set()
    for c in f.comparisons(rule).values():
        kind = "ratio" if "ratio" in c else "margin"
        relative.add((f"{units[c['input']]['unit']} comparison {kind}", f.number(c.get(kind, 0)), c["operator"]))
    return relative | {(units[c["input"]]["unit"], f.number(c["threshold"]), c["operator"])
            for b in rule["branches"] for c in b["when"] if f.numeric(c.get("threshold"))} | {
                (s["unit"], f.number(s["locked_value"]), "locked") for s in units.values()
                if f.numeric(s.get("locked_value"))}


def check_design(root):
    _, skipped = declaration(root)
    notes = ["not applicable: " + ", ".join(skipped)] if skipped else []
    d = f.declaration(root)
    if d["status"] == "declared":
        require(versions(root / "stage3/sensitivity.json"), "SENS_MISSING run harness sensitivity")
        current = thresholds(d["rule"])
        for path in reversed(versions(root / "stage3/lock.json")):
            lock = read(path)
            old = read(f.locked_path(root, lock, "stage3/plausible_ranges.json"))
            if old["status"] != "declared":
                continue
            prior = thresholds(old["rule"])
            if {t[:2] for t in prior} - {t[:2] for t in current}:
                require(read(latest(root / "stage1", "lock.json"))["locked_at_epoch_ns"] > lock["locked_at_epoch_ns"],
                        "SENS_THRESHOLD_RELOCK new Stakeholder lock required")
            notes.extend(f"added or changed {u} {op} {f.plain(v)}" for u, v, op in sorted(current-prior))
            break
    return "; ".join(notes)
