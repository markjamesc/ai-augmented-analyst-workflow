"""Rerun the current mechanical checks on a scratch copy of an old run's locked inputs.

The original run is only read. No receipt or lock is created in either place."""
import os
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path

from gates import feasibility, fragility, holds, lineage, provenance, review_identity
from gates.common import ToolError, sha256_bytes, sha256_file
from gates.version import WORKFLOW_VERSION
from . import catalog, checks, evidence, isolation, modes, tracks
from .files import files, latest, numbered, read, ref, require, v31, version, versions

COPIED = ("run_start.json", "timings.log", "input", "stage1", "stage2", "stage3", "stage4", "stage5",
          "outcomes", "logs", "gates")
CODE = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b|\bfield_majority_missing\b")
ERRORS = (ToolError, OSError, ValueError, TypeError, LookupError, ArithmeticError, AttributeError, sqlite3.Error)


def refuse_sealed(path):
    """Judge the path as typed, and only then as resolved, before anything under it is opened."""
    for spelling in (str, os.path.abspath, os.path.realpath):
        require("sealed" not in spelling(path).casefold(), "replay refuses any path containing 'sealed'")


def screened(root):
    """List the files under root without opening any, refusing sealed names and symlinks."""
    def unreadable(error):
        raise error
    found = []
    for directory, names, files in os.walk(root, onerror=unreadable):
        for path in (Path(directory, name) for name in (*names, *files)):
            refuse_sealed(path)
            require(not path.is_symlink(), f"symlink in run: {path.relative_to(root)}")
        found.extend(Path(directory, name) for name in files)
    return sorted(found)


def fingerprint(root):
    """Digest every file's path, mode, time and bytes. Names are checked before any file is opened."""
    rows = []
    for path in screened(root):
        info = path.stat()
        rows.append(f"{path.relative_to(root)}\0{info.st_mode:o}\0{info.st_mtime_ns}\0{sha256_file(path)}")
    return sha256_bytes("\n".join(rows).encode())


def recorded_lock(root, stage):
    """Check the receipt history, then a saved lock against its registry, latest PASS receipt and inputs.

    Like evidence.locked_snapshot, but receipts must carry the runner files recorded at the run's
    start, because the current ones always differ from those of an old run."""
    evidence.history(root, evidence.frozen(root / "run_start.json"))
    path = latest(root / f"stage{stage}", "lock.json")
    lock = evidence.frozen(path)
    registry = evidence.frozen(numbered(root / f"gates/stage{stage}_lock.json", version(path)))
    require(registry == dict(mode=lock["mode"], **ref(root, path)), "unregistered lock")
    receipt = latest(root / "gates", f"stage{stage}_gate.json")
    rec = evidence.frozen(receipt)
    require(lock["receipt"] == dict(**ref(root, receipt), attempt_id=rec["attempt_id"])
            and rec["verdict"] == "PASS" and lock["artifacts"] == rec["inputs"] == evidence.inputs(root, stage),
            f"stage {stage} needs a current locked PASS")
    evidence.locker(root, stage, lock, rec)
    return lock, rec


def gate_checks(root, stage):
    """Repeat the stage's own checks as of the recorded gate."""
    lock = read(latest(root / f"stage{stage}", "lock.json"))
    rec = read(root / lock["receipt"]["path"])
    started = rec["gate_started_epoch_ns"]
    review_identity.validate(root, stage, started)
    checks.stage_checks(root, stage, started, lock["approval"] if stage == 1 else None,
                        aid=rec["attempt_id"], replay=True)


def structure(root):
    require(catalog.catalog(root) == read(latest(root / "stage2", "stage2_catalog.json", "stage2_profile.json")),
            "saved catalog differs from the frozen sources")


def prelock(root):
    lineage.validate_prelock(root)
    lineage.check_meaning_lock(root)


def codes(items):
    return ", ".join(sorted({item["failure_type"] for item in items}))


def attempt(stage, label, check, *args, flags=""):
    try:
        check(*args)
    except ERRORS as exc:
        return stage, label, "FAIL", ", ".join(sorted(set(CODE.findall(str(exc))))) or "see below", str(exc)
    return stage, label, "PASS", flags, ""


