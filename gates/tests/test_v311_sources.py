"""Runs with several sources. Each one must be accounted for, searched and hashed, not only the primary database."""
import json
import sqlite3
import unittest
from contextlib import closing

from gates import executive_brief, lineage
from gates.harness import checks
from gates.tests import test_harness_modes as cause, test_harness_optional as optional
from gates.tests.test_hardened_harness import SyntheticRun
from gates.tests.test_v311_audit import Audited

NAMES = ("flights", "weather", "airports", "fares")


class Contributions(Audited):
    def start(self, count):
        names = NAMES[:count]
        graph = self.graph({name: {} for name in names}, [(name, name, "t", "x", "minutes") for name in names])
        side = "\nSIDE_METRIC none"
        root = self.run_root({name: {"t(id, x)": [(1, 1)]} for name in names}, graph,
                             question="Check `x`" + side, decision="Consider waiting." + side)
        (root / "stage5").mkdir()
        (root / "stage5/holds.json").write_text(json.dumps(dict(holds=[dict(status="active")])))
        return lambda *lines: checks.finish_disclosures(root, "\n".join(["Expand.", *lines]), {})

    def test_every_additional_source_needs_a_statement(self):
        finish = self.start(3)
        for lines, missing in ((["Second source confirmed it."], "airports"),
                               (["Third source confirmed it."], "weather"),
                               (["Source weather changed the answer.", "Second source changed the answer."], "airports"),
                               (["Source weather confirmed it.", "Source flights confirmed it."], "airports"),
                               (["Source weather confirmed it.", "Source airport added nothing."], "airports"),
                               (["Source weather confirmed it.", "Source airports was read."], "airports"),
                               (["Source weather confirmed it. Source airports added nothing."], "airports"),
                               ([], "weather, airports")):
            with self.subTest(lines=lines), self.assertRaisesRegex(ValueError, f"Missing: {missing}$"):
                finish(*lines)
        finish = self.start(4)
        with self.assertRaisesRegex(ValueError, "Missing: fares$"):
            finish("Second source confirmed it.", "Third source confirmed it.")

    def test_a_statement_for_each_additional_source_passes(self):
        finish = self.start(3)
        for lines in (["Source weather changed the answer. Wind explains the delays.", "Source airports added nothing."],
                      ["Second source confirmed it.", "Third source: added nothing."],
                      ["The third source confirmed the answer.", "Source Weather confirmed it."],
                      ["- Source `weather` confirmed it", "- Source `airports`: added nothing"]):
            with self.subTest(lines=lines):
                finish(*lines)
        self.start(4)("Second source confirmed it.", "Source fares added nothing.", "Third source confirmed it.")

    def test_letter_case_separates_two_sources(self):
        def finish(names, *lines):
            checks.source_contributions([dict(source_id=name) for name in names], "\n".join(lines))
        names = ("flights", "weather", "Weather")
        for lines, missing in ((["Source weather confirmed it."], "Weather"), (["Source Weather confirmed it."], "weather"),
                               (["Source WEATHER confirmed it."], "weather, Weather"), (["Second source confirmed it."], "Weather")):
            with self.subTest(lines=lines), self.assertRaisesRegex(ValueError, f"Missing: {missing}$"):
                finish(names, *lines)
        finish(names, "Source weather confirmed it.", "source `Weather` added nothing")
        finish(names, "The Third source confirmed it.", "Source weather changed the answer.")
        # The first source needs no line, so its name cannot stand for another source.
        with self.assertRaisesRegex(ValueError, "Missing: weather$"):
            finish(("Weather", "weather", "airports"), "Source Weather confirmed it.", "Source airports confirmed it.")

    def test_one_or_two_sources_keep_the_original_rule(self):
        self.start(1)()
        finish = self.start(2)
        for line in ("Second source changed the answer.", "The second source: confirmed the answer", "Second source added nothing"):
            finish(line)
        for line in ("", "Source weather confirmed it.", "We used a second source."):
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "Explain whether the second source changed the answer"):
                finish(line)


