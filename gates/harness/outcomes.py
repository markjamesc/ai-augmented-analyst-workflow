"""Append-only experiment snapshots. Only the live sandbox sees the selected database."""
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from gates import experiment as exp, lineage
from gates.common import sha256_file, text
from .files import base, latest, read, ref, require, save, version, versions

PLAN = "experiment_design.json"


def plan(root):
    return read(latest(root / "stage3", PLAN))


def snapshot(root, d):
    if not d or not exp.active(d) or plan(root)["timing"] != "planned":
        return None
    path, record = history(root)
    require(record, "Freeze planned outcomes with harness outcomes")
    return dict(origin=str(path.relative_to(root)), expected_sha256=record["sha256"])


def history(root):
    parent = root / "outcomes"
    require(not parent.is_symlink(), "Invalid outcomes directory")
    path = prior = r = None
    previous = []
    for i in range(1, len(list(parent.glob("*"))) + 1):
        directory = parent / f"v{i}"
        path = directory / "outcomes.sqlite"
        receipt = directory / "receipt.json"
        require(not directory.is_symlink() and set(directory.iterdir()) == {path, receipt}
                and all(not f.is_symlink() and f.is_file() and f.stat().st_mode & 0o777 == 0o444
                        for f in (path, receipt)), "Invalid outcome freeze")
        r = read(receipt)
        locks = versions(root / "stage3/lock.json")
        eligible = [p for p in locks if read(p)["locked_at_epoch_ns"] <= r["at_ns"]]
        require(eligible, "Outcome freeze must follow a Stage 3 lock")
        lock = eligible[-1]
        require(r["lock"] == ref(root, lock) and r["sha256"] == sha256_file(path)
                and r["at_ns"] <= time.time_ns() and r["previous"] == prior, "Changed outcome freeze")
        if prior:
            require(text(r["reason"]) and r["looks"][:len(previous)] == previous, "Preserve earlier looks")
        require(exp.looks(dict(experiment_looks=r["looks"]))[-1].timestamp() <= r["at_ns"]/1e9, "Future look")
        prior, previous = ref(root, receipt), r["looks"]
    return path, r


def collect(root, db, looks, reason):
    from . import evidence, modes, tracks
    evidence.locked_snapshot(root, 3)
    require(exp.active(modes.declaration(root) or {}) and plan(root)["timing"] == "planned",
            "Lock a planned experiment first")
    path, prior = history(root)
    rows = read(looks)
    require(isinstance(rows, list), "Supply a list of looks")
    exp.looks(dict(experiment_looks=rows))
    i = 1
    previous = None
    if not prior:
        require(not any(tracks.live_paths(root / "stage4", "track_" + t) for t in "ab")
                and not versions(root / "gates/stage4_gate.json"),
                "Freeze outcomes before any live result or Stage 4 attempt")
    else:
        i += int(path.parent.name[1:])
        previous = ref(root, path.parent / "receipt.json")
        old = prior["looks"]
        require(text(reason) and rows[:len(old)] == old, "Supply a reason and preserve earlier looks")
        used = any(p.stat().st_mtime_ns >= prior["at_ns"] for t in "ab"
                   for p in tracks.live_paths(root / "stage4", "track_" + t))
        used |= any(read(p)["gate_started_epoch_ns"] >= prior["at_ns"]
                    for p in versions(root / "gates/stage4_gate.json"))
        if used and not any(r["purpose"] == "effect" for r in rows[len(old):]):
            rows.append(dict(purpose="effect", by="harness", at=datetime.now(timezone.utc).isoformat()))
    require(db.is_file() and all(not Path(str(db)+s).exists() for s in ("-wal", "-journal")),
            "Supply a closed, checkpointed SQLite snapshot")
    parent = root / "outcomes"
    parent.mkdir(exist_ok=True)
    dest = parent / f"v{i}"
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        target = Path(tmp) / "outcomes.sqlite"
        digest = sha256_file(db)
        shutil.copyfile(db, target)
        target.chmod(0o444)
        require(digest == sha256_file(target), "Snapshot changed during copy")
        with closing(sqlite3.connect(target.as_uri()+"?immutable=1&mode=ro", uri=True)) as conn:
            require(conn.execute("PRAGMA quick_check").fetchone() == ("ok",), "Invalid SQLite snapshot")
            assignments(conn, plan(root), dict(experiment_looks=rows))
        save(Path(tmp) / "receipt.json", dict(sha256=digest, at_ns=time.time_ns(), looks=rows,
             lock=ref(root, latest(root / "stage3", "lock.json")), previous=previous, reason=reason))
        Path(tmp).rename(dest)
    return dest / "receipt.json"


def completed(root, p):
    """Return the approved source that holds the assignments of an experiment that ran before init."""
    a = p["assignment"]
    columns = [a[k] for k in ("unit_column", "arm_column", "assigned_at_column")]
    if "filter" in a:
        columns.append(a["filter"]["column"])
    return lineage.holder(root, a["table"], columns)


def check_schema(conn, p):
    conn.execute("PRAGMA trusted_schema=OFF")
    require(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=? COLLATE NOCASE",
                         (p["assignment"]["table"],)).fetchone(), "Provide a physical assignment table")
    # Compile the actual query, including any filter, without inspecting assignments.
    conn.execute("EXPLAIN " + exp.assignment_query(p))


def assignments(conn, p, outputs):
    check_schema(conn, p)
    rows = conn.execute(exp.assignment_query(p)).fetchall()
    return exp.assignment_rows(p, outputs, rows)


def evaluate(root, d, builds, late):
    p = plan(root)
    path, receipt = history(root) if p["timing"] == "planned" else (completed(root, p), d["experiment"])
    outputs = dict(experiment_looks=receipt["looks"])
    times = exp.looks(outputs)
    with closing(sqlite3.connect(path.as_uri()+"?immutable=1&mode=ro", uri=True)) as conn:
        assigned = assignments(conn, p, outputs)
    locks = []
    for i, path in enumerate(versions(root / "stage3/lock.json")):
        lock = read(path)
        bound = {base(root / a["path"]): a["sha256"] for a in
                 sorted(lock["artifacts"], key=lambda a: version(root / a["path"]))}
        same = all(bound.get(root / "stage3" / name) == sha256_file(latest(root / "stage3", name))
                   for name in (PLAN, "modes.json"))
        locks.append((datetime.fromtimestamp(lock["locked_at_epoch_ns"]/1e9, timezone.utc), i, same and not late))
    states = []
    for tables in builds:
        require(all(type(r[k]) is int for r in tables[exp.SUMMARY]
                    for k in ("units_assigned", "units_excluded", "units_known")), "Use integer counts")
        summary, result = exp.layout(p, tables[exp.SUMMARY], tables[exp.RESULT])
        primary = result[p["primary_metric"]["id"], "all"]
        outputs["decision_inputs"] = dict.fromkeys(("ra", "rb"), primary)
        account = exp.account_rows(p, summary, assigned)
        states.append(exp.evaluate(p, account, result, times, locks, outputs))
    a, b = states
    if a != b:
        return dict(state="fallback", reasons=sorted(set(a["reasons"]+b["reasons"]+["builds_straddle_bar"])),
                    breaches=sorted(set(a["breaches"]+b["breaches"])))
    return a
