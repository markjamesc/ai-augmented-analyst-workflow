"""Verify the append-only evidence chain and bind each lock to a current PASS."""
import re
import time
from pathlib import Path

from gates import lineage, lock_mode, stage1_advisor, stakeholder
from gates.attempt import attempt_id_problem, attempt_id_shape_problem, new_attempt_id
from gates.common import ToolError, sha256_file
from gates import provenance, feasibility, review_identity
from gates.version import WORKFLOW_VERSION, SCHEMA_VERSIONS
from . import catalog
from .checks import execution_checks, catalog_root, stage2_skip, stage_checks
from .files import (base, complexity_mode, files, latest, next_path, numbered, read, ref, require, runner_files,
                    same_moment, save, stamp, version, versions, workflow)


def receipt(root, stage):
    return root / f"gates/stage{stage}_gate.json"


def attempt(root, aid):
    require(not attempt_id_shape_problem(aid) and "\n" not in aid, "invalid attempt id")
    return root / "gates/attempts" / f"{aid}.json"


def frozen(path):
    require(not path.is_symlink() and path.stat().st_mode & 0o7777 == 0o444, f"expected 0444: {path}")
    return read(path)


def outcome(root, path, rec):
    return dict(mode=rec["mode"], attempt_id=rec["attempt_id"], stage=rec["stage"], result=rec["verdict"],
                checked_at=rec["checked_at"], receipt_path=str(path.relative_to(root)),
                receipt_sha256=sha256_file(path))


def structural(root, path, recorded=None):
    """Check a receipt and its attempt record.

    Only replay passes recorded, the start record of an old run. Its runner files then replace the current ones."""
    rec = frozen(path)
    require(isinstance(rec, dict) and rec.get("emitted_by") == "gates.harness" and "checked_by" not in rec
            and rec["mode"] == lock_mode.mode(root) and rec["artifact_type"] == "stage_gate"
            and rec["runner_files"] == (runner_files() if recorded is None else recorded["runner_files"])
            and path == numbered(receipt(root, rec["stage"]), rec["receipt_version"]),
            f"unverified runner or path: {path}")
    require(frozen(attempt(root, rec["attempt_id"])) == outcome(root, path, rec),
            f"attempt mismatch: {path}")
    return rec


def execution_history(root, rec, recorded=None):
    result = rec["stage4"]
    prov = result["provenance"]
    refs = prov["manifests"]
    if rec["verdict"] == "PASS":
        require(result["parity"]["verdict"] == prov["verdict"] == "PASS" and len(refs) == 2,
                "Stage 4 requires passing parity and provenance")
    if not refs:
        return set()
    aid = rec["attempt_id"]
    directory = root / "gates/provenance" / aid
    require(len(refs) == 2 and not directory.is_symlink(), "invalid provenance directory")
    bound = {i["path"]: i["sha256"] for i in rec["inputs"]}
    paths = set()
    start = read(root / "run_start.json")
    expected = provenance.snapshot_expectations(root, start, bound)
    used = None
    for track, item in zip(provenance.TRACKS, refs):
        path = directory / (track + ".json")
        require(item == ref(root, path), "invalid manifest binding")
        m = provenance.load(path, expected, recorded and recorded["workflow_version"])
        require(("snapshots" in m) == bool(expected), "PROV_SNAPSHOT_MISMATCH")
        if expected and prov["verdict"] == "PASS":
            require(used is None or used == m["used_sources"], "PROV_SNAPSHOT_MISMATCH")
            used = m["used_sources"]
            if "origin" not in m["snapshot"]:
                require(m["snapshot"]["expected_sha256"] == start["inputs"]["data.sqlite"],
                        "PROV_SNAPSHOT_MISMATCH")
        require(m["execution_id"] == aid and m["mode"] == rec["mode"] and m["track"] == track
                and m["workflow_version"] == rec["workflow_version"] and m["case_id"] == rec["case_id"]
                and (prov["verdict"] != "PASS" or m["verdict"] == "PASS"), "PROV_LOCK_MISMATCH")
        paths.add(path)
        require(bound.get(item["path"]) == item["sha256"], "unbound provenance")
        for inv in m["invocations"].values():
            for key, code in (("output", "PROV_OUTPUT_MISMATCH"), ("trace", "PROV_TRACE_INCOMPLETE")):
                sibling = inv[key]
                target = root / sibling["path"]
                require(not target.is_symlink() and target.is_file() and target.stat().st_mode & 0o7777 == 0o444
                        and bound.get(sibling["path"]) == sibling["sha256"] == sha256_file(target), code)
                paths.add(target)
    require(paths == set(directory.iterdir()), "orphaned provenance file")
    return {directory}


