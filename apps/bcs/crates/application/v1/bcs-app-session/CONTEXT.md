# bcs-app-session Context

## Provides

- Delivery admission shares one Group/Session snapshot across candidates and
  resolves all distinct Bot-view (User, Bot) pairs through `BotAuthorityPort::roles_for`
  once. Scalar `can_manage` is not used for fanout. Errors or malformed batch
  lengths fail the entire admission closed; no partial permits are returned.

- `SessionServiceImpl`, the transport-agnostic BCN V1 Session facade.
- On create, shared launch checks the configured state-machine driver and the distinct Bot assignees of its
  compiled initial nodes (or the SessionContext leads for a context-only launch) after caller/creator authorization and before writing a Session. A missing
  registration returns `404 bot_not_found`; this is not an online/heartbeat test.
  Runtime bindings override definition-slot defaults. Human input, downstream nodes and
  unrelated members add no registration checks. Configured launches read the binding and
  definition once for preflight and again at start; distinct non-driver initial Bot IDs
  are checked in batches of 100. This does not serialize concurrent configuration or
  registration changes or make later runtime/response failures transactional.
- V1 session list summaries expose lightweight `participants` rows (bot-avatar
  plan design §5.2): identity plus THIS session's own member name snapshot
  verbatim (null allowed, session-only dynamic members included, never
  backfilled from the registry for the list) and `avatar_url` from exactly ONE
  batched display-profile read per result page
  (`BotRegistryCoreService::avatar_urls`); the list adds no member name reads.
  Detail projections keep the existing registry name backfill and fill the
  shared `SessionParticipant.avatar_url` from one batched read of the visible
  rows; create/update/member-mutation responses reuse the same fill. Human
  participants resolve null without a read, retained members of soft-deleted
  Bots keep their stored face, and avatar read failures surface as service
  errors, never a success page of null avatars.
- Human owners may change an existing owned Bot participant's auto/muted mode
  without Session management authority. This exception does not grant scope
  changes, participant insertion, or other Session management rights.
- StateMachine/ordinary-history merging uses the shared domain identity and
  newest-first projection. Durable messages take precedence across legacy IDs;
  workflow metadata does not group distinct outputs into a single chat round.
- `GroupSessionConnectionServiceImpl`, which authorizes session access before
  issuing a session-scoped Workbench WebSocket token, verifies that token into
  an immutable connection binding, and revalidates the exact bound Session at
  connect time through the V1 Session facade.
- `SessionFileApplicationServiceImpl`, which selects a Human or owned Bot
  actor, authorizes Session membership and file mutations, enriches legacy
  file commands, and orchestrates best-effort completion notifications.
- `GroupContextAddAccessGuard`, which resolves the Group/Session boundary,
  verifies current-Session membership for session/round writes and Group membership for group writes, validates the
  `{sessionId}:{round}` format, resolves preset management against an existing
  Group, and authorizes writes against the Group driver Bot.
  The underlying Group Context service owns preset and entry policies.

## Consumes

- `bcs-service-api` application, Core, repository-port, and connection-token
  port contracts.
- The existing transport-neutral Session File lifecycle service plus injected
  Session, Group, Bot Registry, and System Message service interfaces.
- Pure utility crates for asynchronous traits and JSON values.

## Allowed dependencies

- `service-api/*`
- Pure domain history identity/projection helpers in `contracts/bcs-domain`
- Utility crates such as `async-trait` and `serde_json`

## Forbidden dependencies

- `bootstrap/bcs`
- `adapters/*`
- Concrete `plugins/*` in production code
- Direct environment or transport access

## Configuration

