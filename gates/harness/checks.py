"""Slim stage checks, applied to the latest numbered artifacts."""
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from gates import lineage, root_cause, commitments, sensitivity, fragility, holds, lock_mode, review_identity, stage1_advisor
from gates.common import sha256_file
from . import catalog, modes
from .files import base, capture_files, files, latest, next_path, read, require, same_moment, save, versions, v31
from .tracks import expected, run_tracks


def date_rule(directory):
    for p in files(directory):
        if p.suffix.lower() not in (".sql", ".py", ".r", ".md") or p != versions(base(p))[-1]:
            continue
        sql = re.sub(r"/\*.*?\*/|--[^\n]*", " ", p.read_text(), flags=re.S)
        for m in re.finditer(r"""\bstrftime\s*\(\s*['"](?:%[YmdHMSjWwsJfGUVuIek])+['"]\s*,""", sql, re.I):
            depth = 1
            for token in re.finditer(r"""'(?:''|[^'])*'|"(?:""|[^"])*"|[()]""", sql[m.end():]):
                depth += (token[0] == "(") - (token[0] == ")")
                if not depth:
                    end = m.end() + token.end()
                    break
            require(not depth and re.search(r"\bcast\s*\(\s*$", sql[:m.start()], re.I)
                    and re.match(r"\s+as\s+integer\s*\)", sql[end:], re.I),
                    f"{p.name}: CAST numeric strftime AS INTEGER")


def review(root, stage, label, subjects, gate_time):
    directory = root / f"stage{stage}"
    logs = root / "logs/reviews"
    names = {base(p).stem for p in logs.glob(f"stage{stage}_*.json")}
    for path in directory.glob(f"stage{stage}_*_{label}*.md"):
        stem = base(path).stem
        if stem.endswith("_" + label):
            names.add(stem.removesuffix("_" + label))
    require(names, f"missing {label}")
    for name in sorted(names):
        require(name in (f"stage{stage}_claude", f"stage{stage}_codex"), "unknown reviewer")
        path = latest(directory, f"{name}_{label}.md")
        meta = latest(logs, f"{name}.json")
        data, stdout = capture_files(meta, (name.split("_")[1], review_identity.ROLES[stage]))
        start = data["start_epoch_ns"]
        require(type(start) is int and 0 < start < gate_time and same_moment(data["start"], start)
                and path.stat().st_mtime_ns < gate_time, "review must precede gate")
        require(path.read_bytes().removesuffix(b"\n") == stdout.read_bytes().removesuffix(b"\n"),
                f"{path.name} differs from captured stdout")
        body = path.read_text().strip()
        if stage == 3 and modes.declaration(root):
            modes.review(body, modes.declaration(root))
        positive = re.sub(r"\b(?:no|without)\s+(?:a\s+)?waivers?\b", "", body, flags=re.I)
        require(not re.search(r"waiv(?:ers?|ed|ing|e)\b|parent\s+ruling", positive, re.I),
                f"waiver note in {path.name} cannot replace review")
        require(body and body.splitlines()[0].strip() == "VERDICT: PASS", f"{path.name}: expected VERDICT: PASS")
        for p in subjects:
            require(p.stat().st_mtime_ns < min(start, path.stat().st_mtime_ns), f"{label} must follow {p.name}")
            require(re.search(r"\b" + sha256_file(p) + r"\b", body, re.I), f"{label} missing hash of {p.name}")


_DATE = re.compile(r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
                   r"aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+"
                   r"(?:0?[1-9]|[12]\d|3[01])\b(?![.%]\d|%)", re.I)
_SMALL_COUNT = re.compile(r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+"
                          r"(?:days?|weeks?|months?|years?|hours?|accounts?|sites?|teams?|stores?)\b", re.I)


_DATA_COUNT = re.compile(r"\b(?:rows?|records?|picks?|duplicates?|nulls?|observations?)\b", re.I)


def conversation_line(line, historical, dates=()):
    """Only relax the log view. Never hide count tables or database counts."""
    if catalog.STAT.search(line):
        return line
    if _DATA_COUNT.search(line):
        # Mask only the rejected historical limit. Scan every later number verbatim.
        rejection = re.fullmatch(
            r"\[STAKEHOLDER\] (?:no,? )?(\d+(?:\.\d+)?%) "
            r"(?:of (?:the )?(?:records|rows) missing|missing (?:records|rows)) "
            r"is too (?:loose|strict|lenient|permissive)(?: for us)?"
            r"(?:[.!;,] +(?:use|make it) +\d+(?:\.\d+)?%(?: instead)?)?[.!]?", line, re.I)
        if rejection and stage1_advisor.numbers(rejection[1]) & historical:
            return line[:rejection.start(1)] + "prior" + line[rejection.end(1):]
        return line
    for day in dates:
        cited = date.fromisoformat(day)
        for form in (day, f"{cited:%B} {cited.day}, {cited.year}"):
            line = re.sub(r"(?<![\w.])" + re.escape(form) + r"(?![\w%]|[.]\d)", "date", line, flags=re.I)
    if reply := stage1_advisor.REPLY.fullmatch(line):
        historical = historical | stage1_advisor.parameters(reply[1])[1]
        # Distinguish a prior suggestion from what the executive kept.
        prior = re.split(r"\bbut (?:keep|stick with)\b", reply[1], maxsplit=1, flags=re.I)
        if len(prior) == 2:
            historical |= stage1_advisor.numbers(prior[0]) - stage1_advisor.numbers(prior[1])
        line = re.sub(r"\b(?:this|next|last) quarter\b|\b\d+ \w+ last (?:year|month|quarter)\b",
                      "context", line, flags=re.I)
    if historical:
        line = catalog.TOKEN.sub(lambda m: "prior" if stage1_advisor.numbers(m[0]) & historical else m[0], line)
    return _SMALL_COUNT.sub("counted", _DATE.sub("date", stage1_advisor.IDIOM.sub("choice", line)))


