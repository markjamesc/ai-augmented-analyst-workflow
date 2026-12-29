"""Start-of-run check for the combined workflow.

A: stages, rules and roles/parent say "slimmed workflow" or "slimmed profile".
Rules and parent include python3 -m gates.version_check. stages.md names Stakeholder locks
1/2/5 only, Parent locks 3/4, one Stakeholder confirm-or-correct before locks 1/2,
one independent review per stage 3/4/5 and grounding once at each stage end.
A dropped list names per-message hash/byte/ack, Coordinator sign-off and Gate
Runner, full check after every send, wording-only rounds, second Stage 1 reviewer
and stopping for tool bugs (fix, disclose, continue).
B: stages and rules have applies_when and causal_design. Stages and judgment_checks
have applies_when, term_checks, meaning_holds, decision-bearing, typed ground and
first-patch or decisive condition. Require design_inputs.stage4_checks and import.
C: live derivability probes, declared_forward / FORWARD, fallback_taken with
names_other_branch, and no conditional ban on "MISSING INPUT: none.".
V2: Stage 1 advisor checks in both layouts and a real-by-default run switch.
V3: runner identity, execution evidence, independent review, feasibility and commitment filtering.
"""
import argparse
import ast
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import time

from gates import derivability
from gates.common import sha256_file

ROOT = Path(__file__).resolve().parents[1]
PROFILE = r"\bslimmed[ -]+(?:workflow|profile)\b"
COMMAND = r"\bpython3 -m gates\.version_check\b"


def _stages(*numbers):
    return r"(?:[, /&+-]|and)+".join(r"\b(?:stages? ?|s)?" + str(n) + r"\b" for n in numbers)


ONE = r"\b(?:one|1|single)\b"
STAKEHOLDER = _stages(1, 2, 5)
PARENT = _stages(3, 4)
LOCKS = _stages(1, 2)
REVIEWS = rf"(?:{_stages(3, 4, 5)}|stages? 3 ?(?:-|to|through) ?5)"
SLIM = {
    "Stakeholder locks 1/2/5": [rf"stakeholder locks {STAKEHOLDER}"],
    "Parent locks 3/4 after checks": [rf"parent locks {PARENT} once their checks pass"],
    "Stakeholder round before locks 1/2": [
        rf"(?:{ONE} (?:stakeholder|confirm|round)|stakeholder.{{0,35}}{ONE} round)",
        r"stakeholder.{0,40}confirm|confirm.{0,40}stakeholder",
        r"confirm[ -]or[ -]correct.{0,65}before",
        rf"(?:before.{{0,25}}lock.{{0,25}}{LOCKS}|before.{{0,25}}{LOCKS}.{{0,20}}lock)"],
    "independent reviews 3/4/5": [
        rf"(?:{ONE} independent review(?:er)?.{{0,65}}{REVIEWS}|{REVIEWS}.{{0,45}}{ONE} independent review)"],
    "grounding once at each stage end": [
        r"(?:grounding.{0,45}once|once.{0,45}grounding)",
        r"(?:end.{0,20}(?:each|every) stage|(?:each|every|per) stage.{0,15}end)"],
}
DROPPED = {
    "per-message bookkeeping": [r"per[ -]message", "hash", "byte", r"\back"],
    "Coordinator sign-off": [r"coordinator.{0,20}sign[ -]?off"],
    "Gate Runner step": [r"gate[ -]runner"],
    "full check after every send": [r"full.{0,20}check.{0,35}(?:every|each|per)[ -]send"],
    "wording-only rounds": [r"(?:round.{0,35}wording[ -]only|wording[ -]only.{0,35}round)"],
    "second Stage 1 reviewer": [r"(?:second|2nd).{0,25}(?:stage 1.{0,20}review|review.{0,20}stage 1)"],
    "stopping for tool bugs": [r"stop.{0,60}tool[ -]bugs?", r"fix.{0,30}disclos.{0,30}continue"],
}
GROUNDS = ["term_checks", "meaning_holds", "decision[ -]bearing", "typed ground",
           "first[ -]patch|decisive condition"]


