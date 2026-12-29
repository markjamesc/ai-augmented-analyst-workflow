"""Standalone synthetic track. Each mutation changes a single implementation choice."""
import json
import os
from pathlib import Path

DEFECT = None


def solve(data, defect=None):
    sites = [s["site"] for s in data["sites"] if s["in_scope"]]
    records = []
    seen = set()
    for r in data["records"]:
        key = tuple(r[k] for k in ("site", "group", "arm", "flag")) if defect == "J2" else r["id"]
        if key in seen or r["site"] not in sites:
            continue
        seen.add(key)
        flag = r["flag"]
        if flag in (None, ""):
            if defect == "N4":
                continue
            if defect == "N1" or defect == "N5" and flag == "":
                flag = 0
        elif defect == "N3" and not flag:
            flag = None
        records.extend([dict(r, flag=flag)] * (sites.count(r["site"]) if defect == "J1" else 1))

    def summary(rows):
        q = sum(r["flag"] == 1 for r in rows)
        n = q + sum(r["flag"] == 0 for r in rows)
        rate = [q, n] if n else None
        if defect == "Z1" and not n:
            rate = [0, 1]
        if defect == "Z3" and not q:
            rate = None
        return dict(eligible=len(rows), known=n, qualifying=q, rate=rate)

    def direction(rows):
        new, old = (summary([r for r in rows if r["arm"] == a]) for a in ("new", "old"))
        if not new["known"] * old["known"]:
            return "undefined"
        diff = new["qualifying"]*old["known"] - old["qualifying"]*new["known"]
        return "equal" if not diff else "new_higher" if diff > 0 else "old_higher"

    result = summary(records)
    groups, directions = {}, {}
    pooled = direction(records)
    for g in data["groups"]:
        subset = [r for r in records if r["group"] == g]
        if subset or defect != "Z2":
            groups[g] = summary(subset)
        directions[g] = pooled if defect == "R1" else direction(subset)
    defined = [d for d in directions.values() if d != "undefined"]
    if defect == "R2" and defined:
        pooled = defined[0]
    strict = {"new_higher", "old_higher"}
    reversal = len(defined) >= 2 and all({pooled, d} == strict for d in defined)
    rule = data["rule"]
    n, q = result["known"], result["qualifying"]
    missing = len(records)-n
    conditions = data["conditions"]
    failed = any((c["source"] == "locked" or defect == "C3") and c["status"] != "met"
                 and not (defect == "C2" and c["status"] == "unknown")
                 for c in (conditions[:1] if defect == "C4" else conditions))
    over = missing*100 - rule["max_missing_pct"]*len(records)
    if defect == "N6":
        over = max((g["eligible"]-g["known"])*100-rule["max_missing_pct"]*g["eligible"] for g in groups.values())
    if failed and defect != "C1":
        branch = "condition_failed"
    elif not n and defect != "Z1":
        branch = "no_rate"
    elif over > 0 or defect == "N2" and not over:
        branch = "missing_over_limit"
    else:
        op = rule["operator"]
        if defect == "X1":
            op = op[0] if len(op) == 2 else op+"="
        delta = q*100 - rule["threshold_pct"]*(n or 1)
        if defect == "X2":
            delta = q/n*100-rule["threshold_pct"]
        if defect == "R3":
            rates = [g["qualifying"]/g["known"] for g in groups.values() if g["known"]]
            delta = sum(rates)*100/len(rates)-rule["threshold_pct"]
        ok = {"<": delta < 0, ">": delta > 0, "<=": delta <= 0, ">=": delta >= 0}[op]
        branch = "threshold_met" if ok else "threshold_not_met"
    return dict(result, missing=missing, branch=branch, action="expand" if branch == "threshold_met" else "hold",
                groups=groups, pooled_direction=pooled, group_directions=directions, reversal=reversal,
                limits=[c["id"] for c in conditions if c["source"] == "analyst" and c["status"] != "met"])


if __name__ == "__main__":
    if "HARNESS_FIXTURES" in os.environ:
        rows = json.loads(Path(os.environ["HARNESS_FIXTURES"]).read_text())["fixtures"]
        assert all(set(row) == {"id", "inputs"} for row in rows)
        path = Path(os.environ["HARNESS_FIXTURE_OUT"]) / "batch.json"
        path.write_text(json.dumps({r["id"]: solve(r["inputs"], DEFECT) for r in rows}))
    else:
        assert Path("input/data.sqlite").read_bytes().startswith(b"SQLite")
        Path(os.environ["HARNESS_LIVE_OUT"]).write_text('{"answer":1}')