def approval_prose(words):
    """The 'one' in a choice is not a count. Keep all other catalog tokens."""
    return stage1_advisor.IDIOM.sub("choice", words)


_NUMBER = re.compile(r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(%|x)?", re.I)
_PCT_NAME = re.compile(r"(?:^|_)(?:pct|percent|rate|share|threshold|ceiling)(?:$|_)", re.I)
_MULT_NAME = re.compile(r"(?:^|_)(?:ratio|mult|factor|times)(?:$|_)", re.I)
_DUR_NAME = re.compile(r"(?:^|_)(?:day|days|week|weeks|month|months|year|years|hour|hours|min|mins|sec|secs)(?:$|_)", re.I)
_DUR_WORD = re.compile(r"^[ \t-]*(?:days?|weeks?|months?|years?|hours?|minutes?|seconds?)\b", re.I)


def numeric_parameters(root):
    """Collect allowed (Decimal, unit) pairs so cross-unit leaks (e.g. 90 days -> 90%) are rejected."""
    values = set()

    def add_brief(text):
        for match in catalog.TOKEN.finditer(text):
            token = match[0]
            num = _NUMBER.fullmatch(token)
            if not num:
                continue
            val = Decimal(num[1].replace(",", ""))
            unit = (num[2] or "").lower()
            if unit:
                values.add((val, unit))
            else:
                values.add((val, ""))
                tail = text[match.end():match.end() + 24]
                if re.match(r"^[ \t]+percent\b", tail, re.I):
                    values.add((val, "%"))
                elif re.match(r"^[ \t]+(?:times|fold)\b", tail, re.I):
                    values.add((val, "x"))
                elif _DUR_WORD.match(tail):
                    values.add((val, "duration"))

    def add_param(param_name, raw):
        for token in catalog.quantities(raw):
            num = _NUMBER.fullmatch(token)
            if not num:
                continue
            val = Decimal(num[1].replace(",", ""))
            unit = (num[2] or "").lower()
            if unit:
                values.add((val, unit))
            else:
                values.add((val, ""))
                if _DUR_NAME.search(param_name):
                    values.add((val, "duration"))
                elif _PCT_NAME.search(param_name):
                    values.add((val, "%"))
                elif _MULT_NAME.search(param_name):
                    values.add((val, "x"))

    add_brief((root / "input/brief.md").read_text())
    for name in (stage1_advisor.LOG, "stage1/stage1_decision.md", "stage1/stage1_framing.md"):
        family = versions(root / name)
        if family:
            for line in family[-1].read_text().splitlines():
                if declaration := catalog.PARAM.fullmatch(line.strip()):
                    add_param(declaration[1], declaration[2])
    return values


def scan_prose(body, allowed):
    """Normalize whole tokens only when value AND unit match. Leave count evidence and declarations verbatim."""
    def replace_line(line):
        def replace(match):
            number = _NUMBER.fullmatch(match[0])
            if not number:
                return match[0]
            val = Decimal(number[1].replace(",", ""))
            unit = (number[2] or "").lower()
            if unit:
                return "parameter" if (val, unit) in allowed else match[0]
            tail = line[match.end():match.end() + 24]
            if re.match(r"-(?:days?|weeks?|months?|years?|hours?|minutes?|seconds?)\b", tail, re.I):
                if (val, "duration") in allowed or (val, "") in allowed:
                    return "parameter"
                return match[0]
            return "parameter" if (val, "") in allowed else match[0]
        return catalog.TOKEN.sub(replace, line)

    lines = []
    for line in body.splitlines():
        if not (catalog.PARAM.fullmatch(line.strip()) or catalog.STAT.search(line)):
            line = replace_line(stage1_advisor.MODEL_OR_VERSION.sub("model", line))
        lines.append(line)
    return "\n".join(lines)


def catalog_root(root, stage):
    """Keep offer-only tokens local to the round, including on later rescans."""
    allowed = numeric_parameters(root)
    current_log = str(latest(root / "logs/stakeholder", "stage1.md").relative_to(root))

    current = {"stage1": {current_log}}
    if stage >= 2:
        question = latest(root / "stage2", "stage2_question.md", "stage2_framing.md")
        rounds = versions(root / "logs/stakeholder/stage2.md")
        current["stage2"] = {str(p.relative_to(root)) for p in [question, *rounds[-1:]]}

    class CatalogPath(type(Path())):
        def rglob(self, pattern, **kwargs):
            for path in super().rglob(pattern, **kwargs):
                # Integrity still checks historical locks against their original inputs.
                if (path.parent.parent == root and path.parent.name in current
                        and base(path).name == "lock.json" and not path.is_symlink()):
                    artifacts = {item["path"] for item in read(path)["artifacts"]}
                    if not current[path.parent.name] <= artifacts:
                        continue
                yield path

        def read_text(self, *args, **kwargs):
            body = super().read_text(*args, **kwargs)
            if base(self) != root / stage1_advisor.LOG:
                return body if self == root / "input/brief.md" else scan_prose(body, allowed)
            lines = []
            blocks = stage1_advisor.captured_blocks(body)
            historical, dates = set(), set()
            view = frozen_view(root)
            for raw in body.splitlines():
                offer = stage1_advisor.POINT.fullmatch(stage1_advisor.plain_line(raw))
                if offer and offer[2].startswith(("PROPOSED from LEDGER:", "PROPOSED from INDEX:")):
                    _, day, _ = stage1_advisor.history_source(offer[2], view)
                    historical.update(stage1_advisor.numbers(offer[3]))
                    dates.add(day)
            for block in blocks[:-1]:
                historical.update(stage1_advisor.numbers("\n".join(block)))
            if blocks:
                recap = stage1_advisor.Recap.read(blocks[-1])
                historical -= recap.values[0]
                dates = {day for day in dates if not stage1_advisor.numbers(day) <= recap.values[0]}
            for line in body.splitlines():
                line = stage1_advisor.plain_line(line)
                point = stage1_advisor.POINT.fullmatch(line.strip())
                if point and point[2].startswith(("PROPOSED from ", "INDEX:", "SOURCE:")):
                    # Check the point on its own too, so a leading "count," survives the tag.
                    lines.extend(m[0] for m in catalog.STAT.finditer(point[3]))
                    if catalog.STAT.search(point[2]):
                        lines.append(point[2])
                elif re.match(r"\s*(?:Choice [A-Z]:|\[STAKEHOLDER\]|Frame:|Numbers:|Exclusions:|Confirm to lock:) ", line):
                    lines.append(conversation_line(line, historical, dates))
                else:
                    lines.append(line)
            return scan_prose("\n".join(lines), allowed)

        def scan_approval(self, directory, words):
            if directory == "stage1":
                words = approval_prose(words)
            return scan_prose(words, allowed)

    return CatalogPath(root)


def frozen_view(root):
    paths = versions(root / commitments.SNAPSHOT)
    if paths:
        require(not paths[-1].is_symlink() and paths[-1].stat().st_mode & 0o777 == 0o444,
                "expected read-only commitments view")
        return commitments.checked_view(read(paths[-1]))


def business_rule(content):
    # Only a capital letter labels a mode. "Which mode a rider prefers" is ordinary business language.
    internal = re.search(r"\b(?:[Mm]ode[ \t]+[AB]|(?i:model_decision|ml_design|harness\s+action|mode_records|ml_mode|"
                         r"stage\d+/[\w.-]+\.json|gates\.harness))\b", content)
    require(not internal, "Stage 1 decision must state only the business rule. Remove tooling reference "
            + (internal[0] if internal else ""))


def stage1_content(directory):
    """Use the same decision and current declarations at both sides of the handoff."""
    families = ("stage1_decision.md", "stage1_framing.md")
    decision = latest(directory, *families)
    # The catalog also admits declarations from the other family's current file.
    content = [decision.read_text()]
    for name in families:
        if directory / name != base(decision) and versions(directory / name):
            content.extend(line for line in latest(directory, name).read_text().splitlines()
                           if catalog.PARAM.fullmatch(line.strip()))
    return "\n".join(content)


SKIP = "STAGE2_CHECK: no_surprise_skip"


def _schema_tables(catalog_dict):
    tables = {}
    for obj in catalog_dict.get("objects", []):
        if obj.get("type", "table") in ("table", "view") and not obj.get("unreadable"):
            tables[lineage.identifier(obj["name"])] = {lineage.identifier(col["name"]) for col in obj.get("columns", [])}
    extra = catalog_dict.get("tables", {})
    if isinstance(extra, list):
        extra = {item["name"]: item for item in extra}
    for name, columns in extra.items():
        if isinstance(columns, dict):
            columns = columns.get("columns", [])
        tables[lineage.identifier(name)] = {lineage.identifier(str(col["name"] if isinstance(col, dict) else col)) for col in columns}
    for source in catalog_dict.get("sources", {}).values():
        for name, fields in _schema_tables(source).items():
            tables.setdefault(name, set()).update(fields)
    return tables


def split_name(name, tables):
    """Split a written `table.field` into (table, field). The table is "" for a bare field.

    Names such as Sepal.Length hold dots themselves, so the catalog decides where a table ends."""
    for i, char in enumerate(name):
        if char == "." and name[i+1:] in tables.get(name[:i], ()):
            return name[:i], name[i+1:]
    if any(name in fields for fields in tables.values()):
        return "", name
    owner, _, field = name.rpartition(".")
    return owner, field


def in_catalog(name, is_table, tables):
    owner, field = split_name(name, tables)
    if is_table and (not owner or name in tables):
        return name in tables
    return field in tables.get(owner, ()) if owner else any(field in fields for fields in tables.values())


def declared_names(stage1_decision_text, tables):
    """Read the Stage 1 declarations. A note after a catalog name, as in "delay (minutes)", is not part of the name."""
    for name, is_table in declarations(stage1_decision_text):
        plain = re.sub(r"[ `*]*\([^()]*\)$", "", name)
        noted = not in_catalog(name, is_table, tables) and in_catalog(plain, is_table, tables)
        yield plain if noted else name, is_table


def declarations(stage1_decision_text):
    clean_text = stage1_decision_text.replace("**", "")
    lines = clean_text.splitlines()
    for idx, raw_line in enumerate(lines):
        m = re.search(r"\brequired[ _]+(tables?|fields?|columns?)(?:[ \t]*[:=][ \t]*|[ \t]+|[ \t]*$)([^\n;]*)$", raw_line, re.I)
        if not m:
            continue
        kind, inline = m[1].lower(), m[2].strip()
        items = []
        if inline:
            items.extend(re.split(r",|\band\b", inline))
        else:
            for nxt in lines[idx + 1:]:
                bullet = re.match(r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+(.+)", nxt)
                if not bullet:
                    if nxt.strip():
                        break
                    continue
                items.extend(re.split(r",|\band\b", bullet[1]))
        for item in items:
            name = lineage.identifier(item.strip(" .`*"))
            if not name:
                continue
            yield name, kind.startswith("table")


def _declared_schema_checks(stage1_decision_text, tables):
    """Return (checked_count, has_missing) for Stage 1 schema references."""
    fields = set().union(*tables.values()) if tables else set()
    checked = 0
    for name, is_table in declared_names(stage1_decision_text, tables):
        checked += 1
        if not in_catalog(name, is_table, tables):
            return checked, True
    if checked == 0:
        for ident in re.findall(r"`([A-Za-z_][\w.]*)`", stage1_decision_text):
            low = lineage.identifier(ident)
            if low in tables or low in fields:
                checked += 1
    return checked, False


def detect_stage2_material_surprise(stage1_decision_text, catalog_dict, notes=""):
    """Check explicit required identifiers against schema metadata, never live rows."""
    tables = _schema_tables(catalog_dict)
    _, missing = _declared_schema_checks(stage1_decision_text, tables)
    if missing:
        return True
    clean = re.sub(r"\bno (?:material |structural )?(?:surprises?|mismatches?|issues?|missing (?:fields?|tables?|columns?))\b",
                   "", notes, flags=re.I)
    return bool(re.search(r"\b(?:surprises?|missing (?:required )?(?:[\w.`]+ )?(?:table|field|column)s?|mismatches?|"
                          r"absent|unexpected|unavailable|incompatible|changed grain|different grain|"
                          r"not found|(?:is|are) missing|does not exist|schema drift|grain changed|structural (?:change|issue)|"
                          r"(?:table|column|field) [\w.`]+ missing)\b",
                          clean, re.I))


def stage2_skip(text):
    if not re.search(r"STAGE2_CHECK", text, re.I):
        return False
    require(re.fullmatch(re.escape(SKIP) + r"\nSchema confirmed: [^\r\n]+", text.strip()),
            "invalid Stage 2 skip record")
    return True


_SKIP_ERROR = ("no_surprise_skip is not allowed because "
               "a brief Stage 2 surprise round with the Stakeholder is required.")


ROWS_WHERE = re.compile(r"rows where\s+", re.I)
POPULATION = re.compile(r"^[^\S\n]*(?:[-*+]\s+)?(?:Across (rows where [^:\n]+|[^:\n]+ rows)|"
                        r"[\w-]+ missingness rates \(denominator: ([^)\n]+)\)):[^\S\n]*(.*)", re.I | re.M)


def field_populations(question):
    """List each declared denominator with the text naming its fields."""
    found = []
    target = None
    for line in question.replace("**", "").expandtabs().splitlines():
        body = line.lstrip()
        indent = len(line) - len(body)
        match = POPULATION.match(line)
        if match:
            target = [match[3]]
            header_indent = indent
            found.append(((match[1] or match[2]).replace("`", "").strip(), target))
        elif target is not None:
            if not body or body.startswith("#") or indent <= header_indent:
                target = None
            else:
                target.append(body)
    result = []
    for denominator, lines in found:
        text = "\n".join(lines)
        # Marked names keep nearby prose such as "completed flights" from naming a field.
        marked = re.findall("`([^`]+)`", text) if ROWS_WHERE.match(denominator) else []
        result.append((denominator, "\n".join(marked) or text))
    return result


def mentions(text, tables):
    """Find each field name in text. Yield the table written before it or None, the name, and the match.

    A name before a dot is a table, even when a column shares it. A source ID can add a hyphen to a table name.
    Two columns can differ only in the case of an accented letter. Without an exact match, the other spelling counts."""
    names = set().union(*tables.values())
    owners = "|".join([re.escape(t) for t in sorted(tables, key=len, reverse=True) if not re.fullmatch(r"\w+", t)] + [r"\w+"])
    for name in names:
        # Preserve the actual SQL identifier. Accept omitted padding only if no exact spelling takes precedence.
        spelling = name.strip() if name.strip() and name.strip() not in names else name
        for match in re.finditer(rf"(?:(?<!\w)({owners})\.)?(?<!\w){re.escape(spelling)}(?!\.?\w)", text, re.I):
            whole = lineage.identifier(match[0])
            written = whole[len(match[1]) + 1:] if match[1] else whole
            if match[1] and whole in names:  # Sepal.Length names one column, not the length of a table.
                continue
            if written == name or written not in names:
                yield match[1] and lineage.identifier(match[1]), name, match


# An ordinary word such as "remarks" can equal a column name. Names like delay_min or ArrDelay cannot be prose.
_PLAIN_WORD = re.compile(r"[A-Za-z][a-z]*")


def missingness_scope(question, tables, declared, covered, selectors):
    """Return the (table, field) pairs to check over every row.

    A name written with its table means that table alone. A bare name means every table that has the field,
    unless the question or Stage 1 names its table or a condition line already covers it."""
    def homes(fields):
        return {(table, field) for table in tables for field in fields if field in tables[table]}

    def named(text, listed=False, conditions=()):
        """Split the names in text into (table, field) pairs and bare fields. An unknown table counts as bare.

        Once the text marks its fields, an unmarked ordinary word is not one of them. In a list of fields it still
        counts when it stands alone between commas. A bare name inside a condition is left out, because selectors
        holds it for the tables of its line."""
        spans = [m.span() for m in re.finditer("`[^`]+`", text)]
        found = [(owner, field, match, any(start < match.start() < end for start, end in spans))
                 for owner, field, match in mentions(text, tables)]

        def alone(match):
            return (listed and re.search(r"(?:^|[\n,;:]|\band)\s*$", text[:match.start()], re.I)
                    and re.match(r"\s*(?:$|[\n,;.]|and\b)", text[match.end():], re.I))
        if any(marked for *_, marked in found):
            found = [row for row in found if row[3] or not _PLAIN_WORD.fullmatch(row[2][0]) or alone(row[2])]
        pairs = {(owner, field) for owner, field, *_ in found if field in tables.get(owner, ())}
        return pairs, {field for owner, field, match, _ in found if (owner, field) not in pairs
                       and not any(start <= match.start() < end for start, end in conditions)}

    whole, subset = [], []
    for denominator, text in field_populations(question):
        # Unknown denominators cannot establish a conditional exemption.
        conditional = re.fullmatch(
            r"(?:all\s+)?(?:(?:eligible|non-cancell?ed(?: emergency)?) rows|"
            r"conducted searches(?:\s+search_conducted\s*=\s*1)?)", denominator, re.I)
        if not ROWS_WHERE.match(denominator):  # Feasibility scores those fields within their own rows instead.
            (subset if conditional else whole).append(text)
    all_rows, all_rows_bare = named("\n".join(whole), listed=True)
    unscored, unscored_bare = named("\n".join(subset), listed=True)

    # A quoted category equal to a column name does not request a check on that column.
    prose = re.sub(r"\brows where [^:\n]+:", lambda m: re.sub(r"([\x27\x22]).*?\1", "", m[0]),
                   question.replace("**", ""), flags=re.I)
    cited, cited_bare = named(prose, conditions=[m.span(1 if m[1] else 2) for m in POPULATION.finditer(prose)
                                                 if ROWS_WHERE.match((m[1] or m[2]).replace("`", "").strip())])

    first, first_bare = set(), set()
    for name, is_table in declared.items():
        if not is_table:
            pairs, bare = named(name)
            first |= pairs
            first_bare |= bare if not split_name(name, tables)[0] else set()

    def fields(pairs):
        return {field for _, field in pairs}
    grounded = fields(cited | all_rows)
    scope = (all_rows | homes(all_rows_bare - fields(first))
             | {(table, field) for table, field in first if field in all_rows_bare})
    rest = (cited | first | selectors | homes(first_bare - grounded)
            | homes(cited_bare - grounded - fields(first | covered))) - covered
    if (all_rows or all_rows_bare) and (unscored or unscored_bare):
        rest -= unscored | homes(unscored_bare)
    return scope | rest


def _check_skip_flags(schema):
    def check_flags(item):
        for key in ("surprises", "conflicts", "ambiguities", "data_quality_flags"):
            if isinstance(item.get(key), list) and item[key]:
                location = f" on {item['name']}" if "name" in item else ""
                raise ValueError(f"{_SKIP_ERROR} Recorded {key}{location}.")

    check_flags(schema)
    for obj in schema.get("objects", []):
        check_flags(obj)
        for col in obj.get("columns", []):
            check_flags(col)


def check_schema_confirmation(root, reason):
    directory = root / "stage2"
    schema = read(latest(directory, "stage2_catalog.json", "stage2_profile.json"))
    decision = stage1_content(root / "stage1")
    tables = _schema_tables(schema)
    checked, missing = _declared_schema_checks(decision, tables)
    require(not missing, "material schema surprise requires a Stakeholder check")
    require(checked > 0, "Stage 2 skip requires at least one declared Stage 1 table or field to verify against the schema")
    notes = [reason] + [p.read_text() for p in catalog.prose_files(directory) if p.suffix != ".json"]
    require(not detect_stage2_material_surprise(decision, schema, "\n".join(notes)),
            "material schema surprise requires a Stakeholder check")
    _check_skip_flags(schema)


def record_stage2_no_surprise_skip(root, reason):
    root = Path(root)
    reason = reason.strip()
    require(reason and not re.search(r"[\r\n]", reason), "give a one-line schema confirmation")
    require(not versions(root / "logs/stakeholder/stage2.md"),
            "cannot skip Stage 2 after an earlier Stage 2 log exists")
    check_schema_confirmation(root, reason)
    return save(next_path(root / "logs/stakeholder/stage2.md"),
                f"{SKIP}\nSchema confirmed: {reason}\n".encode())


def locked_holds(text):
    section = False
    for line in text.splitlines():
        line = line.strip().replace("**", "")
        if line.startswith("#"):
            section = bool(re.match(r"^##\s+(?:Operational )?Holds\b", line, re.I))
        bullet = re.match(r"(?:[-*+] |\d+[.)] )(.+)", line)
        body = bullet[1].strip() if bullet else line
        if re.match(r"HOLD:", body, re.I):
            body = body.partition(":")[2].strip()
        elif not (section and bullet):
            continue
        if not _NONE_ITEM.match(body) and not re.fullmatch(
                r"No (?:operational )?(?:holds|restrictions)(?: apply| found)?\.?", body, re.I):
            yield body


LIMITS_HEADING = re.compile(
    r"^#+\s+(?:Limits|Limitations|Caveats|What (?:Is|Isn['’]t) Unproven|What (?:Is Not|Isn['’]t) Proven)\b",
    re.I)
LIMIT = re.compile(r"\b(?:non[- ]?causal|unproven|limitations?|caveats?|cannot (?:infer|establish|prove|"
                   r"determine|evaluate|attribute|rule out)|(?:doesn['’]t|does not) prove|"
                   r"(?:no|not|without) (?:a )?(?:causal|causality|causation|prove|establish|demonstrate|evidence|proven)|"
                   r"correlation only|descriptive only|observational only|what (?:isn['’]t|is not) proven)\b"
                   r"|^(?:#+\s+)?Limits(?:\s|:|$)", re.I | re.M)
_NO_LIMITS = re.compile(r"\b(?:no|zero|without) (?:material )?(?:limitations?|caveats?|limits)\b|^(?:Limits|Limitations|Caveats):\s*(?:none(?: found)?|n/?a)\.?$", re.I | re.M)
_NONE_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])?\s*(?:none(?: found)?|n/?a)\.?$", re.I)
_REVERSAL = re.compile(r"(?<![a-z])(?:cut|cutting|reduce|reduced|reducing|lower|lowered|lowering|remove|removed|removing|drop|dropped|dropping|eliminate|eliminated|eliminating|waive|waived|waiving|suspend|suspended|suspending)(?![a-z])", re.I)
_NEGATION = re.compile(r"\b(?:do not|don['’]t|will not|won['’]t|never|cannot|can['’]t|must not|shall not|not be|no |without|untouched|unchanged)\b", re.I)


