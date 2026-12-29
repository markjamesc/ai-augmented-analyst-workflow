"""Post-lock, read-only feasibility. Only reason codes leave the scan."""
import re
import sqlite3
import time
from contextlib import closing

from gates.common import ToolError, sha256_file
from gates.lock_mode import SIM_LOCK
from gates.harness import checks
from gates.harness.files import latest, next_path, read, ref, require, save, versions


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def assess(db, schema, decision, question):
    tables = checks._schema_tables(schema)
    names = set().union(*tables.values())
    declared = dict(checks.declarations(decision))
    names.update(k.split(".")[-1] for k, table in declared.items() if not table)
    refs = {k: re.compile(rf"(?<!\w){re.escape(k)}(?!\w)", re.I) for k in names}
    scope = checks._missingness_scope(" ".join(declared), question, refs)
    terms = {k: table for k, table in declared.items() if table or k.split(".")[-1] in scope}
    for field in scope:
        if not any(k.endswith("." + field) for k in declared):
            terms.setdefault(field, False)
    require(terms, "no declared terms")
    broken = {row[0].lower() for row in db.execute("PRAGMA foreign_key_check")}
    rows = []
    for term, is_table in sorted(terms.items()):
        owner, _, field = term.rpartition(".")
        targets = [term] if is_table else ([owner] if owner else [t for t in tables if field in tables[t]])
        failures = set()
        if not targets:
            failures.add("field_absent")
        for table in targets:
            relation = quote(table)
            if table not in tables:
                failures.add("table_absent")
            elif is_table:
                if not db.execute(f"SELECT 1 FROM {relation} LIMIT 1").fetchone():
                    failures.add("table_unpopulated")
            elif field not in tables[table]:
                failures.add("field_absent")
            else:
                column = quote(field)
                missing = f"{column} IS NULL OR upper(trim({column}, ?)) IN ('', 'NA', 'N/A')"
                total, gaps = db.execute(f"SELECT count(*), sum({missing}) FROM {relation}",
                                         (" \t\n\r\v\f",)).fetchone()
                if not total or gaps == total:
                    failures.add("field_unpopulated")
                elif gaps * 10 >= total:
                    failures.add("field_incomplete")
            if table in broken:
                failures.add("join_integrity")
        failure = next((f for f in ("table_absent", "field_absent", "table_unpopulated",
                                    "field_unpopulated", "join_integrity", "field_incomplete") if f in failures), None)
        level = "yes" if not failure else "partly" if failure == "field_incomplete" else "no"
        rows.append(dict(term=term, feasible=level, failure_type=failure))
    return rows


def compute(root, created):
    lock_path = latest(root / "stage2", "lock.json")
    lock = read(lock_path)
    require(type(created) is int and lock["locked_at_epoch_ns"] <= created, "invalid feasibility time")
    snapshot = root / "input/data.sqlite"
    digest = read(root / "run_start.json")["inputs"]["data.sqlite"]
    require(sha256_file(snapshot) == digest, "snapshot changed")
    with snapshot.open("rb") as f:
        require(f.read(16) == b"SQLite format 3\0", "invalid snapshot")
    directory = root / "stage2"
    schema = read(latest(directory, "stage2_catalog.json", "stage2_profile.json"))
    question = latest(directory, "stage2_question.md", "stage2_framing.md").read_text()
    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = assess(db, schema, checks.stage1_content(root / "stage1"), question)
    require(sha256_file(snapshot) == digest, "snapshot changed")
    rounds = versions(root / "logs/stakeholder/stage2.md")
    accepted = set()
    locks = versions(root / "stage2/lock.json")
    if len(locks) > 1 and lock["by"] in ("stakeholder", SIM_LOCK):
        old = read(locks[-2])
        if str(rounds[-1].relative_to(root)) not in {a["path"] for a in old["artifacts"]}:
            accepted = set(rounds[-1].read_text().splitlines())
    reopen = []
    for row in rows:
        if row["feasible"] == "partly":
            row["meaning_holds"] = f"FEASIBILITY_ACCEPT {row['term']} field_incomplete" in accepted
        if row["feasible"] != "yes" and not row.get("meaning_holds"):
            reopen.append({k: row[k] for k in ("term", "failure_type")})
    return dict(schema="v3/feasibility/1", emitted_by="gates.harness.reentry", stage2_lock=ref(root, lock_path),
                snapshot_sha256=digest, terms=rows, result="REOPEN" if reopen else "PASS",
                created_epoch_ns=created), reopen


def run(root):
    from gates.harness import evidence
    evidence.validate_run(root, 3)
    record, reopen = compute(root, time.time_ns())
    save(next_path(root / "gates/feasibility/stage2.json"), record)
    return reopen


def validate(root, started):
    path = latest(root / "gates/feasibility", "stage2.json")
    require(path.stat().st_mtime_ns <= started, "late feasibility record")
    item = read(path)
    created = item["created_epoch_ns"]
    require(type(created) is int and created < started and item["result"] == "PASS"
            and item["stage2_lock"] == ref(root, latest(root / "stage2", "lock.json")),
            "stale or reopened feasibility")
    try:
        expected, _ = compute(root, created)
    except sqlite3.Error:
        raise ToolError("feasibility unavailable") from None
    require(item == expected, "invalid feasibility record")
