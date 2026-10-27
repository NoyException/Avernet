# Minutes Worker Context

Optional single-process Python worker for Chat Evidence and human-readable minutes.
BCS owns raw message truth, authorization and source order. The worker consumes only
host-authorized bounded pages via an authenticated loopback API. It never queries
BCS databases, stores Bot runtime credentials, routes messages or decides audience.

Uses the selected Focus5 extraction prompt and matched-example full-tail writer,
with a single editable structural N12 tail and append-only fixed Markdown. No Fact,
Relation, semantic judge or dynamic chapter pass. A separate fixed-cutoff Bot brief
job reuses authorized Evidence extraction, then the protocol-bound one-shot matter prompt (legacy handover-v1 jobs retain
their four arrays); it never runs the human tail writer. Brief bindings/results persist in
the additive brief_jobs table. No credentials, auto-join barrier or chat delivery.

State belongs to this worker's SQLite store. Writes fail visibly; ingestion and
processing checkpoints commit separately, with no transaction during model I/O.
Single process only; BCS observer leases are process-local and must be re-enabled
after a BCS restart. Runtime files and credentials must stay outside source control.
Tests: python3.12 -m unittest discover -s tests (from apps/minutes-worker).

Opt-in compare_brief_status_real.py uses frozen Evidence and the production
payload builder to compare prompts and single/multiple chronological user
messages in one request. These are experiments, not default writer changes.

New Bot snapshots use matter-handover-v1: subject, summary and remaining per
matter. Matters are transient handover groupings, never source Events or Facts.
The additive brief_jobs.protocol upgrade preserves legacy pending/ready jobs.
Prompt/format errors retry finitely; no semantic repair. Human tail writing is unchanged.

## Trusted Reference candidate (2026-10-22)

The extraction strategy can be selected at bootstrap with --extraction-policy;
new views persist that choice and previously extracted pre-upgrade views bind to
same-lane-v1. The old default remains unchanged after the paired review found important unsupported completion and stale-state defects. The main candidate remains the development baseline. The opt-in
balanced-source-v2 prompt uses only host-authorized sources, with all-reader
containment rather than parsing lane strings: latest 10 safe references plus
older same-lane up to 5 (max 15 / 32 KiB). A bounded 200-source lookback fails
visibly if it cannot establish the promised safe window; no silent truncation.
Missing reader metadata stays same-lane-only. The host enables readers for MW/SM groups of at most64 participants; ordinary Chat remains same-lane to avoid multiplying paginated join-window queries. No Fact/Relation/semantic judge is
added. Test capture utilities may read an explicitly selected live SQLite Session
read-only; the production worker still never accesses BCS storage.

## Continuous Focus experiment and local demo

balanced-contiguous-v3 keeps the same prompt/budgets/readers as v2 but extracts
contiguous lane+reader runs within each five-source batch. Earlier runs become
safe Reference for later runs; all extraction writes still commit atomically per
batch, then Evidence drains in source order. At most5 extraction calls per batch,
no extra model judge or DB-source access. Paired22-stream real-model experiment
selected v3 for the opt-in WAIC demo, retaining v2 for rollback; the generic server
default stays legacy and existing views keep their stored policy.

## Independent-matter prompt experiment (2026-10-26)

This experiment branch changes only extract_source_complete.txt: separate independently
updatable matters and completion states, keep conditions with actions, and make
statements substantive. Four Evidence types, citation validation, visibility,
Focus/reference budgets, full-tail writer and fixed N12 behavior are unchanged.
Not deployed or promoted. Baseline snapshot commit: 96510d177. Opt-in
compare_matter_extraction_real.py runs frozen inputs in isolated arm processes,
records actual requests/replies and uses the unchanged production Runtime.

The stage-v2 refinement freezes v1 at dc8b8aed6 and changes two prompts together:
NEW-stage-based matter extraction and stage-aware human writing. It is an overall
candidate comparison, not a single-factor causal ablation. Citation/schema,
reference budgets, chronological processing and fixed/editable mechanics remain
unchanged. The paired runner binds both prompt hashes and can select explicit
writer prompts per arm. Old and refined Evidence remain available for a later
permission-filtered retrieval comparison; no retrieval/Fact feature is added here.


Stage-v2 decision: retain the v1 extraction AND writer assets (dc8b8aed6).
The paired real-model refinement lost important BCS-02 findings and added a
BCS-06 protocol failure. A separate byte-identical frozen-Evidence writer
comparison reduced erasure/stale waiting in some cases, but introduced an
identity attribution error. Stage-v2 prompts remain reproducible at 9f2d14240;
no online default or service changed. See the experiment decision and retrieval
comparison design in docs/specs/2026-10-26-matter-stage-refinement/.

## Opt-in history retrieval prototype (2026-10-26)

