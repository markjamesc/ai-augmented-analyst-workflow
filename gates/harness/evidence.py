"""Verify the append-only evidence chain and bind each lock to a current PASS."""
import time

from gates.attempt import attempt_id_problem, attempt_id_shape_problem, new_attempt_id
from gates.common import sha256_file
from . import catalog
from .checks import stage_checks
from .files import (base, complexity_mode, files, latest, next_path, numbered, read, ref, require, runner_files,
                    save, stamp, version, versions, workflow)


def receipt(root, stage):
    return root / f"gates/stage{stage}_gate.json"


def attempt(root, aid):
    require(not attempt_id_shape_problem(aid) and "\n" not in aid, "invalid attempt id")
    return root / "gates/attempts" / f"{aid}.json"


def frozen(path):
    require(not path.is_symlink() and path.stat().st_mode & 0o7777 == 0o444, f"expected 0444: {path}")
    return read(path)


def outcome(root, path, rec):
    return dict(attempt_id=rec["attempt_id"], stage=rec["stage"], result=rec["verdict"],
                checked_at=rec["checked_at"], receipt_path=str(path.relative_to(root)),
                receipt_sha256=sha256_file(path))


def structural(root, path):
    rec = frozen(path)
    require(isinstance(rec, dict) and rec.get("emitted_by") == "gates.harness" and "checked_by" not in rec
            and rec["artifact_type"] == "stage_gate" and rec["runner_files"] == runner_files()
            and path == numbered(receipt(root, rec["stage"]), rec["receipt_version"]),
            f"unverified runner or path: {path}")
    require(frozen(attempt(root, rec["attempt_id"])) == outcome(root, path, rec),
            f"attempt mismatch: {path}")
    return rec


def history(root):
    seen = set()
    hashes = {}
    for stage in range(1, 6):
        first = receipt(root, stage)
        previous = None
        for i, p in enumerate(versions(first), 1):
            rec = structural(root, p)
            require(version(p) == i and rec.get("supersedes") == previous, f"broken chain: {p}")
            previous = ref(root, p)
            seen.add(attempt(root, rec["attempt_id"]))
            for item in rec["inputs"]:
                name = item["path"]
                if name not in hashes:
                    target = root / name
                    require(target.resolve().is_relative_to(root), "invalid input path")
                    hashes[name] = sha256_file(target)
                require(item["sha256"] == hashes[name], f"in-place overwrite: {name}")
    require(seen == set((root / "gates/attempts").glob("*.json")), "orphaned attempt")


def inputs(root, stage):
    paths = [root / "run_start.json", *files(root / "input")]
    for n in range(1, stage + 1):
        directory = root / f"stage{n}"
        paths.extend(p for p in files(directory) if base(p) != directory / "lock.json")
        if n < stage:
            paths.extend(versions(directory / "lock.json"))
            paths.extend(versions(receipt(root, n)))
        if n < 3:
            paths.extend((root / "logs/stakeholder").glob(f"stage{n}*.md"))
        if n == 4:
            paths.extend(p for p in files(root / "logs") if "track_b" in str(p.relative_to(root)).lower())
        if n in (3, 5):
            paths.extend(p for p in files(root / "logs/reviews") if p.name.startswith(f"stage{n}_"))
    return [dict(**ref(root, p), mtime_ns=p.stat().st_mtime_ns) for p in sorted(paths) if p.is_file()]


def current(root, stage):
    path = latest(root / "gates", f"stage{stage}_gate.json")
    rec = structural(root, path)
    require(rec["verdict"] == "PASS" and rec["inputs"] == inputs(root, stage),
            f"stage {stage} needs a current PASS")
    require(rec["stage"] == stage and rec["version_check"] == "PASS"
            and rec["case_id"] == read(root / "run_start.json")["case_id"]
            and rec["gate_started_epoch_ns"] <= rec["checked_at_epoch_ns"] <= time.time_ns(), "invalid PASS metadata")
    try:
        stage_checks(root, stage, rec["gate_started_epoch_ns"])
    except Exception as exc:
        raise ValueError(f"stage {stage} replay failed: {exc}") from exc
    require(rec["inputs"] == inputs(root, stage), "inputs changed during replay")
    return dict(**ref(root, path), attempt_id=rec["attempt_id"]), rec


