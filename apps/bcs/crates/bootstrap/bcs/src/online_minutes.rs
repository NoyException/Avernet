//! Optional minutes composition. No private defaults or credentials in source.
use std::sync::Arc;
use bcs_api_http::ApiState;
use bcs_service_api::application::v1::SessionMessageService;

pub(crate) fn wire(state: ApiState, sources: Arc<dyn SessionMessageService>) -> ApiState {
    let endpoint = std::env::var("BCS_MINUTES_WORKER_URL").ok();
    let token = std::env::var("BCS_MINUTES_WORKER_TOKEN").ok();
    match (endpoint, token) {
        (None, None) => state,
        (Some(endpoint), Some(token)) => {
            let worker = bcs_minutes_client::HttpMinutesWorker::new(&endpoint, token)
                .expect("Invalid optional minutes worker configuration");
            let worker = Arc::new(worker);
            state.with_bot_brief_service(Arc::new(bcs_app_session::BotBriefServiceImpl::new(sources.clone(), worker.clone())))
                .with_minutes_service(Arc::new(bcs_app_session::SessionMinutesServiceImpl::new(sources, worker)))
        }
        _ => panic!("Configure both BCS_MINUTES_WORKER_URL and BCS_MINUTES_WORKER_TOKEN, or neither"),
    }
}

/// Bind native Bot self authentication after the common ApiState is assembled.
pub(crate) fn wire_bot_identity(state: ApiState, registry: Arc<dyn bcs_service_api::core::BotRegistryCoreService>) -> crate::Result<ApiState> {
    let identity = Arc::new(bcs_app_bot::BotSelfServiceImpl::new(crate::agent_identity::build_agent_identity_port()?, registry));
    let state = if let Some(briefs) = state.bot_brief_service.clone() {
        let environment = state.manifest_env.clone();
        state.with_self_bot_brief_service(Arc::new(bcs_app_session::SelfBotBriefServiceImpl::new(identity.clone(), briefs, environment)))
    } else { state };
    Ok(state.with_bot_self_service(identity))
}
