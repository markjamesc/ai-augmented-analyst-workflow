"""Compare a published PDF with a current Stage 5 lock without writing to the run."""
import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

from gates import fragility as f
from gates.harness import evidence
from gates.harness.checks import latest_submission
from gates.harness.files import latest, next_path, read, ref, require, save


def typography(text):
    text = re.sub(r"\xad(?=[ \t]*[\r\n])", "-", text).replace("\xad", "")
    return unicodedata.normalize("NFKC", text).translate(str.maketrans({
        "’": "'", "‘": "'", "`": "", "‐": "-", "–": "-", "“": '"', "”": '"'}))


def unwrap(text, hyphen=""):
    return re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", hyphen, typography(text))


def normalize(text, hyphen=""):
    return " ".join(unwrap(text, hyphen).casefold().split())


# Recognize labels before unwrapping can join them to a preceding word.
# Allow the same discretionary breaks inside either word as unwrap does.
BREAK = r"(?:-\s*\n\s*)?"
LABEL = re.compile(r"(?<![^\W_])" + BREAK.join("Operational") + r"\s+" +
                   BREAK.join("Action") + r"\s*:", re.I)


def action_matches(statement, action, choices, quotes, prose):
    lines = statement.splitlines()
    value = ""
    for i, line in enumerate(lines):
        value += " " + line
        if len(f.normalized(value)) >= len(action):
            break
    if f.normalized(value) != action or (prose and normalize(value) not in prose):
        return False
    # A wrap may land exactly after a shorter action.
    following = lines[i + 1].strip() if i + 1 < len(lines) else ""
    if not following:
        return True
    rest = " ".join(lines[i + 1:])
    candidate = action + "_" + f.normalized(rest) + "_"
    if any(c.startswith(action + "_") and candidate.startswith(c + "_") for c in choices):
        return None  # A longer known action rules out both readings.
    if re.match(r"^(?:[#*+•-]|[\w ]+:|simulat(?:ion|ed)$|rationale$)", following, re.I):
        return True
    if any(normalize(rest, h).startswith(normalize(q, h)) for q in quotes for h in ("", "-")):
        return True
    return following[0].isupper() and following.endswith((".", "!", "?"))


def extract(data, tool):
    if tool:
        process = subprocess.run([tool, "-layout", "-", "-"], input=data, capture_output=True,
                                 check=True, timeout=30)
        return process.stdout.decode()
    # Only uncompressed, literal Tj strings in simple text streams.
    if not data.startswith(b"%PDF-") or b"%%EOF" not in data or b"/Filter" in data:
        return ""
    lines = []
    for stream in re.findall(rb"\bstream\r?\n(.*?)endstream", data, re.S):
        for block in re.findall(rb"\bBT\b(.*?)\bET\b", stream, re.S):
            for line in re.findall(rb"\(((?:\\.|[^()\\])*)\)\s*Tj", block):
                lines.append(re.sub(rb"\\([()\\])", rb"\1", line).decode("latin1"))
    return "\n".join(lines)


def compare(text, lock, submission, holds, rule):
    errors = []
    action = f.normalized(submission.get("decision_action", submission.get("decision")))
    choices = {action, rule.get("otherwise", ""), *(b["action"] for b in rule.get("branches", []))}
    restrictions = [h["source_ref"]["quote"] for h in holds if h["status"] == "active"]
    trace = submission.get("decision_trace")
    reason = trace.get("reason") if isinstance(trace, dict) else None
    quotes = restrictions + ([reason] if f.text(reason) else [])
    prose = set()
    if action and "decision_action" not in submission:
        prose = {normalize(submission["decision"].replace("**", ""), h) for h in ("", "-")}
        prose.update({value + "." for value in prose if not value.endswith(".")})
    visible = "".join(ch for ch in typography(text) if unicodedata.category(ch) != "Cf")
    body = "\n".join(visible.replace("**", "").splitlines())
    labels = list(LABEL.finditer(body))
    standalone = False
    for i, label in enumerate(labels if action else []):
        # Prefixed labels can contradict a decision but cannot establish one.
        before = body[:label.start()]
        previous, _, prefix = before.rpartition("\n")
        if re.fullmatch(r"[#\s*+•-]*", prefix) and not re.search(r"\w-\s*$", previous):
            standalone = True
        end = labels[i + 1].start() if i + 1 < len(labels) else len(body)
        statement = body[label.end():end]
        readings = [action_matches(unwrap(statement, h), action, choices, quotes, prose)
                    for h in ("", "-")]
        if None in readings or not any(readings):
            standalone = False
            break
    if not action or not standalone:
        errors.append("PUB_ACTION_MISMATCH")
    # A line-end hyphen can be discretionary or part of the original word.
    bodies = [normalize(text, h) for h in ("", "-")]

    def contains(quote):
        return any(normalize(quote, h) in body for h in ("", "-") for body in bodies)

    if any(not contains(q) for q in restrictions):
        errors.append("PUB_HOLD_MISSING")
    if "decision_trace" in submission and (not f.text(reason) or not contains(reason)):
        errors.append("PUB_REASON_MISSING")
    if lock["mode"] == "SIMULATED" and not re.search(r"\b(simulated|simulation)\b", bodies[0]):
        errors.append("PUB_MODE_MISSING")
    return errors


def check(root, pdf, out):
    root, pdf, out = (Path(p).resolve() for p in (root, pdf, out))
    require(all(not p.is_relative_to(root) for p in (pdf, out)), "PDF and receipt must be outside run")
    out.mkdir(parents=True, exist_ok=True)
    data = pdf.read_bytes()
    tool = shutil.which("pdftotext")
    rec = dict(schema_version=1, lock=None, pdf_sha256=hashlib.sha256(data).hexdigest(),
               extractor=tool or "simple-literal", verdict="FAIL", signals=[])
    try:
        evidence.locked_snapshot(root, 5)
        path = latest(root / "stage5", "lock.json")
        lock = read(path)
        rec["lock"] = ref(root, path)
        submission = latest_submission(root / "stage5")
        require(ref(root, submission) in [{k: a[k] for k in ("path", "sha256")} for a in lock["artifacts"]],
                "submission outside lock")
        holds = read(f.locked_path(root, lock, "stage5/holds.json"))["holds"]
        rule = read(f.locked_path(root, lock, "stage3/plausible_ranges.json")).get("rule", {})
        submission = read(submission)
    except (OSError, ValueError, KeyError, TypeError):
        rec["signals"] = ["PUB_NOT_LOCKED"]
    else:
        try:
            text = extract(data, tool)
            require(text.strip(), "no text")
        except (OSError, ValueError, subprocess.SubprocessError):
            rec.update(verdict="TOOL_ERROR", signals=["PUB_EXTRACTION_ERROR"])
        else:
            errors = compare(text, lock, submission, holds, rule)
            rec.update(signals=errors, verdict="FAIL" if errors else "PASS")
    return save(next_path(out / "publication.json"), rec)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--out", required=True)
    try:
        path = check(**vars(parser.parse_args()))
        record = read(path)
        print(path, record["verdict"], *record["signals"])
        return {"PASS": 0, "FAIL": 1, "TOOL_ERROR": 2}[record["verdict"]]
    except (ValueError, OSError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
