//! Real Session facade authorization; history remains a recorded application port.
use std::sync::{Arc,Mutex};
use async_trait::async_trait;
use bcs_app_session::{SessionServiceImpl,SelfBotBriefServiceImpl};
use bcs_service_api::application::v1::*;
use bcs_service_api::{GroupMessageHistoryService,GroupHistoryCommand,GroupHistoryResult,SessionHistoryCommand,SessionHistoryResult,GroupUseCaseError,
    BotRegistryCoreService,Participant,ParticipantRole};
use bcs_service_api::port::repo::{SessionRepoPort,NewSessionParams};
use bcs_bot::BotCore;
use bcs_group::{GroupCore,MemoryGroupRepo};
use bcs_bot_store::MemoryBotRepo;
use bcs_edge_permission_store::memory::{MemoryEdgeGrantStore, MemoryPermissionProfileStore};
use bcs_session::{SessionLaunchApplication,SessionManagementServiceImpl};
use bcs_session_store::MemorySessionRepo;
use bcs_test_support::{NoopCollaborationRuntimeService,NoopSystemMessageService};

#[derive(Default)]
struct History { calls:Mutex<Vec<SessionHistoryCommand>> }
#[async_trait]
impl GroupMessageHistoryService for History {
    async fn get_history(&self,_:GroupHistoryCommand)->Result<GroupHistoryResult,GroupUseCaseError> {unreachable!()}
    async fn get_session_history(&self,_:SessionHistoryCommand)->Result<SessionHistoryResult,GroupUseCaseError> {unreachable!()}
    async fn minutes_sources(&self,cmd:SessionHistoryCommand,_:i64)->Result<MinutesSourcePage,GroupUseCaseError> {
        self.calls.lock().unwrap().push(cmd);
        Ok(MinutesSourcePage { limited_coverage:false,view_key:"policy".into(),session_id:"g:1234abcd".into(),after_seq:0,scanned_through_seq:0,head_seq:0,completed:false,events:vec![]})
    }
}
fn caller(bot:Option<&str>,human:Option<&str>)->AuthenticatedCaller {
    AuthenticatedCaller {tenant:Some("local".into()),user:human.map(|id|AuthenticatedUserIdentity {id:id.into(),username:id.into(),display_name:None,full_name:None}),
        bot:bot.map(|id|AuthenticatedBotIdentity {bot_uuid:id.into(),owner_id:"owner".into(),app_id:0,agent_code:"test".into()}),app:None,access_key:None}
}
#[tokio::test]
async fn only_self_or_authorized_owner_can_project_exact_target_bot() {
    let groups_repo=Arc::new(MemoryGroupRepo::new());
    let groups=Arc::new(GroupCore::with_repo(groups_repo.clone()));
    let bot_repo = Arc::new(MemoryBotRepo::new());
    bot_repo.set_legacy_created_by_fallback(true);
    let bots = Arc::new(BotCore::with_repo(bot_repo.clone()));
    for bot in ["new-bot","other-bot","absent-bot"] {
        bots.register(bot.into(),Default::default()).await.unwrap();
        bots.save_created_by(bot,"owner",true).await.unwrap();
    }
    let grants = Arc::new(MemoryEdgeGrantStore::new(Arc::new(MemoryPermissionProfileStore::new())));
    let repo=Arc::new(MemorySessionRepo::new());
    let session=repo.create("g",NewSessionParams {id:Some("g:1234abcd".into()),participants:vec![
        Participant::bot("new-bot",ParticipantRole::Consultant),Participant::bot("other-bot",ParticipantRole::Driver)],..Default::default()}).await.unwrap();
    let sessions=Arc::new(SessionManagementServiceImpl::new(repo.clone(),groups_repo));
    let runtime=Arc::new(NoopCollaborationRuntimeService);
    let launch=Arc::new(SessionLaunchApplication::new(bots.clone(),groups.clone(),sessions.clone(),runtime.clone(),Arc::new(NoopSystemMessageService)));
    let history=Arc::new(History::default());
    let app=SessionServiceImpl::new(launch,sessions,groups,bots,grants,"local".into(),repo.clone(),history.clone(),runtime,Arc::new(NoopSystemMessageService))
        .with_bot_authority_hook(bcs_test_support::authority_hook_for(bot_repo));
    for (identity,target,ok) in [
        (caller(Some("new-bot"),None),"new-bot",true),
        (caller(Some("other-bot"),None),"new-bot",false),
        (caller(None,Some("owner")),"new-bot",true),
        (caller(None,Some("intruder")),"new-bot",false),
        (caller(None,None),"new-bot",false),
        (caller(Some("absent-bot"),None),"absent-bot",false),
        (caller(Some("new-bot"),Some("wrong-owner")),"new-bot",false),
    ] {
        let before=history.calls.lock().unwrap().len();
        let result=match select_principal(&identity,IdentityPolicy::HumanOrOwnedBot) {
            Ok(principal) => app.bot_brief_slice(ReadBotBrief {caller:principal,session_id:session.id.clone(),bot_id:target.into()},-1,None).await,
            Err(error) => Err(error),
        };
        assert_eq!(result.is_ok(),ok,"target={target}");
        let calls=history.calls.lock().unwrap();
        assert_eq!(calls.len()-before,usize::from(ok));
        if ok {assert_eq!(calls.last().unwrap().view_bot_id.as_deref(),Some(target));}
    }
    // Do not reuse a human draft from before the human recovery change.
    use sha2::{Digest,Sha256};
    let query=ReadSessionMinutes {caller:caller(None,Some("owner")),session_id:session.id.clone(),view_bot_id:Some("new-bot".into())};
    let page=app.minutes_sources(query.clone(),-1).await.unwrap();
    let view_key=|actor:&str, version:&str| format!("{:x}",Sha256::digest(serde_json::json!([
        "local","local",actor,"new-bot","policy","focus5-tail12-v10","attributed-corrections-v17",version
    ]).to_string().as_bytes()));
    let brief = app.bot_brief_slice(ReadBotBrief {
        caller: select_principal(&query.caller, IdentityPolicy::HumanOrOwnedBot).unwrap(),
        session_id: session.id.clone(), bot_id: "new-bot".into(),
    }, -1, None).await.unwrap();
    assert_eq!(brief.view_key,view_key("human_owner", "native-handover-v3"));
    assert_ne!(brief.view_key,view_key("human_owner", "native-handover-v2"));
    let derived = |version: &str| view_key("owner", version);
    assert_eq!(page.view_key,derived("native-tail-v9"));
    assert_ne!(page.view_key,derived("native-tail-v8"));
    assert_ne!(page.view_key,derived("native-tail-v7"));
    assert_ne!(page.view_key,derived("native-tail-v6"));
    assert_ne!(page.view_key,derived("native-tail-v5"));
    assert_ne!(page.view_key,derived("native-tail-v4"));
    assert_ne!(page.view_key,derived("native-tail-v3"));
    assert_ne!(page.view_key,derived("native-tail-v2"));
    assert_eq!(app.minutes_sources(query,-1).await.unwrap().view_key,page.view_key);

    // A persisted join can be validated before any model work. Changing the
    // participant mode while its first claim is pending invalidates it.
    let joins = repo.clone().minutes_joins().unwrap();
    joins.policy(&session.id, Some("local"), Some(true)).await.unwrap();
    repo.add_participant(&session.id, Participant::bot("absent-bot",ParticipantRole::Consultant))
        .await.unwrap();
    let grant = joins.pending(0).await.unwrap().unwrap();
    app.validate_minutes_join(&grant).await.unwrap();
    repo.update_participant_mode(&session.id, &grant.bot, ParticipantMode::Muted)
        .await.unwrap();
    assert!(app.validate_minutes_join(&grant).await.is_err());
}

