"""Read only SQLite schema metadata. Validate profiles against that exact schema."""
import json
import re
import sqlite3
from contextlib import closing
from decimal import Decimal

from gates import lineage
from gates.common import sha256_file
from .files import base, capture_metadata, files, latest, newest, next_path, read, require, save, version, versions


def catalog(root):
    start = root / "run_start.json"
    config = read(start) if start.exists() else {}
    if "snapshots" not in config:
        return _schema(root / "input/data.sqlite")
    snapshots = lineage.approved_snapshots(root, config)
    lineage.verify_snapshots(root, snapshots)
    result = _schema(root / "input/data.sqlite")
    require(result["db_sha256_before"] == config["inputs"]["data.sqlite"], "changed primary snapshot")
    result["sources"] = {name: _schema(root / item["path"]) for name, item in snapshots.items()}
    lineage.verify_snapshots(root, snapshots)
    return result


def _schema(db):
    before = sha256_file(db)
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")

        def pragma(name, arg):
            quoted = arg.replace("'", "''")
            return [dict(row) for row in conn.execute(f"PRAGMA {name}('{quoted}')")]

        objects = [dict(r) for r in conn.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name")]
        # Virtual table implementations can run their own queries on connection.
        require(not any(re.match(r"CREATE\s+VIRTUAL", obj["sql"] or "", re.I) for obj in objects),
                "virtual tables unsupported")
        for obj in objects:
            obj.pop("sql")  # DDL can contain examples and literal defaults.
            name = obj["name"]
            if obj["type"] in ("table", "view"):
                try:
                    obj["columns"] = pragma("table_xinfo", name)
                except sqlite3.OperationalError:
                    # A view can outlive a table or column it reads. List it without columns, so that nothing can use it.
                    if obj["type"] != "view":
                        raise
                    obj.update(columns=[], unreadable=True)
                for column in obj["columns"]:
                    column["dflt_value"] = None
            if obj["type"] == "table":
                obj["foreign_keys"] = pragma("foreign_key_list", name)
                obj["indexes"] = pragma("index_list", name)
                for index in obj["indexes"]:
                    index["columns"] = pragma("index_info", index["name"])
    after = sha256_file(db)
    require(before == after, "snapshot changed during catalog")
    return dict(db_sha256_before=before, db_sha256_after=after, objects=objects)


def generate(root):
    return save(next_path(root / "stage2/stage2_catalog.json"), catalog(root))


# Keep dates, grouped numbers, percentages and alphanumeric tokens intact.
TOKEN = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+\d{4}\b"
    r"|[+-]?(?:\.\d+|\w+)(?:[.,/–—-]\d+\w*)*%?", re.I)
WORDS = set("""zero one two three four five six seven eight nine ten eleven twelve thirteen
fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty
seventy eighty ninety hundred thousand million billion trillion dozen half halves quarter
third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth
thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth hundredth""".split())
PARAM = re.compile(r"PARAM\s+([A-Za-z_]\w*)\s+(\S+)")
# Also catch count tables and row counts using incidental schema numbers (e.g. 0).
STAT = re.compile(r"\b(?=[\d,]*\d)[\d,]+\s+(?:\w+\s+)?(?:rows?|picks?|records?|duplicates?|nulls?|observations?)\b"
                  r"|(?:^|[|,])\s*(?:count|frequency|n)\s*(?:[|,]|$)", re.I)


# Short labels only. A longer number behind the same letters can carry a reading.
RULE_ID = re.compile(r"\b(?:v\d{1,2}\.\d{1,2}\.\d{1,2}|rc\d{1,2}(?:\.\d{1,2})?|fm-\d{1,2}|s\d-\d{1,2}|g\d[a-z]?|h\d{1,2})\b"
                     r"(?![.,/-]\d|%)", re.I)


def quantities(text):
    for match in TOKEN.finditer(text.casefold()):
        token = match[0]
        if RULE_ID.fullmatch(token):
            continue
        if re.fullmatch(r"[a-z0-9_]+", token) and "_" in token and any(c.isalpha() for c in token):
            continue
        if any(c.isdigit() for c in token) or token.lstrip("+-").rstrip("s") in WORDS:
            yield token


RESULT_NAME = re.compile("observed|actual|live|measured|result|computed|calculated", re.I)
WORKFLOW = re.compile(r"\bstage\s+(?:[1-5]|one|two|three|four|five)\b|\bthird-party\b", re.I)
DESIGN_TOKEN = re.compile(r"\b[0-9a-f]{64}\b|\bstage4/[\w./-]+\.(?:py|sql|r|sh)\b", re.I)