def has_substantive_limits_disclosure(conclusion):
    lines = conclusion.splitlines()
    for i, line in enumerate(lines):
        if LIMITS_HEADING.match(line.strip()):
            for nxt in lines[i + 1:]:
                stripped = nxt.strip()
                if stripped.startswith("#"):
                    break
                if stripped and not _NO_LIMITS.search(stripped) and not _NONE_ITEM.match(stripped):
                    return True
            return False
    cleaned = _NO_LIMITS.sub(" ", conclusion)
    return bool(LIMIT.search(re.sub(r"^#+\s+Limits\b.*$", "", cleaned, flags=re.I | re.M)))


def hold_terms(text):
    ignore = set("the and for with any are must stay remain remains keep cannot untouched unchanged change changes "
                 "during under not should only from this that will shall preserve locked rules rule".split())
    return {word.removesuffix("s") for word in re.findall(r"[a-z]+|\d+", text.lower())
            if (len(word) > 2 or word.isdigit()) and word not in ignore}


def _hold_numbers(text):
    # Restatements can use arbitrary units. Keep structured hold inference stricter.
    text = re.sub(r"(?<=\d)(?=[^\W\d_])", " ", text)
    return {m[0].replace(",", "") for m in holds.NUMBER.finditer(text)}


def _line_carries_hold(hold, h_terms, unique, line, l_terms):
    h_nums = _hold_numbers(hold)
    if h_nums:
        l_nums = _hold_numbers(line)
        if not (h_nums <= l_nums):
            return False
        if l_nums - h_nums:
            amount = r"[$£€¥]?\s*\d[\d,]*(?:\.\d+)?(?:\s*%|\s*[a-z]+)?"
            for change in re.finditer(rf"\bfrom\s+({amount})\s+to\s+{amount}(?!\w)", line, re.I):
                if _hold_numbers(change[1]) & h_nums:
                    return False
    h_rev = {m.group(0).lower()[:3] for m in _REVERSAL.finditer(hold)}
    l_rev = {m.group(0).lower()[:3] for m in _REVERSAL.finditer(line)}
    if l_rev - h_rev:
        return False
    if h_rev and l_rev and _NEGATION.search(hold) and not _NEGATION.search(line):
        return False
    if not h_terms:
        norm_hold = " ".join(re.findall(r"[a-z0-9]+", hold.lower()))
        norm_line = " ".join(re.findall(r"[a-z0-9]+", line.lower()))
        return bool(norm_hold and norm_hold in norm_line)
    return len(h_terms & l_terms) >= min(3, len(h_terms)) and (not unique or bool(unique & l_terms))


