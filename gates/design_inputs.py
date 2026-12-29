"""Stage 4 build checks on the Stage 3 design receipt (gates/interval-and-inputs-v01). Both run in G4c, so through
gates.readiness they also block the Stage 4 technical lock. They are gate code only; no role or stage doc wording changes.

Optional design fields (artifacts/stage3_grok_design.json). When a field is absent the check passes with a "WARN:" detail
(and the gate record lists it under "warnings"), so a case that never declared it still passes:
  interval_methods: [{id, estimate, method}]       the interval/estimation method for each decision-rule estimate
                                                   (e.g. wilson, wald, clopper-pearson / exact, bootstrap)
  decision_rule.inputs: [name | {name|id}]         every input the decision rule reads; inputs named in
  decision_rule.applies_when[*].inputs and decision_rule.conditions[*].inputs count too

Stage 4 results receipt (artifacts/stage4/outputs.json), written per implementation (ra, rb, sql):
  interval_methods: {impl: {id: method}}           the method each implementation used
  decision_inputs:  {impl: {name: value}}          the printed value of every decision input (0 and false are values;
                                                   null, an empty string and a PENDING/TBD/TODO placeholder are not)

1. Interval method match: each design interval_methods id needs a recorded method in every implementation, and it must
   match the design's (names are compared by family: Wilson score = wilson, Clopper-Pearson = exact = clopper_pearson,
   normal approximation = wald; a plain "bootstrap" in the design accepts any bootstrap variant, a named variant must match).
   A missing or different method FAILs and the message names the id, implementation, design method and recorded method.
2. Printed decision inputs: every decision input needs a value in every implementation's decision_inputs. Missing ones
   FAIL and are listed. Stage 4 build failure only; nothing here is read by Stage 5.
"""
from __future__ import annotations

import re

from gates.common import PLACEHOLDER_RE

IMPLS = ("ra", "rb", "sql")
METHOD_CHECK = "Interval method: Stage 4 results record the method the Stage 3 design names"
INPUTS_CHECK = "Decision inputs: every input the decision rule reads is printed with a value"

_NOISE = {"interval", "intervals", "ci", "confidence", "score", "method", "test", "the", "a"}
_ALIASES = {
    "exact": "clopper_pearson", "clopper pearson": "clopper_pearson", "clopper pearson exact": "clopper_pearson",
    "exact clopper pearson": "clopper_pearson", "exact binomial": "clopper_pearson", "binomial exact": "clopper_pearson",
    "normal": "wald", "normal approximation": "wald", "normal approx": "wald", "wald normal": "wald",
}
_BOOT_QUALIFIERS = {"percentile", "bca", "basic", "studentized", "parametric", "nonparametric"}


def canon(method):
    """Canonical method family of a method name, or None when it is not written text."""
    if not isinstance(method, str) or not method.strip() or PLACEHOLDER_RE.search(method):
        return None
    toks = [t for t in re.sub(r"[^a-z0-9]+", " ", method.lower()).split() if t not in _NOISE]
    s = " ".join(toks)
    if not s:
        return None
    if "bootstrap" in toks:
        q = sorted(t for t in toks if t in _BOOT_QUALIFIERS)
        return "bootstrap" + (":" + "+".join(q) if q else "")
    return _ALIASES.get(s, s.replace(" ", "_"))


def methods_match(design, recorded):
    d, r = canon(design), canon(recorded)
    if d is None or r is None:
        return False
    if d == "bootstrap":                      # the design names no variant: any bootstrap variant is the named method
        return r.split(":")[0] == "bootstrap"
    return d == r


def _written(v):
    if v is None or isinstance(v, str) and (not v.strip() or PLACEHOLDER_RE.search(v)):
        return False
    return not isinstance(v, (list, dict)) or bool(v)


def _warn(g, name, why):
    g.add(name, True, "WARN: skipped, " + why)
    g.extra.setdefault("warnings", []).append(f"{name}: {why}")


