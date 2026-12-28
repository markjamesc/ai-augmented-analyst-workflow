"""Live Stakeholder conversation for Stages 1 and 2: capture tool and the checks G1 and G2 run (docs/stages.md,
"Stage 1 and Stage 2 conversation"; docs/rules.md 31-36).

Stages 1 (decision) and 2 (question framing) run as a group chat between the Stakeholder, the owner and the parent.
Only a simulated Stakeholder needs a persona. Every Stakeholder
and owner message the stage relies on is captured exactly, one write-once read-only file per message, by this tool.
The decision document and the framing cite those captures (through registered statements) alongside the brief. The
Stakeholder locks each stage in their own words.

Commands (all paths project-relative; each refuses and changes nothing on a bad input; exit 0 ok, 1 refused, 2 usage):
  python3 -m gates.stakeholder init <root> --stage 1|2 --brief <rel> [--persona <rel>] --run-kind live|rehearsal
  python3 -m gates.stakeholder capture <root> --stage 1|2 --id <ID> --speaker stakeholder|owner|lead
          --timestamp <ISO with zone> --text-file <file holding the exact chat text> [--label "REHEARSAL MOCK"]
  python3 -m gates.stakeholder statement <root> --stage 1|2 --id <ST id> --capture <ID> --kind <kind> --quote <text>
          [--brief-quote <text>] [--authorized-by <owner capture ID> --authorized-quote <text>]
  python3 -m gates.stakeholder lock <root> --stage 1|2 --capture <Stakeholder capture ID> --quote <text>
          [--question-capture <preceding lead capture ID for a bare affirmative>]
          --expect-sha256 <receipt sha256 from `python3 -m gates.receipt check`>
  (lock refuses unless the structured-receipt precheck PASSes and the lock capture is strictly later than every
  capture the receipt cites; captures need seconds-precision timestamps)

Files: conversation record artifacts/stage<N>/conversation.json; captures captures/stage<N>_chat/<ID>.txt plus
captures/stage<N>_chat/SHA256SUMS (sha256sum format, regenerated from the files); Stakeholder lock
artifacts/stage<N>_stakeholder_lock.json bound to the exact hash of the stage's subject (Stage 1 decision document, Stage 2
framing).

Capture file layout (header, a line `---`, then the chat text byte for byte):
  CAPTURE_ID: S1-M01
  STAGE: 1
  SPEAKER: stakeholder
  TIMESTAMP: 2026-11-16T19:40:12-06:00
  LABEL: REHEARSAL MOCK        (only in a rehearsal)
  ---
  <exact chat text>
"""
from __future__ import annotations

import calendar
import datetime
from decimal import Decimal
import json
import os
import re
import stat
import sys
import unicodedata

from gates import lock_mode
from gates.common import (TIMESTAMP_RE, load_json_strict, ref_current, ref_of, safe_rel, sha256_file, text,
                          write_json_atomic)

SPEAKERS = ("stakeholder", "owner", "lead")
KINDS = ("brief_fact", "preference", "clarification", "twist", "rule_change")
USES = ("fact", "preference", "clarification", "twist", "rule_change", "context")
STAGES = ("1", "2")
SUBJECT = {"1": "artifacts/stage1_decision.json", "2": "artifacts/stage2_framing.json"}
SUMS = "SHA256SUMS"
MOCK_LABEL = "REHEARSAL MOCK"
SECONDS_TS_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(Z|[+-][0-9]{2}:[0-9]{2})$")

# A Stakeholder input may never be one of these (docs/rules.md 32). Case-insensitive, matched on the whole path.
FORBIDDEN_INPUT_RE = re.compile(r"(^|/)(private[^/]*|original|scoring|keys?|packets|reviews?|captures|replies)(/|$)"
                                r"|answer|parent_only|evaluator|reference[_-]?sql|key[_-]?sheet", re.IGNORECASE)
# Words that mark a business preference or a gap in the brief, not a fact the brief settles (docs/rules.md 33).
PREFERENCE_RE = re.compile(r"\b(prefer\w*|rather|my (own )?(view|preference|guess)|i'?d like|i would like|"
                           r"(brief|it) (doesn'?t|does not) say|not in the brief)\b", re.IGNORECASE)
# The Stakeholder's lock must use a lock word and must not be negated or conditional (docs/rules.md 35).
LOCK_RE = re.compile(r"\b(lock(ed)?|approve[ds]?|confirm(ed)?|agree[ds]?|go ahead|sign(ed)? off|accept(ed)?)\b", re.IGNORECASE)
NEGATION_RE = re.compile(r"\b(don'?t|do not|not|never|no|hold off|wait|until|unless|if)\b", re.IGNORECASE)
CONTRARY_RE = re.compile(r"\b(?:\w+n't|cannot|refus(?:e[ds]?|ing)|reject(?:ed|ing|s)?|withdraw|revoke|cancel|decline)\b", re.I)
# Require a pause or an immediate approval after a reassurance. Keep the "not"
# in "not a problem I can approve" and the "no" in "no issues resolved".
CONFIRMING_NO_RE = re.compile(
    r"\b(?:"
    r"(?:no (?:problems?|issues?|objections?)(?: at all)?|not a problem(?: at all)?|"
    r"(?:can't|cannot|don't|do not) see any (?:problems?|issues?)|nothing wrong)(?: here| there)?"
    # Without a pause, only "I <lock word>" or a plain command form may follow, so
    # "I don't see any issues approved by legal" keeps its "don't".
    rf"(?=\s*(?:[,;:.!?–—-]|$|I {LOCK_RE.pattern}|"
    r"(?:approve|lock|confirm|agree|accept|go ahead|sign off|ok(?:ay)?)\b))|"
    r"no (?:more |further |other )?(?:changes?|edits?|tweaks?|revisions?|questions?)(?: needed)?|"
    r"nothing (?:else |more )?to change)\b", re.I)


def plain_lock(q, stage=None):
    """True when the quote uses a lock word and is not negated or conditional (docs/rules.md 35).
    Stage 1 also requires a current, unconditional lock of Stage 1 (stage1_lock)."""
    if not text(q):
        return False
    if str(stage) == "1":
        return stage1_lock(q)
    q = norm(q).replace("’", "'")
    if LOCK_RE.search(q) is None and lock_mode.SIM_LOCK not in q:
        return False
    remaining = CONFIRMING_NO_RE.sub(" ", q)
    if re.search(r"\?|\b(?:maybe|except|pending|but|hold on|let me think|subject to|provided|assuming|perhaps)\b",
                 remaining, re.I):
        return False
    return not (NEGATION_RE.search(remaining) or CONTRARY_RE.search(remaining))


# Stage 1 only. Everyday reassurances that read like "no problem" (followed by a pause or a lock word).
STAGE1_REASSURED_RE = re.compile(
    r"\b(?:(?:I have|I've|I've got|there are|there's|there is) )?no (?:more |further |other )?"
    r"(?:concerns?|worries|notes?|comments?|feedback)(?: from me| here| at all)?"
    rf"(?=\s*(?:[,;:.!?–—-]|$|I {LOCK_RE.pattern}|(?:approve|lock|confirm|agree|accept|go ahead|sign off)\b))"
    r"|\bno need to wait(?=\s*(?:[,;:.!?–—-]|$))", re.I)