def history(root, recorded=None):
    for name, stages in (("reviews", range(1, 6)), ("feasibility", [2]), ("commitments", [1])):
        directory = root / "gates" / name
        known = set()
        for n in stages:
            family = directory / f"stage{n}.json"
            for i, path in enumerate(versions(family), 1):
                require(path == numbered(family, i), "broken record chain")
                frozen(path)
                known.add(path)
        require(known == set(files(directory)), "unexpected evidence file")
    executions = set()
    seen = set()
    hashes = {}
    for stage in range(1, 6):
        first = receipt(root, stage)
        previous = None
        for i, p in enumerate(versions(first), 1):
            rec = structural(root, p, recorded)
            require(version(p) == i and rec.get("supersedes") == previous, f"broken chain: {p}")
            previous = ref(root, p)
            seen.add(attempt(root, rec["attempt_id"]))
            if stage == 4:
                executions.update(execution_history(root, rec, recorded))
            for item in rec["inputs"]:
                name = item["path"]
                if name not in hashes:
                    target = root / name
                    require(target.resolve().is_relative_to(root), "invalid input path")
                    if not target.exists() and re.fullmatch(r"stage[1-5]/[^/]+", name):
                        target = target.parent / "history" / target.name
                    hashes[name] = sha256_file(target)
                if item["sha256"] != hashes[name]:
                    if re.fullmatch(r"stage[1-5]/history/index.json", name):
                        previous_index = root / name
                        if any(sha256_file(p) == item["sha256"] for p in previous_index.parent.glob("index_v*.json")):
                            continue
                    code = ""
                    if name.startswith("stage4/"):
                        code = "PROV_OUTPUT_MISMATCH live replay" if "result" in name else "PROV_SOURCE_MISMATCH"
                    raise ValueError(f"in-place overwrite: {name} {code}")
    require(executions == set((root / "gates/provenance").glob("*")), "orphaned provenance")
    require(seen == set((root / "gates/attempts").glob("*.json")), "orphaned attempt")


def inputs(root, stage):
    # Recursive input and stage inventories bind every snapshot, original CSV
    # and lineage revision, including their mtimes, to each applicable PASS.
    paths = [root / "run_start.json", *files(root / "input")]
    paths.extend(versions(root / "gates/commitments/stage1.json"))
    for n in range(1, stage + 1):
        directory = root / f"stage{n}"
        paths.extend(p for p in files(directory, history=True) if base(p) != directory / "lock.json")
        for identity in versions(root / f"gates/reviews/stage{n}.json"):
            paths.append(identity)
            builder = read(identity).get("builder_capture_ref")
            if builder:
                meta = root / builder["path"]
                require(meta.parent == root / "logs" and meta.suffix == ".json", "invalid builder capture")
                paths.extend(meta.with_suffix(s) for s in (".json", ".prompt", ".stdout", ".stderr"))
        if n == 3:
            paths.extend(versions(root / "gates/feasibility/stage2.json"))
        if n < stage:
            paths.extend(versions(directory / "lock.json"))
            paths.extend(versions(receipt(root, n)))
        if n < 3:
            paths.extend((root / "logs/stakeholder").glob(f"stage{n}*.md"))
        if n == 4:
            paths.extend(files(root / "gates/provenance"))
            if versions(root / "stage3/experiment_design.json"):
                paths.extend(files(root / "outcomes"))

            paths.extend(p for p in files(root / "logs") if "track_b" in str(p.relative_to(root)).lower())
        if n in (3, 5):
            paths.extend(p for p in files(root / "logs/reviews") if p.name.startswith(f"stage{n}_"))
    return [dict(**ref(root, p), mtime_ns=p.stat().st_mtime_ns) for p in sorted(set(paths)) if p.is_file()]


