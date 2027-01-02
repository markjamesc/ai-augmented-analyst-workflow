"""Translate reviewed slim-run artifacts into the optional project mode contracts."""
import json
import re
import sys
from contextlib import closing
from decimal import Decimal

from gates import fragility, lineage, root_cause as rc, tradeoffs as tr, experiment as exp, review_identity
from gates.common import sha256_file, text
from . import catalog, models, outcomes
from .files import base, ref, latest, read, require, version, versions, v31

DECLARATION = "modes.json"
PLAN = "root_cause_plan.json"
PLANS = (PLAN, "experiment_design.json", "tradeoff_plan.json")
FIXTURES = {"F-RC-D": rc.COVERAGE, "F-RC-R": rc.RESULT}
STRADDLE = "builds_straddle_bar"
# Both fallbacks record differences between independent builds at a decision boundary.
DISAGREEMENT_REASONS = (STRADDLE, "attribution_disagreement")


def disclosure(data, key=""):
    if isinstance(data, dict):
        for name, value in data.items():
            yield from disclosure(value, name)
    elif isinstance(data, list):
        for value in data:
            yield from disclosure(value, key)
    elif isinstance(data, str):
        # Only exempt machine tokens in their structured fields, never free-form prose.
        if key in {"id", "threshold", "lower_above", "upper_below"} and re.fullmatch(r"[A-Za-z_]\w*", data):
            return
        if key in {"start", "end", "dates", "train_end", "validation_end", "planned_start", "planned_end", "at"} and re.fullmatch(
                r"\d{4}-\d\d-\d\d(?:T[0-9:.+Z-]+)?", data):
            return
        if key == "path" and re.fullmatch(r"stage[34]/[\w./-]+", data):
            return
        yield "Design text " + " ".join(data.split())


def records(root, stage):
    family = root / f"stage{stage}/mode_records.json"
    if not versions(family):
        return {}
    doc = read(latest(family.parent, family.name))
    require(doc and set(doc) <= {"tradeoff_figures", "experiment_agreement", "model_decision"},
            "Unexpected mode record")
    log = latest(root / "logs/stakeholder", f"stage{stage}.md").read_text()
    from .checks import stage2_skip
    require(stage != 2 or not stage2_skip(log), "Mode records require a Stakeholder round")

    def lookup(line, message):
        require(line in log.splitlines() and re.match(r"^(?:\[STAKEHOLDER\]|Choice [A-Z]:) +\S", line), message)
        return line

    if "experiment_agreement" in doc:
        a = doc["experiment_agreement"]
        require(set(a) == {"agreed", "statement"} and type(a["agreed"]) is bool, "Check experiment agreement")
        lookup(a["statement"], "Cite the experiment agreement")
    if "tradeoff_figures" in doc:
        tr.validate_figures(doc["tradeoff_figures"], lookup)
        for row in doc["tradeoff_figures"]["figures"]:
            if row["amount"] is not None:
                threshold(root, dict(threshold=row["id"], value=row["amount"]))
    if "model_decision" in doc:
        validate_model(root, doc["model_decision"], log)
    return doc


def validate_model(root, m, log):
    require(isinstance(m, dict) and m.get("mode") in ("A", "B"), "Check model mode")
    statement = m.get("statement")
    require(text(statement) and statement in log.splitlines()
            and re.match(r"^(?:\[STAKEHOLDER\]|Choice [A-Z]:) +\S", statement), "Cite model decision")
    require(text(m.get("minimum_param")) and exp.number(m.get("minimum")) and m["minimum"] >= 0
            and m.get("minimum_kind", "absolute") in ("absolute", "relative"), "Check model minimum")
    models.agreed_conditions(m)
    threshold(root, dict(threshold=m["minimum_param"], value=m["minimum"]))
    if m["mode"] == "A":
        require(text(m.get("threshold")) and exp.number(m.get("value"))
                and m.get("score_comparison", "ge") in ("gt", "ge"), "Check score threshold and comparison")
        threshold(root, m)
        require(all(text(m.get(k)) and m[k] in statement for k in ("action", "above", "below", "fallback"))
                and m["above"] != m["below"], "Cite both actions and fallback")


def governing(root, d=None):
    doc = {**records(root, 1), **records(root, 2)}
    if d and "model_decision" in d:
        require(not any(versions(root / f"stage{n}/mode_records.json") for n in (1, 2)),
                "Earlier mode records govern. Remove the duplicate model_decision")
        logs = [paths[-1].read_text() for n in (1, 2)
                if (paths := versions(root / f"logs/stakeholder/stage{n}.md"))]
        validate_model(root, d["model_decision"], "\n".join(logs))
        doc["model_decision"] = d["model_decision"]
    return doc