STAGE_WORD_RE = re.compile(r"\bstage\s+(one|two|three|four|five)\b", re.I)
STAGE_WORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5"}


def _stage1_stages(s):
    s = STAGE_WORD_RE.sub(lambda m: "stage " + STAGE_WORDS[m[1].lower()], s)
    return set(re.findall(r"\bstage\s+(\d+)\b(?!\.\d)", s, re.I))


# Stage 1 only: ordinary follow-ups whose negation, "if" or date does not govern the lock.
STAGE1_FOLLOWUP_RE = re.compile(
    r"\bno rush\b|\b(?:don['’]?t|do not|never) forget\b|\b(?:don['’]?t|do not) (?:have|see) any\b|"
    r"\b(?:don['’]?t|do not) need to (?:see|review|check)\b|\bno need to\b(?!\s+(?:lock|approve|confirm|wait)\b)|"
    r"\bcan['’]?t wait\b|\blet['’]?s not waste\b|\bdon['’]?t wait on me\b|"
    r"\b(?:i['’]?m|i am|i['’]?ll be) (?:travel+ing|away|out|off)(?:\s+(?:tomorrow|next week))?\b|"
    r"\b(?:i )?won['’]?t be (?:reachable|available|around)(?:\s+(?:tomorrow|next week))?\b", re.I)
# Stage 1 only: a forward instruction to begin the next stage after locking is not a lock of that stage.
STAGE1_NEXT_STAGE_RE = re.compile(
    r"\b(?:start|begin|move (?:on )?to|proceed (?:to|with)|go (?:on )?to|continue (?:to|with)|kick off|on to)\s+"
    r"(?:on\s+)?(?:to\s+)?stage\s*(?:2|two)\b", re.I)
# Remove only complete courtesy clauses. Their dates and negations do not
# qualify approval, while any adjoining condition remains visible.
_COURTESY = re.compile(
    r"(?:^|(?<=[.,;:!?–—]))\s*(?:"
    r"(?:sorry|apologies) for (?:the )?(?:delay|wait|late reply)|"
    r"see you (?:tomorrow|later|soon|next week)|"
    r"after (?:reviewing|checking|reading)(?: (?:it|this|the (?:brief|decision|proposal)))?|"
    r"we can't keep waiting on this|no more waiting|i'll get back to you on the deck|"
    r"no (?:issues?|concerns?|objections?) from (?:me|us)|"
    r"(?:i wouldn't|don't|do not) change (?:anything|a thing)|(?:don't|do not) wait (?:for|on) (?:me|us)|"
    r"i (?:don't|do not) have anything to add|i have no changes|no hurry|"
    r"(?:that|this|it) was the only (?:change|edit|revision) (?:i|we) wanted|"
    r"(?:let (?:me|us) know|(?:call|email|contact|ask) \w+) if you (?:have (?:any )?questions|need (?:anything|help))|"
    r"if you (?:have (?:any )?questions|need (?:anything|help)),? (?:ask|call|contact|email) \w+|"
    r"when (?:can|should|will) (?:i|we) (?:expect|get|see|receive) (?:the )?(?:results|report|numbers)\??|"
    r"(?:don't|do not) (?:share|distribute|forward) (?:this|it) externally"
    r")(?=\s*(?:[.,;:!?–—]|$))", re.I)


def _stage1_text(words):
    s = norm(re.sub(r"[\r\n]+", ". ", words)).replace("’", "'")
    s = _COURTESY.sub(" ok ", s)
    s = re.sub(r"^\s*no\s*[,;:–—-]\s*(?=(?:lock|approve|go ahead)\b)", "", s, flags=re.I)
    s = re.sub(r"\b(?:you have|(?:it|this|that) has) (?:my|our) (?:approval|sign[- ]off|go[- ]ahead)\b", "I approve", s, flags=re.I)
    s = re.sub(r"\blocking (it|this|that) in\b", r"lock \1", s, flags=re.I)
    s = STAGE1_FOLLOWUP_RE.sub(" ok ", s)
    return STAGE1_REASSURED_RE.sub(" ", CONFIRMING_NO_RE.sub(" ", s))


RECAP_RETRY = "Post an updated 4-line recap and get a clean confirmation."


# Parse the whole reply as approval clauses and optional acknowledgements.
# Unknown clauses require a fresh recap, even after an explicit approval.
_TARGET = (r"(?:it|this|that|this one|stage (?:1|one)|(?:the|this) (?:recap|decision|frame|framing|stage)|"
           r"(?:frame |option )?[a-z])")
_APPROVAL = re.compile(
    rf"(?:(?:i|we|i've|we've|i hereby) )?{LOCK_RE.pattern}"
    rf"(?: (?:on |with |in )?{_TARGET})?(?: in| as (?:written|is)| now| please| whenever you're ready)?"
    r"|(?:frame [a-z]|recap|everything's|stage 1) (?:approved|locked|confirmed)"
    r"|good to lock|i'm signing off(?: on stage 1)?|you've got my approval(?: for stage 1)?"
    r"|consider this my approval|i agree that this is ready|agreed on the frame and the numbers"
    r"|(?:the board and|i checked with legal and) i approve|confirm stage 1 with"
    r"|(?:yes|go ahead and|let's|you can|i need you to) lock it(?: in)?|i lock the agreed decision and question"
    r"|correct|yes(?: please)?|simulated_stakeholder_lock", re.I)
_ACK = re.compile(
    r"(?:ok(?:ay)?|please|thanks|thank you|exactly|great|nice work|looks (?:good|right)|that's (?:right|the one)"
    r"|yep|sure|perfect|all good|sounds good|looks good to me|that works|i'm good with this"
    r"|the recap is right|that's (?:correct|what i want to lock)|(?:let's )?proceed"
    r"|it does|(?:that )?matches(?: what i want to lock)?|ready when you are|nothing needs to change"
    r"|we all agreed on this|(?:finance|legal|the board) (?:has )?(?:approved|signed off)(?: the budget| it too)?"
    r"|i would have approved it last (?:week|month|year)|start the (?:analysis|next stage)|ok to notify \w+"
    r"|let me know when it's ready|ask \w+ for the data|we can revisit after the pilot"
    r"|i'll (?:review|send|share) the (?:deck|report|slides)(?: tomorrow| later)?)", re.I)
_REPEAT = re.compile(r"(?:yes,? )?(?:lock it|approved)(?: at|:) ([$£€]?\d+(?:\.\d+)?%?)(?:, no ([\w ]+))?"
                     r"|yes,? ([$£€]?\d+(?:\.\d+)?%?) is right[.!] lock it", re.I)


