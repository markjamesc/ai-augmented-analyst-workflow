"""Slim stage checks, applied to the latest numbered artifacts."""
import re

from gates.common import sha256_file
from . import catalog
from .files import base, capture_files, files, latest, read, require, stamp, versions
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


def stage_checks(root, stage, gate_time):
    directory = root / f"stage{stage}"
    for p in files(directory):
        if p.suffix == ".json" and p == versions(base(p))[-1]:
            read(p)
    if stage == 1:
        latest(directory, "stage1_decision.md", "stage1_framing.md")
    if stage == 2:
        latest(root / "logs/stakeholder", "stage2.md")
    if stage in (1, 2):
        catalog.validate(root, stage)
    if stage in (3, 4):
        date_rule(directory)
    if stage == 3:
        fixtures = latest(directory, "fixtures.json", "stage3_fixtures_expected.json")
        latest(directory, "stage3_design.md")
        expected(fixtures)
        latest(directory, "stage3_fixtures.py")
        subjects = [p for p in files(directory) if base(p) != directory / "lock.json"
                    and base(p) not in (directory / "stage3_claude_review.md", directory / "stage3_codex_review.md")
                    and p == versions(base(p))[-1]]
        review(root, stage, "review", subjects, gate_time)
    if stage == 4:
        return run_tracks(root)
    if stage == 5:
        names = ["stage5_submission.json", "stage5_answer.json", "submission.json"]
        names.extend({base(p).name for p in directory.glob("c[0-9]*.json")
                      if re.fullmatch(r"c\d+\.json", base(p).name)})
        submission = latest(directory, *names)
        data = read(submission)
        require(isinstance(data, dict) and data, "empty or invalid submission")
        review(root, stage, "critique", [latest(directory, "stage5_conclusion.md"), submission], gate_time)
