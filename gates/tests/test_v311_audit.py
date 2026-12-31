"""False failures on good data found by the v3.1.1 audit. Each case also plants the real defect beside it."""
import json
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from gates import feasibility, holds, lineage
from gates.common import sha256_file
from gates.harness import catalog
from gates.tests.test_hardened_harness import SyntheticRun

MAJORITY = "field_majority_missing"
FRESHNESS, EXPIRED = "LINEAGE_FRESHNESS", "LINEAGE_EXPIRED_MAPPING"
UNIT = "LINEAGE_UNIT_MISMATCH"


def days(month, first, last, year=2026):
    return [f"{year}-{month:02}-{day:02}" for day in range(first, last + 1)]


class Audited(unittest.TestCase):
    """Validate the declarations as Gate 2 does, then run both post-lock checks on synthetic rows."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.count = 0

    def run_root(self, sources, graph=None, question="Check `x`", decision="Consider waiting.", brief="Consider waiting."):
        """Sources map an ID to CSV text or to {"table(columns)": rows}. A key that starts with VIEW is a statement."""
        self.count += 1
        root = self.home / f"run{self.count}"
        for name in ("input", "stage1", "stage2"):
            (root / name).mkdir(parents=True)
        specs = []
        for name, tables in sources.items():
            if isinstance(tables, str):
                path = self.home / f"{name}{self.count}.csv"
                path.write_bytes(tables.encode())
                specs.append(f"{name}={path}")
                continue
            path = self.home / f"{name}{self.count}.sqlite"
            with closing(sqlite3.connect(path)) as db, db:
                for table, rows in tables.items():
                    db.execute("CREATE " + (table if table.startswith("VIEW") else "TABLE " + table))
                    if rows:
                        db.executemany(f"INSERT INTO {table.split('(')[0]} VALUES ({','.join('?' * len(rows[0]))})", rows)
            specs.append(f"{name}={path}")
        snapshots = lineage.freeze_sources(root, specs)
        shutil.copyfile(root / f"input/sources/{next(iter(sources))}.sqlite", root / "input/data.sqlite")
        (root / "run_start.json").write_text(json.dumps(dict(
            workflow_version="v3.1.1", snapshots=snapshots, inputs={"data.sqlite": sha256_file(root / "input/data.sqlite")})))
        (root / "input/brief.md").write_text(brief)
        (root / "stage1/stage1_decision.md").write_text(decision)
        (root / "stage2/stage2_question.md").write_text(question)
        (root / "stage2/stage2_catalog.json").write_text(json.dumps(catalog.catalog(root)))
        if graph:
            (root / lineage.FAMILY).write_text(json.dumps(graph))
            lineage.validate_prelock(root)
        feasibility.check_populations(root)
        return root

    @staticmethod
    def graph(sources, nodes, *edges):
        """Sources map an ID to options. Nodes are (ID, source, table, field, unit, options), one term each."""
        return dict(
            sources=[dict(dict(source_id=name, schema_ref="stage2_catalog.json", dictionary_ref="dictionary",
                               declared_keys=[]), **options) for name, options in sources.items()],
            nodes=[dict(zip(("node_id", "source_id", "table", "field", "unit"), node), meaning="Documented field",
                        **(node[5] if len(node) > 5 else {})) for node in nodes],
            edges=[{"from": a, "to": b, "join_keys": keys, "cardinality": card, "effective_time": time,
                    "transformation": "Match stored keys", "documented_basis": "dictionary"} for a, b, keys, card, time in edges],
            terms=[dict(term_id=node[0], node_refs=[node[0]], proxy_status="direct") for node in nodes])

    def lineage(self, root):
        report = lineage.assess_frozen(root)
        return {row["term_id"]: row["defects"] for row in report["terms"]}

    def feasibility(self, root):
        return {row["term"]: row["failure_type"] for row in feasibility.assess_snapshot(root)[0]}

    def single(self, column, rows, **options):
        """Score x in t(id, <column>, x) with the column as time_basis. Return the two sets of codes."""
        graph = self.graph({"s": dict(declared_keys=["id"], time_basis=column)}, [("x", "s", "t", "x", "minutes")])
        root = self.run_root({"s": {f"t(id, {column}, x)": [(i, *row) for i, row in enumerate(rows)]}}, graph, **options)
        return self.lineage(root)["x"], self.feasibility(root)["x"]


class Clocks(Audited):
    def linked(self, left, right, time=(), card="n:1", clock="at"):
        """Join trips(id, <clock>, day, x) to weather(at, day, x) on day. Return the defects on that edge."""
        graph = self.graph({"f": dict(declared_keys=["id"], time_basis=clock), "w": dict(time_basis="at")},
                           [("trip", "f", "trips", "x", "minutes"), ("wind", "w", "weather", "x", "minutes")],
                           ("trip", "wind", ["day"], card, dict(time)))
        root = self.run_root({"f": {f"trips(id, {clock}, day, x)": [(i, at, day, 5) for i, (at, day) in enumerate(left)]},
                              "w": {"weather(at, day, x)": [(at, day, 9) for at, day in right]}}, graph)
        edge, = lineage.assess_frozen(root)["edges"]
        return edge["defects"]

    def test_a_declared_period_is_not_a_date(self):
        for column, labels in (("season", ("summer a", "summer b")), ("year_month", ("2026-06", "2026-07")),
                               ("year_month", (202606, 202607)), ("quarter", ("Q1", "Q2")), ("bucket", ("early", "late")),
                               ("month", (6, 7)), ("fiscal_quarter", ("Q1", "Q2")), ("day_count", (900, 1700)), ("day_of_year", (2026152, 2026153))):
            with self.subTest(column=column, labels=labels):
                self.assertEqual(self.single(column, [(label, 5) for label in labels for _ in range(5)]), ([], None))
        # A clock without a usable value is still flagged, even one named for a period.
        for column, value in (("season", " "), ("month", None), ("observed_at", "unknown"), ("observed_at", 1782000000)):
            with self.subTest(column=column, value=value):
                self.assertIn(FRESHNESS, self.single(column, [(value, 5)] * 4)[0])

    def test_a_year_covers_its_whole_span(self):
        trips = [(year, day) for year in (2025, 2026) for day in days(6, 1, 10, year)]
        weather = [(day, day) for _, day in trips]
        valid = dict(valid_from="2025-01-01", valid_to="2026-12-31")
        for cast in (int, str, float):
            left = [(cast(year), day) for year, day in trips]
            for time in ({}, valid):
                with self.subTest(cast=cast, time=time):
                    self.assertEqual(self.linked(left, weather, time), [])
        self.assertEqual(self.linked([(day[:7], day) for _, day in trips], weather, valid), [])
        # A year that has ended is stale, and a year outside the mapping has no valid one.
        ended = [(2025, day) for _, day in trips]
        self.assertEqual(self.linked(ended, weather), [FRESHNESS])
        self.assertEqual(self.linked(trips, weather, dict(valid_from="2026-01-01")), [EXPIRED])
        self.assertEqual(self.linked(trips, weather, dict(valid_to="2025-12-31")), [EXPIRED])
        self.assertEqual(self.linked([("2026-04", day) for _, day in trips], weather), [FRESHNESS])

    def test_a_stray_number_leaves_the_years_readable(self):
        weather = [(day, day) for day in days(6, 1, 10)]
        for clock, value in (("year", 2023), ("fiscal_year", "2023"), ("year_month", 202306), ("analysis_period", 2023)):
            for stray in (0, "0", 9999, -1):
                with self.subTest(clock=clock, stray=stray):
                    old = [(value, day) for _, day in weather]
                    self.assertEqual(self.linked([*old, (stray, "2026-06-01")], weather, clock=clock), [FRESHNESS])
                    current = [(type(value)(str(value).replace("2023", "2026")), day) for _, day in weather]
                    self.assertEqual(self.linked([*current, (stray, "2026-06-01")], weather, clock=clock), [])
        # Times of day and day counts only look like years, whatever their column is called.
        for clock in ("at", "day_count", "day_of_year", "minutes_since_new_year"):
            with self.subTest(clock=clock):
                self.assertEqual(self.linked([(1630 + 100 * i % 700, day) for i, (_, day) in enumerate([*weather, *weather])]
                                             + [(45, "2026-06-01")], weather, clock=clock), [])

    def test_an_offset_keeps_the_written_date(self):
        def evening(last):
            return [(f"{day}T{hour}:30:00-05:00", day) for day in days(8, 20, last) for hour in (20, 22)]
        weather = [(day, day) for day in days(8, 20, 31)]
        # The window end is one day before the date that UTC would give the last evening.
        self.assertEqual(self.linked(evening(31), weather, dict(valid_to="2026-08-31")), [])
        self.assertEqual(self.linked(evening(28), weather), [FRESHNESS])

    def test_one_day_of_overnight_overlap(self):
        for left, right, found in ((31, 30, []), (30, 31, []), (31, 29, [FRESHNESS]), (29, 31, [FRESHNESS])):
            with self.subTest(left=left, right=right):
                trips, weather = ([(day, day) for day in days(8, 1, last)] for last in (left, right))
                self.assertEqual(self.linked(trips, weather), found)

    def test_unused_history_does_not_expire_a_mapping(self):
        trips = [(day, day) for year in (2025, 2026) for day in days(6, 1, 10, year)]
        history = [(day, day) for day in days(6, 1, 10, 2019)]
        time = dict(valid_from="2025-01-01")
        self.assertEqual(self.linked(trips, trips + history, time), [])
        # A trip before the mapping, and an old row that a trip uses, are both outside it.
        self.assertEqual(self.linked(trips + history[:1], trips, time), [EXPIRED])
        used = [("2019-06-01", trips[0][1]), *trips[1:]]
        self.assertEqual(self.linked(trips, used, time), [EXPIRED])


class Periods(Audited):
    def test_months_run_on_across_a_year_end(self):
        """The calendar halves are December with January, and February with March."""
        numbers = (202612, 202701, 202702, 202703)
        for months in (numbers, tuple(map(str, numbers)), tuple(map(float, numbers)), ("2026-12", "2027-01", "2027-02", "2027-03"),
                       (202601, 202602, 202603, 202604), (2023, 2024, 2025, 2026), (1, 2, 3, 4)):
            for strays in ((), (0,)) if months == numbers else ((),):
                # A gap in the second month alone moves one half by 20 points. The same gap in the third evens the halves out.
                for lost, drift in ((months[1:2], True), (months[1:3], False)):
                    with self.subTest(months=months, strays=strays, lost=lost):
                        rows = [(m, None if m in lost and i < 4 else 5) for m in (*strays, *months) for i in range(10)]
                        self.assertEqual("LINEAGE_DRIFT" in self.single("year_month", rows)[0], drift)

    def test_an_edge_date_is_not_the_period(self):
        """Six blanks on one of thirty days are no majority of the declared year."""
        def assess(blank):
            rows = [(f"{day}-{i}", year, day, None if blank(day, i) else 5)
                    for year in (2025, 2026) for day in days(6, 1, 30, year) for i in range(10)]
            graph = self.graph({"f": dict(declared_keys=["id"], time_basis="year"), "w": dict(time_basis="day")},
                               [("x", "f", "t", "x", "minutes"), ("wind", "w", "h", "wind", "minutes")],
                               ("x", "wind", ["day"], "n:1", dict(from_field="day", to_field="day")))
            root = self.run_root({"f": {"t(id, year, day, x)": rows}, "w": {"h(day, wind)": [
                (day, 9) for year in (2025, 2026) for day in days(6, 1, 30, year)]}}, graph)
            return self.lineage(root)["x"], self.feasibility(root)["x"]
        self.assertEqual(assess(lambda day, i: day == "2026-06-09" and i < 6), ([], None))
        lost = assess(lambda day, i: day.startswith("2026") and i < 6)
        self.assertIn(MAJORITY, lost[0])
        self.assertEqual(lost[1], MAJORITY)

    def test_spillover_is_not_a_period(self):
        season = [(month, 5) for month in (6, 7, 8) for _ in range(100)]
        for stray in ([(9, None)], [(9, None)] * 3, [(5, None), (9, None)]):
            with self.subTest(stray=len(stray)):
                self.assertEqual(self.single("month", season + stray), ([], None))
        # A short month is still a period, and strays still count over all rows.
        found = self.single("month", season + [(9, None)] * 10)
        self.assertEqual((MAJORITY in found[0], found[1]), (True, MAJORITY))
        found = self.single("month", [(6, 5)] * 4 + [(month, None) for month in (7, 8, 9, 10, 11)])
        self.assertEqual((MAJORITY in found[0], found[1]), (True, MAJORITY))

    def test_spillover_inside_a_population(self):
        def assess(last):
            rows = [(i, month, int(i % 4 == 0), "A" if i % 4 == 0 else None) for i in range(240) for month in (6 + i % 3,)]
            rows += [(1000 + i, 9, 1, None) for i in range(last)] + [(2000, 9, 0, None)]
            graph = self.graph({"s": dict(declared_keys=["id"], time_basis="month")}, [("code", "s", "t", "code", "code")])
            root = self.run_root({"s": {"t(id, month, cancelled, code)": rows}}, graph,
                                 "- Across all rows: `cancelled`\n- Across rows where `cancelled` = 1: `code`")
            return MAJORITY in self.lineage(root)["code"], self.feasibility(root)["code"]
        self.assertEqual(assess(1), (False, None))
        self.assertEqual(assess(5), (True, MAJORITY))

    def test_both_checks_use_the_declared_period(self):
        def assess(blank):
            rows = [(f"{year}-{month}-{i}", year, month, None if blank(year, month) and i < 6 else 5)
                    for year in (2025, 2026) for month in (6, 7, 8) for i in range(10)]
            graph = self.graph({"s": dict(declared_keys=["id"], time_basis="year")}, [("x", "s", "t", "x", "minutes")])
            root = self.run_root({"s": {"t(id, year, month, x)": rows}}, graph)
            return MAJORITY in self.lineage(root)["x"], self.feasibility(root)["x"]
        self.assertEqual(assess(lambda year, month: month == 6), (False, "field_incomplete"))
        self.assertEqual(assess(lambda year, month: year == 2026), (True, MAJORITY))

    def test_the_declared_period_belongs_to_its_source(self):
        """Two sources share a table name. Each is tested on its own clock, and a unique clock falls back."""
        thin = [(i, year, month, None if month == 6 and i % 10 < 6 else 5)
                for i, (year, month) in enumerate((y, m) for y in (2025, 2026) for m in (6, 7, 8) for _ in range(10))]
        for clock, found in (("year", "field_incomplete"), ("month", MAJORITY), ("id", MAJORITY)):
            with self.subTest(clock=clock):
                graph = self.graph({"a": dict(time_basis="month"), "b": dict(time_basis=clock)},
                                   [("a", "a", "t", "y", "minutes"), ("b", "b", "t", "x", "minutes")])
                root = self.run_root({"a": {"t(id, year, month, y)": [(*row[:3], 1) for row in thin]},
                                      "b": {"t(id, year, month, x)": thin}}, graph, "Check `x` and `y`")
                self.assertEqual(self.feasibility(root), dict(x=found, y=None))


class FieldReferences(Audited):
    TRIPS = [(f"{day}-{i}", day, int(i < 3), "A" if i < 3 else None, None) for day in days(6, 1, 4) for i in range(10)]
    LINE = "- Across all rows: `trips.cancelled`{}\n- Across rows where `trips.cancelled` = 1: `trips.code`"

    def assess(self, question, extra=None, decision="Consider waiting.", trips=None):
        graph = self.graph({"s": dict(declared_keys=["id"], time_basis="day")}, [("code", "s", "trips", "code", "code")])
        root = self.run_root({"s": {"trips(id, day, cancelled, code, remarks)": trips or self.TRIPS, **(extra or {})}},
                             graph, question, decision)
        found = self.feasibility(root)
        return MAJORITY in self.lineage(root)["code"], {term: code for term, code in found.items() if code}

    def test_a_table_name_keeps_the_same_field_elsewhere_apart(self):
        legs = [(str(i), "2026-06-01", "Z") for i in range(10)]
        both = self.LINE.format(", `legs.code`")
        for decision in ("Consider waiting.", "Required fields: trips.code, legs.code"):
            with self.subTest(decision=decision):
                self.assertEqual(self.assess(both, {"legs(id, day, code)": legs}, decision), (False, {}))
        lost, found = self.assess(both, {"legs(id, day, code)": [(*row[:2], None) for row in legs]})
        self.assertEqual((lost, found), (False, {"code": MAJORITY}))
        # The same field named for all rows of its own table keeps that check.
        for name in ("trips.code", "code"):
            self.assertEqual(self.assess(self.LINE.format(f", `{name}`")), (True, {"code": MAJORITY}))

    def test_unrelated_tables_and_views_are_not_scored(self):
        blank = [(str(i), None) for i in range(5)]
        for extra in ({"archive(id, code)": blank}, {"spare(id, code)": []}, {"VIEW labels AS SELECT id, code FROM trips": []}):
            for question in (self.LINE.format(""), self.LINE.format("").replace("trips.", "")):
                with self.subTest(extra=list(extra), question=question):
                    self.assertEqual(self.assess(question, extra), (False, {}))
        self.assertEqual(self.assess(self.LINE.format("") + "\nCheck `trips.id`.", {"archive(id, note)": [(None, "a")]}), (False, {}))
        # A bare name means every table that has it, and a Stage 1 field is checked wherever the question leaves it open.
        archive = {"archive(id, code, day)": [(str(i), None, None) for i in range(5)]}
        self.assertEqual(self.assess(self.LINE.format(", `day`"), archive)[1], {"day": MAJORITY})
        self.assertEqual(self.assess(self.LINE.format("").replace("trips.", ""), archive, "Required fields: code")[1],
                         {"code": MAJORITY})
        # The gap inside the named rows is still found.
        gone = [(*row[:3], None, None) for row in self.TRIPS]
        self.assertEqual(self.assess(self.LINE.format(""), {"archive(id, code)": blank}, trips=gone), (True, {"code": MAJORITY}))

    def test_a_condition_belongs_to_the_tables_of_its_line(self):
        blank = {"archive(id, cancelled)": [(str(i), None) for i in range(5)]}
        for line in ("- Across rows where `cancelled` = 1: `trips.code`", "Across rows where cancelled = 1: trips.code",
                     "**Across rows where cancelled = 1:** trips.code", "- Across rows where cancelled = 1:\n  - trips.code",
                     "Code missingness rates (denominator: rows where cancelled = 1): trips.code"):
            with self.subTest(line=line):
                self.assertEqual(self.assess(line, blank), (False, {}))
                # Without another request, the condition field is still checked in its own table.
                lost = [(*row[:2], None if i % 10 > 2 else 1, *row[3:]) for i, row in enumerate(self.TRIPS)]
                self.assertEqual(self.assess(line, blank, trips=lost)[1], {"cancelled": MAJORITY})
                # A bare name outside the condition still means every table that has it.
                for question, decision in (("Check `cancelled`.\n" + line, "Consider waiting."),
                                           ("- Across all rows: `cancelled`\n" + line, "Consider waiting."),
                                           (line, "Required field: cancelled")):
                    self.assertEqual(self.assess(question, blank, decision)[1], {"cancelled": MAJORITY})
        # A condition that opens no declared line binds nothing.
        self.assertEqual(self.assess("We read rows where `cancelled` = 1: `trips.code`", blank)[1]["cancelled"], MAJORITY)
        # Backticks in a condition still mark the fields of the question.
        self.assertEqual(self.assess("Were there remarks?\n- Across rows where `cancelled` = 1: trips.code", blank), (False, {}))

    def test_an_ordinary_word_is_not_a_field(self):
        plain = "The owner had no remarks.\n" + self.LINE.format("")
        self.assertEqual(self.assess(plain), (False, {}))
        self.assertEqual(self.assess(self.LINE.format(" with no remarks on them")), (False, {}))
        for question, decision in ((plain.replace("remarks", "`remarks`"), "Consider waiting."),
                                   (plain.replace("remarks", "trips.remarks"), "Consider waiting."),
                                   (self.LINE.format(", remarks"), "Consider waiting."),
                                   (plain, "Required field: remarks"),
                                   (plain, "Required fields: `trips.id`, `remarks` (free text)")):  # A note beside the name.
            with self.subTest(question=question, decision=decision):
                lost, found = self.assess(question, decision=decision)
                self.assertEqual((lost, found["remarks"]), (False, MAJORITY))
        # A question that marks no field may still name one in plain words, and a name with an underscore is no prose.
        rows = [(1, None, None)]
        for question in ("Check remarks", "Check `id` and wait_min"):
            found = self.feasibility(self.run_root({"s": {"t(id, remarks, wait_min)": rows}}, question=question))
            self.assertIn(MAJORITY, found.values(), question)


class Decimals(Audited):
    def test_decimals_match_real_columns(self):
        for op, literal, rate in (("=", "0.1", .1), ("<=", "0.1", .1), (">=", "0.7", .7), ("=", "0.10", .1)):
            for kind in ("REAL", "TEXT"):
                with self.subTest(op=op, literal=literal, kind=kind):
                    rows = [(i, day, rate, "A") for i, day in enumerate(days(6, 1, 4) * 5)]
                    graph = self.graph({"s": dict(declared_keys=["id"], time_basis="day")}, [("tag", "s", "t", "tag", "code")])
                    root = self.run_root({"s": {f"t(id, day, rate {kind}, tag)": rows}}, graph,
                                         f"- Across all rows: `rate`\n- Across rows where `rate` {op} {literal}: `tag`",
                                         brief=f"The cutoff is {literal}")
                    self.assertEqual((self.lineage(root)["tag"], self.feasibility(root)["tag"]), ([], None))
        for value, op, literal, expected in ((.1, "<", "0.1", False), (.1, "!=", "0.1", False), (.11, "==", "0.1", False),
                                             (.7, ">", "0.7", False), (2**53 + 1, "==", str(2**53), False)):
            self.assertIs(feasibility.selects(value, op, Decimal(literal)), expected, (value, op, literal))


class BlankMeansAbsent(Audited):
    RULE = dict(blank_means="No weather to report", reported_with="visibility")

    def hours(self, **changes):
        """Two summers of hourly reports. A code is given in two hours a day and visibility in every hour."""
        rows = []
        for year in (2025, 2026):
            for day in days(6, 1, 10, year):
                for hour in range(24):
                    row = dict(id=f"{day}-{hour}", day=day, hour=hour, weather="RA" if hour < 2 else None, visibility=9)
                    rows.append(tuple({k: changes[k](day, hour, v) if k in changes else v for k, v in row.items()}.values()))
        return rows

    def declare(self, rule=None, clock="day", field="weather", *more, edges=()):
        return self.graph({"s": dict(declared_keys=["id"], time_basis=clock)},
                          [("w", "s", "h", field, "code", self.RULE if rule is None else rule), *more], *edges)

    def assess(self, rows, rule=None, clock="day", question="Check `weather`"):
        root = self.run_root({"s": {"h(id, day, hour, weather, visibility)": rows}}, self.declare(rule, clock), question)
        row, = (r for r in feasibility.assess_snapshot(root)[0] if r["term"] == "weather")
        return self.lineage(root)["w"], row

    def test_a_declared_blank_is_not_missing(self):
        found, row = self.assess(self.hours())
        self.assertEqual((found, row["failure_type"], row["blanks_reported_with"]), ([], None, ["visibility"]))
        found, row = self.assess(self.hours(), {})  # Without the declaration nothing changes.
        self.assertIn(MAJORITY, found)
        self.assertEqual(row, dict(term="weather", feasible="no", failure_type=MAJORITY))

    def test_lost_readings_are_still_missing(self):
        # Without the companion reading, nothing shows that the record arrived.
        def lost(day, hour, value):
            return None if day == "2026-06-09" else value
        found, row = self.assess(self.hours(weather=lost, visibility=lost))
        self.assertIn(MAJORITY, found)
        self.assertEqual(row["failure_type"], MAJORITY)
        found, row = self.assess(self.hours(visibility=lambda day, hour, value: None if hour > 20 else value))
        self.assertEqual((found, row["failure_type"]), (["LINEAGE_MISSINGNESS"], "field_incomplete"))
        # A code that is never given shows nothing, although every report arrived.
        found, row = self.assess(self.hours(weather=lambda *_: None))
        self.assertEqual((found, row["failure_type"]), (["LINEAGE_UNPOPULATED"], "field_unpopulated"))

    def test_a_feed_that_stops_is_reported(self):
        """The code is rare, so its loss moves the blank share by less than the ordinary drift limit."""
        def stops(day, hour, value):
            return None if day > "2026" else value
        self.assertEqual(self.assess(self.hours(weather=stops))[0], ["LINEAGE_DRIFT"])
        seasons = self.hours(weather=stops, day=lambda day, hour, value: "summer a" if day < "2026" else "summer b")
        graph = self.declare(clock="season")
        root = self.run_root({"s": {"h(id, season, hour, weather, visibility)": seasons}}, graph, "Check `weather`")
        self.assertEqual(self.lineage(root)["w"], ["LINEAGE_DRIFT"])

    def test_a_single_flat_database(self):
        """Several source IDs can name one database. A table is judged by the sources whose nodes use it."""
        node = dict(node_id="w", source_id="a", table="H", field="Weather")
        graph = dict(sources=[dict(source_id="a", time_basis="Year"), dict(source_id="b", time_basis="month")], nodes=[node])
        rows = [(2025 + i % 2, 6 + i % 3, "RA" if i % 12 == 0 else None, 9) for i in range(120)]

        def score(rows, graph, field="weather"):
            with closing(sqlite3.connect(":memory:")) as db:
                db.execute("CREATE TABLE h(year, month, weather, visibility)")
                db.executemany("INSERT INTO h VALUES (?, ?, ?, ?)", rows)
                found, = feasibility.assess(db, dict(tables=dict(h=["year", "month", "weather", "visibility"])), "",
                                            f"Check `{field}`", majority=True, graph=graph)
                return found["failure_type"]
        declared = dict(graph, nodes=[dict(node, blank_means="No weather to report", reported_with="Visibility")])
        self.assertEqual([score(rows, g) for g in (None, graph, declared)], [MAJORITY, MAJORITY, None])
        self.assertEqual(score([(*row[:2], None, None) if row[0] == 2026 else row for row in rows], declared), MAJORITY)
        # June is thin in both years, so only the undeclared month column would condemn it.
        thin = [(year, month, None, None if month == 6 and i < 6 else 9)
                for year in (2025, 2026) for month in (6, 7, 8) for i in range(10)]
        self.assertEqual([score(thin, g, "visibility") for g in (None, graph)], [MAJORITY, "field_incomplete"])

    def test_other_fields_and_populations_are_unaffected(self):
        rows = self.hours(visibility=lambda day, hour, value: None if hour < 13 else value)
        found = self.assess(rows, question="Check `weather` and `visibility`")[1]
        self.assertEqual(found["failure_type"], "field_incomplete")  # Eleven hours have neither.
        root = self.run_root({"s": {"h(id, day, hour, weather, visibility)": rows}}, self.declare(), "Check `visibility`")
        self.assertEqual(self.feasibility(root)["visibility"], MAJORITY)
        night = "- Across all rows: `hour`\n- Across rows where `hour` >= 13: `weather`"
        root = self.run_root({"s": {"h(id, day, hour, weather, visibility)": self.hours(
            weather=lambda day, hour, value: "RA" if hour == 14 else None)}}, self.declare(), night, brief="From 13 hours")
        self.assertEqual((self.lineage(root)["w"], self.feasibility(root)["weather"]), ([], None))

    def test_the_declaration_is_checked_before_the_lock(self):
        def refused(reason, graph, question="Check `weather`"):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.run_root({"s": {"h(id, day, hour, weather, visibility)": self.hours()}}, graph, question)
        refused("together", self.declare(dict(blank_means="No weather to report")))
        refused("together", self.declare(dict(reported_with="visibility")))
        refused("live statistic", self.declare(dict(self.RULE, blank_means="Blank in 92% of hours")))
        refused("live statistic", self.declare(dict(self.RULE, blank_means="42 rows")))
        refused("unknown reported_with", self.declare(dict(self.RULE, reported_with="absent")))
        refused("unknown reported_with", self.declare(dict(self.RULE, reported_with="weather")))
        refused("invalid structural", self.declare(dict(self.RULE, blank_share="most")))
        # Columns that find or date a row are filled even when its readings are lost.
        for key in ("id", "day"):
            refused("not a key or time field", self.declare(dict(self.RULE, reported_with=key)))
        other = ("v", "s", "h", "visibility", "miles")
        hour = dict(self.RULE, reported_with="hour")
        refused("not a key or time field", self.declare(hour, "day", "weather", other, edges=[("w", "v", ["hour"], "n:n", {})]))
        refused("not a key or time field", self.declare(hour, "day", "weather", other,
                                                        edges=[("w", "v", ["id"], "1:1", dict(field="hour"))]))
        refused("not a condition field", self.declare(hour), "- Across all rows: `hour`\n- Across rows where `hour` = 1: `weather`")
        # Two fields cannot vouch for each other, and one field cannot have two rules.
        refused("cannot vouch", self.declare(None, "day", "weather", (*other, dict(self.RULE, reported_with="weather"))))
        refused("same field", self.declare(None, "day", "weather", ("again", "s", "h", "weather", "code")))

    def test_changing_the_declaration_changes_the_meaning(self):
        before, after = self.declare({}), self.declare()
        self.assertEqual(lineage.detect_meaning_change(before, after), "LINEAGE_MEANING_CHANGED")


class Units(Audited):
    RAIN, WIND = "`metric` = 'rain'", "`metric` = 'wind'"
    LINE = "- Across all rows: `metric`\n- Across rows where `metric` = 'rain': `reading`"
    BOTH = LINE + "\n- Across rows where `metric` = 'wind': `reading`"

    def long(self, question, *nodes, rain="mm", wind="knots"):
        """Rain and wind share one reading column. Nodes are (ID, unit, filter). Return the defects of each node."""
        rows = [(f"{day}-{metric}", day, metric, 5, unit) for day in days(6, 1, 4) for metric, unit in (("rain", rain), ("wind", wind))]
        graph = self.graph({"s": dict(declared_keys=["id"], time_basis="day")},
                           [(name, "s", "t", "reading", unit, dict(filter=rule) if rule else {}) for name, unit, rule in nodes])
        return self.lineage(self.run_root({"s": {"t(id, day, metric, reading, unit)": rows}}, graph, question))

    def test_a_population_has_its_own_unit(self):
        self.assertEqual(self.long(self.LINE, ("rain", "mm", None)), dict(rain=[]))
        # A wrong unit inside the population, and mixed units over all rows, are still mismatches.
        self.assertEqual(self.long(self.LINE, ("rain", "mm", None), rain="inches"), dict(rain=[UNIT]))
        for question in ("Check `reading`", self.LINE + "\n- Across all rows: `reading`"):
            self.assertEqual(self.long(question, ("rain", "mm", None)), dict(rain=[UNIT]))

    def test_a_filter_ties_a_node_to_one_population(self):
        self.assertEqual(self.long(self.BOTH, ("rain", "mm", None), ("wind", "knots", None)), dict(rain=[UNIT], wind=[UNIT]))
        self.assertEqual(self.long(self.BOTH, ("rain", "mm", self.RAIN), ("wind", "knots", "Rows where metric  = 'wind'")),
                         dict(rain=[], wind=[]))
        self.assertEqual(self.long(self.BOTH, ("rain", "knots", self.RAIN), ("wind", "knots", self.WIND)), dict(rain=[UNIT], wind=[]))
        # Free text, or a condition that no line of the question states, narrows nothing.
        for text in ("Eligible readings", "`metric` = 'snow'"):
            self.assertEqual(self.long(self.BOTH, ("rain", "mm", text)), dict(rain=[UNIT]))

    def trips(self, *extra):
        """A CSV of trips. One in five is cancelled and has neither a delay nor a unit."""
        lines = [f"{day}-{i},{day},{int(i == 0)}," + ("," if i == 0 else "7,minutes") for day in days(6, 1, 4) for i in range(5)]
        lines += [f"extra-{i},2026-06-04,{row}" for i, row in enumerate(extra)]
        graph = self.graph({"base": {}, "trips": dict(declared_keys=["id"], time_basis="day")}, [("delay", "trips", "trips", "delay", "minutes")])
        root = self.run_root({"base": {"z(k)": [(1,)]}, "trips": "id,day,cancelled,delay,delay_unit\n" + "\n".join(lines) + "\n"},
                             graph, "- Across all rows: `cancelled`\n- Across rows where `cancelled` = 0: `delay`")
        found = self.lineage(root)["delay"]
        (root / "stage2/stage2_question.md").write_text("Check `delay`")  # Now every trip counts.
        return UNIT in found, UNIT in self.lineage(root)["delay"]

    def test_a_blank_unit_needs_a_blank_reading(self):
        self.assertEqual(self.trips(), (False, False))
        self.assertEqual(self.trips("1,,NA", "1,NA, "), (False, False))
        # A reading without its unit, and one stray unit, could hide another scale.
        for row in ("0,7,", "0,7, ", "0,7,NA", "0,7,hours", "0,,hours"):
            with self.subTest(row=row):
                self.assertEqual(self.trips(row), (True, True))
        # SQL NULL states nothing, so only the units that are given count.
        graph = self.graph({"s": dict(declared_keys=["id"])}, [("x", "s", "t", "x", "minutes")])
        for unit, found in ((None, []), ("hours", [UNIT])):
            rows = [(i, 5, unit if i == 3 else "minutes") for i in range(4)]
            self.assertEqual(self.lineage(self.run_root({"s": {"t(id, x, x_unit)": rows}}, graph))["x"], found)

    def test_letter_case_is_spelling_only_in_words(self):
        def flagged(stated, declared):
            graph = self.graph({"s": dict(declared_keys=["id"])}, [("x", "s", "t", "x", declared)])
            column = self.run_root({"s": {"t(id, x, x_unit)": [(i, 5, stated) for i in range(4)]}}, graph)
            graph["sources"][0]["units"] = dict(x=stated)
            source = self.run_root({"s": {"t(id, x)": [(i, 5) for i in range(4)]}}, graph)
            return [UNIT in self.lineage(root)["x"] for root in (column, source)]
        for stated, declared in (("Minutes", "minutes"), ("MINUTES", "minutes"), (" minutes ", "minutes"), ("usd", "USD"),
                                 ("MPH", "mph"), ("KM", "km"), ("mg/L", "mg/l"), ("Degrees  C", "degrees C")):
            with self.subTest(stated=stated, declared=declared):
                self.assertEqual(flagged(stated, declared), [False, False])
        for stated, declared in (("hours", "minutes"), ("MW", "mW"), ("MM", "mm"), ("Mb", "MB"), ("Mg/l", "mg/l"), ("K", "k"), ("MPa", "mPa")):
            with self.subTest(stated=stated, declared=declared):
                self.assertEqual(flagged(stated, declared), [True, True])

    def test_letter_case_between_nodes_and_terms(self):
        def edge(left, right, term):
            graph = self.graph({"a": {}, "b": {}}, [("x", "a", "t", "x", left), ("y", "b", "u", "y", right)], ("x", "y", ["id"], "1:1", {}))
            graph["terms"][0]["unit"] = term
            rows = [(i, 5) for i in range(4)]
            report = lineage.assess_frozen(self.run_root({"a": {"t(id, x)": rows}, "b": {"u(id, y)": rows}}, graph))
            return UNIT in report["edges"][0]["defects"], UNIT in report["terms"][0]["defects"]
        self.assertEqual(edge("Knots", "knots", "KNOTS"), (False, False))
        self.assertEqual(edge("knots", "mph", "knots"), (True, True))
        self.assertEqual(edge("knots", "knots", "mph"), (False, True))


class UnitText(Audited):
    UNITS = ("m3", "ug/m3", "\u00b5g/m\u00b3", "m/s2", "W m-2", "ft^3", "quarter", "USD per quarter", "tenths of millimeters",
             "tenths of a degree C", "hundredths of inches", "degrees C in tenths", "mm (tenths)", "thousands of USD", "million USD per quarter",
             "USD (millions)", "thousands", "half-hours", "fiscal quarter", "count", "deaths per 100,000", "cases per million")
    LEAKS = ("42 rows", "m3 17.5", "m3/42", "12m3", "m3, mean 9.75", "17 per 1,000", "a quarter", "quarter of flights", "three quarters",
             "quarter late", "about quarter missing", "last quarter", "nine tenths of a mile", "92%", "thousands of flights",
             "a million dollars", "millions of dollars lost", "hundreds of hours lost", "mm 0.61", "USD 57 million", "per 1,234",
             # The schema itself holds small numbers such as column positions, so only the rate shows the reading.
             "late 1 per 100", "2/100", "2 of 1,000", "m3 2")

    def draft(self, unit="minutes", **changes):
        graph = self.graph({"s": dict(declared_keys=["id"])}, [("x", "s", "t", "x", unit), ("y", "s", "t", "y", "minutes")],
                           ("x", "y", ["id"], "1:1", {}))
        for path, value in changes.items():
            kind, key = path.split("__")
            graph[kind][0][key] = value
        return graph

    def start(self, graph):
        return self.run_root({"s": {"t(id, x, y)": [(1, 5, 5)]}}, graph)

    def test_a_dictionary_unit_is_no_statistic(self):
        for unit in self.UNITS:
            with self.subTest(unit=unit):
                self.start(self.draft(unit, terms__unit=unit, sources__units=dict(x=unit), edges__transformation=f"Convert {unit} to minutes"))
        self.start(self.draft("m3", nodes__meaning="Daily flow in m3"))

    def test_a_reading_beside_a_unit_is_refused(self):
        for text in self.LEAKS:
            for changes in (dict(nodes__unit=text), dict(terms__unit=text), dict(sources__units=dict(x=text)),
                            dict(nodes__unit="m3", edges__transformation=f"Convert m3 to minutes, {text}")):
                with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "live statistic"):
                    self.start(self.draft(**changes))
        # Other text may name only a unit that the draft declares, and never as a share.
        for unit, text in (("minutes", "Convert m3 to minutes"), ("quarter", "Drop a quarter of the rows"), ("quarter", "Loses quarter of rows"),
                           ("quarter", "Convert quarter to minutes, about quarter missing"), ("quarter", "Match by quarter late"),
                           ("tenths of a mile", "Loses tenths of flights"), ("thousands", "Convert thousands to minutes, thousands lost"),
                           ("m3", "Convert m3 to minutes, m3 17.5"),
                           ("late per 100", "Convert late per 100 to minutes, 1 late per 100")):
            for key in ("edges__transformation", "nodes__meaning"):
                with self.subTest(text=text, key=key), self.assertRaisesRegex(ValueError, "live statistic"):
                    self.start(self.draft(unit, **{key: text}))
        with self.assertRaisesRegex(ValueError, "live statistic"):
            self.start(self.draft("m3", terms__proxy_status="About m3"))

    def test_retired_drafts_follow_the_same_rule(self):
        def retire(body):
            root = self.start(self.draft())
            (root / "stage2/lineage_v2.json").write_text((root / lineage.FAMILY).read_text())
            (root / lineage.FAMILY).write_text(body)
            lineage.supersede(root, "lineage.json", "Missing terms")
            lineage.validate_prelock(root)
        good, bad = (json.dumps(self.draft(unit, sources__units=dict(x=unit), edges__transformation=f"Convert {unit} to minutes"))
                     for unit in ("ug/m3", "ug/m3 17.5"))
        retire(good)
        retire(json.dumps(self.draft("ug/m3", edges__transformation="Convert ug/m3 to minutes"))[:-3])  # A truncated draft.
        for body in (bad, bad[:-3]):
            with self.assertRaisesRegex(ValueError, "live statistic"):
                retire(body)


class BrokenViews(Audited):
    TABLES = {"trips(id, code)": [(i, "A") for i in range(4)], "VIEW codes AS SELECT code FROM trips": [],
              "VIEW old AS SELECT code FROM dropped": [], "VIEW older AS SELECT code FROM old": [], "VIEW renamed AS SELECT label FROM trips": []}

    def start(self, table="trips", **options):
        graph = self.graph({"s": {}}, [("code", "s", table, "code", "code")])
        return self.run_root({"s": self.TABLES}, graph, **dict(dict(question="Check `trips.code`"), **options))

    def test_an_unused_broken_view_is_listed(self):
        root = self.start()
        self.assertEqual((self.lineage(root), self.feasibility(root)), (dict(code=[]), dict(code=None)))
        for schema in (catalog.catalog(root), catalog.catalog(root)["sources"]["s"]):
            found = {obj["name"]: (len(obj["columns"]), obj.get("unreadable")) for obj in schema["objects"]}
            self.assertEqual(found, dict(trips=(2, None), codes=(1, None), old=(0, True), older=(0, True), renamed=(0, True)))
        self.assertEqual(self.lineage(self.start("codes")), dict(code=[]))

    def test_a_used_broken_view_is_refused(self):
        with self.assertRaisesRegex(ValueError, "unknown lineage source, table or field"):
            self.start("old")
        for options in (dict(question="Check `trips.code` and `old.code`"), dict(question="Check trips.code and Old.code"),
                        dict(decision="Read `renamed` first."), dict(question="- Across rows where `trips.code` = 'A': `old.code`")):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "FEASIBILITY_VIEW_UNREADABLE (old|renamed)$"):
                self.start(**options)
        root = self.start(decision="Required tables: old, codes")
        self.assertEqual(self.feasibility(root), dict(code=None, codes=None, old="table_absent"))

    def test_other_errors_still_stop_the_catalog(self):
        path = self.home / "damaged.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE t(id)")
        path.write_bytes(path.read_bytes()[:100])
        with self.assertRaises(sqlite3.Error):
            catalog._schema(path)


class CsvImport(Audited):
    def rows(self, text):
        root = self.run_root({"base": {"z(k)": [(1,)]}, "c": text})
        with closing(sqlite3.connect(root / "input/sources/c.sqlite")) as db:
            return db.execute("SELECT * FROM c").fetchall()

    def test_blank_lines_may_end_a_file(self):
        for end in ("", "\n", "\n\n", "\r\n\r\n", "\n\n\n", "\n  \n", "\n\t\n\n"):
            with self.subTest(end=end):
                self.assertEqual(self.rows("id,x\na,1\nb,2" + end), [("a", "1"), ("b", "2")])
        self.assertEqual(self.rows("id\na\n\n"), [("a",)])
        # A record of empty values, or a blank value in a file of one column, is still a record.
        self.assertEqual(self.rows("id,x\na,1\n,\n"), [("a", "1"), ("", "")])
        self.assertEqual(self.rows('id\na\n""\n  \n'), [("a",), ("",), ("  ",)])

    def test_damaged_files_are_still_refused(self):
        for text, reason in (("id,x\na,1\n\nb,2\n", "blank line before its last record, at line 3"),
                             ("id\na\n\nb\n", "blank line"), ("id,x\na,1\nb\n", "line 3 does not have one value per header column"),
                             ("id,x\na,1,2\n", "line 2 does not"), ("\nid,x\na,1\n", "invalid CSV header")):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, reason):
                self.rows(text)


class UnitsThroughTheLock(SyntheticRun, unittest.TestCase):
    """One run with a long table, scaled units, a dropped table behind a view and a CSV that ends in a blank line."""
    fixture_version = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home, self.root = Path(tmp.name), Path(tmp.name) / "run"
        self.note = self.put(self.home / "brief", "Consider waiting.")

    def lock(self, snow="Tenths of Millimeters"):
        side = "\nSIDE_METRIC none"
        dates = days(6, 1, 6)
        with closing(sqlite3.connect(self.home / "rain.sqlite")) as db, db:
            db.executescript("CREATE TABLE daily(id, day, metric, reading, unit); CREATE VIEW stale AS SELECT id FROM dropped;")
            db.executemany("INSERT INTO daily VALUES (?, ?, ?, ?, ?)", [
                (f"{day}-{metric}", day, metric, 5, unit) for day in dates for metric, unit in (("snow", snow), ("wind", "knots"))])
        flow = self.put(self.home / "flow.csv", "day,closed,flow,flow_unit\n" + "\n".join(
            f"{day},1,," if i == 0 else f"{day},0,12,m3/s" for i, day in enumerate(dates)) + "\n\n")
        self.cli("init", "--case-id", "units", "--brief", self.note, "--source", f"rain={self.home / 'rain.sqlite'}", "--source", f"flow={flow}")
        self.put("stage1/stage1_decision.md", "Consider waiting. Required fields: daily.reading, flow.flow" + side)
        self.stakeholder(1)
        self.close(1)
        self.cli("catalog")
        self.put("stage2/stage2_question.md", "How much?\n- Across all rows: `metric`, `closed`\n- Across rows where `metric` = 'snow': `reading`"
                 "\n- Across rows where `metric` = 'wind': `reading`\n- Across rows where `closed` = 0: `flow`" + side)
        graph = Audited.graph(
            {"rain": dict(declared_keys=["id"], time_basis="day"), "flow": dict(declared_keys=["day"], time_basis="day")},
            [("snow", "rain", "daily", "reading", "tenths of millimeters", dict(filter="metric = 'snow'")),
             ("wind", "rain", "daily", "reading", "knots", dict(filter="metric = 'wind'")), ("flow", "flow", "flow", "flow", "m3/s")],
            ("snow", "flow", ["day"], "n:1", {}))
        graph["edges"][0]["transformation"] = "Convert tenths of millimeters over the basin to m3/s"
        self.put(lineage.FAMILY, graph)
        self.cli("lineage")
        self.stakeholder(2)
        self.close(2)

    def test_good_units_pass(self):
        self.lock()
        self.assertEqual(json.loads(self.cli("lineage", "--post-lock"))["defects"], [])
        self.assertEqual(self.cli("feasibility"), "[]\n")
        self.assertRegex(self.cli("replay"), r"(?m)^2 +feasibility +PASS +-$")
        self.assertTrue((self.root / "input/sources/flow.csv").read_text().endswith("\n\n"))  # The original is kept as it was.

    def test_a_wrong_unit_in_one_population_reopens(self):
        self.lock(snow="inches")
        report = json.loads(self.cli("lineage", "--post-lock", code=1))
        self.assertEqual({row["term_id"]: row["defects"] for row in report["terms"]}, dict(snow=[UNIT], flow=[UNIT], wind=[]))
        self.assertIn(UNIT, self.cli("feasibility", code=1))


class Holds(unittest.TestCase):
    def check(self, quote, operator, threshold, unit="people"):
        row = dict(hold_id="h", metric="m", operator=operator, threshold=threshold, unit=unit, trip_condition="comparison_false",
                   source_ref=dict(quote=quote))
        try:
            holds.check_comparison(row)
        except ValueError as exc:
            return str(exc).split()[0]

    def test_a_threshold_follows_the_written_scale(self):
        for quote, *good in (("Spend must not exceed $10k a month", (10000, "USD"), (10, "thousand USD"), (10, "USD k"), (10, "kUSD"),
                              (10, "$000s per month"), (0.01, "million USD")),
                             ("Spend must not exceed $2.5M", (2500000, "USD"), (2.5, "USD million")),
                             ("Spend must not exceed 2.5 million dollars", (2500000, "USD"),),
                             ("Spend must not exceed $2B", (2 * 10**9, "USD"),), ("Spend must not exceed 10k EUR", (10000, "EUR"),),
                             ("Spend must not exceed $10,000", (10000, "USD"), (10, "thousand USD")),
                             ("Traffic must not exceed 10k visits", (10000, "visits"), (10, "k visits")),
                             ("Loss must not exceed 5%", (5, "percent"), (0.05, "proportion")),
                             ("Distance must not exceed 500m", (500, "metres"),), ("Heat must not exceed 300K", (300, "kelvin"),),
                             ("Risk must not exceed 5 cases per million", (5, "cases per million"),)):
            for threshold, unit in good:
                with self.subTest(quote=quote, threshold=threshold, unit=unit):
                    self.assertIsNone(self.check(quote, "<=", threshold, unit))

    def test_a_threshold_off_by_its_scale_is_refused(self):
        for quote, threshold, unit in (("Spend must not exceed $10k a month", 10, "USD"), ("Spend must not exceed $10k a month", 10000, "thousand USD"),
                                       ("Spend must not exceed $10k a month", 100000, "USD"), ("Spend must not exceed $2.5M", 2500, "USD"),
                                       ("Spend must not exceed $10,000", 10, "USD"), ("Loss must not exceed 5%", 0.05, "percent"),
                                       ("Loss must not exceed 5", 0.05, "proportion"), ("Distance must not exceed 500m", 5 * 10**8, "metres"),
                                       ("Heat must not exceed 300K", 300000, "kelvin"), ("Risk must not exceed 5 cases per million", 5 * 10**6, "cases")):
            with self.subTest(quote=quote, threshold=threshold, unit=unit):
                self.assertEqual(self.check(quote, "<=", threshold, unit), "HOLD_THRESHOLD_MISMATCH")

    def test_a_number_without_its_scale_is_refused(self):
        for quote, wrong, right, unit in (
                ("Loss must not exceed 5%", 5, 0.05, "proportion"), ("Loss must not exceed 5 percent", 5, 0.05, "share of revenue"),
                ("Error must not rise above 5 percentage points", 5, 0.05, "proportion"), ("Error must not rise above 5pp", 5, 0.05, "fraction"),
                ("Spend must not exceed $10,000", 10000, 10, "thousand USD"), ("Spend must not exceed 10,000 USD", 10000, 10, "$000s"),
                ("Spend must not exceed $10,000 or 2 million visits", 10000, 0.01, "million USD"),
                ("Traffic must not exceed 10,000 visits a month", 10000, 10, "thousand visits a month"),
                ("Traffic must not exceed 10k visits", 10, 10000, "visits"), ("Traffic must not exceed 2m visits", 2, 2000000, "visits"),
                ("Traffic must not exceed 2m", 2, 2000000, "visits per month"), ("Storage must not exceed 5b rows", 5, 5 * 10**9, "rows")):
            with self.subTest(quote=quote, unit=unit):
                self.assertEqual(self.check(quote, "<=", wrong, unit), "HOLD_THRESHOLD_MISMATCH")
                self.assertIsNone(self.check(quote, "<=", right, unit))

    def test_a_quote_that_leaves_the_scale_open(self):
        for quote, unit, *good in (
                ("Spend must not exceed 10,000", "thousand USD", 10, 10000), ("Spend in thousand USD must not exceed $10,000", "thousand USD", 10, 10000),
                ("Spend ($000s) must not exceed 10,000", "thousand USD", 10, 10000), ("Loss must not exceed 5%", "percentage share", 5),
                ("Visits must not exceed 2m", "unknown", 2, 2000000), ("Spend must not exceed $10k", "unknown", 10, 10000),
                ("Wait must not exceed 30m", "minutes per call", 30), ("Heat must not exceed 300K", "degrees", 300)):
            for threshold in good:
                with self.subTest(quote=quote, threshold=threshold):
                    self.assertIsNone(self.check(quote, "<=", threshold, unit))

    def test_a_currency_mark_keeps_the_comparator(self):
        for quote, operator, threshold in (
                ("Spend must not exceed $10k", "<=", 10000), ("Spend must not exceed USD 10,000", "<=", 10000), ("Spend must not exceed US$10k", "<=", 10000),
                ("Spend must stay at most \u20ac10k", "<=", 10000), ("Pause if spend is \u2265 $10k", ">=", 10000), ("Pause if loss exceeds $2.5M", ">", 2500000),
                ("Reserves must not drop below \u00a310,000", ">=", 10000), ("Do not spend more than $10k", "<=", 10000),
                ("Do not let a site cost more than $10k", "<=", 10000), ("Margin must not fall below -$5k", ">=", -5000)):
            for given in (">=", "<=", ">", "<"):
                with self.subTest(quote=quote, given=given):
                    self.assertEqual(self.check(quote, given, threshold, "USD"), None if given == operator else "HOLD_COMPARATOR_MISMATCH")
        self.assertEqual(self.check("Margin must not fall below -$5k", ">=", 5000, "USD"), "HOLD_THRESHOLD_MISMATCH")
        # The dash of a range is no minus sign, and a number without a comparator still states none.
        self.assertEqual([row[:2] for row in holds.comparisons("Keep fees at $5k-$10k")], [("5", None), ("10", None)])

    def test_a_negated_bound_states_the_limit_to_hold(self):
        for quote, operator in (("Must not drop below 40", ">="), ("Staffing should never go under 40", ">="), ("Staffing can't dip below 40", ">="),
                                ("Must not be less than 40", ">="), ("Must not be allowed to fall below 40", ">="),
                                ("Do not let night staffing drop below 40", ">="), ("Do not cut the number of agents below 40", ">="),
                                ("Must not rise above 40", "<="), ("Not more than 40", "<="), ("Do not raise prices above 40", "<="),
                                # The negation belongs to another verb, or there is none.
                                ("Pause if staffing drops below 40", "<"), ("Do not expand if coverage is below 40", "<"),
                                ("Do not expand where staffing may drop below 40", "<"), ("Do not reduce staff in districts below 40", "<"),
                                ("Do not allow sites that fall below 40 to expand", "<"), ("Do not wait. Act above 40", ">")):
            for given in (">=", "<=", ">", "<"):
                with self.subTest(quote=quote, given=given):
                    self.assertEqual(self.check(quote, given, 40), None if given == operator else "HOLD_COMPARATOR_MISMATCH")

    def test_a_draft_states_the_scaled_threshold(self):
        def draft(quote):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "run_start.json").write_text(json.dumps(dict(case_id="fixture")))
                for n in (1, 2, 3):
                    (root / f"stage{n}").mkdir()
                    path = root / f"stage{n}/stage{n}_decision.md"
                    path.write_text("## Holds\n- " + quote)
                    (root / f"stage{n}/lock.json").write_text(json.dumps(dict(locked_at="2026-01-01", artifacts=[
                        dict(path=str(path.relative_to(root)), sha256=sha256_file(path))])))
                data = holds.draft(root)
                holds.validate(root, data)
                row, = data["holds"]
                return row["operator"], row["threshold"], row["unit"]
        self.assertEqual(draft("Visits must not drop below 10k"), (">=", 10000, "unknown"))
        self.assertEqual(draft("Pause if visits exceeds 1.5 million"), (">", 1500000, "unknown"))
        self.assertEqual(draft("Pause if distance exceeds 500m"), (">", 500, "unknown"))
        self.assertEqual(draft("Spend must not exceed $10k"), ("<=", 10000, "unknown"))
        self.assertEqual(draft("Margin must not fall below -$2.5k"), (">=", -2500, "unknown"))
        self.assertEqual(draft("Pause if missingness exceeds 12.5%"), (">", 12.5, "percent"))


if __name__ == "__main__":
    unittest.main()