def draft_check(root, spec=None):
    from .checks import business_rule, side_metrics, stage1_content
    require(not versions(root / "stage1/lock.json"), "Stage 1 already locked")
    framing = stage1_content(root / "stage1")
    business_rule(framing)
    if v31(root):
        side_metrics(framing)
        if re.search(r"\b(?:root[- ]cause|decomposition)\b", framing, re.I):
            rc.chance_design(framing)
    doc = records(root, 1)
    if spec is None:
        return
    d = read(spec)
    require(isinstance(d, dict), "Expected a draft mode object")
    if "model_decision" in d:
        validate_model(root, d["model_decision"], latest(root / "logs/stakeholder", "stage1.md").read_text())
        require("model_decision" not in doc or d["model_decision"] == doc["model_decision"],
                "Draft conflicts with Stage 1 model record")
        doc["model_decision"] = d["model_decision"]
    record = doc.get("model_decision", {})
    mode = record.get("mode", "None")
    require(("model_decision" in d or "ml_mode" in d) and d.get("ml_mode", mode) == mode
            and ("model" in d.get("active_modes", ["model"] if record else [])) == bool(record),
            "Draft needs a matching model_decision and mode")
    if "ml_design" in d:
        metrics = d["ml_design"]["metrics"]
        require(record and metrics["min_improvement_over_baseline"] == record["minimum"]
                and metrics.get("minimum_kind", "absolute") == record.get("minimum_kind", "absolute"),
                "Draft minimum differs from the agreed rule")
        models.agreed_conditions(record, d["ml_design"])
    draft_branches(d, latest(root / "stage1", "stage1_decision.md", "stage1_framing.md").read_text())


def draft_branches(d, framing):
    """Refuse a draft whose branch actions the Stage 1 decision does not state. The lock would make that permanent."""
    active = {name for name, module in (("root_cause", rc), ("experiment", exp), ("tradeoffs", tr))
              if module.active(d) or name in d.get("active_modes", [])}
    if not active:
        return
    # A valuation names its own options, so only its fallback has a fixed name.
    fixed = ({"unexplained"} if "root_cause" in active else {"win", "loss", "fallback"} if "experiment" in active
             else {"fallback"})
    branches = (d.get("decision_rule") or {}).get("branches")
    require(isinstance(branches, dict) and fixed <= branches.keys() and len(branches) > 1,
            "Draft needs every action in decision_rule.branches, including " + ", ".join(sorted(fixed)))
    if "root_cause" in active:
        root_cause_lines(framing, branches)
    else:
        distinct_win(branches)
        branch_lines(framing, branches)


def distinct_win(actions):
    safe = {fragility.normalized(actions[k]) for k in ("loss", "fallback") if k in actions}
    require(not safe & {fragility.normalized(v) for k, v in actions.items() if k not in ("loss", "fallback")},
            "A loss cannot authorize the win action or share it with fallback")


def branch_lines(framing, branches):
    for branch, action in branches.items():
        prefixes = (f"{branch.capitalize()}: ", f"Mode {branch}: ")
        matches = [x[len(prefix):] for x in framing.splitlines() for prefix in prefixes if x.startswith(prefix)]
        require(text(action) and matches == [action], "Lock action in Stage 1 for " + branch)


def root_cause_lines(framing, branches):
    for branch, action in branches.items():
        prefix = f"Root cause {branch}: "
        require(fragility.normalized(action) and [line for line in framing.splitlines() if line.startswith(prefix)]
                == [prefix + action], "Lock branch in Stage 1: " + branch)


def declaration(root):
    directory = root / "stage3"
    plans = {name for name in PLANS if versions(directory / name)}
    if not versions(directory / DECLARATION):
        require(not plans and not governing(root), "mode plan requires stage3/modes.json")
        return
    # A failed design may already have recorded a draft. Preserve it and require
    # the withdrawal itself to be reviewed and bound by the first design lock.
    for name in list(plans):
        paths = versions(directory / name)
        current = read(paths[-1])
        if not isinstance(current, dict) or "retracted" not in current:
            continue
        require(len(paths) > 1 and set(current) == {"retracted", "reason"}
                and current["retracted"] is True and text(current["reason"]), "Explain plan retraction in a successor")
        locks = versions(directory / "lock.json")
        if locks:
            withdrawal = ref(root, paths[-1])
            require(any(all(item[k] == v for k, v in withdrawal.items()) for item in read(locks[0])["artifacts"]),
                    "Retract draft plans before the first Stage 3 lock")
        else:
            from .tracks import live_paths
            require(not any(live_paths(root / "stage4", "track_" + t) for t in "ab"),
                    "Cannot retract a plan after live results")
        plans.remove(name)
    d = read(latest(directory, DECLARATION))
    active = d.get("active_modes")
    require(isinstance(active, list) and active, "list active_modes in stage3/modes.json")
    selected = set(active)
    if "root_cause" in selected:
        require("tradeoffs" not in selected, "A contribution to a past change is not incremental benefit. Value separately.")
        require(active == ["root_cause"] and d.get("ml_mode") == "None"
                and not set(d).intersection(("ml_design", "model"))
                and not plans.difference({PLAN}), "Decomposition runs alone")
    else:
        require(not {"model", "experiment"} <= selected, "The locked primary contrast decides. No model may accompany it.")
        require(len(active) == len(selected) and selected <= {"tradeoffs", "experiment", "model", "normal"}
                and ("normal" not in selected or active == ["normal"]) and "root_cause" not in d
                and d["ml_mode"] in ("None", "A", "B") and ("model" in selected) == (d["ml_mode"] != "None")
                and ("ml_design" in d) == ("model" in selected), "Unsupported harness modes or ml_mode")
    require(set(d) <= {"active_modes", "ml_mode", "status", "why", "rejected", "root_cause",
                       "decision_thresholds", "decision_rule", "allowed_claim_types", "judgment_rules",
                       "fixtures", "reconciliation", "ml_design", "model_decision", "experiment", "tradeoffs", "interval_methods"},
            "Unknown fields in modes.json")
    require(d["status"] == "ready" and text(d["why"]) and text(d["rejected"]), "Explain ready selection")
    if "root_cause" in selected:
        require(not exp.active(d) and not tr.active(d), "Decomposition runs alone")
        require(rc.active(d), "Choose decompose")
    if exp.active(d) and PLANS[1] in plans and outcomes.plan(root)["timing"] == "planned":
        start = read(root / "run_start.json")
        require("snapshots" not in start or all(
            s["path"] != "input/data.sqlite" for s in lineage.approved_snapshots(root, start).values()),
                "Multi-source planned experiments require --source only (without --db)")
    doc = governing(root, d)
    for name, enabled, record, path in (("tradeoffs", tr.active(d), "tradeoff_figures", PLANS[2]),
                                        ("experiment", exp.active(d), "experiment_agreement", PLANS[1])):
        require(enabled == (name in selected) == (path in plans), "Unsupported declaration or missing " + path)
        if enabled:
            require(record in doc and (name != "experiment" or doc[record]["agreed"]), "Obtain " + record)
        elif record in doc or name in d:
            require(d.get(name, {}).get("mode") == "none" and text(d[name].get("reason")), "Explain unused " + record)
    require((PLAN in plans) == ("root_cause" in selected), "Check root cause plan")
    require(doc.get("model_decision", {}).get("mode", "None") == d["ml_mode"], "Lock a matching model_decision")
    return d


