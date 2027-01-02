"""Chicago exports trimmed to matching area, ward and local calendar days."""
import csv
import json
from pathlib import Path
from unittest.mock import patch

from gates import fragility, lineage
from gates.harness.files import ref
from gates.tests.test_v3_fragility import fixture
from gates.tests.test_v311_audit import Audited


class CityDays(Audited):
    def setUp(self):
        super().setUp()
        self.sources = {}
        for name, clock in (("sr311", "created_date"), ("crimes", "date")):
            path = Path(__file__).parent / "fixtures" / (name + "_eligible.csv")
            with path.open(newline="") as stream:
                header, *rows = csv.reader(stream)
            self.sources[name] = {
                f"raw({','.join(header)})": rows,
                f"VIEW {name} AS SELECT *, CAST(strftime('%Y%m%d', {clock}) AS INTEGER) AS local_day FROM raw": []}
        self.graph_data = self.graph(
            {name: dict(time_basis="local_day") for name in self.sources},
            [("area", "sr311", "sr311", "community_area", "code"),
             ("state", "sr311", "sr311", "status", "label"),
             ("district", "crimes", "crimes", "community_area", "code")],
            ("area", "district", ["community_area", "ward", "local_day"], "n:1", {}))

    def score(self):
        root = self.run_root(self.sources, self.graph_data, question="Check `sr311.status`")
        return lineage.assess_frozen(root)

    def test_integer_day_bounds(self):
        window = self.graph_data["edges"][0]["effective_time"]
        self.assertEqual(self.score()["defects"], [])
        window.update(valid_from="2025-11-09", window_end="2025-11-16")
        self.assertEqual(self.score()["defects"], ["LINEAGE_EXPIRED_MAPPING", "LINEAGE_FRESHNESS"])
        self.assertIsNone(lineage.calendar_days(20250229))
        days = [20251031, 20251101]
        calendar = lineage.calendar_numbers("local_day", days)
        self.assertEqual(lineage._position(days[1], calendar) - lineage._position(days[0], calendar), 1)

    def test_term_includes_another_field_on_joined_rows(self):
        self.graph_data["terms"] = [dict(term_id="service", node_refs=["state", "area", "district"],
                                         proxy_status="direct")]
        self.graph_data["edges"][0]["effective_time"] = dict(valid_to="2025-11-12")
        term, = self.score()["terms"]
        self.assertIn("LINEAGE_EXPIRED_MAPPING", term["defects"])
        self.graph_data["edges"].clear()
        with self.assertRaisesRegex(ValueError, "disconnected"):
            self.score()


class SweepPrecision(Audited):
    def test_fixed_decimal_output_on_a_whole_number_boundary(self):
        with (Path(__file__).parent / "fixtures/sr311_eligible.csv").open(newline="") as stream:
            total = len(list(csv.DictReader(stream)))
        design = fixture()["declaration"]
        design["rule"]["inputs"]["rate"]["unit"] = "count"
        design["rule"]["branches"][0]["when"][0]["threshold"] = 8
        design["ranges"][0].update(unit="count", step=1)
        root = self.home
        for stage in ("stage4", "stage5"):
            (root / stage).mkdir()
        result = dict(baseline_action="hold_steady", nearest_change_actions=["expand"],
                      nearest_changes=[dict(change="1.0", value="8.00")])
        for key, lang, ext in (("a", "SQL", "sql"), ("b", "R", "R")):
            source = root / f"stage4/track_{key}_result.json"
            source.write_text(json.dumps(dict(rate=total, action="hold_steady")))
            script = root / f"stage5/fragility_track_{key}.{ext}"
            script.write_text("fixture")
            record = dict(track=key.upper(), language=lang, source=ref(root, source), script=ref(root, script),
                          inputs=dict(rate=str(total)), results=result)
            path = root / f"stage5/fragility_track_{key}.json"
            path.write_text(json.dumps(record))
        with patch.object(fragility, "declaration", return_value=design), patch.object(
                fragility, "replay_sweep", return_value=result):
            fragility.check_independence(root)
            for wrong in ("8.0000000000000001", 8, "8.", "08.0"):
                result["nearest_changes"][0]["value"] = wrong
                with self.assertRaisesRegex(ValueError, "replay disagrees"):
                    fragility.check_independence(root)
                path.write_text(json.dumps(record))
                with self.assertRaisesRegex(ValueError, "fragility_track_b"):
                    fragility.check_independence(root, rerun=False)
        category = dict(change=None, value="8.00")
        pair = dict(changes=dict(a="1.00", b="0.10"), values=dict(a="8.0", b="1.1"))
        normalized = fragility.sweep_precision(dict(nearest_changes=[category, pair]))
        self.assertEqual(normalized["nearest_changes"], [
            dict(change=None, value="8.00"),
            dict(changes=dict(a="1", b="0.1"), values=dict(a="8", b="1.1"))])
