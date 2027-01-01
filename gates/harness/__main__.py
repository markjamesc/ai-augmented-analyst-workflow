"""Command line for the slim workflow harness."""
import argparse
import csv
import fcntl
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from gates import lineage, commitments, sensitivity, fragility, holds, executive_brief, lock_mode, feasibility, review_identity
from gates.common import ToolError, sha256_bytes, sha256_file
from . import catalog, evidence
from .checks import record_stage2_no_surprise_skip
from .files import (capture_metadata, complexity_mode, latest, next_path, read, require, runner_files,
                    save, stamp, timing, validate_command, workflow)


def init(root, args):
    specs = getattr(args, "source", [])
    require(args.db or specs, "init requires --db or --source")
    mode = complexity_mode(args.complexity_mode)
    report = workflow()
    require(report["version_check"] == "PASS", report["version_output"])
    require(not root.exists() or not any(root.iterdir()), "init needs an empty directory")
    if args.db:
        lineage.check_closed(args.db)
    for name in ["input", "gates/attempts", "logs/reviews", "logs/stakeholder",
                 *(f"stage{i}" for i in range(1, 6))]:
        (root / name).mkdir(parents=True)
    timing(root, "run_start")
    timing(root, "version_check")
    extra = {}
    primary = args.db
    if specs:
        extra["snapshots"] = lineage.freeze_sources(root, specs)
        if not primary:
            primary = root / next(iter(extra["snapshots"]["sources"].values()))["path"]
    hashes = {}
    for name, source in (("brief.md", args.brief), ("data.sqlite", primary)):
        dest = root / "input" / name
        if source is None:
            dest.touch(exist_ok=False)
        else:
            with source.open("rb") as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out)
        dest.chmod(0o444)
        hashes[name] = sha256_file(dest)
    if specs and args.db:
        sources = extra["snapshots"]["sources"]
        require("data" not in sources, "data reserved for --db")
        sources["data"] = dict(format="sqlite", path="input/data.sqlite", sha256=hashes["data.sqlite"])
    now = time.time_ns()
    start = save(root / "run_start.json", dict(**report, **extra, runner_files=runner_files(), simulation_mode=args.simulation, complexity_mode=mode,
                                              inputs=hashes, case_id=args.case_id, started_at=stamp(now),
                                              started_at_epoch_ns=now))
    timing(root, "start_sha256 " + sha256_file(start))
    return start


def capture(root, args, cmd):
    require(cmd, "supply a command after --")
    directory = root / "logs"
    if args.action == "review":
        directory /= "reviews"
        name = f"stage{args.stage}_{args.tool}"
    else:
        name = args.name
        require(re.fullmatch(r"[a-zA-Z0-9_-]+", name) and not re.search(r"_v\d+$", name), "invalid name")
    tool = args.tool
    if name == "track_b_codex":
        require(tool in (None, "codex"), "Track B requires codex")
        tool = "codex"
    if tool or name in ("claude", "codex"):
        validate_command(tool or name, cmd)
    meta = next_path(directory / (name + ".json"))
    require(not any(directory.glob(meta.stem + ".*")), "incomplete transcript already exists")
    prompt = args.prompt.read_bytes() if args.prompt else None
    if prompt is not None:
        save(meta.with_suffix(".prompt"), prompt)
    trace = meta.with_suffix(".strace")
    invocation = cmd
    if args.strace:
        require(not trace.exists(), "trace already exists")
        invocation = ["strace", "-f", "-tt", "-e", "trace=%file,%process,%network", "-o", str(trace), *cmd]
    start = time.time_ns()
    try:
        proc = subprocess.run(invocation, cwd=root, input=prompt, capture_output=True)
    except OSError as exc:
        proc = subprocess.CompletedProcess(cmd, 127, b"", str(exc).encode())
    end = time.time_ns()
    if trace.exists():
        trace.chmod(0o444)
    save(meta.with_suffix(".stdout"), proc.stdout)
    save(meta.with_suffix(".stderr"), proc.stderr)
    save(meta, dict(tool=tool or name, model=args.model, effort=args.effort,
                    prompt_sha256=sha256_bytes(prompt) if prompt is not None else None,
                    start=stamp(start), start_epoch_ns=start, end=stamp(end), exit_code=proc.returncode, cmd=cmd,
                    stdout_sha256=sha256_bytes(proc.stdout),
                    stdout=meta.with_suffix(".stdout").name, stderr=meta.with_suffix(".stderr").name,
                    strace=trace.name if trace.exists() else None))
    print(meta)
    return proc.returncode


