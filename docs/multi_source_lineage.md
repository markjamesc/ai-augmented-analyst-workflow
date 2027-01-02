# V3 multi-source lineage

## v3.1 checks

Before the first lock of a stage, move an obsolete draft with `python3 -m gates.harness supersede "$run" --stage 2 --file lineage_v2.json --reason "Missing terms"`. Use the corresponding stage number and bare filename for other drafts. Save the successor first, here `lineage_v3.json`. The command refuses to archive the newest draft while an older one remains, because the older one would come back into force. The command saves the original filename, SHA-256, timestamp and reason in `stage2/history/index.json`. The latest active file wins. Stage 2 also marks the lineage revision and its predecessors retired. Run the same command to move a revision that `lineage --supersede` already marked. Broken drafts lose their structural check but remain subject to leak scans. Archived files follow the scan rules of their active family. An archived PARAM keeps its value only when the brief or a recorded round states it, and never authorizes current text. Never put readings in a reason. For locked artifacts follow the re-entry procedure.

After the Stage 2 lock run feasibility before design. More than 50% missing readings overall or in any eligible analysis period triggers `field_majority_missing`. Exactly 50% still faces ordinary completeness checks. Switch the source or drop that part and relock. An acceptance cannot waive this defect. The period test needs a column named for its grain, such as `month`, `quarter`, `season`, `year`, `bucket` or `period`, or a lineage `time_basis`. Feasibility and lineage both test the declared `time_basis` first. They use the named column only when no `time_basis` is declared for that table or its values do not repeat. The test runs only when the column averages at least two rows per value, and it ignores rows without a period. It also skips a period that holds a single row or less than 5% of the average period's rows, because a few rows can spill past the edge of the analysis, such as a flight that lands after the last month. Gaps in those rows still count in the overall test. Dates and timestamps record when a reading was taken, so they never count as periods unless declared. An edge's `effective_time` field dates its readings and declares no period. Without a period column only the overall test applies. Before locking Stage 2, name the analysis period in `stage2/stage2_question.md` and declare that column as the source's `time_basis` in Stage 2 lineage, before feasibility runs. Repeat the same period in the Stage 3 design. If the available column records individual dates or timestamps, prepare a grouped period column, such as `year` or `year_month`, before freezing the data, unless that exact date grain is the intended analysis period. With no period column, feasibility checks only overall missingness.

When lineage names two sources, include a line in the Stage 5 conclusion beginning `Second source changed the answer`, `Second source confirmed it` or `Second source added nothing`. Explain which evidence made the difference.

With more than two sources, every source after the first one in the lineage `sources` list needs its own line in the conclusion. Name the source by its `source_id`, or count in the order of that list, up to `Tenth source`. Then write `changed the answer`, `confirmed it` or `added nothing`. The line may go on to explain the evidence. A leading Markdown bullet and backticks around the ID are fine. Letter case matters only where two IDs differ in nothing else. Gate 5 lists the sources without a line. For the sources flights, weather and airports, both of these are complete.

```text
Source weather changed the answer. Wind explains the late departures.
Source airports added nothing.
```

```text
Second source changed the answer. Wind explains the late departures.
Third source added nothing.
```

Stage 3 plans name a table without its source. For a model's `split.source_table`, the assignment table of an `already_run` experiment and a decomposition dimension's `source`, `mode-check` looks in the approved source that holds the table with the declared columns, and prints which file it read. Gate 4 finds the assignment table in the same way. If several sources hold such a table, the one that a lineage node names for that table counts, then the primary. If that leaves several sources without the primary, the check stops and lists them.

The Analyst sign-off brief hashes every approved source, including original CSVs, and names a changed one. It also flags a reviewer trace that opened any of them.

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