def current(root, stage, approval=None):
    if stage >= 3 or (stage == 2 and approval is None):
        lineage.check_meaning_lock(root)
    path = latest(root / "gates", f"stage{stage}_gate.json")
    rec = structural(root, path)
    if stage == 4 and rec["verdict"] == "PASS":
        lock_ref = ref(root, latest(root / "stage3", "lock.json"))
        for item in rec["stage4"]["provenance"]["manifests"]:
            require(provenance.load(root / item["path"])["stage3_lock"] == lock_ref, "PROV_LOCK_MISMATCH")
    require(rec["verdict"] == "PASS" and rec["inputs"] == inputs(root, stage),
            f"stage {stage} needs a current PASS")
    require(rec["stage"] == stage and rec["version_check"] == "PASS"
            and rec["case_id"] == read(root / "run_start.json")["case_id"]
            and rec["gate_started_epoch_ns"] <= rec["checked_at_epoch_ns"] <= time.time_ns(), "invalid PASS metadata")
    if stage == 1 and approval is None:
        locks = versions(root / "stage1/lock.json")
        if locks:
            lock = frozen(locks[-1])
            if lock["receipt"]["attempt_id"] == rec["attempt_id"]:
                approval = lock["approval"]
    try:
        review_identity.validate(root, stage, rec["gate_started_epoch_ns"])
        if stage == 3:
            feasibility.validate(root, rec["gate_started_epoch_ns"])
        result = stage_checks(root, stage, rec["gate_started_epoch_ns"], approval,
                              aid=rec["attempt_id"], replay=True)
        if stage == 4:
            require(result == rec["stage4"] and all(row[1] == "PASS" for row in execution_checks(result)),
                    "Stage 4 parity or provenance replay failed")
    except ToolError:
        raise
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


def signoff_path(root, gate):
    return root / "gates" / f"signoff-{gate['attempt_id']}.json"


def signoff(root, words):
    validate_run(root, 5)
    gate, _ = current(root, 5)
    require(words.strip().lower().rstrip(".") == "signed off", "expected Analyst reply 'signed off'")
    return save(signoff_path(root, gate), dict(by="analyst", mode=lock_mode.mode(root), receipt=gate,
                                              reply=words, signed_at_epoch_ns=time.time_ns()))


def locker(root, stage, lock, rec):
    if stage == 2:
        paths = {item["path"] for item in rec["inputs"]}
        rounds = [p for p in versions(root / "logs/stakeholder/stage2.md") if str(p.relative_to(root)) in paths]
        if rounds and stage2_skip(rounds[-1].read_text()):
            require(lock["mode"] == lock_mode.mode(root) and lock["by"] == lock["lock_kind"] == "parent"
                    and lock["approval"] is None, "schema-only skip requires --by parent without approval")
            return
    signed = False
    if stage == 5:
        path = signoff_path(root, lock["receipt"])
        if path.is_file():
            item = frozen(path)
            signed = (item["by"] == "analyst" and item["receipt"] == lock["receipt"]
                      and item["mode"] == lock["mode"] and lock["signoff"] == ref(root, path)
                      and item["reply"].strip().lower().rstrip(".") == "signed off"
                      and rec["checked_at_epoch_ns"] < item["signed_at_epoch_ns"] < lock["locked_at_epoch_ns"])
    actor = lock_mode.check(root, stage, lock["by"], lock["mode"], lock["approval"], signed)
    require(lock["lock_kind"] == actor, "lock kind differs from locker")
    words = lock["approval"] or ""
    require(isinstance(words, str), "expected approval text")
    words = stage1_advisor.approval_words(words, lock["mode"])
    # Never let the Parent's lock word validate a missing or invalid reply.
    labelled = re.search(r"^\s*parent\s*:|[\r\n]\s*stakeholder\s*:", words, re.I | re.M)
    if labelled:
        pair = stage1_advisor.confirmation_pair(words)
        valid = stage1_advisor.final_confirmation(pair[1], pair[2], stage) if pair else False
        if valid is None:
            valid = (stage in (1, 2, 5) and actor == "stakeholder" and stakeholder.lock_question(pair[1], stage)
                     and (stakeholder.pair_answer(pair[2], stage)
                          or (stakeholder.plain_lock(pair[2], stage) and (stage == 1 or _stated_lock(pair[2])))))
        require(valid,
                "invalid Stakeholder confirmation pair. " + (stakeholder.RECAP_RETRY if stage == 1 else ""))
        words = pair[2]
    elif stage in (1, 2, 5):
        # A lock word only inside a question, such as "Lock Stage 1?" alone, is not an approval.
        # Stage 1 plain_lock also refuses a question for the simulated actor.
        require(stakeholder.plain_lock(words, stage) and (stage == 1 or actor != "stakeholder" or _stated_lock(words)),
                "missing explicit unconditional Stakeholder approval. " + (stakeholder.RECAP_RETRY if stage == 1 else ""))

    if stage == 1:
        # A historical receipt names all log versions present at that lock.
        paths = {item["path"] for item in rec["inputs"]}
        logs = [p for p in versions(root / "logs/stakeholder/stage1.md") if str(p.relative_to(root)) in paths]
        require(logs and stakeholder.lock_frame_matches(words, logs[-1].read_text()),
                "approval must name the chosen frame. " + stakeholder.RECAP_RETRY)