def status(root):
    missing = []
    for name in ["run_start.json", "timings.log", "input/brief.md", "input/data.sqlite",
                 "logs/stakeholder/stage1.md", "logs/stakeholder/stage2.md",
                 *(f"stage{i}/lock.json" for i in range(1, 6)),
                 *(f"gates/stage{i}_gate.json" for i in range(1, 6))]:
        if not (root / name).is_file():
            missing.append(name)
    for stage in (3, 5):
        for suffix in ("json", "stdout", "stderr", "prompt"):
            pattern = f"logs/reviews/stage{stage}_*.{suffix}"
            if not any(root.glob(pattern)):
                missing.append(pattern)
    try:
        evidence.validate_run(root, 6)
    except ToolError:
        raise
    except Exception as exc:
        missing.append(str(exc))
    captures = []
    logs = root / "logs"
    for path in sorted(logs.rglob("*.json")):
        try:
            data = read(path)
            if capture_metadata(logs, path, data):
                captures.append(dict(path=str(path.relative_to(root)), tool=data["tool"], cmd=data["cmd"]))
        except (OSError, ValueError) as exc:
            missing.append(str(exc))
    mode = None
    try:
        mode = complexity_mode(read(root / "run_start.json").get("complexity_mode", "standard"))
    except (OSError, ValueError, AttributeError) as exc:
        missing.append(str(exc))
    if (root / "stage5/lock.json").exists() and not holds.registered(root):
        missing.append("missing or outdated hold registration, run register-holds")
    print(json.dumps(dict(mode=lock_mode.mode(root), missing=missing, complexity_mode=mode, captures=captures)))
    return int(bool(missing))


def parser():
    cli = argparse.ArgumentParser(prog="python3 -m gates.harness")
    commands = cli.add_subparsers(dest="action", required=True)
    commands.add_parser("plumbing")
    commands.add_parser("replay").add_argument("root", type=Path)
    for name in ("supersede", "dry-run", "outcomes", "mode-check", "commitments", "sensitivity", "fragility", "holds", "register-holds", "identity", "feasibility", "exec-brief", "signoff-brief", "stage2-skip",
                 "init", "signoff", "lineage", "catalog", "gate", "verify", "lock", "stakeholder", "review", "tool-run", "timing", "status"):
        p = commands.add_parser(name)
        p.add_argument("root", type=Path)
        if name == "supersede":
            p.add_argument("--stage", required=True, type=int, choices=range(1, 6))
            p.add_argument("--file", required=True)
            p.add_argument("--reason", required=True)
        if name == "dry-run":
            p.add_argument("--verdict-out", required=True, type=Path)
        if name == "mode-check":
            p.add_argument("--stage1-draft", action="store_true")
            p.add_argument("--spec", type=Path)
        if name == "commitments":
            p.add_argument("--domain", required=True)
            p.add_argument("--ledger", type=Path, default=commitments.LEDGER)
        if name in ("holds", "commitments"):
            p.add_argument("--new", action="store_true")
        if name == "identity":
            p.add_argument("--stage", required=True, type=int, choices=range(1, 6))
            p.add_argument("--builder-tool", required=True)
            p.add_argument("--builder-model", required=True)
            p.add_argument("--builder-session")
            p.add_argument("--builder-capture")
        if name == "exec-brief":
            p.add_argument("--stage", required=True, type=int, choices=(1, 2, 5))
        if name == "stage2-skip":
            p.add_argument("--reason", required=True)
        if name == "outcomes":
            p.add_argument("--db", type=Path, required=True)
            p.add_argument("--looks", type=Path, required=True)
            p.add_argument("--reason")
        if name == "lineage":
            group = p.add_mutually_exclusive_group()
            group.add_argument("--post-lock", action="store_true")
            group.add_argument("--supersede")
            p.add_argument("--reason")
        if name == "init":
            p.add_argument("--simulation", action="store_true")
            p.add_argument("--complexity-mode", choices=("standard", "complex"), default="standard")
            p.add_argument("--case-id", required=True)
            p.add_argument("--brief", type=Path)
            p.add_argument("--db", type=Path)
            p.add_argument("--source", action="append", default=[], metavar="ID=PATH")
        if name in ("gate", "verify", "lock", "stakeholder"):
            p.add_argument("stage", type=int, choices=(1, 2) if name == "stakeholder" else range(1, 6))
        if name in ("gate", "verify"):
            p.add_argument("--attempt")
        if name == "signoff":
            p.add_argument("--file", type=Path, required=True)
        if name == "lock":
            p.add_argument("--by", required=True)
            p.add_argument("--approval")
        if name == "stakeholder":
            p.add_argument("--file", type=Path, required=True)
        if name in ("review", "tool-run"):
            if name == "review":
                p.add_argument("--stage", required=True, type=int, choices=(3, 5))
            else:
                p.add_argument("--name", required=True)
            p.add_argument("--tool", choices=("claude", "codex"), required=name == "review")
            p.add_argument("--prompt", type=Path, required=name == "review")
            p.add_argument("--model")
            p.add_argument("--effort")
            p.add_argument("--strace", action="store_true")
        if name == "timing":
            p.add_argument("event")
    return cli


