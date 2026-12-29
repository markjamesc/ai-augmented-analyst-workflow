"""Slim stage checks, applied to the latest numbered artifacts."""
import re
import sqlite3
from contextlib import closing
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from gates import lock_mode, stage1_advisor
from gates.common import sha256_file
from . import catalog
from .files import base, capture_files, files, latest, next_path, read, require, save, stamp, versions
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
        data, stdout = capture_files(meta, (name.split("_")[1],))
        start = data["start_epoch_ns"]
        require(type(start) is int and 0 < start < gate_time and data["start"] == stamp(start)
                and path.stat().st_mtime_ns < gate_time, "review must precede gate")
        require(path.read_bytes().removesuffix(b"\n") == stdout.read_bytes().removesuffix(b"\n"),
                f"{path.name} differs from captured stdout")
        body = path.read_text().strip()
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


def conversation_line(line, historical):
    """Only relax the log view. Never hide count tables or database counts."""
    if catalog.STAT.search(line) or _DATA_COUNT.search(line):
        return line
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

    class CatalogPath(type(Path())):
        def rglob(self, pattern, **kwargs):
            for path in super().rglob(pattern, **kwargs):
                # JSON locks are read directly, outside read_text. The catalog
                # scans only their approval. Elide a choice only if that leaves
                # no statistical content. Integrity still checks the original.
                if base(path) == root / "stage1/lock.json" and not path.is_symlink():
                    lock = read(path)
                    # Integrity replays older approvals against their own round.
                    if not any(item["path"] == current_log for item in lock["artifacts"]):
                        continue
                    words = lock["approval"] or ""
                    prose = approval_prose(words)
                    if prose != words and not catalog.STAT.search(prose) and not any(catalog.quantities(prose)):
                        continue
                yield path

        def read_text(self, *args, **kwargs):
            body = super().read_text(*args, **kwargs)
            if base(self) != root / stage1_advisor.LOG:
                return body if self == root / "input/brief.md" else scan_prose(body, allowed)
            lines = []
            blocks = stage1_advisor.captured_blocks(body)
            historical = set()
            for block in blocks[:-1]:
                historical.update(stage1_advisor.numbers("\n".join(block)))
            if blocks:
                historical -= stage1_advisor.numbers("\n".join(blocks[-1]))
            for line in body.splitlines():
                line = stage1_advisor.plain_line(line)
                point = stage1_advisor.POINT.fullmatch(line.strip())
                if point and point[2].startswith(("PROPOSED from ", "INDEX:", "SOURCE:")):
                    # Check the point on its own too, so a leading "count," survives the tag.
                    lines.extend(m[0] for m in catalog.STAT.finditer(point[3]))
                    if catalog.STAT.search(point[2]):
                        lines.append(point[2])
                elif re.match(r"\s*(?:Choice [A-Z]:|\[STAKEHOLDER\]|Frame:|Numbers:|Exclusions:|Confirm to lock:) ", line):
                    lines.append(conversation_line(line, historical))
                else:
                    lines.append(line)
            return scan_prose("\n".join(lines), allowed)

    return CatalogPath(root)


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
        if obj.get("type", "table") in ("table", "view"):
            tables[obj["name"].lower()] = {col["name"].lower() for col in obj.get("columns", [])}
    extra = catalog_dict.get("tables", {})
    if isinstance(extra, list):
        extra = {item["name"]: item for item in extra}
    for name, columns in extra.items():
        if isinstance(columns, dict):
            columns = columns.get("columns", [])
        tables[name.lower()] = {str(col["name"] if isinstance(col, dict) else col).lower() for col in columns}
    return tables


def _declared_schema_checks(stage1_decision_text, tables):
    """Return (checked_count, has_missing) for Stage 1 schema references."""
    fields = set().union(*tables.values()) if tables else set()
    checked = 0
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
            name = item.strip(" .`*").lower()
            if not name:
                continue
            checked += 1
            if "." in name:
                table, field = name.split(".", 1)
                if field not in tables.get(table, set()):
                    return checked, True
            elif name not in (tables if kind.startswith("table") else fields):
                return checked, True
    if checked == 0:
        for ident in re.findall(r"`([A-Za-z_][\w.]*)`", stage1_decision_text):
            low = ident.lower()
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


