"""Validate a sourced offer, the binding advisor recap and its decision record."""
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from gates import commitments, lock_mode, stakeholder as SH
from gates.harness.catalog import PARAM, RULE_ID, WORKFLOW, quantities

LOG = "logs/stakeholder/stage1.md"
INDEX = Path(__file__).resolve().parents[1] / "requests/index.md"
SOURCE = r"(?:BRIEF|(?:INDEX|SOURCE):[^\]]*)"
POINT = re.compile(rf"Frame ([A-Z]) \[({SOURCE}|STAKEHOLDER|OWNER|PROPOSED(?: from (?:{SOURCE}|LEDGER:[^\]]+))?)\] (.+)")
REPLY = re.compile(r"(?:Choice [A-Z]:|\[STAKEHOLDER\]) (.+)")
QUESTION = "Confirm to lock: Does this match what you want to lock?"
MODEL_OR_VERSION = re.compile(
    r"\b(?:claude-(?:opus|sonnet|haiku)-\d{1,2}(?:[-.]\d{1,2}){0,2}|gpt-\d{1,2}(?:\.\d{1,2})?o?(?:-mini)?|"
    r"o\d{1,2}(?:-mini)?|v\d{1,2}\.\d{1,2}\.\d{1,2}(?:-stage\d{1,2})?(?:-rc\d{1,2})?|rc\d{1,2}(?:\.\d{1,2}){0,2})\b"
    r"(?![.,-]\d|%)", re.I)
IDIOM = re.compile(r"\b(?:(?:that|this|which|the first|the second|no|any|every|right|expansion|the|the other|option) one"
                   r"(?! (?:hundred|thousand|million|billion|and a half))|one (?:more thing|change))\b", re.I)
# Explicit advice stays blocked even in questions. Allow the adjective "suggest-free".
DIRECTIVE = re.compile(r"\b(?:recommend\w*|advise\w*|suggest(?!-free\b)\w*|must (?:act|choose)|"
                       r"best action|go ahead|let['’]s)\b", re.I)
# Negated forms (shouldn't, ought not, oughtn't) are advice too.
MODAL = re.compile(r"\b(?:should(?:n['’]t)?(?! we\b)|ought(?:n['’]t| not| to)|"
                   r"it(?:['’]s| is|['’]d be| would be) best (?:to|that)|"
                   r"the best (?:option|course) is|(?:you|we) need to|(?:you|we) must)\b", re.I)


def advises(point):
    if DIRECTIVE.search(point):
        return True
    # An earlier whether/if covers all later modals in that clause; ? and ! also end one.
    for clause in re.split(r"[,.;:?!]", point):
        modal = MODAL.search(clause)
        if modal and not re.search(r"\b(?:whether|if)\b", clause[:modal.start()], re.I):
            return True
    return False


def normalized(s):
    return " ".join(re.findall(r"\w+", s.casefold()))


def numbers(text):
    """Use the same canonical magnitudes as the project threshold gate."""
    text = re.sub(r"(?im)^Chance test: interval excludes zero$", "chance test", text)
    text = MODEL_OR_VERSION.sub("model", RULE_ID.sub("rule", text))
    return SH.numbers(IDIOM.sub(" ", WORKFLOW.sub(" ", text)), words=True)


def leaf_text(value, keys=False):
    """Keep actual line breaks and optionally include JSON keys and omit booleans and nulls."""
    if isinstance(value, dict):
        lines = []
        for key, item in value.items():
            if keys and key.lower() == "exclusions" and isinstance(item, list):
                lines.extend("Exclude " + leaf_text(entry, keys) for entry in item)
            else:
                if keys:
                    lines.append(key)
                lines.append(leaf_text(item, keys))
        return "\n".join(lines)
    if isinstance(value, list):
        return "\n".join(leaf_text(item, keys) for item in value)
    if isinstance(value, float):
        return format(Decimal(str(value)), "f")
    return str(value) if type(value) in (str, int) else ""


