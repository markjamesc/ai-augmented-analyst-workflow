# V3 multi-source lineage

## v3.1 checks

Before the first lock of a stage, move an obsolete draft with `python3 -m gates.harness supersede "$run" --stage 2 --file lineage_v2.json --reason "Missing terms"`. Use the corresponding stage number and bare filename for other drafts. Save the successor first, here `lineage_v3.json`. The command refuses to archive the newest draft while an older one remains, because the older one would come back into force. The command saves the original filename, SHA-256, timestamp and reason in `stage2/history/index.json`. The latest active file wins. Stage 2 also marks the lineage revision and its predecessors retired. Run the same command to move a revision that `lineage --supersede` already marked. Broken drafts lose their structural check but remain subject to leak scans. Archived files follow the scan rules of their active family. An archived PARAM keeps its value only when the brief or a recorded round states it, and never authorizes current text. Never put readings in a reason. For locked artifacts follow the re-entry procedure.

After the Stage 2 lock run feasibility before design. More than 50% missing readings overall or in any eligible analysis period triggers `field_majority_missing`. Exactly 50% still faces ordinary completeness checks. Switch the source or drop that part and relock. An acceptance cannot waive this defect. The period test needs a column named for its grain, such as `month`, `quarter`, `season`, `year`, `bucket` or `period`, or a lineage `time_basis`. It runs only when that column averages at least two rows per value, and it ignores rows without a period. Dates and timestamps record when a reading was taken, so they never count as periods unless declared. Without a period column only the overall test applies. Before locking Stage 2, name the analysis period in `stage2/stage2_question.md` and declare that column as the source's `time_basis` in Stage 2 lineage, before feasibility runs. Repeat the same period in the Stage 3 design. If the available column records individual dates or timestamps, prepare a grouped period column, such as `year` or `year_month`, before freezing the data, unless that exact date grain is the intended analysis period. With no period column, feasibility checks only overall missingness.

When lineage names multiple sources, include a line in the Stage 5 conclusion beginning `Second source changed the answer`, `Second source confirmed it` or `Second source added nothing`. Explain which evidence made the difference.

Use lineage to show how a decision term maps to frozen fields and which joins and conversions give it meaning. Keep the declarations separate from the evidence that the data support them.

## Compatibility and opt-in

A single-source run with `--db` and no `stage2/lineage.json` needs no new files. Existing layouts, modes, real and `--simulation` runs, and replay keep their contracts. Replay V2 with its recorded workflow commit. V3 refuses to gate, verify or lock a legacy slim run.

Adding `stage2/lineage.json` opts a single database into lineage checks. Supplying even one `--source` enables the snapshot set and requires lineage at Stage 2. Follow the [hardened harness](hardened_harness.md) for the ordinary stages, reviews and lock authority.

## Init and frozen snapshots

From the workflow checkout, choose one init command for a new or empty run directory. These alternatives use the same brief.

```sh
run="$PWD/flight-case"
python3 -m gates.harness init "$run" --case-id flights --brief brief.md --source flights=flights.sqlite --source weather=weather.db
python3 -m gates.harness init "$run" --case-id flights --brief brief.md --source flights=flights.sqlite --source weather=weather.csv
python3 -m gates.harness init "$run" --case-id flights --brief brief.md --db flights.sqlite --source weather=weather.db
```

Repeat `--source <id>=<path>` with unique IDs matching `[A-Za-z_][A-Za-z0-9_-]*`. Extensions are case-insensitive. Checkpoint SQLite WALs before freezing a closed `.sqlite` or `.db` file. For a multi-source **planned experiment**, use `--source` only, without `--db`. Stage 3 mode checks reserve the primary path for outcomes. A source named `data` under `input/sources/` is allowed in that case.

- Each named source becomes read-only `input/sources/<id>.sqlite` (mode 0444). A UTF-8 CSV also retains `input/sources/<id>.csv` at 0444. Its header supplies nonblank column names for a table named after the ID, with all columns imported as TEXT.
- Without `--db`, the first frozen SQLite file is copied to `input/data.sqlite` for compatibility. With both flags, `--db` supplies that file and reserves the ID `data`. Use `data` in place of `flights` in the mixed case.
- `run_start.json` retains `inputs` hashes for the brief and primary database. With named sources, `snapshots.schema` is `v3/snapshots/1` and `snapshots.sources` maps IDs to `format` (sqlite or csv), `path` and `sha256` for the SQLite snapshot. CSV entries add `csv` with the original frozen copy's `path` and `sha256`. Keep all copies intact, including unused sources. Symlinks, changed hashes or changed permissions invalidate the evidence.

