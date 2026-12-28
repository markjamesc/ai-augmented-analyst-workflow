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
"""
import argparse
import json
from pathlib import Path
import re
import tempfile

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


def check_repo(root=ROOT):
    """Return a JSON-ready result with failures grouped by pillar."""
    root = Path(root)
    errors = {"A": [], "B": [], "C": [], "V2": []}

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
