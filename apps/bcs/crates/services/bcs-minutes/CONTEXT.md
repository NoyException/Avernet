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

`MinutesCoreService::document` returns the committed `MinutesDocument` directly.
Move the stored fixed prefix and then the current tail into `blocks` without
concatenating a second body. Positions are citation keys within a revision.
Progress watermarks and evidence counts remain in `Progress`; do not derive them
from the number of visible blocks. The [Session facade](../../application/v1/bcs-app-session/src/minutes.rs)
rechecks the selected view and reports coverage for both reads and renewals.

The tail-blocks-v2 writer validates every prior active ID and every new ID.
An omitted active ID requires an explicit allowed replacement from the new
batch. The engine nominates immediate same-speaker corrections with a linked
prior source only when a single active claim uses that primary event.
If several facts share an utterance, keep their IDs and allow corrected
wording to cite both dates. Exact duplicates still require the same
occurrence. The [writer](src/writer.rs) lists new and non-releasable active IDs
as `REQUIRED_EVIDENCE_IDS`. Only batches with a candidate get a release example.
An ID exclusive to the visible frozen window can only be introduced alongside
an update in the same block. Once part of the active tail, a joint reference
can be carried forward. Never deduplicate paragraphs by text alone.

The [human writing prompt](src/writer_system.txt) treats the complete editable
suffix as a draft. Regroup related prose across checkpoints, including a
comparison with just one shared attribute. Lead each topic with its decision or
constraint and comparison, then give only additional risks and actions. Keep lengthy
qualifications in a list, and preserve the union of the supporting citations.
A heading and its table form one citation unit. Formatting preferences must not
force invented cells, reject valid prose or make a frozen table editable.

`TAIL_BLOCKS` is the only copy of the editable Markdown in a writer request.
`SHARED_WITH_FIXED` identifies active evidence IDs also cited by the actual
`READ_ONLY_WINDOW`, in extraction order. Keep the editable details, not a
second copy of the already published table or lead-in. Shared support alone
neither releases an ID nor proves two claims equivalent. `SAME_MESSAGE_GROUPS`
groups two or more editable IDs with the same single primary event, excluding
context-only links, multi-primary claims and archive-only IDs. Both hints use
already-loaded evidence and are optional. Neither may shrink the selected
window, drop updates, displace retry guidance or exceed the budget.

The [layout pass](src/writer/layout.rs) runs after validation and before the
12-line cut. It moves a headed comparison ahead of adjacent, individually
headed unordered lists only when distinct row names match in order and the
lists cover exactly its IDs from one primary event. It never sorts all topics.
It compares top-level tables in the actual read-only window and editable
reply by ordered cells and the exact evidence set. A redundant copy can be
removed only without losing any active support or merging Markdown units.
A different nonempty heading may carry a fact, so require a retry rather than
discard it. For a same-message extension of a visible frozen table, omit
unchanged columns only with matching heading, distinct labels, matching
ordered row keys and all baseline IDs carried forward. Keep new/changed
columns and the object key; skip ambiguous, escaped or ragged layouts.
Recheck boundaries, support and capacity before freezing. No extra
reads, persistent fingerprints, or changes to previously fixed blocks. New
occurrences and semantically similar rewrites still need human review.

The [extraction prompt](src/extract_source_complete.txt) asks for the substance
of each new long report, even alongside corrections. Keep additional details
separate from the main claim; do not infer approval from a courtesy reply.
This is a quality hint, not an assertion that the model extracted every row.

[Grounding](src/grounding.rs) is a lexical rejection check, not an entailment
proof. `focus5-tail12-v10` prevents reuse of drafts from before this change.
Check Extract against cited sources and changed writer blocks against only the
selected Evidence. Check the raw repair claim against the original and each
changed block against its own cited original or fully cited prior units. Missing
server input is `Invalid`, not an empty support set or a model failure.
The check distinguishes explicit action states, inclusion targets, quantities,
and simple table rows with unit-bearing headers. It ignores list ordinals and
sampling labels. Limit named-row matching to 256 pipe lines per block; reject
larger comparisons. Ambiguous objects, inferred conditions, alternative wording
and chronology still need human review. No extra storage reads or model calls
are made by the validator itself.