def stage1_lock(words):
    if not text(words):
        return False
    s = norm(words).replace("’", "'").strip(" .!")
    if _REPEAT.fullmatch(s):
        return True  # The caller binds the repeated value to the current recap.
    s = STAGE1_NEXT_STAGE_RE.sub("start the next stage", _stage1_text(words)).lower()
    s = re.sub(r"^stakeholder:\s*", "", s)
    s = re.sub(r"^(?:approved|lock it|do you agree)\?\s+(?=(?:yes,? )?i )", "", s)
    s = re.sub(r"\bany questions\?$", "", s)
    approved = False
    for part in re.split(r"[,;.!–—]+", s):
        part = re.sub(r"^(?:then|so|nice work|please) ", "", norm(part))
        if not part or _ACK.fullmatch(part) or re.fullmatch(r"frame [a-z]", part):
            continue
        if not _APPROVAL.fullmatch(part):
            return False
        approved = True
    return approved


def affirmative(words):
    """Return the whole affirmative token, ignoring only surrounding punctuation and space."""
    if not text(words):
        return None
    token = words.lower().strip()
    start, end = 0, len(token)
    while start < end and (token[start].isspace() or unicodedata.category(token[start]).startswith("P")):
        start += 1
    while end > start and (token[end - 1].isspace() or unicodedata.category(token[end - 1]).startswith("P")):
        end -= 1
    token = token[start:end]
    return token if token in ("yes", "yep", "yeah", "ok", "okay", "sure", "y") else None


def lock_question(words, stage):
    """One explicit question. Only the trailing yes/no prompt is exempt from negation checks."""
    if not text(words):
        return False
    match = re.fullmatch(r"([^?]+)\?(?:\s*yes\s*/\s*no[.!]?)?", norm(words).replace("’", "'"), re.I)
    if not match:
        return False
    q = match[1]
    if SENTENCE_END_RE.search(q) or lock_mode.SIM_LOCK in q.upper():
        return False
    # The capture or command already binds the stage. A named stage must be the current one.
    if str(stage) == "1" and not STAGE1_LOCK_QUESTION_RE.match(q.strip()) or str(stage) == "1" and re.search(
            r"\b(?:or|any|anything|chang\w*|edit\w*|revis\w*|review\w*|defer\w*|time|need\w*|wait\w*|first|"
            r"else|more|before|concerns?|questions?|tomorrow|tonight|later|soon|next|subject to|pending|"
            r"receipt|report|file|draft|email)\b", q, re.I) or str(stage) == "1" and not _stage1_stages(q) <= {"1"}:
        # Stage 1: a direct request to lock now, not a question about changes, time, review or alternatives.
        return False
    return (LOCK_RE.search(q) is not None and re.findall(r"\bstage\s+(\d+)\b(?!\.\d)", q, re.I) in ([], [str(stage)])
            and not NEGATION_RE.search(q) and not CONTRARY_RE.search(q)
            and not re.search(r"\b(nope|avoid|skip|delay|postpone|hold|without|later|instead)\b", q, re.I))


STAGE1_LOCK_QUESTION_RE = re.compile(
    r"(?:(?:ok(?:ay)?|so|great|alright|all right|good)[,\s]+)?"
    r"(?:(?:can|shall|may|should|could) (?:I|we)\s+|(?:do you|would you like (?:me|us) to|want (?:me|us) to)\s+)?"
    r"(?:lock|approve|confirm|sign off)\b"
    r"(?:\s+(?:it|this|that|stage\s*(?:1|one)|(?:this|the) (?:decision|frame|framing|stage)|now|please|as written))*[\s,.!]*$",
    re.I)


# Stage 1 only: a short unconditional reply that adds courtesy or the lock itself to the affirmative.
STAGE1_PAIR_REPLY_RE = re.compile(
    r"(?:yes|yep|yeah|yup|ok|okay|sure|y)(?:\W+(?:please|thanks|thank you|lock it|go ahead|approved|confirmed|"
    r"(?:looks|sounds) (?:good|great|right)|do it|please do|lock it please|please lock it|go ahead and lock it))?", re.I)


def pair_answer(words, stage):
    """The bare affirmative of a confirmation pair. Stage 1 refuses a question ("yes?") and also accepts a short
    polite or explicit unconditional reply ("yes please", "yes, lock it")."""
    if not text(words) or "?" in words:
        return None
    if str(stage) != "1":
        return affirmative(words)
    token = affirmative(words)
    if token:
        return token
    s = norm(words).replace("’", "'").strip(" .!…")
    return s.lower() if STAGE1_PAIR_REPLY_RE.fullmatch(s) else None


# A period inside a number such as 8.5 does not end the sentence.
SENTENCE_END_RE = re.compile(r"[!?\r\n]|(?<=\w)(?<!\d)\.|\.(?!\d)")


# Bind an explicitly named approval target to the recorded choice, which
# can differ from the recommendation. A bare "approve" has no such target.
_FRAME_TARGET = re.compile(
    rf"\b(?:{LOCK_RE.pattern}|go|yes to|choose|pick)\s+(?:(?:on|in|with)\s+)?"
    r"(?:(?:frame|option|choice)\s+)?(?P<letter>[b-z]|a(?=\s*(?:$|[.,;:!?]|please\b|now\b|as\b|and\b)))\b", re.I)


def lock_targets(words):
    named = re.findall(r"\b(?:frame|option|choice) ([a-z])\b", words, re.I)
    return {letter.upper() for letter in named} | {m["letter"].upper() for m in _FRAME_TARGET.finditer(words)}


def lock_frame_matches(words, round_text):
    from gates import stage1_advisor as advisor
    targets = lock_targets(words)
    repeat = _REPEAT.fullmatch(norm(words).strip(" .!"))
    if not targets and not repeat:
        return True
    blocks = advisor.captured_blocks(round_text or "")
    if blocks:
        try:
            recap = advisor.Recap.read(blocks[-1])
        except ValueError:
            return False
        if repeat:
            return (advisor.numbers(repeat[1] or repeat[3]) <= recap.values[0]
                    and (not repeat[2] or repeat[2].lower() == "changes"
                         or advisor.normalized(repeat[2]) in advisor.scope_items(recap.exclusions)))
        return targets == {advisor.frame_letter(recap.frame)}
    if repeat:
        return False
    choices = re.findall(r"^\s*Choice ([A-Z]):", round_text or "", re.M)
    return len(choices) == 1 and targets == {choices[0]}


def captured_lock(quote, body, stage=None, round_text=None):
    if not plain_lock(quote, stage) or not body:
        return False
    if str(stage) == "1" and not (stage1_lock(body) and lock_frame_matches(body, round_text)):
        return False
    if str(stage) == "1" and affirmative(quote) == "yes" and affirmative(body) != "yes":
        return False
    # Preserve line boundaries while allowing the usual whitespace normalization.
    pattern = r"\s+".join(map(re.escape, quote.split()))
    for match in re.finditer(pattern, body):
        before = SENTENCE_END_RE.split(body[:match.start()])[-1]
        after = SENTENCE_END_RE.split(body[match.end():], maxsplit=1)[0]
        if str(stage) == "1":
            # A different affirmative sentence cannot turn a quoted question into a lock.
            after = body[match.end():match.end() + len(after) + 1]
        if plain_lock(before + match[0] + after, stage):
            return True
    return False


