"""Workflow and evidence formats understood by this runner."""
WORKFLOW_VERSION = "v3.0.0-dev"
SCHEMA_VERSIONS = {"run_start": 3, "stage_gate": 3, "provenance": 1, "lock": 2, "ranges": 1, "fragility": 1, "holds": 1,
                   "adversarial": 1, "sensitivity": 1, "publication": 1, "commitments": 1, "monitor": 1}
CAPABILITIES = ("isolated_tracks", "execution_provenance", "independent_parity", "lock_replay", "fragility", "structured_holds",
                "adversarial", "sensitivity", "fallback_trace", "publication", "commitment_ledger", "notification_monitor", "combined_fragility", "model_verification", "experiment_verification", "root_cause_analysis", "cost_benefit_tradeoffs")
