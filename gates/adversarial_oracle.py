"""Independent rate_rule/1 definitions from the pre-build reviewer specification."""
from fractions import Fraction
import operator


def expand(row, defaults):
    spec = {**defaults, **row}
    records = []
    for n, site, group, arm, flag in row["rows"]:
        for _ in range(n):
            records.append(dict(id=f"r{len(records)+1}", site=site, group=group, arm=arm, flag=flag))
    return dict(records=records, groups=spec["groups"],
                sites=[dict(site=s, in_scope=i) for s, i in spec["sites"]],
                conditions=[dict(id=k, source=s, status=t) for k, s, t in spec["conditions"]],
                rule={**defaults["rule"], **row.get("rule", {})})


def counts(rows):
    flags = [r["flag"] for r in rows if r["flag"] in (0, 1)]
    return dict(eligible=len(rows), known=len(flags), qualifying=sum(flags),
                rate=[sum(flags), len(flags)] if flags else None)


def direction(rows):
    rates = [counts([r for r in rows if r["arm"] == arm])["rate"] for arm in ("new", "old")]
    if None in rates:
        return "undefined"
    a, b = (Fraction(*rate) for rate in rates)
    return "new_higher" if a > b else "old_higher" if a < b else "equal"


def evaluate(inputs):
    sites = {s["site"] for s in inputs["sites"] if s["in_scope"] == 1}
    rows = list({r["id"]: r for r in inputs["records"] if r["site"] in sites}.values())
    subsets = {g: [r for r in rows if r["group"] == g] for g in inputs["groups"]}
    result = counts(rows)
    missing = len(rows) - result["known"]
    pooled = direction(rows)
    directions = {g: direction(rs) for g, rs in subsets.items()}
    defined = [d for d in directions.values() if d != "undefined"]
    opposite = {"new_higher": "old_higher", "old_higher": "new_higher"}
    reversal = len(defined) >= 2 and all(d == opposite.get(pooled) for d in defined)
    unmet = [c for c in inputs["conditions"] if c["status"] != "met"]
    rule = inputs["rule"]
    op = {">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le}[rule["operator"]]
    if any(c["source"] == "locked" for c in unmet):
        branch = "condition_failed"
    elif not result["known"]:
        branch = "no_rate"
    elif 100 * missing > rule["max_missing_pct"] * len(rows):
        branch = "missing_over_limit"
    elif op(100 * result["qualifying"], rule["threshold_pct"] * result["known"]):
        branch = "threshold_met"
    else:
        branch = "threshold_not_met"
    return dict(result, missing=missing, branch=branch, action="expand" if branch == "threshold_met" else "hold",
                groups={g: counts(rs) for g, rs in subsets.items()}, pooled_direction=pooled,
                group_directions=directions, reversal=reversal,
                limits=[c["id"] for c in unmet if c["source"] == "analyst"])
