use bcs_db_api::{DbPlugin, DbStatement};
use bcs_db_local::LocalSqliteDbPlugin;
use bcs_service_api::{
    Participant, ParticipantRole,
    core::minutes::{JOIN_HANDOVER_MS, MinutesJoin},
    port::repo::{NewSessionParams, SessionRepoPort},
};
use bcs_session_store::{MemorySessionRepo, MySqlSessionStore};
use std::sync::Arc;

#[path = "../../../test-support/authority_mysql_chain.rs"]
mod mysql_chain;

async fn contract(repo: Arc<dyn SessionRepoPort>, db: Option<&dyn DbPlugin>) {
    let session = "grp:abcdf123";
    let worker = |name: &str| Participant::bot(name, ParticipantRole::Worker);
    let policy = repo.clone().minutes_joins().unwrap();
    repo.create(
        "grp",
        NewSessionParams {
            id: Some(session.into()),
            participants: vec![worker("initial")],
            ..Default::default()
        },
    )
    .await
    .unwrap();
    bcs_test_support::contract::minutes::minutes_join_repo_port_contract_tests(
        policy.as_ref(),
        session,
    )
    .await;
    assert!(!policy.policy(session, None, None).await.unwrap());
    repo.add_participant(session, worker("off")).await.unwrap();
    assert!(policy.pending(10).await.unwrap().is_none());
    if let Some(db) = db {
        db.execute(DbStatement::new(
            "UPDATE bcs_group_sessions SET current_msg_seq=44 WHERE session_id='grp:abcdf123'",
        ))
        .await
        .unwrap();
    }
    assert!(
        policy
            .policy(session, Some("tenant-a"), Some(true))
            .await
            .unwrap()
    );
    assert!(policy.pending(10).await.unwrap().is_none());
    repo.add_participant(
        session,
        Participant::human("human_a", ParticipantRole::Observer),
    )
    .await
    .unwrap();
    repo.add_participant(session, worker("off")).await.unwrap();
    assert!(policy.pending(10).await.unwrap().is_none());
    repo.add_participant(session, worker("joining"))
        .await
        .unwrap();
    let first = policy.pending(10).await.unwrap().unwrap();
    assert_eq!(first.tenant.as_deref(), Some("tenant-a"));
    assert_eq!(first.cutoff, if db.is_some() { 44 } else { 0 });
    repo.add_participant(session, worker("joining"))
        .await
        .unwrap();
    assert_eq!(policy.pending(10).await.unwrap().unwrap(), first);
    assert!(
        policy
            .advance(&first, "scheduled", "key", i64::MAX)
            .await
            .unwrap()
    );
    assert!(
        !policy
            .advance(&first, "scheduled", "key", i64::MAX)
            .await
            .unwrap()
    );
    assert!(policy.pending(10).await.unwrap().is_none());
    repo.remove_participant(session, "joining").await.unwrap();
    assert!(policy.current(session, "joining").await.unwrap().is_none());
    repo.add_participant(session, worker("joining"))
        .await
        .unwrap();
    let second = policy.current(session, "joining").await.unwrap().unwrap();
    assert_eq!(second.cutoff, first.cutoff);
    assert_ne!(second.id, first.id);
    assert!(!policy.policy(session, None, Some(false)).await.unwrap());
    assert!(policy.policy(session, None, Some(true)).await.unwrap());
    assert!(
        !policy
            .advance(&second, "ready", "key", i64::MAX)
            .await
            .unwrap()
    );
    assert!(policy.current(session, "joining").await.unwrap().is_none());
    assert!(policy.pending(i64::MAX - 1).await.unwrap().is_none());
    repo.add_participant(session, worker("latest"))
        .await
        .unwrap();
    repo.delete(session).await.unwrap();
    assert!(policy.current(session, "latest").await.unwrap().is_none());

    let ready = ready_grant(&repo).await;
    assert!(ready.within_handover_window(ready.created + JOIN_HANDOVER_MS - 1));
    assert!(!ready.within_handover_window(ready.created + JOIN_HANDOVER_MS));
    let consume = || policy.advance(&ready, "sending", &ready.view, i64::MAX);
    let (a, b) = tokio::join!(consume(), consume());
    assert_ne!(a.unwrap(), b.unwrap(), "exactly one send can claim a live grant");
    assert_eq!(policy.current(&ready.session, &ready.bot).await.unwrap().unwrap().phase, "sending");
}