def _missingness_scope(decision, question, refs):
    """Check all references except subset-only fields in a paired audit."""
    def mentioned(text):
        return {name for name, ref in refs.items() if ref.search(text)}

    whole, subset = [], []
    target = None
    for line in question.replace("**", "").expandtabs().splitlines():
        body = line.lstrip()
        indent = len(line) - len(body)
        match = re.match(r"^(?:[-*+]\s+)?(?:Across ([^:]+ rows)|"
                         r"[\w-]+ missingness rates \(denominator: ([^)]+)\)):\s*(.*)", body, re.I)
        if match:
            # Unknown denominators cannot establish a conditional exemption.
            denominator = (match[1] or match[2]).replace("`", "").strip()
            conditional = re.fullmatch(
                r"(?:all\s+)?(?:(?:eligible|non-cancell?ed(?: emergency)?) rows|"
                r"conducted searches(?:\s+search_conducted\s*=\s*1)?)", denominator, re.I)
            target = subset if conditional else whole
            header_indent = indent
            target.append(match[3])
        elif target is not None:
            if not body or body.startswith("#") or indent <= header_indent:
                target = None
            else:
                target.append(body)

    referenced = mentioned(decision + "\n" + question)
    population = mentioned("\n".join(whole))
    conditional = mentioned("\n".join(subset))
    if population and conditional:
        referenced -= conditional - population
    return referenced


def _reported_high_missingness(column, table):
    """Rates are fractions, pct fields are percentage points. None needs a scan."""
    rates = {}
    rows = column.get("row_count", table.get("row_count"))
    for kind in ("missing", "null", "blank"):
        for suffix, scale in (("_rate", 1), ("_pct", 100), ("_percent", 100)):
            value = column.get(kind + suffix)
            if isinstance(value, (int, float)):
                rates[kind] = max(rates.get(kind, 0), Fraction(str(value)) / scale)
        count = column.get(kind + "_count")
        if isinstance(rows, (int, float)) and rows > 0 and isinstance(count, (int, float)):
            rates[kind] = max(rates.get(kind, 0), Fraction(str(count)) / Fraction(str(rows)))
    if max(rates.get("missing", 0), rates.get("null", 0) + rates.get("blank", 0)) >= Fraction(1, 10):
        return True
    # Low null and blank rates alone say nothing about NA and N/A sentinels.
    if "missing" in rates:
        return False
    return None


def _high_missingness(db, table, columns):
    """One aggregate scan per relation. Only column names leave this function."""
    def quote(name):
        return '"' + name.replace('"', '""') + '"'

    tests = []
    for name in columns:
        field = quote(name)
        tests.append(f"10 * sum({field} IS NULL OR upper(trim({field}, :ws)) IN ('', 'NA', 'N/A')) >= count(*)")
    query = f"SELECT {', '.join(tests)} FROM {quote(table)}"
    flags = db.execute(query, {"ws": " \t\n\r\v\f"}).fetchone()
    return [name for name, high in zip(columns, flags) if high]


def _check_skip_data(root, schema, decision, question):
    def check_flags(item):
        for key in ("surprises", "conflicts", "ambiguities", "data_quality_flags"):
            if isinstance(item.get(key), list) and item[key]:
                location = f" on {item['name']}" if "name" in item else ""
                raise ValueError(f"{_SKIP_ERROR} Recorded {key}{location}.")

    check_flags(schema)
    names = {col["name"] for obj in schema.get("objects", []) for col in obj.get("columns", [])}
    refs = {name: re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.I) for name in names}
    scope = _missingness_scope(decision, question, refs)
    high, scans = [], []
    for obj in schema.get("objects", []):
        check_flags(obj)
        columns = []
        for col in obj.get("columns", []):
            check_flags(col)
            name = col["name"]
            if name not in scope:
                continue
            reported = _reported_high_missingness(col, obj)
            if reported is None:
                columns.append(name)
            elif reported:
                high.append(name)
        if columns and obj.get("type", "table") in ("table", "view"):
            scans.append((obj["name"], columns))

    if scans:
        uri = (root / "input/data.sqlite").resolve().as_uri() + "?mode=ro&immutable=1"
        try:
            with closing(sqlite3.connect(uri, uri=True)) as db:
                db.execute("PRAGMA query_only=ON")
                for table, columns in scans:
                    high.extend(_high_missingness(db, table, columns))
        except sqlite3.Error:
            raise ValueError(f"{_SKIP_ERROR} Cannot inspect the input snapshot.") from None
    require(not high, f"{_SKIP_ERROR} Found high missingness on referenced columns "
                      f"({', '.join(sorted(set(high)))}).")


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
    questions = ("stage2_question.md", "stage2_framing.md")
    question = latest(directory, *questions).read_text() if any(versions(directory / q) for q in questions) else ""
    _check_skip_data(root, schema, decision, question)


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
            yield body.partition(":")[2].strip()
        elif section and bullet:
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
    return set(re.findall(r"\b\d+(?:\.\d+)?\b", text))


