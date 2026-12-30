"""Optional incremental net benefit, in one currency over one locked horizon."""
from pathlib import Path
import re

from gates import experiment as E, fragility as F, methodology, ml_branch as ML
from gates import project_provenance as PP, root_cause as RC, stakeholder as SH
from gates.common import gate_record_read, ref_current, safe_rel, text
from gates.experiment import check, number, read_rows, require
from gates.fragility import number as exact

RESULT = "tradeoff_result"
FORMULA = "value*benefit-(cost-reference_cost)"
RUN = "Tradeoff run: "
FINISH = "Tradeoff finish: "
SOURCE = "The cost and value figures came from the Stakeholder."


def active(d):
    return isinstance(d.get("tradeoffs"), dict) and d["tradeoffs"].get("mode") == "net_benefit"


def norm(s):
    return " ".join(s.lower().split())


def figures(root, doc, stage, lock):
    chats = [SH.Conversation(PP.document(root, SH.record_rel(s)), {}, "") for s in ("1", "2") if s <= stage]

    def lookup(sid, message):
        matches = [c for c in chats if sid in c.statements]
        require(len(matches) == 1 and any(s.get("statement") == sid for s in doc["sources"]), message)
        c = matches[0]
        st = c.statements[sid]
        cap, quote = c.captures[st["capture"]], st["quote"]
        require(cap["speaker"] == "stakeholder" and ref_current(root, cap), message)
        header, body = SH.parse_capture(Path(safe_rel(root, cap["path"])).read_bytes())
        require(header and header.get("SPEAKER") == "stakeholder" and SH._in(quote, body), message)
        if lock:
            require(E.timestamp(cap["timestamp"]) < E.timestamp(chats[-1].captures[lock["capture"]]["timestamp"]), message)
        return quote

    return validate_figures(doc["tradeoff_figures"], lookup)


def validate_figures(f, lookup):
    require(set(f) <= {"currency", "benefit_unit", "horizon", "reach_unit", "figures"}, "Unknown tradeoff_figures key")
    rows = f["figures"]
    RC.identifiers(rows)
    roles = [r["role"] for r in rows]
    require(roles.count("value") == 1 and roles.count("reach") <= 1 and
            len({r["option"] for r in rows if r["role"] == "cost"}) >= 2, "Give value and costs including reference")
    currency, unit, horizon = (norm(f[k]) for k in ("currency", "benefit_unit", "horizon"))
    units = dict(value=[currency+" per "+unit], cost=[currency+" per "+horizon])
    require(currency and unit and horizon, "Specify currency, benefit unit and horizon")
    if "reach" in roles:
        reach = norm(f["reach_unit"])
        require(reach and reach != horizon, "Distinguish reach from horizon")
        units.update(reach=[reach+" per "+horizon])
        units["cost"].append(currency+" per "+reach)
    for r in rows:
        require(set(r) <= {"id", "role", "amount", "unit", "statement", "option", "reason"}, "Unknown figure key")
        role, amount, sid = r["role"], r["amount"], r["statement"]
        require(F.identifier(r["id"]) and (text(r["option"]) if role == "cost" else "option" not in r), "Check figure ids and options")
        require(norm(r["unit"]) in units[role], "Expected "+" or ".join(units[role]))
        message = "Ask the Stakeholder to state the amount for "+r["id"]
        quote = lookup(sid, message)
        if amount is None:
            require(text(r["reason"]), "Explain the unknown figure")
        else:
            require(number(amount) and (amount >= 0 if role == "cost" else amount > 0)
                    and (exact(amount) in map(exact, SH.numbers(quote, words=True)) or
                         amount == 0 and re.search(r"\b(free|nothing|no cost)\b", quote, re.I)), message)
    return True


def figure_checks(g, doc, stage, lock=None):
    if "tradeoff_figures" in doc:
        check(g, "Tradeoffs: Stakeholder figures and units", figures, g.root, doc, stage, lock)


def governing(root):
    for stage in ("2", "1"):
        doc = PP.document(root, SH.SUBJECT[stage])
        if "tradeoff_figures" in doc:
            return stage, doc


