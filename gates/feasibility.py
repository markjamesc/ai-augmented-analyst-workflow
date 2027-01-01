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
from gates.harness.files import latest, next_path, read, ref, require, save, versions, v31


def quote(name):
    return '"' + name.replace('"', '""') + '"'


# A condition is data, never SQL. Only catalog names and literal values are accepted.
TERM = r"""([\w.]+)\s*(<=|>=|<>|!=|==|=|<|>)\s*('[^']*'|"[^"]*"|[-+]?\d+(?:\.\d+)?)"""
CONDITION = re.compile(rf"{TERM}(?:\s+and\s+{TERM})*", re.I)
SPELLINGS = {"=": "==", "<>": "!="}


def selects(value, op, literal):
    """Test one stored value. Missing or unreadable values never select a row."""
    if isinstance(literal, Decimal) and isinstance(value, float):
        if literal == literal.to_integral_value():
            return OPS[op](value, literal)
        return OPS[op](value, float(literal))  # A REAL column holds 0.1 as the nearest double, so round alike.
    if isinstance(literal, Decimal) and isinstance(value, int):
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
            terms.append((*checks.split_name(lineage.identifier(field), tables), op, literal))
        used = {name for _, name, _, _ in terms}
        owners = [t for t in tables if used <= tables[t] and all(o in ("", t) for o, _, _, _ in terms)]
        # Keep the table with each field, because two tables can share a field name.
        fields, covers = set(), set()
        for named, name, _ in checks.mentions(body, tables):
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
    """Decide which (table, field) pairs are scored over all rows and which within eligible rows."""
    tables = checks._schema_tables(schema)
    names = set().union(*tables.values())
    declared = dict(checks.declared_names(decision, tables))
    groups = eligible_rows(schema, question)
    covered = set().union(*(g["covers"] for g in groups))
    selectors = set().union(*(g["selectors"] for g in groups))
    scope = checks.missingness_scope(question, tables, declared, covered, selectors)

    def settled(group):
        """A selector needs its own check on every row this condition draws from."""
        return all(pair in scope or any(pair in g["covers"] and g["tests"] <= group["tests"] for g in done)
                   for pair in group["selectors"])
    waiting, done = list(groups), []
    while ready := [g for g in waiting if settled(g)]:
        done.extend(ready)
        waiting = [g for g in waiting if g not in ready]
    require(not waiting, "FEASIBILITY_CONDITION_INVALID check every condition field over all rows or on another "
            "line whose conditions are repeated here: " + "; ".join(g["text"] for g in waiting))
    checked = scope | covered
    terms = {}
    for name, is_table in declared.items():
        owner, field = checks.split_name(name, tables)
        absent = field not in (tables.get(owner, ()) if owner else names)
        if is_table or absent or any(f == field and owner in ("", t) for t, f in checked):
            terms[name] = is_table
    qualified = {field for owner, field in (checks.split_name(name, tables) for name in declared) if owner}
    for table, field in sorted(checked):
        if field not in qualified:
            terms.setdefault(field, False)
        # A declaration for one table never stands in for the same field name in another.
        if terms.get(field) is not False:
            terms.setdefault(f"{table}.{field}", False)
    return tables, scope, groups, terms


def figures(literal):
    """Numbers a condition states. Quotes do not exempt them."""
    if isinstance(literal, Decimal):
        return [literal]
    found = map(checks._NUMBER.fullmatch, catalog.quantities(literal))
    return [Decimal(m[1].replace(",", "")) for m in found if m]


def check_views(schema, text):
    """Refuse a question that uses a view SQLite cannot read. Without a use, such a view is harmless."""
    known = checks._schema_tables(schema)
    broken = {obj["name"] for item in (schema, *schema.get("sources", {}).values()) for obj in item.get("objects", [])
              if obj.get("unreadable") and lineage.identifier(obj["name"]) not in known}
    used = sorted(name for name in broken if re.search(rf"`{re.escape(name)}`|(?<!\w){re.escape(name)}\.\w", text, re.I))
    require(not used, "FEASIBILITY_VIEW_UNREADABLE " + ", ".join(used))