- Each named source becomes read-only `input/sources/<id>.sqlite` (mode 0444). A UTF-8 CSV also retains `input/sources/<id>.csv` at 0444. Its header supplies nonblank column names for a table named after the ID, with all columns imported as TEXT. Blank lines after the last record are ignored. A blank line between records, or a line without one value per header column, stops the import and names the line, because it can mark a damaged export.
- Without `--db`, the first frozen SQLite file is copied to `input/data.sqlite` for compatibility. With both flags, `--db` supplies that file and reserves the ID `data`. Use `data` in place of `flights` in the mixed case.
- `run_start.json` retains `inputs` hashes for the brief and primary database. With named sources, `snapshots.schema` is `v3/snapshots/1` and `snapshots.sources` maps IDs to `format` (sqlite or csv), `path` and `sha256` for the SQLite snapshot. CSV entries add `csv` with the original frozen copy's `path` and `sha256`. Keep all copies intact, including unused sources. Symlinks, changed hashes or changed permissions invalidate the evidence.

## Stage 2 pre-lock boundary

After Stage 1 lock, generate the structural catalog. Use only schema metadata, the approved brief and documented definitions. Keep live statistics, observed cardinality, match rates, coverage, missingness, drift and data examples out of framing, approvals and every lineage revision. A declared relationship comes from a dictionary or constraint. Testing it against rows waits until after lock.

```sh
python3 -m gates.harness catalog "$run"
```

Read `stage2/stage2_catalog.json` for tables, views, columns, foreign keys and indexes. Named snapshots add a catalog per ID under `sources`. The catalog omits raw DDL and clears column defaults. A view that SQLite cannot read, for example over a dropped table, is listed as `unreadable` without columns. It stops nothing until something uses it. A lineage node on it, or a question or decision that names it in backticks or as `view.field`, is refused before the lock. Prepare the question and lineage before seeking approval.

## Schema for `stage2/lineage.json`

The root object has exactly four arrays. Only `edges` may be empty. Records are closed to extra fields. Use unique IDs within each of sources, nodes and terms. Descriptive fields are nonblank structural strings subject to leakage and quantity checks. Use exact catalog names for columns, tables and views.

| Array | Required fields | Optional fields |
| --- | --- | --- |
| `sources` | `source_id`, `schema_ref`, `dictionary_ref`, `declared_keys` | `path`, `snapshot_path`, `format`, `sha256`, `version`, `time_basis`, `units` |
| `nodes` | `node_id`, `source_id`, `table`, `field`, `meaning`, `unit` | `filter`, `blank_means` with `reported_with` |
| `edges` | `from`, `to`, `transformation`, `join_keys`, `cardinality`, `effective_time`, `documented_basis` | None |
| `terms` | `term_id`, `node_refs`, `proxy_status` | `meaning`, `unit` |

**Sources.** With a snapshot map, each source ID must be approved. A single flat catalog can use logical IDs for the same database. Cite the schema and dictionary in text. An existing Stage 2 catalog or profile filename or run-relative path is recognized as a schema reference. `declared_keys` is a list of column names, possibly empty. `time_basis` names a clock column present in every node table for that source. `units` maps column names or `table.column` to unit strings, with qualified names taking precedence.

If supplied, `snapshot_path` and `sha256` match the frozen SQLite file, `format` matches the approved format and `path` matches the frozen CSV for CSV inputs or the SQLite file otherwise. Source `version` must stringify to digits with optional leading `v` and optional dot-separated numeric components.

**Nodes and terms.** Bind each node to a declared source and a field in a table or view. State what it measures in `meaning` and name its `unit`. Each term has a nonempty list of existing node IDs in `node_refs`. References spanning distinct source/table pairs must be connected through edges in either direction. Same-relation references need no edge. For example, a term can name the two area codes connected by an edge and the daily count from the same table as the second code. Include the edge endpoints in the term so that the join checks apply to it. An edge between two fields of the same record is allowed. Such a same-record edge joins two nodes of one source and table on exactly that source's `declared_keys`, each matched to itself. It reads two fields and converts nothing, so the endpoints may have different units. Describe direct measurement or the proxy in `proxy_status` (free text). A term's optional unit is checked after lock against the last referenced node.