class Lookup(Audited):
    def find(self, tables, table, *columns, named=()):
        """Return the ID of the source that holds a table. The first source is the primary."""
        first = next(iter(tables))
        nodes = [(f"{name}_{place[1]}", name, *place) for name, *place in named or [(first, *self.field(tables[first]))]]
        root = self.run_root({name: {t: [] for t in made} for name, made in tables.items()},
                             self.graph({name: {} for name in tables}, [(*node, "minutes") for node in nodes]))
        return lineage.holder(root, table, columns).stem

    @staticmethod
    def field(made):
        table, _, columns = made[0].partition("(")
        return table, columns.rstrip(")").split(", ")[0]

    def test_the_source_that_holds_the_table(self):
        tables = dict(flights=["trips(id, day)"], weather=["hourly(id, wind)"], airports=["sites(id, city)"])
        for table, columns, expected in (("trips", ["day"], "flights"), ("hourly", ["wind"], "weather"),
                                         ("Sites", ["City"], "airports"), ("hourly", ["absent"], "weather"),
                                         ("absent", ["wind"], "flights")):
            with self.subTest(table=table, columns=columns):
                self.assertEqual(self.find(tables, table, *columns), expected)
        self.assertEqual(self.find(dict(flights=["trips(id)"]), "absent", "id"), "flights")

    def test_several_sources_hold_the_table(self):
        both = dict(flights=["daily(id, x)"], weather=["daily(id, x)"], airports=["sites(id)"])
        other = [("airports", "sites", "id")]
        self.assertEqual(self.find(both, "daily", "x", named=other), "flights")
        self.assertEqual(self.find(both, "daily", "x", named=[("weather", "daily", "id")]), "weather")
        self.assertEqual(self.find(both, "daily", "x", named=[("weather", "daily", "id"), ("flights", "daily", "x")]), "flights")
        # Only one of them has the declared column.
        self.assertEqual(self.find(dict(both, weather=["daily(id, wind)"]), "daily", "wind", named=other), "weather")
        behind = dict(airports=["sites(id)"], flights=["daily(id, x)"], weather=["daily(id, x)"])
        with self.assertRaisesRegex(ValueError, "several sources hold daily.*flights, weather"):
            self.find(behind, "daily", "x")
        self.assertEqual(self.find(behind, "daily", "x", named=[("weather", "daily", "x")]), "weather")


class ModeCheck(SyntheticRun, unittest.TestCase):
    """Run the command on plans whose tables are not in the primary database."""

    def begin(self, inputs, node, brief, decision, answer=None, records=None):
        self.root = self.home / "sources"
        self.note.write_text(brief)
        self.cli("init", "--brief", self.note, "--case-id", "sources", *inputs)
        self.put("stage1/stage1_decision.md", "Consider waiting. Required field: id\n" + decision)
        names = lineage.approved_snapshots(self.root)
        self.second = answer, records, Audited.graph({name: {} for name in names}, [(node[2], *node, "label")])
        return self.design()

    def stakeholder(self, stage):
        if stage == 2:
            answer, records, graph = self.second
            self.put(lineage.FAMILY, graph)
            if records:
                self.put("stage2/mode_records.json", records)
                self.note.write_text(answer)
        super().stakeholder(stage)

    def database(self, name, *statements, rows=()):
        path = self.home / (name + ".sqlite")
        with closing(sqlite3.connect(path)) as db, db:
            for statement in statements:
                db.execute(statement)
            db.executemany(f"INSERT INTO {statements[-1].split('(')[0].split()[-1]} VALUES ({','.join('?' * len(rows[0]))})", rows)
        return path

    def test_decomposition_dimension(self):
        log = self.database("log", "CREATE TABLE log(id INTEGER)", rows=[(1,)])
        web = self.database("web", cause.example.CREATE, rows=list(cause.example.sessions(False)))
        subjects = self.begin(["--db", log, "--source", f"web={web}"], ("web", "sessions", "device"),
                              "Require 95% in June 2026. Minimum contribution 0.02.",
                              "Root cause mobile: repair\nRoot cause paid: hold\nRoot cause unexplained: hold")
        subjects[1].write_text(json.dumps(cause.fixture_data()))
        self.put("stage3/modes.json", cause.selection())
        plan = cause.example.plan()
        for source, value, code, expected in (("sessions.device", "mobile", 0, "Checked sessions in input/sources/web.sqlite"),
                                              ("sessions.device", "absent", 0, "Predicted label absent: device absent"),
                                              ("sessions.browser", "mobile", 2, "Unknown dimension source"),
                                              ("visits.device", "mobile", 2, "Unknown dimension source")):
            with self.subTest(source=source, value=value):
                plan["dimensions"][0]["source"] = source
                plan["explanations"][0]["predicts"][0]["value"] = value
                self.put("stage3/root_cause_plan.json", plan)
                output = self.cli("mode-check", code=code)
                self.assertIn(expected, output)
                self.assertEqual("label absent" in output, value == "absent")

    def test_model_split(self):
        create = "CREATE TABLE units(row_id TEXT, time_value TEXT, group_id TEXT, x1 REAL, y REAL, gain INT)"
        rows = [(*(row[k] for k in ("row_id", "time_value", "group_id", "x1", "y")), 1) for row in optional.training.make_rows()]
        # The primary has a table of the same name whose shares would fail. Lineage names the one in web.
        log = self.database("log", "CREATE TABLE log(id INTEGER)", "INSERT INTO log VALUES (1)", create, rows=rows[:1])
        web = self.database("web", create, rows=rows)
        d, fixtures, records = optional.model_design("A")
        subjects = self.begin(["--source", f"log={log}", "--source", f"web={web}"], ("web", "units", "x1"), optional.BRIEF,
                              "Mode win: expand\nMode loss: hold\nMode fallback: hold", optional.STATEMENT, records)
        subjects[1].write_text(json.dumps(fixtures))
        self.put("stage3/modes.json", d)
        self.assertIn("Checked units in input/sources/web.sqlite", self.cli("mode-check"))
        d["ml_design"]["split"]["train_end"] = "2024-01-05"
        self.put("stage3/modes.json", d)
        self.assertIn("Source split shares outside", self.cli("mode-check", code=2))


