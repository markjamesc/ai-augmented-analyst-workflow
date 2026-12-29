"""Build an isolated synthetic exercise. No monitor or watchdog is started."""
import argparse
import json
import shutil
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gates import review_identity
from gates.harness.files import read
from gates.tests.test_hardened_harness import PYTHON, SyntheticRun

QUOTE = "Pause if answer exceeds 95%."
TRACK = PYTHON.replace("""    Path(os.environ["HARNESS_LIVE_OUT"]).write_text('{"answer":1}')""", '''
    import sqlite3
    db = sqlite3.connect("file:input/data.sqlite?immutable=1", uri=True)
    answer = db.execute("SELECT max(id) FROM \\"a'b\\"").fetchone()[0]
    Path(os.environ["HARNESS_LIVE_OUT"]).write_text(json.dumps(dict(answer=answer)))''')


class Exercise(SyntheticRun, unittest.TestCase):
    def cli(self, action, *args, **kwargs):
        if action == "init" and self.simulation:
            args = (*args, "--simulation")
        return super().cli(action, *args, **kwargs)

    def build(self, out, simulation):
        self.simulation = simulation
        self.setUp()
        self.note.write_text("Use 95%.")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id\n## Holds\n- " + QUOTE)
        self.tracks(python=TRACK)
        self.close(4)
        self.cli("fragility")
        self.put("stage5/stage5_conclusion.md", QUOTE + " Observational only.")
        self.put("stage5/stage5_submission.json", {"decision": "wait"})
        data = read(Path(self.cli("holds").strip()))
        row, = data["holds"]
        row.update(metric="answer", trip_condition="comparison_true")
        self.put("stage5/holds_v2.json", data)
        self.review(review_identity.subjects(self.root, 5), stage=5)
        self.close(5)
        shutil.copytree(self.root, out / "case")
        return row["hold_id"]


def build(out, simulation=True):
    exercise = Exercise()
    try:
        hold = exercise.build(out, simulation)
    finally:
        exercise.doCleanups()
    for name, value in (("normal", 94), ("boundary", 95), ("trip1", 96), ("trip2", 97),
                        ("trip3", 98), ("changed", 99), ("empty", None)):
        path = out / (name + ".sqlite")
        shutil.copyfile(out / "case/input/data.sqlite", path)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('DELETE FROM "a\'b"')
            if value:
                db.execute('INSERT INTO "a\'b"(id) VALUES(?)', (value,))
            if name == "changed":
                db.execute("DROP VIEW v")
        path.chmod(0o444)
    settings = dict(metric_pointer="/answer", unit="percent", source_id="synthetic",
                    check_every_hours=1, grace_hours=1, freshness_hours=4, consecutive_trips=2,
                    starts_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
                    approval="EXERCISE ONLY", owner="exercise", cadence="hourly",
                    persistence_rule="two distinct consecutive trips", expiry="none",
                    required_response="Pause and review the synthetic answer.")
    (out / "settings.json").write_text(json.dumps(settings, indent=2) + "\n")
    return hold


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    out = parser.parse_args().out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("use an empty directory")
    hold = build(out)
    print(f'python3 -B -m gates.monitor setup "$out/case" --hold {hold} --settings "$out/settings.json" --dir "$out/mon"')
    print('python3 -B -m gates.monitor_watchdog "$out/mon"')
    print('python3 -B -m gates.monitor check "$out/mon" --snapshot "$out/normal.sqlite" --as-of "$now"')