def _stated_lock(words):
    """True when a lock word occurs outside every question sentence."""
    parts = re.split(f"({stakeholder.SENTENCE_END_RE.pattern})", words)
    told = " ".join(s for s, end in zip(parts[0::2], parts[1::2] + [""]) if end != "?")
    return stakeholder.LOCK_RE.search(told) is not None


def prerequisites(root, stage):
    if stage >= 3:
        lineage.check_meaning_lock(root)
    for n in range(1, stage):
        gate, rec = current(root, n)
        directory = root / f"stage{n}"
        frozen(directory / "lock.json")
        path = latest(directory, "lock.json")
        lock = frozen(path)
        locker(root, n, lock, rec)
        require(lock["stage"] == n and lock["receipt"] == gate
                and lock["artifacts"] == rec["inputs"]
                and rec["checked_at_epoch_ns"] <= lock["locked_at_epoch_ns"] <= time.time_ns()
                and path.stat().st_mtime_ns >= (root / gate["path"]).stat().st_mtime_ns,
                f"stage {n} has no current post-gate lock")


def validate_locks(root, stages=range(1, 6), recorded=None):
    """Check every lock version of each stage. Only replay passes recorded, the start record of an old run."""
    for stage in stages:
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
                "receipt", "artifacts", "mode"} | ({"signoff"} if stage == 5 else set()), message)
            require(frozen(numbered(registry, index)) == dict(mode=lock["mode"], **ref(root, path)), message)
            aid = lock["receipt"]["attempt_id"]
            require(aid not in seen, message)
            seen.add(aid)
            target = root / frozen(attempt(root, aid))["receipt_path"]
            require(target in versions(receipt(root, stage)), message)
            rec = structural(root, target, recorded)
            locker(root, stage, lock, rec)
            ns = lock["locked_at_epoch_ns"]
            require(lock["stage"] == stage
                    and rec["verdict"] == "PASS" and rec["attempt_id"] == aid
                    and lock["receipt"] == dict(**ref(root, target), attempt_id=aid)
                    and lock["artifacts"] == rec["inputs"]
                    and type(ns) is int and rec["checked_at_epoch_ns"] <= ns <= time.time_ns()
                    and same_moment(lock["locked_at"], ns)
                    and path.stat().st_mtime_ns >= target.stat().st_mtime_ns, message)