def _live_checks(root, failures):
    if derivability.missing_lines("MISSING INPUT: none needed for the verdict.") != []:
        failures.append("none needed treated as missing")
    if not derivability.missing_lines("MISSING INPUT: none of the public files define region_id"):
        failures.append("real missing input ignored")
    if not derivability.missing_lines("MISSING INPUT: nothing missing except the region_id code list"):
        failures.append("missing input after an exception ignored")
    with tempfile.TemporaryDirectory(dir=root) as folder:
        reply = Path(folder) / "reply.txt"
        reply.write_text("MISSING INPUT: region_id", encoding="utf-8")
        ref = {"path": reply.name, "sha256": sha256_file(reply)}
        active = {"id": "active", "status": "answered", "reply": ref}
        old = dict(active, id="old", superseded_by="active")
        if derivability.raised_in_replies(folder, [old, active]) != [("active", "region_id")]:
            failures.append("superseded/active reply selection")


V3_IDENTITY = {
    "WORKFLOW_VERSION": "v3.0.0-dev",
    "SCHEMA_VERSIONS": {"run_start": 3, "stage_gate": 3, "provenance": 1, "lock": 2, "ranges": 1, "fragility": 1, "holds": 1,
                       "adversarial": 1, "sensitivity": 1, "publication": 1, "commitments": 1, "monitor": 1},
    "CAPABILITIES": ("isolated_tracks", "execution_provenance", "independent_parity", "lock_replay", "fragility", "structured_holds",
                     "adversarial", "sensitivity", "fallback_trace", "publication", "commitment_ledger", "notification_monitor", "combined_fragility", "model_verification", "experiment_verification", "root_cause_analysis", "cost_benefit_tradeoffs"),
}
V3_MODULES = ("version.py", "provenance.py", "review_identity.py", "feasibility.py",
              "adversarial.py", "adversarial_oracle.py", "sensitivity.py",
              "fragility.py", "holds.py", "legacy_holds.py", "commitments.py", "project_provenance.py")
PROJECT_MODULES = ("tradeoffs.py", "root_cause.py", "experiment.py", "ml_branch.py", "r/ml_usage_log.R")


def _v3_static(root, failures):
    def source(path):
        return (root / "gates" / path).read_text(encoding="utf-8")

    for path in [*("gates/" + name for name in V3_MODULES + PROJECT_MODULES), "gates/harness/isolation.py",
                 "gates/harness/execution.py", "gates/published_output.py", "gates/monitor.py", "gates/monitor_watchdog.py", "docs/reentry.md", "requests/legacy_holds.json"]:
        if not (root / path).is_file():
            failures.append(f"missing {path}")

    # Inspect the supplied tree without executing its Python files.
    declarations = {}
    for node in ast.parse(source("version.py")).body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in V3_IDENTITY:
                    declarations[target.id] = ast.literal_eval(node.value)
    if declarations != V3_IDENTITY:
        failures.append("unexpected V3 version, schemas or capabilities")

    runner = next(node for node in ast.parse(source("harness/files.py")).body
                  if isinstance(node, ast.FunctionDef) and node.name == "runner_files")
    literals = {node.value for node in ast.walk(runner) if isinstance(node, ast.Constant)}
    for name in (*V3_MODULES, "*.py"):
        if name not in literals:
            failures.append(f"runner_files missing {name}")
    checks = source("harness/checks.py")
    for call in ("sensitivity.check_design(", "fragility.check_design(", "fragility.check_finish(", "holds.check_finish("):
        if call not in checks:
            failures.append(f"missing finish check {call}")
    if "_check_skip_data" in checks:
        failures.append("obsolete _check_skip_data")
    evidence = source("harness/evidence.py")
    for call in ("review_identity.validate(", "feasibility.validate("):
        if call not in evidence:
            failures.append(f"missing evidence check {call}")


