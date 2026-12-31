"""Structured restrictions and wait conditions carried through the finish lock."""
import re
from datetime import date
from decimal import Decimal
from hashlib import sha256

from gates.fragility import identical, locked_path, numeric, text, write_current
from gates.harness.files import (REPO, base, latest, newest, next_path, read, ref, require,
                                 save, versions)

FIELDS = set("""hold_id case_id kind scope metric operator threshold unit source_ref date status
trip_condition owner cadence persistence_rule expiry required_response provenance_status predecessor_id""".split())
UNRESOLVED = ("owner", "cadence", "persistence_rule", "expiry", "required_response")
NUMBER = re.compile(r"(?<![\w.])[-+]?\d+(?:,\d{3})*(?:\.\d+)?"
                    r"(?:(?=(?:x|pp|k|mn?|bn?)\b)|\b(?!\.\d|,\d{3}))", re.I)
COMPARATORS = {
    ">=": ("at least", "no less than", "not fall below", ">=", "≥"),
    "<=": ("at most", "no more than", "not exceed", "up to", "<=", "≤"),
    ">": ("exceeds", "more than", "over", "above", ">"),
    "<": ("below", "under", "less than", "fewer than", "<"),
}
# "Must not drop below 40" and "do not let staffing fall under 40" state the limit that has to hold, here >=.
# Only listed words may stand between the negation and the bound. "Do not expand if coverage is below 40" stays <.
_MOVE = r"(?:be|go|get|fall|drop|dip|sink|slip|slide|decline|decrease|rise|climb|grow|increase|cost|spend|pay|charge|lose)"
_OBJECT = (r"(?:(?!(?:that|which|who|whose|with|without|in|at|for|from|where|when|while|if|unless|until|and|or|but|to)\b)"
           r"[\w'’-]+\s+){1,4}")
NEGATED = re.compile(
    r"(?:\b(?:not|never|no|cannot)|n['’]t)\s+(?:ever\s+)?(?:be\s+(?:allowed|permitted)\s+to\s+)?"
    rf"(?:{_MOVE}\s+|(?:let|allow|permit)\s+{_OBJECT}(?:to\s+)?{_MOVE}\s+|(?:cut|reduce|lower|raise|increase)\s+{_OBJECT})?"
    r"(?:(below|under|less than|fewer than)|above|over|more than)$")
SCALES = dict(thousand=10**3, k=10**3, million=10**6, m=10**6, mn=10**6, billion=10**9, b=10**9, bn=10**9)
CODES = "usd|eur|gbp|cad|aud|jpy"
CURRENCY = rf"(?:[$£€¥]|\b(?:{CODES}|dollars?|euros?|pounds?)\b)"
# The currency mark in front of an amount, as in US$10k. It can stand between a comparator or a minus sign and the number.
MARK = re.compile(rf"(?:\b[a-z]{{1,3}}(?=\$))?{CURRENCY}\s*$")
# A letter after a number can stand for a unit instead of a scale, as in 500m or 300K.
LETTERS = dict(k=r"\b(?:k|kelvins?|degrees?|km|kilomet(?:re|er)s?)\b", b=r"\b(?:b|bits?|bytes?)\b",
               m=r"\b(?:m|met(?:re|er)s?|min(?:ute)?s?|mi|miles?|mos?|months?)\b")
PERCENT = r"\s*(?:%|per ?cent(?:age)?\b|pct\b|pp\b)"
# Scales that belong to another amount or to a rate, as in 2 million or per million.
ELSEWHERE = re.compile(r"(?:\d[\d,.]*|\bper\b|\ban?\b)\s*(?:thousand|million|billion|k|mn?|bn?)\b")


