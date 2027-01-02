"""Approved frozen sources, structural Stage 2 lineage and post-lock diagnostics."""
import csv
import json
import math
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

from gates.common import sha256_file
from gates.harness.files import latest, newest, next_path, numbered, read, ref, require, save, version, versions, v31

FAMILY = "stage2/lineage.json"
CHANGED = "LINEAGE_MEANING_CHANGED: fresh Stage 2 Stakeholder lock required"
DEFECTS = frozenset("""LINEAGE_CARDINALITY LINEAGE_COVERAGE LINEAGE_DRIFT LINEAGE_EXPIRED_MAPPING LINEAGE_FRESHNESS
LINEAGE_KEY_MISMATCH LINEAGE_M2M_JOIN LINEAGE_MISSINGNESS LINEAGE_UNIT_MISMATCH LINEAGE_UNPOPULATED
field_majority_missing""".split())
ID = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
SNAPSHOTS = "v3/snapshots/1"


def identifier(name):
    """SQLite folds ASCII letters only. Unicode lowercasing can silently select a different column."""
    return name.translate(_ASCII_LOWER)


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def readonly(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    db.execute("PRAGMA query_only=ON")
    return db


def _csv_rows(rows, width):
    """Yield the records of a CSV. Blank lines may end the file, but one between records can mark a damaged export."""
    blank = None
    for row in rows:
        if not row or len(row) == 1 < width and not row[0].strip():
            blank = blank or rows.line_num
            continue
        require(blank is None, f"CSV has a blank line before its last record, at line {blank}")
        require(len(row) == width, f"CSV line {rows.line_num} does not have one value per header column")
        yield row


def _import_csv(path, target, name):
    """Allow long quoted notes up to the file size and SQLite's default string limit."""
    old = csv.field_size_limit()
    try:
        csv.field_size_limit(max(old, min(path.stat().st_size, 1_000_000_000)))
        _load_csv(path, target, name)
    finally:
        csv.field_size_limit(old)


def _load_csv(path, target, name):
    with path.open(encoding="utf-8-sig", newline="") as stream, closing(sqlite3.connect(target)) as db:
        rows = csv.reader(stream, strict=True)
        header = next(rows, [])
        require(header and all(c.strip() for c in header), "invalid CSV header")
        columns = ", ".join(quote(c) + " TEXT" for c in header)
        db.execute(f"CREATE TABLE {quote(name)} ({columns})")
        with db:
            db.executemany(f"INSERT INTO {quote(name)} VALUES ({','.join('?' for _ in header)})",
                           _csv_rows(rows, len(header)))


def check_closed(source):
    """Refuse a SQLite file whose newest rows still sit in its WAL. A copy of the file alone would lose them."""
    wal = Path(str(Path(source).resolve()) + "-wal")
    require(not wal.exists() or not wal.stat().st_size, "checkpoint SQLite WAL before freezing")


def freeze_sources(root, specs):
    directory = root / "input/sources"
    directory.mkdir()
    sources = {}
    for spec in specs:
        name, sep, raw = spec.partition("=")
        source = Path(raw)
        require(sep and ID.fullmatch(name) and name not in sources, "invalid or duplicate source ID")
        require(source.suffix.lower() in (".sqlite", ".db", ".csv"), "expected SQLite or CSV source")
        db = directory / (name + ".sqlite")
        item = dict(format="sqlite")
        if source.suffix.lower() == ".csv":
            original = db.with_suffix(".csv")
            shutil.copyfile(source, original)
            original.chmod(0o444)
            item.update(format="csv", csv=ref(root, original))
            _import_csv(original, db, name)
        else:
            check_closed(source)
            shutil.copyfile(source, db)
        db.chmod(0o444)
        with closing(readonly(db)) as conn:
            conn.execute("PRAGMA schema_version").fetchone()
        sources[name] = dict(item, **ref(root, db))
    return dict(schema=SNAPSHOTS, sources=sources)


def approved_snapshots(root, start=None):
    """Return source ID -> frozen SQLite reference, with optional original CSV reference."""
    if start is None:
        start = read(root / "run_start.json")
    if "snapshots" not in start:
        return {"data": dict(format="sqlite", path="input/data.sqlite", sha256=start["inputs"]["data.sqlite"])}
    group = start["snapshots"]
    require(group["schema"] == SNAPSHOTS and isinstance(group["sources"], dict) and group["sources"],
            "invalid approved snapshot set")
    for name, item in group["sources"].items():
        require(ID.fullmatch(name) and item["format"] in ("csv", "sqlite"), "invalid snapshot")
        prefix = "input/sources/" + name
        require(item["path"] == prefix + ".sqlite" or
                (name == "data" and item["path"] == "input/data.sqlite" and item["format"] == "sqlite"),
                "invalid snapshot path")
        if item["format"] == "csv":
            require(item["csv"]["path"] == prefix + ".csv", "invalid CSV path")
        else:
            require("csv" not in item, "unexpected CSV")
    return group["sources"]


def verify_snapshots(root, snapshots):
    require(not (root / "input").is_symlink() and not (root / "input/sources").is_symlink(),
            "symlink in snapshot path")
    paths = set()
    for item in snapshots.values():
        for record in [item] + ([item["csv"]] if "csv" in item else []):
            path = root / record["path"]
            require(not path.is_symlink() and path.is_file() and path.stat().st_mode & 0o7777 == 0o444
                    and sha256_file(path) == record["sha256"], f"changed snapshot: {record['path']}")
            paths.add(path)
    return paths


def holder(root, table, columns):
    """Return the frozen database that holds a table with these columns. A plan names a table without its source.

    Where several sources hold it, the ones that the lineage names for that table count, and the primary comes first.
    The primary also stands in when no source holds the table, so that the caller's own check reports what is missing."""
    start = read(root / "run_start.json")
    snapshots = approved_snapshots(root, start)
    primary = next(name for name, item in snapshots.items() if item["sha256"] == start["inputs"]["data.sqlite"])
    if len(snapshots) > 1:
        schema = read(latest(root / "stage2", "stage2_catalog.json", "stage2_profile.json"))
        held = {}
        for name in snapshots:
            tables = {t.casefold(): {c.casefold() for c in fields} for t, fields in _tables(schema["sources"][name]).items()}
            if table.casefold() in tables:
                held[name] = tables[table.casefold()]
        found = [name for name, fields in held.items() if {c.casefold() for c in columns} <= fields] or list(held)
        if len(found) > 1:
            named = {n["source_id"] for n in current(root)["nodes"] if n["table"].casefold() == table.casefold()}
            found = [name for name in found if name in named] or found
        if found and primary not in found:
            require(len(found) == 1, f"several sources hold {table}, so name one of them in lineage: {', '.join(found)}")
            primary = found[0]
    return root / snapshots[primary]["path"]


def enabled(root):
    start = root / "run_start.json"
    return bool(versions(root / FAMILY) or versions(root / SUPERSEDED) or versions(root / "stage2/history/lineage.json")) or (start.is_file() and "snapshots" in read(start))


# Closed record shapes also reject unrecognized empirical keys at any depth.
FIELDS = {
    "sources": "source_id schema_ref dictionary_ref declared_keys",
    "nodes": "node_id source_id table field meaning unit",
    "edges": "from to transformation join_keys cardinality effective_time documented_basis",
    "terms": "term_id node_refs proxy_status",
}
OPTIONAL = {"nodes": "filter blank_means reported_with", "edges": "filter", "sources": "path snapshot_path format sha256 version time_basis units",
            "terms": "meaning unit"}
LEAK = re.compile(
    r"\b(?:observed|actual|measured|empirical|examples?|samples?|drift|statistics?|"
    r"(?:match|missing|null|coverage|missingness) rates?|row counts?|e\.g\.)\b"
    r"|\b(?:n|count|matches|values?|coverage|missingness|cardinality)\s*[:=]"
    r"|\b(?:id|code|value|identifier)\s*[:=]\s*\S|\be\.g\.|\bfor instance\b|\b(?:percent|rows?|records?)\s+(?:matched|missing)\b", re.I)
# Parts of a unit that state no quantity.
UNIT_SYMBOL = re.compile(
    r"(?<![\w.])(?:(?:[mcdkhnuµμ]?m|ft|in|yd|mi|s|k)(?:\^?[234]|[²³⁴])"  # ug/m3, km^2
    r"|(?:[mcdkhnuµμ]?m|ft|in|s|k|kg|g|l|mol|h|hr|d|day|min|yr|ha)(?:\^?-[1-4]|⁻[¹²³⁴]))(?![\w%]|[.,/–—-]\d)"  # m s-1
    r"|\bper\s+(?:hundred|thousand|million|billion)(?:\s+(?:thousand|million))?\b"
    r"|(?:\bper\s+|/\s*)1(?:0{1,9}|0{0,2}(?:,000)+)(?![\w%]|[.,]\d)", re.I)  # deaths per 100,000
# A spelled number belongs to a unit only as a whole expression, such as tenths of millimeters, thousands of USD or
# USD per quarter. "Quarter late", "a quarter" and "thousands of dollars lost" could state a reading.
_CURRENCY = r"(?:usd|eur|gbp|cad|aud|jpy|dollars?|euros?|[$€£¥])"
_MEASURE = (r"(?:(?:square|cubic|metric|nautical|us)\s+)?(?:(?:milli|centi|deci|hecto|kilo|mega|micro)?"
            r"(?:met(?:re|er)|gram|lit(?:re|er)|second|watt|pascal|joule|bar)s?|inch(?:es)?|f(?:oo|ee)t|yards?|miles?|knots?"
            r"|degrees?|minutes?|hours?|days?|percent|tons?|tonnes?|pounds?|ounces?|gallons?|barrels?|acres?|hectares?|cents?"
            r"|[mck]?m(?:/[sh])?|[mk]?g|m?l|m?s|hpa|mb|ft|mi|°[cf]?|" + _CURRENCY + r")(?!\w)")
UNIT_WORDS = re.compile(
    r"(?:\A\s*|\bin\s+|\()(?:(?:ten|hundred)ths?|(?:hundred|thousand|million|billion)s?)\s+(?:of\s+)?(?:an?\s+)?" + _MEASURE
    + r"(?=\s*(?:\Z|[)/]|(?:per|[cf]|celsius|fahrenheit)\b))"
    r"|(?:\bin\s+|\()(?:ten|hundred)ths(?=\s*(?:\Z|\)))"
    r"|(?<!\w)" + _CURRENCY + r"[\s,(]+(?:in\s+)?(?:thousand|million|billion)s?(?=\s*(?:\Z|\)))"
    r"|(?:\A\s*|\bper\s+|/\s*)(?:(?:fiscal|calendar|financial)\s+)?"
    r"(?:quarters?(?:[\s-]hours?)?|half[\s-](?:hour|year)s?)(?=\s*\Z)"
    r"|\A\s*(?:count|frequency|n|(?:dozen|hundred|thousand|million|billion)s?|(?:ten|hundred)ths?)\s*\Z", re.I)
DATES = {"start", "end", "valid_from", "valid_to", "window_start", "window_end", "as_of"}


def _text(value, scan):
    require(isinstance(value, str) and value.strip() and not LEAK.search(value.replace("_", " ")),
            "lineage requires structural text, possible live statistic or example")
    scan(value)
    if "_" in value and re.search(r"(?:^|_)\d", value):
        scan(value.replace("_", " "))


def _declared_units(value, key=""):
    """Yield every unit in a lineage draft of any shape."""
    if isinstance(value, dict):
        for name, item in value.items():
            yield from _declared_units(item, "unit" if key == "units" else name)
    elif isinstance(value, list):
        for item in value:
            yield from _declared_units(item, key)
    elif key == "unit" and isinstance(value, str):
        yield value


def _beyond_unit(unit):
    return UNIT_WORDS.sub(" ", UNIT_SYMBOL.sub(" ", unit))


def _scan_rest(text, rest, scan):
    """Scan the rest of a text without its units. Beside any number the units count too, as in 3 per 100."""
    from gates.harness.catalog import quantities
    scan(text if any(quantities(rest)) else rest)


def _unit_text(value, scan):
    _text(value, lambda text: _scan_rest(text, _beyond_unit(text), scan))


def _naming(units, scan):
    """Return a scan for text that may name the draft's own units, as a conversion must.

    A unit with a spelled number counts only where a unit can stand, as in "convert tenths of millimeters to inches"."""
    from gates.harness.catalog import quantities
    names = sorted({unit.strip() for unit in units if any(quantities(unit))}, key=len, reverse=True)

    def named(text):
        rest = text
        for name in names:
            before, after = r"((?<![\w.]))", r"(?![\w%]|[.,/–—-]\d)"
            if UNIT_WORDS.search(UNIT_SYMBOL.sub(" ", name)):
                before = (r"(\A\s*|[(,;\x22]\s*|\b(?:convert(?:s|ed|ing)?|conversion|multiply|divide|scale|from|of|to|into"
                          r"|in|by|per|as|and|or|between|fiscal|calendar)\s+)")
                after = (r"(?=\s*(?:\Z|[,.;()/\x22])|\s+(?:to|into|and|or|as|by|for|with|before|then|using|over|within"
                         r"|per|in|at|on|from)\b)")
            rest = re.sub(before + re.escape(name) + after, lambda match: match[1] + _beyond_unit(name), rest, flags=re.I)
        _scan_rest(text, rest, scan)
    return named


def _records(data, kind, scan, approved, schema_refs):
    required = set(FIELDS[kind].split())
    allowed = required | set(OPTIONAL.get(kind, "").split())
    rows = data[kind]
    require(isinstance(rows, list) and (rows or kind == "edges"), f"invalid lineage {kind}")
    index = {}
    named = _naming(_declared_units(data), scan)
    for row in rows:
        require(isinstance(row, dict) and required <= row.keys() <= allowed, f"invalid structural {kind} fields")
        for key in row.keys() - {"declared_keys", "join_keys", "node_refs", "effective_time",
                                 "units", "version", "sha256", "cardinality"}:
            value = row[key]
            if key == "schema_ref" and isinstance(value, str) and value in schema_refs:
                continue
            if key in {"field", "table", "time_basis", "reported_with", "path", "snapshot_path"}:
                # These are checked for exact membership in the frozen catalog below.
                require(isinstance(value, str) and value, "expected schema identifier")
            elif key in {"source_id", "node_id", "term_id", "from", "to"} and isinstance(value, str) and ID.fullmatch(value):
                if value not in approved:
                    _text(re.sub(r"[_-]\d+$", "", value), scan)
            elif key == "unit":
                _unit_text(value, scan)
            else:
                _text(value, named if key in {"meaning", "transformation"} else scan)
        if kind != "edges":
            name = row[FIELDS[kind].split()[0]]
            require(name not in index, f"duplicate lineage {kind} ID")
            index[name] = row
    return index


def _pairs(keys):
    if isinstance(keys, dict):
        keys = [keys] if set(keys) in ({"from", "to"}, {"left", "right"}) else list(keys.items())
    require(isinstance(keys, list) and keys, "expected join keys")
    for pair in keys:
        if isinstance(pair, str):
            pair = (pair, pair)
        elif isinstance(pair, dict):
            require(set(pair) in ({"from", "to"}, {"left", "right"}), "invalid join key")
            pair = (pair.get("from", pair.get("left")), pair.get("to", pair.get("right")))
        require(isinstance(pair, (list, tuple)) and len(pair) == 2, "invalid key pair")
        yield pair


def _time(value):
    if value is None or value == "":
        return {}
    require(isinstance(value, dict) and value.keys() <= DATES | {"field", "from_field", "to_field"},
            "invalid effective_time")
    for key, raw in value.items():
        if key in DATES:
            require(isinstance(raw, str) and date.fromisoformat(raw).isoformat() == raw, "expected ISO date")
        else:
            require(isinstance(raw, str) and raw, "expected effective time field")
    return value


def _tables(schema):
    return {obj["name"]: {c["name"]: c for c in obj["columns"]}
            for obj in schema["objects"] if obj["type"] in ("table", "view")}


SUPERSEDED = "stage2/lineage_superseded.json"


def superseded(root):
    """The newest lineage version already marked retired, with every version before it."""
    prior = versions(root / SUPERSEDED)
    return version(Path(read(prior[-1])["path"])) if prior else 0


def current(root):
    """The newest lineage version, or None."""
    paths = versions(root / FAMILY)
    return read(paths[-1]) if paths else None


def supersede(root, filename, reason):
    require(not versions(root / "stage2/lock.json"), "Supersede only before the first Stage 2 lock")
    paths = versions(root / FAMILY)
    require(paths and filename in {path.name for path in paths}, "Name an existing lineage draft")
    target = root / "stage2" / filename
    require(not target.is_symlink() and target.is_file(), "Invalid lineage draft")
    require(reason and reason.strip() and not LEAK.search(reason), "Give a structural reason")
    from gates.harness.catalog import check_statistics
    check_statistics(reason, set(), "", "", "supersession reason")
    require(version(target) > superseded(root), "Already superseded")
    return save(next_path(root / SUPERSEDED), dict(ref(root, target), reason=reason))


def _retired(root, paths, scan, snapshots, schema_refs):
    cutoff = 0
    for i, marker in enumerate(versions(root / SUPERSEDED), 1):
        require(marker == numbered(root / SUPERSEDED, i) and not marker.is_symlink(), "Invalid supersession chain")
        entry = read(marker)
        target = root / entry["path"]
        if not target.exists() and target.parent == root / "stage2":
            target = target.parent / "history" / target.name
        require(target in paths and version(target) > cutoff and entry == dict(path="stage2/" + target.name, sha256=sha256_file(target), reason=entry["reason"]),
                "Invalid superseded lineage reference")
        _text(entry["reason"], scan)
        cutoff = version(target)

    def inspect(value, named, key=""):
        if isinstance(value, dict):
            for name, item in value.items():
                _text(name, scan)
                inspect(item, named, "unit" if key == "units" else name)
        elif isinstance(value, list):
            for item in value:
                inspect(item, named, key)
        elif key == "cardinality" and str(value).lower() in ("1:1", "1:n", "n:1", "n:n", "m:n"):
            return
        elif key == "schema_ref" and value in schema_refs:
            return
        elif key == "sha256" and value in {s["sha256"] for s in snapshots.values()}:
            return
        elif value is not None and str(value).strip():
            if key == "unit":
                _unit_text(str(value), scan)
            else:
                _text(str(value), named if key in {"meaning", "transformation"} else scan)

    for path in paths:
        if version(path) <= cutoff or path.parent == root / "stage2/history":
            try:
                data = read(path)
            except ValueError:
                # Truncated drafts still need a conservative raw-text scan.
                body = re.sub(r'"cardinality"\s*:\s*"(?:1:1|1:n|n:1|n:n|m:n)"', "", path.read_text(), flags=re.I)
                _text(body, _naming(re.findall(r'"unit"\s*:\s*"([^"\n]*)"', body), scan))
            else:
                inspect(data, _naming(_declared_units(data), scan))
    return cutoff


def validate_prelock(root, schema=None):
    """Read schema metadata only. Check historical versions too so they cannot leak values."""
    from gates.harness.catalog import catalog, check_statistics, quantities
    root = Path(root).resolve()
    if not enabled(root):
        return None
    snapshots = approved_snapshots(root)
    if schema is None:
        verify_snapshots(root, snapshots)
        schema = catalog(root)
    brief_path = root / "input/brief.md"
    if not brief_path.exists():
        brief_path = root / "inputs/public/brief.md"
    brief = brief_path.read_text() if brief_path.is_file() else ""
    schema_text = json.dumps(schema, sort_keys=True)
    allowed = set(quantities(brief)) | set(quantities(schema_text))

    def scan(value):
        for line in value.splitlines():
            check_statistics(line, allowed, brief, schema_text, "structural lineage")

    schema_refs = {ref for name in ("stage2_catalog.json", "stage2_profile.json")
                   for path in versions(root / "stage2" / name) if path.is_file() and not path.is_symlink()
                   for ref in (path.name, str(path.relative_to(root)))}
    paths = versions(root / FAMILY)
    require(not any(path.is_symlink() or path.parent.is_symlink() for path in paths), "symlink lineage")
    retired = versions(root / "stage2/history/lineage.json")
    cutoff = _retired(root, paths + retired, scan, snapshots, schema_refs)
    active = [path for path in paths if version(path) > cutoff]
    require(active, "missing active lineage successor" if cutoff else "missing stage2/lineage.json")
    for index, path in enumerate(active, cutoff + 1):
        require(path == numbered(root / FAMILY, index), "broken lineage version chain")
        require(not path.is_symlink() and not path.parent.is_symlink(), "symlink lineage")
        data = read(path)
        require(isinstance(data, dict) and set(data) == set(FIELDS), "invalid structural lineage fields")
        sources, nodes, _, terms = (_records(data, kind, scan, snapshots, schema_refs) for kind in FIELDS)
        tables = {}
        for name, source in sources.items():
            if "sources" in schema:
                require(name in snapshots, "unapproved source")
            item = snapshots.get(name, snapshots.get("data"))
            tables[name] = _tables(schema["sources"][name] if "sources" in schema else schema)
            columns = {c for fields in tables[name].values() for c in fields}
            for key, expected in (("snapshot_path", item["path"]), ("format", item["format"]),
                                  ("sha256", item["sha256"]), ("path", item.get("csv", item)["path"])):
                require(source.get(key, expected) == expected, "source differs from approved snapshot")
            if "version" in source:
                require(re.fullmatch(r"v?\d+(?:\.\d+)*", str(source["version"])), "invalid source version")
            keys = source["declared_keys"]
            require(isinstance(keys, list) and all(k in columns for k in keys), "unknown declared key")
            units = source.get("units", {})
            require(isinstance(units, dict), "expected field units")
            for field, unit in units.items():
                require(field in columns or any(field == f"{t}.{c}" for t in tables[name] for c in tables[name][t]),
                        "unknown unit field")
                _unit_text(unit, scan)
            if "time_basis" in source:
                require(source["time_basis"] in columns, "unknown time basis")
        for node in nodes.values():
            fields = tables.get(node["source_id"], {}).get(node["table"], {})
            require(node["field"] in fields, "unknown lineage source, table or field")
            clock = sources[node["source_id"]].get("time_basis")
            require(clock is None or clock in fields, "unknown node time basis")
        neighbors = {key: set() for key in nodes}

        def place(node):  # Several source IDs can name one flat database.
            return node["source_id"] if "sources" in schema else "data", node["table"]
        # Columns that find or date a row. They are filled even when its readings are lost.
        locators = {place(node): set() for node in nodes.values()}
        for node in nodes.values():
            source = sources[node["source_id"]]
            locators[place(node)].update([*source["declared_keys"], *([source["time_basis"]] if "time_basis" in source else [])])
        for edge in data["edges"]:
            require(edge["from"] in nodes and edge["to"] in nodes, "unknown edge node")
            require(edge["cardinality"].lower() in ("1:1", "1:n", "n:1", "n:n", "m:n"), "invalid cardinality")
            neighbors[edge["from"]].add(edge["to"])
            neighbors[edge["to"]].add(edge["from"])
            window = _time(edge["effective_time"])
            for side in ("from", "to"):
                node = nodes[edge[side]]
                fields = tables[node["source_id"]][node["table"]]
                for key in ("field", side + "_field"):
                    require(key not in window or window[key] in fields, "unknown effective time field")
                    locators[place(node)].update({window.get(key)} - {None})
            for pair in _pairs(edge["join_keys"]):
                for side, key in zip(("from", "to"), pair):
                    node = nodes[edge[side]]
                    fields = tables[node["source_id"]][node["table"]]
                    require(key in fields, "unknown join key")
                    locators[place(node)].add(key)
        _check_blanks(nodes.values(), tables, locators, place)
        relations = {key: (node["source_id"], node["table"]) for key, node in nodes.items()}
        for term in terms.values():
            refs = term["node_refs"]
            require(isinstance(refs, list) and refs and all(n in nodes for n in refs), "unknown term node")
            # Fields on the same rows need no extra join. Link only this term's
            # explicit references, so its post-lock traversal sees every edge used.
            connected = set()
            pending = {relations[refs[0]]}
            while pending:
                connected.update(pending)
                seeds = [key for key in refs if relations[key] in pending]
                pending = {relations[key] for key in _reachable(neighbors, seeds).intersection(refs)} - connected
            require(all(relations[key] in connected for key in refs), "disconnected term nodes")
    return data


def _check_blanks(nodes, tables, locators, place):
    """A blank may mean absent only when the dictionary says so and another reading shows that the record arrived."""
    declared = {}
    for node in nodes:
        rule = node.get("reported_with")
        require(("blank_means" in node) == (rule is not None), "declare blank_means and reported_with together")
        require(declared.setdefault((*place(node), node["field"]), rule) == rule,
                "nodes on the same field need the same blank_means and reported_with")
        if rule is not None:
            require(rule in tables[node["source_id"]][node["table"]] and rule != node["field"], "unknown reported_with field")
            require(rule not in locators[place(node)],
                    "reported_with needs a reading, not a key or time field that is filled when the reading is lost")
    for (source, table, _), rule in declared.items():
        require(rule is None or declared.get((source, table, rule)) is None,
                "a field whose own blanks mean absent cannot vouch for another")


def field_rules(data, source=None):
    """Read the declared periods and the blanks that mean absent, for one source or for a single flat catalog.

    Return a lookup from a table to its time_basis columns, and a map from (table, field) to the reported_with
    column. Names are lower case, as in feasibility."""
    data = data or dict(sources=[], nodes=[])
    clocks = {s["source_id"]: s["time_basis"] for s in data["sources"]
              if "time_basis" in s and source in (None, s["source_id"])}
    nodes = [n for n in data["nodes"] if source in (None, n["source_id"])]

    def periods(table):
        bound = {n["source_id"] for n in nodes if identifier(n["table"]) == table}
        return sorted({clock for name, clock in clocks.items() if not bound or name in bound})
    return periods, {(identifier(n["table"]), identifier(n["field"])): identifier(n["reported_with"])
                     for n in nodes if "reported_with" in n}


def _reachable(neighbors, refs):
    connected = set()
    pending = set(refs)
    while pending:
        key = pending.pop()
        connected.add(key)
        pending.update(neighbors[key] - connected)
    return connected


def _components(data):
    """Yield each term with all reachable nodes and edge indices, in either direction."""
    neighbors = {node["node_id"]: set() for node in data["nodes"]}
    for edge in data["edges"]:
        neighbors[edge["from"]].add(edge["to"])
        neighbors[edge["to"]].add(edge["from"])
    for term in data["terms"]:
        refs = _reachable(neighbors, term["node_refs"])
        yield term, refs, [i for i, edge in enumerate(data["edges"]) if edge["from"] in refs]


def detect_meaning_change(previous, current, old_schema=None, new_schema=None):
    """Compare the term bindings, including column types in approved catalogs."""
    def bindings(data, schema):
        nodes = {n["node_id"]: n for n in data["nodes"]}
        sources = {s["source_id"]: s for s in data["sources"]}
        result = {}
        for term, refs, indices in _components(data):
            bound = {}
            transformations = [data["edges"][i] for i in indices]
            for key in refs:
                node = nodes[key]
                source = node["source_id"]
                column = None
                if schema is not None:
                    catalog = schema.get("sources", {}).get(source, schema)
                    column = _tables(catalog).get(node["table"], {}).get(node["field"])
                bound[key] = (node, sources[source], column)
            result[term["term_id"]] = (term, bound, transformations)
        return result

    if bindings(previous, old_schema) != bindings(current, new_schema):
        return "LINEAGE_MEANING_CHANGED"
    return None


def check_meaning_lock(root, *, candidate=False, schema=None):
    """Permit a new Stage 2 candidate, never reuse its predecessor's approval."""
    locks = versions(root / "stage2/lock.json")
    if not locks:
        return
    artifacts = {item["path"]: item["sha256"] for item in read(locks[-1])["artifacts"]}
    paths = versions(root / FAMILY)
    prior = [p for p in paths if str(p.relative_to(root)) in artifacts]
    if not paths and FAMILY not in artifacts:
        return
    require(paths and (prior or FAMILY not in artifacts), CHANGED)
    if prior:
        old = prior[-1]
        require(sha256_file(old) == artifacts[str(old.relative_to(root))], CHANGED)
        catalogs = [root / p for p in artifacts if re.fullmatch(r"stage2/stage2_(catalog|profile)(_v\d+)?\.json", p)]
        if catalogs:
            from gates.harness.catalog import catalog
            saved = newest(catalogs)
            require(sha256_file(saved) == artifacts[str(saved.relative_to(root))], CHANGED)
            current = schema if schema is not None else catalog(root)
            changed = detect_meaning_change(read(old), read(paths[-1]), read(saved), current)
        else:
            changed = detect_meaning_change(read(old), read(paths[-1]))
        if not changed:
            return
    require(candidate, CHANGED)


def missing_sql(column):
    return f"({column} IS NULL OR upper(trim({column}, char(32,9,10,13,11,12))) IN ('', 'NA', 'N/A'))"


def gap_sql(field, reported_with=None):
    """Test for a missing value. A blank declared to mean absent is missing only when its companion reading is blank too."""
    missing = missing_sql(quote(field))
    return f"({missing} AND {missing_sql(quote(reported_with))})" if reported_with else missing


def _join(db, left, right, edge):
    """Aggregate before joining so a fanout cannot materialize a Cartesian product."""
    pairs = list(_pairs(edge["join_keys"]))
    aliases = [f"k{i}" for i in range(len(pairs))]

    def grouped(table, side):
        keys = ", ".join(f"{quote(pair[side])} AS {alias}" for alias, pair in zip(aliases, pairs))
        positions = ", ".join(str(i + 1) for i in range(len(pairs)))
        return f"SELECT {keys}, count(*) AS freq, row_number() OVER () AS gid FROM {table} GROUP BY {positions}"

    keys = ", ".join(aliases)
    # Missing keys lower coverage but cannot match or establish cardinality.
    present = " AND ".join(f"NOT {missing_sql(key)}" for key in aliases)
    # SQLite affinity can match several distinct TEXT groups ('1', '01') to one INTEGER.
    # Count matches per original group, and credit each group's coverage only once.
    sql = f"""WITH a AS ({grouped(left, 0)}), b AS ({grouped(right, 1)}),
              hits AS (SELECT a.gid AS ai, b.gid AS bi,
                        sum(a.freq) OVER (PARTITION BY b.gid) AS na,
                        sum(b.freq) OVER (PARTITION BY a.gid) AS nb
                       FROM a JOIN b USING ({keys}) WHERE {present})
              SELECT (SELECT count(*) FROM a), (SELECT count(*) FROM b),
                     (SELECT max(freq) FROM a WHERE {present}), (SELECT max(freq) FROM b WHERE {present}),
                     max(na), max(nb), max(na > 1 AND nb > 1),
                     count(DISTINCT ai), count(DISTINCT bi),
                     (SELECT sum(freq) FROM a WHERE gid IN (SELECT ai FROM hits)) * 1.0 / (SELECT sum(freq) FROM a),
                     (SELECT sum(freq) FROM b WHERE gid IN (SELECT bi FROM hits)) * 1.0 / (SELECT sum(freq) FROM b)
              FROM hits"""
    a, b, am, bm, na, nb, fanout, ma, mb, left_share, right_share = db.execute(sql).fetchone()
    amax, bmax = max(am or 0, na or 0), max(bm or 0, nb or 0)
    card = edge["cardinality"].lower()
    defects = []
    if fanout and card in ("1:1", "1:n", "n:1"):
        defects.append("LINEAGE_M2M_JOIN")
    elif (card.startswith("1:") and amax > 1) or (card.endswith(":1") and bmax > 1):
        defects.append("LINEAGE_CARDINALITY")
    # A dimension may legitimately contain unused keys. Score the referencing side.
    shares = []
    if card != "1:n":
        shares.extend([ma / a if a else 0, left_share or 0])
    if card != "n:1":
        shares.extend([mb / b if b else 0, right_share or 0])
    coverage = min(shares)
    if coverage < .5:
        defects.append("LINEAGE_KEY_MISMATCH")
    elif coverage < .9:
        defects.append("LINEAGE_COVERAGE")
    return defects


def _same_record(left, right, sources, edge):
    """True when an edge only links two fields of one record, matched on the declared record keys."""
    keys = sources[left["source_id"]]["declared_keys"]
    return bool(keys and left["source_id"] == right["source_id"] and left["table"] == right["table"]
                and {tuple(pair) for pair in _pairs(edge["join_keys"])} == {(key, key) for key in keys})


def _populations(root, schema):
    """Return a lookup from a node's field to the row populations that feasibility checks it on.

    None stands for all rows. The question is read as in feasibility.assess_snapshot."""
    from gates import feasibility
    from gates.harness import checks
    paths = [p for name in ("stage2_question.md", "stage2_framing.md") for p in versions(root / "stage2" / name)]
    question = newest(paths).read_text() if paths else ""
    if not any(checks.ROWS_WHERE.match(d) for d, _ in checks.field_populations(question)):
        return lambda table, field, columns: [None]
    _, scope, groups, _ = feasibility.plan(schema, checks.stage1_content(root / "stage1"), question)

    def covering(table, field, columns):
        table, field, columns = identifier(table), identifier(field), {identifier(c) for c in columns}
        found = [g for g in groups if (table, field) in g["covers"]
                 and all(name in columns for _, name, _, _ in g["terms"])]
        # The rule in feasibility.assess. A field also named outside its population keeps the check on all rows.
        return found if found and (table, field) not in scope else [*found, None]
    return covering


COMPACT_DAY = re.compile(r"((?:1[6-9]|2[01])\d{6})(?:\.0)?")
DAY = re.compile(r"(\d{4}-\d\d-\d\d)(?:[ T].*)?", re.S)
# A bare year, a month such as 2026-06 or 202606, or a quarter such as 2026-Q2.
PART = re.compile(r"((?:1[6-9]|2[01])\d\d)(?:-?(0[1-9]|1[0-2])|[ _-]?[Qq]([1-4]))?(?:\.0)?")
FRESHNESS_DAYS = 1  # An overnight record can end the day after its counterpart.


def _number(value):
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def calendar_days(value):
    """Return the first and last day a clock value can stand for, or None when it names no calendar date.

    A timestamp counts on the date as written. Moving its offset to UTC would push evening readings into the next day."""
    text = str(value).strip()
    try:
        if match := COMPACT_DAY.fullmatch(text):
            digits = match[1]
            return (date(int(digits[:4]), int(digits[4:6]), int(digits[6:])),) * 2
        if match := DAY.fullmatch(text):
            return (date.fromisoformat(match[1]),) * 2
    except ValueError:
        return None
    if match := PART.fullmatch(text):
        year, month, quarter = (int(part) if part else None for part in match.groups())
        first, length = (month, 1) if month else (3 * quarter - 2, 3) if quarter else (1, 12)
        after = first + length
        return date(year, first, 1), date(year + (after > 12), (after - 1) % 12 + 1, 1) - timedelta(1)
    number = _number(text)
    if number is not None and 2299160.5 <= number < 2600000:  # A Julian day, as SQLite's julianday() writes it.
        return (date.fromordinal(int(number + .5) - 1721425),) * 2
    return None


# A clock named for years or months, and for nothing finer.
YEARLY = re.compile(r"(?!.*(?:second|minute|hour|day|week|since|(?<![a-z])counts?(?![a-z])))"
                    r".*(?:year|month|(?<![a-z])yr|analysis_period)", re.I)


def calendar_numbers(clock, values):
    """Return the plain numbers in a clock that stand for a year, a month or a Julian day.

    Times such as 1630 and day counts can look like years, so a number that is no date rules out the others.
    In a clock named for years or months, a stray such as 0 or 9999 is a bad entry and rules out only itself."""
    numbers = {v for v in values if _number(str(v)) is not None}
    found = set(filter(calendar_days, numbers))
    return found if found == numbers or YEARLY.match(clock) else set()


def _position(value, calendar):
    """Order clock values in time, given the clock's calendar numbers. Other numbers, such as hours, order by themselves.

    Months such as 202612 and 202701 are one step apart. A stray beside calendar numbers has no place in time."""
    number = _number(str(value))
    if number is None:
        days = calendar_days(value)
        return days[0].toordinal() if days else None
    if calendar and value not in calendar:
        return None
    if calendar and COMPACT_DAY.fullmatch(str(value).strip()):
        return calendar_days(value)[0].toordinal()
    month = PART.fullmatch(str(value).strip()) if calendar else None
    return int(month[1]) * 12 + int(month[2]) if month and month[2] else number


def _span(db, table, clock, where=""):
    """Find the dates a clock spans, and whether it can be judged at all.

    The span is (first, last, latest). A year or month only bounds its readings, so first is the latest day the
    earliest reading can have, last is the earliest day the newest one can have, and latest is the last day it can have."""
    from gates.feasibility import dated, names_period
    values = [v for v, in db.execute(f"SELECT DISTINCT {quote(clock)} FROM {table}{dated(clock, where)}")]
    numbers = {v for v in values if _number(str(v)) is not None}
    undated = numbers - calendar_numbers(clock, values)
    days = [found for v in values if v not in undated and (found := calendar_days(v))]
    if days:
        return (min(end for _, end in days), max(start for start, _ in days), max(end for _, end in days)), True
    # Season labels, month numbers and hours carry no calendar date, so they show nothing about freshness.
    # Larger numbers, such as Unix seconds, are dates that this check cannot read.
    counts = len(numbers) == len(values) and all(0 <= _number(str(v)) < 5373485 for v in numbers)
    return None, bool(values) and (names_period(clock) or counts)


# Symbols in which a letter's case carries meaning: mW and MW, mm and Mm, Mb and MB, or a lone K and k.
CASED = re.compile(r"[a-z]|[mp](?:[abcfgjlmnstvw]|[avw]h|pa|hz|sv|gy|bq|ev|mol|bar|cal|ohm)|[kmgtp]?i?b(?:ps)?")


def same_unit(a, b):
    """Compare two units. Letter case is only spelling in a word such as Minutes, but not in a symbol."""
    a, b = (" ".join(unit.replace("L", "l").split()) for unit in (a, b))  # L and l both mean litre.
    if a == b or a.casefold() != b.casefold():
        return a == b
    letters = (re.findall(r"[^\W\d_]+", unit) for unit in (a, b))
    return not any(x != y and CASED.fullmatch(x.casefold()) for x, y in zip(*letters))


def _condition(text):
    """Normalize a row condition, so that a node's filter can repeat one from the question."""
    return " ".join(re.split(r"\brows where\s", text.replace("`", ""), flags=re.I)[-1].split())


def _states_other_unit(db, table, node, unit_field, where):
    """Compare the unit column with a node's unit within one population, given as in _gaps.

    A blank unit says nothing where the reading is blank too. Beside a reading it leaves the unit open, so it counts."""
    blank, unread = (missing_sql(quote(c)) for c in (unit_field, node["field"]))
    rows = db.execute(f"SELECT DISTINCT {quote(unit_field)}, {blank} AND {unread} FROM {table}{where}").fetchall()
    return any(unit is not None and not nothing and not same_unit(str(unit), node["unit"]) for unit, nothing in rows)


def _gaps(db, table, field, clock, where, reported_with=None):
    """Check missing values within one population, given as a WHERE clause or an empty string."""
    from gates.feasibility import judged
    rows = db.execute(f"SELECT {quote(clock) if clock else 'NULL'}, count(*), sum({gap_sql(field, reported_with)}), "
                      f"sum({missing_sql(quote(field))}) FROM {table}{where} GROUP BY 1").fetchall()
    total, gaps, blanks = (sum(row[i] for row in rows) for i in (1, 2, 3))
    defects = []
    if blanks == total:
        defects.append("LINEAGE_UNPOPULATED")
    if not total or gaps / total >= .1:
        defects.append("LINEAGE_MISSINGNESS")
    # Drift counts every blank, even one declared to mean absent, because a lost feed leaves the same blanks.
    calendar = calendar_numbers(clock, [row[0] for row in rows]) if clock else set()
    placed = [(at, n, blank) for value, n, _, blank in rows if (at := _position(value, calendar)) is not None]
    middle = (min(p[0] for p in placed) + max(p[0] for p in placed)) / 2 if placed else 0
    halves = [[p for p in placed if (p[0] > middle) == late] for late in (False, True)]
    if all(halves):  # Compare the two halves of the population's span, independent of row order.
        parts = [(sum(p[1] for p in half), sum(p[2] for p in half)) for half in halves]
    else:  # Season labels have no order. Compare the periods, but only for the check below.
        parts = judged([(n, blank) for value, n, _, blank in rows
                        if value is not None and str(value).strip().upper() not in ("", "NA", "N/A")]) if reported_with else []
    shares = [blank / n for n, blank in parts]
    never_filled = reported_with and shares and max(shares) == 1 > min(shares)
    if never_filled or all(halves) and abs(shares[1] - shares[0]) >= .2:
        defects.append("LINEAGE_DRIFT")
    return defects


def _ruling(defects, **details):
    codes = sorted(set(defects))
    partial = {"LINEAGE_COVERAGE", "LINEAGE_DRIFT", "LINEAGE_FRESHNESS", "LINEAGE_MISSINGNESS"}
    level = "no" if set(codes) - partial else "partly" if codes else "yes"
    return dict(**details, ruling=level, defects=codes)


def _used_rows(pairs, side, other):
    """Limit a lookup table to the rows whose keys the other side uses."""
    own, theirs = (", ".join(quote(pair[i]) for pair in pairs) for i in (side, 1 - side))
    present = " AND ".join(f"NOT {missing_sql(quote(pair[1 - side]))}" for pair in pairs)
    return f" WHERE ({own}) IN (SELECT {theirs} FROM {other} WHERE {present})"


def _assess(root, data, snapshots, schema, with_unassigned=False):
    from gates.feasibility import analysis_periods, eligible_where, majority_missing
    sources = {s["source_id"]: s for s in data["sources"]}
    nodes = {n["node_id"]: n for n in data["nodes"]}
    issues, edges, spans, joins = {}, [], {}, {}
    populations = _populations(root, schema)

    def path(node):
        key = node["source_id"] if "sources" in schema else "data"
        return root / snapshots[key]["path"]

    def columns(node):
        return _tables(schema.get("sources", {}).get(node["source_id"], schema))[node["table"]]

    def clock_of(node, override=None):
        fields = columns(node)
        clock = override or sources[node["source_id"]].get("time_basis") or next(
            (c for c in fields if c.lower() in ("date", "event_date", "timestamp", "observed_at")), None)
        if clock is None:
            dates = [c for c in fields if c.lower().endswith("_date")]
            if len(dates) == 1:
                clock = dates[0]
        require(clock is None or clock in fields, "unknown node time basis")
        return clock

    def span(node, clock):
        """Read each clock of a table once."""
        key = path(node), node["table"], clock
        if clock and key not in spans:
            with closing(readonly(path(node))) as db:
                spans[key] = _span(db, quote(node["table"]), clock)
        return spans.get(key, (None, True))

    def profile(key, clock):
        node = nodes[key]
        source, fields = sources[node["source_id"]], columns(node)
        table, companion = quote(node["table"]), node.get("reported_with")
        defects = [] if span(node, clock)[1] else ["LINEAGE_FRESHNESS"]
        units = source.get("units", {})
        if not same_unit(units.get(node["table"] + "." + node["field"], units.get(node["field"], node["unit"])), node["unit"]):
            defects.append("LINEAGE_UNIT_MISMATCH")
        unit_field = next((c for c in (node["field"] + "_unit", "unit") if c in fields and c != node["field"]), None)
        groups = populations(node["table"], node["field"], fields)
        # A filter that repeats one of the field's conditions says which rows carry the node's unit.
        chosen = {_condition(g["text"]) for g in groups if g} & {_condition(node.get("filter", ""))}
        with closing(readonly(path(node))) as db:
            for group in groups:
                where = eligible_where(db, group)
                if (unit_field and (not chosen or group and _condition(group["text"]) in chosen)
                        and _states_other_unit(db, table, node, unit_field, where)):
                    defects.append("LINEAGE_UNIT_MISMATCH")
                defects.extend(_gaps(db, table, node["field"], clock, where, companion))
                if v31(root):
                    # An edge's effective_time dates its readings. Only time_basis declares the analysis period.
                    periods = analysis_periods(db, table, fields, [source.get("time_basis")], where)
                    if any(majority_missing(db, table, node["field"], col, where, companion) for col in (None, *periods)):
                        defects.append("field_majority_missing")
        return defects

    for key in nodes:
        issues[key] = profile(key, clock_of(nodes[key]))
    for edge in data["edges"]:
        a, b = edge["from"], edge["to"]
        left, right = nodes[a], nodes[b]
        window = _time(edge["effective_time"])
        clocks = [window.get(side + "_field", window.get("field")) for side in ("from", "to")]
        seen = [span(node, clock_of(node, clock))[0] for node, clock in zip((left, right), clocks)]
        used = list(seen)
        with closing(readonly(path(left))) as db:
            namespace = "main"
            if path(left) != path(right):
                db.execute("ATTACH DATABASE ? AS other", (path(right).as_uri() + "?mode=ro&immutable=1",))
                namespace = "other"
            tables = ["main." + quote(left["table"]), namespace + "." + quote(right["table"])]
            # Many field pairs describe one physical join. Reuse only its key checks on these frozen inputs.
            key = (path(left), path(right), *tables, tuple(map(tuple, _pairs(edge["join_keys"]))), edge["cardinality"])
            if key not in joins:
                joins[key] = _join(db, *tables, edge)
            defects = joins[key].copy()  # Units, populations and dates belong to this edge alone.
            lookup = {"1:n": 0, "n:1": 1}.get(edge["cardinality"].lower())
            if lookup is not None and used[lookup] and window.keys() & {"valid_from", "valid_to", "start", "end"}:
                # A lookup table may keep older or newer rows than the mapping covers, as long as nothing uses them.
                rows = _used_rows(list(_pairs(edge["join_keys"])), lookup, tables[1 - lookup])
                used[lookup] = _span(db, tables[lookup], clock_of((left, right)[lookup], clocks[lookup]), rows)[0]
        transformation = edge["transformation"].casefold()
        conversion = (re.search(r"\b(?:convert(?:s|ed|ing)?|conversion)\b", transformation)
                      and not re.search(r"\b(?:no|not|without)\b", transformation)
                      and all(re.search(r"(?<!\w)" + re.escape(n["unit"].casefold()) + r"(?!\w)", transformation)
                              for n in (left, right)))
        if not same_unit(left["unit"], right["unit"]) and not conversion and not _same_record(left, right, sources, edge):
            defects.append("LINEAGE_UNIT_MISMATCH")
        for key, clock in zip((a, b), clocks):
            defects.extend(issues[key] if clock in (None, clock_of(nodes[key])) else profile(key, clock))
        dates = {k: date.fromisoformat(v) for k, v in window.items() if k in DATES}

        def named(*keys):
            return [dates[k] for k in keys if k in dates]
        starts = [s[0] for s in used if s] + named("window_start", "as_of")
        ends = [s[1] for s in used if s] + named("window_end", "as_of")
        lower, upper = named("valid_from", "start"), named("valid_to", "end")
        if ((lower and (not starts or min(starts + named("window_end")) < max(lower))) or
                (upper and (not ends or max(ends + named("window_start")) > min(upper)))):
            defects.append("LINEAGE_EXPIRED_MAPPING")
        horizon = max([s[1] for s in seen if s] + named("window_start", "window_end", "as_of"), default=None)
        if any(s and (horizon - s[2]).days > FRESHNESS_DAYS for s in seen):
            defects.append("LINEAGE_FRESHNESS")
        edges.append(_ruling(defects, **{"from": a, "to": b}))
    terms = []
    unassigned = set(range(len(edges)))
    for term, refs, indices in _components(data):
        unassigned.difference_update(indices)
        defects = [code for key in refs for code in issues[key]]
        for i in indices:
            defects.extend(edges[i]["defects"])
        if "unit" in term and not same_unit(term["unit"], nodes[term["node_refs"][-1]]["unit"]):
            defects.append("LINEAGE_UNIT_MISMATCH")
        terms.append(_ruling(defects, term_id=term["term_id"]))
    report = _ruling([code for row in edges + terms for code in row["defects"]],
                     edges=edges, terms=terms)
    if with_unassigned:
        return report, [(i, code) for i in sorted(unassigned) for code in edges[i]["defects"]]
    return report


def assess_frozen(root, with_unassigned=False):
    """Assess the current graph on the frozen sources. The caller must first establish the Stage 2 lock."""
    from gates.harness import catalog
    snapshots = approved_snapshots(root)
    verify_snapshots(root, snapshots)
    try:
        schema = catalog.catalog(root)
        data = validate_prelock(root, schema)
        return _assess(root, data, snapshots, schema, with_unassigned)
    finally:
        verify_snapshots(root, snapshots)


def verify_postlock(root, *, with_unassigned=False):
    from gates.harness import evidence
    root = Path(root).resolve()
    if not enabled(root):
        report = _ruling([], edges=[], terms=[])
        return (report, []) if with_unassigned else report

    def locked():
        if "runner_files" in read(root / "run_start.json"):
            require((root / "stage2/lock.json").exists(), "current Stage 2 lock required")
            evidence.locked_snapshot(root, 2)
        else:
            from gates.common import gate_record_read
            from gates import stakeholder
            ok, _, _, record = gate_record_read(root, "G2")
            required = [latest(root / "stage2", "lineage.json"), root / "run_start.json",
                        root / stakeholder.lock_rel("2"), root / stakeholder.SUBJECT["2"]]
            require(ok and all(ref(root, p) in record["inputs"] for p in required),
                    "current Stage 2 lock required")

    check_meaning_lock(root)
    locked()
    try:
        return assess_frozen(root, with_unassigned)
    finally:
        locked()
