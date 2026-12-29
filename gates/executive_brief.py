"""Read-only views of the slim harness evidence. Never issue a gate or a lock."""
import re
from pathlib import Path
from textwrap import shorten

from gates import stage1_advisor as advisor
from gates.common import sha256_file
from gates.harness.checks import LIMIT, LIMITS_HEADING, latest_submission, locked_holds, stage2_skip
from gates.harness.files import base, latest, read, require, versions


def plain(text):
    text = re.sub(r"\[(?:BRIEF|PROPOSED|INDEX|SOURCE|STAKEHOLDER|OWNER)\b[^\]]*\]", "", text, flags=re.I)
    text = re.sub(r"\bPARAM\s+\w+\s+\S+", "", text, flags=re.I)
    text = re.sub(r"\bFrame[ -]+A\b", "Recommended approach", text, flags=re.I)
    text = re.sub(r"\bFrame[ -]+B\b", "Alternative approach", text, flags=re.I)
    text = re.sub(r"\b[A-Za-z]\w*_\w+\b", lambda m: m[0].replace("_", " ").lower(), text)
    return " ".join(text.replace("`", "").replace("**", "").split())


def sentence(text):
    text = plain(text)
    return text if not text or text.endswith((".", "?", "!")) else text + "."


def format_stage1_executive_brief(recommendation_sentences, bullets, frame_label, numbers_line,
                                  exclusions_line, alt_frame_label=None):
    if isinstance(recommendation_sentences, str):
        recommendation_sentences = re.split(r"(?<=[.!?])\s+", recommendation_sentences.strip())
    sentences = [sentence(s) for s in recommendation_sentences if plain(s)]
    points = [plain(b).lstrip("-• ") for b in bullets if plain(b)]
    require(len(sentences) == 3 and 2 <= len(points) <= 3, "give three sentences and two or three bullets")
    if alt_frame_label:
        alt = plain(re.sub(r"^B(?=$|\s*[:—-])", "Frame B", alt_frame_label))
        points.append(alt if alt.startswith("Alternative approach") else "Alternative approach: " + alt)
        if len(points) > 3:
            points[-2:] = [" ".join(points[-2:])]
    frame = plain(re.sub(r"^([AB])(?=$|\s*[:—-])", r"Frame \1", frame_label))
    return "\n".join([" ".join(sentences), "", *("- " + p for p in points), "",
                      "Frame: " + frame, "Numbers: " + plain(numbers_line),
                      "Exclusions: " + plain(exclusions_line), advisor.QUESTION])


def format_stage2_executive_check(surprise_summary, impact_on_decision, proposed_handling):
    return " ".join([sentence(surprise_summary), sentence(impact_on_decision),
                     sentence(proposed_handling), "Does that match your intent?"])


def executive_brief(root, stage):
    root = Path(root)
    if stage == 5:
        return format_stage5_executive_brief(root)
    if stage == 2:
        log = latest(root / "logs/stakeholder", "stage2.md").read_text()
        if stage2_skip(log):
            return "No executive check needed. " + plain(log.splitlines()[1])
        parts = {key.lower(): value for key, value in re.findall(
            r"^(?:Proposed )?(Surprise|Impact|Handling):[ \t]*(.+)$", log, re.M | re.I)}
        if len(parts) == 3:
            return format_stage2_executive_check(parts["surprise"], parts["impact"], parts["handling"])
        question = latest(root / "stage2", "stage2_question.md", "stage2_framing.md").read_text()
        proposal = next((line.strip() for line in question.splitlines() if line.strip() and not line.startswith("#")),
                        question.strip().lstrip("# "))
        return format_stage2_executive_check("Please check the field mapping",
                                             "It sets what we can measure", proposal)
    log = latest(root / "logs/stakeholder", "stage1.md").read_text()
    blocks = advisor.captured_blocks(log)
    require(blocks, "missing Stage 1 recap")
    recap = advisor.Recap.read(blocks[-1])
    frame = re.sub(r"^(?:Frame )?[AB]\s*[:—-]\s*", "", recap.frame)
    return format_stage1_executive_brief(
        [f"I recommend this approach to the decision — {frame}",
         "It keeps the comparison within the scope you chose", "Please check the terms below"],
        ["Use the agreed measures — " + recap.details, "Leave out — " + recap.exclusions],
        recap.frame, recap.details, recap.exclusions)


