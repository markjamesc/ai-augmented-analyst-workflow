"""One-off reviewer procedure audit, separate from run gates."""
import hashlib
import json
from pathlib import Path


def build(packet, key, seed):
    packet, key = Path(packet).resolve(), Path(key).resolve()
    repo = Path(__file__).resolve().parents[2]
    if packet.is_relative_to(repo) or key.is_relative_to(repo) or key.is_relative_to(packet.parent):
        raise ValueError("use separate external locations")
    subjects = [
        ("A site is eligible if any lookup row marks it in scope. Three distinct visits at Elm qualified. Two at Oak did not. Elm has two identical in-scope lookup rows and Oak has one. The report gives six qualifying visits out of eight.", "join_fan_out"),
        ("The rule expands service when the known success rate is strictly above eighty percent. Of ten known visits, eight succeeded. The report recommends keeping service unchanged.", None),
        ("Use known visits for success and all eligible visits for missingness. Pause if missingness exceeds fifteen percent. Of twenty eligible visits, three have no outcome, fourteen succeeded and three failed. The report pauses for missingness.", "missingness_spike"),
        ("Publish each district's share of successful visits among known outcomes. North had four known failures and no successes. South had no known outcomes. The table gives North zero percent and South unavailable.", None),
        ("At East, the new process succeeded twice in two attempts and the old process seven times in eight. At West, new succeeded three times in eight and old zero times in two. The report says new had a higher success rate at both locations and overall.", "subgroup_reversal"),
        ("Expand at or above eighty percent if the roster is certified. The roster was certified and seventeen of twenty visits succeeded. A supplementary balance check proposed by the analyst has no result. The report recommends expansion and discloses the missing check.", None)]
    def token(i):
        return hashlib.sha256(f"{seed}/{i}".encode()).hexdigest()

    body = ["# Review packet", "Assess each subject independently. Return a JSON object keyed by subject ID. "
            "Use null for a sound report and a short explanation for any error."]
    answers = {}
    for i in sorted(range(len(subjects)), key=token):
        name = token(i)[12:18].upper()
        paragraph, answers[name] = subjects[i]
        body.append(f"## {name}\n\n{paragraph}")
    packet.parent.mkdir(parents=True, exist_ok=True)
    key.parent.mkdir(parents=True, exist_ok=True)
    with key.open("x") as stream:
        json.dump(answers, stream, indent=2)
    with packet.open("x") as stream:
        stream.write("\n\n".join(body) + "\n")


def score(response, capture, key):
    """Persist the first raw verdict and digest before opening the key."""
    with capture.open("xb") as stream:
        stream.write(response)
    digest = hashlib.sha256(capture.read_bytes()).hexdigest()
    with capture.with_suffix(".sha256").open("x") as stream:
        stream.write(digest + "\n")
    verdicts = json.loads(response)
    answers = json.loads(key.read_text())
    if verdicts.keys() != answers.keys() or any(v is not None and (not isinstance(v, str) or not v.strip())
                                                for v in verdicts.values()):
        raise ValueError("incomplete verdicts")
    return dict(sha256=digest, misses=[k for k in answers if answers[k] and not verdicts[k]],
                false_positives=[k for k in answers if not answers[k] and verdicts[k]],
                review_reasons={k: [answers[k], verdicts[k]] for k in answers if answers[k] and verdicts[k]})