def design_interval_methods(d):
    """[(id, method)] the design declares, or None when the field is absent. Malformed rows are returned with id None."""
    rows = d.get("interval_methods") if isinstance(d, dict) else None
    if rows is None:
        return None
    if not isinstance(rows, list):
        return [(None, None)]
    return [((r.get("id") if isinstance(r, dict) else None), (r.get("method") if isinstance(r, dict) else None)) for r in rows]


def design_inputs(d):
    """Sorted input names the decision rule reads, or None when decision_rule.inputs is absent. Raises ValueError on a malformed list."""
    rule = d.get("decision_rule") if isinstance(d, dict) else None
    if not isinstance(rule, dict) or "inputs" not in rule:
        return None
    names = []

    def take(items):
        if not isinstance(items, list):
            raise ValueError("inputs must be a list")
        for x in items:
            n = x if isinstance(x, str) else (x.get("name") or x.get("id")) if isinstance(x, dict) else None
            if not isinstance(n, str) or not n.strip():
                raise ValueError(f"input {x!r} has no name")
            names.append(n.strip())

    take(rule["inputs"])
    for key in ("applies_when", "conditions"):
        for row in rule.get(key) or []:
            if isinstance(row, dict) and "inputs" in row:
                take(row["inputs"])
    return sorted(set(names))


def stage4_checks(g, d, o):
    """d: Grok design, o: Stage 4 outputs record."""
    from gates.ml_branch import impls_for
    # ---- 1. interval method match
    declared = design_interval_methods(d)
    if declared is None:
        _warn(g, METHOD_CHECK, "the design has no interval_methods field")
    else:
        problems = []
        rec = o.get("interval_methods") if isinstance(o.get("interval_methods"), dict) else {}
        for iid, method in declared:
            if not (isinstance(iid, str) and iid.strip() and canon(method)):
                problems.append(f"design interval_methods row {iid!r} needs an id and a written method")
                continue
            for impl in impls_for(d, "interval_methods", iid):
                got = (rec.get(impl) or {}).get(iid) if isinstance(rec.get(impl), dict) else None
                if canon(got) is None:
                    problems.append(f"{iid}/{impl}: no method recorded (design names {method!r})")
                elif not methods_match(method, got):
                    problems.append(f"{iid}/{impl}: recorded {got!r} but the design names {method!r}")
        g.add(METHOD_CHECK, bool(declared) and not problems,
              "; ".join(problems) if problems else
              ("design interval_methods is empty" if not declared else
               f"every implementation recorded the designed method for {[i for i, _ in declared]}"))
    # ---- 2. printed decision inputs
    try:
        names = design_inputs(d)
        bad = None
    except ValueError as e:
        names, bad = None, str(e)
    if bad:
        g.add(INPUTS_CHECK, False, f"design decision_rule.inputs is malformed: {bad}")
    elif names is None:
        _warn(g, INPUTS_CHECK, "the design has no decision_rule.inputs field")
    else:
        rec = o.get("decision_inputs") if isinstance(o.get("decision_inputs"), dict) else {}
        missing = {}
        for impl in IMPLS:
            vals = rec.get(impl) if isinstance(rec.get(impl), dict) else {}
            gone = [n for n in names if impl in impls_for(d, "decision_inputs", n) and not _written(vals.get(n))]
            if gone:
                missing[impl] = gone
        g.add(INPUTS_CHECK, bool(names) and not missing,
              f"missing or valueless decision input(s): {missing}" if missing else
              ("design decision_rule.inputs is empty" if not names else
               f"all {len(names)} decision input(s) printed with a value in every implementation: {names}"))


def plausible_ranges(g, design):
    """The design receipt binds this optional project declaration."""
    if "plausible_ranges" in design:
        from gates import fragility
        try:
            fragility.validate(design["plausible_ranges"])
        except ValueError as exc:
            g.add("Plausible ranges", False, str(exc))
        else:
            g.add("Plausible ranges", True, "Validated design declaration")


def coverage_problem(design):
    if "adversarial_coverage" in design:
        from gates import sensitivity
        rows = design.get("fixtures") if isinstance(design.get("fixtures"), list) else []
        ids = {r["id"]: None for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str)}
        try:
            sensitivity.validate(design["adversarial_coverage"], ids)
        except ValueError as exc:
            return str(exc)
