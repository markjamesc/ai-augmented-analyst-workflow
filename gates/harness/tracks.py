"""Execute both delivered entry points in separate disposable run copies."""
import math
import os
import re
import shutil
import sqlite3
import tempfile
from fractions import Fraction
from pathlib import Path

from gates import lock_mode, provenance as prov
from gates.common import ToolError, sha256_file
from . import isolation
from .execution import invoke, runtime_identity, store
from .files import base, capture_files, complexity_mode, files, latest, newest, read, ref, require, versions


def records(data, field):
    if isinstance(data, list):
        result = {}
        for row in data:
            key = row.get("id", row.get("fixture_id"))
            require(isinstance(key, str) and key and key not in result, "invalid or duplicate fixture id")
            result[key] = row[field] if field in row else {
                k: v for k, v in row.items() if k not in ("id", "fixture_id")}
            require(field != "expected" or field in row, f"missing expected for {key}")
        data = result
    require(isinstance(data, dict) and data and all(k and isinstance(v, dict) and v
            for k, v in data.items()), "expected nonempty fixture records by id")
    return data


def expected(path):
    data = read(path)
    if isinstance(data, dict):
        data = data.get("fixtures", data.get("expected", data))
    return records(data, "expected")


def compare(left, right, tolerances, location, field=None):
    if isinstance(left, dict) and isinstance(right, dict):
        require(left.keys() == right.keys(), f"{location}: mismatched keys or fixture ids")
        for key in left:
            compare(left[key], right[key], tolerances, f"{location}.{key}", key)
    elif isinstance(left, list) and isinstance(right, list):
        require(len(left) == len(right), f"{location}: length mismatch")
        for i, (a, b) in enumerate(zip(left, right)):
            compare(a, b, tolerances, f"{location}[{i}]", field)
    elif type(left) in (float, int) and type(right) in (float, int):
        limit = tolerances.get(field, 0)
        if isinstance(limit, tuple):
            absolute, relative = limit
            limit = max(absolute, relative * max(abs(left), abs(right)))
        if not limit or math.inf in (abs(left), abs(right)):  # No tolerance reaches from a number to infinity.
            equal = left == right
        elif type(left) != type(right) and max(abs(left), abs(right)) >= 2**53:
            # A double cannot represent every integer here, even before subtraction.
            equal = abs(Fraction(left) - Fraction(right)) <= limit
        else:
            equal = abs(left - right) <= limit
        require(equal, f"{location}: numeric mismatch")
    else:
        require(type(left) == type(right) and left == right, f"{location}: mismatch")


def provenance(root):
    meta = latest(root / "logs", "track_b_codex.json")
    try:
        data, _ = capture_files(meta, ("codex", "analyst-r-b"))
    except ValueError as exc:
        raise ValueError(f"Track B Codex transcript: {exc}") from exc
    trace = meta.with_suffix(".strace")
    require(data["strace"] == trace.name and trace.is_file() and not trace.is_symlink()
            and trace.stat().st_size and trace.stat().st_mode & 0o7777 == 0o444, "missing Track B strace")


def is_live_result(path):
    return re.fullmatch(r"stage4/track_[ab](?:_|/)(?:results?|live)\.json", base(Path(path)).as_posix()) is not None


def live_paths(directory, track):
    return [p for p in files(directory) if p.suffix == ".json"
            and track in str(p.relative_to(directory)).lower()
            and re.search(r"(?:^|_)(?:results?|live)$", base(p).stem)]


def live(directory, track):
    candidates = live_paths(directory, track)
    require(candidates, f"missing live results for {track}")
    value = read(newest(candidates))
    require(isinstance(value, (dict, list)) and value, f"empty live results for {track}")
    return value


FLAGS = {"python": {"-B", "-I", "-u", "-E", "-s", "-S"},
         "Rscript": {"--vanilla", "--no-save", "--no-restore", "--quiet"},
         "sqlite3": {"-batch", "-readonly"}, "bash": {"-u", "--noprofile", "--norc"},
         "sh": {"-u"}}
FLAGS["python3"] = FLAGS["python"]


def reviewed(name, design):
    return re.search(r"(?<![\w./-])" + re.escape(name) + r"(?![\w/-]|\.\w)", design)


