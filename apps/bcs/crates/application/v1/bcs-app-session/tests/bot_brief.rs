//! Manual preview and real join are separate authorization and scheduling paths.
use async_trait::async_trait;
use bcs_app_session::{BotBriefServiceImpl, minutes_dispatch::MinutesDispatcher};
use bcs_llm_api::*;
use bcs_minutes::MinutesEngine;
use bcs_minutes_store::MemoryMinutesRepo;
use bcs_service_api::{
    GroupMessage,
    application::v1::*,
    core::minutes::*,
    port::{minutes::MinutesContextPort, repo::minutes::MinutesRepoPort},
};
use std::sync::{
    Arc,
    atomic::{AtomicBool, AtomicUsize, Ordering},
};

#[derive(Default)]
struct Sources {
    change: AtomicBool,
    calls: AtomicUsize,
    deny: AtomicBool,
    stall: AtomicBool,
    wait_for_expiry: AtomicBool,
    conflict: AtomicBool,
    pages: AtomicUsize,
}

#[async_trait]
impl SessionMessageService for Sources {
    async fn list(&self, _: ListSessionMessages) -> Result<Vec<GroupMessage>, ApplicationError> {
        Ok(vec![])
    }
    async fn validate_minutes_join(&self, join: &MinutesJoin) -> Result<(), ApplicationError> {
        if self.wait_for_expiry.swap(false, Ordering::SeqCst) {
            let remaining = join.created + JOIN_HANDOVER_MS - wall_ms();
            assert!(remaining > 0, "validation must start before expiry");
            tokio::time::sleep(std::time::Duration::from_millis(remaining as u64 + 5)).await;
        }
        Ok(())
    }
    async fn bot_brief_marker(&self, _: ReadBotBrief, id: &str) -> Result<i64, ApplicationError> {
        match id {
            "m1" => Ok(1),
            "m3" => Ok(3),
            _ => Err(ApplicationError::forbidden("unknown")),
        }
    }
    async fn bot_brief_slice(
        &self,
        q: ReadBotBrief,
        after: i64,
        through: Option<i64>,
    ) -> Result<MinutesSourcePage, ApplicationError> {
        assert_eq!(q.caller.bot_uuid(), Some("new-bot"));
        if self.deny.load(Ordering::SeqCst) {
            return Err(ApplicationError::forbidden("not a participant"));
        }
        if self.conflict.swap(false, Ordering::SeqCst) {
            return Err(ApplicationError::conflict("conflict", "Session authorization changed"));
        }
        let n = self.calls.fetch_add(1, Ordering::SeqCst);
        let policy = if self.change.load(Ordering::SeqCst) && n > 0 {
            "changed"
        } else {
            "stable"
        };
        let head = if n == 0 { 3 } else { 4 };
        let mut end = after.max(0);
        let mut events = Vec::new();
        if after >= 0 && !self.stall.load(Ordering::SeqCst) {
            self.pages.fetch_add(1, Ordering::SeqCst);
            end = (after + 2).min(through.unwrap_or(head)).min(head);
            for seq in after + 1..=end {
                events.push(MinutesSource {
                    deferred: false,
                    speaker_name: None,
                    activity: None,
                    reference_readers: vec![],
                    seq,
                    event_id: format!("m{seq}"),
                    speaker: "甲".into(),
                    text: format!("source{seq}"),
                    lane: "public".into(),
                    occurred_at: 1,
                });
            }
        }
        Ok(MinutesSourcePage {
            view_key: policy.into(),
            session_id: q.session_id,
            after_seq: after.max(0),
            head_seq: head,
            scanned_through_seq: end,
            completed: false,
            events,
            limited_coverage: false,
        })
    }
}
struct Model;
#[async_trait]
impl LlmChatCompletionPort for Model {
    async fn complete(
        &self,
        r: LlmChatCompletionRequest,
    ) -> Result<LlmChatCompletionResponse, LlmError> {
        let input = r.messages[1].content.as_str().unwrap();
        assert!(!input.contains("source4"));
        let content = if input.contains("\"NEW\"") {
            r#"{"evidences":[{"statement":"甲判断库存充足","statement_type":"judgment","detail":null,"source_event_ids":["m1"]}]}"#
        } else {
            r#"{"matters":[{"subject":"库存","summary":{"text":"甲判断库存充足","refs":["S1"]},"remaining":[]}]}"#
        };
        Ok(LlmChatCompletionResponse {
            content: content.into(),
            raw: Default::default(),
        })
    }
}
fn query() -> ReadBotBrief {
    ReadBotBrief {
        session_id: "s".into(),
        bot_id: "new-bot".into(),
        caller: Principal::bot("new-bot", "local", Default::default()),
    }
}

