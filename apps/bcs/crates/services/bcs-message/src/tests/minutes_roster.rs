//! Interleave real member changes between the Session and authorization reads.
use super::*;
use bcs_db_api::{
    DbExecuteResult, DbHealth, DbPlugin, DbResult, DbRow, DbStatement, DbTransactionStep,
    DbTransactionStepResult,
};
use bcs_db_local::LocalSqliteDbPlugin;
use bcs_session_store::MySqlSessionStore;
use std::sync::atomic::{AtomicUsize, Ordering};

const SESSION: &str = "group-1:abcdef12";

#[derive(Clone, Copy)]
enum Change {
    Add,
    Leave,
    Churn,
}

struct RosterRace {
    db: Arc<LocalSqliteDbPlugin>,
    snapshots: AtomicUsize,
    change: Change,
}

#[async_trait]
impl DbPlugin for RosterRace {
    async fn query(&self, statement: DbStatement) -> DbResult<Vec<DbRow>> {
        if statement.sql().contains("message_visibility_version, participant_join_seq, participants") {
            let n = self.snapshots.fetch_add(1, Ordering::SeqCst);
            let store = MySqlSessionStore::sqlite(self.db.clone(), "dev".into());
            match self.change {
                Change::Leave if n == 0 => {
                    store.remove_participant(SESSION, "mgr").await.unwrap();
                }
                Change::Add | Change::Churn if n == 0 || matches!(self.change, Change::Churn) => {
                    let bot = if n == 0 { "worker-a" } else { "worker-b" };
                    store.add_participant(SESSION, Participant::bot(bot, ParticipantRole::Worker))
                        .await.unwrap();
                }
                _ => {}
            }
        }
        self.db.query(statement).await
    }

    async fn execute(&self, statement: DbStatement) -> DbResult<DbExecuteResult> {
        self.db.execute(statement).await
    }

    async fn transaction(&self, steps: Vec<DbTransactionStep>) -> DbResult<Vec<DbTransactionStepResult>> {
        self.db.transaction(steps).await
    }

    async fn health_check(&self) -> DbResult<DbHealth> {
        self.db.health_check().await
    }
}

#[tokio::test]
async fn minutes_rechecks_the_whole_view_once_without_retrying_a_departure() {
    for change in [Change::Add, Change::Leave, Change::Churn] {
        let (mut service, _, _, _, _) = service_fixture(GroupStrategy::Chat, 0, 0, vec![]).await;
        let db = Arc::new(LocalSqliteDbPlugin::new().unwrap());
        bcs_db_migrations::run_sqlite_migrations(db.as_ref()).await.unwrap();
        let repo = Arc::new(MySqlSessionStore::sqlite(db.clone(), "dev".into()));
        repo.create("group-1", NewSessionParams {
            id: Some(SESSION.into()), session_kind: SessionKind::Chat,
            participants: vec![Participant::bot("mgr", ParticipantRole::Driver)],
            ..Default::default()
        }).await.unwrap();
        service.session_repo = repo;
        let cmd = || session_cmd("group-1", SESSION, Some("mgr"));
        let before = service.minutes_slice(cmd(), -1, Some(0)).await.unwrap();
        let race = Arc::new(RosterRace { db, change, snapshots: AtomicUsize::new(0) });
        service.session_repo = Arc::new(MySqlSessionStore::sqlite(race.clone(), "dev".into()));
        let result = service.minutes_slice(cmd(), -1, Some(0)).await;
        match change {
            Change::Add => assert_eq!(result.unwrap().view_key, before.view_key),
            Change::Leave => assert!(matches!(result, Err(GroupUseCaseError::Forbidden(_)))),
            Change::Churn => assert!(matches!(result,
                Err(GroupUseCaseError::Service(ServiceError::Conflict(_))))),
        }
        assert_eq!(race.snapshots.load(Ordering::SeqCst),
            if matches!(change, Change::Leave) { 1 } else { 2 });
    }
}