def action_text(data):
    action = data.get("decision_action") or data.get("decision") or "Decision not recorded"
    label = str(action)
    if "_" in label:
        label = re.sub(r"option ([a-z])\b", lambda m: "Option " + m[1].upper(),
                       label.replace("_", " ").capitalize(), flags=re.I)
    return plain(label)


def key_numbers(data):
    results = data.get("verified_results") or data.get("key_numbers") or data.get("results") or data
    if isinstance(results, list):
        return [plain(str(value)) for value in results[:3]]
    # Prefer decision thresholds and available evidence to ingestion counts.
    numbers = []
    ceiling = data.get("locked_parameters", {}).get("max_missing_key_field_pct")
    selected = set()
    if results.get("max_core_field_defect_pct") is not None and ceiling is not None:
        selected.add("max_core_field_defect_pct")
        numbers.append(f"Worst core field — {results['max_core_field_defect_pct']:g}% defective "
                       f"against a {ceiling:g}% limit")
    if results.get("valid_emergency_on_scene_row_count") is not None:
        selected.add("valid_emergency_on_scene_row_count")
        numbers.append(f"Emergency records with usable arrival times — {results['valid_emergency_on_scene_row_count']:,}")
    if numbers and results.get("incident_district_conflict_count") is not None:
        selected.add("incident_district_conflict_count")
        numbers.append(f"Incidents assigned to conflicting districts — {results['incident_district_conflict_count']:,}")
    for key, value in results.items():
        if key in selected or type(value) not in (float, int):
            continue
        label = key.removesuffix("_pct").replace("_", " ")
        number = f"{value:,}"
        numbers.append(f"{label.capitalize()} — {number}" + ("%" if key.endswith("_pct") else ""))
    return numbers[:3]


def pair_limit(row):
    pair = row["pair"]
    names = " and ".join(map(plain, pair))
    label = "Post hoc. " if row["post_hoc"] else ""
    if row["result"] == "not_assessable":
        return f"{label}Could not assess {names} together due to {plain(row['reason'])}."
    if not row["nearest_flip"]:
        scope = "within the tested range" if row["full_grid"] else "at the tested points"
        return f"{label}No action change for {names} together {scope}."
    changes = row["nearest_flip"]["changes"]
    moves = " and ".join(f"{plain(k)} by {changes[k]} {plain(row['units'][k])}" for k in pair)
    action = row["alternative_action"]
    notes = []
    for key in pair:
        alone = row["each_alone"][key]
        if alone is None:
            notes.append(f"The change to {plain(key)} is infeasible alone.")
        elif alone == action:
            notes.append(f"The change to {plain(key)} does so alone.")
    return (f"{label}Moving {moves} together would select {plain(action)}. "
            + (" ".join(notes) or "Neither change does so alone.")
            + " Smallest tested joint change. This is an evidence limit.")


