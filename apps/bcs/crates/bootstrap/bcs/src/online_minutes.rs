//! Optional minutes composition. No private defaults or credentials in source.
use bcs_api_http::ApiState;
use bcs_service_api::{
    core::minutes::MinutesCoreService,
    port::repo::{SessionRepoPort, minutes::MinutesRepoPort},
};
use std::sync::Arc;

pub(crate) fn wire(
    state: ApiState,
    sessions: Arc<dyn SessionRepoPort>,
    repo: Arc<dyn MinutesRepoPort>,
    queue: Arc<bcs_message_flow::queued_system::QueuedSystemAdmission>,
    client: Option<(String, Arc<dyn bcs_llm_api::LlmChatCompletionPort>)>,
) -> ApiState {
    let Some((model, llm)) = client else {
        return state;
    };
    let engine: Arc<dyn MinutesCoreService> = Arc::new(bcs_minutes::MinutesEngine::new(repo));
    let sources = state.message_service.clone();
    let dispatch = Arc::new(bcs_app_session::minutes_dispatch::MinutesDispatcher {
        sources: sources.clone(),
        engine: engine.clone(),
        joins: sessions.minutes_joins().map(|repo| {
            Arc::new(bcs_minutes::JoinService::new(repo))
                as Arc<dyn bcs_service_api::core::minutes::MinutesJoinCoreService>
        }),
        model,
        llm,
    });
    queue.bind_minutes(dispatch.clone());
    dispatch.run();
    state
        .with_bot_brief_service(Arc::new(bcs_app_session::BotBriefServiceImpl::new(
            sources.clone(),
            engine.clone(),
        )))
        .with_minutes_service(Arc::new(bcs_app_session::SessionMinutesServiceImpl::new(
            sources, engine,
        )))
}

/// Bind native Bot self authentication after the common ApiState is assembled.
pub(crate) fn wire_bot_identity(
    state: ApiState,
    registry: Arc<dyn bcs_service_api::core::BotRegistryCoreService>,
) -> crate::Result<ApiState> {
    let identity = Arc::new(bcs_app_bot::BotSelfServiceImpl::new(
        crate::agent_identity::build_agent_identity_port()?,
        registry,
    ));
    let state = if let Some(briefs) = state.bot_brief_service.clone() {
        let environment = state.manifest_env.clone();
        state.with_self_bot_brief_service(Arc::new(bcs_app_session::SelfBotBriefServiceImpl::new(
            identity.clone(),
            briefs,
            environment,
        )))
    } else {
        state
    };
    Ok(state.with_bot_self_service(identity))
}