def check_stage5_holds_and_limits(root, restrictions=None):
    directory = root / "stage5"
    first = latest(root / "stage1", "stage1_decision.md", "stage1_framing.md").read_text()
    conclusion = latest(directory, "stage5_conclusion.md").read_text()
    data = read(latest_submission(directory))
    holds = list(locked_holds(first) if restrictions is None else restrictions)
    # Match within a single statement. Shared vocabulary cannot by itself
    # discharge two distinct holds (e.g. staffing floors in different districts).
    raw_evidence = conclusion.splitlines() + stage1_advisor.leaf_text(data, keys=True).splitlines()
    evidence = []
    for item in raw_evidence:
        evidence.extend(p for p in re.split(r"(?<=[.!?])\s+", item) if p.strip())
    candidates = [(line, hold_terms(line)) for line in evidence]
    terms = [hold_terms(hold) for hold in holds]
    for i, hold in enumerate(holds):
        unique = terms[i].difference(*terms[:i], *terms[i+1:])
        carried = any(_line_carries_hold(hold, terms[i], unique, line, l_terms)
                      for line, l_terms in candidates)
        require(carried, f"Stage 5 dropped locked hold: {hold}")
    explicit = re.search(r"^##\s+(?:Causal Design|Operational Holds)\b", first, re.I | re.M)
    substantive = len(conclusion.split()) >= 20 or re.search(r"\b(?:recommend|recommendation|evidence shows)\b",
                                                             conclusion, re.I)
    if holds or explicit or substantive:
        require(has_substantive_limits_disclosure(conclusion),
                "Stage 5 conclusion needs a limits or non-causal disclosure")