def locked(g, p):
    source = governing(g.root)
    require(source, "Obtain Stakeholder figures before the Stage 1 or 2 lock")
    stage, doc = source
    _, lock = E.locked_conversation(g, stage)
    return F.identical(p["figures"], doc["tradeoff_figures"]) and figures(g.root, doc, stage, lock)


def accepted(review, mode=None):
    r = review["tradeoff_review"]
    return r["verdict"] == "accepted" and text(r["reason"]) and (mode is None or r["mode"] == mode)


def declaration(r, branches):
    return dict(schema_version=1, status="declared", rule_id="tradeoffs", combination_policy="one_at_a_time",
                rule=dict(inputs={r["id"]: dict(pointer="/"+r["id"], unit="number")}, branches=branches, otherwise="fallback"),
                ranges=[dict(r, unit="number", kind="assumption", constraints=[dict(operator=">=", value=0)])])


def complete(g, p, lex=None):
    f, bar = p["figures"], p["bar"]
    rows = f["figures"]
    expected = f["benefit_unit"]+" per "+(f["reach_unit"] if any(r["role"] == "reach" for r in rows) else f["horizon"])
    require(norm(p["effect_unit"]) == norm(expected), "Expected "+expected)
    require(p["formula"] == FORMULA and text(p["horizon_basis"]) and p["direction"] in ("increase", "decrease")
            and isinstance(p["options"], list) and p["options"] and bar["use"] in ("estimate", "lower"), "Check formula, horizon and bar")
    bounds = "lower" in p["options"][0]["effect"]
    require(bounds or (bar["use"] == "estimate" and text(p["no_interval_reason"])), "Carry both bounds or explain absence")
    if lex is None:
        lex = PP.document(g.root, ML.LOCKED_REL)["methodology"]["operational"].get("action_lexicon", [])
    for o in p["options"]:
        e = o["effect"]
        require(text(o["label"]) and len(o["label"].splitlines()) == 1 and not methodology.m_words(o["label"], lex),
                "Use a label without action words")
        require(all((k in e) == bounds for k in ("lower", "upper")) and text(e["estimate"])
                and (not bounds or len({e[k] for k in E.FIELDS if text(e[k])}) == 3), "Check interval columns")
    ids = {r["id"] for r in p["ranges"]}
    require(isinstance(p["ranges"], list) and len(ids) == len(p["ranges"]) and {r["id"] for r in rows if r["amount"]} <= ids
            <= {r["id"] for r in rows if r["amount"] is not None}, "Give ranges for all nonzero figures")
    for r in p["ranges"]:
        F.validate(declaration(r, [dict(action="test", when=[dict(input=r["id"], operator=">", threshold=0)])]))
    return True


def mapping(d, p):
    rule, bar = d["decision_rule"], p["bar"]
    options = {o["option"] for o in p["options"]}
    threshold, = [x.get("value", x.get("number")) for x in d["decision_thresholds"] if x["id"] == bar["threshold"]]
    return (len(options) == len({norm(o["label"]) for o in p["options"]}) == len(p["options"])
            and p["reference"] not in options and rule["fallback"] not in options
            and rule["branches"]["fallback"] == rule["fallback"]
            and all(rule["branches"][o["branch"]] == o["option"] for o in p["options"])
            and options | {p["reference"]} == {r["option"] for r in p["figures"]["figures"] if r["role"] == "cost"}
            and number(threshold) and number(bar["value"]) and threshold == bar["value"] >= 0)