struct Identity { calls:Mutex<usize>, revoke:bool }
#[async_trait]
impl BotSelfService for Identity {
    async fn get_me(
        &self,
        token: &str,
    ) -> Result<BotSelfView, ApplicationError> {
        self.get_me_with_actor(token, None).await
    }
    async fn get_me_with_actor(&self,token:&str,actor:Option<&str>)->Result<BotSelfView,ApplicationError> {
        let mut n=self.calls.lock().unwrap();*n+=1;
        if token!="test" || actor.is_some_and(|v|v!="new-bot") || (self.revoke && *n>1) {return Err(ApplicationError::Unauthenticated);}
        Ok(BotSelfView {registration_status:BotRegistrationStatus::Registered,agent_code:"agent".into(),bot:Some(bcs_service_api::types::AgentBotRegistration {
            bot_id:"new-bot".into(),name:None,summary:None,provider_id:None,provider_bot_ref:None})})
    }
}
struct Briefs;
#[async_trait]
impl BotBriefService for Briefs {
    async fn prepare(&self,q:ReadBotBrief)->Result<BotBrief,ApplicationError> {self.read(q,2).await}
    async fn read(&self,q:ReadBotBrief,_:i64)->Result<BotBrief,ApplicationError> {
        assert_eq!(q.bot_id,"new-bot");assert_eq!(q.caller.bot_uuid(),Some("new-bot"));
        Ok(BotBrief {bot_id:q.bot_id,cutoff_seq:2,status:"ready".into(),..Default::default()})
    }
}
fn self_query(actor:Option<&str>)->SelfBotBriefQuery {SelfBotBriefQuery {credential:"test".into(),actor_id:actor.map(str::to_owned),session_id:"s".into()}}
#[tokio::test]
async fn native_identity_is_verified_and_cannot_select_another_bot() {
    let app=SelfBotBriefServiceImpl::new(Arc::new(Identity {calls:Mutex::new(0),revoke:false}),Arc::new(Briefs),"local".into());
    bcs_test_support::contract::minutes::self_bot_brief_service_contract_tests(
        &app, self_query(None), "new-bot",
    ).await;
}
#[tokio::test]
async fn native_token_revocation_during_result_read_discards_result() {
    let app=SelfBotBriefServiceImpl::new(Arc::new(Identity {calls:Mutex::new(0),revoke:true}),Arc::new(Briefs),"local".into());
    assert!(app.read(self_query(None),2).await.is_err());
}
