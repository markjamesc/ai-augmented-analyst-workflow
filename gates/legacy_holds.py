"""Check the original V2 restrictions independently of later index additions."""
from hashlib import sha256
from pathlib import Path

from gates.harness.files import read, require


def entry(row):
    _, date, request, decision, conclusion, folder, _ = map(str.strip, row.split("|"))
    case = folder.split("/")[1]
    return dict(hold_id="v2-" + case, case_id=case,
                source_ref=dict(path="requests/index.md", sha256=sha256(row.encode()).hexdigest()),
                scope=decision, restriction=conclusion, status="active",
                provenance_status="unverified_v2", verification_run_ref=None)


def validate(directory=Path(__file__).resolve().parents[1] / "requests"):
    rows = [r for r in (directory / "index.md").read_text().splitlines() if r.startswith("| 2026-12-22 |")]
    expected = [entry(row) for row in rows[:3]]
    require([item["case_id"] for item in expected] ==
            ["nyc-dob-complaints", "austin-open-policing", "lafd-response-metrics"]
            and read(directory / "legacy_holds.json") == expected, "invalid legacy holds")
    return True


if __name__ == "__main__":
    validate()