def combination(g, d, p, mode, exp=None):
    require(not RC.active(d), "Use a standalone decomposition or value an option separately")
    outputs = {x["name"]: x for x in d["reconciliation"]["outputs"]}
    model = (d.get("ml_design") or {}).get("model_only") or {}
    if E.active(d):
        if exp is None:
            exp = PP.document(g.root, d["experiment"]["design"]["path"])
        m = exp["primary_metric"]
        o = p["options"][0]
        require(mode == "None" and not d.get("ml_design") and len(p["options"]) == 1 and o["branch"] == "win"
                and exp["actions"]["loss"] != exp["actions"]["win"]
                and o["effect"] == dict(output=E.RESULT, row=dict(measure=m["id"], segment="all"),
                                        estimate="estimate", lower="lower", upper="upper")
                and (p["direction"] == "increase") == m["higher_is_better"]
                and exp.get("tradeoff_plan") == d["tradeoffs"]["design"],
                "Use one primary all-segment experiment contrast without a model and bind the tradeoff plan")
    for o in p["options"]:
        e = o["effect"]
        name = e["output"]
        require(name in outputs and name != RESULT and (mode == "A" or name not in model.get("outputs", [])),
                "Use a reconciled measured output or a Mode A forecast. Mode B forecasts are supplementary")
        require(isinstance(e["row"], dict) and set(e["row"]) == set(outputs[name]["keys"]), "Select by all source keys")
    return True


def project_design(g, d, mode):
    if "tradeoffs" not in d and not governing(g.root):
        return
    c = d.get("tradeoffs")
    declined = isinstance(c, dict) and c.get("mode") == "none" and set(c) == {"mode", "reason"} and text(c["reason"])
    if not g.add("Tradeoffs: choice recorded", active(d) or declined, "Choose net_benefit or explain none"):
        return
    check(g, "Second Designer compare tradeoff choice", accepted, PP.document(g.root, E.COMPARE), c["mode"])
    if declined:
        return
    ref = c.get("design")
    if not g.add("Tradeoffs: reviewed plan", ref_current(g.root, ref) and re.fullmatch(
            r"artifacts/stage3/tradeoff_plan(?:_v\d+)?\.json", ref["path"]) and isinstance(d.get("review_subjects"), list)
            and ref["path"] in d["review_subjects"] and g.use(ref["path"]) == ref, "Bind the current reviewed plan"):
        return
    g.extra["tradeoff_plan"] = ref
    p = PP.document(g.root, ref["path"])
    check(g, "Tradeoffs: figures match the Stakeholder lock", locked, g, p)
    check(g, "Tradeoffs: plan complete", complete, g, p)
    check(g, "Tradeoffs: supported combination", combination, g, d, p, mode)
    check(g, "Tradeoffs: options and bar map to the locked decision rule", mapping, d, p)
    check(g, "Tradeoffs: outputs and fixture bounded", contracts, g, d, p)


def amounts(p):
    return {r["id"]: exact(r["amount"]) if r["amount"] is not None else None for r in p["figures"]["figures"]}


def calculate(p, effects, values):
    f = p["figures"]
    rows = f["figures"]
    factors = {r["role"]: values[r["id"]] for r in rows if r["role"] != "cost"}
    reach, value = factors.get("reach", 1), factors["value"]
    costs = {}
    for r in rows:
        if r["role"] == "cost":
            unit = norm(r["unit"]) == norm(f["currency"]+" per "+f["horizon"])
            amount = values[r["id"]]
            prior = costs.get(r["option"], 0)
            costs[r["option"]] = None if None in (prior, amount, reach) else prior + amount * (1 if unit else reach)
    table = {}
    fields = E.FIELDS if "lower" in p["options"][0]["effect"] else ["estimate"]
    for name in [p["reference"], *(o["option"] for o in p["options"])]:
        base = name == p["reference"]
        if not base and (name not in effects or None in (value, reach, costs[name], costs[p["reference"]])):
            continue
        row = table[name] = dict(added_cost=0 if base else costs[name]-costs[p["reference"]])
        for field in fields:
            up = p["direction"] == "increase"
            key = field if up else {"lower": "upper", "upper": "lower", "estimate": "estimate"}[field]
            benefit = 0 if base else effects[name][key] * reach * (1 if up else -1)
            suffix = "" if field == "estimate" else "_"+field
            row["benefit"+suffix] = benefit
            row["net_benefit"+suffix] = value * benefit - row["added_cost"] if not base else 0
    return table