def frame_point(line):
    match = POINT.fullmatch(line)
    if line.startswith("Frame ") and "[LEDGER:" in line:
        raise ValueError("LEDGER requires PROPOSED from LEDGER: id date")
    if line.startswith("Frame ") and (not match or match[2] in ("PROPOSED", "OWNER")) and numbers(line):
        raise ValueError("suggested value has no source; numbers need a brief or Stakeholder citation")
    return match


def index_entry(case):
    key = normalized(case)
    matches = []
    try:
        lines = INDEX.read_text().splitlines()
    except OSError as exc:
        raise ValueError(f"cannot read request index: {exc}") from exc
    for line in lines:
        cells = line.strip().strip("|").split("|")
        if len(cells) != 5 or not re.fullmatch(r"\d{4}-\d\d-\d\d", cells[0].strip()):
            continue
        if key and any(f" {key} " in f" {normalized(cell)} " for cell in (cells[1], cells[4])):
            matches.append((cells[4].strip(), cells[0].strip(), cells[2].strip()))
    if len(matches) != 1:
        raise ValueError(f"expected exactly one matching INDEX row: {case}")
    return matches[0]


def index_row(case):
    return index_entry(case)[2]


def history_source(tag, view):
    source = tag.removeprefix("PROPOSED from ")
    label = source.partition(":")[2].strip()
    if source.startswith("INDEX:"):
        folder, day, decision = index_entry(label)
        return ("INDEX", folder), day, decision
    if not view:
        raise ValueError("LEDGER citation requires a frozen commitments view")
    parts = label.split()
    if len(parts) != 2:
        raise ValueError("expected LEDGER id and source date")
    key, day = parts
    matches = [r for r in view["commitments"] + view["holds"] if r["commitment_id"] == key]
    if len(matches) != 1:
        raise ValueError(f"unknown or inactive LEDGER id: {key}")
    row = matches[0]
    if row["source_date"] != day:
        raise ValueError(f"wrong LEDGER source date for {key}")
    return ("LEDGER", key), day, leaf_text([row.get(k) for k in ("scope", "value", "unit")])


def uncited(view, log):
    if view:
        ids = [r["commitment_id"] for r in view["holds"]
               if f'PROPOSED from LEDGER: {r["commitment_id"]} ' not in log]
        if ids:
            return "Active holds not cited: " + ", ".join(ids)


def suggestion_source(tag, brief):
    source = tag.removeprefix("PROPOSED from ")
    if source == "BRIEF":
        return brief
    kind, _, label = source.partition(":")
    if not label.strip():
        raise ValueError(f"empty {kind} citation")
    return None  # Review external citations manually.


# Classify explicit replacements separately from scope. A cap is positive.
CAP = re.compile(r"\b(?:not to exceed|not above|no (?:longer|greater|more|less|higher|lower|later|earlier|fewer) than)\b", re.I)
REPLACED = re.compile(
    r"\b(?:not|no|instead of|rather than|in place of|replac(?:es|ing)|(?:down|up|lowered|raised|changed) from|(?<=\()was|"
    r"without|except|exclude|excluding|reject|^drop|don['’]t use|do not use)\s+(?:the )?(?=[$£€+.-]?\d|"
    rf"{SH._CARDINAL}\b)", re.I)
BOUNDARY = re.compile(r"[;\n!?]|(?<!\d),|,(?!\d)|\.(?!\d)|\b(?:but|use|keep|include|with|set)\b", re.I)
STOP = set("""the this that those and for from with whether should could would only about
               frame option choose chosen review decide decision consider compare evaluate assess
               owner corrected custom what how which our their into use are will does can versus""".split())


def content_words(text):
    roots = {"expansion": "expand", "pricing": "price", "renewal": "renew"}
    words = (word.removesuffix("s") for word in re.findall(r"\b[a-z]{3,}\b", text.lower())
             if word not in STOP and word not in SH.NUM_WORDS)
    return {roots.get(word, word) for word in words}