async fn ready_grant(repo: &Arc<dyn SessionRepoPort>) -> MinutesJoin {
    let session = repo.create("grp", Default::default()).await.unwrap().id;
    let joins = repo.clone().minutes_joins().unwrap();
    joins.policy(&session, None, Some(true)).await.unwrap();
    repo.add_participant(&session, Participant::bot("target", ParticipantRole::Worker)).await.unwrap();
    for phase in ["scheduled", "ready"] {
        let grant = joins.current(&session, "target").await.unwrap().unwrap();
        assert!(joins.advance(&grant, phase, "view", i64::MAX).await.unwrap());
    }
    joins.current(&session, "target").await.unwrap().unwrap()
}

fn wall_ms() -> i64 {
    std::time::UNIX_EPOCH.elapsed().unwrap().as_millis() as i64
}

// A second connection holds the write lock until after the deadline. Sampling
// NOW() in the same MySQL statement that waits for the lock would be too early.
async fn expiry_while_locked(
    repo: Arc<dyn SessionRepoPort>,
    db: &dyn DbPlugin,
    sqlite_lock: Option<&LocalSqliteDbPlugin>,
) {
    use mysql_async::prelude::Queryable;
    let mut grant = ready_grant(&repo).await;
    let joins = repo.minutes_joins().unwrap();
    let mut mysql_lock = if sqlite_lock.is_none() {
        let url = std::env::var("BCS_TEST_MYSQL_URL").unwrap();
        Some(mysql_async::Conn::new(mysql_async::Opts::from_url(&url).unwrap()).await.unwrap())
    } else {
        None
    };
    let deadline = wall_ms() + 500;
    grant.created = deadline - JOIN_HANDOVER_MS;
    db.execute(DbStatement::with_params(
        "UPDATE bcs_minutes_joins SET created_ms=? WHERE env='dev' AND join_id=?",
        vec![grant.created.into(), grant.id.as_str().into()],
    )).await.unwrap();
    if let Some(conn) = mysql_lock.as_mut() {
        conn.query_drop("START TRANSACTION").await.unwrap();
        conn.exec_drop("SELECT join_id FROM bcs_minutes_joins WHERE env='dev' AND join_id=? FOR UPDATE",
            (&grant.id,)).await.unwrap();
    } else {
        sqlite_lock.unwrap().execute(DbStatement::new("BEGIN IMMEDIATE")).await.unwrap();
    }
    let remaining = deadline - wall_ms();
    assert!(remaining > 0);
    let send = joins.advance(&grant, "sending", &grant.view, i64::MAX);
    tokio::pin!(send);
    tokio::select! {
        biased;
        result = &mut send => panic!("write lock bypassed: {result:?}"),
        _ = tokio::time::sleep(std::time::Duration::from_millis(remaining as u64 + 30)) => {}
    }
    if let Some(mut conn) = mysql_lock {
        conn.query_drop("ROLLBACK").await.unwrap();
        conn.disconnect().await.unwrap();
    } else {
        sqlite_lock.unwrap().execute(DbStatement::new("ROLLBACK")).await.unwrap();
    }
    assert!(!send.await.unwrap());
    assert!(!joins.advance(&grant, "sending", &grant.view, i64::MAX).await.unwrap());
    assert_eq!(joins.current(&grant.session, &grant.bot).await.unwrap(), Some(grant.clone()));
}

#[tokio::test]
async fn sqlite_join_expires_behind_write_lock() {
    let dir = tempfile::tempdir().unwrap();
    let file = dir.path().join("expiry.db");
    let db = Arc::new(LocalSqliteDbPlugin::new_file(&file).unwrap());
    bcs_db_migrations::run_sqlite_migrations(db.as_ref()).await.unwrap();
    let lock = LocalSqliteDbPlugin::new_file(&file).unwrap();
    let repo = MySqlSessionStore::sqlite(db.clone(), "dev".into())
        .with_minutes_history(10, 0, 0, 0, true);
    expiry_while_locked(Arc::new(repo), db.as_ref(), Some(&lock)).await;
}

