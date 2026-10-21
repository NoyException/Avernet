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