def latest_submission(directory):
    names = ["stage5_submission.json", "stage5_answer.json", "submission.json"]
    names.extend({base(p).name for p in directory.glob("c[0-9]*.json")
                  if re.fullmatch(r"c\d+\.json", base(p).name)})
    return latest(directory, *names)


def readable(root, stage):
    """Parse the current JSON files that no later check validates."""
    directory = root / f"stage{stage}"
    for p in files(directory):
        if stage == 2 and base(p) == root / lineage.FAMILY:
            continue  # validate_prelock handles malformed superseded drafts and scans all versions.
        if base(p) in (root / "stage3/adversarial.json", root / "stage3/sensitivity.json",
                       root / "stage3/plausible_ranges.json", root / "stage5/holds.json",
                       root / "stage5/fragility.json", root / "stage5/post_hoc_ranges.json"):
            continue
        if p.suffix == ".json" and p == versions(base(p))[-1]:
            read(p)


def design_checks(root, gate_time):
    """List the Stage 3 checks in gate order. Replay reports each one on its own."""
    directory = root / "stage3"

    def truth():
        return expected(latest(directory, "fixtures.json", "stage3_fixtures_expected.json"))

    def files_present():
        fixtures = latest(directory, "fixtures.json", "stage3_fixtures_expected.json")
        design = latest(directory, "stage3_design.md")
        # Stage 4 requires a standalone Track A .sql file that the reviewed design names
        # (S4-5 "missing Track A SQL"); reject a design that omits it before Stage 3 locks.
        require(re.search(r'stage4/[^\s`"\'()\[\]{},;:]+\.sql\b', design.read_text(), re.IGNORECASE),
                "Stage 3 design must declare a standalone stage4/*.sql file for Track A")
        expected(fixtures)

    def reviewed():
        subjects = [p for p in files(directory) if base(p) != directory / "lock.json"
                    and base(p) not in (directory / "stage3_claude_review.md", directory / "stage3_codex_review.md")
                    and p == versions(base(p))[-1]]
        review(root, 3, "review", subjects, gate_time)

    def ranges():
        note = fragility.check_design(root, truth())
        latest(directory, "stage3_fixtures.py")
        return note

    return [("design files", files_present), ("analysis mode", lambda: modes.design(root, truth())),
            ("fragility", ranges), ("sensitivity", lambda: sensitivity.check_design(root)), ("review", reviewed)]