**Unit names.** Copy the unit from the dictionary. The pre-lock scan accepts exponents such as `ug/m3` or `m s-1`, rate bases such as `deaths per 100,000`, and spelled scales that make up the whole unit, such as `tenths of millimeters`, `thousands of USD`, `USD per quarter` or `quarter`. A `transformation` or `meaning` may repeat a unit declared in the same file. Any other number is scanned as before. Phrases such as `a quarter`, `quarter late` or `thousands of flights` are still refused.

**One column with several units.** In a long table, one column can hold rain in mm and wind in knots. Give each kind its own `Across rows where` line in the question. If the question reads only one kind, its node needs nothing more. If it reads several, give each its own node and repeat the condition in that node's `filter`, for example `"filter":"metric = 'rain'"`. The unit check then uses only those rows. A `filter` that repeats no condition of that field changes nothing, and missing values are still checked on every line that names the field. If the scan refuses the condition text, bind the node to a view of those rows.

**Blanks that mean absent.** Some fields are blank by design when there is nothing to report, such as a present-weather code in fair weather, and no other column selects those rows. When the dictionary says so, add both optional fields to the node. In `blank_means`, state in structural words what a blank means. In `reported_with`, name another column of the same table that is filled whenever the report arrived.

```text
{"node_id":"sky","source_id":"weather","table":"hourly","field":"weather_code","meaning":"Present weather","unit":"code","blank_means":"No weather to report","reported_with":"visibility"}
```

- A blank then counts as missing only on rows where the `reported_with` column is blank too. Feasibility and lineage both follow this rule, for that field in that table only. Every other field counts its blanks as before.
- A lost report still counts, because it leaves both columns blank. A field that is never filled is still unpopulated. Drift still counts every blank, and a field that is never filled in one half of its dated span, or in one labelled period, adds `LINEAGE_DRIFT`. The Stakeholder must then accept that limit or reopen.
- `reported_with` must be a reading. The structural check refuses a declared key, a `time_basis`, a join or effective-time field, a condition field of the question and a field with its own `blank_means`, because these can be filled when the reading is lost. It cannot recognize every fixed label, such as a station name, so pick a reading taken by the same report.
- Every node on the same field needs the same declaration. Changing it changes the meaning and needs a new Stage 2 lock. The feasibility record lists the column under `blanks_reported_with`.
- Never declare it to clear a flag. If the dictionary does not say what a blank means, the blank is missing.

**Edges.** Point `from` and `to` at node IDs. Describe the operation in `transformation` and cite the authority for it in `documented_basis`. Declare `cardinality` in that direction as `1:1`, `1:n`, `n:1`, `n:n` or `m:n`, case-insensitive.