def comparisons(quote):
    """Yield each number as written, its operator or None, and the text on both sides."""
    for m in NUMBER.finditer(quote):
        prefix = quote[:m.start()].lower().rstrip()
        before, value = MARK.sub("", prefix), m[0].replace(",", "")
        if before != prefix and value[0].isdigit() and re.search(r"(?:^|[\s(])[-−]$", before):
            before, value = before[:-1], "-" + value  # -$5k
        before = before.rstrip()
        options = [(len(phrase), op) for op, phrases in COMPARATORS.items() for phrase in phrases
                   if re.search(r"(?<!\w)" + re.escape(phrase) + "$", before) or
                   not phrase[0].isalpha() and before.endswith(phrase)]
        op = max(options, default=(0, None))[1]
        if negated := NEGATED.search(before):
            op = ">=" if negated[1] else "<="
        yield value, op, prefix, quote[m.end():]


def named_scale(text):
    """Read the scale that lowercase text names, as in thousand usd, usd k or $000s."""
    if word := re.search(r"\b(thousand|million|billion)s?\b", text):
        return SCALES[word[1]]
    if re.search(r"(?<![\d,])000s?\b", text):
        return SCALES["k"]
    letter = re.search(rf"(?:(?<![a-z])|(?<={CODES}))(k|mn?|bn?)(?![a-z])|(?<![a-z])(k|mn?|bn?)(?={CODES})", text)
    return SCALES[letter[1] or letter[2]] if letter and re.search(rf"[$£€¥]|{CODES}|dollar|euro|pound", text) else 1


def thresholds(number, prefix, tail, unit):
    """List the thresholds that state a quoted number in this unit, the likeliest first.

    There is a second one only where the unit is unknown or the quote leaves the scale open."""
    number = Decimal(number)
    unit = unit.strip().lower()
    counted = re.split(r"\bper\b|\s+an?\s|/", unit)[0]  # A rate such as cases per million names no scale.
    scale = named_scale(counted)
    money = re.search(CURRENCY + r"\s*$", prefix)
    suffix = re.match(r"\s*(thousand|million|billion)\b|(k|mn?|bn?)\b", tail.lstrip() if money else tail, re.I)
    if suffix:
        name = (suffix[1] or suffix[2]).lower()
        scaled = number * SCALES[name] / scale
        written = suffix[1] or money or re.match(r"[\s-]*" + CURRENCY, tail[suffix.end():], re.I)
        if unit == "unknown":
            return [number, scaled] if name == "m" and not written else [scaled, number]
        return [number] if not written and re.search(LETTERS.get(name, "$^"), counted) else [scaled]
    if re.match(PERCENT, tail, re.I):
        share = re.search(r"\b(?:proportion|fraction|share|ratio)\b", unit) and not re.search("%|per ?cent|pct", unit)
        return [number / 100 if share else number]
    # Beside a currency or the unit's own noun the number counts single units, unless the quote names the scale too.
    # "Spend must not exceed 10,000" alone may already count in thousands.
    quote = ELSEWHERE.sub(" ", f"{prefix} {tail.lower()}")
    noun = re.match(r"\s*([a-z]+)", tail.lower())
    single = re.search(CURRENCY, quote) or noun and noun[1].removesuffix("s") in {
        word.removesuffix("s") for word in re.findall("[a-z]+", counted)}
    return [number / scale] if single and named_scale(quote) != scale else [number, number / scale]


def check_comparison(row):
    keys = ("metric", "operator", "threshold", "unit")
    if all(row[k] is None for k in keys):
        require(row["trip_condition"] == "manual", "HOLD_INVALID manual")
        return
    require(text(row["metric"]) and text(row["unit"]) and numeric(row["threshold"])
            and row["operator"] in (">", ">=", "<", "<=", "==", "!="), "HOLD_INVALID comparison")
    choices = [op for value, op, *around in comparisons(row["source_ref"]["quote"])
               if Decimal(str(row["threshold"])) in thresholds(value, *around, row["unit"])]
    require(choices, "HOLD_THRESHOLD_MISMATCH " + row["hold_id"])
    require(not any(choices) or row["operator"] in choices, "HOLD_COMPARATOR_MISMATCH " + row["hold_id"])


def legacy(case):
    return [r for r in read(REPO / "requests/legacy_holds.json") if r["case_id"] == case]


