# Hardened harness for the slimmed workflow

Contact the owner only after Gate 5 passes, for `signed off`. Take business questions to the Stakeholder. The Parent locks Stages 3 and 4. In simulation, use a simulated reply for the final sign-off.

Use this adapter for the five-stage case layout. It keeps the roles, grounding judgments and single review rounds in [stages.md](stages.md). It checks evidence and file contracts. The heavy project gates under `artifacts/` have a separate contract.

For joins within a database or across frozen inputs, see [Multi-source lineage](multi_source_lineage.md) for setup, Stage 2 checks and Stage 4 replay.

Run from the workflow checkout on Linux with Python 3.10+, Rscript, bubblewrap and strace. Use one run directory per case. The Gate Runner runs checks and never locks. Keep the database with the Database Connector and share only authorized packets.

Use the [Stage 1 advisor procedure](stage1_advisor.md) to draft the brief before init. The Stakeholder asks in plain words. For a decision, the Lead Designer drafts the brief from the request and dictionary (names and meanings only). The Parent handles simple factual questions without starting a run. Use the [filtered view](#optional-commitment-ledger) for historical proposals only.

```sh
export PATH="/path/to/R/bin:$PATH"
harness() { PYTHONDONTWRITEBYTECODE=1 python3 -B -m gates.harness "$@"; }
run="$PWD/run-c01"
python3 -B -m gates.version_check
harness init "$run" --case-id c01 --brief /path/brief.md --db /path/data.sqlite
harness timing "$run" framing_started
# Draft the business rule with SIDE_METRIC lines.
harness mode-check "$run"
# Save one round (offer, executive reply and latest four-line recap).
harness stakeholder "$run" 1 --file /path/round.md
harness identity "$run" --stage 1 --builder-tool "$tool" --builder-model "$model"
harness gate "$run" 1 --attempt c01-s1-001
harness verify "$run" 1 --attempt c01-s1-001
harness lock "$run" 1 --by stakeholder --approval "I lock the agreed decision and question."
harness catalog "$run"
# Add stage2/stage2_question.md and any required lineage.
# For joined sources run harness lineage "$run" before the round.
harness stakeholder "$run" 2 --file /path/round2.md
harness identity "$run" --stage 2 --builder-tool "$tool" --builder-model "$model"
harness gate "$run" 2
harness lock "$run" 2 --by stakeholder --approval "I lock this framing."
# For joined sources run harness lineage "$run" --post-lock here.
harness feasibility "$run"
# On REOPEN follow the re-entry guide and repeat the affected locks before design.
# Prepare the design, fixtures, adversarial coverage and ranges before review.
harness sensitivity "$run"  # required for declared ranges
# For a declared mode run harness mode-check "$run" now.
# Capture the independent design review with the review template.
harness identity "$run" --stage 3 --builder-tool "$tool" --builder-model "$model"
harness gate "$run" 3
harness lock "$run" 3 --by parent
# Deliver both tracks, their live outputs, runners.json and the traced Track B capture.
harness identity "$run" --stage 4 --builder-tool "$tool" --builder-model "$model"
harness gate "$run" 4
harness lock "$run" 4 --by parent
harness fragility "$run"
# Prepare both independent sweeps, conclusion, submission and holds.
harness holds "$run"
# Capture the existing blind critique over all current subjects.
harness identity "$run" --stage 5 --builder-tool "$tool" --builder-model "$model"
harness gate "$run" 5
# After gate 5 passes, send the summary and capture the Analyst's reply.
harness signoff "$run" --file /path/analyst-reply.txt
harness lock "$run" 5 --by stakeholder --approval "I lock this finish package."
harness status "$run"
```

Init requires an empty or new directory and a passing `python3 -m gates.version_check`. It records the report, branch, commit, clock and input hashes in `run_start.json`. It byte-copies `input/brief.md` and `input/data.sqlite` read-only. It creates `stage1/` through `stage5/`, `gates/attempts/`, `logs/reviews/`, `logs/stakeholder/` and an append-only-by-convention `timings.log` with local timestamps and epoch seconds. Verify, status, exec-brief and signoff-brief are read-only. A practice `dry-run` writes its verdict outside the run and logs each call. Sensitivity writes only its versioned report. Other commands log an event. The gate checks that the two initial timing events survive. Supply a consistent, closed snapshot. Init refuses a SQLite file with rows still in its `-wal` file. A snapshot left in WAL mode is accepted, but a plain read-only open leaves `-shm` and `-wal` files in `input/`. Run `PRAGMA journal_mode=DELETE` on the source first, or open the snapshot with `immutable=1`. Sidecars, symlinks and leftover .tmp files fail the gate.

**Real runs are the default.**

For a live run, use a Stakeholder other than the owner. If none is available, stop before intake. Only contact the owner for `signed off` after Gate 5 passes.

Use the Stakeholder's exact unconditional words for each approval. The Analyst reply file contains `signed off`. The sign-off binds the current Stage 5 PASS. A new PASS needs a new sign-off.

For the final Stage 1 and Stage 2 prompts in [the channel where locks are approved](orchestration_templates.md#confirmations-in-the-approval-channel), send the summary and explanations in earlier messages. Check the agreed decision or question against the current artifact yourself. The harness checks the exchange and locks the file on disk without comparing the two texts. The prompt may span multiple sentences or lines. Start the immediate reply on a new line and pass the whole exchange as one `--approval` argument. In real and simulation modes, either prompt accepts “Yes”, “Yes, I confirm it.”, “I confirm”, “Confirmed”, “Yes, confirmed”, “That's right”, “Yes. I confirm.”, “Yes. I confirm it.”, “Yep, confirmed”, “Yep”, “Correct” or “Approved”. A question, condition, negation or ambiguous reply requires a fresh confirmation.

Save each exact exchange in a plain text file outside the run. For example, put these lines in `stage1.txt` and the corresponding Stage 2 exchange in `stage2.txt`.

```text
Parent: Here's the decision: Keep the $40 limit. Do you confirm it?
Stakeholder: Yes, I confirm it.
```

Run each command after its stage passes. Quoted command substitution preserves dollar amounts, apostrophes and internal line breaks. The shell removes trailing newlines.

```sh
harness lock "$run" 1 --by stakeholder --approval "$(cat stage1.txt)"
harness lock "$run" 2 --by stakeholder --approval "$(cat stage2.txt)"
```

A direct “Yes” still confirms the latest Stage 1 recap. An unpaired yes cannot lock Stage 2 or 5. Existing real-run pairs such as `Parent: Lock it? yes/no` followed by `Stakeholder: Yes!` remain valid. A named stage must be current.

Post the Stage 5 Analyst sign-off request in the owner's approval channel. Capture the owner's `signed off` there. The confirmations above cannot replace that reply. The separate Stage 5 Stakeholder lock still requires prior Analyst sign-off.

**Test runs only.** Add `--simulation` to init in a fresh directory. This sets `simulation_mode` in `run_start.json` once. Omission means false. Editing the start record invalidates the run. For Stages 1, 2 and 5 use the simulated locker as below. Locks and gate reports carry `"mode": "SIMULATED"`. The Parent commands and Analyst sign-off stay the same.

```sh
harness init "$test_run" --simulation --case-id c01 --brief /path/brief.md --db /path/data.sqlite
# After the Stage 1 PASS
harness lock "$test_run" 1 --by SIMULATED_STAKEHOLDER_LOCK --approval "I lock this decision."
```

## Stage 1 round record

Follow the [advisor procedure](stage1_advisor.md#round-record) in `logs/stakeholder/stage1.md`. Offer one recommended frame and at most one alternative. Use a sourced `[PROPOSED from BRIEF]`, `[PROPOSED from INDEX: <case>]`, `[PROPOSED from LEDGER: <id> <date>]` or `[PROPOSED from SOURCE: <citation>]` tag for each suggested number. Record the executive’s own words after `[STAKEHOLDER]` or `Choice A:`. Then post these four contiguous lines.

```text
Frame: A — Review expansion.
Numbers: 8% limit
Exclusions: Canada
Confirm to lock: Does this match what you want to lock?
```

Separate values and scope items with semicolons. Use `None` for each empty list. Numbers in the frame also count as confirmed values. After a correction, append the reply and a complete replacement recap in the same round. Record the latest frame, active values and scope exclusions in the decision. Declare supplied values on whole `PARAM <name> <value>` lines. The gate checks traceability and parity before lock and on replay. Get a separate clean confirmation. A changed value, condition or delayed lock requires another recap and confirmation.

The action ban applies to frame points and the recap frame. It never applies to the Stakeholder’s decision text, choice or lock quote. Frame points may ask whether or if someone should or ought to act, as in “Decide whether Memphis ought to add a shift.” The whether or if must come earlier in the same clause; a comma, period, semicolon, colon, question mark or exclamation mark ends a clause. Negated modals such as “shouldn’t” and “ought not” count as advice, and “recommend”, “advise” and “suggest” are refused even inside a question. The phrase list is a heuristic. The Stage 5 critique and the review checklist still enforce “recommend a frame, never an action.”

## Evidence and repairs

Repeat gate, verify and lock for each stage. Stop on any nonzero exit. Gate returns 0 for PASS, 1 for FAIL, 2 for TOOL_ERROR or a refused invocation. Verify optionally checks the requested attempt ID. Verify, lock, downstream gates and status rerun the workflow check and validate the evidence chain. They replay each required stage’s latest PASS against its recorded paths, hashes and mtimes, including the Stage 4 executions. Changed inputs, failed checks or exceptions prevent advancement. Superseded attempts retain structural, digest and chain checks without replay. Replay writes no receipts, locks or timing events. The Parent locks 3 and 4 after checks pass (`--by parent`). With `simulation_mode` on, the Stakeholder bot issues `SIMULATED_STAKEHOLDER_LOCK` at Stages 1, 2 and 5. With it off, only a real human can give Stakeholder approval. An earlier run may hold a Stage 2 schema skip with a Parent lock. New runs use the Stakeholder lock. Obtain Analyst sign-off before sending Stage 5 to the Stakeholder. Never infer a lock from general feedback. After locking Stage 5 run `harness status "$run"` for missing housekeeping and chain errors.

Each gate reruns the workflow check and writes a 0444 `gates/stageN_gate.json` with case, stage, version, attempt id, emitter, runner digests, workflow identity, version report, local and nanosecond times, checks, verdict and input paths, hashes and mtimes. The 0444 `gates/attempts/ID.json` binds the result, time and receipt digest. Subsequent receipts use `_v2`, `_v3`, etc. and reference the previous receipt by path and hash. IDs are unique across stages. The latest attempt controls advancement, including failed retries. Each `stageN/lock.json` records the locker, kind, approval, time, artifacts and receipt reference. The matching read-only `gates/stageN_lock.json` registers the lock path and digest. Prior stages need verified current passes and subsequent locks.

Keep every gated file, including failed versions. Repair by adding a sibling such as `stage3_design_v2.md`. Use the highest numeric suffix for each family and avoid ties across aliases. Reissue the review for changed subjects, rerun the gate and lock the new evidence as `lock_v2.json`. Recheck downstream stages. History checks include all earlier attempts. Deleting or overwriting recorded evidence breaks the chain. Keep transient files outside the run.

If gate 1 flags a missing parameter declaration, keep the original prose. Cite the brief or Stakeholder statement and add the supplied value to a new decision version on a whole line such as `PARAM threshold 90%`. Rerun gate 1 and obtain the Stakeholder’s lock before proceeding. If Stage 1 was already locked, this creates `lock_v2.json`. Rerun gate 2 and renew any downstream locks.

## Executive and Analyst views

Use `harness exec-brief "$run" --stage 1` for the current recap. Keep citations and parameter declarations in the audit files. At Stage 2, use the exchange above for a material surprise. Put `Surprise:`, `Impact:` and `Handling:` on separate lines in the log for `--stage 2`, then capture the reply. When the schema matches, keep the recap short and obtain the Stage 2 Stakeholder lock as above. Earlier records may contain `STAGE2_CHECK: no_surprise_skip` and a technical lock. Declare dependencies as `Required tables: orders` and `Required fields: orders.price, customer_id` in Stage 1. A missing dependency or structural surprise in Stage 2 notes requires the Stakeholder path. Review field meaning manually.

After gate 5, show the Analyst `harness signoff-brief "$run"`. It covers gates, locks, the live hash of every approved input, retries, parity, trace warnings and critique notes before the decision. It summarizes recorded evidence and cannot prove independence. Capture `signed off` with the signoff command before sharing `harness exec-brief "$run" --stage 5`. Keep the full conclusion as the audit appendix. The gate checks Stage 1 Holds or Operational Holds bullets and `HOLD:` lines against the conclusion and submission, and requires a limits disclosure for substantive conclusions or explicit holds or causal design. Check the meaning of each restatement during critique.

The Stage 5 brief leads with the reviewed recommendation. Start the submission's optional `recommendation` field with one plain instruction, for example `"recommendation": "Shift volume now toward carriers X and Y (Option A)."`. Open it with the option's full locked name, including any qualifier such as “Now” or “Only”. Then say where the action applies with a word such as `to`, `toward`, `in` or `at`, and end with the option in parentheses when it has a letter. The brief shows only that sentence. It declines the field when the text names another action, or contains a second verb in that sentence, a question or wording that reverses, delays or qualifies the action. If the locked option sets its own timing, the sentence cannot add another date or period. The check ties the sentence to the action. It cannot check the details that follow, so read them during critique. Otherwise the brief uses the chosen option's line from the Options section of the locked Stage 1 decision, such as `| Option A — Shift Volume Now | Act | Move share toward the most reliable carriers. |`. A descriptive `Operational Action:` line in the conclusion is shown as written. If none of these apply, the brief shows only the action label.

Every limit in the conclusion's limits section is carried in full. Fragility findings are grouped so shared wording appears once. A finding is left out only when one whole sentence in a limits item that mentions fragility gives the same change and the same outcome in one of these forms. Anything else keeps the generated line. Gaps between inputs, findings about a whole numeric range, post hoc findings and withdrawals always appear. The full record stays in `stage5/fragility.json`.

| Finding | Sentence that states it |
|---|---|
| Condition named in the rule | If shift found were failed instead of met, the rule would select Option B. |
| Declared basis “Whether any carrier is clearly stronger” | If no carrier had been clearly stronger, it would have chosen Option B. |
| Condition named `evidence_available` | If usable evidence had been missing, the rule would have chosen Option C. |
| No change of action | If no route were clearly weak, it would still choose Option A. |
| Numeric change | A rate lower by 0.2 points would select Option C. |
| Joint change when neither change matters alone | Lowering rate by 0.4 and volume by 4 would select Option C. |

Category sentences count only when one alternative to the saved value was tested. The direction, size and action must match the record exactly. A qualifier in the declared basis, such as “northern” in “Whether any northern route is clearly weak”, must also appear in the sentence.

## Stage 2 catalog and disclosure checks

The Connector runs catalog. Share only `stage2/stage2_catalog.json` and the authorized brief or framing packet. The SQLite connection uses immutable read-only mode and query_only. It reads sqlite_master names, types, owning tables and CREATE text, table_xinfo, foreign keys, index lists and index_info, with byte hashes before and after. The shared catalog omits CREATE text and redacts column defaults. Virtual tables are unsupported. A view that SQLite cannot read is listed as `unreadable` without columns and is refused only when used. A profile named `stage2_profile.json` must have the same structure and content as the generated catalog. No other profile fields or statistics are allowed. The question may also be named `stage2_framing.md`.

Some fields are filled in only for some rows, such as an arrival delay on completed flights. Declare those rows in the Stage 2 question so the post-lock feasibility check scores each field where it should be present. Put field names in backticks. Once the question marks any field, an unmarked ordinary word in its prose, such as remarks, does not request a check on a column of that name. Names such as `delay_min` or `ArrDelay` count with or without backticks, and so does a plain name that stands alone in a list of fields. A question without any marked field is read as before, so every matching word counts.


```text
- Across all rows: `Cancelled`, `Diverted`
- Across rows where `Cancelled` = 0 and `Diverted` = 0: `ArrDelay`
- Across rows where `Cancelled` = 0 and `Diverted` = 0 and `ArrDelay` >= 15: `CarrierDelay`, `WeatherDelay`
- Across rows where `Cancelled` = 1: `CancellationCode`
```

A condition joins `field operator value` terms with `and`. Use `=`, `!=`, `<`, `<=`, `>` or `>=` with a number, or `=` and `!=` with a quoted code such as `'B'`. The harness reads it as data and never runs it as SQL. Functions, `or` and comparisons between fields are refused. Use separate lines for alternatives. Numbers other than zero and one must come from the brief or a Stage 1 PARAM, including numbers in quotes. A field cannot select its own rows. Each condition field needs its own check over all rows, or on another of these lines whose conditions are repeated, as `ArrDelay` is above. Condition fields and checked fields must share a table. Write `table.field` when tables share a field name. That form checks the field in that table alone. A dot inside a column name such as `Sepal.Length`, or a hyphen in a source ID, needs no change. A bare name on an `Across all rows` line means every table and view that has the field, unless Stage 1 names its table. On a condition line, also inside the condition, it means the tables that have both the condition fields and a checked field. In prose it adds a check only when nothing else in the question or Stage 1 settles its table. A bare Stage 1 field stays checked in every table until the question names its table. Coverage is tracked for each table separately, so a Stage 1 field in one table never stands in for the same name in another. The check adds any condition field that lacks its own. Blank or unreadable condition values select no row. A decimal such as 0.1 matches the same value in a REAL or a TEXT column. Take codes from the data dictionary, never from observed data.

Gate 2 checks these lines against the schema alone and reads no rows. After the lock, the same one-in-ten missingness limit applies within the declared rows. An empty set of rows returns `field_unpopulated`. Output still contains only the term and reason code. Existing `Across all rows:` and `Across eligible rows:` lines keep their meaning. The second form leaves its fields unscored, so prefer a condition.

| Signal | Recovery |
|---|---|
| FEASIBILITY_CONDITION_INVALID | Correct the condition or the field list in a numbered Stage 2 question. |
| FEASIBILITY_VIEW_UNREADABLE | Read the underlying table instead, or repair the view in the source and start a new run. |
| FEASIBILITY_CONDITION_UNSOURCED | Cite the number in the brief or a Stage 1 PARAM, or remove it. |

Run the restricted coverage and missingness checks only after the Stage 2 lock. Leave outcome distributions and samples until Stage 4. Gate 1 scans Stage 1 artifacts and logs, including side notes. Gate 2 adds Stage 2, where JSON profiles must match the catalog. Gate 3 adds Stage 3 prose, including reviews, and gate 4 repeats the scan before running either track. The scanner reads current Markdown and the latest plausible ranges declaration. Other JSON versions remain subject to their existing checks. Capture evidence, fixture packets and Stage 3 code are separate from prose. Every lock must have the exact harness schema and refer to a matching PASS. Approval text is scanned. Planted locks and extra fields fail.

The harness allows conversational dates such as March 14 and small counts such as three months in Stage 1 replies and recaps. Choice phrases such as “that one” also work in approvals. Keep superseded values in the round history and declare only current parameters. Row counts and count tables remain subject to the statistic check. The scan recognizes model IDs, release versions and equivalent formatting of approved numeric parameters. It rejects other digit-bearing tokens and common English number words unless they appear in the brief, the regenerated catalog or a current Stage 1 parameter value. It treats percentages, grouped numbers, dates, month-year pairs and ranges as units. It also flags count-table headings and row counts, including incidental schema numbers. Keep the spelling of quantities from the brief. If it says `5 reports`, use `5 reports` throughout the design. Include numeric service names such as `311` in the confirmed frame when they appear in the decision. Avoid numbered headings and lists. For a rule parameter supplied by the brief or Stakeholder use a whole line such as `PARAM minimum_rate 88%` with an identifier and one whitespace-free value. Only the latest version of each Stage 1 family (round, decision and framing) contributes declared values to both gates. Carry forward any declarations still needed by earlier prose. Stage 2 and 3 declarations and superseded Stage 1 declarations never authorize values in prose. Names containing `observed`, `actual`, `live`, `measured`, `result`, `computed` or `calculated` are forbidden even on a standalone PARAM line. The scan also flags fractions and ordinals such as “a third” and “the fifth column” while allowing workflow terms such as “Stage 1” and “third-party”. Check each declaration against its citation before lock.

This lexical rule can reject harmless text and miss paraphrases or reuse of allowed values. It cannot prevent database access. Check schema defaults and CREATE text before sharing. After a live disclosure, start a clean run with fresh blinded participants.

## Independent review and tool capture

Set `tool` and `model` to the actual builder tool and model for each stage. After completing the subjects and any captures, run the following command before each gate.

```sh
harness identity "$run" --stage "$stage" --builder-tool "$tool" --builder-model "$model" --builder-session "$session"
```

Supply a run-relative metadata path with `--builder-capture` when available. Stages 1 and 2 record the builder alone. Stages 3 and 5 use the captured reviewer. Track A is the Stage 4 builder and the independent Track B session supplies its review. Begin the Track B response with `VERDICT: PASS` or `VERDICT: FAIL`. Preserve the first response, including failures. Use different models even across tools. Store repaired work under new names and repeat affected reviews. See [re-entry rules](reentry.md) for feasibility failures and downstream invalidation.

Before the Stage 3 design review, have the Gate Runner seal the reviewer's [blind mode choice](orchestration_templates.md#blind-mode-check). Include that answer in the comparison packet. Record Stage 3 identity after the full review.

Parent prompt contracts and exact commands: [orchestration templates](orchestration_templates.md).

```sh
harness review "$run" --stage 3 --tool claude --prompt /path/design-prompt --model MODEL --effort high -- claude -p
harness tool-run "$run" --name track_b_codex --tool codex --prompt /path/b-prompt --model MODEL --effort high --strace -- codex exec -
harness review "$run" --stage 5 --tool codex --prompt /path/critique-prompt --model MODEL --effort high -- codex exec -
```

Run each example at its stage before gating. The command after -- runs with the run directory as cwd. A supplied prompt goes to stdin. Review requires a prompt and either claude or codex. The executable basename must match the declared tool (`claude` or `codex`), with `codex` required for Track B. Both commands accept --strace. The harness records the original command before wrapping it and rechecks it at the gate. Inspect each capture’s `cmd` in `status`. A basename check cannot authenticate a binary. Keep secrets out of arguments. Versioned .json metadata, .prompt, .stdout, .stderr and optional raw .strace files live under logs/reviews for review and logs for tool-run. For each required capture the latest metadata and its prompt, stdout and stderr siblings must be 0444. The gate checks tool, zero exit status, nonblank model and effort, matching prompt and stdout digests, sibling names and nonempty stdout. Capture Track B with `--name track_b_codex --strace` under logs/. Its matching 0444 trace must be nonempty. Capture uses `strace -f -tt -e trace=%file,%process,%network`. Use a separate exporter and inspect the trace for access to Track A or the snapshot.

Copy the captured stdout to `stage3/stage3_claude_review.md` or `stage5/stage5_claude_critique.md`, substituting codex for claude when appropriate. The gate compares bytes after removing at most one final LF from each file. It checks the latest capture and document for each participating tool. At least one tool is required and every latest review must pass. The first nonblank line must be `VERDICT: PASS`. Waivers and parent rulings fail. “No waivers” and “without waiver” are allowed.

Include the full SHA-256 of each current subject. Both capture start and document mtime must follow every subject mtime and precede gate start. Stage 3 covers the latest version of every file under stage3/ except reviews and locks, including stage3_design.md, fixtures.json (or stage3_fixtures_expected.json), stage3_fixtures.py, plausible_ranges.json, adversarial.json, sensitivity.json when present and any SQL. Re-review repairs. Stage 5 covers stage5_conclusion.md, fragility.json, holds.json, fragility_track_a.json, fragility_track_a.sql, fragility_track_b.json, fragility_track_b.R, holds_declaration.json and post_hoc_ranges.json when present, and the submission object stage5_submission.json (also stage5_answer.json, submission.json or cNN.json). Submit those exact bytes.

## Stage 4 runner contract

Include Track A SQL, both entry points and live JSON results named track_a_result.json and track_b_result.json (plural results or track_a/results.json and track_b/results.json also work). Stage 3 and 4 numeric SQL date parts require `CAST(strftime('%Y', date_column) AS INTEGER)`. Text round trips such as '%Y-%m-%d' are allowed.

Name all supporting SQL and script paths (for example `stage4/track_a.sql`) and both delivered entry paths in the reviewed Stage 3 design, for example `stage4/run_track_a.py` and `stage4/track_b.R`. Declare both entry commands in the latest stage4/runners.json. The gate requires current versions and records the manifest digest with other inputs. Changing a path requires a design update and re-review.

Execute the entry directly or supply one interpreter, optional allowed flags, the entry and optional script arguments. Allowed flags are Python (python or python3) `-B -I -u -E -s -S`, Rscript `--vanilla --no-save --no-restore --quiet`, sqlite3 `-batch -readonly`, bash `-u --noprofile --norc` and sh `-u`. Wrappers and inline evaluation are refused. Reserve `--fixtures` and `--fixture-out` for the gate.

```json
{
  "track_a": {"cmd": ["python3", "stage4/run_track_a.py"], "results": "fixtures_results_a.json"},
  "track_b": {"cmd": ["Rscript", "stage4/track_b.R"], "results": "fixtures_results_b.json"}
}
```

A fixture file can be `{"fixtures":[{"id":"boundary","inputs":[1],"expected":{"answer":1}}]}`. Use distinct string ids and nonempty records. Each invocation starts with only `input/` and the reviewed Stage 4 entry points and supporting scripts. Manifests, locks and saved outputs stay outside scratch. Undeclared files such as `answers.json` or `cached_live.json` fail gate 4. Stage 3 stays outside scratch. The gate keeps expected answers and writes a temporary fixture packet containing only ids and inputs, removing nested expected fields. Legacy expected-only maps supply ids alone.

Use `Config -> Load -> Derive -> Group` for independent scripts. Keep settings in a thin configuration, load typed inputs, derive record-level fields and aggregate at the locked grain. Choose `--complexity-mode complex` at init for larger or multi-module pipelines. The default `standard` allows 120 seconds per fixture or live invocation, including replays. Each must exit zero. Complex mode allows 300 seconds. Init stores `complexity_mode` in `run_start.json`. The environment variable `HARNESS_COMPLEXITY_MODE` overrides the selection and accepts only `standard` or `complex`. Gate receipts and status show the effective mode.

Set `HARNESS_TRACK_TIMEOUT` in the harness environment to change the limit per invocation (for example, `export HARNESS_TRACK_TIMEOUT=300`). It overrides either mode. Invalid settings fail the gate with `HARNESS_TRACK_TIMEOUT must be a positive finite number of seconds up to 86400`. The harness strips both settings from runner environments. Stage 4 runs with `LANG=C` and `LC_CTYPE=C.UTF-8`. Accented names and values work, and sorting follows code points as in SQLite. Use the same settings when preparing the saved live results, because base R sorts differently in other locales.

Fixture mode runs with `--fixtures ABS_JSON --fixture-out ABS_DIR` appended and HARNESS_FIXTURES and HARNESS_FIXTURE_OUT pointing to those same locations. Write the declared JSON basename into that empty directory. Return `{"boundary":{"answer":1}}` or `[{"id":"boundary","answer":1}]`. Select fixture mode before live-only checks. The gate compares each track with expected results and compares the tracks.

Live mode runs the same declared command without appended fixture flags or fixture environment variables. Write fresh JSON to `HARNESS_LIVE_OUT`, the absolute path of scratch `stage4/track_a_result.json` or `stage4/track_b_result.json`. Each output must match its saved JSON exactly in value, with no numeric tolerance. The gate also compares the two saved live results. Keys and list order must match. Numbers compare exactly unless the reviewed design declares an absolute field tolerance on its own line, e.g. `TOLERANCE accuracy_pct 1e-12 rounding of percentages`. The gate hashes the original tree before and after execution.

### Stage 4 provenance signals

| Signal | Meaning |
| --- | --- |
| `PROV_SNAPSHOT_MISMATCH` | The snapshot differs from the approved input or changed during execution. |
| `PROV_UNAUTHORIZED_READ` | A track attempted prohibited access. |
| `PROV_NO_SNAPSHOT_OPEN` | No open of the approved snapshot was observed during live execution. |
| `PROV_SOURCE_MISMATCH` | Executed code differs from the reviewed source. |
| `PROV_OUTPUT_MISMATCH` | The saved result does not match the fresh runner output. |
| `PROV_TRACE_INCOMPLETE` | Execution evidence is missing or incomplete. |
| `PROV_LOCK_MISMATCH` | Execution evidence does not match the current design lock. |

## Limits

Read-only files, timestamps and local digests provide consistency checks. Anyone with full filesystem access can rewrite all evidence. Keep independent archives for stronger assurance. Locker identities, model labels, independence and review substance need human verification. The harness cannot prove that a runner generalizes, that a session stayed blind or that an exporter was independent. SQL scanning is lexical. Stage 4 runs each track separately under bubblewrap with read-only grants and traced descendants. R calls `/usr/bin/which`, which Debian links through `/etc/alternatives/which`. The harness exposes that one name read-only when its final file is already visible, and nothing else in `/etc/alternatives`. A system R that finds BLAS or LAPACK through other alternatives links will not start there. Put an R installation that carries its own libraries first on PATH. Replay checks the original manifests in temporary storage. An observed open proves access only. It cannot prove that the result used those bytes. Model labels are self-declared. Run trusted scripts under appropriate OS isolation and restrict access to prompts, traces and transcripts.

## Fragility and structured holds

Before the existing Stage 3 review, the Designer writes `stage3/plausible_ranges.json`. Copy the declaration from the [small flip](../gates/tests/data/v3/fragility/small_flip.json) or [no flip](../gates/tests/data/v3/fragility/no_flip.json) example and adapt it to the locked rule. Keep synthetic results outside the declaration. For v3.1 every mode requires status `declared` and a plausible movement range for each rule input, including assumptions. Missing ranges and `not_assessable` fail Stage 3. Run sensitivity before review.

Use lowercase identifiers with underscores and digits after the first letter. Ordered branches take the first match, so place priority holds first. All comparisons within a branch must hold. Repeat branches for alternatives. Each input uses a JSON Pointer into the saved result or a locked assumption in `locked_value`. Cite numeric parameters in the brief or Stage 1 PARAM records. Include an `action_pointer` and boundary fixtures where possible. The gate flags an unexercised rule for review. Free text remains subject to the blind scan.

Use `one_at_a_time` with up to 50 ranges. Give the basis, source, lower and upper changes spanning zero, measurement step and constraints on the resulting value as operator/value pairs. Each endpoint must be a multiple of the step. Use at most 20,000 positions including zero. Percent changes use percentage points. Other units are proportion, number, ratio, count and category. Counts require integral steps. A rate can declare `ratio_of` with numerator and denominator count ids. Changing a count recomputes dependent rates. A direct rate correction leaves counts fixed. For a category supply `kind` of `category` and `alternatives` in place of the grid. Equality and inequality distinguish booleans from numbers. Document any dependencies that the rule cannot represent as limits.

After Stage 4 lock, the Gate Runner runs `harness fragility "$run"`. The report binds both results and the lock, uses the saved Track A baseline and skips infeasible changes. A flip is the nearest tested step per variable. Equal distances favor the negative step and record the tie. Categories have no distance ordering. A no-flip result covers only the approved grid. Missing inputs, infeasible values, rounding that changes the action or disagreement between tracks can make the assessment unavailable. Rounding keeps the action on the saved values as the baseline, and Gate 5 enforces it. Review the recorded reason. Resolve contradictory denominators or actions at their source.

Use `decision_action` in the submission for the actual action if `decision` contains prose. Present hypothetical actions only in the limits. An optional `stage5/post_hoc_ranges.json` has schema_version 1 and ranges for additional ids of the locked rule. Rerun fragility and say “post hoc” in the conclusion. The report compares rule and ranges to the last lock before the earliest live result or Stage 4 gate attempt. Changed or removed ranges appear in `withdrawn`. Post hoc results do not contribute to the overall finding.

Run `harness holds "$run"` and inspect the draft. Use a numbered successor for edits, or `--new` to draft again. Each active operational restriction carries its hold and case ids, scope, quoted source with hash, source lock date, provenance and predecessor if any. Check the metric, operator, threshold, unit and whether the comparison being true or false triggers review. Use null comparison fields and manual review for qualitative conditions. A `wait_ending_condition` may cite the current conclusion with a null hash because the critique binds that file. Set the owner, cadence, persistence rule, required response and expiry (ISO date or none). Mark missing information unknown and resolve it before monitoring. Retain prior active records, marking a removed restriction superseded only after renewed approval. Legacy records remain active and unverified.

Include the current files in the same critique, then record identity, gate, Analyst sign-off and Stakeholder lock. Gate 5 recomputes the report and checks the hold records independently of the prose restatement. The lock registers the approved records in `gates/holds/registered.json` with mode and evidence hashes. If status reports missing or outdated registration, run `harness register-holds "$run"`. This appends a replacement if needed. Earlier restrictions continue until replaced. Registration performs no monitoring or automatic expiry.

### Comparisons between inputs

When the locked rule compares two measured values, use `compare_to` in place of `threshold`. Both inputs need the same numeric unit. Add an optional `margin` in that unit or a positive `ratio`, but not both. A margin or ratio must come from the brief or a Stage 1 PARAM. A plain comparison states no number and needs no source. See the hand-worked [relative example](../gates/tests/data/v3/fragility/relative.json).

```jsonl
{"input": "own_rate", "operator": ">", "compare_to": "peer_rate"}
{"input": "own_rate", "operator": ">=", "compare_to": "peer_rate", "margin": 2}
{"input": "own_rate", "operator": ">", "compare_to": "peer_rate", "ratio": 1.1}
```

These mean above the peer rate, at least 2 percentage points above it, and above 1.1 times the peer rate. For a test over many groups, have both tracks save the deciding pair, such as the closest qualifying carrier's lowest weekly rate and its peers' highest. Point the inputs at those fields and explain the choice in the design. This shows how close a result is, which a yes-or-no category cannot.

The report adds `comparisons` for these rules. Each row gives both values, the exact `gap` between the input and its limit, `action_at_limit` for a tie and `action_past_limit` just beyond it. Other inputs stay fixed. A null action means the unit cannot take that value. For counts, `action_past_limit` uses the next whole number beyond the limit, and a limit between whole numbers has no tie, so `action_at_limit` is null. The gap is arithmetic on the saved Track A result. It says nothing about likelihood. If the rule changes after execution, its rows are post hoc and the earlier comparisons appear in `withdrawn_comparisons`. Disclose both in the conclusion.

Declare ranges on both inputs. Pair them to test joint changes. The sensitivity sweep covers both sides of a comparison and tracks margins and ratios as thresholds for relock. The monitor tests one saved metric against a fixed number. It refuses a hold whose number is the margin or ratio of a comparison on that metric. Save the gap as its own result field to monitor it, or review that hold manually.

### Optional joint changes

To add pairs, use these fields in the Stage 3 declaration. See the hand-worked [joint flip](../gates/tests/data/v3/fragility/pair_flip.json) and [no joint flip](../gates/tests/data/v3/fragility/pair_no_flip.json) examples.

```json
{
  "combination_policy": "one_at_a_time_and_pairs",
  "pairs": [["rate", "volume"]]
}
```

List 1–10 distinct pairs of numeric input or assumption ids from `ranges`. Reversing a pair counts as a duplicate. Test categories alone. A derived rate cannot be paired with either of its own counts. Pair the numerator and denominator to test joint count corrections. Both moves must be nonzero and satisfy their units and constraints. The runner applies both before checking dependent ratios and evaluating the ordered rule, including priority holds.

Each axis uses up to 101 positions including zero. Longer grids retain zero, endpoints and up to 40 nearby positions around rule thresholds, favoring those closest to zero. A regular stride anchored at zero fills out the grid. The report gives that spacing in input units, full-grid coverage, and tested and skipped counts. At most 10,000 joint points per pair and 100,000 per report are considered. A coarse grid can miss flips between tested points.

For each move, divide its magnitude by the declared extent in that direction. Minimize the larger share, then the sum. Ties favor a smaller first share, then negative changes in listed order. The report includes the other tied flips. This distance depends on the declared ranges and has no probability interpretation. Report only the smallest tested joint change. The grid cannot establish a global minimum. For a flip, `each_alone` shows what each move would select separately, with null for an infeasible move.

The top-level `overall` still describes single changes. Read `combined.overall` separately. A full grid can support `no_flip_in_range`. A coarse grid supports only `no_flip_at_tested_points` when no flip is found. If any pair lacks a full-grid no-flip result, qualify any supported robustness claim, for example “The decision is robust within the tested range when inputs move alone.” Keep the locked action in the submission.

A pair survives relock if the original rule, both range records and the pair match, in either order. Disclose post hoc additions, changes and withdrawals in the conclusion. A pair withdrawn after execution also limits robustness claims to inputs moving alone, because it may have shown a flip. Only retained pairs contribute to the combined finding. Additional Stage 5 ranges remain single-input only. The Stage 3 sensitivity sweep stays single-input, but its hash binds the whole declaration. Rerun `harness sensitivity "$run"` after any pair edit to a declared design.

| Situation | Recovery |
|---|---|
| Invalid or unwanted pair before lock | Save a numbered `plausible_ranges` successor, rerun sensitivity, review and gate again. To remove all pairs, omit `pairs` and restore `one_at_a_time`. |
| Missing pair after lock, before execution | Follow the same steps and relock Stage 3 before execution. The pair counts as predeclared. |
| Pair added after execution | Follow normal review, relock and downstream re-entry. Report the addition as post hoc. |
| Stale or edited report | Rerun `harness fragility "$run"` and review the current report. |
| Grid too coarse | Before execution, justify a narrower range or larger step and repeat the design checks. |

Gate and verify earlier runs at their recorded `workflow_commit`. The runner identity remains pinned.

## Adversarial coverage and synthetic sensitivity

Preserve all hand-worked fixtures. Before the existing design review, write `stage3/adversarial.json`. For a design with no applicable classes, explain why in the short form.

```json
{"schema_version":1,"status":"not_applicable","reason":"This decision has no quantitative comparison."}
```

Otherwise adapt this declaration. Use actual fixture IDs. Give a reason for each exclusion and avoid digits and number words in prose because disclosure scanning still applies. The reviewer judges coverage, including competing interpretations and the priority of locked conditions. The project layout accepts this coverage as optional `adversarial_coverage` on the design with project fixture IDs.

```json
{"schema_version":1,"status":"declared",
 "classes":{
  "join_fan_out":{"fixtures":["dup_lookup"]},
  "boundary_flip":{"fixtures":["at_limit","above_limit"]},
  "missingness_spike":{"fixtures":["blank_spike"]},
  "empty_group":{"not_applicable":"Every unit has records by construction."},
  "subgroup_reversal":{"not_applicable":"The decision covers a single unit."},
  "failed_applies_when":{"fixtures":["roster_failed"]}},
 "expected_order":{"rate":["hold_steady","expand"]}}
```

The optional `expected_order` maps a range ID to actions in allowed order. List every action the swept fixtures can take, including priority holds that remain constant throughout a sweep. Omit it where monotonicity is unjustified. Run `harness sensitivity "$run"` before review for declared plausible ranges. Only synthetic worked answers supply baselines. The sweep holds other inputs fixed, recomputes dependent ratios and applies the locked first-match rule. It considers at most three assessable fixtures per range, boundary cases first, then ID order. Numeric grids retain endpoints, baseline and direct threshold neighborhoods within the cap of 401 positions. Categorical alternatives follow the baseline in declared order. Review limitations for skipped fixtures, infeasible points and coarsening. Coarse sampling can miss transitions. Gate 3 recomputes the record and checks hashes. Re-run the command after any change to fixtures, ranges or coverage, including withdrawal of previously swept ranges.

Only use the optional seeded suite for compatible slim designs. `gates.adversarial.generate(seed)` returns neutral input rows and a separate class index. Add selected rows to list-form fixtures with worked answers from `gates.adversarial_oracle.evaluate(row["inputs"])` on the judging side. Add `"generated":{"generator_version":1,"seed":7,"case_ids":["case_001"]}` using the chosen seed and IDs. No other run needs this generator. Both tracks receive IDs and inputs only. Never send worked answers, the class index, judge code or the [reviewer's examples](../gates/tests/data/v3/adversarial/oracle.json) to a fixture runner. Gate 3 regenerates twice and verifies the answers. Gate 4 batches the cases and records per-track verdicts with the fixture invocation duration. Use the seed and ID to replay, excluding time from reproducibility comparisons.

Run `python3 -B -m gates.tests.test_v3_planted_defects` for machine-readable mutation results. For offline repair use `shrink(case, evaluate_batch)` with a callback returning ordered judge records. Keep the invariant, first differing field and both branches fixed. Add the minimized input and exact signal to the [regression index](../gates/tests/data/v3/regressions/index.json) using the test module's `preserve` helper. Retain retired files and rows. Retire only redundant cases with a version, reason, independent reviewer and replacement.

Reviewer audits are separate from gate audits. At acceptance, after a reviewer procedure change or after a significant miss, use `gates.tests.reviewer_audit.build(packet, key, seed)` with separate external paths. Give only the packet to the reviewer. Call `score(raw_response_bytes, capture_path, key_path)` once. It saves and hashes the first response before opening the key. Record misses and false positives separately and inspect the returned reasons for mechanism agreement. Routine tests use stubs.

## Fallback and publication

Give locked conditions priority over favorable metrics. Model certification as a category with a pointer to the evidence output. Put `{"action":"hold","when":[{"input":"roster_status","operator":"!=","threshold":"met"}]}` before the numeric expansion branch. Report status as `met`, `failed` or `unknown`. Disclose unavailable analyst checks as limits. When a later matching branch would give a different action, include an `Operational Action: Hold` line and the decisive reason in the conclusion. Put the following trace in the submission, adapting the evidence and reason. Branch indices start at zero. Cite the first different matching action and the applied branch's distinct inputs in rule order.

```json
{"decision_action":"hold","decision_trace":{"action":"hold","applied_branch":0,"rejected_alternative":"expand","decisive_inputs":["roster_status"],"reason":"The site roster was not certified complete."}}
```

Run `harness holds "$run"` before critique to surface warnings. After sign-off and the final lock, publish the locked content outside the run. Include an explicit operational action line, every active restriction verbatim, the trace reason and a simulation label for simulated work. Put only the locked action after the label and leave a full blank line after it so a wrapped paragraph cannot be mistaken for an action continuation. Check the PDF with `python3 -B -m gates.published_output "$run" --pdf "$pdf" --out "$receipts"`. The external numbered receipt binds the lock and PDF digest. Use pdftotext for normal PDFs. The built-in reader supports only simple uncompressed literal text. Inspect layout and meaning independently.

| Signal | Recovery |
|---|---|
| ADV_MISSING, ADV_INVALID, ADV_UNKNOWN_FIXTURE | Supply coverage, correct the latest declaration or reword flagged prose in a numbered successor. |
| ADV_SEED_MISMATCH, ADV_ORACLE_MISMATCH | Regenerate the selected inputs and check the independent answers. Use hand-worked cases for other designs. |
| FRAG_RULE_FIXTURE_MISMATCH | Check the priority branch, evidence pointer and worked answer. |
| FRAG_DISAGREEMENT_UNDISCLOSED | State `tracks_disagree` and what each track found in a new conclusion version. |
| SENS_MISSING, SENS_STALE | Run sensitivity again before review. |
| SENS_UNEXPECTED_TRANSITION | Inspect the saved transition, correct the rule or justified order, then rerun. |
| SENS_THRESHOLD_RELOCK | Version the Stage 1 decision and obtain a new Stakeholder lock. Repeat downstream stages. |
| FALLBACK_ACTION_LINE, FALLBACK_TRACE_REQUIRED, FALLBACK_TRACE_MISMATCH | Correct the conclusion or submission in a new version and repeat the existing critique. |
| PUB_NOT_LOCKED | Restore a current approved package through normal re-entry. |
| PUB_ACTION_MISMATCH | If the locked submission lacks a text decision, re-enter Stage 5, supply the decision and repeat review, sign-off and locking. Otherwise put only the locked action after each Operational Action label in the PDF and leave a full blank line after it. |
| Other PUB errors | Correct the external PDF or extraction tool and check again. Leave the lock intact. |

A numeric unit and value removed since the last declared Stage 3 lock requires a newer Stage 1 lock. Added sourced values and operator changes appear for review. This comparison cannot detect swapping thresholds between inputs of the same unit. An unassessable rule cannot independently establish the correct action.

## Optional commitment ledger

The Parent selects an exact lowercase domain. Before init, the Gate Runner may preview the view. After init, freeze the view used for LEDGER proposals and give only that view to the Designer. Omit the freeze and LEDGER citations to work without the ledger. The owner keeps the full five-column index. Without a domain, the preview also includes locked decisions by case and date. Select relevant entries before sharing.

```sh
python3 -m gates.commitments view --domain emergency_response
python3 -m gates.harness commitments "$run" --domain emergency_response
# Project layout instead of the harness
python3 -m gates.commitments view --domain emergency_response --out artifacts/stage1/commitments_view.json
```

The harness returns the existing read-only `gates/commitments/stage1.json` on repeat. Gates bind the saved versions and replay the latest view as of its recorded day. INDEX citations still look up a unique locked decision live. Use the full case folder name. In the [existing round](stage1_advisor.md#round-record) raise at most three conflicts with source and date. Check meaning and units manually. Omit past outcomes from the entire packet.

After Stage 5 lock and hold registration, the Parent may record selected items. Supply a JSON array like the following, using actual locked values and registered IDs.

```json
[
  {"commitment_id":"limit-a","kind":"threshold","domain":"emergency_response","scope":"missing_core_fields","operator":">","value":15,"unit":"percent","expiry":null},
  {"domain":"emergency_response","hold_id":"hold-example"}
]
```

```sh
python3 -m gates.commitments append --run "$run" --file rows.json
python3 -m gates.commitments append --source decision.md --date 2026-12-22 --file rows.json
```

Use a separate `--ledger PATH` for simulations. For a written owner decision or project, cite the source with its date and supply a case_id if needed. Use exact quotes for text commitments and policies. Numeric run values must appear in the locked recap. For a correction give a new ID and `supersedes` naming the active item in the same domain and kind. To close a non-hold early, name its ID in the written decision and submit `{"event":"expired","commitment_id":"limit-a"}` or use `superseded`. Status follows the event sequence. Expiry applies after the stated day. Holds remain active past review dates. If a relock changes the source of an already recorded hold, omit its duplicate row from the append. The original stays active. Only a superseding registration can retire a verified hold. Use a new hold ID when restoring a retired hold. Original V2 restrictions remain active and unverified.

| Situation | Recovery |
| --- | --- |
| Missing or empty ledger | Continue without it. Legacy holds remain available. |
| Malformed event | Restore the append history or proceed without the ledger. Existing snapshots remain usable. |
| Missing view or incorrect citation | Freeze before lock, correct the log in a numbered version and confirm the corrected recap within the same round. |
| Intentional refresh | Use `--new` and repeat the Stage 1 gate, lock and dependent stages. |
| Post-lock append fails | Correct the batch and retry. Identical events add nothing and the run stays locked. |

## Manual monitoring

See [monitoring](monitoring.md) for one registered hold, the local review outbox and the independent missed-run check.

See [optional harness modes](harness_modes.md) for model verification, experiment intake, root cause, tradeoffs and supported combinations.


## Independent Stage 5 replay

Keep `stage5/holds.json` even when empty. Register an active watch condition or put a plain sentence of at least four words in `no_holds_reason` in the submission or `stage5/holds_declaration.json`. Repeat that sentence verbatim in `stage5_conclusion.md`, for example “The trial has ended permanently.” Preserve all existing restrictions.

In `stage5/holds.json`, the threshold and its unit must state the same amount as the quoted hold. For “must not exceed $10k”, use 10000 with `USD` or 10 with `thousand USD`. A bare 10 with `USD` gives `HOLD_THRESHOLD_MISMATCH`. For 5%, use 5 with `percent` or 0.05 with `proportion`. Likewise “$10,000” is 10 with `thousand USD`, not 10000, unless the quote itself says that it counts in thousands. A lone letter after a number without a currency can also be a unit, so “500m” in metres stays 500. Write such a unit out, because “2m” with `visits` is 2000000. The operator states the limit as written. “Must not drop below 40” and “do not let staffing fall below 40” are both `>=`, which trips on `comparison_false`. “Pause if staffing drops below 40” is `<`, which trips on `comparison_true`. The wrong operator gives `HOLD_COMPARATOR_MISMATCH`.

Each builder recomputes sensitivity from their own Stage 4 measurements. Save `stage5/fragility_track_a.sql` and `stage5/fragility_track_b.R` with corresponding `fragility_track_a.json` and `fragility_track_b.json`. Include all four files and any holds declaration in the critique and identity. The regular `fragility.json` remains required.

Each JSON record has `track` (A or B), `language` (SQL or R), `source` and `script` (each an object with run-relative `path` and `sha256`), `inputs` (input name to baseline value, exact numeric values as decimal strings) and `results`. The SQL query receives JSON strings bound as `:inputs` and `:design` and returns one JSON cell. The isolated R script reads `inputs.json` and `design.json` and prints one JSON object. Design is the locked ranges declaration. Only the results object goes to stdout or the SQL cell.

For the [small flip fixture](../gates/tests/data/v3/fragility/small_flip.json), the results object is `{"baseline_action":"expand","nearest_change_actions":["hold_steady"],"nearest_changes":[{"change":"-0.2","value":"79.9"}]}`. Use range order followed by pair order. Copy the shape of `nearest_flip` for each change. Numeric changes and values may retain trailing decimal zeros, so `"60.0"` matches `"60"`. Category labels must match exactly. Use null for both entries when no flip exists. Compute the values independently. Gate 5 replays both scripts, compares each result to the locked grid and requires agreement on the baseline, its reason and every nearest-change action. A mode fallback does not lift this requirement, apart from [two exceptions](#mode-fallback-and-the-sweeps). Reviewers check for hard-coded answers.

When the evidence cannot support a movement test, both sweeps record that finding. Use null for every nearest change and add `reason`. Both tracks must reach the same reason.

| Reason | `inputs` passed to the script | `baseline_action` |
|---|---|---|
| `input_missing` | An empty object, because a saved field is absent. | null |
| `baseline_infeasible` | The saved values, including the null or impossible one. | null |
| `rounding_changes_baseline` | The saved values, where an exact ratio selects another action. | The action on the saved values |

```json
{"baseline_action":null,"nearest_change_actions":[null],"nearest_changes":[null],"reason":"input_missing"}
```

Rounding leaves a baseline in place. With a bar of 80%, a saved 80% from 7,996 of 10,000 selects `expand`, though the exact 79.96% would not. `fragility.json`, both sweeps and Gate 5 all keep `expand`, the action Stage 4 saved, and give the reason.

```json
{"baseline_action":"expand","nearest_change_actions":[null],"nearest_changes":[null],"reason":"rounding_changes_baseline"}
```

### Mode fallback and the sweeps

A controlling mode can fall back to its own safe action, for example `within_chance`, `no_lift` or `builds_straddle_bar`. The Stage 4 gate's `stage4.modes.action` is then the decision. `fragility.json` records `mode_fallback`, and the ranges describe the measured rule only. Gate 5 skips the comparison with the rule's baseline and its decision trace. It still replays both sweeps, requires them to agree and requires `decision_action` to match the mode. Write “measured rule” in any robustness claim. Mode B never controls the action, so its ordinary rule still applies.

The two exceptions are `builds_straddle_bar` and, for root-cause analysis, `attribution_disagreement`. In the first, the builds sit on opposite sides of the bar within the reviewed tolerance. In the second, the builds disagree about the explanation, and the root-cause decision keeps the current policy and watches. Honest sweeps can then select different actions. Both tracks still need a baseline. `fragility.json` records each track's finding under `track_disagreement`. State `tracks_disagree` in the conclusion with what each track found, and make no robustness claim. A straddle in the model or trial beneath a valuation counts too. Under every other reason, including `within_chance`, resolve a difference at its source and repeat Stage 4.

## Review failures

For new runs the harness appends two required PASS lines to the packet on stdin. The frozen .prompt is the original packet. The final line is `END_REVIEW SHA256` with that packet's digest. The preceding line states the checks performed. Return both exactly as supplied, after the verdict, findings, subject hashes and any required MODE_REVIEW. Give every distinct assignment its own packet. Never append these lines on a reviewer's behalf.

| Stage | Independent fallback role and executable name | Required line |
| --- | --- | --- |
| 3 | Second Designer (`second-designer`) | `CHECKS design fixtures ranges` |
| 4 | R-B (`analyst-r-b`) | `CHECKS blind-rebuild fixtures live-results` |
| 5 | Risk Reviewer (`risk-reviewer`) | `CHECKS claims numbers action` |

The Gate Runner preserves every attempt. Timeout (default 1800 seconds, adjustable with `--timeout`), usage limit, nonzero exit, empty or malformed output, truncation or a wrong packet gets no credit. At the timeout the harness stops the tool and every process it started. It does the same when it is stopped or killed itself. For an interruption [resume first](reentry.md#recover-after-an-interruption). Send the same frozen packet to the designated independent role in a fresh session. Keep failed outputs away from the blind reviewer. A finished `VERDICT: FAIL` is an answer, so both an outside retry and `--fallback` are refused for that packet. Resolve the findings and review the changed subjects again. A changed packet starts a new outside attempt. A reviewer stopped by a tool or permission problem leaves out the VERDICT line, which opens the fallback.

Repeat the original capture command with `--fallback` before `--`. Keep the original --tool or --name family for versioning, use the actual independent model and effort, and replace the command after -- with the role's local launcher named above. The model must differ from the `--builder-model` you give `identity` for that stage. One capture on the builder's model blocks that stage for the rest of the run, so compare the two before you start. The launcher must deliver stdin to that role and return its verbatim response and exit status. At setup, check that each launcher runs and that each reviewer CLI is signed in for longer than the run should take. The harness cannot authenticate a launcher. Stage 4 still requires --strace on the actual independent build, the R implementation, blind inputs, fixtures, live parity and provenance. A transcript copier cannot substitute. If a fallback does not finish, preserve it and repeat in a fresh independent session. The Parent resolves tool problems without an owner request.

A launcher is a short executable file with the role's name, on PATH and outside the run. This one sends a Stage 3 review to another model, from an empty directory so that it does not start beside the failed output.

```sh
#!/bin/sh
# second-designer
exec codex exec -s read-only --skip-git-repo-check -C "$(mktemp -d)" -m OTHER_MODEL -
```

```sh
harness review "$run" --stage 3 --tool claude --prompt "$prep/stage3_review_prompt.txt" \
  --model OTHER_MODEL --effort high --fallback -- second-designer
```

Before a Stage 4 fallback, clear the Track B files that the failed attempt left in `stage4/`, so that R-B starts clean. Before the first Stage 4 lock use `harness supersede "$run" --stage 4 --file track_b.R --reason "Partial output from a failed capture"`, and the same for its result file. If that name is already archived or Stage 4 has a lock, keep the archive intact. Once all writers have stopped, move each new partial file to a separate durable folder outside the run only if no receipt lists it. Never move or overwrite a file bound to a receipt. For bound files use numbered successors and repeat the affected design review and lock when entry paths change. R-B then writes the names that the reviewed design lists.

`--fallback` covers these three reviews only. If the blind `mode_check` capture fails, repeat it under the same name with `--tool codex` and a `codex exec` command, and use the newest version. The separate execution review for models, experiments and tradeoffs (`track_b_mode_review`) has no in-house fallback and must come from Claude. Restore the tool or wait for its limit to reset, then run the same command again. The next version is used.

Copy only the complete new Stage 3 or 5 stdout to the next review document in the same family. Repeat identity, gate and lock as usual. Identity records the actual fallback, failed attempt, replacement capture and checks run alone. Check these in the sign-off brief. The owner first participates at final Stage 5 sign-off.
