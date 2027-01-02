"""Run-relative evidence and numbered artifact families."""
import json
import os
import re
import subprocess
import time
from datetime import datetime
from glob import escape
from pathlib import Path

from gates.version import WORKFLOW_VERSION, SCHEMA_VERSIONS, CAPABILITIES
from gates.common import load_json_strict, sha256_file, write_once

REPO = Path(__file__).resolve().parents[2]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    value, error = load_json_strict(path)
    require(not error, f"{path}: {error}")
    return value


def save(path, value):
    data = value if isinstance(value, bytes) else (json.dumps(value, indent=2, allow_nan=False) + "\n").encode()
    write_once(path, data, mode=0o444)
    return path


def stamp(ns):
    return datetime.fromtimestamp(ns // 10**9).astimezone().isoformat()


def same_moment(label, ns):
    """Compare a recorded local time with its clock value. A later check may run in another time zone."""
    try:
        moment = datetime.fromisoformat(label)
    except (TypeError, ValueError):
        return False
    return moment.tzinfo is not None and moment.timestamp() == ns // 10**9


def timing(root, event):
    require(not re.search(r"[\r\n]", event), "invalid timing event")
    require(not (root / "timings.log").is_symlink(), "invalid timing log")
    now = time.time_ns()
    with (root / "timings.log").open("a") as log:
        log.write(f"{event} {stamp(now)} ({now // 10**9})\n")


def v31(root):
    path = root / "run_start.json"
    value = read(path).get("workflow_version", "") if path.exists() else ""
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(value))
    return bool(match and tuple(map(int, match.groups())) >= (3, 1, 0))


def workflow():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=REPO, text=True).strip()

    check = subprocess.run(["python3", "-B", "-m", "gates.version_check"], cwd=REPO,
                           capture_output=True, text=True)
    passed = check.returncode == 0 and check.stdout.startswith("Combined workflow PASS\n")
    return dict(workflow_version=WORKFLOW_VERSION, schema_versions=SCHEMA_VERSIONS, capabilities=list(CAPABILITIES),
                workflow_commit=git("rev-parse", "HEAD"), workflow_branch=git("branch", "--show-current"),
                version_check="PASS" if passed else "FAIL",
                version_output=check.stdout + check.stderr)


def ref(root, path):
    return dict(path=str(path.relative_to(root)), sha256=sha256_file(path))


def runner_files():
    paths = list(Path(__file__).parent.glob("*.py"))
    paths.extend(REPO / "gates" / name for name in (
        "stage_gates.py", "design_inputs.py", "root_cause.py", "experiment.py", "tradeoffs.py", "ml_branch.py", "r/ml_usage_log.R",
        "version.py", "dryrun.py", "review_identity.py", "feasibility.py", "lineage.py", "provenance.py",
        "adversarial.py", "adversarial_oracle.py", "sensitivity.py",
        "fragility.py", "holds.py", "legacy_holds.py", "commitments.py", "project_provenance.py", "producer_trace.py", "attempt.py",
        "common.py", "version_check.py", "stage1_advisor.py", "lock_mode.py", "stakeholder.py"))
    return [ref(REPO, p) for p in sorted(paths)]


def version(path):
    match = re.search(r"_v([1-9]\d*)$", path.stem)
    return int(match[1]) if match else 1


def base(path):
    return path.with_name(re.sub(r"_v[1-9]\d*$", "", path.stem) + path.suffix)


def versions(path):
    return sorted((p for p in path.parent.glob(escape(path.stem) + "*" + escape(path.suffix))
                   if base(p) == path), key=version)


def numbered(path, n):
    return path if n == 1 else path.with_stem(f"{path.stem}_v{n}")


def next_path(path):
    prior = versions(path)
    if re.fullmatch(r"stage[1-5]", path.parent.name):
        prior = sorted(prior + versions(path.parent / "history" / path.name), key=version)
    return numbered(path, version(prior[-1]) + 1 if prior else 1)