def finish_limits(directory):
    from gates.holds import UNRESOLVED
    if versions(directory / "fragility.json"):
        record = read(latest(directory, "fragility.json"))
        if record["withdrawn"]:
            yield "Post hoc revision. A previously declared range was withdrawn or changed."
        if not record["results"]:
            yield "Fragility could not be assessed. " + " ".join(record.get("limitations", []))
        for row in record["results"]:
            label = "Post hoc. " if row["post_hoc"] else ""
            name = plain(row["variable_id"])
            flip = row["nearest_flip"]
            if flip:
                change = ("An allowed alternative" if flip["change"] is None else
                          f"Smallest tested change of {flip['change']} {plain(row['unit'])}")
                yield (f"{label}{change} for {name} (to {flip['value']}) would select "
                       f"{plain(row['alternative_action'])}. This is an evidence limit.")
            elif row["result"] == "no_flip_in_range":
                yield f"{label}No action change for {name} within the tested range."
            else:
                yield f"{label}Could not assess {name} due to {plain(row['reason'])}."
        combined = record.get("combined")
        if combined:
            for pair in combined["withdrawn"]:
                yield "Post hoc revision. The pair " + " and ".join(map(plain, pair)) + " was withdrawn or changed."
            yield from map(pair_limit, combined["results"])
    if versions(directory / "holds.json"):
        for row in read(latest(directory, "holds.json"))["holds"]:
            unresolved = [plain(k) for k in (*UNRESOLVED, "metric", "unit", "date") if row[k] == "unknown"]
            note = " Resolve before monitoring — " + ", ".join(unresolved) if unresolved else ""
            quote = row["source_ref"]["quote"]
            yield (f"- {row['status']} ({row['provenance_status']}) {quote} "
                   f"Owner {row['owner']}. Response {row['required_response']}.{note}")


def format_stage5_executive_brief(run_dir):
    root = Path(run_dir)
    first = latest(root / "stage1", "stage1_decision.md", "stage1_framing.md").read_text()
    directory = root / "stage5"
    data = read(latest_submission(directory))
    conclusion = latest(directory, "stage5_conclusion.md")
    lines = [plain(line).lstrip("#- ") for line in conclusion.read_text().splitlines()]
    decision = action_text(data)
    action = next((line.partition(":")[2].strip() for line in lines if line.startswith("Operational Action:")),
                  decision)
    option = re.search(r"\bOption [A-Z]\b", decision)
    if option and option[0] not in action:
        action = option[0] + " — " + action
    raw_lines = conclusion.read_text().splitlines()
    section_limits = []
    in_limits = False
    saw_limits_heading = False
    for raw in raw_lines:
        stripped = raw.strip()
        if stripped.startswith("#"):
            in_limits = bool(LIMITS_HEADING.match(stripped))
            saw_limits_heading |= in_limits
            continue
        if in_limits and stripped:
            section_limits.append(plain(stripped).lstrip("-•* "))
    if saw_limits_heading:
        require(section_limits, "Stage 5 conclusion has an empty limits section")
        limits = " ".join(section_limits)
    else:
        disclosures = [line for line in lines if LIMIT.search(line) and not line.startswith("What Is Proven")
                       and not re.fullmatch(r"(?:Limits|Limitations|Caveats|Unproven):?", line, re.I)]
        limits = next((line for line in disclosures if re.match(r"(?:Unproven|Limits|Caveats|Limitations)\b", line, re.I)
                       and len(line.split()) > 1), next(iter(disclosures), "No explicit limits identified in the conclusion."))
    holds = list(locked_holds(first)) or data.get("holds", [])
    numbers = key_numbers(data)
    return "\n".join(["What we recommend", sentence(action), "", "Key numbers driving it",
                      *("- " + item for item in numbers or ["No verified numbers recorded."]),
                      "", "What isn't proven & what stays untouched", limits,
                      *("- " + plain(h) for h in holds), *finish_limits(directory), "", advisor.QUESTION,
                      f"Audit appendix: {conclusion.relative_to(root)}"])


def section_items(body, heading):
    section = False
    items = []
    for line in body.splitlines():
        if line.startswith("#"):
            section = bool(re.match(r"^#+\s+(?:" + heading + r")\b", line, re.I))
        elif section and re.match(r"^(?:[-*]|\d+[.)])\s+", line):
            item = plain(line.split(maxsplit=1)[1])
            if item and not re.fullmatch(r"(?:none(?: found)?|n/?a|no blocking defects(?: found)?|no defects(?: found)?)\.?", item, re.I):
                items.append(item)
    return items


