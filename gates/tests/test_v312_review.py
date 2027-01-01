"""Defects found by reviewing the rehearsal and stress pass. Each case also plants the real defect beside it."""
import contextlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from gates import check_contract, commitments, experiment, feasibility, provenance
from gates.common import Gate, ToolError, ref_of, sha256_file
from gates.harness import evidence, isolation, tracks
from gates.harness.files import REPO, read, stamp
from gates.harness.__main__ import main
from gates.tests import test_v312_rehearsal as rehearsal
from gates.tests.test_hardened_harness import SyntheticRun


class Names(unittest.TestCase):
    """Names as files really carry them: accents, dots from R and hyphens from source IDs."""

    def assess(self, ddl, tables, decision, question=""):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript(ddl)
        rows = feasibility.assess(db, dict(tables=tables), decision, question, majority=True)
        return {r["term"]: r["failure_type"] for r in rows}

    def test_accented_name_in_another_case_is_still_checked(self):
        blank = "CREATE TABLE t(état, x); INSERT INTO t VALUES(NULL,1),(NULL,2);"
        for question in ("Measure `État` by sensor.", "- Across all rows: `État`", "État by sensor"):
            with self.subTest(question=question):
                self.assertEqual(self.assess(blank, dict(t=["état", "x"]), "Required fields: x", question),
                                 {"x": None, "état": "field_majority_missing"})
        # Two columns that differ only in the accented capital stay apart.
        both = "CREATE TABLE t(État, état); INSERT INTO t VALUES(NULL,1),(NULL,2);"
        self.assertEqual(self.assess(both, dict(t=["État", "état"]), "Required fields: état", "Measure `état`"),
                         {"état": None})
        self.assertEqual(self.assess(both, dict(t=["État", "état"]), "Required fields: état", "Measure `État`"),
                         {"état": None, "État": "field_majority_missing"})

    def test_padded_header_in_question(self):
        for value, failure in (("NULL", "field_majority_missing"), ("1", None)):
            ddl = f'CREATE TABLE t(x, " delay "); INSERT INTO t VALUES(1,{value});'
            self.assertEqual(self.assess(ddl, dict(t=["x", " delay "]), "Required fields: x", "Use `delay`"),
                             {"x": None, " delay ": failure})

    def test_mixed_foreign_keys(self):
        # One lost index sends every key on this table through the fallback.
        tables = dict(sites=["id"], regions=["code"], visits=["site", "region"])
        for site, code, failure in ((1, "a", None), (2, "a", "join_integrity"), (1, "b", "join_integrity")):
            ddl = f"""CREATE TABLE sites(id INTEGER PRIMARY KEY);
                      CREATE TABLE regions(code TEXT COLLATE NOCASE);
                      CREATE TABLE visits(site REFERENCES sites, region REFERENCES regions(code));
                      INSERT INTO sites VALUES(1); INSERT INTO regions VALUES('A');
                      INSERT INTO visits VALUES({site},'{code}');"""
            self.assertEqual(self.assess(ddl, tables, "Required fields: visits.site"), {"visits.site": failure})

    def test_dotted_column(self):
        ddl = 'CREATE TABLE iris("Sepal.Length", Species); INSERT INTO iris VALUES({0},\'a\'),({0},\'b\');'
        tables = dict(iris=["Sepal.Length", "Species"])
        cases = [("Required fields: Sepal.Length, Species", "", "sepal.length"),
                 ("Required fields: iris.Sepal.Length, Species", "", "iris.sepal.length"),
                 ("Required fields: Species", "Compare `Sepal.Length` by `Species`", "sepal.length"),
                 ("Required fields: Species", "- Across all rows: `Species`\n"
                  "- Across rows where `Species` != 'z': `iris.Sepal.Length`", "sepal.length")]
        for decision, question, term in cases:
            for value, failure in ((1, None), ("NULL", "field_majority_missing")):
                with self.subTest(decision=decision, question=question, value=value):
                    self.assertEqual(self.assess(ddl.format(value), tables, decision, question),
                                     {term: failure, "species": None})
        self.assertEqual(self.assess(ddl.format(1), tables, "Required fields: Species",
                                     "- Across all rows: `Sepal.Length`\n- Across rows where `Sepal.Length` > 0: `Species`"),
                         {"sepal.length": None, "species": None})
        self.assertEqual(self.assess(ddl.format(1), tables, "Required fields: Petal.Length"),
                         {"petal.length": "table_absent"})

    def test_hyphenated_source(self):
        ddl = ('CREATE TABLE "site-weather"(temp); CREATE TABLE plain(temp, x);'
               'INSERT INTO "site-weather" VALUES({0}),({0}); INSERT INTO plain VALUES({1},1),({1},2);')
        tables = {"site-weather": ["temp"], "plain": ["temp", "x"]}
        blank = "field_majority_missing"
        # A blank column in the named table must never be skipped, nor one in another table blamed on it.
        for values, failure in ((("NULL", 1), blank), ((1, "NULL"), None)):
            for decision, question in (("Required fields: site-weather.temp, x", ""),
                                       ("Required fields: x", "Use `site-weather.temp`")):
                with self.subTest(values=values, decision=decision):
                    found = self.assess(ddl.format(*values), tables, decision, question)
                    self.assertEqual(found.pop("x"), None)
                    self.assertEqual(list(found.values()), [failure])

    def test_note_beside_a_declared_field(self):
        ddl = "CREATE TABLE t(delay, x); INSERT INTO t VALUES({0},1),({0},2);"
        for decision, term in (("Required fields: delay (minutes)", "delay"), ("Required fields: `t.delay` (minutes)", "t.delay")):
            for value, failure in ((1, None), ("NULL", "field_majority_missing")):
                with self.subTest(decision=decision, value=value):
                    self.assertEqual(self.assess(ddl.format(value), dict(t=["delay", "x"]), decision), {term: failure})
        self.assertEqual(self.assess(ddl.format(1), dict(t=["delay", "x"]), "Required fields: speed (knots)"),
                         {"speed (knots)": "field_absent"})
        spaced = 'CREATE TABLE t("Delay (min)", delay); INSERT INTO t VALUES(NULL,1),(NULL,2);'
        self.assertEqual(self.assess(spaced, dict(t=["Delay (min)", "delay"]), "Required fields: Delay (min)")["delay (min)"],
                         "field_majority_missing")

    def test_foreign_key_to_a_column_without_a_unique_index(self):
        """SQLite stops with an error there. Exports often keep REFERENCES and lose the index."""
        ddl = ("CREATE TABLE sites(id, region); CREATE TABLE visits(id, site REFERENCES sites(id));"
               "INSERT INTO sites VALUES(1,'N'),({0},'S'); INSERT INTO visits VALUES(1,1),(2,{1}),(3,NULL),(4,1),(5,1),"
               "(6,1),(7,1),(8,1),(9,1),(10,1),(11,1),(12,1);")
        tables = dict(sites=["id", "region"], visits=["id", "site"])
        for values, failure in (((2, 2), None), ((2, 9), "join_integrity"), ((1, 1), "join_integrity")):
            with self.subTest(values=values):
                self.assertEqual(self.assess(ddl.format(*values), tables, "Required fields: visits.site, region"),
                                 {"visits.site": failure, "region": None})


