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
            state.with_minutes_service(Arc::new(bcs_app_session::SessionMinutesServiceImpl::new(sources, Arc::new(worker))))
        }
        _ => panic!("Configure both BCS_MINUTES_WORKER_URL and BCS_MINUTES_WORKER_TOKEN, or neither"),
    }
}
