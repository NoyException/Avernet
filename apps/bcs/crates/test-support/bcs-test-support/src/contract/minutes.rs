//! Native minutes contracts shared by memory, SQLite and MySQL tests.
use bcs_service_api::{
    application::v1::{
        BOT_BRIEF_PROTOCOL, BotBriefService, ReadBotBrief, ReadSessionMinutes, SelfBotBriefQuery,
        SelfBotBriefService, SessionMinutesService,
    },
    core::minutes::*,
    port::{
        minutes::MinutesContextPort,
        repo::minutes::{MinutesJoinRepoPort, MinutesRepoPort},
    },
};

pub async fn minutes_repo_port_contract_tests(repo: &dyn MinutesRepoPort) {
    assert!(repo.load("unknown").await.unwrap().is_none());
    assert!(
        repo.focus("unknown", 0)
            .await
            .map_or(true, |s| s.is_empty())
    );
    assert!(repo.claim(1, 10).await.unwrap().is_none());
    let mut claim = test_observer();
    repo.renew(&claim, 1).await.unwrap();
    claim = repo.claim(1, 20).await.unwrap().unwrap();
    repo.release(&claim).await.unwrap();
    let fresh = repo.claim(2, 20).await.unwrap().unwrap();
    assert!(fresh.generation > claim.generation);
    repo.release(&claim).await.unwrap();
    assert!(repo.claim(3, 20).await.unwrap().is_none());
    let mut retired = fresh;
    retired.due = i64::MAX;
    retired.progress.status = "expired".into();
    // The observation itself expires before this execution lease.
    assert!(repo.move_observation(&retired, "next", 10).await.is_err());
    assert!(repo.load("next").await.unwrap().is_none());
    assert_eq!(repo.load("pause").await.unwrap().unwrap().generation, retired.generation);
}

fn test_observer() -> MinutesJob {
    MinutesJob {
        key: "pause".into(), generation: 0, until: 10, due: 1, progress: Progress::default(),
        owner: MinutesOwner {
            session: "s".into(), tenant: None, user: Some("user".into()), actor: "user".into(),
            policy: "pause".into(), cutoff: None, join: None,
        },
    }
}

pub async fn minutes_core_service_contract_tests(engine: &dyn MinutesCoreService) {
    let observer = test_observer();
    assert!(engine.check_observation(&observer, 9).await.is_ok());
    assert_eq!(engine.check_observation(&observer, 10).await, Err(MinutesFailure::Paused));
    let document = engine.document("not-started", 100).await.unwrap();
    assert_eq!(document.status, "not_started");
    assert!(document.blocks.is_empty() && document.fixed_markdown.is_empty());
    assert!(
        engine
            .citations("not-started", 0, 0)
            .await
            .unwrap()
            .is_none()
    );
    assert!(engine.brief("not-started").await.unwrap().is_none());
    assert!(engine.claim(100).await.unwrap().is_none());
}

pub async fn minutes_join_repo_port_contract_tests(repo: &dyn MinutesJoinRepoPort, session: &str) {
    assert!(!repo.policy(session, None, None).await.unwrap());
    assert!(repo.pending(100).await.unwrap().is_none());
    assert!(repo.current(session, "not-added").await.unwrap().is_none());
}

pub async fn minutes_join_core_service_contract_tests(
    engine: &dyn MinutesJoinCoreService,
    j: &MinutesJoin,
) {
    assert_eq!(
        engine.current(&j.session, &j.bot).await.unwrap().as_ref(),
        Some(j)
    );
    assert!(engine.advance(j, "sending", "unbound", 0).await.is_err());
    assert_eq!(engine.pending(100).await.unwrap().as_ref(), Some(j));
}

pub async fn minutes_context_port_contract_tests(
    port: &dyn MinutesContextPort,
    session: &str,
    actor: &str,
) {
    let (id, body) = port.pending_context(session, actor).await.unwrap();
    assert!(!id.is_empty() && !body.is_empty());
    assert!(port.pending_context(session, "other").await.is_none());
    assert!(!port.consume(session, actor, "wrong-join").await);
}

pub async fn session_minutes_service_contract_tests(
    service: &dyn SessionMinutesService,
    query: ReadSessionMinutes,
) {
    let result = service.read(query.clone()).await.unwrap();
    assert_eq!(result.status, "not_started");
    assert!(
        service
            .citations(query, "other-document".into(), 0, 0)
            .await
            .is_err()
    );
}

pub async fn bot_brief_service_contract_tests(
    service: &dyn BotBriefService,
    query: ReadBotBrief,
    cutoff: i64,
) {
    let result = service.read(query.clone(), cutoff).await.unwrap();
    assert_eq!(result.bot_id, query.bot_id);
    assert_eq!(result.protocol, BOT_BRIEF_PROTOCOL);
    assert_eq!(result.cutoff_seq, cutoff);
    assert_eq!(result.status, "not_started");
    assert!(result.matters.is_empty() && result.references.is_empty());
    assert!(service.read(query, -1).await.is_err());
}

pub async fn self_bot_brief_service_contract_tests(
    service: &dyn SelfBotBriefService,
    query: SelfBotBriefQuery,
    expected_bot: &str,
) {
    let other = SelfBotBriefQuery {
        credential: query.credential.clone(),
        session_id: query.session_id.clone(),
        actor_id: Some("other-bot".into()),
    };
    let snapshot = service.prepare(query).await.unwrap();
    assert_eq!(snapshot.bot_id, expected_bot);
    assert!(service.read(other, snapshot.cutoff_seq).await.is_err());
}