## Stage 2 pre-lock boundary

After Stage 1 lock, generate the structural catalog. Use only schema metadata, the approved brief and documented definitions. Keep live statistics, observed cardinality, match rates, coverage, missingness, drift and data examples out of framing, approvals and every lineage revision. A declared relationship comes from a dictionary or constraint. Testing it against rows waits until after lock.

```sh
python3 -m gates.harness catalog "$run"
```

Read `stage2/stage2_catalog.json` for tables, views, columns, foreign keys and indexes. Named snapshots add a catalog per ID under `sources`. The catalog omits raw DDL and clears column defaults. Prepare the question and lineage before seeking approval.

## Schema for `stage2/lineage.json`

The root object has exactly four arrays. Only `edges` may be empty. Records are closed to extra fields. Use unique IDs within each of sources, nodes and terms. Descriptive fields are nonblank structural strings subject to leakage and quantity checks. Use exact catalog names for columns, tables and views.

| Array | Required fields | Optional fields |
| --- | --- | --- |
| `sources` | `source_id`, `schema_ref`, `dictionary_ref`, `declared_keys` | `path`, `snapshot_path`, `format`, `sha256`, `version`, `time_basis`, `units` |
| `nodes` | `node_id`, `source_id`, `table`, `field`, `meaning`, `unit` | None |
| `edges` | `from`, `to`, `transformation`, `join_keys`, `cardinality`, `effective_time`, `documented_basis` | None |
| `terms` | `term_id`, `node_refs`, `proxy_status` | `meaning`, `unit` |

**Sources.** With a snapshot map, each source ID must be approved. A single flat catalog can use logical IDs for the same database. Cite the schema and dictionary in text. An existing Stage 2 catalog or profile filename or run-relative path is recognized as a schema reference. `declared_keys` is a list of column names, possibly empty. `time_basis` names a clock column present in every node table for that source. `units` maps column names or `table.column` to unit strings, with qualified names taking precedence.

If supplied, `snapshot_path` and `sha256` match the frozen SQLite file, `format` matches the approved format and `path` matches the frozen CSV for CSV inputs or the SQLite file otherwise. Source `version` must stringify to digits with optional leading `v` and optional dot-separated numeric components.

**Nodes and terms.** Bind each node to a declared source and a field in a table or view. State what it measures in `meaning` and name its `unit`. Each term has a nonempty list of existing node IDs in `node_refs`. References spanning distinct source/table pairs must be connected through edges in either direction. Same-relation references need no edge. Describe direct measurement or the proxy in `proxy_status` (free text). A term's optional unit is checked after lock against the last referenced node.

**Edges.** Point `from` and `to` at node IDs. Describe the operation in `transformation` and cite the authority for it in `documented_basis`. Declare `cardinality` in that direction as `1:1`, `1:n`, `n:1`, `n:n` or `m:n`, case-insensitive.

- `join_keys` is nonempty. Use a mapping of left to right column names, a single pair object with keys `from` and `to` or `left` and `right`, or a list of same-name strings, two-element arrays or pair objects. Each column must exist on its side.
- `effective_time` accepts `{}`, `null` or `""` for no override. An object may name a shared `field` on both sides or side-specific `from_field` and `to_field` columns. Side-specific fields take precedence. The only date keys are `start`, `end`, `valid_from`, `valid_to`, `window_start`, `window_end` and `as_of`, each a canonical `YYYY-MM-DD` string. The first four constrain mapping validity. Window dates and the as-of date contribute to the assessed time span. These checks do not filter the join.

**Versioning.** Keep the original and append complete siblings `stage2/lineage_v2.json`, `stage2/lineage_v3.json` and so on without gaps or symlinks. The filename carries the revision. There is no root version or prior-version field. Every active revision undergoes structural checks, and the latest supplies the graph. The supersede command preserves retired drafts for disclosure scans. Preserve previous files, catalogs and locks at their recorded hashes.

## Worked examples

### Single-database multi-table join

```sh
python3 -m gates.harness init "$run" --case-id orders --brief brief.md --db orders.sqlite
```

In `input/data.sqlite`, each order points to a customer. The term below links orders to registered customers. The customer key must be unique on the right.