def stage_lock(root, stage, start):
    """Check each lock version of the stage, and that Stage 4 ran under the current Stage 3 lock."""
    evidence.validate_locks(root, [stage], start)
    if stage == 4:
        rec = read(root / read(latest(root / "stage4", "lock.json"))["receipt"]["path"])
        design = ref(root, latest(root / "stage3", "lock.json"))
        require(all(provenance.load(root / item["path"], version=start["workflow_version"])["stage3_lock"] == design
                    for item in rec["stage4"]["provenance"]["manifests"]), "PROV_LOCK_MISMATCH")


def general_checks(root, stage, started):
    """Repeat the parts of a later gate that have no row of their own."""
    review_identity.validate(root, stage, started)
    checks.readable(root, stage)
    if stage == 3:
        # The Stage 2 rows already judge the current outcome. A newer checker may list other terms.
        feasibility.recorded(root, started)
    if stage < 5:
        catalog.validate(checks.catalog_root(root, stage), stage)
        checks.date_rule(root / f"stage{stage}")


def saved_outputs(root, rec):
    """Return each track's saved result, the live and fixture outputs its recorded execution wrote, and its manifest."""
    result = {}
    for item in rec["stage4"]["provenance"]["manifests"]:
        m = read(root / item["path"])
        live, fixture = (read(root / m["invocations"][mode]["output"]["path"]) for mode in ("live", "fixture"))
        result[m["track"]] = tracks.live(root / "stage4", m["track"]), live, tracks.records(fixture, "output"), m
    return result


def unavailable(root, programs):
    """Say why this machine cannot rerun isolated programs, or return None."""
    try:
        tools = isolation.canary(root)
        for name in programs:
            if not name.startswith("stage4/"):
                isolation.runtime(root, name, tools)
    except ToolError as exc:
        return str(exc)


def recorded_only(reason, stage, label, check, *args):
    """Judge saved evidence in place of a rerun, and say so in the row."""
    row = attempt(stage, label, check, *args, flags="recorded evidence only")
    return (*row[:4], f"Not rerun because of {reason}." + (f" {row[4]}" if row[4] else ""))


def recorded_tracks(root, rec):
    """Judge the recorded sources, outputs and actions as tracks.run_tracks does, without running either track."""
    selection = modes.declaration(root)
    tracks.provenance(root)
    truth = tracks.expected(latest(root / "stage3", "fixtures.json", "stage3_fixtures_expected.json"))
    design = latest(root / "stage3", "stage3_design.md").read_text()
    tolerances = tracks.declared_tolerances(design)
    _, _, owned = tracks.delivered(root, read(latest(root / "stage4", "runners.json")), design)
    outputs = saved_outputs(root, rec)
    for track, (saved, live, fixture, manifest) in outputs.items():
        require({s["path"]: s["reviewed_sha256"] for s in manifest["sources"]} == owned[track], "PROV_SOURCE_MISMATCH")
        tracks.compare(saved, live, {}, f"{track} recorded output")
        modes.parity(selection, truth, fixture, tolerances, track, True, tracks.compare)
    for i, label in ((1, "live"), (2, "fixture")):
        modes.parity(selection, *(row[i] for row in outputs.values()), tolerances, f"recorded {label} parity",
                     label == "fixture", tracks.compare)
    errors = list(tracks.rule_errors(root, {track: row[0] for track, row in outputs.items()}))
    generated, audits = tracks.generated_cases(root), {}
    if generated:
        for track, (_, _, fixture, manifest) in outputs.items():
            judged = tracks.judge_cases(generated, track, fixture, truth, manifest["invocations"]["fixture"])
            require(judged, f"{track} recorded no output for a generated case")
            audits[track], found = judged
            errors.extend(found)
    require(not errors, " / ".join(errors))
    require(audits == rec["stage4"].get("adversarial", {}), "The recomputed adversarial verdicts differ from the receipt")