def finish_files(root):
    directory = root / "stage5"
    data = read(latest_submission(directory))
    require(isinstance(data, dict) and data, "empty or invalid submission")
    return latest(directory, "stage5_conclusion.md").read_text(), data


def finish_checks(root, conclusion, data, gate_time):
    """List the Stage 5 checks in gate order. A check introduced after the run's version is None."""
    current = v31(root)
    return [("disclosures", (lambda: finish_disclosures(root, conclusion, data)) if current else None),
            ("independent sweeps", (lambda: fragility.check_independence(root)) if current else None),
            ("holds and limits", lambda: check_stage5_holds_and_limits(root, holds.restrictions(holds.sources(root)))),
            ("analysis mode", lambda: modes.finish(root, conclusion, data)),
            ("fragility", lambda: fragility.check_finish(root, conclusion, data)),
            ("holds", lambda: holds.check_finish(root, gate_time)),
            ("critique", lambda: review(root, 5, "critique", review_identity.subjects(root, 5), gate_time))]


def stage_checks(root, stage, gate_time, approval=None, *, aid=None, replay=False):
    directory = root / f"stage{stage}"
    readable(root, stage)
    if stage in (1, 2):
        modes.records(root, stage)
    if stage == 2:
        record = latest(root / "logs/stakeholder", "stage2.md").read_text()
        if stage2_skip(record):
            require(len(versions(root / "logs/stakeholder/stage2.md")) == 1,
                    "cannot skip Stage 2 after an earlier Stage 2 log exists")
            check_schema_confirmation(root, record)
        if v31(root):  # Stage 5 reports these. Catch an omission before the lock.
            side_metrics(latest(directory, "stage2_question.md", "stage2_framing.md").read_text())
        log = latest(root / "logs/stakeholder", "stage1.md").read_text()
        brief = (root / "input/brief.md").read_text()
        decision = stage1_content(root / "stage1")
        active, discussed = stage1_advisor.check(log, brief, decision, mode=lock_mode.mode(root), view=frozen_view(root))
        # The catalog validates schema JSON and locks separately. Check every
        # current prose artifact, including additional threshold/rule files.
        for path in catalog.prose_files(directory):
            if path.suffix.lower() != ".json":
                stale = (discussed - active) & stage1_advisor.parameters(path.read_text())[0]
                require(not stale, f"{path.name}: Stage 2 uses discarded Stage 1 value: {sorted(stale)}")
    if stage == 1:
        content = stage1_content(directory)
        if v31(root):
            business_rule(content)
            side_metrics(content)
            if re.search(r"\b(?:root[- ]cause|decomposition)\b", content, re.I):
                root_cause.chance_design(content)
        log = latest(root / "logs/stakeholder", "stage1.md").read_text()
        # A quoted source identifier can fail the catalog independently of an unconfirmed offer.
        # Report both so a catalog error never hides the reason to revisit the decision.
        errors = []
        try:
            catalog.validate(catalog_root(root, 1), 1)
        except ValueError as exc:
            errors.append(str(exc))
        try:
            view = frozen_view(root)
            stage1_advisor.check(log, (root / "input/brief.md").read_text(), content,
                                 quote=approval or "", mode=lock_mode.mode(root), view=view)
        except ValueError as exc:
            errors.append(str(exc))
        require(not errors, "\n".join(dict.fromkeys(errors)))
        return stage1_advisor.uncited(view, log)
    elif stage <= 4:
        if stage == 3:
            modes.declaration(root)
        catalog.validate(catalog_root(root, stage), stage)
        if stage == 2:
            from gates import feasibility  # It imports this module.
            feasibility.check_populations(root)
    if stage in (3, 4):
        date_rule(directory)
    if stage == 3:
        return "; ".join(filter(None, [check() for _, check in design_checks(root, gate_time)]))
    if stage == 4:
        return run_tracks(root, aid, replay)
    if stage == 5:
        errors = []
        for _, check in finish_checks(root, *finish_files(root), gate_time):
            try:
                if check:
                    check()
            except ValueError as exc:
                errors.append(str(exc))
        require(not errors, "\n".join(errors))