```json
{
  "sources": [
    {"source_id":"data","schema_ref":"stage2_catalog.json","dictionary_ref":"Order dictionary","declared_keys":["customer_id"]}
  ],
  "nodes": [
    {"node_id":"buyer","source_id":"data","table":"orders","field":"customer_id","meaning":"Purchasing customer","unit":"identifier"},
    {"node_id":"account","source_id":"data","table":"customers","field":"customer_id","meaning":"Registered customer","unit":"identifier"}
  ],
  "edges": [
    {"from":"buyer","to":"account","transformation":"Link by customer key","join_keys":["customer_id"],"cardinality":"n:1","effective_time":{},"documented_basis":"Order dictionary customer foreign key"}
  ],
  "terms": [
    {"term_id":"customer_link","node_refs":["buyer","account"],"proxy_status":"direct"}
  ]
}
```

### Cross-database flights and weather

Use the first init command above. The schedule in `flights.sqlite` already exposes the departure hour in UTC, derived from airport local time with the applicable daylight-saving rules. Weather in `weather.db` uses the same UTC hour encoding. Join on station and hour, then compare the schedule's wind estimate in knots with station wind converted from metres per second. Station wind is a proxy for runway conditions.

```json
{
  "sources": [
    {"source_id":"flights","schema_ref":"stage2_catalog.json","dictionary_ref":"Schedule dictionary","declared_keys":["station","departure_utc"],"time_basis":"departure_utc","units":{"schedule.wind_kt":"knots"}},
    {"source_id":"weather","schema_ref":"stage2_catalog.json","dictionary_ref":"Station dictionary","declared_keys":["station_id","hour_utc"],"time_basis":"hour_utc","units":{"wind_ms":"m/s"}}
  ],
  "nodes": [
    {"node_id":"station_wind","source_id":"weather","table":"hourly","field":"wind_ms","meaning":"Station wind speed","unit":"m/s"},
    {"node_id":"flight_wind","source_id":"flights","table":"schedule","field":"wind_kt","meaning":"Departure wind estimate","unit":"knots"}
  ],
  "edges": [
    {"from":"station_wind","to":"flight_wind","transformation":"Convert m/s to knots and align UTC hours","join_keys":{"station_id":"station","hour_utc":"departure_utc"},"cardinality":"1:n","effective_time":{"from_field":"hour_utc","to_field":"departure_utc"},"documented_basis":"Station dictionary hourly key and schedule UTC convention"}
  ],
  "terms": [
    {"term_id":"departure_wind","node_refs":["station_wind","flight_wind"],"proxy_status":"Station wind represents runway conditions","unit":"knots"}
  ]
}
```

G2F compares stored keys for equality. It does not execute the transformation text. Prepare compatible keys in the approved schema before freezing. Implement the conversion in both reviewed tracks. For example, with the flights database opened as main and the frozen weather database attached read-only as `weather`, this Stage 4 query follows the rc24.1 date rule `CAST(strftime(...) AS INTEGER)`.

```sql
SELECT CAST(strftime('%H', f.departure_utc) AS INTEGER) AS utc_hour,
       f.wind_kt, w.wind_ms * 3600.0 / 1852.0 AS station_knots
FROM schedule AS f
JOIN weather.hourly AS w
  ON w.station_id = f.station AND w.hour_utc = f.departure_utc
```

## Structural check and Stage 2 lock

For an initial real run, supply the actual builder identity, round file and unconditional approval. Keep the round and approval files outside the run until captured.

```sh
python3 -m gates.harness lineage "$run"
python3 -m gates.harness stakeholder "$run" 2 --file round2.md
python3 -m gates.harness identity "$run" --stage 2 --builder-tool "$tool" --builder-model "$model"
python3 -m gates.harness gate "$run" 2
python3 -m gates.harness verify "$run" 2
python3 -m gates.harness lock "$run" 2 --by stakeholder --approval "$(cat approval2.txt)"
```

Stop on failed checks. For a run initialized with `--simulation`, substitute `--by SIMULATED_STAKEHOLDER_LOCK` for the Stakeholder locker. The standalone structural check prints PASS even when lineage is disabled. Confirm the expected files and the Stage 2 receipt.

## Post-lock G2F feasibility

Only with a current Stage 2 lock, run the diagnostic and record feasibility. The diagnostic prints edge, term and overall rulings and exits 1 for any defect. Even when it reports defects, use `feasibility` to record the disposition before deciding whether to reopen.

```sh
python3 -m gates.harness lineage "$run" --post-lock
python3 -m gates.harness feasibility "$run"
```

The slim harness writes `gates/feasibility/stage2.json` or its next numbered sibling, including the `lineage` report. Only a current PASS permits advancement. Return just the term and failure type for REOPEN. The checks cover the following.