fn setup() -> (
    Arc<Sources>,
    Arc<MemoryMinutesRepo>,
    BotBriefServiceImpl,
    MinutesDispatcher,
) {
    let sources = Arc::new(Sources::default());
    let repo = Arc::new(MemoryMinutesRepo::default());
    let engine = Arc::new(MinutesEngine::new(repo.clone()));
    let app = BotBriefServiceImpl::new(sources.clone(), engine.clone());
    let d = MinutesDispatcher {
        sources: sources.clone(),
        engine,
        llm: Arc::new(Model),
        model: "fixture".into(),
        joins: None,
    };
    (sources, repo, app, d)
}
#[tokio::test]
async fn denied_target_never_schedules_work() {
    let (s, _, app, d) = setup();
    s.deny.store(true, Ordering::SeqCst);
    assert!(app.prepare(query()).await.is_err());
    assert!(app.read(query(), 2).await.is_err());
    assert!(!d.dispatch_one().await.unwrap());
}
#[tokio::test]
async fn private_read_never_enables_generation() {
    let (s, _, app, d) = setup();
    bcs_test_support::contract::minutes::bot_brief_service_contract_tests(&app, query(), 3).await;
    assert_eq!(s.pages.load(Ordering::SeqCst), 0);
    assert!(!d.dispatch_one().await.unwrap());
}

#[tokio::test]
async fn prepare_fixes_cutoff_and_filters_future_sources_even_if_head_grows() {
    for marker in [None, Some("m1"), Some("m3")] {
        let (s, repo, app, d) = setup();
        let out = match marker {
            Some(id) => app.prepare_after(query(), id.into()).await.unwrap(),
            None => app.prepare(query()).await.unwrap(),
        };
        assert_eq!(s.pages.load(Ordering::SeqCst), 0);
        let cutoff = if marker == Some("m1") { 1 } else { 3 };
        assert_eq!(out.cutoff_seq, cutoff);
        assert_eq!(out.status, "pending");
        let job = repo.claim(i64::MAX - 1, i64::MAX).await.unwrap().unwrap();
        let key = job.key.clone();
        assert!(job.owner.join.is_none());
        repo.save(&job, MinutesDelta::default(), 1).await.unwrap();
        for _ in 0..7 {
            if !d.dispatch_one().await.unwrap() {
                break;
            }
        }
        let result = app.read(query(), cutoff).await.unwrap();
        assert_eq!(result.status, "ready");
        assert_eq!(result.references["S1"], ["m1"]);
        assert_eq!(
            repo.focus(&key, 0)
                .await
                .unwrap()
                .iter()
                .map(|e| e.seq)
                .collect::<Vec<_>>(),
            (1..=cutoff).collect::<Vec<_>>()
        );
        assert!(d.pending_context("s", "new-bot").await.is_none());
    }
}
#[tokio::test]
async fn policy_changes_before_ingestion_or_during_read_discard_snapshot() {
    for op in 0..3 {
        let (s, _, app, d) = setup();
        s.change.store(true, Ordering::SeqCst);
        let result = match op {
            0 => app.read(query(), 2).await,
            1 => app.prepare(query()).await,
            _ => app.prepare_after(query(), "m1".into()).await,
        };
        assert!(result.is_err());
        assert!(!d.dispatch_one().await.unwrap());
    }
}
#[tokio::test]
async fn future_negative_hidden_unknown_and_invalid_markers_never_schedule() {
    let (_, _, app, d) = setup();
    for cutoff in [-1, 5] {
        assert!(app.read(query(), cutoff).await.is_err());
    }
    for marker in ["unknown".to_string(), "".into(), "x".repeat(257)] {
        assert!(app.prepare_after(query(), marker).await.is_err());
    }
    assert!(!d.dispatch_one().await.unwrap());
}
#[tokio::test]
async fn stalled_scan_retries_only_in_background_and_does_not_advance() {
    let (s, _, app, d) = setup();
    s.stall.store(true, Ordering::SeqCst);
    app.prepare(query()).await.unwrap();
    d.dispatch_one().await.unwrap();
    assert!(!d.dispatch_one().await.unwrap());
    assert_eq!(app.read(query(), 3).await.unwrap().status, "retrying");
}
#[tokio::test]
async fn wrong_bot_or_protocol_is_rejected_even_on_a_matching_key() {
    for (bot, protocol) in [("other", BOT_BRIEF_PROTOCOL), ("new-bot", "old-protocol")] {
        let (_, repo, app, _) = setup();
        app.prepare(query()).await.unwrap();
        let mut job = repo.claim(i64::MAX - 1, i64::MAX).await.unwrap().unwrap();
        job.progress.brief = Some(BotBrief {
            bot_id: bot.into(),
            protocol: protocol.into(),
            cutoff_seq: 3,
            ..Default::default()
        });
        repo.save(&job, MinutesDelta::default(), 1).await.unwrap();
        assert!(app.read(query(), 3).await.is_err());
    }
}