def review(body, mode=None, execution=False):
    lines = [line.removeprefix("MODE_REVIEW ") for line in body.splitlines() if line.startswith("MODE_REVIEW ")]
    require(len(lines) == 1, "include exactly one MODE_REVIEW line")

    def unique(pairs):
        require(len(dict(pairs)) == len(pairs), "Duplicate MODE_REVIEW key")
        return dict(pairs)

    record = json.loads(lines[0], object_pairs_hook=unique)
    if execution:
        return record
    if isinstance(mode, dict):
        for key, fn in (("experiment", exp.accepted), ("tradeoffs", tr.accepted)):
            if key in mode:
                require(fn(record, mode[key]["mode"]), "Accept " + key)
        if "model" in mode["active_modes"]:
            r = record["model_review"]
            require(r["mode"] == mode["ml_mode"] and r["verdict"] == "accepted" and text(r["reason"]),
                    "Accept model design")
        if not rc.active(mode):
            return record
        mode = "decompose"
    require(rc.accepted(record, mode), "root_cause_review must be accepted")
    return record["root_cause_review"]


def threshold(root, bar):
    from .checks import stage1_content
    decision = stage1_content(root / "stage1")
    log = latest(root / "logs/stakeholder", "stage1.md").read_text()
    values = {m[2] for line in (log + "\n" + decision).splitlines()
              if (m := catalog.PARAM.fullmatch(line.strip())) and m[1] == bar["threshold"]}
    require(len(values) <= 1, "Conflicting Stage 1 parameters")
    if not values:
        values = set(catalog.quantities((root / "input/brief.md").read_text()))
    numbers = {Decimal(x.replace(",", "").rstrip("%")) / (100 if x.endswith("%") else 1)
               for x in values if re.fullmatch(r"[+-]?(?:(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?|\.\d+)%?", x)}
    require(exp.number(bar["value"]) and Decimal(str(bar["value"])) in numbers, "Threshold or amount must match Stage 1 PARAM or brief")


def rows(name, data):
    keys, fields = (("period", "bucket"), rc.COUNTS) if name == rc.COVERAGE else (
        ("dimension", "value"), rc.BASES + rc.EFFECTS)
    require(isinstance(data, list) and data, "Expected rows for " + name)
    previous = None
    for row in data:
        key = tuple(row[k] for k in keys)
        require(all(map(text, key)) and (previous is None or previous < key), "Sort unique keys for " + name)
        previous = key
        require(all(rc.number(row[k]) for k in fields), "Expected finite numeric fields for " + name)
        if name == rc.COVERAGE:
            require(all(type(row[k]) is int for k in ("records", "unknown")), "Use integer record counts")
    return data


def design(root, truth):
    d = declaration(root)
    if not d:
        return
    if not rc.active(d):
        if d["active_modes"] != ["normal"]:
            optional_design(root, d, truth)
        return
    from gates.stage_gates import _valid_causal_design
    p = rc.validate_plan(d, read(latest(root / "stage3", PLAN)))
    require(not p["causal_claim"]["supported"], "Harness decomposition cannot verify causal premises")
    threshold(root, p["min_contribution"])
    require(len(d["decision_thresholds"]) == 1 and isinstance(d["allowed_claim_types"], list)
            and "recommendation" in d["allowed_claim_types"] and "finding" in d["allowed_claim_types"],
            "Declare the contribution threshold and allow findings and recommendations")
    require(rc.rules(d, p, _valid_causal_design), "Check judgment rules")
    decision = d["decision_rule"]
    require(text(decision["fallback"]) and rc.mapping(decision, p), "Map every explanation and fallback")
    framing = latest(root / "stage1", "stage1_decision.md", "stage1_framing.md").read_text()
    required = {"unexplained"} | {e["branch"] for e in p["explanations"] if "branch" in e}
    require(set(decision["branches"]) == required, "Map only planned branches")
    root_cause_lines(framing, decision["branches"])
    if v31(root):
        rc.chance_design(framing, p, decision)
        fragility.declaration(root)
    else:
        require(fragility.declaration(root)["status"] == "not_assessable", "Use not_assessable for decomposition")
    require({x["name"] for x in d["reconciliation"]["outputs"]} == set(FIXTURES.values())
            and {x["id"] for x in d["fixtures"]} == set(FIXTURES), "Declare both root cause tables and fixtures")
    for item in d["reconciliation"]["outputs"] + d["fixtures"]:
        tol = item.get("tolerance", {})
        require(rc.number(tol.get("absolute_tolerance", 0)) and tol.get("relative_tolerance", 0) == 0,
                "Use absolute mode tolerances only")
    rc.validate_contracts(d, p, lambda fx: rows(FIXTURES[fx["id"]], truth[fx["id"]]["rows"]))