- `join_keys` is nonempty. Use a mapping of left to right column names, a single pair object with keys `from` and `to` or `left` and `right`, or a list of same-name strings, two-element arrays or pair objects. Each column must exist on its side.
- `effective_time` accepts `{}`, `null` or `""` for no override. An object may name a shared `field` on both sides or side-specific `from_field` and `to_field` columns. Side-specific fields take precedence. The only date keys are `start`, `end`, `valid_from`, `valid_to`, `window_start`, `window_end` and `as_of`, each a canonical `YYYY-MM-DD` string. The first four constrain mapping validity. Window dates and the as-of date contribute to the assessed time span. These checks do not filter the join. Validity covers every row of the referencing side, but only the rows of a lookup table (the `1` side of `n:1` or `1:n`) whose keys the other side uses, so older history that nothing matches does not expire the mapping.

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
- **Units and freshness.** Compare node units with source declarations and available `<field>_unit` or `unit` columns. The column is read on the rows of the field's `Across rows where` lines, as for missingness, or over the whole table without one. A blank unit is ignored where the reading is blank too. Beside a reading, an empty text or NA in the unit column is a mismatch, because the reading could be on another scale. SQL NULL there states nothing and is skipped. Letter case is ignored in words, so `Minutes` equals `minutes`. It counts in symbols where it changes the meaning, such as `mW` and `MW`, `mm` and `MM` or `Mb` and `MB`. Different endpoint units require a conversion word (such as `convert` or `conversion`) and both unit names in `transformation`. The words `no`, `not` and `without` invalidate that declaration. Only same-record edges, as defined under [nodes and terms](#schema-for-stage2lineagejson), skip this endpoint comparison. Edges between sources, between tables or on any other keys still need the conversion. The node checks above and the term unit check always apply. Check mapping validity and whether each dated side reaches the combined horizon. Tolerance: a side may end one day before the horizon, because an overnight record can end the day after its counterpart. A timestamp counts on the date as written, whatever its UTC offset. For a daily join on local wall-clock timestamps, prepare the same local date on both sides before freezing. The integer key `CAST(strftime('%Y%m%d', local_timestamp) AS INTEGER)` works for timestamps already expressed in local time without an offset. SQLite applies explicit offsets before formatting, so convert offset-bearing values to the required local clock first. A year, month or quarter value such as `2026`, `2026-06`, `202606` or `2026-Q2` covers its whole span, so it is late or expired only when no day in it would fit. In a column named for years or months, such as `year` or `year_month`, a stray number such as 0 or 9999 is ignored. In any other column it means that the numbers are not dates, because times such as 1630 look like years. Season labels, month numbers and hours carry no calendar date and are not checked for freshness. Any other clock with no usable date flags freshness, and so does an empty one. Absent an explicit clock, the profiler looks for `date`, `event_date`, `timestamp`, `observed_at` or a sole `*_date` column.
- **Missingness and drift.** NULL, trimmed blanks, NA and N/A (case-insensitive) count as missing. Empty or entirely missing fields are unpopulated. Missingness of at least 10% or an absolute change of at least 20 percentage points between halves of the dated span triggers a defect. Months written as numbers, such as `202612` and `202701`, are one step apart. These checks and the majority test use the same rows as feasibility. A field on an `Across rows where` line of the Stage 2 question is checked within those rows, so a code filled only for cancelled trips is not missing elsewhere. A field on several such lines is checked on each. A field also named for all rows, or on no such line, is checked over the whole table. A name written as `table.field` concerns that table alone. An empty population counts as unpopulated. Freshness still uses the whole table's dates and join coverage still counts blank keys. When a join key is blank outside a subset, bind its node to a view of that subset.

Each term inherits problems throughout its connected component. Clean results are `yes`. Coverage, freshness, missingness and drift alone yield `partly`. Any other lineage defect yields `no`. For a partial term whose meaning still holds, record each accepted `FEASIBILITY_ACCEPT <term_id> <defect_code>` on its own line in a new Stakeholder round, then repeat gate, lock and feasibility. A `no` or a defect on an unassigned edge cannot be waived this way.

**Re-lock when meaning changes.** Changing a term, proxy, reachable node, source declaration, bound column metadata or connecting edge can trigger `LINEAGE_MEANING_CHANGED`. The standalone check compares against the prior lock, so a changed candidate can fail that check until re-lock. Submit the revision through gate 2 for structural validation and a new PASS. Preserve history and capture a fresh round before gating. Obtain a new Stage 2 Stakeholder lock, rerun feasibility and renew affected downstream evidence. A Parent schema skip cannot approve a meaning change.

**Project layout.** Project G2 binds the latest lineage through the framing object's `lineage` reference (`path` and `sha256`). G2F requires current G2 evidence. A partial ruling needs an existing captured decision to proceed or valid conditions covering all affected partial terms with no unassigned defects. A measured condition must name each defect code in its limit. A negative lineage ruling blocks G2F. If the record is insufficient, reframe and relock. Keep project evidence separate from slim feasibility records.

## Release replay

Before releasing a new workflow version, replay at least one old real run on it. This check is required, because synthetic plumbing cannot show how a changed rule treats real blanks, keys and units.