def command(root, spec, design, track):
    cmd, result = spec["cmd"], spec["results"]
    require(isinstance(cmd, list) and cmd and all(isinstance(x, str) and x for x in cmd)
            and Path(result).name == result and result.endswith(".json"), f"invalid {track} runner")
    index = 0
    if cmd[0] in FLAGS:
        index = 1
        while index < len(cmd) and cmd[index] in FLAGS[cmd[0]]:
            index += 1
    require(index < len(cmd) and cmd[index].startswith("stage4/"), f"invalid {track} command")
    require(not any(arg.split("=")[0] in ("--fixtures", "--fixture-out") for arg in cmd[index+1:]),
            f"reserved fixture argument in {track} command")
    entry = cmd[index]
    path = root / entry
    require(".." not in Path(entry).parts and path.is_file() and path == versions(base(path))[-1],
            f"missing or stale {track} entry point")
    require(reviewed(entry, design), f"{entry} absent from reviewed design")
    require(path.suffix.lower() != ".json", f"invalid {track} entry point")
    return cmd, path


def runner_sources(root, design, commands):
    directory = root / "stage4"
    sources = {entry for _, entry in commands.values()}
    for path in files(directory):
        family = base(path)
        if family in (directory / "runners.json", directory / "lock.json"):
            continue
        if is_live_result(path.relative_to(root)):
            continue
        if path in sources:
            continue
        name = str(path.relative_to(root))
        require(path.suffix.lower() in (".sql", ".py", ".r", ".sh"), f"undeclared Stage 4 file: {name}")
        # Preserve superseded code on disk for the evidence chain. Only the
        # current version can be staged, and it must have its own design entry.
        if path != versions(family)[-1]:
            continue
        require(reviewed(name, design), f"undeclared Stage 4 file: {name}")
        sources.add(path)
    return sources


def fixture_inputs(fixtures, truth):
    def strip_expected(value):
        if isinstance(value, dict):
            return {k: strip_expected(v) for k, v in value.items() if k != "expected"}
        if isinstance(value, list):
            return [strip_expected(v) for v in value]
        return value

    rows = read(fixtures)
    if isinstance(rows, dict):
        rows = rows.get("fixtures", rows.get("expected", rows))
    if isinstance(rows, list):
        return {"fixtures": [strip_expected({k: row[k] for k in ("id", "fixture_id", "inputs") if k in row})
                             for row in rows]}
    # Legacy expected-only mappings have no separate input fields.
    return {"fixtures": [{"id": key} for key in truth]}


def track_timeout(start):
    message = "HARNESS_TRACK_TIMEOUT must be a positive finite number of seconds up to 86400"
    mode = complexity_mode(start.get("complexity_mode", "standard"))
    try:
        timeout = float(os.environ.get("HARNESS_TRACK_TIMEOUT", "300" if mode == "complex" else "120"))
    except ValueError as exc:
        raise ValueError(message) from exc
    require(math.isfinite(timeout) and 0 < timeout <= 86400, message)
    return timeout


def declared_tolerances(design):
    tolerances = {}
    for key, number in re.findall(r"^TOLERANCE +(\w+) +([0-9.eE+-]+) +\S.*$", design, re.M):
        tolerances[key] = float(number)
        require(math.isfinite(tolerances[key]) and tolerances[key] >= 0, "invalid tolerance")
    return tolerances


def delivered(root, specs, design):
    """Check the delivered sources against the reviewed design. Return the commands, sources and digests for each track."""
    commands = {t: command(root, specs[t], design, t) for t in prov.TRACKS}
    sources = runner_sources(root, design, commands)
    require(any(p.suffix.lower() == ".sql" and p.stat().st_size for p in sources), "missing Track A SQL")
    reviewed_hashes = {str(p.relative_to(root)): sha256_file(p) for p in sorted(sources)}
    identities = versions(root / "gates/reviews/stage4.json")
    if identities:
        subjects = {item["path"]: item["sha256"] for item in read(identities[-1])["subject_refs"]}
        require(reviewed_hashes.keys() <= subjects.keys(), "PROV_SOURCE_MISMATCH: missing review subject")
        reviewed_hashes = {p: subjects[p] for p in reviewed_hashes}
    owned = {}
    for track, (_, entry) in commands.items():
        other = "track_b" if track == "track_a" else "track_a"
        owned[track] = {p: h for p, h in reviewed_hashes.items()
                        if other not in p and root / p != commands[other][1]
                        and (track in p or root / p == entry or track == "track_a" and p.endswith(".sql"))}
        require(str(entry.relative_to(root)) in owned[track], "cross-track entry point")
    return commands, sources, owned


