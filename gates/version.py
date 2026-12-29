"""Workflow and evidence formats understood by this runner."""
WORKFLOW_VERSION = "v3.0.0-dev"
SCHEMA_VERSIONS = {"run_start": 3, "stage_gate": 3, "provenance": 1, "lock": 2}
CAPABILITIES = ("isolated_tracks", "execution_provenance", "independent_parity", "lock_replay")
