"""Post-lock, read-only feasibility. Only reason codes leave the scan."""
import re
import sqlite3
import time
from contextlib import ExitStack, closing
from decimal import Decimal, InvalidOperation

from gates.common import ToolError, sha256_file
from gates.fragility import OPS
from gates.lock_mode import SIM_LOCK
from gates import lineage
from gates.harness import catalog, checks
from gates.harness.files import latest, next_path, read, ref, require, save, versions


def quote(name):
    return '"' + name.replace('"', '""') + '"'


# A condition is data, never SQL. Only catalog names and literal values are accepted.
TERM = r"""([\w.]+)\s*(<=|>=|<>|!=|==|=|<|>)\s*('[^']*'|"[^"]*"|[-+]?\d+(?:\.\d+)?)"""
CONDITION = re.compile(rf"{TERM}(?:\s+and\s+{TERM})*", re.I)
SPELLINGS = {"=": "==", "<>": "!="}


def selects(value, op, literal):
    """Test one stored value. Missing or unreadable values never select a row."""
    if isinstance(literal, Decimal) and isinstance(value, (int, float)):
        return OPS[op](value, literal)
    stored = "" if value is None else str(value).strip()
    if stored.upper() in ("", "NA", "N/A"):
        return False
    if isinstance(literal, Decimal):
        try:
            stored = Decimal(stored)
        except InvalidOperation:
            return False
        if not stored.is_finite():
            return False
    return OPS[op](stored, literal)


def eligible_rows(schema, question):
    """Read `Across rows where field = value: fields` lines against the catalog."""
    tables = checks._schema_tables(schema)
    names = set().union(*tables.values())
    found = []
    for denominator, body in checks.field_populations(question):
        prefix = checks.ROWS_WHERE.match(denominator)
        if not prefix:
            continue
        text = denominator[prefix.end():]

        def valid(condition, detail):
            require(condition, f"FEASIBILITY_CONDITION_INVALID {text!r} {detail}")
        valid(CONDITION.fullmatch(text), "use field = value terms joined by and")
        terms = []
        for field, op, raw in re.findall(TERM, text, re.I):
            literal = raw[1:-1].strip() if raw[0] in "'\"" else Decimal(raw)
            op = SPELLINGS.get(op, op)
            valid(isinstance(literal, Decimal) or literal and op in ("==", "!="), "order comparisons need a number")
            owner, _, name = field.lower().rpartition(".")
            terms.append((owner, name, op, literal))
        used = {name for _, name, _, _ in terms}
        owners = [t for t in tables if used <= tables[t] and all(o in ("", t) for o, _, _, _ in terms)]
        # Keep the table with each field, because two tables can share a field name.
        # A name before a dot is a table, even when a column shares it.
        fields, covers = set(), set()
        for name in names:
            for match in re.finditer(rf"(?:(?<!\w)(\w+)\.)?(?<!\w){re.escape(name)}(?!\.?\w)", body, re.I):
                named = match[1] and match[1].lower()
                homes = {(t, name) for t in owners if name in tables[t] and named in (None, t)}
                valid(homes, "every field must share a table with the condition fields")
                fields.add(name)
                covers |= homes
        valid(fields, "names no catalog field to check")
        valid(not used & fields, "a field cannot select its own rows")
        found.append(dict(text=text, terms=terms, covers=covers, tests={t[1:] for t in terms},
                          selectors={(t, name) for t, _ in covers for name in used}))
    return found