def _probe_provenance(failures):
    from gates import provenance

    digest, changed = "a" * 64, "b" * 64
    lock = dict(path="stage3/lock.json", sha256=digest)
    identity = dict(execution_id="probe", mode="real", stage3_lock=lock,
                    workflow_version=V3_IDENTITY["WORKFLOW_VERSION"])
    expected = dict(identity, sources={"main.py": digest}, snapshot_sha256=digest,
                    outputs={"fixture": digest, "live": digest})
    source = dict(path="main.py", reviewed_sha256=digest, staged_sha256=digest, after_sha256=digest)
    snapshot = dict(path="input/data.sqlite", unchanged=True, expected_sha256=digest,
                    before_sha256=digest, after_sha256=digest, opened_sha256=digest)
    invocations = {
        mode: dict(timed_out=False, complete=True, written=True, matches=True, reads=[], blocked=[],
                   trace=dict(path=mode + ".trace"), output=dict(path=mode + ".json", sha256=digest))
        for mode in expected["outputs"]}
    live = invocations["live"]
    live["reads"] = [{"class": "snapshot", "path": snapshot["path"]}]
    manifest = dict(identity, track="track_a", end_lock=lock, sources=[source],
                    snapshot=snapshot, invocations=invocations)
    if provenance.evaluate(manifest, expected) != []:
        failures.append("clean provenance rejected")

    # Vary one observation at a time, keeping both answers identical.
    for code, target, key, value in (
        ("SNAPSHOT_MISMATCH", snapshot, "before_sha256", changed),
        ("SOURCE_MISMATCH", source, "staged_sha256", changed),
        ("LOCK_MISMATCH", manifest, "end_lock", dict(lock, sha256=changed)),
        ("TRACE_INCOMPLETE", live, "complete", False),
        ("NO_SNAPSHOT_OPEN", live, "reads", []),
        ("UNAUTHORIZED_READ", live, "blocked", [{"class": "unauthorized", "path": "other"}]),
        ("OUTPUT_MISMATCH", live["output"], "sha256", changed),
    ):
        original = target[key]
        target[key] = value
        signals = provenance.evaluate(manifest, expected)
        target[key] = original
        if [signal["code"] for signal in signals] != ["PROV_" + code]:
            failures.append(f"expected only PROV_{code}")

    trace = 'execve("/bin/probe", [], []) = 0\nopenat(AT_FDCWD, "/input", O_RDONLY) = 3\n'
    for parts, complete in (({}, False), ({"1": ""}, False), ({"1": trace}, False),
                            ({"1": trace + "+++ exited with 0 +++\n"}, True)):
        if provenance.parse_traces(parts, "/bin/probe")["complete"] is not complete:
            failures.append(f"expected trace complete={complete}")


def _probe_review(root, failures):
    from gates import review_identity
    from gates.harness.files import save

    save(root / "run_start.json", dict(case_id="probe"))
    meta = root / "logs/reviews/stage3_codex.json"
    prompt = save(meta.with_suffix(".prompt"), b"Review")
    output = save(meta.with_suffix(".stdout"), b"VERDICT: PASS")
    save(meta.with_suffix(".stderr"), b"")
    save(meta, dict(tool="codex", cmd=["codex"], model="reviewer", effort="high", exit_code=0,
                    stdout=output.name, stderr=meta.with_suffix(".stderr").name,
                    prompt_sha256=sha256_file(prompt), stdout_sha256=sha256_file(output)))
    save(root / "stage3/design.md", b"Design")
    record = review_identity.build(root, 3, "claude", "builder", "session", time.time_ns())
    path = root / "gates/reviews/stage3.json"
    save(path, record)
    review_identity.validate(root, 3, time.time_ns())
    for field, value in (("builder_model", "reviewer"), ("builder_model", ""),
                         ("builder_session", str(meta.relative_to(root)))):
        path.unlink()
        save(path, dict(record, **{field: value}))
        try:
            review_identity.validate(root, 3, time.time_ns())
        except ValueError:
            continue
        failures.append(f"accepted invalid review {field}={value!r}")


def _probe_reentry(root, failures):
    from gates import feasibility
    from gates.harness.files import save

    snapshot = root / "input/data.sqlite"
    snapshot.parent.mkdir()
    with closing(sqlite3.connect(snapshot)) as db:
        db.executescript("CREATE TABLE t (value TEXT); INSERT INTO t VALUES (NULL), ('ok');")
    save(root / "run_start.json", dict(case_id="probe", inputs={"data.sqlite": sha256_file(snapshot)}))
    save(root / "stage1/stage1_decision.md", b"Required fields: value")
    save(root / "stage2/stage2_question.md", b"Consider value?")
    save(root / "stage2/stage2_catalog.json", {"tables": {"t": ["value"]}})
    save(root / "stage2/lock.json", dict(locked_at_epoch_ns=1))
    _, reopen = feasibility.compute(root, 2)
    if reopen != [dict(term="value", failure_type="field_incomplete")]:
        failures.append("unexpected feasibility reopen payload")