def check_populations(root):
    """Schema-only check before the Stage 2 lock. No row is read."""
    schema = read(latest(root / "stage2", "stage2_catalog.json", "stage2_profile.json"))
    question = latest(root / "stage2", "stage2_question.md", "stage2_framing.md").read_text()
    check_views(schema, checks.stage1_content(root / "stage1") + "\n" + question)
    if not any(checks.ROWS_WHERE.match(d) for d, _ in checks.field_populations(question)):
        return
    _, _, groups, _ = plan(schema, checks.stage1_content(root / "stage1"), question)
    approved = {value for value, _ in checks.numeric_parameters(root)} | {Decimal(0), Decimal(1)}
    for group in groups:
        unsourced = [str(v) for _, _, _, literal in group["terms"] for v in figures(literal) if abs(v) not in approved]
        require(not unsourced, f"FEASIBILITY_CONDITION_UNSOURCED {', '.join(unsourced)} in {group['text']!r}. "
                "Use a number from the brief or a Stage 1 PARAM")
    # A row is picked by its condition fields, so they are filled whether or not its readings arrived.
    vouching = {(lineage.identifier(n["table"]), lineage.identifier(n["reported_with"])) for n in (lineage.current(root) or {}).get("nodes", [])
                if "reported_with" in n}
    chosen = sorted({field for g in groups for table, field in g["selectors"] & vouching})
    require(not chosen, "FEASIBILITY_CONDITION_INVALID lineage reported_with needs a reading, not a condition field: "
            + ", ".join(chosen))


PERIODS = ("analysis_period", "period", "bucket", "year_month", "month", "quarter", "season", "week", "year")


def period_column(columns):
    """Name a column that holds analysis periods. Dates and timestamps say when a reading was taken,
    so they count as periods only when declared."""
    names = {lineage.identifier(c): c for c in sorted(columns)}
    return next((names[c] for c in PERIODS if c in names),
                next((names[c] for c in names if c.endswith("_period")), None))


def names_period(column):
    return any(f"_{column.lower()}".endswith("_" + grain) for grain in PERIODS)


def dated(clock, where=""):
    """Keep rows that name a period. A row without one must not form a group of its own."""
    return where + (" AND " if where else " WHERE ") + "NOT " + lineage.missing_sql(quote(clock))


def repeats(db, table_sql, clock, where=""):
    """Periods hold two or more rows on average. In a column of single readings one gap would condemn its own period."""
    rows, periods = db.execute(f"SELECT count(*), count(DISTINCT {quote(clock)}) "
                               f"FROM {table_sql}{dated(clock, where)}").fetchone()
    return periods > 0 and rows >= 2 * periods


def analysis_periods(db, table_sql, columns, declared=(), where=""):
    """Name the columns whose periods are tested. A declared clock comes first, but only when its values repeat."""
    known = {lineage.identifier(c) for c in columns}
    found = [c for c in declared if c and lineage.identifier(c) in known and repeats(db, table_sql, c, where)]
    return found or [c for c in (period_column(columns),) if c]


SPILLOVER = Decimal("0.05")  # A period below this share of the average period's rows is a stray, not a period.


def judged(periods):
    """Keep the (rows, gaps) periods that hold enough rows to judge alone.

    A few rows can spill past the edge of the analysis, such as a flight that lands after the last month.
    Their gaps count in the overall test, but a single row or a sliver is no period."""
    average = Decimal(sum(rows for rows, _ in periods)) / max(len(periods), 1)
    return [(rows, gaps) for rows, gaps in periods if average >= 2 and rows > 1 and rows >= SPILLOVER * average]


def majority_missing(db, table_sql, field, clock=None, where="", reported_with=None):
    """Test overall missingness, or each period of a clock that repeats. Exactly half is allowed."""
    query = f"SELECT count(*), sum({lineage.gap_sql(field, reported_with)}) FROM {table_sql}"
    if clock:
        periods = judged(db.execute(f"{query}{dated(clock, where)} GROUP BY {quote(clock)}").fetchall())
    else:
        periods = db.execute(query + where).fetchall()
    return any(rows and 2 * gaps > rows for rows, gaps in periods)


def eligible_where(db, group):
    """Register a population's row test on this connection and return its WHERE clause.

    Finish every scan of one population before asking for the next. They share a function name."""
    if not group:
        return ""
    terms = group["terms"]
    db.create_function("eligible_row", len(terms), lambda *values: all(
        selects(v, op, literal) for v, (_, _, op, literal) in zip(values, terms)), deterministic=True)
    return f" WHERE eligible_row({', '.join(quote(name) for _, name, _, _ in terms)})"


def count_gaps(db, table, fields, group=None, clocks=None, reported_with=None):
    """Count rows, missing values and blanks, with one scan for all fields of a group.

    A blank that lineage declares to mean absent is missing only when the row's companion reading is blank too."""
    reported_with = reported_with or {}
    sums = [f"sum({sql})" for f in fields for sql in (lineage.gap_sql(f, reported_with.get((table, f))),
                                                      lineage.missing_sql(quote(f)))]
    where = eligible_where(db, group)
    total, *found = db.execute(f"SELECT count(*), {', '.join(sums)} FROM {quote(table)}{where}").fetchone()
    periods = clocks(where) if clocks and any(found[::2]) else []
    return {field: (total, gaps, blanks, bool(gaps) and any(
                majority_missing(db, quote(table), field, clock, where, reported_with.get((table, field)))
                for clock in periods))
            for field, gaps, blanks in zip(fields, found[::2], found[1::2])}