def execution_checks(result):
    parity, provenance = result["parity"], result["provenance"]
    yield "parity", parity["verdict"], parity["detail"]
    codes = sorted({s["code"] for s in provenance["signals"]})
    detail = ", ".join(codes)
    if "PROV_OUTPUT_MISMATCH" in codes:
        detail += " (live replay)"
    yield "provenance", provenance["verdict"], detail or provenance["verdict"]


def side_metrics(body):
    """Read whole-line declarations, with or without a leading Markdown bullet."""
    names = set()
    for line in body.splitlines():
        line = re.sub(r"^\s*(?:[-*+]\s+)?", "", line)
        if re.match(r"SIDE_METRIC\b", line, re.I):
            match = re.fullmatch(r"SIDE_METRIC\s+([\w][\w -]*?)\s*", line, re.I)
            require(match, "Use SIDE_METRIC <name> or SIDE_METRIC none")
            names.add(match[1].casefold())
    require(names and ("none" not in names or len(names) == 1), "List SIDE_METRIC <name> or SIDE_METRIC none")
    return names - {"none"}


ORDINALS = "second third fourth fifth sixth seventh eighth ninth tenth".split()


def source_contributions(sources, body):
    """Require a line on what each source after the first one in lineage added to the answer."""
    said = r":? (?:changed the answer|confirmed (?:it|the answer)|added nothing)\b"
    names = [source["source_id"] for source in sources]
    if len(sources) == 2:
        require(re.search(r"(?im)^\s*(?:the )?second source" + said, body), "Explain whether the second source changed the answer, "
                "confirmed it or added nothing")
        return
    missing = []
    for i, name in enumerate(names[1:]):
        exact = re.escape(name)
        if [n.casefold() for n in names].count(name.casefold()) > 1:  # Only its case tells weather from Weather.
            exact = f"(?-i:{exact})"
        forms = [f"source `?{exact}`?", *(f"{word} source" for word in ORDINALS[i:i + 1])]
        if not re.search(rf"(?im)^\s*(?:[-*+] )?(?:the )?(?:{'|'.join(forms)})" + said, body):
            missing.append(name)
    if missing:
        raise ValueError(f"Give each additional source its own line in the conclusion, such as 'Source {missing[0]} changed the "
                         "answer', '... confirmed it' or '... added nothing'. Missing: " + ", ".join(missing))