def parameters(text):
    active, discarded = set(), set()
    text = re.sub(r"\b(?:don['’]t|do not) use\b", "exclude", text, flags=re.I)
    for clause in BOUNDARY.split(CAP.sub("cap", text)):
        if re.search(r"\b(?:is|was|are|were) (?:rejected|excluded|dropped)\s*$", clause, re.I):
            discarded.update(numbers(clause))
            continue
        positive, *old = REPLACED.split(clause.strip())
        active.update(numbers(positive))
        for phrase in old:
            former, _, current = phrase.partition(" to ")
            discarded.update(numbers(former))
            active.update(numbers(current))
    return active, discarded


def frame_letter(frame):
    match = re.match(r"([A-Z])(?=$|\s*[:—(]|\s+-\s|\.\s)", frame)
    return match[1] if match else None


def plain_line(line):
    line = re.sub(r"^(?:\s*(?:>|#{1,6}|[-+*](?=\s)|\d+[.)](?=\s)))+", "", line)
    return re.sub(r"[*_`]+(?=:|$)|(?<=:)[*_`]+", "", line.strip(" #\t").lstrip("*_`")).strip()


LABELS = ("Frame:", "Numbers:", "Exclusions:")
PREFIX = re.compile(r"\b(?:out of scope:|do not include|exclusions?:?|exclud(?:e|es|ed|ing)|omit|skip|leave out|except(?: for)?|without|no|drop)\s+", re.I)
# "Leave Canada out" excludes Canada. "The share cannot be worked out" excludes nothing.
PHRASAL = re.compile(r"\b(?:work|worked|carry|carried|find|found|figure|figured|turn|turns|turned|send|sent|"
                     r"roll|rolled|set|try|tried)\s+out$", re.I)
SUFFIX = re.compile(r"\s+(?:(?:is|are) )?(?:excluded|out of scope|out)$", re.I)


def scope_items(text):
    """Normalize individual scope objects independently of the exclusion verb."""
    if text.strip().lower().rstrip(".") == "none":
        return set()
    items = set()
    for part in text.split(";" if ";" in text else ","):
        part = part.strip()
        if prefix := PREFIX.match(part):
            part = part[prefix.end():]
        part = re.sub(r"^leave ", "", part, flags=re.I)
        for item in re.split(r"\s+and\s+", SUFFIX.sub("", part.rstrip(".")), flags=re.I):
            key = normalized(re.sub(r"^the\s+", "", item.strip(), flags=re.I))
            if not key:
                raise ValueError("empty scope exclusion")
            items.add(key)
    return items


def record_scopes(text, expected):
    """Separate scope objects from instructions before comparing quantities."""
    items, prose = set(), []
    listing = False
    for line in text.splitlines():
        bullet = re.match(r"\s*[-*+]\s+", line)
        line = plain_line(line)
        if line.lower() == "chance test: interval excludes zero":
            continue  # The interval condition excludes no members of the population.
        if line.lower() == "exclusions:":
            listing = True
            continue
        if listing and bullet:
            items.update(scope_items(line))
            continue
        listing = False
        for clause in re.split(r"[!?]|\.(?!\d)", CAP.sub("cap", line)):
            clause = re.sub(r" from (?:this|the) review$", "", clause.strip(), flags=re.I)
            match = PREFIX.search(clause)
            if match:
                verb = match[0].strip().lower()
                if verb == "drop" and match.start():
                    prose.append(clause)
                    continue
                scope = clause[match.start():]
                if verb == "excluding":
                    scope, _, rest = scope.partition(",")
                    prose.append(rest)
            elif SUFFIX.search(clause) and (match := re.search(r"\bleave\s+", clause, re.I)):
                scope = clause[match.end():]
                verb = "leave"
            elif SUFFIX.search(clause) and not PHRASAL.search(clause):
                scope = clause
                verb = ""
            else:
                prose.append(clause)
                continue
            found = scope_items(scope)
            # Bare negation and rejected values are not new scope objects.
            ambiguous = verb in ("no", "without") or REPLACED.match(scope) or (not verb and numbers(scope))
            if found == {"none"} or (ambiguous and not found & expected):
                prose.append(clause)
                continue
            items.update(found)
            if match:
                prose.append(clause[:match.start()])
    return items, "\n".join(prose)