def plan(schema, decision, question):
    """Decide which fields are scored over all rows and which within eligible rows."""
    tables = checks._schema_tables(schema)
    names = set().union(*tables.values())
    declared = dict(checks.declarations(decision))
    names.update(k.split(".")[-1] for k, table in declared.items() if not table)
    refs = {k: re.compile(rf"(?<!\w){re.escape(k)}(?!\w)", re.I) for k in names}
    scope = checks._missingness_scope(" ".join(declared), question, refs)
    groups = eligible_rows(schema, question)
    covered = set().union(*(g["covers"] for g in groups))
    conditional = {field for _, field in covered}

    def settled(group):
        """A selector needs its own check on every row this condition draws from."""
        return all(field in scope or field in conditional and (table, field) not in covered or any(
            (table, field) in g["covers"] and g["tests"] <= group["tests"] for g in done)
            for table, field in group["selectors"])
    waiting, done = list(groups), []
    while ready := [g for g in waiting if settled(g)]:
        done.extend(ready)
        waiting = [g for g in waiting if g not in ready]
    require(not waiting, "FEASIBILITY_CONDITION_INVALID check every condition field over all rows or on another "
            "line whose conditions are repeated here: " + "; ".join(g["text"] for g in waiting))
    checked = scope | conditional
    terms = {k: table for k, table in declared.items() if table or k.split(".")[-1] in checked}
    for field in checked:
        if not any(k.endswith("." + field) for k in declared):
            terms.setdefault(field, False)
    # A declaration for one table never stands in for the same field name in another.
    for table, field in sorted(covered.union(*(g["selectors"] for g in groups))):
        if terms.get(field) is not False:
            terms.setdefault(f"{table}.{field}", False)
    return tables, scope, groups, terms


def figures(literal):
    """Numbers a condition states. Quotes do not exempt them."""
    if isinstance(literal, Decimal):
        return [literal]
    found = map(checks._NUMBER.fullmatch, catalog.quantities(literal))
    return [Decimal(m[1].replace(",", "")) for m in found if m]


def check_populations(root):
    """Schema-only check before the Stage 2 lock. No row is read."""
    schema = read(latest(root / "stage2", "stage2_catalog.json", "stage2_profile.json"))
    question = latest(root / "stage2", "stage2_question.md", "stage2_framing.md").read_text()
    if not any(checks.ROWS_WHERE.match(d) for d, _ in checks.field_populations(question)):
        return
    _, _, groups, _ = plan(schema, checks.stage1_content(root / "stage1"), question)
    approved = {value for value, _ in checks.numeric_parameters(root)} | {Decimal(0), Decimal(1)}
    for group in groups:
        unsourced = [str(v) for _, _, _, literal in group["terms"] for v in figures(literal) if abs(v) not in approved]
        require(not unsourced, f"FEASIBILITY_CONDITION_UNSOURCED {', '.join(unsourced)} in {group['text']!r}. "
                "Use a number from the brief or a Stage 1 PARAM")


def count_gaps(db, table, fields, group=None):
    """Count rows and missing values, with one scan for all fields of a group."""
    missing = [f"sum({lineage.missing_sql(c)})" for c in map(quote, fields)]
    where = ""
    if group:
        terms = group["terms"]
        db.create_function("eligible_row", len(terms), lambda *values: all(
            selects(v, op, literal) for v, (_, _, op, literal) in zip(values, terms)), deterministic=True)
        where = f" WHERE eligible_row({', '.join(quote(name) for _, name, _, _ in terms)})"
    total, *gaps = db.execute(f"SELECT count(*), {', '.join(missing)} FROM {quote(table)}{where}").fetchone()
    return {field: (total, n) for field, n in zip(fields, gaps)}


def assess(db, schema, decision, question, *, sources=None):
    tables, scope, groups, terms = plan(schema, decision, question)
    require(terms, "no declared terms")
    # Keep physical tables separate even when two sources use the same name.
    relations = {}
    broken = set()
    for conn, metadata in sources or [(db, schema)]:
        broken.update((conn, row[0].lower()) for row in conn.execute("PRAGMA foreign_key_check"))
        for table, fields in checks._schema_tables(metadata).items():
            relations.setdefault(table, []).append((conn, fields))
    for g in groups:
        g["counts"] = {}
        for table in {owner for owner, _ in g["covers"]}:
            for conn, fields in relations[table]:
                targets = sorted(f for owner, f in g["covers"] if owner == table and f in fields)
                if targets and all(name in fields for _, name, _, _ in g["terms"]):
                    g["counts"][conn, table] = count_gaps(conn, table, targets, g)
            for owner, field in g["covers"]:
                if owner == table:
                    require(any(t == table and field in counts for (_, t), counts in g["counts"].items()),
                            "FEASIBILITY_CONDITION_INVALID fields must share a physical table")
    rows = []
    for term, is_table in sorted(terms.items()):
        owner, _, field = term.rpartition(".")
        targets = [term] if is_table else ([owner] if owner else [t for t in tables if field in tables[t]])
        failures = set()
        conditions = [g for g in groups if not is_table and any((t, field) in g["covers"] for t in targets)]
        if not targets:
            failures.add("field_absent")
        for table in targets:
            if table not in tables:
                failures.add("table_absent")
            elif not is_table and field not in tables[table]:
                failures.add("field_absent")
            for conn, fields in relations.get(table, []):
                if not is_table and field not in fields:
                    continue
                if (conn, table) in broken:
                    failures.add("join_integrity")
                if is_table:
                    if not conn.execute(f"SELECT 1 FROM {quote(table)} LIMIT 1").fetchone():
                        failures.add("table_unpopulated")
                    continue
                counts = [g["counts"][conn, table][field] for g in conditions
                          if field in g["counts"].get((conn, table), {})]
                if not counts or field in scope:
                    counts.append(count_gaps(conn, table, [field])[field])
                for total, gaps in counts:
                    if not total or gaps == total:
                        failures.add("field_unpopulated")
                    elif gaps * 10 >= total:
                        failures.add("field_incomplete")
        failure = next((f for f in ("table_absent", "field_absent", "table_unpopulated",
                                    "field_unpopulated", "join_integrity", "field_incomplete") if f in failures), None)
        level = "yes" if not failure else "partly" if failure == "field_incomplete" else "no"
        rows.append(dict(term=term, feasible=level, failure_type=failure))
        if conditions:
            rows[-1]["eligible_rows"] = [g["text"] for g in conditions]
    return rows


