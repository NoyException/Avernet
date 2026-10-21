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