@dataclass
class Recap:
    frame: str
    details: str
    exclusions: str

    @property
    def block(self):
        return f"Frame: {self.frame}\nNumbers: {self.details}\nExclusions: {self.exclusions}\n{QUESTION}"

    @property
    def values(self):
        return parameters(self.frame + "\n" + self.details)

    @classmethod
    def read(cls, lines, offered=None):
        if len(lines) != 4 or lines[-1] != QUESTION or any(
                not line.startswith(label) for line, label in zip(lines, LABELS)):
            raise ValueError("expected complete contiguous 4-line recap in exact order")
        fields = [line.partition(":")[2].strip() for line in lines[:3]]
        if not all(fields):
            raise ValueError("empty field in 4-line recap")
        recap = cls(*fields)
        letter = frame_letter(recap.frame)
        if offered is not None and letter and letter not in offered:
            raise ValueError(f"recap names unoffered frame {letter}")
        if advises(re.sub(r"^Recommended approach\b", "", recap.frame, flags=re.I)):
            raise ValueError("recap must not recommend an action")
        scope_items(recap.exclusions)
        return recap


def validate_frame(recap, offered, decision):
    letter = frame_letter(recap.frame)
    decision = re.sub(r"\b(?:rejected (?:alternative|frame)|(?:the )?alternative (?:considered|was))\b[^.!?\n]*",
                      " ", decision, flags=re.I)
    named = [frame_letter(plain_line(line)) for line in decision.splitlines()]
    named.extend(re.findall(r"\b(?i:choose|chose|select|go with|use) (?:frame )?([A-Z])\b", decision))
    named.extend(re.findall(r"\b(?i:frame|option|choice)\s*[:=-]?\s+([A-Z])\b", decision))
    if letter and any(other in offered and other != letter for other in named):
        raise ValueError("decision switches the chosen frame")
    wanted = content_words(re.sub(r"^(?:Recommended|Alternative) approach\s*[:—-]?\s*(?=\w)",
                                  "", recap.frame, flags=re.I))
    actual = content_words(decision)
    if not wanted and letter:
        wanted = content_words(" ".join(offered[letter]))
    if not wanted and not letter:
        raise ValueError("recap frame needs a meaningful statement")
    if wanted and not wanted & actual:
        raise ValueError("decision does not reflect recap frame")
    if letter:
        for other, points in offered.items():
            if other == letter:
                continue
            alternative = content_words(" ".join(points))
            if len(actual & (alternative - wanted)) > len(actual & (wanted - alternative)):
                raise ValueError("decision matches the alternative frame")


# A descriptive quantity can be repeated alongside a threshold in the same
# sentence. Remove only that occurrence, never every use of its magnitude.
FACT = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b(?:19|20)\d{2}\b(?!%)|"
                  r"[$£€]\d[\d,.]*(?:\s+(?:million|billion|thousand)|[kmb])?\b|"
                  r"(?<![$£€\w.])\d+\s+[a-z]+s\b", re.I)
LIMIT_CONTEXT = re.compile(r"\b(?:above|below|under|over|at least|at most|require\w*|limit|threshold|cap|cutoff|use|by|within)"
                           r"(?:\s+(?:of|is|the|to))?\s*$", re.I)


