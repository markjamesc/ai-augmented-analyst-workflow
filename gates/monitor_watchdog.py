"""Independent completion check and shared append-only monitor records."""
import argparse
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from gates.common import sha256_bytes
from gates.harness.files import REPO, latest, read, ref, require

VALID = ("normal", "trip_pending", "trip")
FAILURES = ("stale", "schema_change", "job_failed")
ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError)


def now():
    return datetime.now(timezone.utc)


def instant(value):
    dt = datetime.fromisoformat(value)
    require(dt.tzinfo is not None, "timestamp needs a timezone")
    return dt.astimezone(timezone.utc)


def outside(directory, run):
    require(not directory.is_relative_to(run) and not directory.is_relative_to(REPO / "requests")
            and not any((p / "run_start.json").exists() for p in (directory, *directory.parents)),
            "use a separate monitor directory outside analytical runs and requests")


def local(directory, name):
    path = directory / name
    require(path.resolve() == path and path.is_relative_to(directory), "unsafe evidence path")
    return path


def publish(directory, name, record):
    """Link a complete file without ever replacing a previous record."""
    path = local(directory, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w") as tmp:
        json.dump(record, tmp, indent=2, allow_nan=False)
        tmp.write("\n")
        tmp.flush()
        os.fchmod(tmp.fileno(), 0o444)
        os.link(tmp.name, path)
    return ref(directory, path)


def config(directory):
    path = latest(directory, "config.json")
    cfg = read(path)
    outside(directory, Path(cfg["run"]))
    require(cfg["mode"] in ("REAL", "SIMULATED") and cfg["notification_destination"] == "local_outbox"
            and cfg["schema_version"] == 1 and cfg["hold_id"] == cfg["hold"]["hold_id"], "invalid config")
    require(type(cfg["consecutive_trips"]) is int and cfg["consecutive_trips"] > 0, "invalid persistence")
    instant(cfg["starts_at"])
    for key in ("check_every_hours", "grace_hours", "freshness_hours"):
        duration = timedelta(hours=cfg[key])
        require(type(cfg[key]) in (int, float) and duration >= timedelta()
                and (duration or key == "grace_hours"), key)
    cfg["config_ref"] = ref(directory, path)
    return cfg


def labels(cfg):
    return dict(mode=cfg["mode"], hold_id=cfg["hold_id"], decision_status="UNSIGNED",
                config_ref=cfg["config_ref"])


def alert(directory, cfg, result, message, alert_id=None, **detail):
    prefix = "SIMULATION " if cfg["mode"] == "SIMULATED" else ""
    key = alert_id or uuid4().hex
    item = dict(**labels(cfg), alert_id=key, result=result, created_at=now().isoformat(),
                message=prefix + "UNSIGNED " + message, owner=cfg["owner"], **detail)
    return publish(directory, f"alerts/{key}.json", item)


def records(directory, cfg, *, all_versions=False):
    """A completion is visible only after its referenced notice is durable."""
    runs, alerts, ignored = [], {}, []
    clock = now()
    for folder in ("alerts", "runs"):
        for path in local(directory, folder).glob("*.json"):
            try:
                row = read(local(directory, path.relative_to(directory)))
                require(row["decision_status"] == "UNSIGNED" and row["mode"] == cfg["mode"]
                        and row["hold_id"] == cfg["hold_id"], "identity")
                result = row["result"]
                if folder == "alerts":
                    require(result in FAILURES + ("trip", "missed_run", "review_due"), "alert type")
                    require(path.stem == row["alert_id"] and instant(row["created_at"]) <= clock, "alert")
                    if result == "trip":
                        require(row["review_request"]["run_id"] == row["run_id"], "missing review")
                    alerts[path.stem] = row
                    continue
                require(row["run_id"] == path.stem and result in VALID + FAILURES
                        and instant(row["started_at"]) <= instant(row["completed_at"]) <= clock, "completion")
                require(row["quality_status"] == ("valid" if result in VALID else result)
                        and type(row["consecutive_trips"]) is int and row["consecutive_trips"] >= 0,
                        "invalid completion")
                for link in (row["alert_ref"], row.get("expiry_ref")):
                    if link:
                        key = Path(link["path"]).stem
                        require(key in alerts and link == ref(directory, directory / f"alerts/{key}.json"), "notice")
                if result in FAILURES + ("trip",):
                    require(alerts[Path(row["alert_ref"]["path"]).stem]["result"] == result, "result")
                if result in VALID:
                    instant(row["as_of"])
                    require(type(row["observed_value"]) in (int, float)
                            and isinstance(row["snapshot_ref"]["sha256"], str), "value")
                else:
                    require(row["observed_value"] is None and row["reason"], "invalid failure")
                if row["config_ref"] == cfg["config_ref"] or all_versions:
                    runs.append(row)
            except ERRORS:
                ignored.append(str(path.relative_to(directory)))
    return sorted(runs, key=lambda r: instant(r["completed_at"])), alerts, sorted(ignored)


def check(directory):
    cfg = config(directory)
    runs, _, ignored = records(directory, cfg)
    start = due = instant(cfg["starts_at"])
    last = runs[-1] if runs else None
    if last and instant(last["completed_at"]) >= start:
        due = instant(last["completed_at"]) + timedelta(hours=cfg["check_every_hours"])
    clock = now()
    missed = clock > due + timedelta(hours=cfg["grace_hours"])
    item = dict(**labels(cfg), check_id=uuid4().hex, checked_at=clock.isoformat(), due=due.isoformat(),
                result="missed_run" if missed else "on_time", last_result=last and last["result"],
                ignored=ignored, alert_ref=None)
    if missed:
        # Numbered configs can have identical contents, so include the path and digest.
        identity = json.dumps([cfg["config_ref"], item["due"]], sort_keys=True)
        key = "missed-" + sha256_bytes(identity.encode())[:24]
        while True:
            path = local(directory, f"alerts/{key}.json")
            try:
                item["alert_ref"] = alert(directory, cfg, "missed_run", f"No completion for {due.isoformat()}",
                                          key, due=item["due"])
                break
            except FileExistsError:
                try:
                    existing = read(path)
                    require(existing["config_ref"] == cfg["config_ref"] and existing["due"] == item["due"]
                            and existing["result"] == "missed_run", "alert")
                    item["alert_ref"] = ref(directory, path)
                    break
                except ERRORS:
                    key += "-retry"
    publish(directory, f'watchdog/{item["check_id"]}.json', item)
    print(json.dumps(item))
    return int(missed)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    try:
        return check(parser.parse_args(argv).directory.resolve())
    except ERRORS as exc:
        print(f"watchdog unavailable: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