def precheck(root):
    from gates.feasibility import quote
    from . import tracks
    from .checks import catalog_root

    def opened(table, path):
        if path != root / "input/data.sqlite":  # Several sources can hold tables of the same name.
            print("Checked", table, "in", path.relative_to(root))
        return closing(lineage.readonly(path))

    directory = root / "stage3"
    d = declaration(root)
    require(d, "Expected stage3/modes.json")
    design(root, tracks.expected(latest(directory, "fixtures.json", "stage3_fixtures_expected.json")))
    catalog.validate(catalog_root(root, 3), 3)
    if "model" in d["active_modes"]:
        split = d["ml_design"]["split"]
        table = split["source_table"]
        with opened(table, lineage.holder(root, table, [models.split_column(split)])) as db:
            models.check_shares(db, split)
    if exp.active(d) and outcomes.plan(root)["timing"] == "already_run":
        plan = outcomes.plan(root)
        with opened(plan["assignment"]["table"], outcomes.completed(root, plan)) as db:
            outcomes.check_schema(db, plan)
    if not rc.active(d):
        return
    p = read(latest(directory, PLAN))
    for item in p["dimensions"]:
        if "source" not in item:
            continue
        table, column = item["source"].split(".")
        with opened(table, lineage.holder(root, table, [column])) as db:
            require(column in {row[1] for row in db.execute(f"PRAGMA table_info({quote(table)})")},
                    "Unknown dimension source")
            for e in p["explanations"]:
                for cell in e.get("predicts", []):
                    if cell["dimension"] == item["id"]:
                        sql = f"SELECT 1 FROM {quote(table)} WHERE {quote(column)} = ? LIMIT 1"
                        if not db.execute(sql, (cell["value"],)).fetchone():
                            print("Predicted label absent:", item["id"], cell["value"])


def parity(d, left, right, tolerances, label, fixture, compare):
    if not d or d["active_modes"] == ["normal"]:
        return compare(left, right, tolerances, label)
    items = d["fixtures"] if fixture else d["reconciliation"]["outputs"]
    reserved = {i["id"] for i in items} if fixture else {"mode_outputs"}
    root_cause = rc.active(d)

    def split(value):
        require(isinstance(value, dict) and reserved <= value.keys(), label + ": missing mode outputs")
        skip = {"model_evidence"} if not fixture and "model" in d["active_modes"] else set()
        return {k: v for k, v in value.items() if k not in reserved | skip}

    compare(split(left), split(right), tolerances, label)

    def tables(value):
        if fixture:
            return {k: value[k] for k in reserved}
        require(set(value["mode_outputs"]) == {i["name"] for i in items}, "Expected declared mode outputs")
        return value["mode_outputs"]

    a, b = tables(left), tables(right)
    for item in items:
        key = item["id" if fixture else "name"]
        tol = item.get("tolerance", {})
        if not root_cause:
            if fixture:
                require(set(a[key]) == set(b[key]) == {"rows"}, "Mode fixtures contain only rows")
            for table in (a[key], b[key]):
                validate_rows(item, table["rows"] if fixture else table)
        if key == exp.RESULT and exp.active(d) and not fixture:
            # Each builder's categorical bar result is verified against its own recomputed interval.
            def strip(rows):
                require(all("bar_result" in r for r in rows), "Missing experimental bar result")
                return [{k: v for k, v in row.items() if k != "bar_result"} for row in rows]
            left_rows, right_rows = strip(a[key]), strip(b[key])
        else:
            left_rows, right_rows = a[key], b[key]
        compare(left_rows, right_rows, {k: (tol["absolute_tolerance"], tol.get("relative_tolerance", 0))
                                        for k in tol.get("fields", [])}, label + "." + key)


def late(root):
    from .tracks import live_paths
    lock = fragility.pre_execution_lock(root, [live_paths(root / "stage4", "track_" + t) for t in "ab"])
    # Lock artifacts are in path order, where v10 sorts before v2.
    ordered = sorted(lock.get("artifacts", []), key=lambda a: version(root / a["path"]))
    bound = {base(root / a["path"]): a["sha256"] for a in ordered}
    families = [root / "stage3" / name for name in (DECLARATION, *PLANS)]
    families += [root / stage / "mode_records.json" for stage in ("stage1", "stage2")]
    return any(bound.get(family) != sha256_file(latest(family.parent, family.name))
               for family in families if versions(family))