def trace_status(meta, track):
    trace = meta.with_suffix(".strace")
    if not trace.is_file() or trace.is_symlink() or not trace.stat().st_size:
        return "missing"
    forbidden = r"track_a|stage5/" if track else r"data\.sqlite"
    with trace.open(errors="replace") as stream:
        for line in stream:
            if re.search(r"\b(?:open(?:at2?)?|execve)\(", line) and re.search(forbidden, line, re.I):
                if not re.search(r"= -1\b", line):
                    return "inspect possible cross-access"
    return "present, no flagged opens"


def repair_notes(root, receipts):
    notes = []
    designs = versions(root / "stage3/stage3_design.md")
    if len(designs) > 1:
        changed = designs[0].read_text() != designs[-1].read_text()
        notes.append("Stage 3 design " + ("revised" if changed else "reissued") + f" ({designs[-1].name}).")
    for family in sorted({base(p) for p in (root / "logs/reviews").glob("*.json")}):
        history = versions(family)
        if len(history) < 2:
            continue
        initial = history[0].with_suffix(".stdout")
        prior = initial.read_text() if initial.is_file() else ""
        issues = section_items(prior, "Blocking defects")
        current = history[-1].with_suffix(".stdout")
        revised = current.read_text() if current.is_file() else ""
        verdict = revised.splitlines()[0] if revised else "unknown"
        fixes = section_items(revised, "Earlier blocking defects")
        if fixes:
            issues = [". ".join(item.split(". ")[:2]).rstrip(".") + "." for item in fixes]
        reviewer = family.stem.replace("stage", "Stage ").replace("_", " ").title()
        notes.append(f"{reviewer} review repeated. " + " ".join(issues[:2]) + f" Latest {verdict}.")
    for stage, history in receipts.items():
        for rec in history:
            if rec.get("verdict") in ("FAIL", "TOOL_ERROR"):
                errors = [str(c.get("detail", c.get("check"))) for c in rec.get("checks", [])
                          if c.get("status") in ("FAIL", "TOOL_ERROR")]
                notes.append(f"Stage {stage} {rec['verdict']} — " + shorten(", ".join(errors), 150) +
                             (". Retry passed." if history[-1].get("verdict") == "PASS" else ""))
    runners = versions(root / "stage4/runners.json")
    if len(runners) > 1:
        old, new = read(runners[0]), read(runners[-1])
        for track in sorted(new):
            if old.get(track) != new[track]:
                before = old.get(track, {}).get("cmd", [])
                after = new[track].get("cmd", [])
                change = f" from {before[0]} to {after[0]}" if before and after and before[0] != after[0] else ""
                notes.append(f"{track.replace('_', ' ').title()} runner updated{change} in {runners[-1].name}.")
    return notes