def mock_label(label):
    return "MOCK" in label.upper() or "REHEARSAL" in label.upper()


_DIGITS = r"(?<![\w.])[-+]?(?:\d(?:[\d,]*\d)?(?:\.\d+)?|\.\d+)"


class Refused(Exception):
    pass


# ------------------------------------------------------------------------------------------------ paths and parsing
def record_rel(stage):
    return f"artifacts/stage{stage}/conversation.json"


def capture_dir(stage):
    return f"captures/stage{stage}_chat"


def lock_rel(stage):
    return f"artifacts/stage{stage}_stakeholder_lock.json"


def norm(s):
    return re.sub(r"\s+", " ", s or "").strip()


# Number-trace false alarms (v03 ST1-20 '12' vs the brief's 'twelve'; ST1-23 '9:41' read as 9 and 41; slimming review
# change 1). Clock times are not quantities: H:MM or HH:MM(:SS), hours 0-23, minutes 00-59, optional am/pm. A ratio such
# as 7:3 (one-digit right side) is still read as numbers. Brief and threshold checks opt into spelled numbers.
CLOCK_RE = re.compile(r"(?<![\w.:])(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?:\s?[ap]\.?m\.?)?(?![\w:])", re.I)
_UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
          "seventeen eighteen nineteen").split()
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_SCALES = {"grand": 1000, "hundred": 100, "thousand": 1000, "million": 10**6, "billion": 10**9, "trillion": 10**12}
NUM_WORDS = dict({w: i for i, w in enumerate(_UNITS)}, **_TENS, **_SCALES)
_COMPOUND = rf"(?:{'|'.join(_TENS)})[- ](?:{'|'.join(_UNITS[1:10])})"
_CARDINAL = rf"(?:{_COMPOUND}|{'|'.join(_UNITS + list(_TENS))})"
_SCALE = rf"(?:{'|'.join(_SCALES)})"
# Match the entire quantity before looking for standalone tokens. This also
# keeps a citation for "$40" from matching the start of "$40 thousand".
COMPOUND_NUMBER = rf"(?:{_DIGITS}|\b(?:a|{_CARDINAL}))\s+{_SCALE}\b|\b{_COMPOUND}\b"
_NUMBER = re.compile(rf"{COMPOUND_NUMBER}|{_DIGITS}(?:(?:mm|bn|[kmb])?%?(?!\w)|"
                     r"(?=(?:bps|x|pts?|hrs?|hours?|mins?|days?|wks?|mos?|yrs?|[hdsw]|st|nd|rd|th)\b))|"
                     rf"\b(?:{_CARDINAL}|{_SCALE})\b", re.I)
_HUNDREDS = re.compile(rf"\b(a|{'|'.join(_UNITS[1:10])}) hundred(?: and|[- ])?\s*({_CARDINAL})\b", re.I)
_RANGE = re.compile(rf"({_DIGITS})\s*(to|[-–])\s*([$£€]?\d+(?:\.\d+)?)\s*({_SCALE})\b", re.I)
_MULTIPLIER = {"k": 1000, "m": 10**6, "mm": 10**6, "b": 10**9, "bn": 10**9}


_MONTHS = {month.lower(): n for n, month in enumerate(calendar.month_name) if n}
_DATE = re.compile(rf"\b({'|'.join(_MONTHS)}) (\d{{1,2}})(?:st|nd|rd|th)?,? (\d{{4}})\b")


def _cardinal(raw):
    return 1 if raw == "a" else sum(NUM_WORDS[w] for w in re.split("[- ]", raw))


def numbers(s, words=False):
    """Canonical quantities, skipping clock times. Bare number words are opt-in."""
    out = set()
    s = CLOCK_RE.sub(" ", s or "").lower()
    s = _DATE.sub(lambda m: f"{m[3]}-{_MONTHS[m[1]]}-{m[2]}", s)
    s = _RANGE.sub(r"\1 \4 to \3 \4", s)
    if words:
        s = _HUNDREDS.sub(lambda m: str(100 * _cardinal(m[1]) + _cardinal(m[2])), s)
        s = re.sub(rf"\b({_CARDINAL}|\d+) and a half\b",
                   lambda m: (m[1] if m[1].isdigit() else str(_cardinal(m[1]))) + ".5", s)
        s = re.sub(r"\ba quarter\b|\bquarter(?= of\b)|^quarter$", "0.25", s)
        s = re.sub(r"\b(?:(?:a|one) )?half\b", "0.5", s)
    for match in _NUMBER.finditer(s):
        raw = match[0].lower().rstrip("%").replace(",", "")
        scale = 1
        parts = raw.rsplit(None, 1)
        if len(parts) == 2 and parts[1] in _SCALES:
            raw, scale = parts[0], _SCALES[parts[1]]
        if raw[0].isalpha():
            if not words and scale == 1:
                continue
            value = _cardinal(raw)
        else:
            if suffix := re.search(r"[a-z]+$", raw):
                scale = _MULTIPLIER[suffix[0]]
                raw = raw[:suffix.start()]
            value = raw
        canonical = format((Decimal(value) * scale).normalize(), "f")
        out.add(canonical if "." in canonical else canonical + ".0")
    return out


def parse_ts(s):
    if not (isinstance(s, str) and TIMESTAMP_RE.match(s)):
        return None
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_capture(raw):
    """(header dict, body text) of a capture file, or (None, None) if the layout is wrong."""
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, None
    head, sep, body = s.partition("\n---\n")
    if not sep:
        return None, None
    h = {}
    for line in head.split("\n"):
        k, colon, v = line.partition(":")
        if not colon:
            return None, None
        h[k.strip().upper()] = v.strip()
    return h, body


def read_text(root, rel):
    full = safe_rel(root, rel)
    if full is None or not os.path.isfile(full):
        return None
    try:
        with open(full, encoding="utf-8") as fh:
            return fh.read()
    except UnicodeDecodeError:
        return None


def is_readonly(path):
    return os.stat(path).st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH) == 0


# ------------------------------------------------------------------------------------------------ tool (writes)
def _load_record(root, stage):
    obj, err = load_json_strict(os.path.join(root, record_rel(stage)))
    if err:
        raise Refused(f"{record_rel(stage)} {err}; run init first")
    return obj


def _save_record(root, stage, rec):
    write_json_atomic(rec, os.path.join(root, record_rel(stage)))


