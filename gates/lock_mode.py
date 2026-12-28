"""One run-start switch. Labels on evidence are assertions, never switches."""
import re
from pathlib import Path

from gates.common import load_json_strict

SIM_LOCK = "SIMULATED_STAKEHOLDER_LOCK"


def mode(root):
    start = Path(root) / "run_start.json"
    if not start.exists():
        return "REAL"
    record, error = load_json_strict(start)
    if error or not isinstance(record, dict) or start.is_symlink():
        raise ValueError("invalid run_start.json")
    flag = record.get("simulation_mode", False)
    if type(flag) is not bool:
        raise ValueError("simulation_mode must be a JSON boolean")
    return "SIMULATED" if flag else "REAL"


def persona_required(root, stage):
    return stage == "1" and mode(root) == "SIMULATED"


def mock_approval_forbidden(root, stage, label):
    return stage == "5" and bool(label) and mode(root) == "REAL"


def _conversation_mode(root):
    expected = mode(root)
    # Project conversations predate the first lock. A later start-file edit
    # cannot turn an existing conversation into a simulation (or vice versa).
    for n in (1, 2):
        path = Path(root) / f"artifacts/stage{n}/conversation.json"
        if not path.is_file():
            continue
        chat, error = load_json_strict(path)
        if error or not isinstance(chat, dict) or chat.get("mode") != expected:
            raise ValueError(f"run mode changed since Stage {n}; start a new run")
        if expected == "REAL" and chat.get("run_kind") == "rehearsal":
            raise ValueError("rehearsal captures cannot lock a real-world run")
    return expected


def check(root, stage, by, recorded_mode, words="", signoff=False):
    stage = str(stage)
    expected = _conversation_mode(root)
    if recorded_mode != expected:
        raise ValueError(f"lock mode must match run start ({expected}); start a new run to change mode")
    technical = stage in ("3", "4")
    actor = "parent" if technical else SIM_LOCK if expected == "SIMULATED" else "stakeholder"
    check_wording(stage, by, expected, words)
    if by != actor:
        raise ValueError(f"stage {stage} requires --by {actor} in {expected} mode")
    if stage == "5" and not signoff:
        raise ValueError("Stage 5 requires prior Analyst sign-off")
    return actor


def check_wording(stage, by, expected, words):
    """Validate wording independently of the run directory during transcript replay."""
    if expected == "REAL" and SIM_LOCK in f"{by} {words}".upper():
        raise ValueError(f"{SIM_LOCK} forbidden in real-world mode")
    # Stage 1: any wording that calls the lock itself simulated ("Simulated stakeholder lock", "Simulated approval",
    # "Approved (simulation)"). Talking about a simulation ("Let's simulate demand") is not that.
    if expected == "REAL" and stage == "1" and re.search(
            r"\bsimulat(?:ed|ion)[\W_]*(?:stakeholder|lock|approval|approved|sign[- ]?off)\b(?!\s+rates?)"
            r"|\bthis (?:lock |approval )?is (?:a )?simulation(?=\s*(?:[.!?]|$))"
            r"|[(\[]\s*simulat(?:ed|ion)\s*[)\]]", f"{by} {words or ''}", re.I):
        raise ValueError(f"simulated lock wording ({SIM_LOCK}) forbidden in real-world mode")


def captured_by(quote):
    return SIM_LOCK if SIM_LOCK in str(quote).upper() else "stakeholder"