- **Actual join integrity and coverage.** Group by key on each side. Check uniqueness on declared singleton sides and flag unexpected many-to-many matches. Missing keys reduce coverage without establishing multiplicity. Score the minimum of distinct-key and row match shares on the referencing side for `n:1` or `1:n`. Otherwise use the larger distinct-key count as denominator and both row shares. Below 50% is a key mismatch, from 50% to below 90% is partial coverage.
- **Units and freshness.** Compare node units with source declarations and available `<field>_unit` or `unit` columns. Different endpoint units require a conversion word (such as `convert` or `conversion`) and both unit names in `transformation`. The words `no`, `not` and `without` invalidate that declaration. Check mapping validity and whether each dated side reaches the combined horizon. A clock with no usable date also flags freshness. Absent an explicit clock, the profiler looks for `date`, `event_date`, `timestamp`, `observed_at` or a sole `*_date` column.
- **Missingness and drift.** NULL, trimmed blanks, NA and N/A (case-insensitive) count as missing. Empty or entirely missing fields are unpopulated. Missingness of at least 10% or an absolute change of at least 20 percentage points between halves of the dated span triggers a defect.

Each term inherits problems throughout its connected component. Clean results are `yes`. Coverage, freshness, missingness and drift alone yield `partly`. Any other lineage defect yields `no`. For a partial term whose meaning still holds, record each accepted `FEASIBILITY_ACCEPT <term_id> <defect_code>` on its own line in a new Stakeholder round, then repeat gate, lock and feasibility. A `no` or a defect on an unassigned edge cannot be waived this way.

**Re-lock when meaning changes.** Changing a term, proxy, reachable node, source declaration, bound column metadata or connecting edge can trigger `LINEAGE_MEANING_CHANGED`. The standalone check compares against the prior lock, so a changed candidate can fail that check until re-lock. Submit the revision through gate 2 for structural validation and a new PASS. Preserve history and capture a fresh round before gating. Obtain a new Stage 2 Stakeholder lock, rerun feasibility and renew affected downstream evidence. A Parent schema skip cannot approve a meaning change.

**Project layout.** Project G2 binds the latest lineage through the framing object's `lineage` reference (`path` and `sha256`). G2F requires current G2 evidence. A partial ruling needs a captured owner decision to proceed or valid conditions covering all affected partial terms with no unassigned defects. A measured condition must name each defect code in its limit. A negative lineage ruling blocks G2F. Keep the project gate and owner-decision process separate from slim feasibility records.

## Stage 4 isolated execution, provenance and replay

After feasibility passes, carry the graph into the reviewed Stage 3 design, fixtures and both independent builds. Complete the [runner contract](hardened_harness.md#stage-4-runner-contract), including the Stage 3 lock, Track B capture, saved outputs and Stage 4 identity. Use a fresh attempt ID for each gate invocation. The Parent runs the lock command after verification.

```sh
python3 -m gates.harness gate "$run" 4 --attempt flights-s4-001
python3 -m gates.harness verify "$run" 4 --attempt flights-s4-001
python3 -m gates.harness lock "$run" 4 --by parent
```

Gate 4 runs each track separately under bubblewrap with traced fixture and live invocations. Inspect `gates/provenance/<attempt_id>/track_a.json` and `track_b.json` alongside the receipt. Keep the singular primary `snapshot`. Only runs with a snapshot map add these manifest fields.

- `snapshots` lists all approved sources sorted by ID, including nested CSV evidence where applicable. Compare expected, before, after and opened hashes, `unchanged` and `used` against the live trace. Unopened files have a null opened hash.
- `used_sources` lists IDs opened live through SQLite or the retained CSV. Both tracks must agree and include every source declared in the bound lineage. Opening the compatibility copy counts for a unique matching snapshot digest when the primary has no separate origin. Prefer explicit frozen paths. An open proves access only.

Use `verify` above to replay the latest PASS against the recorded attempt. It reruns isolated execution in temporary storage and checks the original manifests, evidence and results without writing a new receipt. After the final lock, run `python3 -m gates.harness status "$run"` for the full chain.

## Role duties

- **Designer** writes structural lineage at Stage 2. Declare join keys, direction, units, time basis and proxy rationale. Carry the same conversions, keys and time windows into Stage 3 fixtures and both Stage 4 tracks.
- **Stakeholder** approves the terms and proxy status, decides whether partial limits preserve meaning and re-locks Stage 2 whenever meaning changes.
- **Gate Runner** verifies pre-lock blindness and version history, runs post-lock G2F checks, routes failures and checks Stage 4 provenance and replay for both tracks. Leave locks to the authorized role.