- Bootstrap injects `state_machine_history.persistence_enabled` and
  `message_history.state_machine_cutoff_timestamp` into both history entry points.
  Enabled Sessions with original `created_at >= cutoff` read frozen content from
  MessageRepo only; the StateMachine facade keeps its runtime source for older
  Sessions or disabled persistence. The cutoff defaults to 0; selected message
  reads never fall back or backfill. In Chat/ManagerWorker, ordinary history keeps
  its own cutoff and owner filters. Full/Bot views never gain a runtime merge:
  an already-selected ordinary MessageRepo path remains unchanged. Participant
  views use the StateMachine facade for their existing scoped snapshot merge.
  If ordinary history uses native fallback, the StateMachine cutoff controls
  replacing its workflow entries with durable rows. Authorization is unchanged.
  Configuration changes require restart; the removed `read_source` is rejected.

- The composition root injects Session and connection-token service
  implementations.
- This crate must not select implementations or inspect environment variables.

## Runtime ownership

This crate owns V1 Session, Session File, and the public Group Context
resource-membership gate for adds. The Group Context gate reads the persisted Session
at request time so dynamically invited Session participants remain allowed;
Group Context storage and field-policy semantics stay in the Group Context
application service. For files, it enforces membership and the
owner-or-owning-Human mutation rule before storage mutation, and sends
completion notification only after a successful lifecycle transition. Delivery
adapters may translate HTTP and WebSocket requests into these contracts but
must not reimplement session/file authorization or token policy.

## Tests

- `cargo test --package bcs-app-session --manifest-path src/bcs/Cargo.toml`
- `cargo check --package bcs-app-session --all-targets --manifest-path src/bcs/Cargo.toml`

## Optional online minutes

SessionMinutesServiceImpl consumes the authorized SessionMessageService source
projection and MinutesWorkerPort. It manages at most 16 process-local, renewable
30-minute observation leases. Reads reauthorize before/after obtaining stored
Markdown; periodic ingest rechecks policy before supplying sources. No LLM I/O,
HTTP types or concrete Worker clients here. Tokio timers run outside locks.
BCS restart requires explicit lease renewal; Worker checkpoints survive separately.
Transient source/Worker failures retry at15/30/60s for the remaining lease rather
than ending observation after five failures. Authorization/policy/NotFound failures
still terminate the lease. Logs contain only a safe view tag/count, not error bodies.
No new per-tick reads: one metadata authorization projection plus one <=20-row page
projection, with existing per-projection metadata/join-window reads unchanged.
Tests include online_minutes.rs (paused-time outage/revocation recovery) and the
existing Session authorization contracts.
Human minutes derived keys bind tail-blocks-v1-n12-collaboration-v3, isolating the
source-mapped bounded-context writer from earlier results. No new history reads,
BCS schema/config or permissions change. Deploy with Worker schema4 and a fresh
Worker database; retain the previous Worker database/config for rollback. Bot
brief keys and matter-handover-v1 are unchanged. bot_brief_authorization.rs also
asserts the exact human view binding and stable rereads.

## Explicit Bot historical brief

BotBriefServiceImpl fixes B and buffers at most 100 pages / 2000 scanned rows /
512 KiB of target-authorized source text. It revalidates policy per page and
before Worker ingestion and checks before/after reads. SelfBotBriefServiceImpl
uses existing BotSelf credential verification, checks registration and rechecks
the token after the operation. No fabricated Gateway principal, LLM I/O,
join barrier, automatic delivery or long-lived observer lease. Snapshot identity
binds environment, target Bot, policy, algorithm and B. Tests: bot_brief.rs and
bot_brief_authorization.rs.

Selected Bot snapshots now bind BOT_BRIEF_PROTOCOL (matter-handover-v1) into
the derived key and reject mismatching Worker results. Not-started responses
report the selected protocol without reading a legacy result. No source-policy,
visibility, pagination or observation-lease change.

Historical debug preview adds BotBriefService.prepare_after(query,message_id).
The marker must occur in target-authorized business source pages; no membership
mutation or new grant. Reuses the <=100-page /2000-position /512KiB buffer, clamps
all pages to the inclusive cutoff, and rechecks policy before Worker ingestion.
Unknown/hidden markers never start Worker. At most the same100 source scans and
per-page metadata checks as normal prepare; no per-message ID DB lookups added.