def verify(table, rows):
    require(len(rows) == len(table) == len({r["option"] for r in rows}), "Include exactly the computable rows and reference")
    for r in rows:
        expected = table[r["option"]]
        require(set(r) == set(expected) | {"option"}, "Check result columns")
        for key, x in expected.items():
            scale = max(1, abs(x))
            if key.startswith("net_benefit"):
                scale = max(1, abs(expected["added_cost"]), abs(x+expected["added_cost"]))
            require(abs(exact(r[key])-x)*10**9 <= scale, "Incorrect "+key+" for "+r["option"])
    return True


def effect(row, e):
    fields = E.FIELDS if "lower" in e else ["estimate"]
    require(not row or "lower" in e or not {"lower", "upper"} <= row.keys(), "Carry the available effect interval")
    if not row or any(row[e[k]] in ("", "NA") for k in fields):
        return None
    values = {k: round(exact(row[e[k]]), 12) for k in fields}
    if "lower" in values:
        require(values["lower"] <= values["estimate"] <= values["upper"], "Inconsistent effect bounds")
    return values


def contracts(g, d, p, fixture=None):
    outputs = d["reconciliation"]["outputs"]
    by_name = {x["name"]: x for x in outputs}
    sources = {o["effect"]["output"] for o in p["options"]}
    rule, = [r for r in d["judgment_rules"] if r["id"] == d["tradeoffs"]["rule"]]
    fx, = [x for x in d["fixtures"] if x["id"] == "F-TR-R"]
    require(len(by_name) == len(outputs) and sources | {RESULT} <= {a["output"] for a in rule["applies_when"]}
            and "causal" not in rule["claim_types"] and any(text(a["if_wrong"]) for a in rule["assumptions"])
            and "F-TR-R" in rule["fixtures"], "Use a noncausal rule with scoped assumptions and fixture")
    factors = {r["role"]: r["amount"] for r in p["figures"]["figures"]}
    cap = max(.01, (factors["value"] or 0)*(factors.get("reach", 1) or 0) *
              max(by_name[k].get("tolerance", {}).get("absolute_tolerance", 0) for k in sources))
    rows = fixture[0] if fixture else read_rows(g, fx["input"])
    fields = E.FIELDS if "lower" in p["options"][0]["effect"] else ["estimate"]
    effects = {r["option"]: effect(r, {k: k for k in fields}) for r in rows}
    require(len(rows) == len(effects) and set(effects) == {o["option"] for o in p["options"]} and all(effects.values()),
            "Exercise each option with a fixture effect")
    table = calculate(p, effects, amounts(p))
    verify(table, fixture[1] if fixture else read_rows(g, fx["worked_answer"]))
    for item in (by_name[RESULT], fx):
        tol = item.get("tolerance", {})
        require(item["keys"] == ["option"] and set(tol.get("fields", [])) <= set(table[p["reference"]])
                and 0 <= tol.get("absolute_tolerance", 0) <= cap and 0 <= tol.get("relative_tolerance", 0) <= 1e-9,
                "Bound result and fixture tolerances")
    return None in amounts(p).values() or any(r["net_benefit"] < 0 for r in table.values())


def scores(p, table):
    key = "net_benefit_lower" if p["bar"]["use"] == "lower" else "net_benefit"
    return {o["branch"]: table[o["option"]][key] for o in p["options"] if o["option"] in table}


def winner(p, table):
    values = scores(p, table)
    return max((k for k, v in values.items() if v > 0 and v >= exact(p["bar"]["value"])),
               key=values.get, default="fallback")