def latest(directory, *names):
    paths = [p for name in names for p in versions(directory / name)]
    require(paths, f"missing {directory.name}/{names[0]}")
    return newest(paths)


def newest(paths):
    paths = sorted(paths, key=version)
    require(len(paths) < 2 or version(paths[-1]) != version(paths[-2]), f"ambiguous versions: {paths}")
    p = paths[-1]
    require(p.is_file() and p.stat().st_size, f"empty artifact {p}")
    return p


def files(directory, *, history=False):
    for p in sorted(directory.rglob("*")):
        # Ignore Python bytecode caches, judged relative to the scanned directory.
        if "__pycache__" in p.relative_to(directory).parts[:-1] or p.suffix in (".pyc", ".pyo"):
            continue
        require(not p.is_symlink(), f"symlink in run: {p}")
        if not history and re.fullmatch(r"stage[1-5]", directory.name) and p.is_relative_to(directory / "history"):
            continue
        if p.is_file():
            yield p


def complexity_mode(default="standard"):
    mode = os.environ.get("HARNESS_COMPLEXITY_MODE", default)
    require(mode in ("standard", "complex"), "complexity_mode must be standard or complex (HARNESS_COMPLEXITY_MODE)")
    return mode


def validate_command(tool, cmd):
    require(tool in ("claude", "codex", "second-designer", "analyst-r-b", "risk-reviewer") and isinstance(cmd, list) and cmd
            and all(isinstance(arg, str) for arg in cmd) and Path(cmd[0]).name == tool,
            f"expected {tool} executable")


CAPTURE_KEYS = {"tool", "model", "effort", "prompt_sha256", "start", "start_epoch_ns", "end",
                "exit_code", "cmd", "stdout_sha256", "stdout", "stderr", "strace"}


def capture_metadata(logs, path, data):
    # Identify metadata independently of sibling integrity. The review and
    # provenance checks must diagnose missing or altered transcript files.
    return (path.parent in (logs, logs / "reviews") and isinstance(data, dict)
            and set(data) in (CAPTURE_KEYS, CAPTURE_KEYS | {"stderr_sha256"})
            and data["stdout"] == path.with_suffix(".stdout").name
            and data["stderr"] == path.with_suffix(".stderr").name
            and path.stat().st_mode & 0o7777 == 0o444)


def has_effort(data):
    return isinstance(data.get("effort"), str) and bool(data["effort"].strip())


def capture_evidence(meta, tools):
    """Check the frozen siblings of one version of a captured command."""
    for suffix in (".json", ".stdout", ".stderr"):
        path = meta.with_suffix(suffix)
        require(path.is_file() and not path.is_symlink() and path.stat().st_mode & 0o7777 == 0o444,
                f"missing or writable capture: {path.name}")
    data = read(meta)
    validate_command(data["tool"], data["cmd"])
    prompt = meta.with_suffix(".prompt")
    if data["prompt_sha256"] is None:
        require(not os.path.lexists(prompt), f"unexpected prompt: {prompt.name}")
    else:
        require(prompt.is_file() and not prompt.is_symlink() and prompt.stat().st_mode & 0o7777 == 0o444
                and data["prompt_sha256"] == sha256_file(prompt), f"invalid capture: {prompt.name}")
    stdout = meta.with_suffix(".stdout")
    require(data["tool"] in tools and type(data["exit_code"]) is int
            and data["stdout"] == stdout.name and data["stderr"] == meta.with_suffix(".stderr").name
            and data["stdout_sha256"] == sha256_file(stdout), f"invalid capture: {meta.name}")
    return data, stdout


def capture_files(meta, tools):
    data, stdout = capture_evidence(meta, tools)
    require(data["exit_code"] == 0 and stdout.stat().st_size
            and has_effort(data) and data["prompt_sha256"] is not None
            and isinstance(data.get("model"), str) and data["model"].strip(), f"invalid capture: {meta.name}")
    return data, stdout
