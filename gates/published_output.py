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


def unwrap(text):
    return re.sub(r"(?<=\w)[-‐]\s*\n\s*(?=\w)", "", unicodedata.normalize("NFKC", text))


def normalize(text):
    return " ".join(unwrap(text).casefold().split())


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
    lines = list(f.action_lines(unwrap(text), choices - {""}))
    if not action or not lines or any(a != action for a in lines):
        errors.append("PUB_ACTION_MISMATCH")
    body = normalize(text)
    if any(normalize(h["source_ref"]["quote"]) not in body for h in holds if h["status"] == "active"):
        errors.append("PUB_HOLD_MISSING")
    trace = submission.get("decision_trace")
    if "decision_trace" in submission and (not isinstance(trace, dict) or not f.text(trace.get("reason"))
                                            or normalize(trace["reason"]) not in body):
        errors.append("PUB_REASON_MISSING")
    if lock["mode"] == "SIMULATED" and not re.search(r"\b(simulated|simulation)\b", body):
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