def compute(root, created):
    lock_path = latest(root / "stage2", "lock.json")
    lock = read(lock_path)
    require(type(created) is int and lock["locked_at_epoch_ns"] <= created, "invalid feasibility time")
    extra = {}
    unassigned = []
    if lineage.enabled(root):
        extra["lineage"], unassigned = lineage.verify_postlock(root, with_unassigned=True)
    snapshot = root / "input/data.sqlite"
    digest = read(root / "run_start.json")["inputs"]["data.sqlite"]
    require(sha256_file(snapshot) == digest, "snapshot changed")
    with snapshot.open("rb") as f:
        require(f.read(16) == b"SQLite format 3\0", "invalid snapshot")
    directory = root / "stage2"
    schema = read(latest(directory, "stage2_catalog.json", "stage2_profile.json"))
    question = latest(directory, "stage2_question.md", "stage2_framing.md").read_text()
    check_populations(root)
    decision = checks.stage1_content(root / "stage1")
    if "sources" in schema:
        snapshots = lineage.approved_snapshots(root)
        lineage.verify_snapshots(root, snapshots)
        try:
            with ExitStack() as stack:
                sources = [(stack.enter_context(closing(lineage.readonly(root / item["path"]))),
                            schema["sources"][name]) for name, item in snapshots.items()]
                rows = assess(None, schema, decision, question, sources=sources)
        finally:
            lineage.verify_snapshots(root, snapshots)
    else:
        with closing(lineage.readonly(snapshot)) as db:
            rows = assess(db, schema, decision, question)
    require(sha256_file(snapshot) == digest, "snapshot changed")
    rounds = versions(root / "logs/stakeholder/stage2.md")
    accepted = set()
    locks = versions(root / "stage2/lock.json")
    if len(locks) > 1 and lock["by"] in ("stakeholder", SIM_LOCK):
        old = read(locks[-2])
        if str(rounds[-1].relative_to(root)) not in {a["path"] for a in old["artifacts"]}:
            accepted = set(rounds[-1].read_text().splitlines())
    report = extra.get("lineage", {})
    reopen = []
    for row in report.get("terms", []):
        term = row["term_id"]
        for code in row["defects"]:
            if row["ruling"] != "partly" or f"FEASIBILITY_ACCEPT {term} {code}" not in accepted:
                reopen.append(dict(term=term, failure_type=code))
    for _, code in unassigned:
        reopen.append(dict(term="lineage", failure_type=code))
    for row in rows:
        if row["feasible"] == "partly":
            row["meaning_holds"] = f"FEASIBILITY_ACCEPT {row['term']} field_incomplete" in accepted
        if row["feasible"] != "yes" and not row.get("meaning_holds"):
            reopen.append({k: row[k] for k in ("term", "failure_type")})
    return dict(**extra, schema="v3/feasibility/1", emitted_by="gates.harness.reentry", stage2_lock=ref(root, lock_path),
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