def init(root, stage, brief, persona=None, run_kind="live"):
    if stage not in STAGES or run_kind not in ("live", "rehearsal"):
        raise Refused("stage must be 1 or 2 and run kind live or rehearsal")
    if os.path.exists(os.path.join(root, record_rel(stage))):
        raise Refused(f"{record_rel(stage)} exists; a conversation record is started once")
    refs = []
    for rel in [brief] + ([persona] if persona else []):
        r = ref_of(root, rel)
        if r["sha256"] is None:
            raise Refused(f"{rel}: not a project file")
        if FORBIDDEN_INPUT_RE.search(rel):
            raise Refused(f"{rel}: the Stakeholder may never read this path")
        refs.append(r)
    if lock_mode.persona_required(root, stage) and not persona:
        raise Refused("Stage 1 needs the persona the parent wrote from the brief")
    rec = {"stage": stage, "mode": lock_mode.mode(root), "run_kind": run_kind, "brief": refs[0], "persona": refs[1] if persona else None,
           "stakeholder_inputs": refs, "capture_dir": capture_dir(stage), "captures": [], "opening": None,
           "statements": []}
    _save_record(root, stage, rec)
    return rec


def write_sums(root, stage, rec):
    d = os.path.join(root, capture_dir(stage))
    lines = [f"{sha256_file(os.path.join(root, c['path']))}  {os.path.basename(c['path'])}\n"
             for c in sorted(rec["captures"], key=lambda c: os.path.basename(c["path"]))]
    p = os.path.join(d, SUMS)
    if os.path.exists(p):
        os.chmod(p, 0o644)
    with open(p, "w", encoding="utf-8", newline="") as fh:
        fh.write("".join(lines))
    os.chmod(p, 0o444)


