# bcs-minutes Context

## Context Boundary

```yaml
purpose: Plan and validate asynchronous minutes and private Bot handovers.
provides:
  - MinutesEngine
  - JoinService
consumes:
  - MinutesRepoPort
  - MinutesJoinRepoPort
internal_dependencies:
  - bcs-service-api
```

The engine advances one bounded step at a time. It prepares model inputs and
validates typed responses against authorized dependencies. The Session
application owns model execution, authorization and scheduling. This crate
has no transport, runtime configuration or direct database dependency.

### Change impact

Prompt and algorithm revisions change both historical attribution and snapshot
reuse. Update the version bindings in bcs-app-session and run the engine tests
and the minutes-store checkpoint contract before changing either.

The tail-blocks-v2 writer validates every prior active ID and every new ID.
An omitted active ID requires an explicit allowed replacement from the new
batch. The engine nominates immediate same-speaker corrections with a linked
prior source only when a single active claim uses that primary event.
If several facts share an utterance, keep their IDs and allow corrected
wording to cite both dates. Exact duplicates still require the same
occurrence. Frozen references do not have to be repeated. Keep the version constants in the service API aligned
with the native minutes acceptance probes in bcs-app-session.

For ViewChanged the engine discards the in-flight result and requests an
atomic transfer of the human observation. The store determines the deadline
at transfer time. A revoked claim expires without a successor. Regression
coverage lives in the online_minutes and conformance_minutes tests.

After all evidence batches return, order writer inputs by numeric extraction
position before splitting updates and support. Preserve document block order.
The long_writer_requests_match_across_memory_and_sqlite test in bcs-app-session
compares the serialized model request for each of 13 rounds.