def without_background(text, brief):
    facts = {m[0].lower() for m in FACT.finditer(brief) if not LIMIT_CONTEXT.search(brief[:m.start()])}

    def keep_instruction(match):
        if match[0].lower() in facts and not LIMIT_CONTEXT.search(text[:match.start()]):
            return " "
        return match[0]

    return FACT.sub(keep_instruction, text)


LIMIT = r"(?:limit|cap|cutoff|threshold|requirement)"
DROP_LIMIT = re.compile(rf"\b(?:drop|remove|forget|scrap|no|don['’]t need)\s+(?:(?:the|a) )?"
                        rf"(?:\d+(?:\.\d+)?%? |percentage )?{LIMIT}\b", re.I)


def brief_limits(brief):
    """Only infer replacements for values described as constraints in the brief."""
    limits = set()
    for match in SH._NUMBER.finditer(brief):
        if re.search(r"\bover\s+$", brief[:match.start()], re.I) and re.match(
                r"\s+(?:days|weeks|months|years)\b", brief[match.end():], re.I):
            continue
        if (LIMIT_CONTEXT.search(brief[:match.start()]) or
                re.match(rf"\s+{LIMIT}\b", brief[match.end():], re.I)):
            limits.update(numbers(match[0]))
    return limits


def declaration_values(declarations, confirmed, text):
    """Catalog declarations can name the separate tokens of a compound quantity."""
    tokens = set()
    for match in SH._NUMBER.finditer(text):
        if numbers(match[0]) <= confirmed:
            tokens.update(match[0].lower().split())
    return {n for raw in declarations if raw.lower() not in tokens for n in numbers(raw)}


def validate_record(recap, offered, decision, brief, withdrawn, declarations, reply_tokens, historical=frozenset()):
    prose, record_params = [], set()
    for line in decision.splitlines():
        if match := PARAM.fullmatch(line.strip()):
            declarations.append(match[2])
            record_params.update(numbers(match[2]))
        else:
            prose.append(line)
    decision = "\n".join(prose)
    validate_frame(recap, offered, decision)
    active, excluded = recap.values
    if active & excluded:
        raise ValueError("recap both confirms and excludes the same number")
    expected = scope_items(recap.exclusions)
    actual, decision = record_scopes(decision, expected)
    if expected != actual:
        raise ValueError(f"decision scope exclusions differ: missing {sorted(expected-actual)}, added {sorted(actual-expected)}")
    recorded, rejected = parameters(decision)
    if missing := active - recorded - record_params:
        raise ValueError(f"decision drops active recap numbers {sorted(missing)}")
    # An excluded group can contain a count or identifier. It neither
    # confirms a threshold nor withdraws one from the next stage.
    withdrawn = ((withdrawn - numbers(recap.exclusions)) | excluded | historical) - active
    declarations = [raw for raw in declarations if raw.lower() not in reply_tokens or numbers(raw) & withdrawn]
    declared = declaration_values(declarations, active, recap.block)
    if restored := (recorded | declared) & withdrawn:
        raise ValueError(f"decision restores excluded numbers {sorted(restored)}")
    instructions, _ = parameters(without_background(decision, brief))
    extra = ((instructions | declared) - active) | (rejected - withdrawn - numbers(brief))
    if extra:
        raise ValueError(f"unconfirmed decision number {sorted(extra)}")
    return active, withdrawn | active


def round_captures(round_text):
    return [m[1] for line in round_text.splitlines() if (m := REPLY.fullmatch(line.strip()))]


def confirmation_pair(words):
    pair = re.fullmatch(r"Parent: (.+?)\r?\nStakeholder: ([^\r\n]+)", words.strip(), re.S)
    if pair and ("\n" in pair[1] or "\r" in pair[1]):
        # Only the final harness prompt can wrap. Never swallow another turn.
        if (not re.match(r"Here['’]s the (decision|question):", pair[1], re.I)
                or re.search(r"[\r\n]\s*(?:Parent|Stakeholder)\s*:", pair[1], re.I)):
            return None
    return pair