def integrity(root):
    start = frozen(root / "run_start.json")
    require(start.get("runner_files") == runner_files(), f"run start runner mismatch, use recorded workflow_commit {start.get('workflow_commit')}")
    require(start.get("workflow_version") in (WORKFLOW_VERSION, "v3.1.2", "v3.1.1", "v3.1.0", "v3.0.0") and start.get("schema_versions") == SCHEMA_VERSIONS,
            "incompatible run evidence version")
    complexity_mode(start.get("complexity_mode", "standard"))
    validate_locks(root)
    with (root / "timings.log").open() as log:
        require(log.readline().startswith("run_start ") and log.readline().startswith("version_check "),
                "missing run_start or version_check in timings.log")
        require(log.readline().startswith("start_sha256 " + sha256_file(root / "run_start.json") + " "),
                "run start changed; use a new run to change mode")
    require(start["version_check"] == "PASS" and start["case_id"]
            and start["started_at_epoch_ns"] <= time.time_ns(), "missing passing run start")
    # Compare filesystem times to one another. Kernel file timestamps can
    # round down relative to time.time_ns() on the very same write.
    for p in files(root / "stage1"):
        require(p.stat().st_mtime_ns >= (root / "run_start.json").stat().st_mtime_ns,
                "Stage 1 predates run start")
    expected = {root / "input" / p for p in ("brief.md", "data.sqlite")}
    if "snapshots" in start:
        try:
            expected.update(lineage.verify_snapshots(root, lineage.approved_snapshots(root, start)))
        except ValueError as exc:
            raise ValueError(f"PROV_SNAPSHOT_MISMATCH: {exc}") from exc
    strays = sorted(str(p.relative_to(root)) for p in set(files(root / "input")) ^ expected)
    sidecar = any(name.endswith(("-wal", "-shm")) for name in strays)
    require(not strays, "undeclared input file: " + ", ".join(strays) + (
        ". A reader left SQLite sidecars. Close it, remove them and open the snapshot with immutable=1" if sidecar else ""))
    for name in ("brief.md", "data.sqlite"):
        p = root / "input" / name
        require(p.stat().st_mode & 0o777 == 0o444 and start["inputs"][name] == sha256_file(p),
                f"changed input: {name}")
    for p in files(root):
        require(not p.name.endswith((".tmp", "-wal", "-shm")), f"temporary or SQLite sidecar: {p}")


def locked_snapshot(root, stage):
    """Check pinned inputs and lock chain without executing either track."""
    integrity(root)
    history(root)
    path = latest(root / "gates", f"stage{stage}_gate.json")
    lock = frozen(latest(root / f"stage{stage}", "lock.json"))
    require(lock["receipt"]["path"] == str(path.relative_to(root))
            and lock["artifacts"] == inputs(root, stage), f"stage {stage} needs a current locked PASS")


def lock(root, stage, by, approval):
    by = by.strip()
    by = by.upper() if by.upper() == lock_mode.SIM_LOCK else by.lower()
    label = lock_mode.mode(root)
    if stage == 2 and by == "parent":
        lineage.check_meaning_lock(root)
    if stage != 5 and not (stage == 2 and by == "parent"):
        lock_mode.check(root, stage, by, label, approval)
    validate_run(root, stage)
    gate, rec = current(root, stage, approval)
    if stage <= 3 and approval is not None:
        catalog.validate(catalog_root(root, stage), stage, approval=approval)
    first = root / f"stage{stage}/lock.json"
    if first.exists():
        old = frozen(versions(first)[-1])
        require(old["receipt"] != gate and old["artifacts"] != rec["inputs"], "already locked")
    now = time.time_ns()
    item = dict(stage=stage, by=by, approval=approval, lock_kind=by, mode=label,
                locked_at=stamp(now), locked_at_epoch_ns=now,
                receipt=gate, artifacts=rec["inputs"])
    if stage == 5 and signoff_path(root, gate).is_file():
        item["signoff"] = ref(root, signoff_path(root, gate))
    locker(root, stage, item, rec)
    path = next_path(first)
    publish(root, path, item, "lock")
    return path