def capture(root, stage, cid, speaker, timestamp, chat_bytes, label=None):
    rec = _load_record(root, stage)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", cid or ""):
        raise Refused("capture id: letters, digits, _ . - only")
    if speaker not in SPEAKERS:
        raise Refused(f"speaker must be one of {SPEAKERS}")
    if parse_ts(timestamp) is None or not SECONDS_TS_RE.match(timestamp):
        raise Refused("timestamp must be ISO 8601 with seconds and a zone, e.g. 2026-11-16T19:40:12-06:00 "
                      "(minute-rounded captures cannot prove a strictly later lock)")
    if any(c.get("id") == cid for c in rec["captures"]):
        raise Refused(f"capture {cid} already recorded; captures are write-once")
    try:
        chat_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("chat text is not UTF-8") from None
    if not chat_bytes.strip():
        raise Refused("chat text is empty")
    if rec["run_kind"] == "rehearsal" and label != MOCK_LABEL:
        raise Refused(f"a rehearsal capture must carry --label \"{MOCK_LABEL}\"")
    if rec["run_kind"] == "live" and label:
        raise Refused("a live capture carries no label")
    rel = f"{capture_dir(stage)}/{cid}.txt"
    full = os.path.join(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    head = f"CAPTURE_ID: {cid}\nSTAGE: {stage}\nSPEAKER: {speaker}\nTIMESTAMP: {timestamp}\n"
    head += f"LABEL: {label}\n" if label else ""
    with open(full, "xb") as fh:          # write-once: refuses an existing file
        fh.write(head.encode("utf-8") + b"---\n" + chat_bytes)
    os.chmod(full, 0o444)
    entry = {"id": cid, "speaker": speaker, "timestamp": timestamp, "path": rel, "sha256": sha256_file(full)}
    rec["captures"].append(entry)
    if stage == "1" and speaker == "stakeholder" and rec.get("opening") is None:
        rec["opening"] = cid
    write_sums(root, stage, rec)
    _save_record(root, stage, rec)
    return entry


def _capture_body(root, rec, cid):
    c = next((c for c in rec.get("captures", []) if isinstance(c, dict) and c.get("id") == cid), None)
    if c is None:
        return None, None
    with open(os.path.join(root, c["path"]), "rb") as fh:
        return c, parse_capture(fh.read())[1]


def statement(root, stage, sid, cid, kind, quote, brief_quote=None, auth_cid=None, auth_quote=None):
    rec = _load_record(root, stage)
    if kind not in KINDS:
        raise Refused(f"kind must be one of {KINDS}")
    if any(s.get("id") == sid for s in rec["statements"]):
        raise Refused(f"statement {sid} exists")
    c, body = _capture_body(root, rec, cid)
    if c is None or norm(quote) not in norm(body):
        raise Refused(f"the quote is not in capture {cid}")
    st = {"id": sid, "capture": cid, "kind": kind, "quote": quote}
    if brief_quote:
        st["brief_quote"] = brief_quote
    if auth_cid:
        st["authorized_by"] = {"capture": auth_cid, "quote": auth_quote or ""}
    rec["statements"].append(st)
    _save_record(root, stage, rec)
    return st


def _cited_capture_times(root, stage, subject):
    """(capture id, time) of every capture the receipt's sources cite, through statements or directly (Stages 1-2)."""
    obj, err = load_json_strict(os.path.join(root, SUBJECT[stage]))
    sources = obj.get("sources") if isinstance(obj, dict) and isinstance(obj.get("sources"), list) else []
    out = []
    for st in STAGES[: int(stage)]:
        rec, err = load_json_strict(os.path.join(root, record_rel(st)))
        if err or not isinstance(rec, dict):
            continue
        caps = {c.get("id"): c for c in rec.get("captures", []) if isinstance(c, dict)}
        stm = {x.get("id"): x for x in rec.get("statements", []) if isinstance(x, dict)}
        for s in sources:
            if not isinstance(s, dict):
                continue
            cid = stm.get(s.get("statement"), {}).get("capture") if s.get("statement") else s.get("capture")
            if cid in caps:
                out.append((cid, parse_ts(caps[cid].get("timestamp"))))
    return out


def _question_ref(root, stage, rec, qid, reply, quote, body):
    """Reconstruct the pair from current captures on both write and replay."""
    token = pair_answer(quote, stage)
    if not (text(qid) and reply and token and token == pair_answer(body, stage) and rec.get("stage") == stage):
        return None
    captures = rec["captures"]
    if not isinstance(captures, list) or not all(isinstance(c, dict) for c in captures):
        return None
    question = next((c for c in captures if c.get("id") == qid), None)
    if not question or question.get("speaker") != "lead" or reply.get("speaker") != "stakeholder":
        return None
    start, end = (parse_ts(c.get("timestamp")) for c in (question, reply))
    if not start or not end or start >= end:
        return None
    # Ties at either endpoint make adjacency ambiguous. File insertion order is irrelevant.
    for c in captures:
        if c is question or c is reply:
            continue
        t = parse_ts(c.get("timestamp"))
        if not t or start <= t <= end:
            return None
    for c in (question, reply):
        if c.get("path") != f"{capture_dir(stage)}/{c['id']}.txt" or not ref_current(root, c):
            return None
        with open(os.path.join(root, c["path"]), "rb") as fh:
            header, words = parse_capture(fh.read())
        if not header or any(header.get(k) != v for k, v in (
                ("CAPTURE_ID", c["id"]), ("STAGE", stage), ("SPEAKER", c["speaker"]), ("TIMESTAMP", c["timestamp"]))):
            return None
        if (c is question and not lock_question(words, stage)) or (c is reply and words != body):
            return None
    return {k: question[k] for k in ("id", "path", "sha256")}


def lock(root, stage, cid, quote, expect_sha256=None, question_capture=None):
    """Require the Stakeholder's own captured plain lock or confirmed reply. Also require that the
    stage receipt passes the structured-receipt precheck (gates/receipt.py: receipt built, view rendered from it);
    the expected sha256 (from the receipt card, never typed) equals the current receipt; and the lock capture is strictly
    later than every capture the receipt cites (slimming review section 1C and change 3)."""
    from gates import receipt as RC
    rec = _load_record(root, stage)
    c, body = _capture_body(root, rec, cid)
    if c is None or c.get("speaker") != "stakeholder" or not ref_current(root, c):
        raise Refused("a lock requires a Stakeholder capture")
    by = lock_mode.captured_by(quote)
    try:
        lock_mode.check(root, stage, by, rec.get("mode"), body)
    except ValueError as exc:
        raise Refused(str(exc)) from exc
    if norm(quote) not in norm(body):
        raise Refused(f"the quote is not in capture {cid}")
    if question_capture is not None:
        question = _question_ref(root, stage, rec, question_capture, c, quote, body)
        if not question:
            raise Refused("expected a lead lock question immediately followed by a bare Stakeholder affirmative. "
                          + (RECAP_RETRY if stage == "1" else ""))
    else:
        round_text = read_text(root, "logs/stakeholder/stage1.md") if stage == "1" else None
        if not captured_lock(quote, body, stage, round_text):
            raise Refused("the quote is not a plain lock. " + (RECAP_RETRY if stage == "1" else "Expected unconditional approval."))
    p = os.path.join(root, lock_rel(stage))
    if os.path.exists(p):
        raise Refused(f"{lock_rel(stage)} exists; a new lock is a new version (supersede it first)")
    subj = ref_of(root, SUBJECT[stage])
    if subj["sha256"] is None:
        raise Refused(f"{SUBJECT[stage]} missing")
    if expect_sha256 is not None and expect_sha256 != subj["sha256"]:
        raise Refused(f"expected sha256 {expect_sha256!r} is not the current {SUBJECT[stage]} ({subj['sha256']}); "
                      "generate the receipt card from the file (python3 -m gates.receipt check)")
    pc = RC.precheck_record(root, stage, [expect_sha256] if expect_sha256 is not None else None)
    pc["mode"] = rec["mode"]
    if pc["result"] != "PASS":
        raise Refused(f"structured-receipt precheck FAIL for Stage {stage}: {pc['failing']}")
    t = parse_ts(c.get("timestamp"))
    early = [x for x, tx in _cited_capture_times(root, stage, subj) if tx is None or t is None or not t > tx]
    if early:
        raise Refused(f"the lock capture {cid} is not strictly later than cited capture(s) {sorted(set(early))}")
    obj = {"stage": stage, "mode": rec["mode"], "by": by, "subject": subj, "conversation": record_rel(stage), "capture": cid, "quote": quote,
           "receipt_precheck": pc}
    if question_capture is not None:
        obj["lock_question"] = question
    write_json_atomic(obj, p)
    return obj


# ------------------------------------------------------------------------------------------------ checks (G1, G2)
class Conversation:
    def __init__(self, rec, bodies, brief_text):
        self.rec = rec
        self.captures = {c["id"]: c for c in rec.get("captures", []) if isinstance(c, dict) and text(c.get("id"))}
        self.bodies = bodies
        self.statements = {s["id"]: s for s in rec.get("statements", []) if isinstance(s, dict) and text(s.get("id"))}
        self.brief_text = brief_text or ""


def _in(quote, body):
    return text(quote) and body is not None and norm(quote) in norm(body)


def conversation_checks(g, stage):
    """Every check on one stage's conversation record. Returns a Conversation (possibly partial) or None."""
    L = f"Stage {stage} chat"
    rel = record_rel(stage)
    rec = g.load(rel, f"{L} record")
    if rec is None:
        g.add(f"{L}: conversation captured", False, f"{rel} missing: Stage {stage} runs as a captured group chat with the Stakeholder")
        return None
    root = g.root
    g.add(f"{L}: record stage", str(rec.get("stage")) == stage, f"stage must equal {stage}")
    g.add(f"{L}: run mode unchanged", rec.get("mode") == lock_mode.mode(root), "must match run start")
    kind = rec.get("run_kind")
    g.add(f"{L}: run kind", kind in ("live", "rehearsal"), "run_kind live | rehearsal")
    brief = rec.get("brief")
    ok_brief = ref_current(root, brief)
    if ok_brief:
        g.use(brief["path"])
    g.add(f"{L}: brief current", ok_brief, "brief {path, sha256} current")
    brief_text = read_text(root, brief["path"]) if ok_brief else None
    # Stakeholder isolation (rules 32): exactly the brief and the persona, nothing forbidden.
    persona = rec.get("persona")
    inputs = rec.get("stakeholder_inputs")
    if lock_mode.persona_required(root, stage) or persona is not None:
        ok_p = ref_current(root, persona)
        if ok_p:
            g.use(persona["path"])
        ptxt = read_text(root, persona["path"]) if ok_p else None
        g.add(f"{L}: persona written from the brief", ok_p and ok_brief and ptxt is not None
              and os.path.basename(brief["path"]) in ptxt, "persona {path, sha256} current and names the brief file")
    want = {r["path"] for r in (brief, persona) if isinstance(r, dict) and text(r.get("path"))}
    got = [r for r in inputs] if isinstance(inputs, list) else None
    got_paths = {r.get("path") for r in got if isinstance(r, dict)} if got is not None else None
    bad = sorted(p for p in (got_paths or set()) if not text(p) or FORBIDDEN_INPUT_RE.search(p))
    g.add(f"{L}: Stakeholder reads only the brief and the persona",
          got is not None and got_paths == want and not bad and all(ref_current(root, r) for r in got),
          f"stakeholder_inputs must be exactly {sorted(want)}, current" + (f"; forbidden: {bad}" if bad else "")
          + (f"; got {sorted(p for p in got_paths if p)}" if got_paths is not None and got_paths != want else ""))
    # Captures (rule 31).
    caps = rec.get("captures")
    caps = caps if isinstance(caps, list) else []
    cdir = capture_dir(stage)
    ids = [c.get("id") for c in caps if isinstance(c, dict)]
    shape_bad = [c.get("id") if isinstance(c, dict) else c for c in caps if not (
        isinstance(c, dict) and text(c.get("id")) and c.get("speaker") in SPEAKERS and parse_ts(c.get("timestamp"))
        and c.get("path") == f"{cdir}/{c.get('id')}.txt")]
    g.add(f"{L}: captures well-formed", bool(caps) and not shape_bad and len(set(ids)) == len(ids),
          f"captures [{{id, speaker {SPEAKERS}, timestamp ISO with zone, path {cdir}/<id>.txt}}], ids unique"
          + (f"; bad: {shape_bad}" if shape_bad else ""))
    stale, writable, header_bad, label_bad, bodies = [], [], [], [], {}
    for c in caps:
        if not isinstance(c, dict) or not text(c.get("id")) or not text(c.get("path")):
            continue
        if not ref_current(root, c):
            stale.append(c.get("id"))
            continue
        g.use(c["path"])
        full = os.path.join(root, c["path"])
        if not is_readonly(full):
            writable.append(c["id"])
        with open(full, "rb") as fh:
            h, body = parse_capture(fh.read())
        if h is None or h.get("CAPTURE_ID") != c["id"] or h.get("STAGE") != stage or h.get("SPEAKER") != c.get("speaker") \
                or h.get("TIMESTAMP") != c.get("timestamp"):
            header_bad.append(c["id"])
            continue
        bodies[c["id"]] = body
        lab = h.get("LABEL", "")
        if (kind == "live" and mock_label(lab)) or (kind == "rehearsal" and lab != MOCK_LABEL):
            label_bad.append(c["id"])
    g.add(f"{L}: capture hashes generated from the files", not stale,
          "each capture's sha256 equals the file's sha256" + (f"; mismatched or missing: {stale}" if stale else ""))
    g.add(f"{L}: captures read-only", not writable, "chmod a-w on every capture" + (f"; writable: {writable}" if writable else ""))
    g.add(f"{L}: capture headers match the record", not header_bad, "CAPTURE_ID, STAGE, SPEAKER, TIMESTAMP" + (f"; bad: {header_bad}" if header_bad else ""))
    g.add(f"{L}: rehearsal mocks never count as live", not label_bad,
          f"live run: no mock label; rehearsal: every capture labelled {MOCK_LABEL}" + (f"; bad: {label_bad}" if label_bad else ""))
    sums_rel = f"{cdir}/{SUMS}"
    sums_txt = read_text(root, sums_rel)
    if sums_txt is not None:
        g.use(sums_rel)
    want_lines = sorted(f"{c['sha256']}  {os.path.basename(c['path'])}" for c in caps
                        if isinstance(c, dict) and c.get("id") not in stale and text(c.get("sha256")) and text(c.get("path")))
    got_lines = sorted(x for x in (sums_txt or "").split("\n") if x.strip())
    g.add(f"{L}: SHA256SUMS lists every capture", sums_txt is not None and got_lines == want_lines and not stale,
          f"{sums_rel} in sha256sum format, one line per capture, generated from the files")
    conv = Conversation(rec, bodies, brief_text)
    who = {cid: c.get("speaker") for cid, c in conv.captures.items()}
    if stage == "1":
        op = rec.get("opening")
        st_caps = sorted((parse_ts(c["timestamp"]), cid) for cid, c in conv.captures.items()
                         if c.get("speaker") == "stakeholder" and parse_ts(c.get("timestamp")))
        g.add(f"{L}: Stakeholder opened the case", text(op) and who.get(op) == "stakeholder" and bool(st_caps) and st_caps[0][1] == op,
              "opening = the Stakeholder's first captured message")
    else:
        g.add(f"{L}: Stakeholder took part", "stakeholder" in who.values(), "at least one captured Stakeholder message in Stage 2")
    statement_checks(g, L, conv)
    return conv


def _authorized(conv, s):
    """True when the statement is the owner's own words, or an owner capture authorises it (quote in that capture)."""
    if conv.captures.get(s.get("capture"), {}).get("speaker") == "owner":
        return True
    a = s.get("authorized_by")
    return (isinstance(a, dict) and conv.captures.get(a.get("capture"), {}).get("speaker") == "owner"
            and _in(a.get("quote"), conv.bodies.get(a.get("capture"))))


def stakeholder_statement(conv, s):
    return conv.captures.get(s.get("capture"), {}).get("speaker") == "stakeholder"


def statement_checks(g, L, conv):
    sts = conv.rec.get("statements")
    sts = sts if isinstance(sts, list) else None
    g.add(f"{L}: statements listed", sts is not None, "statements: [{id, capture, kind, quote, ...}]")
    shape, missing, fact_bad, pref_fact, rule_bad, num_bad = [], [], [], [], [], []
    brief_nums = numbers(conv.brief_text, words=True)
    for s in sts or []:
        if not (isinstance(s, dict) and text(s.get("id")) and s.get("kind") in KINDS and text(s.get("quote"))):
            shape.append(s.get("id") if isinstance(s, dict) else s)
            continue
        if not _in(s["quote"], conv.bodies.get(s.get("capture"))):
            missing.append(s["id"])
            continue
        speaker = conv.captures[s["capture"]].get("speaker")
        if s["kind"] == "brief_fact":
            if not _in(s.get("brief_quote"), conv.brief_text):
                fact_bad.append(s["id"])
            if PREFERENCE_RE.search(s["quote"]):
                pref_fact.append(s["id"])
        if s["kind"] in ("rule_change", "twist") and not stakeholder_statement(conv, s):
            rule_bad.append(s["id"])
        if speaker != "stakeholder":
            extra = numbers(s["quote"]) - brief_nums
            if extra:
                num_bad.append(f"{s['id']}: {sorted(extra)}")
    g.add(f"{L}: statements well-formed", not shape, f"kind in {KINDS}" + (f"; bad: {shape}" if shape else ""))
    g.add(f"{L}: every statement is in its capture", not missing,
          "each statement's quote appears in the capture it names" + (f"; not captured: {missing}" if missing else ""))
    g.add(f"{L}: brief facts quote the brief", not fact_bad,
          "a brief_fact carries a brief_quote found in the brief" + (f"; bad: {fact_bad}" if fact_bad else ""))
    g.add(f"{L}: a stakeholder preference is not a brief fact", not pref_fact,
          "a statement worded as a preference or a gap in the brief is kind preference/clarification" + (f"; bad: {pref_fact}" if pref_fact else ""))
    g.add(f"{L}: rule, threshold or definition changes need a Stakeholder capture", not rule_bad,
          "a rule_change or twist quotes the Stakeholder" + (f"; bad: {rule_bad}" if rule_bad else ""))
    g.add(f"{L}: numbers traced to brief or Stakeholder", not num_bad,
          "only the Stakeholder supplies new numbers"
          + (f"; untraced: {num_bad}" if num_bad else ""))


def source_checks(g, label, sources, convs, brief_text):
    """The sources a decision document or framing cites: brief quotes and Stakeholder/owner statements in captures."""
    L = f"{label} sources"
    ok_list = isinstance(sources, list) and bool(sources)
    g.add(f"{L} listed", ok_list, "sources: [{brief_quote} | {statement, use} | {capture, quote, use}]")
    sources = sources if ok_list else []
    stmts, caps = {}, {}
    for c in convs:
        for sid, s in c.statements.items():
            stmts[sid] = (c, s)
        for cid in c.captures:
            caps[cid] = c
    n_brief = n_chat = 0
    bad_shape, brief_bad, uncaptured, as_fact, use_bad, cited_ts = [], [], [], [], [], []
    for i, s in enumerate(sources):
        if not isinstance(s, dict):
            bad_shape.append(i)
            continue
        if "brief_quote" in s and len(s) == 1:
            n_brief += 1
            if not _in(s["brief_quote"], brief_text):
                brief_bad.append(i)
            continue
        use = s.get("use")
        if use not in USES:
            bad_shape.append(i)
            continue
        if text(s.get("statement")) and set(s) <= {"statement", "use"}:
            n_chat += 1
            hit = stmts.get(s["statement"])
            if hit is None or not _in(hit[1].get("quote"), hit[0].bodies.get(hit[1].get("capture"))):
                uncaptured.append(s["statement"])
                continue
            conv, st = hit
            cited_ts.append(parse_ts(conv.captures[st["capture"]]["timestamp"]))
            if use == "fact" and st.get("kind") != "brief_fact":
                as_fact.append(s["statement"])
            elif use in ("rule_change", "twist") and (st.get("kind") != use or not stakeholder_statement(conv, st)):
                use_bad.append(s["statement"])
        elif text(s.get("capture")) and set(s) <= {"capture", "quote", "use"}:
            n_chat += 1
            conv = caps.get(s["capture"])
            if conv is None or not _in(s.get("quote"), conv.bodies.get(s["capture"])):
                uncaptured.append(f"{s['capture']}: {s.get('quote')!r}")
                continue
            cited_ts.append(parse_ts(conv.captures[s["capture"]]["timestamp"]))
            if use == "fact":
                as_fact.append(s["capture"])
            elif use in ("rule_change", "twist"):
                use_bad.append(s["capture"])
        else:
            bad_shape.append(i)
    g.add(f"{L} well-formed", not bad_shape, f"use in {USES}" + (f"; bad entries: {bad_shape}" if bad_shape else ""))
    g.add(f"{L} cite the brief and the captures", n_brief > 0 and n_chat > 0, f"brief quotes {n_brief}, chat citations {n_chat}")
    g.add(f"{L}: brief quotes are in the brief", not brief_bad, f"bad entries: {brief_bad}" if brief_bad else "all found")
    g.add(f"{L}: every stakeholder statement cited is in a capture", not uncaptured,
          "cited statements and quotes found in a current capture" + (f"; not captured: {uncaptured}" if uncaptured else ""))
    g.add(f"{L}: no preference or chat remark used as a brief fact", not as_fact,
          "use 'fact' only for a brief_fact statement" + (f"; bad: {as_fact}" if as_fact else ""))
    g.add(f"{L}: rule changes cited only with Stakeholder authority", not use_bad,
          "use rule_change/twist only for a Stakeholder statement of that kind" + (f"; bad: {use_bad}" if use_bad else ""))
    return [t for t in cited_ts if t is not None]


def lock_checks(g, stage, conv, cited_ts):
    """Require a captured Stakeholder lock (rule 35)."""
    L = f"Stage {stage} Stakeholder lock"
    rel = lock_rel(stage)
    lk = g.load(rel, L)
    if not isinstance(lk, dict):
        g.add(f"{L}: Stakeholder's own words captured", False, f"{rel} missing")
        return
    subj = lk.get("subject")
    g.add(f"{L}: for the current {SUBJECT[stage]}", isinstance(subj, dict) and subj.get("path") == SUBJECT[stage]
          and ref_current(g.root, subj), "subject {path, sha256} = the current file")
    g.add(f"{L}: names this stage's conversation", lk.get("conversation") == record_rel(stage), f"conversation = {record_rel(stage)}")
    cid = lk.get("capture")
    if not text(cid):
        g.add(f"{L}: invalid capture", False, "expected a capture id")
        return
    c = conv.captures.get(cid) if conv else None
    body = conv.bodies.get(cid) if conv else None
    g.add(f"{L}: Stakeholder's own words", c is not None and c.get("speaker") == "stakeholder",
          f"capture {cid!r} must be from the Stakeholder")
    q = lk.get("quote")
    try:
        lock_mode.check(g.root, stage, lk.get("by"), lk.get("mode"), body)
        g.add(f"{L}: lock mode", lk.get("by") == lock_mode.captured_by(q) and lk.get("stage") == stage,
              "lock marker and stage must match")
    except ValueError as exc:
        g.add(f"{L}: lock mode", False, str(exc))
    g.add(f"{L}: quote is in the Stakeholder capture", _in(q, body), "quote found in the capture")
    if "lock_question" in lk:
        ref = lk["lock_question"]
        valid = (isinstance(ref, dict) and conv is not None
                 and ref == _question_ref(g.root, stage, conv.rec, ref.get("id"), c, q, body))
        g.add(f"{L}: confirmation pair", valid, "current lead lock question immediately followed by a bare affirmative")
    else:
        round_text = read_text(g.root, "logs/stakeholder/stage1.md") if stage == "1" else None
        g.add(f"{L}: plain lock words", captured_lock(q, body, stage, round_text),
              RECAP_RETRY if stage == "1" else "the quote says lock/approve/confirm/agree/go ahead/sign off/accept, not negated or conditional ('no changes' is fine)")
    t = parse_ts(c.get("timestamp")) if c else None
    late = t is not None and all(t > x for x in cited_ts)
    g.add(f"{L}: after every message it relies on", late,
          "the lock capture is strictly later than every cited capture (a tie is refused; slimming review 1C, probe P6)")
    from gates import receipt as RC
    ok_pc, det_pc = RC.recorded_precheck_ok(g.root, lk, stage)
    g.add(f"{L}: structured receipt checked before the lock", ok_pc, det_pc)
    return lk


# ------------------------------------------------------------------------------------------------ CLI
def _args(a):
    out, pos, i = {}, [], 0
    while i < len(a):
        if a[i].startswith("--"):
            if i + 1 >= len(a):
                raise Refused(f"{a[i]} needs a value")
            out[a[i][2:].replace("-", "_")] = a[i + 1]
            i += 2
        else:
            pos.append(a[i])
            i += 1
    return pos, out


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    if len(a) < 2 or a[0] not in ("init", "capture", "statement", "lock") or not os.path.isdir(a[1]):
        print(__doc__)
        return 2
    cmd, root = a[0], a[1]
    try:
        _, o = _args(a[2:])
        stage = o.get("stage")
        if stage not in STAGES:
            raise Refused("--stage 1 or 2")
        if cmd == "init":
            res = init(root, stage, o["brief"], o.get("persona"), o.get("run_kind", "live"))
        elif cmd == "capture":
            with open(o["text_file"], "rb") as fh:
                res = capture(root, stage, o["id"], o["speaker"], o["timestamp"], fh.read(), o.get("label"))
        elif cmd == "statement":
            res = statement(root, stage, o["id"], o["capture"], o["kind"], o["quote"], o.get("brief_quote"),
                            o.get("authorized_by"), o.get("authorized_quote"))
        else:
            if not text(o.get("expect_sha256")):
                raise Refused("--expect-sha256 <the receipt sha256 from the receipt card> is required for a lock")
            res = lock(root, stage, o["capture"], o["quote"], o["expect_sha256"], o.get("question_capture"))
    except (Refused, KeyError, ValueError, OSError) as e:
        print(json.dumps({"result": "REFUSED", "error": f"{type(e).__name__}: {e}"}))
        return 1
    print(json.dumps({"result": "OK", cmd: res}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