```sh
python3 -m gates.harness plumbing
python3 -m gates.harness replay "$old_run"
```

The run must be locked through Stage 2. Replay copies its start record, inputs, logs, gate records, stage directories and outcomes to a new directory under `/tmp`, and deletes the copy at the end. On the copy the current code checks the receipt history of all stages and the Stage 1 and Stage 2 locks, repeats the Stage 1 and Stage 2 gate checks, and runs the catalog, structural lineage, post-lock lineage and feasibility. It opens sources read-only and creates no receipt or lock. It hashes the original before and after and stops with an error if anything changed. It refuses any path containing `sealed`, in any case, as typed, as resolved or inside the run, and any symlink inside the run. The path as typed is judged before anything resolves it, and the copy is checked again for both.

If the run has locked Stages 3, 4 or 5, replay checks each of them on the same copy.

- **Every stage** rechecks the recorded lock, every lock version and the review identity. Stages 3 and 4 also repeat the leak scan. The `technical lock` row covers the Parent's locks of Stages 3 and 4, and the `sign-off lock` row covers Stage 5.
- **Stage 3** repeats the design, fragility, sensitivity and review checks. It confirms that the saved feasibility record passed for the current Stage 2 lock. The Stage 2 rows judge what feasibility finds today.
- **Stage 4** reruns both isolated tracks in temporary storage and compares their outputs with the recorded manifests and receipt. This can take as long as the original gate, and `HARNESS_TRACK_TIMEOUT` applies. If this machine lacks the sandbox or an interpreter, the row says `recorded evidence only`. It then checks the delivered sources against the reviewed design, the recorded outputs, the saved actions against the locked rule and the generated adversarial cases. If the outputs match under a newer interpreter or library, the row passes and names what changed.
- **Stage 5** repeats the disclosures, independent sweeps, holds and limits, fragility, structured holds, critique and hold registration.
- **`analysis mode`** covers a declared mode such as `root_cause` in the design, the recomputed Stage 4 outcome and the Stage 5 claims.

The table shows PASS, REOPEN or FAIL with the flag codes for each check. A code marked `(accepted)` is a partial limit the Stakeholder accepted for that lock. A stage without a lock shows `not present`, or `not locked` if it has drafts or a gate receipt. A row that a newer version introduced shows `n/a`. None of these three is a failure. Exit status is 0 when no row fails, 1 for any REOPEN or FAIL, and 2 when replay refuses the run. Compare the table with the run's recorded result and explain every difference in the release notes.

When the old run predates newer rules, a pre-release replay of its five stages is expected to show only failures that those rules cause. Any other failure must be explained before the release, because it points to a wrong check, a fault in replay or damaged evidence. The rules of v3.1.0 cause none in an earlier run, because they follow the recorded version. They include required movement ranges, side metrics, the line on the second source, a hold or the reason for none, and keeping the current policy and watching. A later change without such a version test can still fail an older run.

The lock must name the latest receipt of its stage, so a later failed gate shows as FAIL. A missing or altered attempt record, a broken receipt chain or a file overwritten after a gate, in any stage, also fails every recorded lock. Only the run's identity is judged differently from a live run. Receipts must carry the runner digests, and Stage 4 manifests the workflow version, that the run recorded at its start instead of the current ones. Rules tied to a workflow version follow the version the run recorded, so use a run from v3.1.0 or later to exercise `field_majority_missing`, required ranges and the independent sweeps.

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

- **Designer** writes structural lineage at Stage 2. Declare join keys, direction, units, time basis, proxy rationale and any documented blank that means absent. Carry the same conversions, keys and time windows into Stage 3 fixtures and both Stage 4 tracks.
- **Stakeholder** approves the terms and proxy status, decides whether partial limits preserve meaning and re-locks Stage 2 whenever meaning changes.
- **Gate Runner** verifies pre-lock blindness and version history, runs post-lock G2F checks, routes failures and checks Stage 4 provenance and replay for both tracks. Leave locks to the authorized role.
