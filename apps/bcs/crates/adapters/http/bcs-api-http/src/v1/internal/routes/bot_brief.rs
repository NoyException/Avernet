//! Explicit native-Bot pull, outside the Gateway header boundary like /bots/me.
use axum::{Router, Json, extract::{State, Path, Query}, http::HeaderMap, routing::post, response::{Response, IntoResponse}};
use axum::extract::rejection::{PathRejection, QueryRejection};
use bcs_service_api::application::v1::{ApplicationError, SelfBotBriefQuery};
use serde::Deserialize;
use crate::v1::common::{ApiState, Envelope, RequestId, application_error_response};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct BriefQuery { cutoff_seq: Option<i64> }
pub fn router() -> Router<ApiState> {
    Router::new().route("/sessions/{session_id}/bot-brief",post(prepare).get(read))
}
async fn run(state: ApiState, headers: HeaderMap, path: Result<Path<String>,PathRejection>,
    query: Result<Query<BriefQuery>,QueryRejection>, prepare: bool) -> Response {
    let id = RequestId::from_headers(&headers);
    let result = async {
        let credential =
            crate::v1::common::bearer_token(&headers)?.to_owned();
        let actor_id = bcs_auth_api::expected_actor_id(&headers).map_err(|_| ApplicationError::Unauthenticated)?.map(str::to_owned);
        let Path(session_id) = path.map_err(|_| ApplicationError::invalid("invalid_request","Invalid Session path"))?;
        let Query(query) = query.map_err(|_| ApplicationError::invalid("invalid_request","Invalid brief query"))?;
        let service = state.self_bot_brief_service.ok_or_else(|| ApplicationError::invalid("brief_disabled","Bot briefs are not configured"))?;
        let input = SelfBotBriefQuery { credential,actor_id,session_id };
        if prepare {
            if query.cutoff_seq.is_some() { return Err(ApplicationError::invalid("invalid_request","Prepare fixes its own cutoff")); }
            service.prepare(input).await
        } else {
            let cutoff = query.cutoff_seq.ok_or_else(|| ApplicationError::invalid("invalid_request","cutoff_seq is required"))?;
            service.read(input,cutoff).await
        }
    }.await;
    let mut response = match result {
        Ok(value) => Json(Envelope::success(20_000,"OK",value,id.0)).into_response(),
        Err(error) => application_error_response(&id,error).into_response(),
    };
    response.headers_mut().insert(axum::http::header::CACHE_CONTROL,axum::http::HeaderValue::from_static("no-store"));
    response
}
async fn prepare(State(state): State<ApiState>, headers: HeaderMap, path: Result<Path<String>,PathRejection>, query: Result<Query<BriefQuery>,QueryRejection>) -> Response {
    run(state,headers,path,query,true).await
}
async fn read(State(state): State<ApiState>, headers: HeaderMap, path: Result<Path<String>,PathRejection>, query: Result<Query<BriefQuery>,QueryRejection>) -> Response {
    run(state,headers,path,query,false).await
}