class Numbers(unittest.TestCase):
    def test_infinite_result_is_a_mismatch(self):
        infinite = float("inf")  # SQLite writes an overflow as 9.0e+999, which JSON reads as infinity.
        for left, right in ((infinite, 1), (1, infinite), (infinite, 2**60), (-infinite, infinite)):
            for limit in (.1, (.1, .1)):
                with self.subTest(left=left, right=right, limit=limit), self.assertRaisesRegex(ValueError, "mismatch"):
                    tracks.compare(left, right, dict(rate=limit), "live", "rate")
        tracks.compare(2**60, float(2**60), dict(rate=.1), "live", "rate")


class Tables(unittest.TestCase):
    def test_only_the_leading_index_may_be_unnamed(self):
        from gates.common import csv_records
        for header in ("id,,value", " ,id,value", ", ,value"):
            with self.subTest(header=header), self.assertRaises(ValueError):
                csv_records(io.StringIO(header + "\n1,2,3\n"))

    def test_unnamed_row_number_column(self):
        """R's write.csv and pandas leave the row number unnamed. Two unnamed columns are still ambiguous."""
        stop = dict(when=dict(column="amount", op=">", value=5))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "input.csv"
            path.write_text('"","key","amount"\n"1","a",1\n"2","b",9\n')
            self.assertEqual(check_contract.stop_reach(folder, stop, dict(F1=dict(input=dict(path=path.name)))), (["F1"], None))
            self.assertEqual(len(experiment.read_rows(Gate("test", folder), ref_of(folder, path.name))), 2)
            for header in ('"","","amount"', '"key","key","amount"'):
                with self.subTest(header=header):
                    path.write_text(header + '\n"1","a",9\n')
                    self.assertIn("not readable", check_contract.stop_reach(
                        folder, stop, dict(F1=dict(input=dict(path=path.name))))[1])


