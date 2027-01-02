"""Read-only views of the slim harness evidence. Never issue a gate or a lock."""
import re
from decimal import Context, Decimal
from pathlib import Path
from textwrap import shorten

from gates import lineage, stage1_advisor as advisor
from gates.common import sha256_file
from gates.fragility import normalized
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


def name_action(action):
    return re.sub(r"\boption ([a-z])\b", lambda m: "Option " + m[1].upper(), plain(action))


def option_letter(text):
    match = re.search(r"\bOption ([A-Z])\b", text)
    return match and match[1]


def rule_actions(root):
    """Actions in the declared rule, used to spot text about a different one."""
    paths = versions(root / "stage3/plausible_ranges.json")
    rule = read(paths[-1]).get("rule") if paths else None
    return {rule["otherwise"], *(b["action"] for b in rule["branches"])} if rule else set()


# Words that can reverse, delay or qualify a recommendation, wherever they appear.
DOUBT = re.compile(r"\?|n['’]t\b|\b(?:not|never|no|none|nobody|nothing|neither|nor|cannot|without|against|avoid|reject\w*|"
                   r"oppos\w*|instead|rather|unless|until|if|but|however|although|though|except|pending|wait|later|defer\w*|"
                   r"postpon\w*|delay\w*|moratorium|after|following|once|when|upon|next|eventually|"
                   r"paus\w*|halt|stop|abandon\w*|drop\w*|withdr\w*|revers\w*|reconsider\w*|keep|"
                   r"unchanged|away|zero)\b", re.I)
# An instruction has one verb. A second verb or an aside can turn it into a statement about the action.
ASIDE = re.compile(r"[;:—–]| - |\b(?:is|are|was|were|be|has|have|had|do|does|did|will|would|shall|should|could|can|may|"
                   r"might|must|seems?|looks?|appears?|fails?|only)\b", re.I)
# A locked option that sets its own timing leaves no room for another date.
TIMING = re.compile(r"\b(?:now|immediate(?:ly)?|today|tomorrow|(?:day|week|month|quarter|year)s?|spring|summer|autumn|fall|"
                    r"winter|January|February|March|April|May|June|July|August|September|October|November|December|"
                    r"(?:FY|[QH])\d+|20\d\d)\b", re.I)
TARGETS = {"to", "toward", "towards", "into", "in", "at", "across"}


def reviewed_recommendation(data, decision, actions, locked):
    """The submission's first sentence, only when it plainly recommends the locked action.

    It must open with the locked option's full name, so a qualifier such as "Now" is never dropped.
    It must then say where the action applies, name no other action and add no date to a locked timing.
    Later sentences can raise doubt but are never shown, because nothing ties them to the action.
    """
    text = data.get("recommendation")
    if not isinstance(text, str) or not text.strip():
        return None
    text = re.sub(r"^Recommendation\s*[:—-]\s*", "", plain(text), flags=re.I)
    if any(f"_{a}_" in f"_{normalized(text)}_" for a in actions - {normalized(decision)}):
        return None
    first, *later = re.split(r"(?<=[.!?])\s+", text)
    body, title = first.rstrip(".!"), decision
    letter = option_letter(decision)
    if letter:
        name = re.match(r"Option [A-Z]\W+([^.:]+)", locked or "")
        label = re.fullmatch(rf"(.+?)\s*\(Option {letter}\)", body)
        if not name or not label or {x.upper() for x in re.findall(r"\boption ([a-z])\b", text, re.I)} != {letter}:
            return None
        body, title = label[1], name[1]
    wanted, words = normalized(title).split("_"), normalized(body).split("_")
    size = len(wanted)
    if words[:size] != wanted or not TARGETS.intersection(words[size:size + 1]):
        return None
    target = re.split(r"[^A-Za-z0-9]+", body, maxsplit=size)[-1]
    if TIMING.search(locked or title) and TIMING.search(target):
        return None
    if ASIDE.search(target) or DOUBT.search(" ".join([target, *later])):
        return None
    return first[0].upper() + first[1:]


