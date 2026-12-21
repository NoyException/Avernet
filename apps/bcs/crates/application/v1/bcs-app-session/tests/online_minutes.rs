//! End-to-end application contract with a deliberately blocked model.
use async_trait::async_trait;
use bcs_app_session::{SessionMinutesServiceImpl, minutes_dispatch::MinutesDispatcher};
use bcs_llm_api::*;
use bcs_minutes::MinutesEngine;
use bcs_minutes_store::MemoryMinutesRepo;
use bcs_service_api::{GroupMessage, application::v1::*, core::minutes::*};
use std::sync::{
    Arc,
    atomic::{AtomicBool, AtomicUsize, Ordering},
};
use tokio::sync::Notify;

#[derive(Default)]
struct Sources {
    calls: AtomicUsize,
    change: AtomicBool,
    deny: AtomicBool,
    fatal: AtomicBool,
    limited: AtomicBool,
    pages: AtomicUsize,
    delay_until: std::sync::atomic::AtomicI64,
}

#[async_trait]
impl SessionMessageService for Sources {
    async fn list(&self, _: ListSessionMessages) -> Result<Vec<GroupMessage>, ApplicationError> {
        Ok(vec![])
    }
    async fn minutes_sources(
        &self,
        q: ReadSessionMinutes,
        after: i64,
    ) -> Result<MinutesSourcePage, ApplicationError> {
        let until = self.delay_until.swap(0, Ordering::SeqCst);
        if until > 0 {
            wait_through(until).await;
        }
        if self.deny.load(Ordering::SeqCst) {
            return Err(ApplicationError::forbidden("denied"));
        }
        if self.fatal.load(Ordering::SeqCst) || q.session_id == "broken" {
            return Err(ApplicationError::internal("history invariant failed"));
        }
        assert_eq!(q.caller.user.unwrap().id, "a");
        let n = self.calls.fetch_add(1, Ordering::SeqCst);
        let key = if self.change.load(Ordering::SeqCst) && n > 0 {
            "changed"
        } else {
            "original"
        };
        let mut events = vec![];
        if after == 0 {
            self.pages.fetch_add(1, Ordering::SeqCst);
            events.push(MinutesSource {
                deferred: false,
                speaker_name: None,
                event_id: "m1".into(),
                speaker: "甲".into(),
                seq: 1,
                text: "我判断库存足够".into(),
                activity: None,
                occurred_at: 10,
                lane: "room".into(),
                reference_readers: vec![],
            });
        }
        Ok(MinutesSourcePage {
            view_key: key.into(),
            session_id: "s".into(),
            head_seq: 1,
            after_seq: after.max(0),
            scanned_through_seq: if after < 0 { 0 } else { 1 },
            limited_coverage: self.limited.load(Ordering::SeqCst),
            completed: false,
            events,
        })
    }
}

#[derive(Default)]
struct Model {
    calls: AtomicUsize,
    entered: Notify,
    resume: Notify,
}
#[async_trait]
impl LlmChatCompletionPort for Model {
    async fn complete(
        &self,
        r: LlmChatCompletionRequest,
    ) -> Result<LlmChatCompletionResponse, LlmError> {
        let n = self.calls.fetch_add(1, Ordering::SeqCst);
        let content = if n == 0 {
            assert!(
                r.messages[1]
                    .content
                    .as_str()
                    .unwrap()
                    .contains("我判断库存足够")
            );
            self.entered.notify_one();
            self.resume.notified().await;
            r#"{"evidences":[{"statement":"甲判断库存足够","statement_type":"judgment","detail":null,"source_event_ids":["m1"]}]}"#
        } else {
            r#"{"tail_blocks":[{"markdown":"甲判断库存足够","evidence_ids":["E1"]}]}"#
        };
        Ok(LlmChatCompletionResponse {
            content: content.into(),
            raw: Default::default(),
        })
    }
}

