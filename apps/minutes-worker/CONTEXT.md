# Minutes v2 context

This branch contains one selected algorithm, specified in
minutes-verify/docs/方案v2.md and pinned by algorithm.json.

BCS owns source truth, order and authorization. The Worker consumes bounded,
host-authorized pages; it does not read BCS databases or infer audience from lane
strings. Extraction uses contiguous visibility runs inside Focus5 and the latest10
safe references, supplemented to5 same-lane sources (at most15). Reference has a
32KiB text budget; long messages retain their beginning/end with an explicit omission.
Counts are soft under budget pressure. Serialized extraction messages stay within96KiB,
Focus is never excerpted, and actual Reference IDs/ranges appear in degraded requests.

The human writer makes independent full-tail calls, maintains one structural N12
editable tail and append-only fixed text, and drains all sources on completion.
Bot summaries use only matter-handover-v1 with source-bound summary and remaining.
No alternate extraction strategies, four-column handover or protocol fallback.

Current constraints use immutable complete item versions and authorization before
latest-version selection. The selected writer prompt and item semantics are from
777b6deea. History retrieval searches authorized Evidence directly with BM25 and
whole-record character budgets. No Fact grouping or relation graph is used.

Worker state is SQLite schema2; start with a fresh database, never reuse experiment
state. Persistence failures are errors; no network transaction or semantic repair.
Constraint updating/retrieval remain library functions, not BCS round hooks or Bot
tools. Online APIs cover live minutes and explicit fixed-cutoff Bot summaries.

Tests: PYTHONPATH=apps/minutes-worker python3.12 -m unittest discover
-s apps/minutes-worker/tests. The explicit smoke_v2_real.py probe records real
requests/results outside the repository; it is not a second algorithm.