def finish_disclosures(root, body, submission):
    first = stage1_content(root / "stage1")
    question = latest(root / "stage2", "stage2_question.md", "stage2_framing.md").read_text()
    for name in sorted(side_metrics(first) | side_metrics(question)):
        require(re.search(r"(?im)^\s*(?:[-*] )?" + re.escape(name) +
                          r"\s*:\s*(?:[+−-]\d+(?:\.\d+)?(?:%|\s+\w+)?|(?:up|down) (?:by )?\d+(?:\.\d+)?%?|"
                          r"unchanged|no change|0(?:\.0+)?%?)(?:[. ,]|$)", body),
                f"Report side metric {name} with its change beside the result")
    if versions(root / lineage.FAMILY):
        sources = read(latest(root / "stage2", "lineage.json"))["sources"]
        if len(sources) > 1:
            source_contributions(sources, body)
    directory = root / "stage5"
    if not any(row.get("status") == "active" for row in read(latest(directory, "holds.json"))["holds"]):
        reason = submission.get("no_holds_reason")
        if versions(directory / "holds_declaration.json"):
            reason = read(latest(directory, "holds_declaration.json")).get("no_holds_reason")
        require(isinstance(reason, str) and len(re.findall(r"[a-zA-Z]+", reason)) >= 4
                and reason.strip().casefold() in body.casefold(),
                "Register an active hold or disclose a plain no_holds_reason in the conclusion")