def final_confirmation(prompt, reply, stage):
    """Return None for legacy prompts, otherwise validate the entire exchange."""
    match = re.fullmatch(r"Here['’]s the (decision|question): (.+)", SH.norm(prompt), re.I)
    if not match:
        return None
    if match[1].lower() != {1: "decision", 2: "question"}.get(stage):
        return False
    body = re.fullmatch(r"(.+) Do you confirm it\?", match[2], re.I)
    if not body or not re.search(r"\w", body[1]):
        return False
    return short_confirmation(reply)


def short_confirmation(reply):
    return bool(re.fullmatch(r"(?:yes|yep|correct|approved|yes, lock it|yes\. i confirm(?: it)?|yep, confirmed|(?:yes,? )?(?:i confirm(?: it)?|confirmed|that['’]s right))[.!]?",
                             SH.norm(reply), re.I))


def approval_words(words, mode):
    """Only the exact simulation actor label is metadata. Never discard free text."""
    if mode == "SIMULATED":
        return re.sub(r"\s*\(SIMULATED_STAKEHOLDER_LOCK\)\s*$", "", words)
    return words


def clean_lock(words, log, mode):
    words = approval_words(words, mode)
    pair = confirmation_pair(words)
    if pair:
        confirmation = final_confirmation(pair[1], pair[2], 1)
        if confirmation is not None:
            return confirmation
        if mode != "REAL" or not SH.lock_question(pair[1], "1"):
            return False
        words = pair[2]
        if SH.pair_answer(words, "1"):
            return True
    if mode == "REAL":
        try:
            lock_mode.check_wording("1", "stakeholder", mode, words)
        except ValueError:
            return False
    return SH.stage1_lock(words) and SH.lock_frame_matches(words, log)