#[tokio::test]
async fn memory_joins() {
    contract(Arc::new(MemorySessionRepo::new()), None).await;
}

#[tokio::test]
async fn sqlite_joins() {
    let db = Arc::new(LocalSqliteDbPlugin::new().unwrap());
    bcs_db_migrations::run_sqlite_migrations(db.as_ref())
        .await
        .unwrap();
    contract(
        Arc::new(
            MySqlSessionStore::sqlite(db.clone(), "dev".into())
                .with_minutes_history(10, 0, 0, 0, true),
        ),
        Some(db.as_ref()),
    )
    .await;
}

#[tokio::test]
async fn sqlite_outbox_write_failure_rolls_back_membership() {
    let db = Arc::new(LocalSqliteDbPlugin::new().unwrap());
    bcs_db_migrations::run_sqlite_migrations(db.as_ref())
        .await
        .unwrap();
    let repo = Arc::new(
        MySqlSessionStore::sqlite(db.clone(), "dev".into()).with_minutes_history(10, 0, 0, 0, true),
    );
    let s = repo.create("grp", Default::default()).await.unwrap();
    repo.clone()
        .minutes_joins()
        .unwrap()
        .policy(&s.id, None, Some(true))
        .await
        .unwrap();
    db.execute(DbStatement::new(
        "CREATE TRIGGER fail_intent BEFORE INSERT ON bcs_minutes_joins
        BEGIN SELECT RAISE(ABORT, 'injected'); END;",
    ))
    .await
    .unwrap();
    assert!(
        repo.add_participant(&s.id, Participant::bot("member", ParticipantRole::Worker))
            .await
            .is_err()
    );
    assert!(
        repo.try_get(&s.id)
            .await
            .unwrap()
            .unwrap()
            .participants
            .is_empty()
    );
}

#[tokio::test]
#[ignore = "requires an empty disposable BCS_TEST_MYSQL_URL"]
async fn mysql_joins() {
    let db = mysql_chain::MysqlConformanceDb::open_empty().await;
    db.apply_full_migration_chain().await;
    let repo = Arc::new(MySqlSessionStore::new(db.plugin.clone(), "dev".into())
        .with_minutes_history(10, 0, 0, 0, true));
    contract(repo.clone(), Some(db.plugin.as_ref())).await;
    expiry_while_locked(repo, db.plugin.as_ref(), None).await;
    db.close().await;
}

use bcs_db_api::{
    DbExecuteResult, DbHealth, DbResult, DbRow, DbTransactionStep, DbTransactionStepResult,
};
use bcs_service_api::{
    port::{
        NewEvent,
        repo::{AddSessionParticipantWithEvent, AppendEventRecord},
    },
    types::{EVENT_SCHEMA_VERSION_V1, EventScope, EventSubject},
};
use std::sync::atomic::{AtomicBool, Ordering};

struct AppendBeforeJoin {
    db: LocalSqliteDbPlugin,
    armed: AtomicBool,
}

#[async_trait::async_trait]
impl DbPlugin for AppendBeforeJoin {
    async fn query(&self, statement: DbStatement) -> DbResult<Vec<DbRow>> {
        self.db.query(statement).await
    }
    async fn execute(&self, statement: DbStatement) -> DbResult<DbExecuteResult> {
        self.db.execute(statement).await
    }
    async fn transaction(
        &self,
        steps: Vec<DbTransactionStep>,
    ) -> DbResult<Vec<DbTransactionStepResult>> {
        if self.armed.swap(false, Ordering::SeqCst) {
            self.db.execute(DbStatement::new(
                "UPDATE bcs_group_sessions SET current_msg_seq=current_msg_seq+1 WHERE env='dev'",
            )).await?;
        }
        self.db.transaction(steps).await
    }
    async fn health_check(&self) -> DbResult<DbHealth> {
        self.db.health_check().await
    }
}