def prose_files(directory):
    paths = list(files(directory))
    latest_md = {}
    for path in paths:
        if path.suffix.lower() == ".md":
            family = base(path).with_suffix(".md")
            latest_md[family] = max(version(path), latest_md.get(family, 0))
    for path in paths:
        if path.suffix.lower() != ".md" or version(path) == latest_md[base(path).with_suffix(".md")]:
            yield path


FIXTURES = ("fixtures.json", "stage3_fixtures_expected.json")
CODE = (".py", ".r", ".sql", ".sh")
MODE_FILES = ("modes.json", "root_cause_plan.json", "tradeoff_plan.json", "experiment_design.json")
# Numeric fields of a ranges or coverage declaration. The active file checks their values, never as prose.
DECLARED_NUMBERS = {"schema_version", "threshold", "margin", "ratio", "locked_value", "lower_change", "upper_change",
                    "step", "value", "alternatives", "generator_version", "seed"}
JSON_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)(?:"(\s*:)?|\Z)|(-?\d[\d.eE+-]*%?)')


def draft_text(body, numbers=None):
    """Read the text fields of a JSON draft, even one that is truncated or fails its schema.

    With a set of numeric fields, also report field names and any number outside those fields."""
    from . import modes
    key = ""
    for text, named, number in JSON_TOKEN.findall(body):
        if named:
            key = text
            if numbers is not None:
                yield "Design text " + text
        elif number:
            if numbers is not None and key not in numbers:
                yield number
        elif not (key.endswith("pointer") and re.fullmatch(r"(?:/[\w~-]+)*", text)
                  or key in ("fixtures", "case_ids") and re.fullmatch(r"[\w-]+", text)):
            yield from modes.disclosure(text, key)


def retired(path, stage, expected):
    """Apply an active family's scan rules to an archived draft that may never have been valid."""
    name = base(path).name
    if stage == 2 and name == "lineage.json":
        return  # Scanned recursively by lineage, even if truncated.
    if stage == 3 and (name in (*FIXTURES, "sensitivity.json") or path.suffix.lower() in CODE):
        return  # Synthetic cases, their generated sweep and code are not prose.
    body = path.read_text()
    if stage == 2 and name in ("stage2_catalog.json", "stage2_profile.json"):
        try:
            if json.dumps(read(path), sort_keys=True) == expected:
                return
        except ValueError:
            pass
    if stage == 3 and name in ("plausible_ranges.json", "adversarial.json"):
        yield from draft_text(body, DECLARED_NUMBERS)
    elif stage == 3 and name in MODE_FILES or stage < 3 and name == "mode_records.json":
        from . import modes
        try:
            yield from modes.disclosure(read(path))
        except ValueError:
            yield from draft_text(body)
    else:
        yield body


def retired_values(root, stage, brief):
    """Values an archived draft declared as PARAM, when the brief or a recorded round states them."""
    from .history import archived
    rounds = [p for n in (1, 2) for p in versions(root / f"logs/stakeholder/stage{n}.md")]
    # Read the rounds verbatim. The scan's own view of the log drops superseded values.
    stated = "\n".join([brief, *(p.read_bytes().decode() for p in rounds)])
    stated = set(quantities(re.sub(r"(?<=\d) ?(?:percent|per cent)\b", "%", stated, flags=re.I)))
    values = set()
    for n in range(1, min(stage, 3) + 1):
        for path, _ in archived(root / f"stage{n}"):
            for line in path.read_text().splitlines():
                declaration = PARAM.fullmatch(line.strip())
                if declaration and not RESULT_NAME.search(declaration[1]):
                    declared = set(quantities(declaration[2]))
                    if declared <= stated:
                        values |= declared
    return values


def prose(root, stage, expected):
    for n in range(1, min(stage, 3) + 1):
        directory = root / f"stage{n}"
        from .history import archived
        for path, reason in archived(directory):
            yield path, reason
            for value in retired(path, n, expected):
                yield path, value
        for path in prose_files(directory):
            family = base(path)
            if family == directory / "lock.json":
                # integrity() binds every lock version to a PASS. Only approval is free text.
                yield path, read(path)["approval"] or ""
            elif n <= 2 and family.name == "mode_records.json":
                from . import modes
                for value in modes.disclosure(read(path)):
                    yield path, value
            elif n == 2 and family in (root / lineage.FAMILY, root / lineage.SUPERSEDED):
                continue  # All versions checked independently by validate_prelock.
            elif n == 2 and path.suffix == ".json":
                require(family.name in ("stage2_catalog.json", "stage2_profile.json")
                        and json.dumps(read(path), sort_keys=True) == expected,
                        f"{path.name} differs from schema-only catalog")
            elif n == 3 and family in (directory / "adversarial.json", directory / "sensitivity.json"):
                from pathlib import Path
                from gates import sensitivity
                if path == newest(versions(family)):
                    if family.name == "sensitivity.json":
                        sensitivity.check_record(Path(root))
                    else:
                        data, _ = sensitivity.declaration(Path(root))
                        for value in sensitivity.disclosure(data):
                            yield path, "Design text " + " ".join(value.split())
            elif n == 3 and family.name in MODE_FILES:
                from . import modes
                if path == newest(versions(family)):
                    for value in modes.disclosure(read(path)):
                        yield path, value
            elif n == 3 and family == directory / "plausible_ranges.json":
                from pathlib import Path
                from gates import fragility
                if path == newest(versions(family)):
                    # Validate the original bytes, never prose-normalized JSON.
                    d = fragility.declaration(Path(root))
                    for value in fragility.disclosure(d):
                        yield path, "Design text " + " ".join(value.split())
            elif n == 3 and (family.parent == directory and family.name in FIXTURES or path.suffix.lower() in CODE):
                continue
            else:
                yield path, str(read(path)) if path.suffix.lower() == ".json" else path.read_text()
    logs = root / "logs"
    evidence = set()
    for path in files(logs):
        if path.suffix.lower() != ".json":
            continue
        data = read(path)
        if capture_metadata(logs, path, data):
            evidence.update(path.with_suffix(ext) for ext in (".stdout", ".stderr", ".prompt", ".strace"))
        else:
            yield path, str(data)
    for path in prose_files(logs):
        if path.suffix.lower() != ".json" and path not in evidence:
            yield path, path.read_text()


def check_statistics(body, allowed, brief, expected, label, hint="", *, workflow=False):
    if workflow:
        body = WORKFLOW.sub(" ", body)
        # Narrow business idioms only. Counts and fractions still go through the scanner.
        body = re.sub(r"\b(?:one of the following|one or two options|two alternatives|"
                      r"(?:non-)?zero (?:threshold|cutoff|tolerance)|interval excludes zero)\b", " ", body, flags=re.I)
    for token in quantities(body):
        if re.fullmatch(r"[+-]?\d*\.\d+", token) and any(
                re.fullmatch(r"[+-]?\d+(?:\.\d+)?%", other) and Decimal(other[:-1]) / 100 == Decimal(token)
                for other in allowed):
            continue
        require(token in allowed, f"{label}: possible live statistic {token!r}{hint}")
    for match in STAT.finditer(body):
        require(match[0].lower() in brief.lower() or match[0].lower() in expected.lower(),
                f"{label}: possible live statistic {match[0]!r}")


def validate(root, stage=2, approval=None):
    rounds = root / "logs/stakeholder"
    first = root / "stage1"
    families = ("stage1_decision.md", "stage1_framing.md")
    sources = [latest(rounds, "stage1.md")]
    for name in families:
        family = versions(first / name)
        if family:
            sources.append(newest(family))

    names = ("stage2_catalog.json", "stage2_profile.json")
    if stage >= 2:
        directory = root / "stage2"
        latest(directory, "stage2_question.md", "stage2_framing.md")
        require(any(base(p).name in names for p in directory.glob("*.json")), "missing catalog")
    schema = catalog(root)
    if stage >= 2 and lineage.enabled(root):
        lineage.validate_prelock(root, schema)
        lineage.check_meaning_lock(root, candidate=stage == 2, schema=schema)
    expected = json.dumps(schema, sort_keys=True)
    brief = (root / "input/brief.md").read_text()
    allowed = set(quantities(brief)) | set(quantities(expected))
    for source in sources:
        for line in source.read_text().splitlines():
            declaration = PARAM.fullmatch(line.strip())
            if declaration:
                allowed.update(quantities(declaration[2]))

    hint = (". Record the Stakeholder's corrected value on a whole PARAM <name> <value> line "
            "in the latest Stage 1 round or decision before locking" if stage == 1 else "")
    artifacts = ([(root / f"stage{stage}/lock.json", approval)] if approval is not None
                 else prose(root, stage, expected))
    archive_only = allowed | retired_values(root, stage, brief)
    for path, body in artifacts:
        # An archived PARAM authorizes archived text alone, and only a value someone stated on record.
        old = path.relative_to(root).parts[1:2] == ("history",)
        if hasattr(root, "scan_approval") and base(path) in (root / "stage1/lock.json", root / "stage2/lock.json"):
            body = root.scan_approval(path.parent.name, body)
        for line in body.splitlines():
            declaration = not old and PARAM.fullmatch(line.strip())
            if declaration:
                require(not RESULT_NAME.search(declaration[1]), f"{path.name}: result PARAM forbidden: {line}")
                continue
            if path.is_relative_to(root / "stage3"):
                line = DESIGN_TOKEN.sub(" ", line)
                line = re.sub(r"^TOLERANCE +\w+ +[0-9.eE+-]+ +", "", line)
            check_statistics(line, archive_only if old else allowed, brief, expected, path.name,
                             "" if old else hint, workflow=True)
