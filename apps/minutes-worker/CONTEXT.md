# Minutes v2 context

This branch contains one selected algorithm, specified in
minutes-verify/docs/方案v2.md and pinned by algorithm.json.

BCS owns source truth, order and authorization. The Worker consumes bounded,
host-authorized pages; it does not read BCS databases or infer audience from lane
strings. Extraction uses contiguous visibility runs inside Focus5 and the latest10
safe references, supplemented to5 same-lane sources (at most15). View/order/audience
eligibility applies before both candidate limits, including the same-lane supplement;
ineligible messages consume no slots and there is no raw200-source horizon. SQLite
JSON predicates filter before LIMIT; only up to15 bodies are returned, while the
indexed database scan may reach older history. No eligible context means NEW-only
extraction, not a retry. Reference has a
32KiB text budget; long messages retain their beginning/end with an explicit omission.
Extraction starts from NEW speaker acts, adding HISTORY only for their supported
objects, values and conditions; each stored Evidence cites at least one NEW message.
Otherwise-valid candidates citing only actually supplied HISTORY are discarded with
one aggregate WARNING per validated reply (counts only, no source IDs or text). They
do not retry or pause the stream; an empty filtered reply can advance. All other
validation errors still reject the whole reply; batch commits remain atomic. A
warning describes filtering, not a successful persistence commit or semantic coverage.
Repeated NEW acts remain new occurrences, not grounds to re-extract HISTORY alone.
The model returns exactly statement, statement_type, detail and source_event_ids.
Independently changeable properties/stages can be separate Evidence, but conditions,
negation, attribution and disputed alternatives belong in natural-language content.
Extra fields, including null-valued fields, invalidate the whole reply.
Counts are soft under budget pressure. Serialized extraction messages stay within96KiB,
Focus is never excerpted, and actual Reference IDs/ranges appear in degraded requests.

The human writer uses independent tail-blocks-v1 full-tail calls. Every complete
Markdown unit maps to provided Evidence; every new update must be cited. Blocks
follow layout, not topics or Evidence count: an introductory paragraph and its
following list/table are separate; a heading attaches only to the first body unit.
Support is many-to-many. Replies are raw JSON. The program pads missing inter-block
newlines, without changing internal text or references, then validates complete
local and rendered units. Stored blocks include their boundary spacing. Structural
N12 freezing archives complete blocks and recalculates active support from the
remaining tail, preserving shared IDs and releasing fixed-only support.
Complete fixed text is append-only in fixed_sections, never in the hot document.
Writer input includes only a recent read-only archive suffix (at most64 candidates,
32KiB conservative text+basis budget), with complete reference Evidence. Mandatory
tail/support/updates are never excerpted. Serialized messages fit96KiB; omit optional
archive before reducing two updates to one. Capacity failure is deterministic,
sets failed_writer_capacity without progress or three identical model calls, and
does not split oversized units or freeze early. Full GET remains a whole-document
read. Completion drains all sources and zero-model flushes the tail atomically.
Bot summaries use only matter-handover-v1 with source-bound summary and remaining.
No alternate extraction strategies, four-column handover or protocol fallback.

Worker state is SQLite schema4, for live minutes and fixed-cutoff Bot summaries only.
Previous schema versions are rejected without writes or migration. Use an independent
new database and authorized replay; retain old state/configuration for rollback.
Human/Bot keys, HTTP fields and output protocols remain unchanged. Human transient
failures use retry_wait; Bot replies stay pending until ready or deterministic blocking.
Never reuse experiment state. Persistence failures are errors; no network transaction
or semantic repair.

Tests: PYTHONPATH=apps/minutes-worker python3.12 -m unittest discover
-s apps/minutes-worker/tests. The explicit smoke_v2_real.py probe records real
requests/results outside the repository; it is not a second algorithm.

Current replay limits and deterministic boundary-rendering tests are recorded in
`docs/specs/2026-10-20-bcs-minutes-integration/writer-spacing-extraction-validation-20261029.md`.
The original 01/05/08 failures complete in that historical fresh run, while the whole
BCS10 stream was 7/10; later recovery replay results are recorded below, not backfilled into that run.

History-only extraction tolerance and its offline/regression verification are recorded
in `docs/specs/2026-10-20-bcs-minutes-integration/extraction-history-tolerance-validation-20261029.md`.
History tolerance changed parser acceptance, not the HTTP fields. Prior replay
results are not rerun results.

Recovery uses the same single algorithm: each model round has at most three attempts;
exhaustion or a persistence/internal error schedules durable stage retries at5..300s,
without a terminal round limit. recovery.py owns policy; processor.py owns bounded
orchestration. No domain policy is selected in the HTTP adapter. Schema4 initializes
work_queue/retry_state along with sources, views and Evidence. Queue membership commits
with ingestion; dequeue/retry-clear commits with completed stages. Periodic scans use
an indexed active queue, not full source/document history.
Each dispatch is capped at32 stages and rotates the queue for fairness beyond16 views.
Unexpected processor/scan errors are logged safely and backed off; failed metadata
writes propagate, retaining the old durable backlog. Capacity blocks without repeated
model calls and remains explicitly resumable after fixing its cause. No source skipping,
unauthorized fallback or fake checkpoint success. BCS observers also retain active
leases through transient errors; permission, policy and lease expiry checks remain.
See recovery-validation-20261029.md beside the integration spec for limits and tests.

A fresh real-model BCS10 replay after recovery completes10/10, all20/20. BCS-05
actually resumes two writer stages across three due-time dispatches (5/5/10s);
BCS-09 discards one HISTORY-only candidate as WARNING and retains two NEW evidences.
This explicit bounded stage driver is not a background-scheduler/BCS authorization E2E.
Important content omissions remain in06/07/09; completion is not semantic acceptance.
See recovery-bcs10-real-validation-20261029.md beside the integration spec.

Unified semantic acceptance lives in `minutes-verify/acceptance/README.md`:
10 public synthetic scenarios, separately testing raw-source extraction and the human/Bot
outputs from fixed gold Evidence. Explicit human criteria cover omissions, unsupported
additions, attribution, final state, conditions, citations and visibility. Unreviewed
output is pending, not passed. The offline tool tests are not a new model baseline,
and semantic judgments do not trigger online retries. Reference eligibility regression
and current test results are recorded in reference-eligibility-validation-20261104.md
beside the integration spec.