def builds(root, manifests):
    d = declaration(root)
    if d["active_modes"] == ["normal"]:
        return
    builds = [read(root / item["path"]) for item in manifests]
    require(len({m["entry"]["sha256"] for m in builds}) == 2, "Use independent track entries")
    for m in builds:
        if "model" in d["active_modes"]:
            models.sources(root, d, m)
        if m["track"] == "track_b":
            if not rc.active(d):
                continue
            require(m["command"][0] == "Rscript", "Use an independent Rscript build for decomposition")
        else:
            for inv in m["invocations"].values():
                require(any(r["class"] == "source" and r["path"].lower().endswith(".sql") for r in inv["reads"]),
                        "Track A must read the reviewed SQL for live and fixture runs")


def prior_reviews(root, name):
    notices = []
    for meta in versions(root / "logs" / (name + ".json"))[:-1]:
        body = meta.with_suffix(".stdout").read_text(errors="replace")
        try:
            record = review(body, execution=True)
        except ValueError:
            record = {}
        if re.search(r'"definitions_stable"\s*:\s*false', body):
            notices.append(f"{meta.stem} reported unstable definitions.")
        if name == "track_b_mode_review" and (
                not body.startswith("VERDICT: PASS\n") or not record or
                re.search(r'"verdict"\s*:\s*"(?!accepted")', body)):
            notices.append(f"{meta.stem} did not give unqualified acceptance.")
    return notices


def execute(root, d, saved, fresh=None):
    if not rc.active(d):
        if d["active_modes"] != ["normal"]:
            state = optional_execution(root, d, saved, fresh)
            state["prior_reviews"] = prior_reviews(root, "track_b_mode_review")
            json.dumps(state, allow_nan=False)
            return state
        return
    p = read(latest(root / "stage3", PLAN))
    body = latest(root / "logs", "track_b_codex.json").with_suffix(".stdout").read_text()
    stable = review(body)["definitions_stable"]
    delayed = late(root)

    def verify(label, fn, *args):
        result = fn(*args)
        require(result, label)
        return result

    states = []
    for value in saved.values():
        tables = value["mode_outputs"]
        _, state = rc.compute_rows(p, lambda name: rows(name, tables[name]), stable, delayed, verify)
        states.append(state)
    a, b = states
    if rc.decision(a) != rc.decision(b):
        a = dict(a, state="unexplained", leading=None, contributors=[],
                 explanations=dict.fromkeys(a["explanations"], "undetermined"),
                 reasons=sorted(set(a["reasons"] + b["reasons"] + ["attribution_disagreement"])),
                 flags=sorted(set(a["flags"] + b["flags"])))
    return dict(a, mode="root_cause", prior_reviews=prior_reviews(root, "track_b_codex"),
                action=d["decision_rule"]["branches"][a["state"]])


def outcome(root):
    return read(latest(root / "gates", "stage4_gate.json"))["stage4"]["modes"]


def fallback(root):
    """Return the verified outcome when a controlling mode fell back, else None.

    The mode's own checks then set the action, so the measured rule may select another one.
    Mode B never controls the action. Its ordinary rule still decides."""
    if not v31(root):
        return None
    d = declaration(root)
    if not d or d["active_modes"] == ["normal"]:
        return None
    state = outcome(root)
    control = next((state[k] for k in ("tradeoffs", "experiment", "model") if k in state), state)
    unresolved = "unexplained" if rc.active(d) else "fallback"
    # A lost trial also overrides a valuation, whatever the valuation measured.
    if control["state"] == unresolved or "experiment_not_won" in control["reasons"]:
        reasons = list(control["reasons"])
        # A valuation says only that its model or trial failed. Name a straddle underneath.
        if STRADDLE not in reasons and any(STRADDLE in state[k]["reasons"] for k in ("model", "experiment") if k in state):
            reasons.append(STRADDLE)
        return dict(state=state["state"], reasons=reasons, decision_action=state["action"])
    return None


def finish(root, body, data):
    try:
        check_submission(root, body, data)
    except KeyError as exc:
        raise ValueError(f"stage5_submission.json: missing field {exc} in mode_claims") from exc


def wording(body, claims, state, root_cause):
    unlisted = body
    locked = [*state.get("model", {}).get("disclosures", []), *state.get("prior_reviews", [])]
    for c in claims:
        quote = c["quote"]
        unlisted = unlisted.replace(quote, " ")
        if c["type"] == "causal" or quote in locked or quote == "Operational Action: " + state["action"]:
            continue
        for line in quote.splitlines():
            match = next(rc.assertions(rc.CAUSE, line), None)
            if match:
                raise ValueError(f"{c['id']}: use descriptive wording (matched {match.group()!r})")
    for line in locked:
        unlisted = unlisted.replace(line, " ")
    for line in unlisted.splitlines():
        for pattern in (rc.CAUSE, rc.CONTRIBUTOR) if root_cause else (rc.CAUSE,):
            match = next(rc.assertions(pattern, line), None)
            if match:
                message = f"Unlisted attribution or causal language (matched {match.group()!r}). Check mode_claims"
                if root_cause:
                    raise ValueError(message)
                print("WARNING", message, file=sys.stderr)