def dispatch(root, a, cmd):
    if a.action in ("gate", "verify", "lock"):
        start = read(root / "run_start.json")
        if str(start.get("workflow_version", "")).lower().startswith("v2") or "workflow_version" not in start:
            raise ValueError(f"legacy run requires recorded workflow_commit {start.get('workflow_commit')}")
    if a.action == "outcomes":
        from . import outcomes
        print(outcomes.collect(root, a.db, a.looks, a.reason))
    elif a.action == "supersede":
        from .history import archive
        print(archive(root, a.stage, a.file, a.reason))
    elif a.action == "dry-run":
        from gates import dryrun
        dryrun.run(root, a.verdict_out)
    elif a.action == "mode-check":
        from . import modes
        if a.stage1_draft or a.spec or not (root / "stage1/lock.json").exists():
            modes.draft_check(root, a.spec)
            print("Stage 1 draft checks passed")
            return 0
        evidence.validate_run(root, 3)
        modes.precheck(root)
        print("Mode design checks passed")
    elif a.action == "commitments":
        print(commitments.freeze(root, a.domain, a.ledger, a.new))
    elif a.action == "sensitivity":
        data = sensitivity.report(root)
        print(fragility.write_current(root / "stage3/sensitivity.json", data))
        require(not data["unexpected_transitions"], "SENS_UNEXPECTED_TRANSITION")
    elif a.action in ("fragility", "holds"):
        evidence.locked_snapshot(root, 4)
        print(holds.generate(root, a.new) if a.action == "holds" else
              fragility.write_current(root / "stage5/fragility.json", fragility.report(root)))
        if a.action == "holds":
            from .checks import latest_submission
            directory = root / "stage5"
            try:
                fragility.check_trace(root, latest(directory, "stage5_conclusion.md").read_text(),
                                      read(latest_submission(directory)),
                                      fragility.rule_action(fragility.report(root)))
            except (ValueError, OSError, TypeError, AttributeError, KeyError) as exc:
                print("Warning:", exc, file=sys.stderr)
    elif a.action == "register-holds":
        evidence.locked_snapshot(root, 5)
        print(holds.register(root))
    elif a.action == "identity":
        print(review_identity.emit(root, a))
    elif a.action == "feasibility":
        failures = feasibility.run(root)
        print(json.dumps(failures, separators=(",", ":")))
        return int(bool(failures))
    elif a.action == "exec-brief":
        print(executive_brief.executive_brief(root, a.stage))
    elif a.action == "signoff-brief":
        print(executive_brief.format_analyst_signoff_brief(root))
    elif a.action == "stage2-skip":
        print(record_stage2_no_surprise_skip(root, a.reason))
    elif a.action == "lineage":
        if a.supersede:
            print(lineage.supersede(root, a.supersede, a.reason))
            return 0
        require(a.reason is None, "--reason requires --supersede")
        if a.post_lock:
            report = lineage.verify_postlock(root)
            print(json.dumps(report))
            return int(bool(report["defects"]))
        lineage.validate_prelock(root)
        lineage.check_meaning_lock(root)
        print("PASS")
    elif a.action == "catalog":
        print(catalog.generate(root))
    elif a.action == "stakeholder":
        data = a.file.read_bytes()
        require(data.strip(), "empty stakeholder record")
        print(save(next_path(root / f"logs/stakeholder/stage{a.stage}.md"), data))
    elif a.action in ("review", "tool-run"):
        return capture(root, a, cmd)
    elif a.action == "gate":
        rec = evidence.gate(root, a.stage, a.attempt)
        print(json.dumps(rec))
        return {"PASS": 0, "FAIL": 1, "TOOL_ERROR": 2}[rec["verdict"]]
    elif a.action == "verify":
        rec = evidence.verify(root, latest(root / "gates", f"stage{a.stage}_gate.json"))
        require(a.attempt is None or rec["attempt_id"] == a.attempt, "wrong latest attempt")
        print(rec["verdict"], rec["attempt_id"], rec["mode"])
        return {"PASS": 0, "FAIL": 1, "TOOL_ERROR": 2}[rec["verdict"]]
    elif a.action == "signoff":
        print(evidence.signoff(root, a.file.read_text()))
    elif a.action == "lock":
        print(evidence.lock(root, a.stage, a.by, a.approval))
        if a.stage == 5:
            try:
                holds.register(root)
            except (OSError, ValueError) as exc:
                print(f"Lock saved, run harness register-holds {root}: {exc}", file=sys.stderr)
    elif a.action == "status":
        return status(root)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    split = argv.index("--") if "--" in argv else len(argv)
    a = parser().parse_args(argv[:split])
    if a.action == "plumbing":
        import unittest
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            "gates.tests.test_v31_plumbing", "gates.tests.test_v312_stress",
            "gates.tests.test_v312_procedure", "gates.tests.test_v312_review",
            "gates.tests.test_v312_rehearsal.Rehearsal.test_repair",
        ])
        return int(not unittest.TextTestRunner().run(suite).wasSuccessful())
    try:
        if a.action == "replay":  # Never lock or log in the original run. Sealed paths are refused before resolving.
            from . import replay
            return replay.run(a.root)
        root = a.root.resolve()
        if a.action == "init":
            print(init(root, a))
            return 0
        require(root.is_dir(), "missing run directory")
        for name in ("input", "logs", "logs/reviews", "logs/stakeholder", "gates", "gates/attempts",
                     "gates/provenance", "gates/holds", "gates/commitments", "gates/reviews", "gates/feasibility",
                     *(f"stage{i}" for i in range(1, 6))):
            require(not (root / name).is_symlink(), f"symlink in run: {name}")
        event = getattr(a, "event", a.action + (f"_{a.stage}" if hasattr(a, "stage") else ""))
        handle = os.open(root, os.O_RDONLY)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                return dispatch(root, a, argv[split+1:])
            finally:
                if a.action not in ("mode-check", "commitments", "verify", "status", "sensitivity", "exec-brief", "signoff-brief"):
                    timing(root, event)
        finally:
            os.close(handle)
    except ToolError as exc:
        print("TOOL_ERROR", "feasibility unavailable" if a.action == "feasibility" else exc, file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error, csv.Error, subprocess.SubprocessError) as exc:
        print("feasibility unavailable" if a.action == "feasibility" else str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