def execution(root, rec, start):
    """Rerun both isolated tracks and compare them with the receipt, or judge the recorded evidence."""
    label, saved = "isolated tracks", rec["stage4"]
    try:
        specs = read(latest(root / "stage4", "runners.json"))
        reason = unavailable(root, [specs[track]["cmd"][0] for track in provenance.TRACKS])
        if reason:
            return recorded_only(reason, 4, label, recorded_tracks, root, rec)
        result = tracks.run_tracks(root, rec["attempt_id"], True, start)
    except ERRORS as exc:
        return attempt(4, label, require, False, str(exc))
    moved = result.pop("environment", None)
    detail = result["parity"].pop("detail")  # Free text, which a later version may word differently.
    before = dict(saved, parity=dict(verdict=saved["parity"]["verdict"]))
    if result != before:
        changed = ", ".join(k for k in {**before, **result} if before.get(k) != result.get(k))
        return attempt(4, label, require, False, f"The rerun differs from the receipt in {changed}. {detail}")
    return (4, label, "PASS", "rerun",
            f"The rerun wrote the recorded outputs with another {', '.join(moved)}" if moved else "")


def mode_state(root, rec):
    """Recompute the declared mode's outcome, such as a root-cause attribution, from the recorded outputs."""
    d = modes.declaration(root)
    if d and d["active_modes"] != ["normal"]:
        modes.builds(root, rec["stage4"]["provenance"]["manifests"])
        outputs = saved_outputs(root, rec)
        state = modes.execute(root, d, *({t: row[i] for t, row in outputs.items()} for i in (0, 1)))
        require(state == rec["stage4"]["modes"], "The recomputed mode outcome differs from the receipt")


def later_stage(root, stage, start):
    """Yield the rows of Stage 3, 4 or 5, or a single row for a stage the run never locked."""
    if not versions(root / f"stage{stage}/lock.json") and not versions(root / f"gates/stage{stage}_lock.json"):
        receipts = versions(root / f"gates/stage{stage}_gate.json")
        started = receipts or any(files(root / f"stage{stage}", history=True))
        yield (stage, "all checks", "not locked" if started else "not present",
               "last gate " + read(receipts[-1])["verdict"] if receipts else "", "")
        return
    row = attempt(stage, "recorded lock", recorded_lock, root, stage)
    yield row
    if row[2] != "PASS":
        yield stage, "other checks", "FAIL", "see below", "needs the recorded lock"
        return
    rec = read(root / read(latest(root / f"stage{stage}", "lock.json"))["receipt"]["path"])
    started = rec["gate_started_epoch_ns"]
    yield attempt(stage, "sign-off lock" if stage == 5 else "technical lock", stage_lock, root, stage, start)
    yield attempt(stage, "gate checks", general_checks, root, stage, started)
    try:
        d = modes.declaration(root)
        mode = ", ".join(d["active_modes"]) if d else "no mode declared"
    except ERRORS:
        mode = ""  # The mode row fails for the same reason.
    if stage == 4:
        yield execution(root, rec, start)
        yield attempt(4, "analysis mode", mode_state, root, rec, flags=mode)
        return
    try:
        rows = checks.design_checks(root, started) if stage == 3 else checks.finish_checks(
            root, *checks.finish_files(root), started)
    except ERRORS as exc:
        yield attempt(stage, "submission", require, False, str(exc))
        return
    for label, check in rows:
        reason = unavailable(root, ["Rscript"]) if check and label == "independent sweeps" else None
        if not check:
            yield stage, label, "n/a", "introduced in v3.1.0", ""
        elif reason:
            yield recorded_only(reason, stage, label, fragility.check_independence, root, False)
        else:
            yield attempt(stage, label, check, flags=mode if label == "analysis mode" else "")
    if stage == 5:
        yield attempt(5, "hold registration", lambda: require(
            holds.registered(root), "missing or outdated hold registration"))