retrieval.py is a pure, snapshot-bound lexical retrieval library; it is NOT wired
into Runtime, the HTTP server, BCS routing or live Bot tools. Two local entry
points (RetrievalTurn.automatic/search_history) share projection, relation closure,
whole-group budgets and chronological rendering. The caller/host owns grants,
cutoff, contiguous processed position and actually visible context. No lane ACL
inference, database reads, persistent cache, vector service or model judge.

retrieval-snapshot-v1 accepts Fact members and source-supported Relation basis.
Legacy free-text-only relations fail validation rather than gaining implicit
visibility. Global Fact representative text/embeddings are never consumed.
Use rendered_context, not diagnostic payload(), as the model-visible memory;
the payload is for host/debug tooling. Conservative context dependencies must
also be authorized. See docs/specs/2026-10-26-retrieval-injection/implementation.md.

## Frozen retrieval budget ablation (2026-10-26)

Budget.max_groups=None is an intentional opt-in character-only group policy,
exposed by --no-group-limit (mutually exclusive with --max-groups). It does NOT
remove character/whole-component/visibility/expansion safety constraints. The
library and CLI defaults remain5; live extraction, writing and Bot injection are
unchanged. compare_retrieval_budget_real.py freezes the prior9 paired snapshots
and29 source-grounded query points before36 new answers. report_retrieval_budget.py
recomputes request/input/core hashes and requires explicit manual per-point grades.
Character-only is retained as the next experiment's main candidate, not deployed:
important-point memory pass25→27/29 atomic and22→27/29 matter, but BCS-02 conditions
still miss and answer simplification persists. Both frozen BCS relation sets are
empty; no Relation benefit is claimed. See retrieval-budget-ablation/decision.md.

## View-local Fact/Relation foundation candidate (2026-10-26)

fact_relations.py is an opt-in pure protocol candidate, not a runtime pipeline.
Start with visible_snapshot BEFORE any merging; do not project a global cluster
through hidden members. Whole-Evidence equivalence only, preserve all members and
singletons. Relations carry both-endpoint basis, explicit source order and short
scope in separate fact-relation-candidate-v1; never silently downcast to legacy
retrieval-snapshot-v1 or discard scopes. No live database, API, writer or default changes.
Real two-grain experiment found3 important overmerges in the original atomic arm,
1 safe merge in matter-v1, and zero real BCS relations despite supplying originals.
Moving Fact IDs inline did not improve relations. Neither candidate is promoted;
P3 is deferred. See fact-relation-foundation/decision.md and separate local report.

## Direct Evidence relations candidate (2026-10-26)

`evidence_relations.py` classifies one host-selected authorized Evidence pair,
without constructing, consulting or emitting Fact clusters. Three relation classes
(duplicates, scoped newer→older supersedes, scoped symmetric conflicts_with),
plus none as a non-edge outcome. No mutation, collapse, propagation or online wiring.
The fixed-pair real-model test found the BCS05 field correction in both grains,
but whole-equivalence precision was only2/8 atomic and2/5 matter, with an additional
matter false revision of an unresolved hypothesis. Preserve this structural candidate,
not a default promotion. These selected-pair metrics are not discovery/graph recall;
real conflict support is zero and synthetic results are separate. See
`docs/specs/2026-10-26-evidence-direct-relations/` for protocol and decision.

## Active-constraint ledger candidate (2026-10-27)

constraints.py stores immutable per-requirement versions and explicit source-bound
replacement/withdrawal records. Authorization precedes retirement; invisible changes
never retire public versions, and multi-target edges project each visible target.
constraint_updates.py provides a one-call batch write protocol, not a production API.
No Fact merging, implicit expiry, semantic repair, runtime DB or live injection added.
Real sequential stress testing found proposal/repost/private-premise handling worked,
but requirement atomization, descriptive-report promotion and cross-view ancestor
coverage failed. Keep opt-in; no default promotion. All-authorized offline ingestion
plus projected readers does not validate multi-view online writing or revocation replay.
See docs/specs/2026-10-27-active-constraints/ for design, contract and retained failures.

## Chronological constraint-item candidate (2026-10-27)

constraint_items.py and constraint_item_updates.py are a parallel opt-in candidate:
immutable per-item complete versions, no replaces/ancestor edges. Authorize version
basis and each claim first, then choose latest visible state; empty claims withdraw,
multiple claims mean unresolved alternatives. Visible alternatives are one budget unit.
Matched fresh graph/items real calls fixed cross-view ancestor stale-value examples,
but compatible claims were misused as conflicts and BCS still lost real requirements;
one atomic stream exhausted finite JSON retries. Keep as next main structural candidate,
not an online default. No Fact, new DB, network API or runtime injection introduced.
See docs/specs/2026-10-27-constraint-item-versions/ for protocol and retained failures.