class Traces(unittest.TestCase):
    def parsed(self, *lines):
        start = '1.0 execve("/usr/bin/python3", ["python3"], 0x7ff /* 9 vars */) = 0'
        return provenance.parse_traces({"7": "\n".join([start, *lines, "2.0 +++ exited with 0 +++"]) + "\n"}, "/usr/bin/python3")

    def test_anonymous_temporary_file(self):
        """Python's tempfile.TemporaryFile has no name, and strace marks it (deleted)."""
        scratch = '1.1 openat(AT_FDCWD</work>, "/tmp", O_RDWR|O_EXCL|O_CLOEXEC|O_TMPFILE, 0600) = 3</tmp/#3>(deleted)'
        found = self.parsed(scratch)
        self.assertTrue(found["complete"])
        seen = provenance.classify(found, Path("/nowhere"), {}, ["/usr"], "track_a")
        self.assertEqual([r["class"] for r in seen["reads"]], ["self_created"])
        # A removed file that the track did not create is still an unauthorized read, and a cut line is still incomplete.
        other = self.parsed('1.1 openat(AT_FDCWD</work>, "/srv/key", O_RDONLY) = 3</srv/key>(deleted)')
        seen = provenance.classify(other, Path("/nowhere"), {}, ["/usr"], "track_a")
        self.assertEqual([r["class"] for r in seen["reads"]], ["unauthorized"])
        for cut in (scratch[:-3], scratch + "x", scratch.replace(" = 3", "")):
            with self.subTest(cut=cut):
                self.assertFalse(self.parsed(cut)["complete"])

    def test_sandbox_process_killed_while_closing(self):
        """bwrap kills its own first process after the track ends. strace may catch it between two system calls."""
        killed = "10.9 ???( <unfinished ...>\n11.0 +++ killed by SIGKILL +++\n"
        track = ('10.3 execve("/usr/bin/python3", ["python3"], 0x7ff /* 9 vars */) = 0\n'
                 '10.4 openat(AT_FDCWD</work>, "/work/a", O_RDONLY) = 3</work/a>\n')
        ended = "10.8 +++ exited with 0 +++\n"
        own = '10.1 openat(3</proc>, "self", O_RDONLY|O_PATH) = 5</proc/2>\n10.2 clone(child_stack=NULL, flags=SIGCHLD) = 2\n'
        child = '10.5 openat(AT_FDCWD</work>, "/work/b", O_RDONLY) = 3</work/b>\n'

        def complete(**parts):
            return provenance.parse_traces(parts, "/usr/bin/python3")["complete"]
        self.assertTrue(complete(own=own + killed, track=track + ended))
        # The same line in the track, in a worker it started or without the kill still means missing evidence.
        self.assertFalse(complete(own=own + killed, track=track + killed))
        self.assertFalse(complete(own=own + killed, track=track + ended, worker=child + killed))
        self.assertFalse(complete(own=own + "10.9 ???( <unfinished ...>\n11.0 +++ exited with 0 +++\n", track=track + ended))
        self.assertFalse(complete(own=own + killed.replace("???", "openat"), track=track + ended))
        self.assertFalse(complete(own=own + killed + killed, track=track + ended))


class Locale(unittest.TestCase):
    def test_accented_text_in_the_sandbox_environment(self):
        """R stops on UTF-8 names in the plain C locale, after the same code worked in the builder's shell."""
        binary = Path(shutil.which("Rscript")).resolve()
        code = """
suppressPackageStartupMessages(library(dplyr))
visits <- tibble(`région` = c("Île-de-France", "Bretagne"), visits = c(3, 1)) %>%
  janitor::clean_names() %>%
  filter(region == "Île-de-France")
cat(visits$visits, sort(c("b", "A", "a", "B", "_")))
"""
        ran = subprocess.run([binary, "--vanilla", "-e", code], env=isolation.environment(binary.parent.parent), capture_output=True)
        self.assertEqual((ran.returncode, ran.stdout), (0, b"3 A B _ a b"), ran.stderr)

    def test_manifests_from_either_locale_setting(self):
        env = isolation.environment()
        provenance.check_environment(env)
        older = {k: v for k, v in env.items() if k != "LC_CTYPE"}
        provenance.check_environment(dict(older, LC_ALL="C"))
        for bad in (older, dict(env, LC_ALL="C"), dict(env, LD_PRELOAD="x"), dict(env, TZ=1)):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "invalid execution provenance"):
                provenance.check_environment(bad)