def orphaned(db, tables):
    """Name the tables whose rows break a declared foreign key.

    SQLite stops with an error when the parent key has no unique index, which many exports lose. The values still
    settle it. Every key must be unique in the parent, and every reference must be found there."""
    def broken(table):
        keys = {}
        for number, _, parent, child, target, *_ in db.execute(f"PRAGMA foreign_key_list({quote(table)})"):
            keys.setdefault((number, parent), []).append((child, target))
        for (_, parent), pairs in keys.items():
            info = list(db.execute(f"PRAGMA table_xinfo({quote(parent)})"))
            columns = {lineage.identifier(row[1]) for row in info}
            # A different key on the same table may still reference a valid implicit primary key.
            if all(target is None for _, target in pairs):
                primary = [row[1] for row in sorted(info, key=lambda row: row[5]) if row[5]]
                if len(primary) == len(pairs):
                    pairs = [(child, key) for (child, _), key in zip(pairs, primary)]
            used = " AND ".join(f"c.{quote(child)} IS NOT NULL" for child, _ in pairs)
            references = f"SELECT 1 FROM {quote(table)} AS c WHERE {used}"
            if all(target and lineage.identifier(target) in columns for _, target in pairs):
                theirs = ", ".join(quote(target) for _, target in pairs)
                held = " AND ".join(f"{quote(target)} IS NOT NULL" for _, target in pairs)
                found = f"SELECT {theirs} FROM {quote(parent)} WHERE {held}"
                if db.execute(f"{found} GROUP BY {theirs} HAVING count(*) > 1 LIMIT 1").fetchone():
                    return True
                # SQLite applies the parent's collation and affinity. Unary plus removes the child's affinity.
                match = " AND ".join(f"p.{quote(target)} = +c.{quote(child)}" for child, target in pairs)
                references = (f"SELECT 1 FROM {quote(table)} AS c LEFT JOIN {quote(parent)} AS p ON {match} "
                              f"WHERE {used} AND p.{quote(pairs[0][1])} IS NULL")
            if db.execute(references + " LIMIT 1").fetchone():
                return True
        return False

    for table in tables:
        try:
            failed = db.execute(f"PRAGMA foreign_key_check({quote(table)})").fetchone()
        except sqlite3.OperationalError as exc:
            if "foreign key mismatch" not in str(exc):
                raise
            failed = broken(table)
        if failed:
            yield table


def assess(db, schema, decision, question, *, sources=None, majority=False, graph=None):
    """Score each term. Sources are (connection, catalog, source ID). The graph supplies declared periods and blanks."""
    tables, scope, groups, terms = plan(schema, decision, question)
    require(terms, "no declared terms")
    # Keep physical tables separate even when two sources use the same name.
    relations = {}
    broken = set()
    for conn, metadata, *source in sources or [(db, schema)]:
        broken.update((conn, table) for table in orphaned(conn, checks._schema_tables(metadata)))
        clocks, reported_with = lineage.field_rules(graph, *source)
        for table, fields in checks._schema_tables(metadata).items():
            relations.setdefault(table, []).append((conn, fields, clocks(table), reported_with))

    def counted(relation, table, names, group=None):
        conn, fields, declared, reported_with = relation

        def periods(where):
            return analysis_periods(conn, quote(table), fields, declared, where)
        return count_gaps(conn, table, names, group, periods if majority else None, reported_with)
    for g in groups:
        g["counts"] = {}
        for table in {owner for owner, _ in g["covers"]}:
            for relation in relations[table]:
                conn, fields = relation[:2]
                targets = sorted(f for owner, f in g["covers"] if owner == table and f in fields)
                if targets and all(name in fields for _, name, _, _ in g["terms"]):
                    g["counts"][conn, table] = counted(relation, table, targets, g)
            for owner, field in g["covers"]:
                if owner == table:
                    require(any(t == table and field in counts for (_, t), counts in g["counts"].items()),
                            "FEASIBILITY_CONDITION_INVALID fields must share a physical table")
    checked = scope.union(*(g["covers"] for g in groups))
    rows = []
    for term, is_table in sorted(terms.items()):
        owner, field = checks.split_name(term, tables)
        targets = [term] if is_table else [owner] if owner else sorted(t for t, f in checked if f == field)
        failures, companions = set(), set()
        conditions = [g for g in groups if not is_table and any((t, field) in g["covers"] for t in targets)]
        if not targets:
            failures.add("field_absent")
        for table in targets:
            if table not in tables:
                failures.add("table_absent")
            elif not is_table and field not in tables[table]:
                failures.add("field_absent")
            for relation in relations.get(table, []):
                conn, fields, _, reported_with = relation
                if not is_table and field not in fields:
                    continue
                if (conn, table) in broken:
                    failures.add("join_integrity")
                if is_table:
                    if not conn.execute(f"SELECT 1 FROM {quote(table)} LIMIT 1").fetchone():
                        failures.add("table_unpopulated")
                    continue
                companions.update({reported_with.get((table, field))} - {None})
                counts = [g["counts"][conn, table][field] for g in conditions
                          if field in g["counts"].get((conn, table), {})]
                if not counts or (table, field) in scope:
                    counts.append(counted(relation, table, [field])[field])
                for total, gaps, blanks, period_gap in counts:
                    if majority and total and (2 * gaps > total or period_gap):
                        failures.add("field_majority_missing")
                    elif not total or blanks == total:  # A field that is never filled shows nothing, whatever a blank means.
                        failures.add("field_unpopulated")
                    elif gaps * 10 >= total:
                        failures.add("field_incomplete")
        failure = next((f for f in ("table_absent", "field_absent", "table_unpopulated",
                                    "field_majority_missing", "field_unpopulated", "join_integrity", "field_incomplete") if f in failures), None)
        level = "yes" if not failure else "partly" if failure == "field_incomplete" else "no"
        rows.append(dict(term=term, feasible=level, failure_type=failure))
        if conditions:
            rows[-1]["eligible_rows"] = [g["text"] for g in conditions]
        if companions:  # Show that some blanks were not counted, and which column vouched for them.
            rows[-1]["blanks_reported_with"] = sorted(companions)
    return rows