def check_submission(root, body, data):
    d = declaration(root)
    if not d or d["active_modes"] == ["normal"]:
        return
    from .tracks import live
    state = outcome(root)
    action = fragility.normalized(state["action"])
    actions = re.findall(r"^[# *+-]*Operational[ ]+Action[ ]*:[ ]*(.*)$", body, re.I | re.M)
    require(action and fragility.normalized(data.get("decision_action")) == action
            and [fragility.normalized(a) for a in actions] == [action], "Use verified decision_action and Operational Action")
    require(all(x in body for x in state.get("prior_reviews", [])), "Disclose earlier review verdicts")
    claims = data["mode_claims"]
    require(isinstance(claims, list) and all(isinstance(c, dict) for c in claims),
            "List mode_claims in stage5_submission.json")
    rc.identifiers(claims)
    require(all(isinstance(c.get("evidence", []), list) for c in claims),
            "List claim evidence by output name")
    require(all(text(c["quote"]) and c["quote"] in body and c["type"] in d["allowed_claim_types"] for c in claims),
            "Quote each allowed mode claim in the conclusion")
    wording(body, claims, state, rc.active(d))
    if not rc.active(d):
        return optional_finish(root, d, state, body, data, claims)
    p = read(latest(root / "stage3", PLAN))
    table = {(r["dimension"], r["value"]): r["status"] for r in live(root / "stage4", "track_a")["mode_outputs"][rc.RESULT]}
    contributors = {(x["dimension"], x["value"]) for x in state["contributors"]}
    rules = {d["root_cause"]["rule"], p["causal_claim"].get("rule", "")}
    require(rc.recommendations(claims, state["state"], d["decision_rule"], [rc.RESULT]), "Wrong recommendation branch")
    require(rc.findings(claims, rules, table, contributors, list(FIXTURES.values())), "Report all likely contributors")
    # The plan forbids causal support. Retain the project checks on trace conditions.
    require(not any(c["type"] == "causal" for c in claims), "No causal support for decomposition")
    rc.causal([dict(c, quote="") if c["quote"] == "Operational Action: " + state["action"] else c
               for c in claims], p, d, contributors)
    require(rc.disclosures(state, {"conclusion": body}, claims), "Disclose all reasons and flags")


def reason_sentence(code):
    explanations = {
        "plan_locked_late": "The plan changed after results were available.",
        "no_lift": "The forecast did not establish the required improvement over baseline.",
        "assumption_unresolved": "A modeling assumption failed or remains uncertain.",
        "review_uncertain": "The reviewer could not confirm the model or its assumptions.",
        "builds_straddle_bar": "The independent calculations disagreed at the decision boundary.",
        "model_fallback": "The model did not qualify for use.",
        "experiment_not_won": "The trial did not establish a win.",
        "condition_uncertain": "The reviewer could not confirm the operating condition.",
        "below_bar": "No option cleared the required net benefit.",
        "figure_missing": "A cost or value was unavailable.",
        "effect_missing": "An option lacked a verified effect.",
        "design_locked_late": "The current design was not locked before the experiment.",
        "assignment_outside_window": "Assignments fell outside the planned window.",
        "underpowered": "The sample was too small.",
        "peeked": "The timing or number of looks broke the stopping rule.",
        "srm": "The allocation counts differed materially from the planned shares.",
        "balance": "Baseline balance could not be established.",
        "inconclusive": "The interval did not resolve the decision.",
        "outcomes_incomplete": "Some outcomes were unavailable.",
    }
    if code.startswith("guardrail:"):
        return "Harm exceeded the agreed limit for " + code.split(":", 1)[1] + "."
    return explanations.get(code, code.replace("_", " ") + ".")


def brief(root):
    d = declaration(root)
    if not d or d["active_modes"] == ["normal"]:
        return
    state = outcome(root)
    if not rc.active(d):
        parts = list(state.get("prior_reviews", []))
        for name in d["active_modes"]:
            item = state[name]
            label = {"model": "Model verification", "tradeoffs": "Net benefit", "experiment": "Experiment"}[name]
            parts.append(label + " returned " + item["state"].replace("_", " ") + ".")
            parts.extend(reason_sentence(x) for x in item["reasons"])
            parts.extend("Guardrail breach for " + x + "." for x in item.get("breaches", []))
            if name == "tradeoffs":
                parts.append("Changing one figure at a time gave " + item["overall"].replace("_", " ") + ".")
            if name == "model":
                parts.append("Prediction alone cannot establish cause.")
                parts.extend(item["disclosures"])
                if d["ml_mode"] == "B":
                    parts.append("The model did not determine the action.")
        return state["action"], " ".join(parts)
    p = read(latest(root / "stage3", PLAN))
    explanation = next((e["statement"] for e in p["explanations"] if e["id"] == state["leading"]), None)
    limit = "Decomposition alone cannot establish causation."
    messages = {
        "plan_locked_late": "The plan changed after results became available.",
        "missing_data": "Some periods lacked enough usable records.",
        "unknown_values": "Too many values were unknown.",
        "definition_changed": "Definitions changed between periods.",
        "volume_shift": "Record volume shifted beyond the agreed limit.",
        "change_not_confirmed": "The change did not meet the agreed threshold.",
        "within_chance": "The change was within ordinary variation, so chance could explain it.",
        "baseline_sensitive": "The alternate baseline did not confirm the change.",
        "one_period_values": "Some groups appeared in only one period.",
        "missing_labels": "Some group labels were missing.",
        "predicted_value_absent": "A predicted group was absent.",
        "no_candidate_supported": "The evidence supported none of the proposed explanations.",
        "no_contributor": "No contribution met the threshold.",
        "attribution_disagreement": "The builds disagreed about the explanation within rounding tolerance.",
    }
    reasons = " ".join(messages[code] for code in state["reasons"] + state["flags"])
    return state["action"], " ".join(filter(None, [
        ("Leading explanation is " + explanation + "." if explanation else "The change remains unexplained."),
        reasons, limit, *state.get('prior_reviews', [])]))