class SignoffBrief(Audited):
    def start(self):
        root = self.run_root(dict(flights={"t(id, x)": [(1, 1)]}, weather="id,x\n1,1\n"))
        for name in ("stage5", "logs/reviews"):
            (root / name).mkdir(parents=True)
        (root / "stage5/stage5_submission.json").write_text(json.dumps(dict(decision_action="WAIT")))
        return root

    def test_every_approved_source_is_hashed(self):
        self.assertIn("Input data SHA-256 verified unchanged in every approved source (flights, weather).",
                      executive_brief.format_analyst_signoff_brief(self.start()))
        for name in ("input/sources/flights.sqlite", "input/sources/weather.sqlite", "input/sources/weather.csv", "input/data.sqlite"):
            with self.subTest(name=name):
                root = self.start()
                path = root / name
                path.chmod(0o644)
                path.write_bytes(path.read_bytes() + b"\n")
                path.chmod(0o444)
                text = executive_brief.format_analyst_signoff_brief(root)
                self.assertIn("WARNING: input SHA-256 mismatch", text)
                self.assertNotIn("verified unchanged", text)
                self.assertEqual(f"changed snapshot: {name}" in text, name != "input/data.sqlite")

    def test_a_single_database_reads_as_before(self):
        root = self.start()
        start = json.loads((root / "run_start.json").read_text())
        del start["snapshots"]
        (root / "run_start.json").write_text(json.dumps(start))
        self.assertIn("Input data SHA-256 verified unchanged.\n", executive_brief.format_analyst_signoff_brief(root))

    def test_a_reviewer_who_opened_a_source_is_flagged(self):
        root = self.start()
        (root / "logs/reviews/stage5_claude.json").write_text(json.dumps(dict(tool="claude")))
        for name, result, flagged in (("input/data.sqlite", "3", True), ("input/sources/weather.sqlite", "3", True),
                                      ("input/sources/weather.csv", "3", True), ("input/sources/weather.sqlite", "-1 ENOENT", False),
                                      ("stage5/stage5_conclusion.md", "3", False)):
            with self.subTest(name=name, result=result):
                (root / "logs/reviews/stage5_claude.strace").write_text(f'openat(AT_FDCWD, "{root}/{name}", O_RDONLY) = {result}\n')
                self.assertEqual("stage5_claude strace inspect possible cross-access" in
                                 executive_brief.format_analyst_signoff_brief(root), flagged)


if __name__ == "__main__":
    unittest.main()
