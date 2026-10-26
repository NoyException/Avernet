# Historical Bot brief preview

Status: approved (user requested implementation, 2026-10-22).

## Behavior

A debug action inside the live minutes sidebar selects an existing Session Bot and
one durable business message in that Bot's authorized history. It previews the
same Bot handover text with an inclusive cutoff at that message. It does not join,
invite, dispatch to or grant new history to any Bot. The current owning Human / Bot
and target membership checks remain authoritative. It is a time-travel cutoff
under **current** visibility, not reconstruction of historical membership.

POST the existing OpenAPI bot-brief route with bot_id and after_message_id starts
an exact-cutoff job. Without that parameter POST retains current-head behavior.
GET retains cutoff_seq. Native BotSelf POST semantics are unchanged. Marker must
be a target-authorized durable business source; hidden, nonbusiness and unknown
markers fail without contacting Worker. No raw DB or credentials enter frontend.

Application resolves marker while collecting the existing bounded ASC projection:
at most100 pages /2000 scanned positions /512KiB visible bodies. Only <=marker
sources are ingested. Policy is checked per page and before each ingestion; result
binding and authorization are checked before/after every read. A final page may
scan past marker internally but no future body enters Worker. Existing keys are
policy+protocol+cutoff-bound. UI polls the **returned fixed cutoff**, never starts a
new head job per poll. Polls every3s, at most120 reads; stops at ready/error/timeout,
on parameter change or unmount. Failure hides prior private Markdown. Pending is
not empty. UI can refresh/paginate current authorized messages, bounded100 per page.

## Acceptance criteria

- Selected marker is inclusive; later sources do not reach Worker even if head grows.
- Unknown/hidden/nonbusiness marker, invalid identity or changed policy fails closed.
- Switching Session/Bot/message immediately hides prior result and ignores late replies.
- Pending snapshot is shown as pending, never as an empty-history result.
- Preview has no membership or chat-send side effect and shows the visibility caveat.
- Unparameterized prepare and existing BotSelf API remain compatible.

## Deployment

Keep both extraction candidates version-bound. Compare fresh real-model outputs
before selecting the opt-in demo version. Do not relabel existing derived views;
use a new Worker database for demo and retain the old database for rollback.