def validate_rows(item, rows):
    require(isinstance(rows, list) and rows, "Supply nonempty mode tables")
    keys = [tuple(r[k] for k in item["keys"]) for r in rows]
    require(keys == sorted(keys) and len(set(keys)) == len(keys), "Sort unique mode keys")
    require(all(set(r) == set(rows[0]) and all(type(x) in (str, int, float, bool) for x in r.values())
                for r in rows), "Use flat rows with consistent columns")


def optional_design(root, d, truth):
    from gates.stage_gates import _valid_causal_design
    from .tracks import fixture_inputs
    doc = governing(root, d)
    outputs, fixtures = d["reconciliation"]["outputs"], d["fixtures"]
    require(all("id" not in x for x in outputs) and all("name" not in x for x in fixtures),
            "Use name for outputs and id for fixtures")
    require(all(isinstance(x.get("keys"), list) and x["keys"] and all(map(text, x["keys"]))
                for x in outputs + fixtures), "Declare mode keys")
    require(rc.identifiers(fixtures) <= truth.keys() and outputs and len({x["name"] for x in outputs}) == len(outputs),
            "Resolve mode fixtures and outputs")
    require({"finding", "recommendation"} <= set(d["allowed_claim_types"]), "Allow findings and recommendations")
    if v31(root):
        fragility.declaration(root)
    elif d["ml_mode"] != "B" or tr.active(d):
        require(fragility.declaration(root)["status"] == "not_assessable", "Use not_assessable for controlling modes")
    for item in outputs + fixtures:
        tol = item.get("tolerance", {})
        require(item["keys"] and not set(item["keys"]).intersection(tol.get("fields", []))
                and (tol.get("relative_tolerance", 0) == 0 or
                     (exp.active(d) and item.get("name", item.get("id")) in (exp.SUMMARY, "F-EXP-S")
                      and exp.number(tol["relative_tolerance"])))
                and exp.number(tol.get("absolute_tolerance", 0))
                and tol.get("absolute_tolerance", 0) >= 0, "Use absolute tolerances on nonkeys except continuous experiment sums")
        exempt = set()
        if tr.active(d):
            exempt.add(tr.RESULT if "name" in item else "F-TR-R")
        if exp.active(d):
            exempt.update((exp.SUMMARY, exp.RESULT) if "name" in item else ("F-EXP-S", "F-EXP-R"))
        if item.get("name", item.get("id")) not in exempt:
            model = d.get("ml_design", {}).get("model_only", {})
            require(not tol or item.get("name", item.get("id")) in model.get("outputs", [])+model.get("fixtures", []),
                    "Measured outputs require exact parity")
    for fx in fixtures:
        require(set(truth[fx["id"]]) == {"rows"}, "Mode fixtures contain only rows")
        validate_rows(fx, truth[fx["id"]]["rows"])
    for x in d["decision_thresholds"]:
        threshold(root, dict(threshold=x["id"], value=x["value"]))
    if "model" in d["active_modes"]:
        models.design(root, d, doc["model_decision"])
    protocol = None
    if exp.active(d):
        e = d["experiment"]
        protocol = outcomes.plan(root)
        require(not e.get("design") or e["design"] == ref(root, latest(root / "stage3", PLANS[1])),
                "Use the current experiment design")
        distinct_win(protocol["actions"])
        require(exp.complete(protocol, d["ml_mode"]) and exp.power(protocol) and exp.stopping(protocol)
                and exp.causal(d, e, _valid_causal_design) and exp.mapping(None, d, protocol)
                and exp.contracts(d, e, protocol), "Check randomized design, stopping, actions and fixtures")
        for g in exp.guards(protocol):
            threshold(root, dict(threshold=g["id"], value=g["max_harm"]))
        if protocol["timing"] == "already_run":
            exp.looks(dict(experiment_looks=e["looks"]))
        else:
            require("looks" not in e, "Record planned looks at outcomes intake")
    if tr.active(d):
        path = latest(root / "stage3", PLANS[2])
        p = read(path)
        require(all(x["branch"] != "fallback" for x in p["options"]), "Reserve fallback for the safe action")
        require(not d["tradeoffs"].get("design") or d["tradeoffs"]["design"] == ref(root, path),
                "Use the current tradeoff plan")
        require(fragility.identical(p["figures"], doc["tradeoff_figures"]), "Use locked figures")
        spec = dict(d, tradeoffs=dict(d["tradeoffs"], design=ref(root, path)))
        require(tr.complete(None, p, []) and tr.mapping(d, p) and tr.combination(None, spec, p, d["ml_mode"], protocol),
                "Check tradeoff options, bars and sources")
        packet = fixture_inputs(latest(root / "stage3", "fixtures.json", "stage3_fixtures_expected.json"), truth)
        fx, = [r for r in packet["fixtures"] if r["id"] == "F-TR-R"]
        require(tr.contracts(None, d, p, (fx["inputs"], truth["F-TR-R"]["rows"])), "Exercise a negative margin")
        if d["ml_mode"] == "B":
            require(all(o["effect"]["output"] == d["ml_design"]["decision_output"]["reconciliation_output"]
                        for o in p["options"]), "Mode B may value only the measured decision output")
        if d["ml_mode"] == "A":
            require(all(o["effect"]["output"] != "scores" or o["effect"]["estimate"] == ".pred"
                        for o in p["options"]), "Value verified scores only")
    if exp.active(d) or tr.active(d):
        require(len({x["id"] for x in d["decision_thresholds"]}) == len(d["decision_thresholds"]),
                "Use unique threshold names")
        branch_lines(latest(root / "stage1", "stage1_decision.md", "stage1_framing.md").read_text(),
                     d["decision_rule"]["branches"])


