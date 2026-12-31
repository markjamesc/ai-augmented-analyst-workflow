"""Approved frozen sources, structural Stage 2 lineage and post-lock diagnostics."""
import csv
import json
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import date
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


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def readonly(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    db.execute("PRAGMA query_only=ON")
    return db


def _import_csv(path, target, name):
    with path.open(encoding="utf-8-sig", newline="") as stream, closing(sqlite3.connect(target)) as db:
        rows = csv.reader(stream, strict=True)
        header = next(rows, [])
        require(header and all(c.strip() for c in header), "invalid CSV header")
        columns = ", ".join(quote(c) + " TEXT" for c in header)
        db.execute(f"CREATE TABLE {quote(name)} ({columns})")
        with db:
            db.executemany(f"INSERT INTO {quote(name)} VALUES ({','.join('?' for _ in header)})", rows)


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
            wal = Path(str(source) + "-wal")
            require(not wal.exists() or not wal.stat().st_size, "checkpoint SQLite WAL before freezing")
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
OPTIONAL = {"nodes": "filter", "edges": "filter", "sources": "path snapshot_path format sha256 version time_basis units",
            "terms": "meaning unit"}
LEAK = re.compile(
    r"\b(?:observed|actual|measured|empirical|examples?|samples?|drift|statistics?|"
    r"(?:match|missing|null|coverage|missingness) rates?|row counts?|e\.g\.)\b"
    r"|\b(?:n|count|matches|values?|coverage|missingness|cardinality)\s*[:=]"
    r"|\b(?:id|code|value|identifier)\s*[:=]\s*\S|\be\.g\.|\bfor instance\b|\b(?:percent|rows?|records?)\s+(?:matched|missing)\b", re.I)
DATES = {"start", "end", "valid_from", "valid_to", "window_start", "window_end", "as_of"}


def _text(value, scan):
    require(isinstance(value, str) and value.strip() and not LEAK.search(value.replace("_", " ")),
            "lineage requires structural text, possible live statistic or example")
    scan(value)
    if "_" in value and re.search(r"(?:^|_)\d", value):
        scan(value.replace("_", " "))


def _records(data, kind, scan, approved, schema_refs):
    required = set(FIELDS[kind].split())
    allowed = required | set(OPTIONAL.get(kind, "").split())
    rows = data[kind]
    require(isinstance(rows, list) and (rows or kind == "edges"), f"invalid lineage {kind}")
    index = {}
    for row in rows:
        require(isinstance(row, dict) and required <= row.keys() <= allowed, f"invalid structural {kind} fields")
        for key in row.keys() - {"declared_keys", "join_keys", "node_refs", "effective_time",
                                 "units", "version", "sha256", "cardinality"}:
            value = row[key]
            if key == "schema_ref" and isinstance(value, str) and value in schema_refs:
                continue
            if key in {"field", "table", "time_basis", "path", "snapshot_path"}:
                # These are checked for exact membership in the frozen catalog below.
                require(isinstance(value, str) and value, "expected schema identifier")
            elif key in {"source_id", "node_id", "term_id", "from", "to"} and isinstance(value, str) and ID.fullmatch(value):
                if value not in approved:
                    _text(re.sub(r"[_-]\d+$", "", value), scan)
            else:
                _text(value, scan)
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

    def inspect(value, key=""):
        if isinstance(value, dict):
            for name, item in value.items():
                _text(name, scan)
                inspect(item, name)
        elif isinstance(value, list):
            for item in value:
                inspect(item, key)
        elif key == "cardinality" and str(value).lower() in ("1:1", "1:n", "n:1", "n:n", "m:n"):
            return
        elif key == "schema_ref" and value in schema_refs:
            return
        elif key == "sha256" and value in {s["sha256"] for s in snapshots.values()}:
            return
        elif value is not None and str(value).strip():
            _text(str(value), scan)

    for path in paths:
        if version(path) <= cutoff or path.parent == root / "stage2/history":
            try:
                data = read(path)
            except ValueError:
                # Truncated drafts still need a conservative raw-text scan.
                body = re.sub(r'"cardinality"\s*:\s*"(?:1:1|1:n|n:1|n:n|m:n)"', "", path.read_text(), flags=re.I)
                _text(body, scan)
            else:
                inspect(data)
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
                _text(unit, scan)
            if "time_basis" in source:
                require(source["time_basis"] in columns, "unknown time basis")
        for node in nodes.values():
            fields = tables.get(node["source_id"], {}).get(node["table"], {})
            require(node["field"] in fields, "unknown lineage source, table or field")
            clock = sources[node["source_id"]].get("time_basis")
            require(clock is None or clock in fields, "unknown node time basis")
        neighbors = {key: set() for key in nodes}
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
            for pair in _pairs(edge["join_keys"]):
                for side, key in zip(("from", "to"), pair):
                    node = nodes[edge[side]]
                    fields = tables[node["source_id"]][node["table"]]
                    require(key in fields, "unknown join key")
        relations = {key: (node["source_id"], node["table"]) for key, node in nodes.items()}
        for term in terms.values():
            refs = term["node_refs"]
            require(isinstance(refs, list) and refs and all(n in nodes for n in refs), "unknown term node")
            if len({relations[key] for key in refs}) == 1:
                continue
            require(set(refs) <= _reachable(neighbors, [refs[0]]), "disconnected term nodes")
    return data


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


def _join(db, left, right, edge):
    """Aggregate before joining so a fanout cannot materialize a Cartesian product."""
    pairs = list(_pairs(edge["join_keys"]))
    aliases = [f"k{i}" for i in range(len(pairs))]

    def grouped(table, side):
        keys = ", ".join(f"{quote(pair[side])} AS {alias}" for alias, pair in zip(aliases, pairs))
        positions = ", ".join(str(i + 1) for i in range(len(pairs)))
        return f"SELECT {keys}, count(*) AS freq FROM {table} GROUP BY {positions}"

    keys = ", ".join(aliases)
    # Missing keys lower coverage but cannot match or establish cardinality.
    present = " AND ".join(f"NOT {missing_sql(key)}" for key in aliases)
    sql = f"""WITH a AS ({grouped(left, 0)}), b AS ({grouped(right, 1)})
              SELECT (SELECT count(*) FROM a), (SELECT count(*) FROM b),
                     (SELECT max(freq) FROM a WHERE {present}), (SELECT max(freq) FROM b WHERE {present}),
                     count(*), max(a.freq > 1 AND b.freq > 1),
                     sum(a.freq) * 1.0 / (SELECT sum(freq) FROM a),
                     sum(b.freq) * 1.0 / (SELECT sum(freq) FROM b)
              FROM a JOIN b USING ({keys}) WHERE {present}"""
    a, b, amax, bmax, matches, fanout, left_share, right_share = db.execute(sql).fetchone()
    card = edge["cardinality"].lower()
    defects = []
    if fanout and card in ("1:1", "1:n", "n:1"):
        defects.append("LINEAGE_M2M_JOIN")
    elif (card.startswith("1:") and (amax or 0) > 1) or (card.endswith(":1") and (bmax or 0) > 1):
        defects.append("LINEAGE_CARDINALITY")
    # A dimension may legitimately contain unused keys. Score the referencing side.
    total = a if card == "n:1" else b if card == "1:n" else max(a, b)
    shares = [matches / total if total else 0]
    if card != "1:n":
        shares.append(left_share or 0)
    if card != "n:1":
        shares.append(right_share or 0)
    coverage = min(shares)
    if coverage < .5:
        defects.append("LINEAGE_KEY_MISMATCH")
    elif coverage < .9:
        defects.append("LINEAGE_COVERAGE")
    return defects


def _profile(db, table, node, source, clock, fields):
    field = quote(node["field"])
    missing = missing_sql(field)
    defects = []
    units = source.get("units", {})
    expected = units.get(node["table"] + "." + node["field"], units.get(node["field"], node["unit"]))
    unit_field = next((c for c in (node["field"] + "_unit", "unit") if c in fields and c != node["field"]), None)
    inconsistent = unit_field and db.execute(
        f"SELECT 1 FROM {table} WHERE trim({quote(unit_field)}) <> ? LIMIT 1", (node["unit"],)).fetchone()
    if inconsistent or expected != node["unit"]:
        defects.append("LINEAGE_UNIT_MISMATCH")
    time = f"date({quote(clock)})" if clock else "NULL"
    rate, first, last = db.execute(f"SELECT avg({missing}), min({time}), max({time}) FROM {table}").fetchone()
    if rate is None or rate == 1:
        defects.append("LINEAGE_UNPOPULATED")
    if rate is None or rate >= .1:
        defects.append("LINEAGE_MISSINGNESS")
    if clock and not last:
        defects.append("LINEAGE_FRESHNESS")
    if first and first != last:
        # Compare the two halves of the observed date span, independent of row order.
        halves = db.execute(f"""SELECT avg({missing}) FROM {table} WHERE {time} IS NOT NULL
            GROUP BY julianday({time}) > (julianday(?) + julianday(?)) / 2 ORDER BY min({time})""",
                            (first, last)).fetchall()
        shift = halves[-1][0] - halves[0][0]
        if abs(shift) >= .2:
            defects.append("LINEAGE_DRIFT")
    return (first, last), defects


def _ruling(defects, **details):
    codes = sorted(set(defects))
    partial = {"LINEAGE_COVERAGE", "LINEAGE_DRIFT", "LINEAGE_FRESHNESS", "LINEAGE_MISSINGNESS"}
    level = "no" if set(codes) - partial else "partly" if codes else "yes"
    return dict(**details, ruling=level, defects=codes)


def _assess(root, data, snapshots, schema, with_unassigned=False):
    sources = {s["source_id"]: s for s in data["sources"]}
    nodes = {n["node_id"]: n for n in data["nodes"]}
    profiles, issues, edges = {}, {}, []

    def path(node):
        key = node["source_id"] if "sources" in schema else "data"
        return root / snapshots[key]["path"]

    def profile(key, override=None):
        node = nodes[key]
        source = sources[node["source_id"]]
        fields = _tables(schema.get("sources", {}).get(node["source_id"], schema))[node["table"]]
        clock = override or source.get("time_basis") or next(
            (c for c in fields if c.lower() in ("date", "event_date", "timestamp", "observed_at")), None)
        if clock is None:
            dates = [c for c in fields if c.lower().endswith("_date")]
            if len(dates) == 1:
                clock = dates[0]
        require(clock is None or clock in fields, "unknown node time basis")
        with closing(readonly(path(node))) as db:
            span, defects = _profile(db, quote(node["table"]), node, source, clock, fields)
            if v31(root):
                from gates.feasibility import majority_missing, period_column, repeats
                table = quote(node["table"])
                period = override or source.get("time_basis")
                if not period or not repeats(db, table, period):
                    period = period_column(fields)  # A declared reading time is not an analysis period.
                if any(majority_missing(db, table, node["field"], col) for col in (None, period)):
                    defects.append("field_majority_missing")
            return span, defects

    for key in nodes:
        profiles[key], issues[key] = profile(key)
    for edge in data["edges"]:
        a, b = edge["from"], edge["to"]
        left, right = nodes[a], nodes[b]
        with closing(readonly(path(left))) as db:
            namespace = "main"
            if path(left) != path(right):
                db.execute("ATTACH DATABASE ? AS other", (path(right).as_uri() + "?mode=ro&immutable=1",))
                namespace = "other"
            defects = _join(db, "main." + quote(left["table"]), namespace + "." + quote(right["table"]), edge)
        transformation = edge["transformation"].casefold()
        conversion = (re.search(r"\b(?:convert(?:s|ed|ing)?|conversion)\b", transformation)
                      and not re.search(r"\b(?:no|not|without)\b", transformation)
                      and all(re.search(r"(?<!\w)" + re.escape(n["unit"].casefold()) + r"(?!\w)", transformation)
                              for n in (left, right)))
        if left["unit"] != right["unit"] and not conversion:
            defects.append("LINEAGE_UNIT_MISMATCH")
        window = _time(edge["effective_time"])
        periods = []
        for side, key in (("from", a), ("to", b)):
            clock = window.get(side + "_field", window.get("field"))
            period, problems = profile(key, clock) if clock else (profiles[key], issues[key])
            periods.append(period)
            defects.extend(problems)
        starts = [first for first, _ in periods if first]
        ends = [last for _, last in periods if last]
        starts.extend(window[k] for k in ("window_start", "as_of") if k in window)
        ends.extend(window[k] for k in ("window_end", "as_of") if k in window)
        lower = [window[k] for k in ("valid_from", "start") if k in window]
        upper = [window[k] for k in ("valid_to", "end") if k in window]
        horizon = max(starts + ends, default=None)
        if ((lower and (not starts or min(starts + ends) < max(lower))) or
                (upper and (not ends or horizon > min(upper)))):
            defects.append("LINEAGE_EXPIRED_MAPPING")
        if any(last and last < horizon for _, last in periods):
            defects.append("LINEAGE_FRESHNESS")
        edges.append(_ruling(defects, **{"from": a, "to": b}))
    terms = []
    unassigned = set(range(len(edges)))
    for term, refs, indices in _components(data):
        unassigned.difference_update(indices)
        defects = [code for key in refs for code in issues[key]]
        for i in indices:
            defects.extend(edges[i]["defects"])
        if "unit" in term and term["unit"] != nodes[term["node_refs"][-1]]["unit"]:
            defects.append("LINEAGE_UNIT_MISMATCH")
        terms.append(_ruling(defects, term_id=term["term_id"]))
    report = _ruling([code for row in edges + terms for code in row["defects"]],
                     edges=edges, terms=terms)
    if with_unassigned:
        return report, [(i, code) for i in sorted(unassigned) for code in edges[i]["defects"]]
    return report


def verify_postlock(root, *, with_unassigned=False):
    from gates.harness import catalog, evidence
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
    snapshots = approved_snapshots(root)
    verify_snapshots(root, snapshots)
    try:
        schema = catalog.catalog(root)
        data = validate_prelock(root, schema)
        return _assess(root, data, snapshots, schema, with_unassigned)
    finally:
        verify_snapshots(root, snapshots)
        locked()
