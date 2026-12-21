# bcs-session-store Context

The memory and database implementations own Session state, membership,
authorization snapshots and the transactional outbox for optional join briefs.
They implement the Session repository and MinutesJoinRepoPort. SQL uses the
BCS database plugin. No LLM or delivery client runs inside a membership write.

Both participant-add paths record the join ID, Bot, role, policy and committed
sequence only for a new Bot in an enabled Session. Removing the Bot or disabling
the policy invalidates pending grants. A rejoin has a fresh ID even at the same
sequence. Changes affect authorization and private delivery. Run the Session
repository and conformance_minutes_joins tests on both supported SQL dialects.

The membership snapshot binds role, effective mode, message scope and visibility
version. SQL composition supplies the Chat limit, strategy cutoffs and state
machine persistence flag via with_minutes_history. A missing configuration
disables grants. The projection version and these settings must match at
lookup and transition, including the first claim after a restart.

The ready-to-sending transition checks the admission window under the write
lock. MySQL locks the join by primary key first, then samples the database
clock in the conditional update. SQLite starts an immediate write transaction.
Memory checks the clock inside its write guard. Keep application and database
clocks synchronized. The conformance_minutes_joins tests hold a real write
lock across expiry and verify single consumption of a live grant.