#[tokio::test]
async fn concurrent_append_retries_the_join_at_the_locked_head_in_both_entry_points() {
    let dir = tempfile::tempdir().unwrap();
    let file = dir.path().join("joins.db");
    let db = Arc::new(AppendBeforeJoin {
        db: LocalSqliteDbPlugin::new_file(&file).unwrap(),
        armed: AtomicBool::new(false),
    });
    bcs_db_migrations::run_sqlite_migrations(&db.db)
        .await
        .unwrap();
    let repo = Arc::new(
        MySqlSessionStore::sqlite(db.clone(), "dev".into()).with_minutes_history(10, 0, 0, 0, true),
    );
    let session = repo
        .create("group", NewSessionParams::default())
        .await
        .unwrap();
    let joins = repo.clone().minutes_joins().unwrap();
    joins.policy(&session.id, None, Some(true)).await.unwrap();

    db.armed.store(true, Ordering::SeqCst);
    let first = repo
        .add_participant(
            &session.id,
            Participant::bot("bot-a", ParticipantRole::Consultant),
        )
        .await
        .unwrap();
    assert_eq!(first.participant_join_seq.unwrap()["bot-a"], 1);
    assert_eq!(
        joins
            .current(&session.id, "bot-a")
            .await
            .unwrap()
            .unwrap()
            .cutoff,
        1
    );

    db.armed.store(true, Ordering::SeqCst);
    let next = repo
        .add_participant_with_event(AddSessionParticipantWithEvent {
            session_id: session.id.clone(),
            expected_participants: first.participants,
            participant: Participant::bot("bot-b", ParticipantRole::Consultant),
            event: AppendEventRecord {
                event: NewEvent {
                    event_id: "join-b".into(),
                    event_type: "session.participant.added".into(),
                    schema_version: EVENT_SCHEMA_VERSION_V1.into(),
                    producer: "session-store-test".into(),
                    producer_key: "join-b".into(),
                    occurred_at: "2026-12-15T00:00:00.000Z".into(),
                    subject: EventSubject {
                        subject_type: "session.participant".into(),
                        id: "bot-b".into(),
                    },
                    scope: EventScope {
                        group_id: Some("group".into()),
                        session_id: Some(session.id.clone()),
                        ..Default::default()
                    },
                    stream_key: format!("session:{}", session.id),
                    actor: None,
                    correlation_id: None,
                    causation_event_id: None,
                    trace_id: None,
                    data: Default::default(),
                },
                recorded_at: "2026-12-15T00:00:00.001Z".into(),
                retention_until_ms: 2_000_000_000_000,
                env: "dev".into(),
            },
        })
        .await
        .unwrap();
    assert_eq!(next.participant_join_seq.unwrap()["bot-b"], 2);
    assert_eq!(
        joins
            .current(&session.id, "bot-b")
            .await
            .unwrap()
            .unwrap()
            .cutoff,
        2
    );
    assert_eq!(
        db.query(DbStatement::new("SELECT join_id FROM bcs_minutes_joins"))
            .await
            .unwrap()
            .len(),
        2
    );

    drop(joins);
    drop(repo);
    drop(db);
    let reopen = |limit| {
        Arc::new(
            MySqlSessionStore::sqlite(
                Arc::new(LocalSqliteDbPlugin::new_file(&file).unwrap()),
                "dev".into(),
            )
            .with_minutes_history(limit, 0, 0, 0, true),
        )
        .minutes_joins()
        .unwrap()
    };
    let widened = reopen(100);
    assert!(widened.pending(10).await.unwrap().is_none());
    let original = reopen(10);
    for bot in ["bot-a", "bot-b"] {
        assert!(widened.current(&session.id, bot).await.unwrap().is_none());
        let grant = original.current(&session.id, bot).await.unwrap().unwrap();
        assert!(grant.view.is_empty());
        assert!(
            !widened
                .advance(&grant, "scheduled", "key", 10)
                .await
                .unwrap()
        );
    }
    assert!(original.pending(10).await.unwrap().is_some());
}
