"""Manual, notification-only monitoring of one registered Stage 5 hold."""
import argparse
import fcntl
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from gates import fragility, holds, monitor_watchdog as log, provenance
from gates.common import ToolError, sha256_bytes, sha256_file
from gates.harness import execution, isolation, tracks
from gates.harness.files import latest, next_path, read, ref, require, save
from gates.version import WORKFLOW_VERSION


def schema(path):
    with path.open("rb") as f:
        require(f.read(16) == b"SQLite format 3\0", "invalid SQLite header")
    with closing(sqlite3.connect(path.as_uri() + "?immutable=1&mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "SQLite quick_check failed")
        entries = {}
        for kind, name, sql in db.execute("SELECT type,name,sql FROM sqlite_schema WHERE type != 'trigger'"):
            if name.startswith("sqlite_"):
                continue
            entries[f"{kind} {name}"] = sql if kind in ("view", "index") else None
            if kind == "table":
                for col, typ, pk in db.execute("SELECT name,type,pk FROM pragma_table_xinfo(?)", (name,)):
                    entries[json.dumps([name, col])] = [typ, pk]
        return entries


def digest(entries):
    return sha256_bytes(json.dumps(entries, sort_keys=True).encode())


def frozen_copy(source, target):
    require(source.is_file(), "missing snapshot")
    before = execution.identity(source.stat())

    def check_sidecars():
        for suffix in ("-wal", "-journal"):
            side = Path(str(source) + suffix)
            require(not side.exists() or not side.stat().st_size, "nonempty SQLite sidecar")

    check_sidecars()
    target.parent.mkdir(parents=True)
    shutil.copyfile(source, target)
    target.chmod(0o444)
    value = sha256_file(target)
    check_sidecars()
    require(value == sha256_file(source) and before == execution.identity(source.stat()), "snapshot changed")
    return dict(path=str(source), sha256=value)


def checked(root, link):
    path = log.local(root, link["path"])
    require(sha256_file(path) == link["sha256"], f"changed {path}")
    return path


def evidence(root, track):
    lock_path = latest(root / "stage5", "lock.json")
    registry = latest(root / "gates", "stage5_lock.json")
    registration = latest(root / "gates/holds", "registered.json")
    lock = read(lock_path)
    decision = ref(root, lock_path)
    require(read(registry) == dict(mode=lock["mode"], **decision), "unregistered Stage 5 lock")
    receipt = read(checked(root, lock["receipt"]))
    require(lock["stage"] == 5 and receipt["verdict"] == "PASS" and receipt["inputs"] == lock["artifacts"]
            and receipt["mode"] == lock["mode"], "invalid Stage 5 receipt")
    checked(root, lock["signoff"])
    for item in lock["artifacts"]:
        checked(root, item)
    require(holds.registered(root), "invalid registration, use register-holds")
    reg = read(registration)
    stage4 = read(fragility.locked_path(root, lock, "stage4/lock.json"))
    gate = read(checked(root, stage4["receipt"]))
    prov = gate["stage4"]["provenance"]
    require(gate["verdict"] == prov["verdict"] == "PASS" and not prov["signals"], "invalid Stage 4 gate")
    links = [m for m in prov["manifests"] if Path(m["path"]).stem == track]
    require(len(links) == 1, "invalid track")
    manifest = read(checked(root, links[0]))
    require(manifest["track"] == track and manifest["verdict"] == "PASS" and not manifest["signals"]
            and manifest["mode"] == lock["mode"] and manifest["execution_id"] == gate["attempt_id"],
            "invalid locked manifest")
    brief, = [a for a in lock["artifacts"] if a["path"] == "input/brief.md"]
    pins = dict(brief_ref=dict(path=brief["path"], sha256=brief["sha256"]),
                locked_decision_ref=decision, registration_ref=ref(root, registration),
                registry_ref=ref(root, registry), hold_ref=reg["holds_ref"], metric_definition_ref=links[0],
                mode=lock["mode"], workflow_commit=manifest["workflow_commit"],
                run_workflow_version=manifest["workflow_version"])
    return pins, reg["holds"], manifest


def eligible(row):
    problems = []
    for field, values in (("status", ("active",)), ("provenance_status", ("verified_v3",)),
                          ("trip_condition", ("comparison_true", "comparison_false")),
                          ("operator", fragility.OPS)):
        if row[field] not in values:
            problems.append(f"{field}={row[field]}")
    for field in ("unit", "metric"):
        if not known(row[field]):
            problems.append("unknown " + field)
    if not fragility.numeric(row["threshold"]):
        problems.append("non-numeric threshold, review a comparison between inputs manually")
    return ", ".join(problems)


def known(value):
    return fragility.text(value) and value.strip().lower() != "unknown"


def metric(path, pointer):
    value = fragility.resolve(fragility.evidence_values(path), pointer)
    require(fragility.numeric(value), "metric must be a finite number")
    return value


def trips(row, value):
    comparison = fragility.matches(fragility.number(value), row["operator"], row["threshold"])
    return comparison == (row["trip_condition"] == "comparison_true")


def relative_figures(rule, pointer):
    """Margins and ratios for a metric the locked rule compares with another input."""
    figures = set()
    for c in fragility.comparisons(rule).values() if "branches" in rule else ():
        if pointer in (rule["inputs"][c[k]].get("pointer") for k in ("input", "compare_to")):
            if "margin" in c:
                figures.add(abs(fragility.number(c["margin"])))
            if "ratio" in c:  # A ratio of 0.9 can also be stated as 10% below.
                ratio = fragility.number(c["ratio"])
                figures.update((ratio, abs(ratio-1), abs(ratio-1)*100))
    return figures


def settings(options, row, output, declaration):
    data = dict(options)
    errors = [] if data.get("track", "track_a") in provenance.TRACKS else ["track"]
    required = {"metric_pointer", "unit", "source_id", "check_every_hours", "grace_hours",
                "starts_at", "freshness_hours", "consecutive_trips", "approval"}
    errors.extend(sorted(data.keys() - required - set(holds.UNRESOLVED) - {"track", "notification_destination"}))
    for key in holds.UNRESOLVED:
        value = data.setdefault(key, row[key])
        if not known(value) or known(row[key]) and value != row[key]:
            errors.append(key)
    if data["expiry"] != "none" and not holds.iso(data["expiry"]):
        errors.append("expiry")
    for key in ("source_id", "approval"):
        if not known(data.get(key)):
            errors.append(key)
    for key in ("check_every_hours", "grace_hours", "freshness_hours"):
        try:
            hours = data[key]
            require(fragility.numeric(hours) and hours >= 0 and
                    (timedelta(hours=hours) or key == "grace_hours"), key)
        except log.ERRORS:
            errors.append(key)
    if type(data.get("consecutive_trips")) is not int or data["consecutive_trips"] < 1:
        errors.append("consecutive_trips")
    try:
        log.instant(data["starts_at"])
    except log.ERRORS:
        errors.append("starts_at")
    if data.setdefault("notification_destination", "local_outbox") != "local_outbox":
        errors.append("notification_destination")
    pointer = data.get("metric_pointer")
    try:
        require(fragility.pointer_ok(pointer), "pointer")
        value = metric(output, pointer)
    except log.ERRORS:
        errors.append("metric_pointer")
    rule = declaration.get("rule", {})
    inputs = rule.get("inputs", {})
    if abs(fragility.number(row["threshold"])) in relative_figures(rule, pointer):
        errors.append("metric_pointer is compared with another input and the hold states that margin or ratio, "
                      "so point to a saved gap or review the hold manually")
    if data.get("unit") != row["unit"] or any(s.get("pointer") == pointer and s["unit"] != row["unit"]
                                             for s in inputs.values()):
        errors.append("unit")
    require(not errors, "missing, invalid or conflicting settings: " + ", ".join(sorted(set(errors))))
    return data, value


def setup(args):
    root, directory = args.run.resolve(), args.directory
    log.outside(directory, root)
    options = read(args.settings)
    track = options.setdefault("track", "track_a")
    # Collect all setting errors even when the requested track is invalid.
    pins, rows, manifest = evidence(root, track if track in provenance.TRACKS else "track_a")
    row = next((r for r in rows if r["hold_id"] == args.hold), None)
    if not row or eligible(row):
        raise ValueError("choose an eligible hold: " + " | ".join(
            r["hold_id"] + " " + (eligible(r) or "eligible") for r in rows))
    output = checked(root, manifest["invocations"]["live"]["output"])
    design = read(checked(root, manifest["stage3_lock"]))
    declaration = read(fragility.locked_path(root, design, "stage3/plausible_ranges.json"))
    data, value = settings(options, row, output, declaration)
    baseline = schema(root / "input/data.sqlite")
    cfg = dict(**pins, **data, schema_version=1, run=str(root), hold=row, hold_id=args.hold,
               expected_schema_sha256=digest(baseline), expected_schema=baseline, timezone="UTC",
               freshness_limit=data["freshness_hours"], missed_run_grace_period=data["grace_hours"],
               decision_status="UNSIGNED")
    if args.new:
        previous = log.config(directory)
        require(all(cfg[k] == previous[k] for k in ("mode", "hold_id"))
                and row["case_id"] == previous["hold"]["case_id"], "use a separate directory for a different hold")
    else:
        require(not any(directory.iterdir()), "use an empty directory or --new")
    link = log.publish(directory, next_path(directory / "config.json").name, cfg)
    print(json.dumps(dict(config_ref=link, mode=cfg["mode"], decision_status="UNSIGNED",
                          quote=row["source_ref"]["quote"], operator=row["operator"], threshold=row["threshold"],
                          condition=row["trip_condition"], value_at_lock=value, tripped_at_lock=trips(row, value),
                          **data), default=str))


def execute(directory, cfg, record, root, stage, manifest):
    record["reason"] = "isolation_unavailable"
    tools = isolation.canary(root)
    runtime, env = execution.runtime_identity(root, manifest["command"], tools)
    record["reason"] = "execution_failed"
    sources = {}
    for item in manifest["sources"]:
        name = item["path"]
        require(name.startswith("stage4/"), "invalid source path")
        source = log.local(root, name)
        target = log.local(stage, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        sources[name] = item["reviewed_sha256"]
    require(sources[manifest["entry"]["path"]] == manifest["entry"]["sha256"], "entry mismatch")
    save(stage / "input/brief.md", (root / "input/brief.md").read_bytes())
    checked(stage, cfg["brief_ref"])
    key = record["run_id"]
    bundle = log.local(directory, "gates/provenance/" + key)
    bundle.mkdir(parents=True)
    snap = record["snapshot_ref"]["sha256"]
    lock = manifest["stage3_lock"]
    m = dict(**log.labels(cfg), **runtime, tools=tools, execution_id=key, track=cfg["track"],
             workflow_version=WORKFLOW_VERSION, run_workflow_version=cfg["run_workflow_version"],
             metric_definition_ref=cfg["metric_definition_ref"], stage3_lock=lock,
             command=manifest["command"], entry=manifest["entry"], sources=manifest["sources"],
             snapshot=dict(path="input/data.sqlite", expected_sha256=snap, read_only=True), invocations={})
    timeout = tracks.track_timeout(read(root / "run_start.json"))
    _, error = execution.invoke(stage, bundle, m, "live", [stage / p for p in sources], None, None, timeout, env)
    inv = m["invocations"]["live"]
    output = log.local(directory, inv["output"]["path"])
    m["end_lock"] = ref(root, root / lock["path"])
    expected = dict(execution_id=key, mode=cfg["mode"], workflow_version=WORKFLOW_VERSION,
                    stage3_lock=lock, sources=sources, snapshot_sha256=snap, outputs={"live": sha256_file(output)})
    m["signals"] = provenance.evaluate(m, expected)
    reason = None
    if inv["timed_out"]:
        reason = "timed_out"
    elif inv["exit_code"] != 0 or error:
        reason = "execution_failed"
    elif m["signals"]:
        reason = m["signals"][0]["code"]
    m.update(verdict="FAIL" if reason else "PASS", error=error)
    record["manifest_ref"] = execution.store(bundle, "manifest.json", m)
    if reason:
        record["reason"] = reason
        raise ValueError(reason)
    record["reason"] = "metric_unavailable"
    return metric(output, cfg["metric_pointer"])


def observe(args, cfg, record, valid):
    directory, root = args.directory, Path(cfg["run"])
    record["reason"] = "run_unavailable"
    require(root.is_dir(), "run missing")
    record["reason"] = "locked_evidence_changed"
    for field in ("locked_decision_ref", "registration_ref", "registry_ref"):
        checked(root, cfg[field])
    for folder, name, field in (("stage5", "lock.json", "locked_decision_ref"),
                                ("gates/holds", "registered.json", "registration_ref")):
        if ref(root, latest(root / folder, name)) != cfg[field]:
            record["reason"] = "config_outdated"
            raise ValueError("use setup --new")
    pins, rows, manifest = evidence(root, cfg["track"])
    require(all(cfg[k] == v for k, v in pins.items()) and cfg["hold"] in rows, "changed pins")
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        target = stage / "input/data.sqlite"
        record["reason"] = "snapshot_invalid"
        record["snapshot_ref"] = frozen_copy(args.snapshot.resolve(), target)
        current = schema(target)
        record["schema_sha256"] = digest(current)
        record["reason"] = "as_of_invalid"
        stamp = log.instant(args.as_of)
        clock = log.now()
        require(stamp <= clock + timedelta(minutes=5), "future as-of")
        if clock - stamp > timedelta(hours=cfg["freshness_hours"]) or (
                valid and stamp < log.instant(valid[-1]["as_of"])):
            record.update(result="stale", reason="data_too_old")
            return None
        baseline = cfg["expected_schema"]
        require(digest(baseline) == cfg["expected_schema_sha256"], "invalid schema baseline")
        changes = [k for k in baseline if not k.startswith("index ") and
                   (k not in current or current[k] != baseline[k])]
        record["schema_note"] = sorted(current.keys() - baseline.keys())
        if changes:
            record.update(result="schema_change", reason="locked_schema_changed", schema_note=sorted(changes))
            return None
        value = execute(directory, cfg, record, root, stage, manifest)
        record["reason"] = "locked_evidence_changed"
        current_pins, _, _ = evidence(root, cfg["track"])
        require(current_pins == pins, "locked evidence changed during execution")
        return value


def history(directory, cfg):
    runs, alerts, ignored = log.records(directory, cfg, all_versions=True)
    valid = [r for r in runs if r["result"] in log.VALID]
    reset = None
    for key, item in alerts.items():
        item["status"] = "open"
        kind = item["result"]
        if kind in ("trip", "review_due"):
            path = log.local(directory, f"resolutions/{key}.json")
            if path.exists():
                try:
                    resolution = read(path)
                    require(resolution["alert_id"] == key, "wrong resolution")
                    when = log.instant(resolution["resolved_at"])
                    item["status"] = "resolved"
                    if kind == "trip" and (reset is None or when > reset):
                        reset = when
                except log.ERRORS:
                    ignored.append(str(path.relative_to(directory)))
        else:
            if kind == "missed_run":
                last = next((r for r in reversed(runs) if r["config_ref"] == item.get("config_ref")), None)
            else:
                last = valid[-1] if valid else None
            if last and log.instant(last["completed_at"]) > log.instant(item["created_at"]):
                item["status"] = "recovered"
    # A settings correction restarts persistence without reopening recovered alerts.
    runs = [r for r in runs if r["config_ref"] == cfg["config_ref"]]
    valid = [r for r in valid if r["config_ref"] == cfg["config_ref"]]
    distinct = set()
    for row in reversed(valid):
        if row["result"] == "normal" or reset and log.instant(row["completed_at"]) <= reset:
            break
        distinct.add(row["snapshot_ref"]["sha256"])
    return runs, valid, alerts, ignored, distinct


def notice(directory, cfg, alerts, record, kind):
    row = cfg["hold"]
    reason = record["reason"] if kind in log.FAILURES else kind
    for key, item in alerts.items():
        if kind == "trip" and item.get("review_request", {}).get("locked_decision_ref") != cfg["locked_decision_ref"]:
            continue
        if item["result"] != kind or item.get("reason") != reason:
            continue
        if kind == "review_due":
            if item.get("expiry") != cfg["expiry"] or item.get("locked_decision_ref") != cfg["locked_decision_ref"]:
                continue
        elif item["status"] != "open":
            continue
        return ref(directory, directory / f"alerts/{key}.json")
    detail = dict(reason=reason, run_id=record["run_id"])
    message = f'{kind} for {cfg["source_id"]}: {reason}'
    if kind == "trip":
        message = "Review or new request needed. The locked decision and hold are unchanged."
        detail["review_request"] = dict(quote=row["source_ref"]["quote"], metric=row["metric"], unit=row["unit"],
                                        required_response=cfg["required_response"], run_id=record["run_id"],
                                        locked_decision_ref=cfg["locked_decision_ref"], message=message,
                                        observed_value=record["observed_value"], observed_exact=record["observed_exact"],
                                        as_of=record["as_of"],
                                        operator=row["operator"], threshold=row["threshold"],
                                        trip_condition=row["trip_condition"], consecutive_trips=record["consecutive_trips"])
    if kind == "review_due":
        detail.update(expiry=cfg["expiry"], locked_decision_ref=cfg["locked_decision_ref"])
        message = f'Review due after {cfg["expiry"]}. Hold remains active.'
    return log.alert(directory, cfg, kind, message, **detail)


def check(args, cfg):
    directory = args.directory
    started = log.now()
    _, valid, alerts, _, distinct = history(directory, cfg)
    row = cfg["hold"]
    record = dict(**log.labels(cfg), run_id=uuid4().hex, scheduled_at=None, started_at=started.isoformat(),
                  snapshot_ref=None, schema_sha256=None, schema_note=[], manifest_ref=None, as_of=args.as_of,
                  observed_value=None, threshold=row["threshold"], consecutive_trips=len(distinct),
                  result="job_failed", reason="execution_failed", alert_ref=None)
    try:
        value = observe(args, cfg, record, valid)
        if value is not None:
            if trips(row, value):
                distinct.add(record["snapshot_ref"]["sha256"])
                result = "trip" if len(distinct) >= cfg["consecutive_trips"] else "trip_pending"
            else:
                distinct.clear()
                result = "normal"
            record.update(result=result, reason=None, consecutive_trips=len(distinct),
                          observed_value=value if isinstance(value, int) else float(value), observed_exact=str(value))
    except log.ERRORS + (ToolError, sqlite3.Error, ArithmeticError, RecursionError) as exc:
        record["detail"] = str(exc)
    result = record["result"]
    record["quality_status"] = "valid" if result in log.VALID else result
    if result in log.FAILURES + ("trip",):
        record["alert_ref"] = notice(directory, cfg, alerts, record, result)
    if cfg["expiry"] != "none" and started.date().isoformat() > cfg["expiry"]:
        record["expiry_ref"] = notice(directory, cfg, alerts, record, "review_due")
    record["completed_at"] = log.now().isoformat()
    log.publish(directory, f'runs/{record["run_id"]}.json', record)
    print(json.dumps(record))
    return 2 if result == "job_failed" else int(result not in ("normal", "trip_pending"))


def manage(args):
    directory = args.directory
    if args.action == "setup":
        setup(args)
        return 0
    cfg = log.config(directory)
    if args.action == "check":
        return check(args, cfg)
    runs, _, alerts, ignored, _ = history(directory, cfg)
    if args.action == "status":
        print(json.dumps(dict(**log.labels(cfg), last_result=runs[-1]["result"] if runs else None,
                              alerts={k: [a["result"], a["status"]] for k, a in alerts.items()},
                              ignored=ignored), sort_keys=True))
    else:
        item = alerts.get(args.alert_id)
        require(item and item["result"] in ("trip", "review_due") and item["status"] == "open",
                "choose an open review notice")
        note = args.note.read_text().strip()
        require(note, "resolution note required")
        log.publish(directory, f"resolutions/{args.alert_id}.json",
                    dict(**log.labels(cfg), alert_id=args.alert_id, note=note, resolved_at=log.now().isoformat()))
        print("Notice closed only. The locked decision and hold are unchanged.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    setup_cmd = commands.add_parser("setup")
    setup_cmd.add_argument("run", type=Path)
    setup_cmd.add_argument("--hold", required=True)
    setup_cmd.add_argument("--settings", type=Path, required=True)
    setup_cmd.add_argument("--dir", dest="directory", type=Path, required=True)
    setup_cmd.add_argument("--new", action="store_true")
    for action in ("status", "resolve", "check"):
        cmd = commands.add_parser(action)
        cmd.add_argument("directory", type=Path)
        if action == "check":
            cmd.add_argument("--snapshot", type=Path, required=True)
            cmd.add_argument("--as-of", required=True)
        if action == "resolve":
            cmd.add_argument("alert_id")
            cmd.add_argument("--note", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        args.directory = args.directory.resolve()
        if args.action == "setup":
            log.outside(args.directory, args.run.resolve())
            args.directory.mkdir(parents=True, exist_ok=True)
        fd = os.open(args.directory, os.O_DIRECTORY)
        try:
            if args.action != "status":
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return manage(args)
        finally:
            os.close(fd)
    except log.ERRORS + (sqlite3.Error,) as exc:
        print(f"monitor refused: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