def verify(root, path):
    rec = structural(root, path)
    validate_run(root, rec["stage"])
    require(path == versions(receipt(root, rec["stage"]))[-1], "not latest receipt")
    if rec["verdict"] == "PASS":
        current(root, rec["stage"])
    return rec


def validate_run(root, stage):
    require(workflow()["version_check"] == "PASS", "version check failed")
    integrity(root)
    history(root)
    prerequisites(root, stage)


def kind(stage):
    return "owner" if stage in (1, 2, 5) else "bot"


def locker(stage, by, approval):
    require(by.strip().lower() == kind(stage), f"stage {stage} requires --by {kind(stage)}")
    if kind(stage) == "owner":
        require(isinstance(approval, str) and approval.strip(), "missing owner approval")


def prerequisites(root, stage):
    for n in range(1, stage):
        gate, rec = current(root, n)
        directory = root / f"stage{n}"
        frozen(directory / "lock.json")
        path = latest(directory, "lock.json")
        lock = frozen(path)
        locker(n, lock["by"], lock["approval"])
        require(lock["stage"] == n and lock["lock_kind"] == kind(n) and lock["receipt"] == gate
                and lock["artifacts"] == rec["inputs"]
                and rec["checked_at_epoch_ns"] <= lock["locked_at_epoch_ns"] <= time.time_ns()
                and path.stat().st_mtime_ns >= (root / gate["path"]).stat().st_mtime_ns,
                f"stage {n} has no current post-gate lock")


def validate_locks(root):
    for stage in range(1, 6):
        first = root / f"stage{stage}/lock.json"
        registry = root / f"gates/stage{stage}_lock.json"
        locks = versions(first)
        require(len(locks) == len(versions(registry)), f"invalid or unregistered lock: stage{stage}/lock.json")
        seen = set()
        for index, path in enumerate(locks, 1):
            lock = frozen(path)
            message = f"invalid or unregistered lock: {path.relative_to(root)}"
            require(path == numbered(first, index) and isinstance(lock, dict) and set(lock) == {
                "stage", "by", "approval", "lock_kind", "locked_at", "locked_at_epoch_ns",
                "receipt", "artifacts"}, message)
            require(frozen(numbered(registry, index)) == ref(root, path), message)
            locker(stage, lock["by"], lock["approval"])
            aid = lock["receipt"]["attempt_id"]
            require(aid not in seen, message)
            seen.add(aid)
            target = root / frozen(attempt(root, aid))["receipt_path"]
            require(target in versions(receipt(root, stage)), message)
            rec = structural(root, target)
            ns = lock["locked_at_epoch_ns"]
            require(lock["stage"] == stage and lock["lock_kind"] == kind(stage)
                    and rec["verdict"] == "PASS" and rec["attempt_id"] == aid
                    and lock["receipt"] == dict(**ref(root, target), attempt_id=aid)
                    and lock["artifacts"] == rec["inputs"]
                    and type(ns) is int and rec["checked_at_epoch_ns"] <= ns <= time.time_ns()
                    and lock["locked_at"] == stamp(ns)
                    and path.stat().st_mtime_ns >= target.stat().st_mtime_ns, message)