def evaluate(root):
    """Yield (stage, check, result, flags, detail) for each check on the copy."""
    held = {}
    for stage in (1, 2):
        row = attempt(stage, "recorded lock", recorded_lock, root, stage)
        held[stage] = row[2] == "PASS"
        yield row
        if held[stage]:
            yield attempt(stage, "gate checks", gate_checks, root, stage)
        else:
            yield stage, "gate checks", "FAIL", "see below", "needs the recorded lock"
    yield attempt(2, "catalog", structure, root)
    yield attempt(2, "prelock lineage", prelock, root)

    lock = read(latest(root / "stage2", "lock.json"))
    report, unassigned, failure = {}, [], None
    if not held[2]:
        failure = "current Stage 2 lock required"
    elif lineage.enabled(root):
        try:
            lineage.check_meaning_lock(root)
            report, unassigned = lineage.assess_frozen(root, with_unassigned=True)
        except ERRORS as exc:
            failure = str(exc)
    if failure:
        yield attempt(2, "post-lock lineage", require, False, failure)
    else:
        reopen = feasibility.disposition(root, lock, report, unassigned, [])
        accepted = set(report.get("defects", [])) - {item["failure_type"] for item in reopen}
        flags = [codes(reopen), *(f"{code} (accepted)" for code in sorted(accepted))]
        yield (2, "post-lock lineage", "REOPEN" if reopen else "PASS",
               ", ".join(filter(None, flags)) if report else "no lineage declared", "")
    try:
        require(not failure, "post-lock lineage failed")
        rows, _ = feasibility.assess_snapshot(root)
        reopen = feasibility.disposition(root, lock, report, unassigned, rows)
    except ERRORS as exc:
        # Match the feasibility command. Only reason codes leave the scan.
        yield 2, "feasibility", "FAIL", ", ".join(sorted(set(CODE.findall(str(exc))))) or "see below", "feasibility unavailable"
    else:
        yield (2, "feasibility", "REOPEN" if reopen else "PASS", codes(reopen),
               "; ".join(f"{item['term']} {item['failure_type']}" for item in reopen))
    start = read(root / "run_start.json")
    for stage in (3, 4, 5):
        yield from later_stage(root, stage, start)


def table(rows):
    lines = [("stage", "check", "result", "flags")] + [(str(r[0]), *r[1:3], r[3] or "-") for r in rows]
    widths = [max(len(line[i]) for line in lines) for i in range(3)]
    return "\n".join("  ".join([*(cell.ljust(w) for cell, w in zip(line, widths)), line[3]]) for line in lines)


def run(path):
    refuse_sealed(path)
    root = Path(path).resolve()
    require(root.is_dir(), "missing run directory")
    before = fingerprint(root)
    try:
        for name in ("run_start.json", "stage1/lock.json", "stage2/lock.json"):
            require((root / name).is_file(), f"replay needs a run locked through Stage 2, missing {name}")
        start = read(root / "run_start.json")
        recorded = str(start.get("workflow_version", ""))
        require(recorded and not recorded.lower().startswith("v2"),
                f"legacy run requires recorded workflow_commit {start.get('workflow_commit')}")
        with tempfile.TemporaryDirectory(prefix="harness-replay-", dir="/tmp") as scratch:
            copy = Path(scratch).resolve() / "run"
            copy.mkdir()
            for name in COPIED:
                source = root / name
                require(not source.is_symlink(), f"symlink in run: {name}")
                # Both keep modes and times, which the receipts bind. Neither follows a symlink.
                if source.is_dir():
                    shutil.copytree(source, copy / name, symlinks=True)
                elif source.is_file():
                    shutil.copy2(source, copy / name, follow_symlinks=False)
            screened(copy)  # The run may have changed since its names were checked.
            print(f"Recorded by {recorded}, checked by {WORKFLOW_VERSION}.")
            if not v31(copy):
                print("This run predates v3.1.0, so checks introduced there, such as field_majority_missing and "
                      "required movement ranges, do not apply.")
            copied = fingerprint(copy)
            rows = list(evaluate(copy))
            require(fingerprint(copy) == copied, "a check changed the scratch copy")
    finally:
        require(fingerprint(root) == before, "original run changed during replay")
    print(table(rows))
    for stage, label, result, _, detail in rows:
        if detail:
            print(f"{result} stage {stage} {label}: {detail}")
    print(f"Original run unchanged: {before}")
    return int(any(row[2] in ("REOPEN", "FAIL") for row in rows))