def rule_errors(root, saved):
    """Judge each saved result by the locked rule. Two tracks can agree on an action that the rule does not allow."""
    from gates import fragility
    declaration = fragility.declaration(root)
    if declaration["status"] == "declared":
        for track, result in saved.items():
            try:
                fragility.check_conditions(declaration["rule"], result)
                if track == "track_a":  # B may straddle a reviewed numeric tolerance.
                    fragility.baseline(declaration["rule"], result)
            except (KeyError, ValueError) as exc:
                yield f"{track} FRAG_ACTION_MISMATCH Stage 4 action {exc}"


def generated_cases(root):
    """Return the generated adversarial cases that the design declares, or None."""
    from gates import adversarial
    if generated := read(latest(root / "stage3", "adversarial.json")).get("generated"):
        batch = adversarial.generate(generated["seed"])
        return dict(batch, cases=[c for c in batch["cases"] if c["id"] in generated["case_ids"]])


def judge_cases(batch, track, observed, truth, invocation):
    """Return one track's verdicts on the generated cases and the errors they raise, or None if a case has no output."""
    from gates import adversarial
    if isinstance(observed, dict) and all(isinstance(observed.get(c["id"]), dict) for c in batch["cases"]):
        ms = (invocation["ended_epoch_ns"] - invocation["started_epoch_ns"]) / 1e6
        rows = list(adversarial.judge(batch, observed, truth, ms))
        return rows, [f"{track}.{row['case_id']}.{row['first_difference']} mismatch" for row in rows if row["verdict"] == "FAIL"]


