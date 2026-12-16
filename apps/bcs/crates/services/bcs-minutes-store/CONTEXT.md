# bcs-minutes-store Context

## Context Boundary

```yaml
purpose: Store private projections with ordered, lease-fenced checkpoints.
provides:
  - MemoryMinutesRepo
  - SqlMinutesRepo
consumes:
  - MinutesRepoPort
  - DbPlugin
internal_dependencies:
  - bcs-service-api
  - bcs-db-api
```

Environment and authorized view partition jobs and rows. A transaction checks
the unexpired lease generation and stores the progress and corresponding rows.
Source identity suppresses replays within a view. The Session repository owns
the policy and membership outbox so an add and its intent share a transaction.

### Change impact

A storage change affects resume, membership isolation and both types of
generated output. Run tests/conformance_minutes.rs on memory, SQLite and a
disposable MySQL database, including failure and stale-claim cases.

An authorized repeat POST for the same manual preview resumes a blocked
checkpoint with its sources intact. For an expired preview it increments the
generation and clears progress and derived rows in one transaction. Concurrent
repeats cannot clear the new job. Automatic snapshots, completed previews and
transient backoff deadlines stay unchanged.

An observer that times out releases only its own lease generation, preserving
the committed positions, due time and any concurrent extension of the deadline.
An expired observation cannot publish new rows.

For a newly authorized human view, move_observation checks the previous key,
owner, generation, lease and observation deadline. One transaction retires
that claim, reads the deadline under the same lock and renews the destination.
A new destination starts empty. An existing destination retains its own
checkpoint, lease and any later deadline. A POST serialized after retirement
can wake the old key for fresh authorization. Memory uses one mutex for the
same operation. A failed upsert rolls the whole transfer back.