def optional_execution(root, d, saved, fresh):
    meta = latest(root / "logs", "track_b_mode_review.json")
    identity = read(latest(root / "gates/reviews", "stage4.json"))
    info, stdout, _ = review_identity.captured(meta, "claude", builder_model=identity["builder_model"])
    require(identity["builder_capture_ref"] != ref(root, meta), "Use an independent execution review")
    body = stdout.read_text()
    require(body.startswith("VERDICT: PASS\n") and all(p.stat().st_mtime_ns < info["start_epoch_ns"]
            and sha256_file(p) in body for p in review_identity.subjects(root, 4)), "Review current Stage 4 subjects")
    rv = review(body, None, execution=True)
    if "model" in d["active_modes"]:
        require(rv["model_review"]["reviewer"]["model"] == info["model"], "Name captured model reviewer")
    return decide(root, d, saved, fresh, rv, late(root))


def decide(root, d, saved, fresh, rv, delayed):
    tables = [saved[t]["mode_outputs"] for t in ("track_a", "track_b")]
    result = dict(mode="+".join(d["active_modes"]))
    model_failed = False
    experiment = None
    if "model" in d["active_modes"]:
        state = result["model"] = models.evaluate(root, d, saved, fresh, rv, governing(root, d)["model_decision"], delayed)
        model_failed = state["state"] == "fallback"
        action = state.get("action")
    if exp.active(d):
        require(exp.accepted(rv), "Accept experiment execution")
        state = result["experiment"] = outcomes.evaluate(root, d, tables, delayed)
        experiment = state["state"]
        action = d["decision_rule"]["branches"][experiment]
    if tr.active(d):
        require(tr.accepted(rv), "Accept tradeoff execution")
        p = read(latest(root / "stage3", PLANS[2]))
        builds = [tr.recompute_rows(p, lambda name: [{k: str(v) for k, v in row.items()}
                  for row in table[name]]) for table in tables]
        state = result["tradeoffs"] = tr.evaluate(p, builds, delayed, model_failed, experiment)
        if not exp.active(d) and rv["tradeoff_review"].get("condition") == "uncertain":
            state["state"] = "fallback"
            state["reasons"].append("condition_uncertain")
        action = d["decision_rule"]["branches"][state["state"]]
        if d["ml_mode"] == "A" and state["state"] == "fallback":
            units = result["model"]["unit_actions"]
            for unit in units:
                unit["action"] = action
    return dict(result, state=state["state"], action=action)


def optional_finish(root, d, state, body, data, claims):
    from .tracks import live
    recs = [c for c in claims if c["type"] == "recommendation"]
    require(all(c["type"] in ("finding", "recommendation", "causal") for c in claims),
            "Use findings for measured and predictive evidence")
    require(len(recs) == 1 and recs[0]["trace"]["action"] == state["action"]
            and recs[0]["trace"]["applied_branch"] == state["state"]
            and recs[0]["quote"] == "Operational Action: " + state["action"], "Trace verified recommendation")
    ids = set()
    if tr.active(d):
        if "condition_uncertain" in state["tradeoffs"]["reasons"]:
            require(recs[0]["trace"]["condition"]["status"] == "uncertain", "Trace the uncertain condition")
        ids = tr.findings(claims, d["tradeoffs"]["rule"], [tr.RESULT])
        require(tr.recommendations(d, claims, state["state"], ids), "Trace net benefit")
        tr.disclosure(body, read(latest(root / "stage3", PLANS[2])), state["tradeoffs"])
    if exp.active(d):
        p = outcomes.plan(root)
        tables = live(root / "stage4", "track_a")["mode_outputs"]
        _, rows = exp.layout(p, tables[exp.SUMMARY], tables[exp.RESULT])
        require(exp.findings(claims, d["experiment"]["effect_rule"], rows, p["primary_metric"]["id"],
                             state["experiment"], exp.RESULT, ids), "Trace primary result")
        require(exp.disclosures(p, state["experiment"], dict(conclusion=body)), "Disclose experiment limitations")
    else:
        require(not any(c["type"] == "causal" for c in claims), "No causal claim for a model or valuation")
    if "model" in state:
        model = state["model"]
        require(all(line in body for line in model["disclosures"]) and all(
                re.search(r"(?<!\w)"+re.escape(code)+r"(?!\w)", body) for code in model["reasons"]),
                "Disclose model limits")
        require([s for s in body.splitlines() if s.startswith("Model:")] == ["Model: "+model["state"]],
                "Disclose model status")
        if d["ml_mode"] == "A":
            require(data.get("unit_actions") == model["unit_actions"], "Use verified unit actions")
        else:
            require("unit_actions" not in data, "Supplementary scores cannot set actions")
        if not tr.active(d):
            evidence = "scores" if d["ml_mode"] == "A" else d["ml_design"]["decision_output"]["reconciliation_output"]
            require(set(recs[0]["trace"]["findings"]) <= {c["id"] for c in claims if c["type"] == "finding"
                    and evidence in c["evidence"]} and recs[0]["trace"]["findings"], "Trace decision evidence")