def check(round_text, brief, decision, captures=None, quote="", mode="REAL", timeline=None, statement=None, view=None):
    """Read the transcript in order. Only the last complete recap binds the record."""
    offered, discussed, declarations = {}, set(), []
    withdrawn, supplied = set(), set()
    conflicts, historical = set(), set()
    replies = []
    reply_tokens = set()

    limits = brief_limits(brief)

    def hear(words):
        reply_tokens.update(quantities(words))
        supplied.update(numbers(words))
        withdrawn.update(parameters(words)[1])
        if DROP_LIMIT.search(words):
            withdrawn.update(limits)

    recommendation = recap = None
    replied = stale = False
    if timeline is None and captures is not None and captures == round_captures(round_text):
        captures = None  # Harness replies must count only when we reach their lines.
    if captures is not None:
        for body in captures:
            hear(body)
    lines = [plain_line(line) for line in round_text.splitlines()]
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line:
            continue
        if match := frame_point(line):
            letter, tag, point = match.groups()
            if recommendation or replied or recap:
                raise ValueError("offer frames before the recommendation and reply")
            if advises(point):
                raise ValueError("recommend a frame, never an action")
            offered.setdefault(letter, []).append(point)
            values = numbers(point)
            if tag == "STAKEHOLDER":
                if values - supplied:
                    raise ValueError("missing Stakeholder source for number")
            elif tag not in ("OWNER", "PROPOSED"):
                if tag.startswith(("PROPOSED from LEDGER:", "PROPOSED from INDEX:", "INDEX:")):
                    key, _, source = history_source(tag, view)
                    conflicts.add(key)
                    if len(conflicts) > 3:
                        raise ValueError("at most three historical conflicts")
                    historical.update(values)
                else:
                    source = suggestion_source(tag, brief)
                if source is not None and (missing := values - numbers(source)):
                    raise ValueError(f"suggested number not found in {tag}: {sorted(missing)}")
            discussed.update(values)
            if tag.startswith("PROPOSED"):
                withdrawn.update(numbers(without_background(point, brief)))
        elif match := re.fullmatch(r"Recommend ([A-Z])", line):
            if recommendation or match[1] not in offered or len(offered) > 2:
                raise ValueError("expected one recommendation naming one of at most two frames")
            recommendation = match[1]
        elif match := REPLY.fullmatch(line):
            words = match[1]
            if recap and unchanged(words, recap.block, mode):
                continue
            spoken = re.sub(r"^I (?:choose|correct) [A-Z]: ", "", words)
            if captures is not None and not any(SH._in(spoken, body) for body in captures):
                raise ValueError("Stakeholder reply missing from pre-lock captures")
            if recommendation:
                replies.append(spoken)
                replied = True
            stale = recap is not None
            hear(words)
        elif line.startswith("Frame:"):
            if not recommendation or not (replied or timeline and captures):
                raise ValueError("4-line recap requires an executive reply after the offer")
            if recap:
                withdrawn.update(numbers(recap.block))
            recap = Recap.read(lines[i-1:i+3], offered)
            i += 3
            stale = False
            unknown = numbers(recap.block) - supplied - discussed - numbers(brief)
            if unknown:
                raise ValueError(f"recap introduces untraced number {sorted(unknown)}")
            withdrawn.update(recap.values[1])
        elif match := PARAM.fullmatch(line):
            declarations.append(match[2])
        elif line.startswith("[BRIEF] ") and SH._in(line[8:], brief):
            continue
        else:
            raise ValueError(f"invalid offer, citation or malformed 4-line recap: {line}")
    if "[PROPOSED" in decision.upper():
        raise ValueError("remove [PROPOSED] tags from the final decision")
    if not recap:
        raise ValueError("missing 4-line recap")
    if stale:
        raise ValueError("stale recap. " + SH.RECAP_RETRY)
    if timeline is not None:
        validate_timing(recap, timeline, replies, mode)
    if quote and not clean_lock(quote, round_text, mode):
        cause = "invalid confirmation pair" if quote.startswith("Parent:") else "invalid approval"
        raise ValueError(f"{cause}. {SH.RECAP_RETRY}")
    if (recap.values[0] & supplied) - limits:
        withdrawn.update(limits)
    return validate_record(recap, offered, decision, brief, withdrawn, declarations, reply_tokens, historical)


def captured_blocks(message):
    lines = [plain_line(line) for line in message.splitlines()]
    return [lines[i:i+4] for i, line in enumerate(lines) if line.startswith("Frame:")]


def unchanged(words, block, mode):
    return (clean_lock(words, block, mode) or short_confirmation(words)
            or SH.pair_answer(words, "1") is not None
            or normalized(words) in {"that matches", "looks good to me", "thanks", "thank you", "thanks a lot"})


def validate_timing(recap, timeline, replies, mode):
    leads = sorted(timeline["lead"])
    posts = [(t, block, body) for t, body in leads for block in captured_blocks(body)]
    if not posts:
        raise ValueError("missing captured advisor recap")
    cutoff, block, post = posts[-1]
    if block != recap.block.splitlines():
        raise ValueError("latest captured recap differs from the log")
    turns = timeline["stakeholder"]
    offers = [t for t, body in leads if t < cutoff and not captured_blocks(body)
              and not SH.lock_question(body, "1")]
    # Acknowledgements do not restart the conversation. A fresh offer or
    # clarification question does require a subsequent executive reply.
    prompts = [t for t, body in leads if t in offers and ("?" in body or "Recommend " in body)]
    if not offers or not any((prompts or offers[:1])[-1] < t < cutoff and (not replies or SH._in(replies[-1], body))
                             for t, body in turns):
        raise ValueError("recap requires an executive reply after the offer")
    # A later turn that the conversation record classifies only as a clarification,
    # preference or brief fact does not amend the recap. An unclassified later turn,
    # or one recorded as a twist or rule change, still needs an updated recap.
    side_notes = timeline.get("non_amending", ())
    known = numbers(recap.block) | numbers(timeline.get("brief", ""))
    for t, body in turns:
        if t < cutoff:
            known |= numbers(body)
    for t, body in turns:
        if (t >= cutoff and not unchanged(body, recap.block, mode)
                and not ((t, body) in side_notes and not numbers(body) - known)):
            raise ValueError("stale captured recap. " + SH.RECAP_RETRY)
    # A follow-up lock prompt may clarify how to answer, never change the question.
    lines = [plain_line(line) for line in post.splitlines()]
    prompts = lines[lines.index(QUESTION) + 1:]
    prompts.extend(body for t, body in leads if t > cutoff)
    for prompt in prompts:
        if prompt.strip() and not SH.lock_question(prompt, "1") and not re.fullmatch(
                r"ready to lock|reply yes to lock(?: or tell me what to change)?", normalized(prompt)):
            raise ValueError("confirmation must answer the lock prompt")