class Snapshots(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.source = self.home / "live.sqlite"
        self.db = sqlite3.connect(self.source)
        self.addCleanup(self.db.close)

    def init(self, name, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main(["init", str(self.home / name), "--case-id", "c", *map(str, args)])
        return code, out.getvalue()

    def test_link_to_open_database(self):
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("CREATE TABLE t(id); INSERT INTO t VALUES(1)")
        alias = self.home / "alias.db"
        alias.symlink_to(self.source)
        for flag, value in (("--db", alias), ("--source", f"orders={alias}")):
            code, said = self.init("open" + flag, flag, value)
            self.assertEqual(code, 2, said)
            self.assertIn("checkpoint SQLite WAL", said)

    def test_open_wal_never_freezes_a_partial_copy(self):
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("CREATE TABLE orders(id); INSERT INTO orders VALUES(1)")
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.db.executescript("INSERT INTO orders VALUES(2),(3)")
        for option in (["--db", self.source], ["--source", f"orders={self.source}"]):
            with self.subTest(option=option[0]):
                code, said = self.init("open" + option[0], *option)
                self.assertEqual(code, 2)
                self.assertIn("checkpoint SQLite WAL", said)
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.db.close()
        code, said = self.init("ready", "--db", self.source)
        self.assertEqual(code, 0, said)
        frozen = self.home / "ready/input/data.sqlite"
        with contextlib.closing(sqlite3.connect(f"file:{frozen}?immutable=1", uri=True)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM orders").fetchone(), (3,))
        evidence.integrity(self.home / "ready")
        # A plain read-only open of a WAL-mode snapshot leaves files beside it. Say which, and what to do.
        for suffix in ("-shm", "-wal"):
            (frozen.parent / (frozen.name + suffix)).touch()
        with self.assertRaisesRegex(ValueError, "input/data.sqlite-shm, input/data.sqlite-wal. .*immutable=1"):
            evidence.integrity(self.home / "ready")


class Clock(SyntheticRun, unittest.TestCase):
    @contextlib.contextmanager
    def zone(self, name):
        with patch.dict(os.environ, TZ=name):
            time.tzset()
            try:
                yield
            finally:
                os.environ.pop("TZ")
        time.tzset()

    def test_run_continues_in_another_time_zone(self):
        """Two shells or containers can differ in TZ. The recorded moment is the same."""
        with self.zone("America/Chicago"):
            self.review(self.design())
        with self.zone("Asia/Kolkata"):
            self.cli("verify", 2)
            self.gate(3)
            self.cli("lock", 3, "--by", "parent")
        with self.zone("UTC"):
            self.cli("verify", 3)
            lock = self.root / "stage1/lock.json"
            changed = dict(read(lock), locked_at=stamp(read(lock)["locked_at_epoch_ns"] + 60 * 10**9))
            for path, record in ((lock, changed), (self.root / "gates/stage1_lock.json", None)):
                path.chmod(0o644)
                path.write_text(json.dumps(record or dict(read(path), sha256=sha256_file(lock))))
                path.chmod(0o444)
            self.assertIn("unregistered lock", self.cli("verify", 3, code=2))


class Contact(unittest.TestCase):
    def test_plumbing_documents_r_dependencies(self):
        setup = (REPO / "README.md").read_text().split("Before a release")[0]
        for tool in ("Rscript", "janitor", "RSQLite"):
            self.assertIn(tool, setup)

    def test_simulated_sandbox_is_announced(self):
        """A green rehearsal on a host without the sandbox must not read as a host that can run Stage 4."""
        case, said = rehearsal.Rehearsal("test_repair"), io.StringIO()
        with patch.dict(os.environ, GATES_REQUIRE_SANDBOX=""), contextlib.redirect_stderr(said), patch.object(
                isolation, "canary", side_effect=ToolError("missing bwrap")):
            try:
                case.setUp()
            finally:
                case.doCleanups()
        self.assertRegex(said.getvalue(), "cannot run Stage 4.*missing bwrap")

    def test_live_stakeholder_is_separate_from_the_analyst(self):
        for name in ("hardened_harness", "handoff", "stages"):
            with self.subTest(name=name):
                self.assertIn("a Stakeholder other than the owner", (REPO / f"docs/{name}.md").read_text())

    def test_owner_is_not_asked_before_sign_off(self):
        hold = dict(commitment_id="c/h", scope="private", source_date="2026-12-01", expiry=None, provenance_status="verified_v3",
                    case_id="c", kind="hold", domain="d", source_ref=dict(path="stage5/holds.json"))
        view = commitments.project([hold], "d", "2026-12-02")
        self.assertNotIn("private", str(view))
        self.assertNotRegex(str(view), r"(?i)ask the owner")
        for name in ("roles/parent", "roles/coordinator", "stages", "rules"):
            with self.subTest(name=name):
                self.assertNotRegex((REPO / f"docs/{name}.md").read_text(),
                                    r"(?i)escalations? to the owner|(?<!Parent )\bescalate only\b(?! to the)")
        # Every owner contact in the command guide follows Gate 5.
        guide = (REPO / "docs/hardened_harness.md").read_text()
        self.assertNotIn("skip uses the Parent lock described below", guide)
        walkthrough = guide.split("```sh")[1].split("```")[0]
        self.assertLess(walkthrough.index('gate "$run" 5'), walkthrough.index('signoff "$run"'))
        self.assertEqual(len(re.findall(r'signoff "\$run"', walkthrough)), 1)


if __name__ == "__main__":
    unittest.main()