fn setup() -> (
    Arc<Sources>,
    Arc<Model>,
    SessionMinutesServiceImpl,
    Arc<MinutesDispatcher>,
) {
    let sources = Arc::new(Sources::default());
    let llm = Arc::new(Model::default());
    let engine = Arc::new(MinutesEngine::new(Arc::new(MemoryMinutesRepo::default())));
    let app = SessionMinutesServiceImpl::new(sources.clone(), engine.clone());
    let dispatch = Arc::new(MinutesDispatcher {
        engine,
        llm: llm.clone(),
        sources: sources.clone(),
        joins: None,
        model: "test".into(),
    });
    (sources, llm, app, dispatch)
}

fn query() -> ReadSessionMinutes {
    let user = AuthenticatedUserIdentity {
        id: "a".into(),
        username: "a".into(),
        display_name: None,
        full_name: None,
    };
    ReadSessionMinutes {
        caller: AuthenticatedCaller {
            tenant: None,
            user: Some(user),
            bot: None,
            app: None,
            access_key: None,
        },
        session_id: "s".into(),
        view_bot_id: None,
    }
}

#[tokio::test]
async fn start_and_read_report_limited_history_before_the_first_checkpoint() {
    let (sources, model, app, _) = setup();
    sources.limited.store(true, Ordering::SeqCst);
    assert!(app.read(query()).await.unwrap().limited_coverage);
    assert!(app.start(query()).await.unwrap().limited_coverage);
    assert!(app.start(query()).await.unwrap().limited_coverage);
    assert_eq!(sources.calls.load(Ordering::SeqCst), 6);
    assert_eq!(sources.pages.load(Ordering::SeqCst), 0);
    assert_eq!(model.calls.load(Ordering::SeqCst), 0);
}

#[tokio::test]
async fn start_rechecks_the_view_after_scheduling() {
    let (sources, _, app, _) = setup();
    sources.change.store(true, Ordering::SeqCst);
    assert!(matches!(app.start(query()).await, Err(ApplicationError::Conflict { .. })));
}

#[tokio::test]
async fn denied_read_never_reaches_worker() {
    let (s, model, app, d) = setup();
    s.deny.store(true, Ordering::SeqCst);
    assert!(app.read(query()).await.is_err());
    assert!(app.start(query()).await.is_err());
    assert!(!d.dispatch_one().await.unwrap());
    assert_eq!(model.calls.load(Ordering::SeqCst), 0);
}

#[tokio::test]
async fn changed_view_during_result_read_discards_private_markdown() {
    let (s, _, app, _) = setup();
    s.change.store(true, Ordering::SeqCst);
    assert!(matches!(
        app.read(query()).await,
        Err(ApplicationError::Conflict { .. })
    ));
}

#[tokio::test]
async fn stable_view_returns_result_after_reauthorization_without_waiting_for_extraction() {
    let (s, model, app, d) = setup();
    assert_eq!(app.read(query()).await.unwrap().status, "not_started");
    assert_eq!(s.calls.load(Ordering::SeqCst), 2);
    assert!(!d.dispatch_one().await.unwrap());
    bcs_test_support::contract::minutes::session_minutes_service_contract_tests(&app, query())
        .await;
    app.start(query()).await.unwrap();
    assert_eq!(s.pages.load(Ordering::SeqCst), 0);
    assert!(d.dispatch_one().await.unwrap());
    let runner = d.clone();
    let blocked = tokio::spawn(async move { runner.dispatch_one().await.unwrap() });
    model.entered.notified().await;
    assert!(app.read(query()).await.unwrap().blocks.is_empty());
    app.start(query()).await.unwrap();
    assert!(!d.dispatch_one().await.unwrap());
    model.resume.notify_one();
    assert!(blocked.await.unwrap());
    assert!(app.read(query()).await.unwrap().blocks.is_empty());
    assert!(d.dispatch_one().await.unwrap());
    let doc = app.read(query()).await.unwrap();
    assert_eq!(doc.blocks.last().map(|b| b.markdown.as_str()), Some("甲判断库存足够"));
    let refs = app
        .citations(query(), doc.document_id.clone(), doc.revision, 0)
        .await
        .unwrap();
    assert_eq!(
        (refs[0].speaker.as_str(), refs[0].event_id.as_str()),
        ("甲", "m1")
    );
    assert!(
        app.citations(query(), doc.document_id.clone(), doc.revision - 1, 0)
            .await
            .is_err()
    );
    s.change.store(true, Ordering::SeqCst);
    assert!(
        app.citations(query(), doc.document_id, doc.revision, 0)
            .await
            .is_err()
    );
    assert!(app.read(query()).await.unwrap().blocks.is_empty());
}