struct Join {
    record: tokio::sync::Mutex<MinutesJoin>,
    delay_send_ack: bool,
}
#[async_trait]
impl MinutesJoinCoreService for Join {
    async fn policy(
        &self,
        _: &str,
        _: Option<&str>,
        _: Option<bool>,
    ) -> bcs_service_api::ServiceResult<bool> {
        Ok(true)
    }
    async fn pending(&self, _: i64) -> bcs_service_api::ServiceResult<Option<MinutesJoin>> {
        let j = self.record.lock().await;
        Ok((j.phase == "waiting").then(|| j.clone()))
    }
    async fn current(
        &self,
        s: &str,
        b: &str,
    ) -> bcs_service_api::ServiceResult<Option<MinutesJoin>> {
        let j = self.record.lock().await;
        Ok((j.session == s && j.bot == b).then(|| j.clone()))
    }
    async fn advance(
        &self,
        old: &MinutesJoin,
        phase: &str,
        view: &str,
        _: i64,
    ) -> bcs_service_api::ServiceResult<bool> {
        let mut j = self.record.lock().await;
        if *j != *old {
            return Ok(false);
        }
        j.phase = phase.into();
        j.view = view.into();
        drop(j);
        if self.delay_send_ack && phase == "sending" {
            let remaining = old.created + JOIN_HANDOVER_MS - wall_ms();
            assert!(remaining > 0, "claim must commit before expiry");
            tokio::time::sleep(std::time::Duration::from_millis(remaining as u64 + 5)).await;
        }
        Ok(true)
    }
}

fn test_join(delay_send_ack: bool) -> Arc<Join> {
    let record = tokio::sync::Mutex::new(MinutesJoin {
        id: "first".into(),
        session: "s".into(),
        bot: "new-bot".into(),
        membership: "worker".into(),
        tenant: Some("local".into()),
        cutoff: 3,
        created: std::time::UNIX_EPOCH.elapsed().unwrap().as_millis() as i64,
        phase: "waiting".into(),
        view: String::new(),
    });
    Arc::new(Join { record, delay_send_ack })
}

#[tokio::test]
async fn automatic_handover_is_private_revocable_and_consumed_at_most_once() {
    let (s, _, app, mut d) = setup();
    let j = test_join(false);
    d.joins = Some(j.clone());
    s.conflict.store(true, Ordering::SeqCst);
    assert_eq!(d.observe_join().await, Err(MinutesFailure::Transient));
    assert_eq!(j.record.lock().await.phase, "waiting");
    assert!(!d.dispatch_one().await.unwrap());
    d.observe_join().await.unwrap();
    for _ in 0..6 {
        if !d.dispatch_one().await.unwrap() {
            break;
        }
    }
    assert_eq!(app.read(query(), 3).await.unwrap().status, "not_started");
    assert!(d.pending_context("s", "other").await.is_none());
    bcs_test_support::contract::minutes::minutes_context_port_contract_tests(&d, "s", "new-bot")
        .await;
    let (id, text) = d.pending_context("s", "new-bot").await.unwrap();
    assert!(text.contains("无需回复") && text.contains("甲判断库存充足"));
    s.deny.store(true, Ordering::SeqCst);
    assert!(!d.consume("s", "new-bot", &id).await);
    s.deny.store(false, Ordering::SeqCst);
    assert!(d.consume("s", "new-bot", &id).await);
    assert!(!d.consume("s", "new-bot", &id).await);
    assert!(d.pending_context("s", "new-bot").await.is_none());
}

#[tokio::test]
async fn renewed_authority_only_restarts_an_expired_manual_preview_on_post() {
    let (sources, _, app, dispatch) = setup();
    assert_eq!(app.prepare_after(query(), "m1".into()).await.unwrap().status, "pending");
    assert!(dispatch.dispatch_one().await.unwrap()); // sources durably ingested
    sources.deny.store(true, Ordering::SeqCst);
    assert!(dispatch.dispatch_one().await.unwrap());
    assert!(app.prepare_after(query(), "m1".into()).await.is_err());
    sources.deny.store(false, Ordering::SeqCst);
    assert_eq!(app.read(query(), 1).await.unwrap().status, "not_started");
    assert!(!dispatch.dispatch_one().await.unwrap());
    assert_eq!(app.prepare_after(query(), "m1".into()).await.unwrap().status, "pending");
    for _ in 0..3 {
        assert!(dispatch.dispatch_one().await.unwrap());
    }
    assert_eq!(sources.pages.load(Ordering::SeqCst), 2, "must rescan after expiry");
    assert_eq!(app.prepare_after(query(), "m1".into()).await.unwrap().status, "ready");
    assert!(!dispatch.dispatch_one().await.unwrap());
}