def locked_option(body, decision):
    """The chosen option's locked name and description, when a single line gives them."""
    letter = option_letter(decision)
    found = {True: [], False: []}
    options = False
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            options = bool(re.search(r"\b(?:options?|choices|alternatives)\b", line, re.I))
            continue
        if line.startswith("|"):
            cells = [plain(c) for c in line.strip("|").split("|")]
            name, detail = cells[0], max(cells[1:], key=len, default="")
        else:
            name, _, detail = plain(re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", line)).partition(":")
        name, detail = name.strip(), detail.strip() if re.search("[A-Za-z]{3}", detail) else ""
        title = re.match(r"Option ([A-Z])\s*[—–:.(-]\s*\S", name)
        if letter:
            chosen = title and title[1] == letter or options and detail and name == "Option " + letter
        else:
            chosen = options and detail and normalized(name) == normalized(decision)
        if chosen:
            text = " ".join(filter(None, [sentence(name) if detail else name, detail]))
            if text not in found[options]:
                found[options].append(text)
    matches = found[True] or found[False]
    return matches[0] if len(matches) == 1 else None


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


def pair_limit(row, baseline=None):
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
    notes = []  # Name what each change does alone when it leaves the locked action.
    for key in pair:
        alone = row["each_alone"][key]
        if alone is None:
            notes.append(f"The change to {plain(key)} is infeasible alone.")
        elif alone == action:
            notes.append(f"The change to {plain(key)} does so alone.")
        elif baseline and alone != baseline:
            notes.append(f"The change to {plain(key)} alone would select {name_action(alone)} instead.")
    return (f"{label}Moving {moves} together would select {name_action(action)}. "
            + (" ".join(notes) or "Neither change does so alone.")
            + " Smallest tested joint change. This is an evidence limit.")


def figure(value):
    """Shorten an exact figure for reading, never a whole number's digits."""
    x = Decimal(value)
    return f"{Context(prec=max(4, x.adjusted() + 1)).create_decimal(x).normalize():,f}"


def gap_limit(row, baseline):
    size = Decimal(row["gap"])
    label = "Post hoc. " if row["post_hoc"] else ""
    unit = " percentage points" if row["unit"] == "percentage_points" else ""
    other = plain(re.split(r" (?:[<>]=?|[=!]=) ", row["condition"], maxsplit=1)[1]).replace(" * ", " times ")
    place = (f"equals {other}" if not size else
             f"is {figure(abs(size))}{unit} {'above' if size > 0 else 'below'} {other}")
    text = f"{label}{plain(row['input']).capitalize()} ({figure(row['input_value'])}) {place} ({figure(row['limit_value'])})."
    past, tie = row["action_past_limit"], row["action_at_limit"]
    if past not in (None, baseline):
        return f"{text} Crossing that limit would select {name_action(past)}."
    if size and tie not in (None, baseline):
        return f"{text} A tie would select {name_action(tie)}."
    return text + ("" if past is None else " Crossing that limit would not change the action.")


def single_limits(rows):
    """One line per kind of finding, so shared wording appears once."""
    flips, steady, unknown = [], [], {}
    for row in rows:
        name, flip = plain(row["variable_id"]), row["nearest_flip"]
        if flip:
            action = name_action(row["alternative_action"])
            flips.append(f"If {name} were {plain(str(flip['value']))} instead of {plain(str(row['baseline_value']))}, "
                         f"the rule would select {action}."
                         if flip["change"] is None else
                         f"Smallest tested change of {flip['change']} {plain(row['unit'])} for {name} "
                         f"(to {flip['value']}) would select {action}.")
        elif row["result"] == "no_flip_in_range":
            steady.append(name)
        else:
            unknown.setdefault(plain(row["reason"]), []).append(name)
    if flips:
        yield " ".join(flips) + (" This is an evidence limit." if len(flips) == 1 else " These are evidence limits.")
    if steady:
        yield f"No action change for {', '.join(steady)} within the tested range."
    for reason, names in unknown.items():
        yield f"Could not assess {', '.join(names)} due to {reason}."


OUTCOME = (r",? (?:it |the rule )?would (?P<still>still )?(?:have )?(?:choose|chosen|select|selected) "
           r"(?P<action>.+?)\.?")


def moved(key, change, unit):
    """The direction, name and size that state one numeric change."""
    verb, adjective = ("lowering|reducing", "lower") if change.startswith("-") else ("raising|increasing", "higher")
    size = re.escape(change.lstrip("-")) + ("(?: (?:percentage )?points)?" if unit == "percentage_points" else "")
    return verb, adjective, re.escape(plain(key)), size


def single_wording(row, basis):
    """Conditions that state exactly this row's tested change, or None."""
    flip = row["nearest_flip"]
    if row["unit"] != "category":
        if not flip:  # No sentence about one change covers a whole range.
            return None
        verb, adjective, name, size = moved(row["variable_id"], flip["change"], row["unit"])
        return (rf"(?:{verb}) (?:the )?{name} by {size}|"
                rf"(?:if )?(?:an? |the )?{name} (?:were |was |had been )?{adjective} by {size}")
    before = row["baseline_value"]
    others = [a for a in row["tested_range"] if a != before]
    if len(others) != 1:
        return None
    had = "(?:were|was|had been)"
    name, value, usual = (re.escape(plain(str(x))) for x in (row["variable_id"], others[0], before))
    forms = [rf"if (?:the )?{name} {had} {value}(?: instead of {usual})?"]
    if (before, others[0]) == ("met", "failed"):
        # A failed condition is the plain opposite of its name or its declared basis.
        noun, _, available = plain(row["variable_id"]).rpartition(" ")
        if noun and available == "available":
            forms.append(rf"if (?:the |usable )?{re.escape(noun)} {had} (?:missing|unavailable|not available)")
        test = "(?: under the locked (?:test|rule))?"
        found = re.fullmatch(rf"whether any (?:(\S+) )?(\S+) (?:is|are) (.+?){test}\.?", basis, re.I)
        if found:
            kind, thing, state = (re.escape(x or "") for x in found.groups())
            forms.append(rf"if no {kind + ' ' if kind else ''}{thing} {had} {state}{test}")
    return "|".join(forms)


def joint_wording(row, baseline):
    """Conditions that state exactly this pair's change, or None when a single change also matters."""
    flip = row["nearest_flip"]
    if not flip or set(row["each_alone"].values()) != {baseline}:
        return None
    parts = [moved(k, flip["changes"][k], row["units"][k]) for k in row["pair"]]
    forms = []
    for (verb, _, name, size), (then, _, other, amount) in (parts, parts[::-1]):
        again = rf"(?:(?:{then}) )?" if verb == then else rf"(?:{then}) "
        forms.append(rf"(?:{verb}) (?:the )?{name} by {size} and {again}(?:the )?{other} by {amount}")
    return "|".join(forms)


def unstated(record, stated, ranges):
    """Keep each finding unless a reviewed fragility sentence gives the same change and the same outcome."""
    baseline = record["baseline_action"]
    basis = {r["id"]: plain(r["basis"]) for r in ranges}
    rows, pairs = record["results"], (record.get("combined") or {}).get("results", [])
    wordings = [(row, joint_wording(row, baseline) if "pair" in row else
                 single_wording(row, basis.get(row["variable_id"], "")))
                for row in [*rows, *pairs] if not row["post_hoc"] and row["result"] != "not_assessable"]
    said = {}
    for item in stated:
        if not re.search(r"\b(?:fragil|flip|sensitiv)", item, re.I):
            continue
        for line in re.split(r"(?<=[.!?])\s+", item):
            hits = [(i, match) for i, (_, form) in enumerate(wordings)
                    if form and (match := re.fullmatch(f"(?:{form}){OUTCOME}", line, re.I))]
            if len(hits) == 1:  # A sentence that fits two inputs identifies neither.
                i, match = hits[0]
                still = wordings[i][0]["nearest_flip"] and match["still"] or ""
                said.setdefault(i, set()).add((still + match["action"]).lower())
    told = [id(row) for i, (row, _) in enumerate(wordings)
            if said.get(i) == {name_action(row["alternative_action"] or baseline).lower()}]
    return [[r for r in group if id(r) not in told] for group in (rows, pairs)]


def finish_limits(directory, stated=()):
    from gates.holds import UNRESOLVED
    if versions(directory / "fragility.json"):
        record = read(latest(directory, "fragility.json"))
        baseline = record["baseline_action"]
        if record.get("mode_fallback"):
            yield record["mode_fallback"]["scope"]
        if record.get("track_disagreement"):
            yield "The two independent sensitivity checks disagreed. Any change listed here comes from the first one."
        if record["withdrawn"]:
            yield "Post hoc revision. A previously declared range was withdrawn or changed."
        if record.get("withdrawn_comparisons"):
            yield "Post hoc revision. The rule comparing two inputs was withdrawn or changed."
        if not record["results"]:
            yield ("No changes were tested. Only the current gap is shown." if record.get("comparisons") else
                   "Fragility could not be assessed. " + " ".join(record.get("limitations") or [sentence(record["reason"]).capitalize()]))
        declared = versions(directory.parent / "stage3/plausible_ranges.json")
        rows, pairs = unstated(record, stated, read(declared[-1]).get("ranges", []) if declared else [])
        yield from (gap_limit(row, baseline) for row in record.get("comparisons", ()))
        yield from single_limits([r for r in rows if not r["post_hoc"]])
        yield from ("Post hoc. " + line for line in single_limits([r for r in rows if r["post_hoc"]]))
        combined = record.get("combined")
        if combined:
            for pair in combined["withdrawn"]:
                yield "Post hoc revision. The pair " + " and ".join(map(plain, pair)) + " was withdrawn or changed."
            yield from (pair_limit(row, baseline) for row in pairs)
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
    if normalized(action) == normalized(decision) or re.fullmatch(r"Option [A-Z]\.?", action):
        # A bare label says too little. Use reviewed text about the same action.
        locked = locked_option(first, decision)
        action = reviewed_recommendation(data, decision, rule_actions(root), locked) or locked or action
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
        section_limits = [limits]
    from gates.harness import modes
    verified = modes.brief(root)
    if verified:
        action, detail = verified
        limits = detail + " " + limits
    holds = list(locked_holds(first)) or data.get("holds", [])
    numbers = key_numbers(data)
    return "\n".join(["What we recommend", sentence(action), "", "Key numbers driving it",
                      *("- " + item for item in numbers or ["No verified numbers recorded."]),
                      "", "What isn't proven & what stays untouched", limits,
                      *("- " + plain(h) for h in holds), *finish_limits(directory, section_limits), "", advisor.QUESTION,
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
    forbidden = r"track_a|stage5/" if track else r'data\.sqlite|input/sources/[^"]*\.(?:sqlite|csv)\b'
    with trace.open(errors="replace") as stream:
        for line in stream:
            if re.search(r"\b(?:open(?:at2?)?|execve)\(", line) and re.search(forbidden, line, re.I):
                if not re.search(r"= -1\b", line):
                    return "inspect possible cross-access"
    return "present, no flagged opens"


def repair_notes(root, receipts):
    notes = []
    for stage in (3, 4, 5):
        identities = versions(root / f"gates/reviews/stage{stage}.json")
        if identities:
            for fallback in read(identities[-1]).get("fallback_reviews", []):
                checks = " ".join(fallback["checks_run_alone"])
                notes.append(f"Stage {stage} outside review did not finish. {fallback['role']} ran these checks alone — {checks}.")
    designs = versions(root / "stage3/stage3_design.md")
    if len(designs) > 1:
        changed = designs[0].read_text() != designs[-1].read_text()
        notes.append("Stage 3 design " + ("revised" if changed else "reissued") + f" ({designs[-1].name}).")
    for family in sorted({base(p) for p in (root / "logs/reviews").glob("*.json")}):
        history = versions(family)
        if len(history) < 2:
            continue
        initial = history[0].with_suffix(".stdout")
        prior = initial.read_text(errors="replace") if initial.is_file() else ""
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
    covered = changed = ""
    if "snapshots" in start:
        try:
            approved = lineage.approved_snapshots(root, start)
            lineage.verify_snapshots(root, approved)
            covered = f" in every approved source ({', '.join(approved)})"
        except ValueError as exc:
            verified = False
            changed = f" ({exc})"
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
                      + (f"Input data SHA-256 verified unchanged{covered}." if verified
                         else f"WARNING: input SHA-256 mismatch or missing{changed}."),
                      "", "2. Mid-run problems, retries & repairs", *(repairs or ["None recorded."]),
                      "", "3. Independence & blindness", f"Track A vs Track B, synthetic and live — {parity}.",
                      *(traces or ["No strace evidence found."]),
                      "Grok fallback " + ("recorded." if grok else "not recorded."),
                      "", "4. Open reviewer flags", *(flags or ["No critique found."]),
                      "", "5. Decision going to the Stakeholder once you sign off", decision,
                      ("Reply 'signed off' to approve."
                       if ready_to_sign
                       else "Hold sign-off until the flagged process issue(s) above are resolved.")])