def sources(root):
    out = {}
    decision = latest(root / "stage1", "stage1_decision.md", "stage1_framing.md")
    for n in (1, 2, 3):
        lock = read(latest(root / f"stage{n}", "lock.json"))
        for a in lock["artifacts"]:
            path = root / a["path"]
            if n == 1 and path != decision:
                continue
            if (path.parent == root / f"stage{n}" and path.suffix == ".md"
                    and base(path).name not in ("stage3_claude_review.md", "stage3_codex_review.md")
                    and path == versions(base(path))[-1]):
                out[a["path"]] = (path.read_text(), a["sha256"], lock["locked_at"][:10])
    return out


def restrictions(sources):
    from gates.harness.checks import locked_holds
    result = {}
    for path, (body, digest, day) in sources.items():
        if not path.startswith("stage1/"):
            continue
        for quote in locked_holds(body):
            result.setdefault(quote, (dict(path=path, sha256=digest, quote=quote), day))
    return result


def previous(root, before=None):
    for p in reversed(versions(root / "stage5/lock.json")):
        lock = read(p)
        if before is None or lock["locked_at_epoch_ns"] < before:
            return read(locked_path(root, lock, "stage5/holds.json"))["holds"]
    return []


def draft(root):
    case = read(root / "run_start.json")["case_id"]
    old = previous(root)
    records = []

    def add(key, scope, source, day, provenance):
        row = dict(hold_id=key, case_id=case, kind="operational_restriction", scope=scope,
                   metric=None, operator=None, threshold=None, unit=None, source_ref=source,
                   date=day, status="active", trip_condition="manual", provenance_status=provenance,
                   predecessor_id=None, **dict.fromkeys(UNRESOLVED, "unknown"))
        records.append(row)
        return row

    for quote, (source, day) in restrictions(sources(root)).items():
        prior = next((r for r in old if r["source_ref"]["quote"] == quote and
                      r["provenance_status"] == "verified_v3"), None)
        key = prior["hold_id"] if prior else "hold-" + sha256(quote.encode()).hexdigest()[:16]
        row = add(key, quote, source, day, "verified_v3")
        if prior:
            row.update(prior, source_ref=source, date=day, status="active")
        else:
            for value, op, prefix, tail in comparisons(quote):
                if op:
                    limit = thresholds(value, prefix, tail, "unknown")[0]
                    row.update(metric="unknown", operator=op, threshold=float(limit) if limit % 1 else int(limit),
                               unit="percent" if re.match(r"\s*(?:%|percent)", tail) else "unknown")
                    break
    for item in legacy(case):
        add(item["hold_id"], item["scope"], dict(item["source_ref"], quote=item["restriction"]),
            "unknown", "unverified_v2")
    ids = {r["hold_id"] for r in records}
    records.extend(r for r in old if r["hold_id"] not in ids and r["status"] == "active")
    return dict(schema_version=1, case_id=case, holds=records)


def coverage(quotes, rows):
    active = {r["source_ref"]["quote"] for r in rows if r["status"] == "active"
              and r["source_ref"]["sha256"] is not None and r["provenance_status"] == "verified_v3"}
    missing = [q for q in quotes if q not in active]
    require(not missing, "HOLD_OMITTED " + " | ".join(missing))