def project_check(g, decision, conv, lock, view=None):
    g.use(LOG)
    body = SH.read_text(g.root, LOG)
    try:
        if view is not None:
            commitments.checked_view(view)
        if not body or not conv:
            raise ValueError(f"missing {LOG} or Stakeholder conversation")
        cid = lock.get("capture")
        if not isinstance(cid, str):
            raise ValueError("invalid lock capture id")
        lock_time = SH.parse_ts(conv.captures.get(cid, {}).get("timestamp"))
        words = conv.bodies.get(cid)
        if not lock_time or not words or conv.captures[cid]["speaker"] != "stakeholder":
            raise ValueError("missing Stakeholder lock capture. " + SH.RECAP_RETRY)
        timeline = {"stakeholder": [], "lead": []}
        kinds = {}
        for st in conv.statements.values():
            if isinstance(st, dict):
                kinds.setdefault(st.get("capture"), set()).add(st.get("kind"))
        side_notes = {key for key, seen in kinds.items()
                      if seen and seen <= {"clarification", "preference", "brief_fact"}}
        timeline["non_amending"] = []
        timeline["brief"] = conv.brief_text
        for key, message in conv.bodies.items():
            capture = conv.captures[key]
            when = SH.parse_ts(capture.get("timestamp"))
            speaker = capture["speaker"]
            if speaker == "lead" and captured_blocks(message) and when and when >= lock_time:
                raise ValueError("advisor recap must precede the lock")
            if key != cid and speaker == "stakeholder" and when == lock_time:
                raise ValueError("Stakeholder capture shares the lock timestamp")
            if speaker == "stakeholder" and when and when > lock_time:
                if not unchanged(message, body, lock_mode.mode(g.root)):
                    raise ValueError("stale lock after later Stakeholder message")
            if speaker in timeline and when and when < lock_time:
                timeline[speaker].append((when, message))
                if speaker == "stakeholder" and key in side_notes:
                    timeline["non_amending"].append((when, message))
        captures = [message for _, message in timeline["stakeholder"]]
        if not captures:
            raise ValueError("missing pre-lock Stakeholder reply")
        skip = {"tradeoff_figures", "experiment_agreement", "sources", "stage_records", "stage", "status", "decision_id", "unresolved_issues",
                "ai2_independent_reconstruction", "ai3_independent_red_team", "start_gate",
                "stakeholder_confirmation", "human_analyst_approval"}
        content = leaf_text({k: v for k, v in decision.items() if k not in skip and not k.endswith("_sha256")}, keys=True)
        if lock.get("lock_question") and SH.pair_answer(words, "1"):
            words = "Yes"  # The question and immediate reply are bound by SH.lock_checks.
        trace = check(body, conv.brief_text, content, captures, words, lock_mode.mode(g.root), timeline, view=view)
    except ValueError as exc:
        g.add("Stage 1 advisor", False, str(exc))
    else:
        g.add("Stage 1 advisor", True, uncited(view, body) or LOG)
        return trace
