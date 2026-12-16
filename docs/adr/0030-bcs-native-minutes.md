---
status: proposed
---

# Run asynchronous minutes processing inside BCS

## Context

At `4912f218f`, the BCS bootstrap connected Session services to a [Python Worker](../../apps/minutes-worker/CONTEXT.md)
over HTTP. Session membership, visibility, message order and Bot delivery live in
BCS. Automatic delivery after a Bot joins must respect the exact membership
occurrence and the Bot's current access, including changes during generation.

## Decision proposed

BCS owns a native Rust worker. Persist work in BCS and run source reads,
Evidence extraction, writing, brief preparation and delivery asynchronously.
Reuse the [LLM Plugin API](../../apps/bcs/crates/plugin-api/bcs-llm-api/src/lib.rs)
and the existing delivery system. Retain Python for offline evaluation only.

Human minutes record significant statements and changes with attribution and
citations. A statement establishes what its speaker said. It does not establish
the truth of the underlying claim. The optional join brief has its own audience
and a fixed cutoff. Both products inherit source access restrictions.

## Alternatives and consequences

Keeping the HTTP Worker would retain a second runtime and credential boundary.
Group Context KV has a different audience model and value limits. Synchronous
extraction would expose chat and admission to model latency and outages.

The native worker shares BCS resources, so it needs bounded concurrency,
durable recovery, isolated storage and stale-write protection. Cutover requires
new BCS migrations and authorized replay. Existing Worker state stays isolated
for rollback. The [working implementation](../specs/2026-12-15-bcs-native-minutes/implementation.md) binds handovers to eligible private delivery frames. This ADR remains proposed pending review. The [specification](../specs/2026-12-15-bcs-native-minutes/spec.md)
and [migration plan](../specs/2026-12-15-bcs-native-minutes/plan.md) define the
verification and rollout criteria for BCS and Frontend Nextgen.