After a rejected model attempt, the planner prefers a keep-all recovery instruction
if it fits the original budget. Reproduce unrelated editable units with their
citations and edit related ones in place; returning only a patch can drop an
entire older table. Never include the rejected answer or change authorization,
deadlines or validation rules. Human attempts are separate claims; use the
[recovery policy](src/recovery.rs) below after persistent failure. [Tests](src/tests.rs) cover frozen-only and mixed
copies, corrections, retained IDs and recovery.

[Bot handover guidance](src/brief_matters_system.txt) distinguishes missing
information from an explicitly assigned action or blocker. A withdrawal does
not implicitly cancel someone else's decision. The [parser](src/brief.rs) checks
numbers, units and recognized action states against each summary or remaining
item's own cited statements and details. A subject may use the union of its
matter's citations, never another matter. Reject unsupported output as
`ModelInvalid` before publishing; Bot views use `native-handover-v3`. This
narrower check does not require every number to survive or apply the human
table and condition rules to compressed handovers. Review omissions, object
assignment and action ownership separately. Keep version
constants in the service API aligned with the [online minutes contract tests](../../application/v1/bcs-app-session/tests/online_minutes.rs).

For ViewChanged the engine discards the in-flight result and requests an
atomic transfer of the human observation. The store determines the deadline
at transfer time. A revoked claim expires without a successor. Regression
coverage lives in the online_minutes and conformance_minutes tests.

After all evidence batches return, order writer inputs by numeric extraction
position before splitting updates and support. Preserve document block order.
The long_writer_requests_match_across_memory_and_sqlite test in bcs-app-session
compares the serialized model request for each of 13 rounds.


### Human recovery boundary

Human jobs use `native-tail-v9`. Three model attempts at the same checkpoint
shrink extraction from at most 5 to 2 to 1 targets and writing from 2 to 1.
Keep the first excluded row as a watermark fence. Treat an uncited long
report or a numeric correction with a recognized change cue as a reason to
retry, not proof of its meaning. Short acknowledgements may still yield no
claims. Storage, authorization, source and lease errors never count as model
failures. A view-local 60-second cooldown applies only after three consecutive
model availability failures; a malformed reply is not an outage.

After three extraction failures at one checkpoint, outside cooldown, try one
raw-message repair. Send the exact authorized message and current editable tail;
drop the optional read-only context first if needed. Repair uses the same claim
binding and tail validator as Extract and Write, with no release candidates.
If the repair reply is rejected or the model is unavailable, the next claim
reauthorizes before preserving a source-only reference. Exhausted writing uses
the next validated Evidence instead. Never store a rejected model answer.

`ModelCapacity` is a local request-budget limit: only the planned human paths
may preserve a cited source or Evidence without sending an oversized request.
Hard source/job `Capacity` remains `blocked`. `Storage`, `Invalid` and `Fatal`
escape to task supervision without a content fallback or retry checkpoint.
Only `ModelInvalid` and `ModelUnavailable` count against the model budget.
An empty filtered interval advances only to the scanned watermark, not the head.

Oversized human sources keep a deferred identity instead of copying or truncating
the body. The dispatcher can request one exact authorized source page for
extraction or raw repair; the hydrated body is request-local and is not persisted
in derived rows. When it exceeds the extraction window, the prompt carries
six bounded labelled slices (`1/6` through `6/6`) from the beginning, middle and end. This is an attempt
at coverage, not a completeness guarantee, and the citation facade rehydrates
the exact original again before returning it to a reader. The block, bindings and
watermarks must commit together. Isolate a failed item, even when its neighbour
is also deferred. Only during cooldown can up to five records share a source-only
transaction, each with its own block and source. Bot snapshots do not degrade.

Writer and Repair use the same fixed-window filter (at most 64 and 32 blocks
respectively). Neither may see recovery blocks. A source-only gap also cuts
off earlier extraction history and fixed context: unseen
qualifications could invalidate older facts. This deliberately loses context
rather than linking across an unprocessed turn. The reader can still inspect
both sides. Recovery blocks stay fixed; automatic rewrite is not implemented.
See [application regressions](../../application/v1/bcs-app-session/tests/online_minutes/recovery.rs)
and [checkpoint tests](../bcs-minutes-store/tests/conformance_minutes/recovery.rs).
