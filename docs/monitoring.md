# Manual hold monitoring

One invocation checks one registered hold against one approved frozen SQLite snapshot. Every result is **UNSIGNED**. A confirmed trip opens a review request in the local outbox. Read that request and follow [re-entry](reentry.md). A revised conclusion still requires Analyst sign-off and Stakeholder lock. No monitor command edits the analytical run, hold, decision, index or ledger.

Before choosing a hold, the owner should confirm that the locked metric's date window includes new data. The owner chooses the real hold, responsible person, source, cadence, freshness limit, persistence, grace period, expiry, response and eventual alert destination. This build only writes local files. Scheduling and external delivery require separate owner authorization after manual acceptance. Nothing watches the watchdog.

## Set up

Use a private empty directory outside all analytical runs and the request store. Choose its name independently of the hold ID. Keep the outbox and traces access-controlled. Run all commands from the workflow checkout.

```sh
python3 -B -m gates.monitor setup "$run" --hold "$hold" --settings "$settings" --dir "$mon"
python3 -B -m gates.monitor_watchdog "$mon"
python3 -B -m gates.monitor check "$mon" --snapshot "$snapshot" --as-of "$as_of"
python3 -B -m gates.monitor status "$mon"
python3 -B -m gates.monitor resolve "$mon" "$alert_id" --note "$note"
```

Setup checks the latest Stage 5 lock, registry, artifact digests, PASS evidence and hold registration. It accepts an active `verified_v3` hold with a known metric, numeric comparison, unit and explicit `comparison_true` or `comparison_false` trip condition. The latter trips when the comparison fails. Manual and legacy holds stay active for human review. A draft with an unknown metric or manual condition needs a corrected numbered holds file and the existing Stage 5 review, sign-off and lock.

Supply a JSON object with these fields. Check the printed quote, comparison, pointer, value at lock, existing trip state and timing against the approval. An existing trip never counts as a fresh observation.

| Setting | Meaning |
| --- | --- |
| `metric_pointer`, `unit` | JSON Pointer to a finite number in the chosen locked live output. Match the hold unit and any fragility input at that pointer. No rescaling. |
| `track` | Optional `track_a` (default) or `track_b`. Use the approved implementation. |
| `source_id`, `approval` | Approved source identifier and the owner's words or reference. |
| `starts_at`, `check_every_hours`, `grace_hours` | First deadline as an ISO timestamp with offset, positive interval and nonnegative missed-run tolerance. All comparisons use UTC. |
| `freshness_hours`, `consecutive_trips` | Positive age limit in hours and positive integer count of distinct consecutive tripped snapshots. |
| `owner`, `cadence`, `persistence_rule`, `expiry`, `required_response` | Supply each unknown locked field. Known values must agree. Expiry is an ISO calendar date or `none`. Verify the prose against the numbers yourself. |
| `notification_destination` | Omit or use `local_outbox` only. |

## Read the evidence

The Database Connector obtains the approved frozen source with read-only access. **Pass the latest source time actually covered by the data** with an explicit offset. Using the current clock or copy time can hide a stale feed. Source identity, coverage time, approval and resolution notes are self-declared. Preserve any snapshot named in an open review. Only its path and digest are retained.

The runner checks the copy, SQLite integrity, freshness and locked schema before running the selected locked Stage 4 code. Nonempty WAL or rollback journals require a clean frozen export. Removed or renamed tables, views or columns, changes to declared types, primary keys and view SQL stop observation. Added tables, columns and indexes are recorded. Inspect additions because `SELECT *` and `NATURAL JOIN` can change meaning. The check cannot establish semantic equivalence or source completeness.

A successful isolation canary, bwrap, strace and live provenance are required in both modes. This is a single live invocation without fixture replay or dual-track parity. The provenance bundle under `gates/provenance/` belongs to the monitor. Each `runs/` completion references its configuration, available execution evidence and applicable notices. Manual checks have no scheduled time.

| Check result | Exit | Response |
| --- | --- | --- |
| `normal`, `trip_pending` | 0 | Normal resets persistence. A repeated digest cannot advance it. |
| `trip` | 1 | Read the embedded review request in `alerts/`. Further trips reference the same open request, even after a normal observation. |
| `stale`, `schema_change` | 1 | Obtain a fresh snapshot or follow re-entry for a schema change. |
| `job_failed` | 2 | Inspect the reason and available trace. Fix the input, isolation or track timeout and retry. |
| Refused command | 2 | Correct the arguments, configuration or directory access. An overlapping check exits without a completion. |

Invalid observations neither advance nor reset persistence. Operational notices repeat only after recovery. The next valid observation marks them recovered. A passed expiry creates a review notice and checks continue. Resolve a review notice by its ID with a nonempty note file. This closes only the notice. Trip counting restarts after trip resolution. A review remains open until explicitly resolved. After a relock, resolve each old expiry notice by ID. The new decision can trigger its own notice for the same date. Older notices without a decision reference may be issued once more.

Invoke the independent watchdog separately even when the monitor never starts. It checks `starts_at` or the latest valid completion since then plus the configured interval, allowing grace. A failed job counts as execution. Inspect `last_result` separately. Exit 0 means on time, 1 means missed and 2 means the check could not run. Repeated checks for the same deadline share one missed-run notice. See `watchdog/` for each check. A subsequent completion recovers that outage.

Keep damaged records for investigation. Inspect `ignored` in status and watchdog output. To correct settings, move a run or follow a new lock or registration, repeat setup with `--new`. Set `starts_at` to the next deadline to avoid an immediate false missed-run alert. Setup appends a numbered config, resets persistence and preserves open reviews. A trip under a new decision lock opens its own review. Repair missing registration with `python3 -B -m gates.harness register-holds "$run"`. If the recorded runner files differ from the current checkout, use the run's original checkout for registration. If monitoring malfunctions, stop invoking it, preserve the history and inform the owner.

## Synthetic manual exercise

Use a new empty temporary directory. The builder prints setup with the generated hold ID. Its settings apply only to this exercise. The synthetic source is generated for this check, so the exercise uses the current time.

```sh
out=$(mktemp -d)
python3 -B -m gates.tests.monitor_demo "$out"
mon="$out/mon"
hold=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["holds"][0]["hold_id"])' "$out/case/gates/holds/registered.json")
python3 -B -m gates.monitor setup "$out/case" --hold "$hold" --settings "$out/settings.json" --dir "$mon"
python3 -B -m gates.monitor_watchdog "$mon"
python3 -B -m gates.monitor_watchdog "$mon"
now=$(date -u +%FT%TZ)
observe_fixture() {
    python3 -B -m gates.monitor check "$mon" --snapshot "$out/$1.sqlite" --as-of "${2:-$now}"
}
observe_fixture normal
python3 -B -m gates.monitor_watchdog "$mon"
observe_fixture trip1
observe_fixture trip1
observe_fixture trip2
observe_fixture trip3
observe_fixture trip3 2000-01-01T00:00:00Z
observe_fixture changed
HARNESS_TRACK_TIMEOUT=0.01 observe_fixture normal
observe_fixture normal
observe_fixture trip3
python3 -B -m gates.monitor status "$mon"
# Set alert_id to the open trip ID printed by status.
printf '%s\n' 'Exercise review acknowledged' > "$out/note.txt"
python3 -B -m gates.monitor resolve "$mon" "$alert_id" --note "$out/note.txt"
python3 -B -m gates.monitor status "$mon"
```

Expect one missed-run notice before the first completion, one review request on the second distinct trip, a stale notice, a schema notice and a failed job. The valid retry recovers operational notices. The final single tripped snapshot is pending and the earlier review stays open until resolution.