def gate(root, stage, aid=None):
    if aid is None:
        aid = new_attempt_id(f"stage{stage}")
    # A transient scratch file must never become an immutable receipt input.
    for n in range(1, stage + 1):
        require(not any(p.name.endswith(".tmp") for p in (root / f"stage{n}").rglob("*")),
                "temporary stage file: follow the recovery procedure before gating")
    record = attempt(root, aid)
    require(not attempt_id_problem(root, aid) and not record.exists(), "attempt id already used")
    if stage == 4:
        require(not (root / "gates/provenance" / aid).exists(), "execution id already used")
        execution = journal(root, kind="execution", aid=aid)
    first = receipt(root, stage)
    path = next_path(first)
    started = time.time_ns()
    checks = []
    rec = dict(mode=lock_mode.mode(root), artifact_type="stage_gate", emitted_by="gates.harness", stage=stage, case_id=None,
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
    if stage == 4:
        def execute():
            result = stage_checks(root, stage, started, aid=aid)
            rec["stage4"] = result
            # Preserve the pre-execution snapshot for all existing inputs.
            directory = root / "gates/provenance" / aid
            rec["inputs"].extend(dict(**ref(root, p), mtime_ns=p.stat().st_mtime_ns) for p in files(directory))
            rec["inputs"].sort(key=lambda i: Path(i["path"]))
        if rec["verdict"] == "PASS":
            check("stage artifacts and controls", execute)
        if "stage4" not in rec:
            status = "TOOL_ERROR" if rec["verdict"] == "TOOL_ERROR" else "NOT_RUN"
            rec["stage4"] = dict(parity=dict(verdict="NOT_RUN", detail="execution unavailable"),
                                 provenance=dict(verdict=status, signals=[], manifests=[]))
        for label, status, detail in execution_checks(rec["stage4"]):
            checks.append(dict(id=f"S4-{len(checks)+1}", check=label, status=status, detail=detail))
            if status != "PASS" and rec["verdict"] == "PASS":
                rec["verdict"] = "FAIL"
    elif stage not in (1, 2) or rec["verdict"] == "PASS":
        check("stage artifacts and controls", lambda: stage_checks(root, stage, started))
    check("review identity", lambda: review_identity.validate(root, stage, started))
    if stage == 3 and rec["verdict"] == "PASS":
        check("post-lock feasibility", lambda: feasibility.validate(root, started))
    check("unchanged during gate", lambda: require(inputs(root, stage) == rec["inputs"], "inputs changed"))
    now = time.time_ns()
    rec.update(checked_at=stamp(now), checked_at_epoch_ns=now)
    publish(root, path, rec, "gate")
    if stage == 4:
        execution.unlink()
    return rec


def pending(root):
    return list((root / "gates").glob(".pending-*"))


def journal(root, **item):
    import json
    from gates.common import sha256_bytes
    raw = json.dumps(item, allow_nan=False).encode()
    return save(root / "gates" / (".pending-" + sha256_bytes(raw)), raw)


def publish(root, path, item, kind):
    marker = journal(root, kind=kind, name=path.name, item=item)
    finish_pair(root, marker)


def finish_pair(root, marker):
    import json
    entry = frozen(marker)
    item = entry["item"]
    stage = item["stage"]
    require(type(stage) is int and 1 <= stage <= 5, "invalid pending stage")
    is_gate = entry["kind"] == "gate"
    first = receipt(root, stage) if is_gate else root / f"stage{stage}/lock.json"
    path = first.parent / entry["name"]
    require(path == numbered(first, version(path)) and
            path == (versions(first)[-1] if path.exists() else next_path(first)), "unexpected pending path")
    if not path.exists():
        save(path, item)
    require(frozen(path) == item and path.read_bytes() == (json.dumps(item, indent=2) + "\n").encode(),
            "changed pending evidence")
    if is_gate:
        sibling = attempt(root, item["attempt_id"])
        expected = outcome(root, path, item)
    else:
        sibling = numbered(root / f"gates/stage{stage}_lock.json", version(path))
        expected = dict(mode=item["mode"], **ref(root, path))
    if not sibling.exists():
        save(sibling, expected)
    require(frozen(sibling) == expected, "changed pending registration")
    if not is_gate:
        validate_locks(root, [stage])
    marker.unlink()


def resume(root):
    from .history import resume_archive
    markers = pending(root)
    for marker in markers:
        require(not marker.is_symlink() and marker.name == ".pending-" + sha256_file(marker),
                "damaged recovery journal")
    for marker in markers:
        entry = frozen(marker)
        if entry["kind"] in ("gate", "lock"):
            finish_pair(root, marker)
        elif entry["kind"] == "capture":
            from .__main__ import resume_capture
            resume_capture(root, entry)
            marker.unlink()
        else:
            require(entry["kind"] == "execution", "unknown pending operation")
    for marker in pending(root):
        aid = frozen(marker)["aid"]
        record = attempt(root, aid)
        bundle = root / "gates/provenance" / aid
        if record.exists():
            rec = structural(root, root / frozen(record)["receipt_path"])
            require(rec["attempt_id"] == aid and rec["stage"] == 4, "wrong execution")
            execution_history(root, rec)
        elif bundle.exists():
            require(not bundle.is_symlink() and not any(
                frozen(p)["attempt_id"] == aid for p in versions(receipt(root, 4))), "bound execution")
            bundle.rename(root / "gates" / ("interrupted-" + aid))
        marker.unlink()
    for stage in range(1, 6):
        resume_archive(root / f"stage{stage}")
    integrity(root)
    history(root)