#[tokio::test]
async fn active_observer_recovers_after_more_than_five_transient_failures() {
    let (_, _, _, d) = setup();
    let o = MinutesOwner {
        actor: "human_a".into(),
        session: "s".into(),
        tenant: None,
        user: Some("a".into()),
        policy: "original".into(),
        cutoff: None,
        join: None,
    };
    d.engine.schedule("original", o, 0).await.unwrap();
    let mut now = 0;
    for delay in [5, 10, 20, 40, 80, 160, 300, 300] {
        let job = d.engine.claim(now).await.unwrap().unwrap();
        d.engine
            .fail(job, MinutesFailure::Transient, now)
            .await
            .unwrap();
        now += delay * 1000;
        assert!(d.engine.claim(now - 1).await.unwrap().is_none());
    }
    assert!(d.engine.claim(now).await.unwrap().is_some());
}

#[tokio::test]
async fn recovery_never_retries_authorization_failure() {
    let (s, model, app, d) = setup();
    app.start(query()).await.unwrap();
    d.dispatch_one().await.unwrap();
    s.deny.store(true, Ordering::SeqCst);
    assert!(d.dispatch_one().await.unwrap());
    assert!(!d.dispatch_one().await.unwrap());
    assert_eq!(model.calls.load(Ordering::SeqCst), 0);
}

#[tokio::test]
async fn scope_change_discards_inflight_result_and_rebuilds_only_while_authorized() {
    let (sources, model, app, d) = setup();
    app.start(query()).await.unwrap();
    d.dispatch_one().await.unwrap();
    let runner = d.clone();
    let work = tokio::spawn(async move { runner.dispatch_one().await.unwrap() });
    model.entered.notified().await;
    sources.change.store(true, Ordering::SeqCst);
    model.resume.notify_one();
    assert!(work.await.unwrap());
    assert_eq!(
        d.engine.document("original", 0).await.unwrap().status,
        "expired"
    );
    let rebuilt = app.read(query()).await.unwrap();
    assert_eq!(rebuilt.document_id, "changed");
    assert!(rebuilt.blocks.is_empty());
    assert!(d.dispatch_one().await.unwrap());
    assert_eq!(sources.pages.load(Ordering::SeqCst), 2);
}

fn wall_ms() -> i64 {
    std::time::UNIX_EPOCH.elapsed().unwrap().as_millis() as i64
}

async fn wait_through(until: i64) {
    let remaining = (until - wall_ms()).max(0) as u64;
    tokio::time::sleep(std::time::Duration::from_millis(remaining + 10)).await;
}

struct LateReply {
    calls: AtomicUsize,
    deadline: i64,
}

#[async_trait]
impl LlmChatCompletionPort for LateReply {
    async fn complete(&self, _: LlmChatCompletionRequest) -> Result<LlmChatCompletionResponse, LlmError> {
        self.calls.fetch_add(1, Ordering::SeqCst);
        wait_through(self.deadline).await;
        Err(LlmError::Response("late".into()))
    }
}

#[tokio::test]
async fn expiry_during_authorization_or_first_attempt_pauses_and_releases_the_lease() {
    for slow_auth in [false, true] {
        let deadline = wall_ms() + 500;
        let sources = Arc::new(Sources::default());
        let engine = Arc::new(MinutesEngine::new(Arc::new(MemoryMinutesRepo::default())));
        let llm = Arc::new(LateReply { calls: AtomicUsize::new(0), deadline });
        let dispatch = MinutesDispatcher {
            sources: sources.clone(), engine: engine.clone(), llm: llm.clone(), model: "test".into(), joins: None,
        };
        let owner = MinutesOwner {
            actor:"human_a".into(), session:"s".into(), user:Some("a".into()),
            policy:"original".into(), tenant:None, join:None, cutoff:None,
        };
        engine.schedule("original", owner.clone(), deadline - OBSERVATION_MS).await.unwrap();
        assert!(dispatch.dispatch_one().await.unwrap());
        if slow_auth {
            sources.delay_until.store(deadline, Ordering::SeqCst);
        }
        assert!(dispatch.dispatch_one().await.unwrap());
        assert_eq!(llm.calls.load(Ordering::SeqCst), usize::from(!slow_auth));
        assert!(!dispatch.dispatch_one().await.unwrap());
        engine.schedule("original", owner, wall_ms()).await.unwrap();
        let job = engine.claim(wall_ms()).await.unwrap().unwrap();
        assert_eq!((job.progress.observed, job.progress.extracted, job.progress.failures), (1, 0, 0));
    }
}