def _probe_finish(failures):
    from gates import fragility, holds
    rule = dict(inputs={"rate": dict(unit="percent", pointer="/rate")},
                branches=[dict(action="expand", when=[dict(input="rate", operator=">=", threshold=80)])],
                otherwise="wait")
    grid = dict(id="rate", kind="input", unit="percentage_points", lower_change=-1,
                upper_change=1, step=0.1, constraints=[], basis="Correction", source_ref="Note")
    d = dict(schema_version=1, status="declared", rule_id="test", rule=rule, ranges=[grid],
             combination_policy="one_at_a_time")
    fragility.validate(d)
    from gates import adversarial, adversarial_oracle, sensitivity, published_output
    batch = adversarial.generate(7)
    sweep = sensitivity.sweep(d, {"edge": {"rate": 80.1}}, {})
    if (batch != adversarial.generate(7) or len(batch["cases"]) != 30
            or sweep["branch_transitions"][0]["at"] != "80"):
        failures.append("invalid synthetic replay")
    subjects = [c for c in batch["cases"] if batch["classes"][c["id"]] == "failed_applies_when"]
    if not any(adversarial_oracle.evaluate(c["inputs"])["branch"] == "condition_failed" for c in subjects):
        failures.append("missing condition fallback")
    if published_output.compare("Operational Action: Expand", {"mode": "REAL"},
                                {"decision_action": "hold"}, [], rule) != ["PUB_ACTION_MISMATCH"]:
        failures.append("publication action substitution accepted")
    flip = fragility.calculate(d, {"rate": 80.1})
    if (flip["results"][0]["nearest_flip"] != {"change": "-0.2", "value": "79.9"}
            or flip["overall"] != "flip_found"
            or fragility.calculate(d, {"rate": 85})["overall"] != "no_flip_in_range"):
        failures.append("invalid fragility boundary")
    try:
        holds.coverage(["retain floor"], [])
    except ValueError as exc:
        if "HOLD_OMITTED" in str(exc):
            return
    failures.append("omitted hold accepted")


def _v3_checks(root, failures):
    _v3_static(root, failures)
    from gates import commitments, legacy_holds
    from gates.common import ToolError
    from gates.harness import isolation

    row = dict(commitment_id="probe", kind="policy", domain="test", case_id="example",
               scope="floor", source_date="2026-01-01", expiry="2026-01-02", provenance_status="owner_statement",
               value="retain", unit=None, operator=None)
    hold = dict(row, kind="hold", source_ref={"path": "stage5/conclusion.md"}, scope="private")
    current = dict(row, commitment_id="current", expiry=None)
    view = commitments.project([row, current, dict(row, domain="other", expiry=None), hold], "test", "2026-01-03")
    if ([item["commitment_id"] for item in view["commitments"]] != ["current"]
            or len(view["holds"]) != 1 or "private" in str(view)):
        failures.append("invalid commitment projection")

    _probe_provenance(failures)
    _probe_finish(failures)
    with tempfile.TemporaryDirectory(dir=root) as folder:
        _probe_reentry(Path(folder), failures)
        _probe_review(Path(folder) / "review", failures)
        try:
            isolation.tool(str(Path(folder) / "missing-tool"))
        except ToolError:
            pass
        else:
            failures.append("unresolved tool accepted")
    if legacy_holds.validate(root / "requests") is not True:
        failures.append("invalid legacy holds")