def assess_snapshot(root):
    """Use the same frozen inputs and population rules for practice and locked runs."""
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
    rules = dict(majority=v31(root), graph=lineage.current(root))
    if "sources" in schema:
        snapshots = lineage.approved_snapshots(root)
        lineage.verify_snapshots(root, snapshots)
        try:
            with ExitStack() as stack:
                sources = [(stack.enter_context(closing(lineage.readonly(root / item["path"]))),
                            schema["sources"][name], name) for name, item in snapshots.items()]
                rows = assess(None, schema, decision, question, sources=sources, **rules)
        finally:
            lineage.verify_snapshots(root, snapshots)
    else:
        with closing(lineage.readonly(snapshot)) as db:
            rows = assess(db, schema, decision, question, **rules)
    require(sha256_file(snapshot) == digest, "snapshot changed")
    return rows, digest


def disposition(root, lock, report, unassigned, rows):
    """List what must reopen after applying the limits the Stakeholder accepted for this lock."""
    rounds = versions(root / "logs/stakeholder/stage2.md")
    accepted = set()
    locks = versions(root / "stage2/lock.json")
    if rounds and lock["by"] in ("stakeholder", SIM_LOCK):
        prior = read(locks[-2])["artifacts"] if len(locks) > 1 else []
        if str(rounds[-1].relative_to(root)) not in {a["path"] for a in prior}:
            accepted = set(rounds[-1].read_text().splitlines())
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
    return reopen


def compute(root, created):
    lock_path = latest(root / "stage2", "lock.json")
    lock = read(lock_path)
    require(type(created) is int and lock["locked_at_epoch_ns"] <= created, "invalid feasibility time")
    extra = {}
    unassigned = []
    if lineage.enabled(root):
        extra["lineage"], unassigned = lineage.verify_postlock(root, with_unassigned=True)
    rows, digest = assess_snapshot(root)
    reopen = disposition(root, lock, extra.get("lineage", {}), unassigned, rows)
    return dict(**extra, schema="v3/feasibility/1", emitted_by="gates.harness.reentry", stage2_lock=ref(root, lock_path),
                snapshot_sha256=digest, terms=rows, result="REOPEN" if reopen else "PASS",
                created_epoch_ns=created), reopen


def run(root):
    from gates.harness import evidence
    evidence.validate_run(root, 3)
    record, reopen = compute(root, time.time_ns())
    save(next_path(root / "gates/feasibility/stage2.json"), record)
    return reopen


def recorded(root, started):
    """Return the saved assessment after checking that it passed for the current lock before the gate."""
    path = latest(root / "gates/feasibility", "stage2.json")
    require(path.stat().st_mtime_ns <= started, "late feasibility record")
    item = read(path)
    created = item["created_epoch_ns"]
    require(type(created) is int and created < started and item["result"] == "PASS"
            and item["stage2_lock"] == ref(root, latest(root / "stage2", "lock.json")),
            "stale or reopened feasibility")
    return item


def validate(root, started):
    item = recorded(root, started)
    try:
        expected, _ = compute(root, item["created_epoch_ns"])
    except sqlite3.Error:
        raise ToolError("feasibility unavailable") from None
    require(item == expected, "invalid feasibility record")
