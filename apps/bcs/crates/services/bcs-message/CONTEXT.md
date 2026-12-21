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

## Reference readers and scope changes

read_authorization_snapshot checks Session identity, current membership, role,
scope and join coordinates. If the roster differs between the two reads,
repeat the full lookup and authorization once. A missing member is denied.
Repeated inconsistency yields a retryable conflict without returning a page.
minutes_epoch invalidates derived views after a
source change. Authorization metadata omits canonical bodies. Source pages use
the existing Chat history window including supplemental events and stop at the
specified cutoff. The shared owner and Human history predicate runs before
business selection. A directed confirmation prompt is visible only in its
authorized participant view.

For classified histories up to 64 participants, each page computes Reference
reader sets in memory, at most 20 × 64 checks. Larger rosters and ordinary Chat
use same-lane history only. A new unrelated Chat participant does not reset an
existing window. Metadata checks perform no history-window pagination. A Chat
page resolves the selected Actor's window once, in 512-position batches bounded
by the history limit and the existing cap of 16,384 supplemental positions.

The per-service Chat cache holds up to 256 window starts keyed by session,
actor, participant, visibility version, anchor, limit and source version.
Membership and each row's audience are still checked on every page. Activity
labels are separate from the stored verbatim history text. Names come only
from matching authorized Session participants. Speaker IDs remain stable.