def integrity(root):
    start = frozen(root / "run_start.json")
    complexity_mode(start.get("complexity_mode", "standard"))
    validate_locks(root)
    with (root / "timings.log").open() as log:
        require(log.readline().startswith("run_start ") and log.readline().startswith("version_check "),
                "missing run_start or version_check in timings.log")
    require(start["version_check"] == "PASS" and start["case_id"]
            and start["started_at_epoch_ns"] <= time.time_ns(), "missing passing run start")
    # Compare filesystem times to one another. Kernel file timestamps can
    # round down relative to time.time_ns() on the very same write.
    for p in files(root / "stage1"):
        require(p.stat().st_mtime_ns >= (root / "run_start.json").stat().st_mtime_ns,
                "Stage 1 predates run start")
    for name in ("brief.md", "data.sqlite"):
        p = root / "input" / name
        require(p.stat().st_mode & 0o777 == 0o444 and start["inputs"][name] == sha256_file(p),
                f"changed input: {name}")
    for p in files(root):
        require(not p.name.endswith((".tmp", "-wal", "-shm")), f"temporary or SQLite sidecar: {p}")


def lock(root, stage, by, approval):
    if kind(stage) == "bot" and by.strip().lower() == "parent":
        by = "bot"
    locker(stage, by, approval)
    validate_run(root, stage)
    gate, rec = current(root, stage)
    if stage <= 3 and approval is not None:
        catalog.validate(root, stage, approval=approval)
    first = root / f"stage{stage}/lock.json"
    if first.exists():
        old = frozen(versions(first)[-1])
        require(old["receipt"] != gate and old["artifacts"] != rec["inputs"], "already locked")
    now = time.time_ns()
    path = save(next_path(first), dict(stage=stage, by=by, approval=approval, lock_kind=kind(stage),
                                      locked_at=stamp(now), locked_at_epoch_ns=now,
                                      receipt=gate, artifacts=rec["inputs"]))
    save(numbered(root / f"gates/stage{stage}_lock.json", version(path)), ref(root, path))
    return path


def gate(root, stage, aid=None):
    if aid is None:
        aid = new_attempt_id(f"stage{stage}")
    record = attempt(root, aid)
    require(not attempt_id_problem(root, aid) and not record.exists(), "attempt id already used")
    first = receipt(root, stage)
    path = next_path(first)
    started = time.time_ns()
    checks = []
    rec = dict(artifact_type="stage_gate", emitted_by="gates.harness", stage=stage, case_id=None,
               gate_started_epoch_ns=started, receipt_version=version(path), attempt_id=aid, runner_files=runner_files(),
               verdict="PASS", inputs=[], checks=checks, version_check="TOOL_ERROR")
    if path != first:
        rec["supersedes"] = ref(root, versions(first)[-1])

    def check(label, fn):
        try:
            detail = fn()
            status = "PASS"
        except (ValueError, KeyError, TypeError, AttributeError, FileNotFoundError) as exc:
            status, detail = "FAIL", str(exc)
        except Exception as exc:
            status, detail = "TOOL_ERROR", str(exc)
        checks.append(dict(id=f"S{stage}-{len(checks)+1}", check=label, status=status, detail=detail or "ok"))
        if status == "TOOL_ERROR" or rec["verdict"] == "PASS":
            rec["verdict"] = status

    def start():
        rec.update(workflow())
        require(rec["version_check"] == "PASS", "version check failed")

    def snapshot():
        rec["inputs"] = inputs(root, stage)
        config = read(root / "run_start.json")
        rec["case_id"] = config["case_id"]
        rec["complexity_mode"] = complexity_mode(config.get("complexity_mode", "standard"))
        integrity(root)

    check("workflow version", start)
    check("run start and frozen inputs", snapshot)
    check("receipt and input history", lambda: history(root))
    if rec["verdict"] == "PASS":
        check("prior PASS and locks", lambda: prerequisites(root, stage))
    if stage not in (1, 2, 4) or rec["verdict"] == "PASS":
        check("stage artifacts and controls", lambda: stage_checks(root, stage, started))
    check("unchanged during gate", lambda: require(inputs(root, stage) == rec["inputs"], "inputs changed"))
    now = time.time_ns()
    rec.update(checked_at=stamp(now), checked_at_epoch_ns=now)
    save(path, rec)
    save(record, outcome(root, path, rec))
    return rec