def sensitivity(p, effects, branch, blocked):
    rows = []
    for r in p["ranges"]:
        key = r["id"]
        if blocked:
            rows.append(dict(variable_id=key, result="not_assessable"))
            continue
        # Each comparison is affine in one figure. Preserve exact rational cutoffs as strings.
        values = amounts(p)
        a, b = [scores(p, calculate(p, effects, {**values, key: x})) for x in (0, 1)]
        branches = []
        for name in a:
            conditions = []
            for lo, hi, inclusive in [(0, 0, False), (exact(p["bar"]["value"]), exact(p["bar"]["value"]), True),
                                      *((a[k], b[k], True) for k in a if k != name)]:
                intercept, slope = a[name]-lo, (b[name]-hi)-(a[name]-lo)
                if slope:
                    op = (">" if slope > 0 else "<")+("=" if inclusive else "")
                    threshold = str(-intercept/slope)
                else:
                    op, threshold = (">=" if intercept > 0 or inclusive and not intercept else "<"), 0
                conditions.append(dict(input=key, operator=op, threshold=threshold))
            branches.append(dict(action=name, when=conditions))
        report = F.calculate(declaration(r, branches), {x["id"]: x["amount"] for x in p["figures"]["figures"]})
        require(report["baseline_action"] == branch, "Fragility baseline differs")
        rows.extend(report["results"])
    outcomes = {r["result"] for r in rows}
    return rows, ("flip_found" if "flip_found" in outcomes else "no_flip_in_range"
                  if outcomes == {"no_flip_in_range"} else "not_assessable")


def evaluate(p, builds, late=False, model=False, experiment=None):
    tables = [calculate(p, effects, amounts(p)) for effects in builds]
    branch, other = [winner(p, t) for t in tables]
    reasons = [reason for reason, flag in (
        ("plan_locked_late", late), ("model_fallback", model), ("figure_missing", None in amounts(p).values()),
        ("effect_missing", any(len(e) != len(p["options"]) for e in builds)),
        ("builds_straddle_bar", branch != other)) if flag]
    if reasons:
        branch = "fallback"
    if experiment and experiment != "win":
        branch = experiment
        reasons.append("experiment_not_won")
    rows, overall = sensitivity(p, builds[0], branch, bool(reasons))
    if not reasons and branch == "fallback":
        reasons.append("below_bar")
    options = {k: {field: float(v) for field, v in row.items()} for k, row in tables[0].items()}
    benefit = "benefit_lower" if p["bar"]["use"] == "lower" else "benefit"
    for row in options.values():
        x, y = row["added_cost"] + p["bar"]["value"], row[benefit]
        row["break_even"] = x/y if min(x, y) > 0 else None
    return dict(state=branch, reasons=reasons, options=options, sensitivity=rows, overall=overall)


def recompute(g, p, refs, impl):
    return recompute_rows(p, lambda name: read_rows(g, refs[impl][name]))


def recompute_rows(p, load):
    effects = {}
    for o in p["options"]:
        e = o["effect"]
        rows = load(e["output"])
        hits = [r for r in rows if all(r[k] == str(v) for k, v in e["row"].items())]
        require(len(hits) <= 1, "Ambiguous source row")
        values = effect(hits[0], e) if hits else None
        if values:
            effects[o["option"]] = values
    verify(calculate(p, effects, amounts(p)), load(RESULT))
    return effects


def compute(g, d, outputs, experiment):
    ref = d["tradeoffs"]["design"]
    require(ref_current(g.root, ref) and g.use(ref["path"]) == ref, "Stale plan")
    p = PP.document(g.root, ref["path"])
    require(locked(g, p), "Stakeholder figures changed")
    lock = check(g, RUN+"plan lock history found", RC.timing, g, ref, "tradeoff_plan")
    refs = outputs["outputs"]
    paths = [Path(safe_rel(g.root, refs[i][RESULT]["path"])) for i in ML.BUILDERS]
    require(not paths[0].samefile(paths[1]), "Use independent result files")
    builds = [recompute(g, p, refs, i) for i in ML.BUILDERS]
    model = False
    if PP.document(g.root, ML.LOCKED_REL).get("ml_mode") == "A":
        for i in ML.BUILDERS:
            path = f"{ML.ML_DIR}/{i}/{ML.RECEIPT_NAME}"
            g.use(path)
            model |= PP.document(g.root, path)["fallback_applied"]
    return p, evaluate(p, builds, lock["late"], model, experiment["state"] if E.active(d) else None)


def project_execution(g, d, outputs, review):
    if not active(d):
        return
    check(g, RUN+"execution provenance verified", E.verified_builds, g, outputs)
    check(g, RUN+"reviewer verdict", accepted, review)
    result = check(g, RUN+"net benefit recomputed", compute, g, d, outputs, g.extra.get("experiment"))
    if result:
        g.extra["tradeoffs"] = result[1]


