"""Read only SQLite schema metadata. Validate profiles against that exact schema."""
import json
import re
import sqlite3
from contextlib import closing

from gates.common import sha256_file
from .files import base, files, latest, newest, next_path, read, require, save, versions


def catalog(root):
    db = root / "input/data.sqlite"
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
            name = obj["name"]
            if obj["type"] in ("table", "view"):
                obj["columns"] = pragma("table_xinfo", name)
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
seventy eighty ninety hundred thousand million billion trillion dozen half quarter""".split())
PARAM = re.compile(r"PARAM\s+[A-Za-z_]\w*\s+(\S+)")
# Also catch count tables and row counts using incidental schema numbers (e.g. 0).
STAT = re.compile(r"\b[\d,]+\s+(?:\w+\s+)?(?:rows?|picks?|records?|duplicates?|nulls?|observations?)\b"
                  r"|(?:^|[|,])\s*(?:count|frequency|n)\s*(?:[|,]|$)", re.I)


def quantities(text):
    for match in TOKEN.finditer(text.casefold()):
        token = match[0]
        if any(c.isdigit() for c in token) or token.lstrip("+-").rstrip("s") in WORDS:
            yield token


def validate(root, stage=2):
    rounds = root / "logs/stakeholder"
    first = root / "stage1"
    families = ("stage1_decision.md", "stage1_framing.md")
    sources = [latest(rounds, "stage1.md")]
    paths = list(rounds.glob("stage1*.md"))
    for name in families:
        family = versions(first / name)
        if family:
            sources.append(newest(family))
            if stage == 1:
                paths.extend(family)

    names = ("stage2_catalog.json", "stage2_profile.json")
    if stage == 2:
        directory = root / "stage2"
        latest(directory, "stage2_question.md", "stage2_framing.md")
        require(any(base(p).name in names for p in directory.glob("*.json")), "missing catalog")
        paths.extend(p for p in files(directory) if base(p) != directory / "lock.json")
        paths.extend(rounds.glob("stage2*.md"))

    expected = json.dumps(catalog(root), sort_keys=True)
    brief = (root / "input/brief.md").read_text()
    allowed = set(quantities(brief)) | set(quantities(expected))
    for source in sources:
        for line in source.read_text().splitlines():
            declaration = PARAM.fullmatch(line.strip())
            if declaration:
                allowed.update(quantities(declaration[1]))

    hint = (". Record the owner's corrected value on a whole PARAM <name> <value> line "
            "in the latest Stage 1 round or decision before locking" if stage == 1 else "")
    for path in paths:
        if path.name.endswith(".json"):
            require(base(path).name in names and json.dumps(read(path), sort_keys=True) == expected,
                    f"{path.name} differs from schema-only catalog")
            continue
        for line in path.read_text().splitlines():
            if PARAM.fullmatch(line.strip()):
                continue
            for token in quantities(line):
                require(token in allowed, f"{path.name}: possible live statistic {token!r}{hint}")
            for match in STAT.finditer(line):
                require(match[0].lower() in brief.lower() or match[0].lower() in expected.lower(),
                        f"{path.name}: possible live statistic {match[0]!r}")