def format_analyst_signoff_brief(run_dir):
    root = Path(run_dir)
    start = read(root / "run_start.json")
    db = root / "input/data.sqlite"
    verified = db.is_file() and sha256_file(db) == start["inputs"]["data.sqlite"]
    attempts = [read(p) for p in (root / "gates/attempts").glob("*.json")]
    receipts = {n: [read(p) for p in versions(root / f"gates/stage{n}_gate.json")] for n in range(1, 6)}
    statuses = []
    overrides = 0
    for stage, history in receipts.items():
        current = history[-1] if history else {}
        locks = [read(p) for p in versions(root / f"stage{stage}/lock.json")]
        overrides += sum(bool(item.get("manual_override") or item.get("override")) for item in history + locks)
        locked = locks and current.get("attempt_id") and (
            locks[-1].get("receipt", {}).get("attempt_id") == current["attempt_id"])
        checks = current.get("checks", [])
        passed = sum(c.get("status") == "PASS" for c in checks)
        lock_note = "locked" if locked else "unlocked"
        if stage == 2 and locked:
            s2_logs = versions(root / "logs/stakeholder/stage2.md")
            if s2_logs and stage2_skip(s2_logs[-1].read_text()):
                lock_note = "locked via no_surprise_skip — Stakeholder not interrupted"
        statuses.append(f"Stage {stage} {current.get('verdict', 'missing')} ({passed}/{len(checks)} checks, {lock_note})")
    repairs = repair_notes(root, receipts)
    track_versions = versions(root / "logs/track_b_codex.json")
    track = track_versions[-1] if track_versions else None
    metadata = sorted((root / "logs/reviews").glob("*.json"))
    if track is not None:
        metadata.append(track)
    traces = [] if track is not None else ["Track B capture metadata missing."]
    grok = False
    for path in metadata:
        meta = read(path)
        grok |= any("grok" in str(meta.get(key, "")).lower() for key in ("tool", "model", "fallback", "cmd"))
        if path == track or meta.get("strace") or path.with_suffix(".strace").exists():
            traces.append(f"{path.stem} strace {trace_status(path, path == track)}")
    stage4 = receipts[4][-1] if receipts[4] else {}
    parity = next((c["detail"].split(". ")[0] for c in stage4.get("checks", [])
                   if c.get("status") == "PASS" and "live parity passed" in str(c.get("detail"))),
                  "parity not evidenced")
    flags = []
    critique_ok = True
    for family in sorted({base(p) for p in (root / "stage5").glob("stage5_*critique*.md")}):
        body = versions(family)[-1].read_text()
        verdict = re.search(r"^VERDICT:\s*(\w+)", body, re.M)
        defects = section_items(body, "Blocking defects")
        minor = section_items(body, "Non[- ]blocking|Minor")
        count = len(defects) if defects or verdict and verdict[1] == "PASS" else "unknown"
        if (verdict[1] if verdict else None) != "PASS" or count != 0:
            critique_ok = False
        summary = " ".join(item.split(". ")[0].rstrip(".") + "." for item in (defects or minor)[:2])
        flags.append(f"Critique {verdict[1] if verdict else 'unknown'}. Blocking defects: {count}. "
                     f"Non-blocking notes: {len(minor)}. " + shorten(summary, 250))
    if not flags:
        critique_ok = False
    stages_ok = all((receipts[s][-1].get("verdict") if receipts[s] else None) == "PASS" for s in range(1, 6))
    prior_locked = all(", unlocked)" not in statuses[s - 1] for s in range(1, 5))
    traces_ok = bool(traces) and not any(bad in t for t in traces for bad in ("cross-access", "missing"))
    ready_to_sign = verified and stages_ok and prior_locked and traces_ok and parity != "parity not evidenced" and critique_ok
    decision = action_text(read(latest_submission(root / "stage5")))
    return "\n".join(["Analyst Sign-Off Brief" + (" (simulation)" if start.get("simulation_mode") else ""),
                      "", "1. Gates & locks", " · ".join(statuses),
                      f"{len(attempts)} recorded attempts. Manual overrides recorded: {overrides}. "
                      + ("Input data SHA-256 verified unchanged." if verified else "WARNING: input SHA-256 mismatch or missing."),
                      "", "2. Mid-run problems, retries & repairs", *(repairs or ["None recorded."]),
                      "", "3. Independence & blindness", f"Track A vs Track B, synthetic and live — {parity}.",
                      *(traces or ["No strace evidence found."]),
                      "Grok fallback " + ("recorded." if grok else "not recorded."),
                      "", "4. Open reviewer flags", *(flags or ["No critique found."]),
                      "", "5. Decision going to the Stakeholder once you sign off", decision,
                      ("Reply 'signed off' to approve."
                       if ready_to_sign
                       else "Hold sign-off until the flagged process issue(s) above are resolved.")])