def check_repo(root=ROOT):
    """Return a JSON-ready result with failures grouped by pillar."""
    root = Path(root)
    errors = {"A": [], "B": [], "C": [], "V2": [], "V3": []}

    def read(path, pillar):
        try:
            return (root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            errors[pillar].append(f"{path}: {exc}")
            return ""

    def require(pillar, path, body, patterns, label=None):
        missing = [p for p in patterns if not re.search(p, body, re.I | re.M)]
        if missing:
            errors[pillar].append(f"{path}: missing {label or ', '.join(missing)}")

    docs = {}
    for name in ("stages", "rules", "roles/parent", "judgment_checks"):
        path = f"docs/{name}.md"
        raw = read(path, "B" if name == "judgment_checks" else "A")
        body = re.sub(r"\s+", " ", re.sub(r"[‘’“”'\"*\x60]", "", raw).lower().replace("–", "-"))
        docs[name] = body
        if name != "judgment_checks":
            require("A", path, body, [PROFILE], "slimmed workflow")
            if name != "stages":
                require("A", path, body, [COMMAND], "python3 -m gates.version_check")
        if name != "roles/parent":
            markers = ["applies_when"]
            if name != "judgment_checks":
                markers.append("causal_design")
            if name != "rules":
                markers.extend(GROUNDS)
            require("B", path, body, markers)

    stages = docs["stages"]
    for label, patterns in SLIM.items():
        require("A", "docs/stages.md", stages, patterns, label)
    # Keep unrelated uses of "removed" elsewhere in the stage manual out of the list.
    dropped = [stages[m.end():m.end() + 1200] for m in
               re.finditer(r"\b(?:drop(?:ped|s)?|removed?|no longer)\b", stages)]
    if not dropped:
        errors["A"].append("docs/stages.md: missing dropped rules")
    else:
        for label, patterns in DROPPED.items():
            require("A", "docs/stages.md", " ".join(dropped), patterns, label)

    for path, patterns in {
        "docs/stage1_advisor.md": ["PROPOSED", "SIMULATED_STAKEHOLDER_LOCK"],
        "gates/stage1_advisor.py": [r"^def check\("],
        "gates/stage_gates.py": [r"stage1_advisor\.project_check\("],
        "gates/harness/checks.py": [r"stage1_advisor\.check\("],
        "gates/harness/__main__.py": ['"--simulation", action="store_true"', "simulation_mode=args.simulation"],
        "gates/lock_mode.py": [r'get\("simulation_mode", False\)', "SIMULATED_STAKEHOLDER_LOCK"],
        "gates/harness/evidence.py": [r"lock_mode\.check\("],
    }.items():
        require("V2", path, read(path, "V2"), patterns)

    design = read("gates/design_inputs.py", "B")
    stage = read("gates/stage_gates.py", "B")
    package = read("gates/package.py", "C")
    require("B", "gates/design_inputs.py", design, [r"^def\s+stage4_checks\s*\("], "stage4_checks")
    require("B", "gates/stage_gates.py", stage,
            [r"^(?:from gates import .*?\bdesign_inputs\b|import gates\.design_inputs\b|from gates\.design_inputs import )"],
            "design_inputs import")
    require("C", "gates/package.py", package, [r"^def\s+declared_forward\s*\(", r"""["']FORWARD\s"""],
            "D1 FORWARD declarations")
    require("C", "gates/stage_gates.py", stage, [r"fallback_taken\s+and\s+names_other_branch"],
            "D4 fallback trace")
    if re.search(r"do not write missing input:\s*none\.? unless your packet says the gate accepts it",
                 docs["judgment_checks"]):
        errors["C"].append("docs/judgment_checks.md: contradictory MISSING INPUT guidance")
    try:
        _live_checks(root, errors["C"])
    except Exception as exc:
        errors["C"].append(f"derivability probe failed: {exc}")
    try:
        _v3_checks(root, errors["V3"])
    except Exception as exc:
        errors["V3"].append(f"V3 probe failed: {exc}")
    return {"result": "FAIL" if any(errors.values()) else "PASS", "failures": errors}


def main():
    parser = argparse.ArgumentParser(description="Check the combined workflow version")
    parser.add_argument("repo_root", type=Path, nargs="?", default=ROOT)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = check_repo(args.repo_root)
    print("Combined workflow", report["result"])
    for pillar, failures in report["failures"].items():
        detail = "; ".join(failures[:3]) if failures else "PASS"
        if len(failures) > 3:
            detail += f" (+{len(failures) - 3} more, see --json)"
        print(f"  {pillar}: {detail}")
    if args.json:
        print(json.dumps(report))
    return int(report["result"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