def iso(value):
    try:
        return text(value) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def validate(root, data, before=None):
    case = read(root / "run_start.json")["case_id"]
    require(isinstance(data, dict) and set(data) == {"schema_version", "case_id", "holds"}
            and type(data["schema_version"]) is int and data["schema_version"] == 1
            and data["case_id"] == case and isinstance(data["holds"], list), "HOLD_INVALID envelope")
    rows = data["holds"]
    current = sources(root)
    required = restrictions(current)
    prior = {r["hold_id"]: r for r in previous(root, before) if r["status"] == "active"}
    historical = {r["hold_id"]: r for r in legacy(case)}
    ids = {}
    errors = []
    for row in rows:
        require(isinstance(row, dict) and row.keys() == FIELDS and text(row["hold_id"])
                and row["hold_id"] not in ids and row["case_id"] == case, "HOLD_INVALID fields or id")
        key = row["hold_id"]
        ids[key] = row
        source = row["source_ref"]
        require(isinstance(source, dict) and set(source) == {"path", "sha256", "quote"}
                and text(source["path"]) and text(source["quote"])
                and all(text(row[k]) for k in (*UNRESOLVED, "scope"))
                and row["kind"] in ("operational_restriction", "wait_ending_condition")
                and row["status"] in ("active", "superseded")
                and row["trip_condition"] in ("manual", "comparison_true", "comparison_false")
                and (row["predecessor_id"] is None or text(row["predecessor_id"])), "HOLD_INVALID " + key)
        quote = source["quote"]
        if key in historical:
            require(row["date"] == "unknown" and row["kind"] == "operational_restriction"
                    and (row["expiry"] in ("unknown", "none") or iso(row["expiry"])), "HOLD_INVALID legacy fields")
            continue
        require(iso(row["date"]) and (row["expiry"] in ("unknown", "none") or
                iso(row["expiry"]) and row["expiry"] >= row["date"]), "HOLD_INVALID dates")
        require(row["provenance_status"] == "verified_v3", "HOLD_INVALID provenance")
        try:
            check_comparison(row)
        except ValueError as exc:
            errors.append(str(exc))
        if row["status"] == "superseded":
            if (key not in prior or source != prior[key]["source_ref"] or quote in required
                    or source["path"] in current and quote in current[source["path"]][0]):
                errors.append("HOLD_OMITTED " + quote)
            continue
        if source["path"] in current:
            body, digest, day = current[source["path"]]
            ok = quote in body.replace("**", "") and source["sha256"] == digest and row["date"] == day
        elif row["kind"] == "wait_ending_condition":
            p = latest(root / "stage5", "stage5_conclusion.md")
            ok = source["path"] == str(p.relative_to(root)) and source["sha256"] is None and quote in p.read_text()
        else:
            ok = False
        if not ok:
            errors.append("HOLD_NOT_LOCKED " + quote)
    for key, item in historical.items():
        row = ids.get(key)
        require(row and row["status"] == "active" and row["provenance_status"] == "unverified_v2"
                and row["scope"] == item["scope"] and row["source_ref"] == dict(item["source_ref"], quote=item["restriction"]),
                "HOLD_LEGACY_DROPPED " + key)
        check_comparison(row)
    for key, old in prior.items():
        if key not in ids or ids[key]["source_ref"]["quote"] != old["source_ref"]["quote"]:
            errors.append("HOLD_PRIOR_DROPPED " + key)
    try:
        coverage(required, rows)
    except ValueError as exc:
        errors.append(str(exc))
    require(not errors, "\n".join(errors))


def check_finish(root, before):
    paths = versions(root / "stage5/holds.json")
    require(paths, "HOLD_FILE_MISSING")
    try:
        data = read(newest(paths))
    except ValueError as exc:
        raise ValueError("HOLD_INVALID file") from exc
    validate(root, data, before)


def generate(root, new=False):
    path = root / "stage5/holds.json"
    if not new and versions(path):
        try:
            check_finish(root, None)
            return newest(versions(path))
        except ValueError:
            pass
    return save(next_path(path), draft(root))


def registration(root):
    path = latest(root / "stage5", "lock.json")
    lock = read(path)
    record = locked_path(root, lock, "stage5/holds.json")
    data = read(record)
    return dict(schema_version=1, case_id=data["case_id"], mode=lock["mode"], stage5_lock=ref(root, path),
                holds_ref=ref(root, record), holds=data["holds"])


def register(root):
    return write_current(root / "gates/holds/registered.json", registration(root))


def registered(root):
    try:
        return identical(read(latest(root / "gates/holds", "registered.json")), registration(root))
    except (OSError, ValueError, KeyError, TypeError):
        return False