// The claim is deliberately older than the extension. The switch must take
// the stored deadline whether the model returns before or after the old one.
#[tokio::test]
async fn view_change_inherits_the_exact_inflight_renewal() {
    use bcs_db_api::DbSqlFlavor;
    use bcs_db_local::LocalSqliteDbPlugin;
    use bcs_minutes_store::SqlMinutesRepo;
    use bcs_service_api::port::repo::minutes::MinutesRepoPort;

    for sqlite in [false, true] {
        for (late, revoked) in [(false, false), (true, false), (false, true)] {
            let repo: Arc<dyn MinutesRepoPort> = if sqlite {
                let db = Arc::new(LocalSqliteDbPlugin::new().unwrap());
                bcs_db_migrations::run_sqlite_migrations(db.as_ref()).await.unwrap();
                Arc::new(SqlMinutesRepo::new(db, "dev".into(), DbSqlFlavor::Sqlite))
            } else {
                Arc::new(MemoryMinutesRepo::default())
            };
            let engine = Arc::new(MinutesEngine::new(repo.clone()));
            let sources = Arc::new(Sources::default());
            let model = Arc::new(Model::default());
            let app = SessionMinutesServiceImpl::new(sources.clone(), engine.clone());
            let dispatch = Arc::new(MinutesDispatcher {
                engine: engine.clone(), sources: sources.clone(), llm: model.clone(),
                model: "test".into(), joins: None,
            });
            let owner = MinutesOwner {
                actor: "human_a".into(), session: "s".into(), user: Some("a".into()),
                policy: "original".into(), tenant: None, join: None, cutoff: None,
            };
            let original = wall_ms() + if late { 500 } else { 60_000 };
            engine.schedule("original", owner, original - OBSERVATION_MS).await.unwrap();
            assert!(dispatch.dispatch_one().await.unwrap());
            let runner = dispatch.clone();
            let work = tokio::spawn(async move { runner.dispatch_one().await });
            tokio::time::timeout(std::time::Duration::from_secs(5), model.entered.notified())
                .await.unwrap();
            app.start(query()).await.unwrap();
            let renewed = repo.load("original").await.unwrap().unwrap().until;
            assert!(renewed > original);
            sources.change.store(true, Ordering::SeqCst);
            sources.deny.store(revoked, Ordering::SeqCst);
            if late {
                wait_through(original).await;
            }
            model.resume.notify_one();
            assert!(work.await.unwrap().unwrap());
            assert_eq!(engine.document("original", wall_ms()).await.unwrap().status, "expired");
            if revoked {
                assert!(repo.load("changed").await.unwrap().is_none());
                assert!(!dispatch.dispatch_one().await.unwrap());
                continue;
            }
            let target = repo.load("changed").await.unwrap().unwrap();
            assert_eq!(target.until, renewed);
            assert_eq!(target.progress.status, "pending");
            assert_eq!(target.progress.observed, 0);
            assert_eq!(target.progress.evidence_count, 0);
            assert!(repo.focus("changed", 0).await.unwrap().is_empty());
            assert!(engine.document("changed", original + 1).await.unwrap().blocks.is_empty());
            assert!(dispatch.dispatch_one().await.unwrap());
            assert_eq!(sources.pages.load(Ordering::SeqCst), 2);
        }
    }
}

#[path = "online_minutes/recovery.rs"]
mod recovery;
