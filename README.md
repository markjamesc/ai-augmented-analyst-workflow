# AI-Augmented Analyst Workflow — V3

Stage 1 can use an [optional commitment ledger](docs/hardened_harness.md#optional-commitment-ledger). The Designer receives a filtered view of past commitments and active holds. Only the Stakeholder can confirm a proposed value. The owner retains the full request index.

**v3.1.3** builds on **v3.1.2**, **v3.1.1**, **v3.1.0**, **v3.0.0** and **v2.0.0**. Run `python3 -m gates.version_check` and `python3 -m gates.harness plumbing` to exercise the procedure locally with synthetic cases. Plumbing needs Python, Git and Rscript with DBI, RSQLite, dplyr, tidyr, purrr, janitor and jsonlite. For a release check on Linux, set `GATES_REQUIRE_SANDBOX=1` and use a host that allows bubblewrap and strace. Before a release, also [replay an old real run](docs/multi_source_lineage.md#release-replay). See the [release notes](CHANGELOG.md) and [stage checklist](docs/stages.md#v310-slim-run-checklist).

New runs require movement ranges for every decision input, separate SQL and R sensitivity checks, and an active watch condition or a disclosed reason for none. The [slim harness](docs/hardened_harness.md) records builder and reviewer identities. Stage 2 shares only structural information before lock and checks feasibility afterward. Stage 4 isolates each track with read-only inputs and records execution provenance separately from parity.

Stage 3 locks plausible changes before execution. Stage 5 reports the nearest tested change that would alter the action, preserves the actual decision and registers structured holds after approval. See the [finish procedure](docs/hardened_harness.md#fragility-and-structured-holds).

After lock, the [manual hold monitor](docs/monitoring.md) can open an unsigned review request in a local outbox.

Follow the [re-entry rules](docs/reentry.md) when inputs or decisions change. Legacy holds remain active as `unverified_v2`. Replay V2 slim runs with their recorded workflow commit.

AI models can produce confident but wrong analysis.
In this supervised workflow, the Stakeholder locks the business decisions at Stages 1, 2 and 5 (a simulated Stakeholder in simulation mode), the Parent locks Stages 3 and 4 after their checks pass, while deterministic Python gates, blind SQL-versus-R parity checks and SHA-256 receipts enforce the rules at Stages 3 and 4.

## Workflow Diagrams

The slimmed harness checks each stage before it can be locked. The diagrams show who locks each stage and which tasks require independent work.

### Five-Stage Grounded Pipeline

```mermaid
flowchart TD
    S1["Stage 1: Decision"] --> C1["Stakeholder confirms or corrects"] --> G1["Gate 1"] --> L1["Stakeholder Lock"]
    L1 --> S2["Stage 2: Schema Catalog and Question"]
    S2 --> C2["Stakeholder confirms or corrects"] --> G2["Gate 2"] --> L2["Stakeholder Lock"]
    L2 --> S3["Stage 3: Design and Synthetic Fixtures"]
    S3 --> R3["Independent Claude Code Review"] --> G3["Gate 3"] --> L3["Parent Lock"]
    L3 --> S4["Stage 4: Dual-Track Execution"]
    S4 --> A["Track A: SQLite SQL"]
    S4 --> B["Track B: Independent Codex CLI (Tidyverse R)"]
    A --> G4["Gate 4: 0-diff Parity"]
    B --> G4
    G4 --> L4["Parent Lock"] --> S5["Stage 5: Grounded Conclusion and Submission"]
    S5 --> R5["Independent Claude Code Critique"] --> G5["Gate 5"] --> AS5["Analyst Sign-off"] --> L5["Stakeholder Lock"]
    L5 -.-> P["Post-Lock: Optional publishing (after final lock)"]
```

### Role Separation & Independence

```mermaid
flowchart LR
    subgraph Run["During the run"]
        Parent["Parent Orchestrator"] --> Stakeholder["Stakeholder (Stages 1, 2 and 5)"]
        Parent --> Lead["Lead Designer (Stages 1-3, 5)"]
        Parent --> SQL["SQL Analyst (Stage 4, Track A)"]
        Parent --> Codex["Codex CLI (Stage 4, independent Track B)"]
        Parent --> Claude["Claude Code (independent reviews at Stages 3 and 5)"]
        Parent --> Coordinator["Coordinator"] --> Gates["Gate Runner (mechanical gates at each stage end)"]
    end
    subgraph Outside["Outside the run"]
        Maintenance["Repository Maintainer"]
        Publishing["Publishing (optional, after final lock)"]
    end
    Maintenance -.->|Workflow updates| Parent
    Parent -.->|Locked submission| Publishing
```

## Real-World Blind Validation

For each case, the conclusion was locked before anyone consulted the published reference.

| Case | Business question | Concrete catch | Outcome | Published reference checked after lock | Details |
|---|---|---|---|---|---|
| NYC DOB Complaints | Where should inspection capacity shift? | The independent R rebuild caught a decimal suffix on property IDs that disrupted joins. | Recommend a 90-day SPOPS and Queens pilot. Keep building-class allocations unchanged. | NYC Comptroller audit ME24-059A also highlighted Queens, but did not measure inspection delays. | [NYC case](case-studies/nyc-dob-complaints/) |
| Austin Open Policing | Should vehicle search policy change? | Stop type was missing for 22.82% of stops, above the 15% limit. | Hold policy changes for a 90-day supervisory audit and reporting fixes. | Pierson et al. (2020) also excluded non-discretionary searches. Their six-city analysis excluded Austin. | [Austin case](case-studies/austin-open-policing/) |
| LAFD Response Metrics | Should apparatus move to slower districts? | Unusable arrival times affected 15.21% of eligible emergency unit rows, above the 15% limit. | Pause moves for 60 days to correct dispatch records. | LAFD methodology and citywide summary informed a check of definitions and scope only. | [LAFD case](case-studies/lafd-response-metrics/) |

[Workflow history](docs/lineage.md) · Executive PDFs are included in each case study below

The experimental ML branch `ml-branch/v01h` stays separate.

Each [case study](case-studies/) includes an executive PDF and a dashboard screenshot.
The local bslib Shiny dashboards returned HTTP 200 in smoke tests and showed no runtime errors in browser checks.
They are not hosted online.

## Who checks the work

| Role | Responsibility |
|---|---|
| Stakeholder and Analyst | The Stakeholder chooses the decision frame, supplies the numbers and locks Stages 1, 2 and 5. The owner, as Analyst, signs off on the checked results before the Stage 5 lock. |
| Designers and reviewers | Draft the measurement rules, challenge assumptions and trace claims to records. |
| SQL and R analysts | Compute results separately before either track sees the other's outputs. |
| Coordinator, gate runner and database connector | Request checks, record results and run read-only SQL against the frozen data. |

Separate roles reduce information sharing, but models can still agree on the same mistake.
See the [role instructions](docs/roles/) for access and review duties.

## Five stages

1. **Decision.** Identify the action, alternatives and conditions for waiting.
2. **Framing.** Agree on one question and define its terms using documented fields.
3. **Design.** Set thresholds and test examples where a single record could change the decision.
4. **Execution.** Compare independent SQL and R results on the same frozen inputs. Resolve discrepancies before sealing results.
5. **Conclusion.** Trace each claim to evidence, apply the agreed rule and request the owner’s `signed off` only after Gate 5 passes.

## How to verify

Run these commands from the repository root.

```sh
python3 -B -m gates.version_check
python3 -m unittest discover -s gates/tests -t .
```

The [gate instructions](gates/README.md) cover the separate R suites.
The [case verification guide](docs/hardened_harness.md) explains how to replay checks on fixtures and live inputs.

## Known limits

1. **Snapshot access.** In V3 slim runs, a traced open proves access to the approved snapshot. It cannot establish that the calculation used those bytes.
2. **Identity and evidence.** Model labels are self-declared. Anyone with full filesystem access can rewrite all evidence.
3. **Certificate coverage.** The R final certificate omits companion files. Python gate G6 checks and records their hashes.

## Copyright

The owner holds the copyright. No license is granted to copy, modify or reuse this work.

## Document index

| Document | Contents |
|---|---|
| [Case studies](case-studies/) | Decisions, executive PDFs and dashboard screenshots |
| [Lineage](docs/lineage.md) | How the workflow evolved and which checks survived |
| [Explainer](docs/explainer.md) | Plain-language tour of the five stages |
| [Stages](docs/stages.md) | Stage requirements and handoffs |
| [Mode-selection guide](docs/mode_selection.md) | How the Designer chooses the analysis mode in Stage 3 |
| [Mode-selection cases](docs/mode_selection_cases.md) | Settled decisions and questions for checking mode choices |
| [Gates](docs/gates.md) | What each check decides |
| [Verification guide](docs/hardened_harness.md) | Commands and evidence requirements |
| [Handoff](docs/handoff.md) | What each role receives |
| [Comparison](docs/comparison.md) | Earlier single-chat comparison protocol |
| [Roles](docs/roles/) | Responsibilities and access boundaries |
| [Lessons](docs/lessons.md) | How process lessons are recorded |
| [Public scope](docs/public-scope.md) | What stays out of public files |
| [Rules](docs/rules.md) | Standing operating rules |
| [Judgment checks](docs/judgment_checks.md) | Questions for designers and reviewers |
| [Changelog](CHANGELOG.md) | Design revisions |
| [Python implementation](gates/) | Gates, unit tests, planted defects and R parity tests |