def run_tracks(root, aid, replay=False, recorded=None):
    """Run both tracks and return their parity and provenance. With replay, compare with the saved manifests.

    Only the replay of an old run passes recorded, its start record. The manifests are then judged by the version
    it names, and a changed interpreter, library or isolation tool is reported without failing the rerun."""
    checker = recorded and recorded["workflow_version"]
    start = read(root / "run_start.json")
    snapshot_ids = prov.snapshot_expectations(root, start)
    first_used = None
    timeout = track_timeout(start)
    directory = root / "stage4"
    runners = latest(directory, "runners.json")
    specs = read(runners)
    provenance(root)
    fixtures = latest(root / "stage3", "fixtures.json", "stage3_fixtures_expected.json")
    truth = expected(fixtures)
    packet = fixture_inputs(fixtures, truth)
    rule = latest(root / "stage3", "stage3_design.md")
    design = rule.read_text()
    tolerances = declared_tolerances(design)
    commands, sources, owned = delivered(root, specs, design)
    saved = {t: live(directory, t) for t in prov.TRACKS}
    lock = ref(root, latest(root / "stage3", "lock.json"))
    tools = isolation.canary(root)
    parent = root / "gates/provenance"
    errors, signals, refs, moved = [], [], [], set()
    failed_provenance = False
    outputs = {mode: {} for mode in prov.MODES}

    from . import modes
    selection = modes.declaration(root)
    from . import outcomes
    intake = outcomes.snapshot(root, selection)

    def parity(left, right, label, fixture=False):
        try:
            modes.parity(selection, left, right, tolerances, label, fixture, compare)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            errors.append(str(exc))

    generated, audits = generated_cases(root), {}
    parity(*saved.values(), "live parity")
    errors.extend(rule_errors(root, saved))
    try:
        with tempfile.TemporaryDirectory(dir=None if replay else root / "gates") as tmp:
            bundle = Path(tmp) / aid
            bundle.mkdir()
            for track, (cmd, entry) in commands.items():
                own = owned[track]
                if selection and "model" in selection["active_modes"]:
                    runtime, env = runtime_identity(root, cmd, tools, model=True)
                else:
                    runtime, env = runtime_identity(root, cmd, tools)
                snap = start["inputs"]["data.sqlite"]
                m = dict(schema=prov.SCHEMA, emitted_by="gates.harness.execution", case_id=start["case_id"],
                         workflow_version=start["workflow_version"], workflow_commit=start["workflow_commit"],
                         mode=lock_mode.mode(root), execution_id=aid, track=track, stage3_lock=lock,
                         rule_sha256=sha256_file(rule), runners=ref(root, runners), command=cmd,
                         parameters=dict(tolerances=tolerances, fixture_result=specs[track]["results"]),
                         entry=ref(root, entry), tools=tools, **runtime,
                         snapshot=dict(path="input/data.sqlite", expected_sha256=snap, read_only=True),
                         sources=[dict(path=p, reviewed_sha256=h, staged_sha256=h, after_sha256=h)
                                  for p, h in own.items()], invocations={})
                if snapshot_ids:
                    m["snapshots"] = prov.snapshot_records(snapshot_ids["snapshots"])
                if intake:
                    m["snapshot"].update(intake)
                    snap = intake["expected_sha256"]
                for mode in prov.MODES:
                    value, error = invoke(root, bundle, m, mode, sources, packet, specs[track]["results"],
                                          timeout, env)
                    if error:
                        errors.append(error)
                    if mode == "fixture":
                        try:
                            value = records(value, "output")
                            parity(truth, value, track, fixture=True)
                        except (ValueError, KeyError, AttributeError, TypeError) as exc:
                            errors.append(str(exc))
                    else:
                        try:
                            compare(saved[track], value, {}, f"{track} live replay")
                        except ValueError:
                            m["invocations"][mode]["matches"] = False
                    outputs[mode][track] = value
                m["end_lock"] = ref(root, latest(root / "stage3", "lock.json"))
                expected_ids = dict(execution_id=aid, mode=lock_mode.mode(root), workflow_version=start["workflow_version"],
                                    stage3_lock=lock, sources=own, snapshot_sha256=snap,
                                    outputs={k: v["output"]["sha256"] for k, v in m["invocations"].items()})
                expected_ids.update(snapshot_ids)
                if replay:
                    old = prov.load(parent / aid / f"{track}.json", snapshot_ids, checker)
                    expected_ids.update(stage3_lock=old["stage3_lock"],
                                        sources={s["path"]: s["reviewed_sha256"] for s in old["sources"]},
                                        outputs={k: v["output"]["sha256"] for k, v in old["invocations"].items()})
                m["signals"] = prov.evaluate(m, expected_ids, checker)
                m["verdict"] = "FAIL" if m["signals"] or any(
                    v["timed_out"] for v in m["invocations"].values()) else "PASS"
                if snapshot_ids:
                    if (first_used is not None and first_used != m["used_sources"]
                            and not failed_provenance and not m["signals"]):
                        signals.append(dict(code="PROV_SNAPSHOT_MISMATCH", track=track,
                                            invocations=["live"], subject="used_sources"))
                        failed_provenance = True
                    first_used = m["used_sources"]
                signals.extend(m["signals"])
                failed_provenance |= m["verdict"] != "PASS"
                if replay:
                    changed = {k: old[k] for k in prov.ENVIRONMENT if recorded and old[k] != m[k]}
                    moved.update(changed)
                    require(prov.stable(old) == prov.stable({**m, **changed}), " / ".join(
                        [f"execution replay mismatch {m['signals']}", *(errors if recorded else ()),
                         *([track + " ran with another " + ", ".join(sorted(changed))] if changed else ())]))
                    refs.append(ref(root, parent / aid / f"{track}.json"))
                else:
                    prov.validate(m, snapshot_ids)
                    refs.append(store(bundle, track + ".json", m))
                if generated and (judged := judge_cases(generated, track, outputs["fixture"][track], truth,
                                                        (old if replay else m)["invocations"]["fixture"])):
                    audits[track], found = judged
                    errors.extend(found)
            if not replay:
                parent.mkdir(exist_ok=True)
                require(not (parent / aid).exists(), "execution id already used")
                bundle.rename(parent / aid)
    except OSError as exc:
        raise ToolError(f"execution evidence unavailable: {exc}") from exc
    for mode, pair in outputs.items():
        parity(*pair.values(), f"fresh {mode} parity", fixture=mode == "fixture")
    state = None
    if selection and not errors and not failed_provenance:
        try:
            modes.builds(root, refs)
            state = modes.execute(root, selection, saved, outputs["live"])
        except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, IndexError, OSError, sqlite3.Error) as exc:
            errors.append(f"mode verification: {exc}")
    detail = " / ".join(errors) or f"{len(truth)} fixtures per track and live parity passed. Check independent Track B exports in logs."
    result = dict(parity=dict(verdict="FAIL" if errors else "PASS", detail=detail),
                provenance=dict(verdict="FAIL" if failed_provenance else "PASS",
                                signals=sorted(signals, key=lambda s: (s["code"], s["track"], s["subject"])),
                                manifests=refs))
    if state:
        result["modes"] = state
    if generated:
        result["adversarial"] = audits
    if moved:
        result["environment"] = sorted(moved)
    return result
