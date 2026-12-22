"""Execute both delivered entry points in separate disposable run copies."""
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from gates.common import sha256_file
from .files import base, capture_files, complexity_mode, files, latest, newest, read, require, save, versions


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
        require(abs(left - right) <= tolerances.get(field, 0), f"{location}: numeric mismatch")
    else:
        require(type(left) == type(right) and left == right, f"{location}: mismatch")


def provenance(root):
    meta = latest(root / "logs", "track_b_codex.json")
    try:
        data, _ = capture_files(meta, ("codex",))
    except ValueError as exc:
        raise ValueError(f"Track B Codex transcript: {exc}") from exc
    trace = meta.with_suffix(".strace")
    require(data["strace"] == trace.name and trace.is_file() and not trace.is_symlink()
            and trace.stat().st_size and trace.stat().st_mode & 0o7777 == 0o444, "missing Track B strace")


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
        relative = str(family.relative_to(directory))
        if re.fullmatch(r"track_[ab](?:_|/)(?:results?|live)\.json", relative):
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


def invoke(root, cmd, track, result, sources, fixtures=None):
    message = "HARNESS_TRACK_TIMEOUT must be a positive finite number of seconds up to 86400"
    mode = complexity_mode(read(root / "run_start.json").get("complexity_mode", "standard"))
    try:
        timeout = float(os.environ.get("HARNESS_TRACK_TIMEOUT", "300" if mode == "complex" else "120"))
    except ValueError as exc:
        raise ValueError(message) from exc
    require(math.isfinite(timeout) and 0 < timeout <= 86400, message)

    with tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp) / "run"
        shutil.copytree(root / "input", scratch / "input")
        for source in sources:
            target = scratch / source.relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        env = dict(os.environ, PWD=str(scratch))
        for key in ("HARNESS_COMPLEXITY_MODE", "HARNESS_TRACK_TIMEOUT",
                    "HARNESS_FIXTURES", "HARNESS_FIXTURE_OUT", "HARNESS_LIVE_OUT"):
            env.pop(key, None)
        if fixtures is None:
            output = scratch / "stage4" / f"{track}_result.json"
            env["HARNESS_LIVE_OUT"] = str(output)
        else:
            out = Path(tmp) / "out"
            out.mkdir()
            output = out / result
            source = save(Path(tmp) / "fixtures.json", fixtures)
            cmd = cmd + ["--fixtures", str(source), "--fixture-out", str(out)]
            env.update(HARNESS_FIXTURES=str(source), HARNESS_FIXTURE_OUT=str(out))
        try:
            proc = subprocess.run(cmd, cwd=scratch, capture_output=True, timeout=timeout, env=env)
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f"{track} timed out after {timeout} seconds") from exc
        require(proc.returncode == 0, f"{track} exited {proc.returncode}: {proc.stderr[-500:]!r}")
        require(output.is_file() and not output.is_symlink(), f"{track} did not write {output.name}")
        return read(output)


def run_tracks(root):
    directory = root / "stage4"
    specs = read(latest(directory, "runners.json"))
    provenance(root)
    fixtures = latest(root / "stage3", "fixtures.json", "stage3_fixtures_expected.json")
    truth = expected(fixtures)
    packet = fixture_inputs(fixtures, truth)
    design = latest(root / "stage3", "stage3_design.md").read_text()
    tolerances = {}
    for key, number in re.findall(r"^TOLERANCE +(\w+) +([0-9.eE+-]+) +\S.*$", design, re.M):
        tolerances[key] = float(number)
        require(math.isfinite(tolerances[key]) and tolerances[key] >= 0, "invalid tolerance")

    def snapshot():
        return {str(p): sha256_file(p) for p in files(root)}

    commands = {track: command(root, specs[track], design, track) for track in ("track_a", "track_b")}
    sources = runner_sources(root, design, commands)
    require(any(p.suffix.lower() == ".sql" and p.stat().st_size for p in sources), "missing Track A SQL")
    saved = {track: live(directory, track) for track in ("track_a", "track_b")}
    compare(saved["track_a"], saved["track_b"], tolerances, "live parity")
    before = snapshot()
    outputs = {}
    failures = []
    try:
        for track in ("track_a", "track_b"):
            try:
                cmd, _ = commands[track]
                result = specs[track]["results"]
                outputs[track] = records(invoke(root, cmd, track, result, sources, packet), "output")
                compare(truth, outputs[track], tolerances, track)
                compare(saved[track], invoke(root, cmd, track, result, sources), {}, f"{track} live replay")
            except (ValueError, OSError, KeyError) as exc:
                failures.append(f"{track}: {exc}")
    finally:
        require(snapshot() == before, "fixture execution changed the original run")
    require(not failures, " / ".join(failures))
    compare(outputs["track_a"], outputs["track_b"], tolerances, "fixture parity")
    return f"{len(truth)} fixtures per track and live parity passed. Check independent Track B exports in logs."
