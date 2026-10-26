# bcs-message Context

Provides GroupMessageHistoryService, including the internal `minutes_sources`
projection. Consumes service-api repository and business ports and pure domain
history/visibility helpers. No transport, concrete store, external client or env
access in production. Bootstrap injects repositories, history cutoffs and policies.

Minutes supports canonical Chat/ManagerWorker and persisted StateMachine history,
including one-shot StateMachine sources in Chat/MW; no legacy fallback. Session facade authorizes
the Human/owned-Bot view first; this service recomputes membership, owner, history
window and Human scope. MW WorkerHistory includes only owned chat and its own
task-display chat, not run_reply. Participant Human collaboration views apply
Domain/Audience over Any owner; Full retains the existing MW owner filter.
StateMachine uses runtime-history ownership (Any, no Chat join window), gated
by persistence/cutoff; Human scope still applies. Only durable business text,
node outputs, HumanInput prompts/responses and public results are included. Positive source scans are ASC session_seq with a fixed
upper head, capped at 20 rows; after=-1 is metadata-only. Skipped/hidden positions
advance the scan boundary, not Evidence counts. Model I/O belongs outside this crate.

Tests: cargo test -p bcs-message (apps/bcs workspace).

## Reference readers (source policy v3)

MinutesSource adds optional reference_readers, computed for MW/SM with the same
owner, WorkerTaskDisplay and Human scope rules as each existing participant's
source projection. This is membership-policy-bound metadata, not a new history
grant. Current-view authorization still happens first. Worker requires all Focus
readers to be covered by a Reference. Larger-than-64 participant views and all
ordinary Chat views emit no reader metadata, retaining same-lane behavior.
Membership/policy changes invalidate view keys; source v3 and the visible-limit
value are part of that key. DirectA2A/tools/run_reply stay excluded.

Costs per page: existing session/group/head/20-row reads unchanged. MW/SM add no
DB query, only <=20*64 in-memory checks. Chat does not resolve other participants'
join windows: the existing SQL history_window helper can paginate 512 rows per
query with up to 16384 supplemental rows, so a per-participant call would amplify
DB load (default limit100 can reach33 queries per anchor). Broad Chat Reference
is deferred until there is a real batch window port. Metadata-only/empty pages
add no per-reader reads. No cache, SQL migration or message-path model IO added.
