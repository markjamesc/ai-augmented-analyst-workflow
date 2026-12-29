"""Seeded synthetic inputs, batch comparison and offline deletion minimization."""
import hashlib
import json
from copy import deepcopy

VERSION = 1
INVARIANTS = dict(join_fan_out="INV_FAN", boundary_flip="INV_BOUND", missingness_spike="INV_MISS",
                  empty_group="INV_EMPTY", subgroup_reversal="INV_POOL", failed_applies_when="INV_COND")


def _templates():
    def make(flags, *, sites="s", groups="a", op=">=", threshold=80, conditions=("met",)):
        rows = [dict(id=f"r{i}", site=s, group=g, arm=arm, flag=v)
                for i, (s, g, arm, v) in enumerate(flags, 1)]
        return dict(records=rows, sites=[dict(site=s, in_scope=int(s != "x")) for s in sites],
                    groups=list(groups), rule=dict(threshold_pct=threshold, operator=op, max_missing_pct=15),
                    conditions=[dict(id=f"k{i}", source="analyst" if c == "extra" else "locked",
                                     status="unknown" if c == "extra" else c) for i, c in enumerate(conditions)])

    def block(q, z=0, blanks=(), site="s", group="a", arm="new"):
        return [(site, group, arm, v) for v in [1]*q + [0]*z + list(blanks)]

    for sites in ("sstx", "stx", "sttt", "ssst", "st"):
        yield "join_fan_out", make(block(3) + block(0, 2, site="t") + block(1, site="x"),
                                   sites=sites, threshold=70 if sites != "sttt" else 60)
    for q, t, op in ((29, 29, ">="), (7, 7, ">"), (28, 29, ">="), (30, 29, ">"), (80, 80, "<=")):
        yield "boundary_flip", make(block(q, 100-q), threshold=t, op=op)
    for rows in (block(14, 3, [None]*3), block(14, 2, [None]*3), block(10, 0, ["", None]),
                 block(16, 2) + block(0, 0, [None]*2, group="b"), block(7, 1)):
        yield "missingness_spike", make(rows, groups="ab" if rows[-1][1] == "b" else "a")
    for rows in (block(1, site="x"), block(0, 0, [None]), block(4, 1),
                 block(4, 1) + block(0, 2, group="b"), block(2) + block(1, group="b")):
        yield "empty_group", make(rows, groups="ab", threshold=5, op="<")
    for a, b, c, d in (((2, 0), (7, 1), (3, 5), (0, 2)), ((1, 0), (0, 0), (6, 3), (0, 0)),
                        ((3, 1), (2, 2), (2, 2), (1, 3)), ((7, 1), (2, 0), (0, 2), (3, 5)),
                        ((1, 1), (2, 2), (3, 3), (1, 1))):
        rows = block(*a) + block(*b, arm="old") + block(*c, group="b") + block(*d, group="b", arm="old")
        yield "subgroup_reversal", make(rows, groups="ab", threshold=80 if not sum(b) else 50)
    for conditions in (("failed",), ("unknown",), ("met", "extra"), ("met", "failed"), ("met",)):
        yield "failed_applies_when", make(block(9, 1), conditions=conditions)


def generate(seed):
    if type(seed) is not int:
        raise ValueError("integer seed required")
    counter = 0

    def choice(_):
        nonlocal counter
        counter += 1
        return hashlib.sha256(f"{VERSION}:{seed}:{counter}".encode()).digest()

    cases, index = [], {}
    for cls, inputs in sorted(_templates(), key=choice):
        # Vary volumes while keeping equality cases exact. Duplicate observations
        # get fresh identities, unlike duplicate lookup rows.
        if cls != "boundary_flip" and choice(None)[0] % 2:
            rows = inputs["records"]
            rows.extend([dict(r, id=f"r{i}") for i, r in enumerate(rows, len(rows)+1)])
        if cls == "boundary_flip" and inputs["rule"]["operator"] == "<=":
            inputs["rule"]["operator"] = ("<", "<=")[choice(None)[0] % 2]
        for name in ("records", "sites", "groups"):
            inputs[name].sort(key=choice)
        key = f"case_{len(cases)+1:03}"
        cases.append(dict(id=key, inputs=inputs))
        index[key] = cls
    return dict(seed=seed, generator_version=VERSION, cases=cases, classes=index)


def difference(left, right, path=""):
    if isinstance(left, dict) and isinstance(right, dict):
        for k in list(left) + sorted(right.keys() - left.keys()):
            field = f"{path}.{k}" if path else k
            if k not in right or k not in left:
                return field
            diff = difference(left[k], right[k], field)
            if diff:
                return diff
    elif isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            return path or "$"
        for i, (a, b) in enumerate(zip(left, right)):
            diff = difference(a, b, f"{path}[{i}]")
            if diff:
                return diff
    elif type(left) in (int, float) and type(right) in (int, float):
        if left != right:
            return path or "$"
    elif type(left) is not type(right) or left != right:
        return path or "$"


def judge(cases, observed, expected, runtime_ms=0):
    for case in cases["cases"]:
        key = case["id"]
        cls = cases["classes"][key]
        want, got = expected[key], observed[key]
        field = difference(want, got)
        digest = hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
        yield dict(suite_id="rate_rule", generator_version=VERSION, seed=cases["seed"],
                   failure_class=cls, case_id=key, input_ref=digest, invariant_id=INVARIANTS[cls],
                   oracle_ref="rate_rule/1", expected_branch=want["branch"], observed_branch=got.get("branch"),
                   verdict="FAIL" if field else "PASS", first_difference=field,
                   runtime_ms=runtime_ms, minimized_case_ref=None)


def deletions(case):
    for name in ("records", "sites", "groups", "conditions"):
        for i in range(len(case["inputs"][name])):
            test = deepcopy(case)
            data = test["inputs"]
            del data[name][i]
            if data["groups"] and all(r["group"] in data["groups"] for r in data["records"]):
                yield test


def shrink(case, evaluate_batch):
    """Batch callback returns one verdict record per candidate, in order."""
    def signal(row):
        return tuple(row[k] for k in ("verdict", "invariant_id", "first_difference",
                                     "expected_branch", "observed_branch"))

    target = signal(evaluate_batch([case])[0])
    if target[0] != "FAIL" or not target[2]:
        raise ValueError("no reproducible failure")
    while True:
        candidates = list(deletions(case))
        results = evaluate_batch(candidates) if candidates else []
        if len(results) != len(candidates):
            raise ValueError("incomplete batch")
        smaller = next((c for c, r in zip(candidates, results) if signal(r) == target), None)
        if smaller is None:
            return case
        case = smaller