def _line_carries_hold(hold, h_terms, unique, line, l_terms):
    h_nums = _hold_numbers(hold)
    if h_nums:
        l_nums = _hold_numbers(line)
        if not (h_nums <= l_nums):
            return False
        if re.search(r"\bfrom\s+\d+(?:\.\d+)?(?:\s*%|\s+percent|\s+pct)?\s+to\s+\d+(?:\.\d+)?\b", line, re.I) and (l_nums - h_nums):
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


def check_stage5_holds_and_limits(root):
    directory = root / "stage5"
    first = latest(root / "stage1", "stage1_decision.md", "stage1_framing.md").read_text()
    conclusion = latest(directory, "stage5_conclusion.md").read_text()
    data = read(latest_submission(directory))
    holds = list(locked_holds(first))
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


def stage_checks(root, stage, gate_time, approval=None, *, aid=None, replay=False):
    directory = root / f"stage{stage}"
    for p in files(directory):
        if p.suffix == ".json" and p == versions(base(p))[-1]:
            read(p)
    if stage == 2:
        record = latest(root / "logs/stakeholder", "stage2.md").read_text()
        if stage2_skip(record):
            require(len(versions(root / "logs/stakeholder/stage2.md")) == 1,
                    "cannot skip Stage 2 after an earlier Stage 2 log exists")
            check_schema_confirmation(root, record)
        log = latest(root / "logs/stakeholder", "stage1.md").read_text()
        brief = (root / "input/brief.md").read_text()
        decision = stage1_content(root / "stage1")
        active, discussed = stage1_advisor.check(log, brief, decision, mode=lock_mode.mode(root))
        # The catalog validates schema JSON and locks separately. Check every
        # current prose artifact, including additional threshold/rule files.
        for path in catalog.prose_files(directory):
            if path.suffix.lower() != ".json":
                stale = (discussed - active) & stage1_advisor.parameters(path.read_text())[0]
                require(not stale, f"{path.name}: Stage 2 uses discarded Stage 1 value: {sorted(stale)}")
    if stage == 1:
        content = stage1_content(directory)
        log = latest(root / "logs/stakeholder", "stage1.md").read_text()
        # A quoted source identifier can fail the catalog independently of an unconfirmed offer.
        # Report both so a catalog error never hides the reason to revisit the decision.
        errors = []
        try:
            catalog.validate(catalog_root(root, 1), 1)
        except ValueError as exc:
            errors.append(str(exc))
        try:
            stage1_advisor.check(log, (root / "input/brief.md").read_text(), content,
                                 quote=approval or "", mode=lock_mode.mode(root))
        except ValueError as exc:
            errors.append(str(exc))
        require(not errors, "\n".join(dict.fromkeys(errors)))
    elif stage <= 4:
        catalog.validate(catalog_root(root, stage), stage)
    if stage in (3, 4):
        date_rule(directory)
    if stage == 3:
        fixtures = latest(directory, "fixtures.json", "stage3_fixtures_expected.json")
        design = latest(directory, "stage3_design.md")
        # Stage 4 requires a standalone Track A .sql file that the reviewed design names
        # (S4-5 "missing Track A SQL"); reject a design that omits it before Stage 3 locks.
        require(re.search(r'stage4/[^\s`"\'()\[\]{},;:]+\.sql\b', design.read_text(), re.IGNORECASE),
                "Stage 3 design must declare a standalone stage4/*.sql file for Track A")
        expected(fixtures)
        latest(directory, "stage3_fixtures.py")
        subjects = [p for p in files(directory) if base(p) != directory / "lock.json"
                    and base(p) not in (directory / "stage3_claude_review.md", directory / "stage3_codex_review.md")
                    and p == versions(base(p))[-1]]
        review(root, stage, "review", subjects, gate_time)
    if stage == 4:
        return run_tracks(root, aid, replay)
    if stage == 5:
        submission = latest_submission(directory)
        data = read(submission)
        require(isinstance(data, dict) and data, "empty or invalid submission")
        check_stage5_holds_and_limits(root)
        review(root, stage, "critique", [latest(directory, "stage5_conclusion.md"), submission], gate_time)


def execution_checks(result):
    parity, provenance = result["parity"], result["provenance"]
    yield "parity", parity["verdict"], parity["detail"]
    codes = sorted({s["code"] for s in provenance["signals"]})
    detail = ", ".join(codes)
    if "PROV_OUTPUT_MISMATCH" in codes:
        detail += " (live replay)"
    yield "provenance", provenance["verdict"], detail or provenance["verdict"]