fn wall_ms() -> i64 {
    std::time::UNIX_EPOCH.elapsed().unwrap().as_millis() as i64
}

#[tokio::test]
async fn automatic_handover_rechecks_expiry_after_async_authorization() {
    use bcs_db_api::{DbPlugin, DbSqlFlavor, DbStatement};
    use bcs_db_local::LocalSqliteDbPlugin;
    use bcs_minutes::JoinService;
    use bcs_minutes_store::SqlMinutesRepo;
    use bcs_service_api::{Participant, ParticipantRole, port::repo::SessionRepoPort};
    use bcs_session_store::MySqlSessionStore;

    let db = Arc::new(LocalSqliteDbPlugin::new().unwrap());
    bcs_db_migrations::run_sqlite_migrations(db.as_ref()).await.unwrap();
    let sessions = Arc::new(MySqlSessionStore::sqlite(db.clone(), "dev".into())
        .with_minutes_history(10, 0, 0, 0, true));
    let joins = sessions.clone().minutes_joins().unwrap();
    let (sources, _, _, mut dispatch) = setup();
    dispatch.joins = Some(Arc::new(JoinService::new(joins.clone())));
    dispatch.engine = Arc::new(MinutesEngine::new(Arc::new(SqlMinutesRepo::new(
        db.clone(), "dev".into(), DbSqlFlavor::Sqlite,
    ))));
    let bot = "new-bot";
    for (remaining, delay, expected) in [(60_000, false, true), (400, true, false), (-1, false, false)] {
        let session = sessions.create("grp", Default::default()).await.unwrap().id;
        joins.policy(&session, Some("local"), Some(true)).await.unwrap();
        db.execute(DbStatement::with_params(
            "UPDATE bcs_group_sessions SET current_msg_seq=3 WHERE session_id=?",
            vec![session.as_str().into()],
        )).await.unwrap();
        sessions.add_participant(&session, Participant::bot(bot, ParticipantRole::Worker))
            .await.unwrap();
        dispatch.observe_join().await.unwrap();
        for _ in 0..6 {
            if !dispatch.dispatch_one().await.unwrap() { break; }
        }
        let (id, _) = dispatch.pending_context(&session, bot).await.unwrap();
        db.execute(DbStatement::with_params(
            "UPDATE bcs_minutes_joins SET created_ms=? WHERE join_id=?",
            vec![(wall_ms() + remaining - JOIN_HANDOVER_MS).into(), id.as_str().into()],
        )).await.unwrap();
        sources.wait_for_expiry.store(delay, Ordering::SeqCst);
        assert_eq!(dispatch.consume(&session, bot, &id).await, expected);
        assert!(!sources.wait_for_expiry.load(Ordering::SeqCst));
        let current = joins.current(&session, bot).await.unwrap().unwrap();
        assert_eq!(current.phase, if expected { "sending" } else { "ready" });
        assert!(!dispatch.consume(&session, bot, &id).await);
        assert!(dispatch.pending_context(&session, bot).await.is_none());
    }
}

#[tokio::test]
async fn late_handover_lookup_and_late_send_confirmation_both_suppress_private_context() {
    for delay_ack in [false, true] {
        let (sources, _, _, mut dispatcher) = setup();
        let grant = test_join(delay_ack);
        dispatcher.joins = Some(grant.clone());
        dispatcher.observe_join().await.unwrap();
        for _ in 0..6 {
            if !dispatcher.dispatch_one().await.unwrap() { break; }
        }
        let (id, _) = dispatcher.pending_context("s", "new-bot").await.unwrap();
        grant.record.lock().await.created = wall_ms() + 300 - JOIN_HANDOVER_MS;
        if delay_ack {
            assert!(!dispatcher.consume("s", "new-bot", &id).await);
            // The store already committed. Never reopen an ambiguous grant.
            assert_eq!(grant.record.lock().await.phase, "sending");
        } else {
            sources.wait_for_expiry.store(true, Ordering::SeqCst);
            assert!(dispatcher.pending_context("s", "new-bot").await.is_none());
            assert!(!sources.wait_for_expiry.load(Ordering::SeqCst));
            assert_eq!(grant.record.lock().await.phase, "ready");
        }
        assert!(!dispatcher.consume("s", "new-bot", &id).await);
    }
}