def verified(g, d, outputs):
    ok, _, ref, record = gate_record_read(g.root, "G4c")
    require(ok and g.use(PP.OUTPUTS) in record["inputs"] and g.use(ML.REVIEW_REL) in record["inputs"]
            and record.get("provenance_verdict") == "PASS", "Refresh G4c")
    g.use(ref["path"])
    p, state = compute(g, d, outputs, record.get("experiment"))
    require(state == record["tradeoffs"], "G4c state changed")
    return p, state


def findings(claims, rule, refs):
    ids = set()
    for c in claims:
        if c["type"] == "recommendation":
            continue
        cites = any(ref in c.get("evidence", []) for ref in refs)
        if (cites or c.get("rule") == rule or c.get("ground", {}).get("ref") == rule
                or re.search(r"\bnet benefit\b", c.get("quote", ""), re.I)):
            require(cites and c["rule"] == rule and c["type"] != "causal", "Cite the noncausal net benefit rule and result")
            ids.add(c["id"])
    return ids


def recommendations(d, claims, branch, ids):
    for c in claims:
        if c["type"] == "recommendation":
            t = c["trace"]
            selected = "fallback" if not E.active(d) and t["condition"]["status"] == "uncertain" else branch
            require(t["applied_branch"] == selected and t["action"] == d["decision_rule"]["branches"][selected]
                    and ids.intersection(t["findings"]), "Trace the verified net benefit decision")
    return any(c["type"] == "recommendation" for c in claims)


def disclosure(body, p, state):
    lines = [line.strip() for line in body.splitlines()]
    require(SOURCE in lines and all(re.search(r"\b"+re.escape(r)+r"\b", body) for r in state["reasons"]), "Disclose source and reasons")
    F.check_claims(body, state["overall"])

    def line(prefix, expected, flip=False):
        value, = [s[len(prefix):].strip() for s in lines if s.startswith(prefix)]
        if flip:
            require(value.startswith("flips at "), prefix+"report the nearest flip")
            value = value[len("flips at "):]
        if isinstance(expected, str):
            require(value == expected, prefix+expected)
            return
        parts = re.fullmatch(r"(\S+)(?: \((\S+) to (\S+)\))?", re.sub(r"[$£€,]", "", value))
        require(parts and len([v for v in parts.groups() if v]) == len(expected), prefix+"check interval")
        for raw, x in zip(parts.groups(), expected):
            y = float(raw)
            require((x*y > 0 or x == y == 0) and abs(y-x) <= max(.01, .005*abs(x)), prefix+"check amount")

    for o in p["options"]:
        row = state["options"].get(o["option"])
        line("Net benefit "+o["label"]+":", [row[k] for k in ("net_benefit", "net_benefit_lower", "net_benefit_upper")
                                               if k in row] if row else "not available")
        line("Break-even "+o["label"]+":", [row["break_even"]] if row and row["break_even"] else "none")
    for r in state["sensitivity"]:
        flip = r.get("nearest_flip")
        line("Sensitivity "+r["variable_id"]+":", [float(flip["value"])] if flip else r["result"].replace("_", " "),
             flip=bool(flip))
    return True


def finish_checks(g, d, claims, texts):
    if not active(d):
        return
    outputs = PP.document(g.root, PP.OUTPUTS)
    result = check(g, FINISH+"verified inputs", verified, g, d, outputs)
    if not result:
        return
    p, state = result
    refs = [outputs["outputs"][i][RESULT] for i in ML.BUILDERS]
    ids = check(g, FINISH+"findings cite the net benefit result", findings, claims, d["tradeoffs"]["rule"], refs) or set()
    check(g, FINISH+"recommendation follows the locked bar", recommendations, d, claims, state["state"], ids)
    for c in claims:
        if isinstance(c, dict) and (c.get("type") == "recommendation" or text(c.get("id")) and c["id"] in ids):
            path = c.get("deliverable")
            body = texts.get(path) if text(path) else None
            check(g, FINISH+"Stakeholder source and results disclosed", disclosure, body, p, state)
    return state["state"], ids
