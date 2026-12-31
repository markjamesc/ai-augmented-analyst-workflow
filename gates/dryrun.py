"""Practice-only read-only assessment. Never create gate evidence."""
import re

from gates import feasibility, lineage, lock_mode
from gates.harness import catalog
from gates.harness.files import latest, read, require, save


FIELD_CODES = {"field_absent", "field_incomplete", "field_majority_missing", "field_unpopulated",
               "table_absent", "table_unpopulated", "join_integrity"}
GRAPH_CODES = lineage.DEFECTS


def extract_verdict_only(report):
    levels = {"yes": "full", "partly": "partly", "no": "none"}
    graph = report.get("lineage") or {}
    require(report["result"] in ("PASS", "REOPEN"), "Unknown practice verdict")
    for row in report["terms"]:
        require(row["feasible"] in levels and row.get("failure_type") in FIELD_CODES | {None},
                "Unknown feasibility verdict")
        require(re.fullmatch(r"[A-Za-z_][\w-]*(?:\.[A-Za-z_][\w-]*)?", row["term"]),
                "Use only field or table identifiers in practice declarations")
    for row in graph.get("terms", []):
        require(isinstance(row["defects"], list) and set(row["defects"]) <= GRAPH_CODES, "Unknown lineage defect")
        require(lineage.ID.fullmatch(row["term_id"]), "Use structural lineage term IDs")
    return {
        "lineage": {
            "ruling": levels[graph["ruling"]] if graph else "not_applicable",
            "terms": [{"term_id": row["term_id"], "ruling": levels[row["ruling"]], "defects": row["defects"]}
                      for row in graph.get("terms", [])],
        },
        "feasibility": [{"term": row["term"], "feasible": row["feasible"],
                         "defects": [row["failure_type"]] if row.get("failure_type") else []}
                        for row in report["terms"]],
        "result": report["result"],
    }


def run(root, output):
    # Reading rows before the Stage 2 lock would unblind a live run.
    require(lock_mode.mode(root) == "SIMULATED",
            "dry-run is for practice only. Use a synthetic copy started with init --simulation")
    require(not output.resolve().is_relative_to(root.resolve()), "Write --verdict-out outside the run directory")
    schema = catalog.catalog(root)
    require(schema == read(latest(root / "stage2", "stage2_catalog.json", "stage2_profile.json")),
            "Practice catalog differs from snapshot")
    data = lineage.validate_prelock(root, schema)
    graph = {}
    if data:
        graph = lineage._assess(root, data, lineage.approved_snapshots(root), schema)
    rows, _ = feasibility.assess_snapshot(root)
    reopen = graph.get("defects") or any(row["feasible"] != "yes" for row in rows)
    report = dict(lineage=graph, terms=rows, result="REOPEN" if reopen else "PASS")
    save(output, extract_verdict_only(report))
