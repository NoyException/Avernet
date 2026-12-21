//! Bot-facing private snapshot transport; authorization is application-owned.
use axum::{Router, Json, extract::{State, Path, Query, Extension}, routing::post, response::{Response, IntoResponse}};
use axum::extract::rejection::{PathRejection, QueryRejection};
use serde::Deserialize;
use bcs_service_api::application::v1::{ApplicationError, AuthenticatedCaller, IdentityPolicy, ReadBotBrief, select_principal};
use crate::v1::common::{ApiState, Envelope, ErrorResponse, RequestId, IdentityPolicyMethodRouterExt, application_error_response, invalid_request};

#[derive(Deserialize)]
pub struct BriefQuery { pub bot_id: Option<String>, pub cutoff_seq: Option<i64>, pub after_message_id: Option<String> }

pub fn router() -> Router<ApiState> {
    Router::new().route("/sessions/{session_id}/bot-brief",
        post(prepare).get(read).identity_policy(IdentityPolicy::HumanOrOwnedBot))
}
async fn run(state: ApiState, caller: AuthenticatedCaller, id: RequestId, session: String,
    query: BriefQuery, prepare: bool) -> Result<Response, ErrorResponse> {
    let principal = select_principal(&caller, IdentityPolicy::HumanOrOwnedBot)
        .map_err(|e| application_error_response(&id,e))?;
    let bot_id = query.bot_id.or_else(|| principal.bot_uuid().map(str::to_owned))
        .ok_or_else(|| invalid_request(&id,"Human caller must specify bot_id"))?;
    let service = state.bot_brief_service.ok_or_else(|| application_error_response(&id,
        ApplicationError::invalid("brief_disabled", "Bot history briefs are not configured")))?;
    let input = ReadBotBrief { caller:principal, session_id:session, bot_id };
    let result = if prepare {
        if query.cutoff_seq.is_some() { return Err(invalid_request(&id,"Prepare fixes its own cutoff")); }
        match query.after_message_id {
            Some(message_id) => service.prepare_after(input, message_id).await,
            None => service.prepare(input).await,
        }
    } else {
        if query.after_message_id.is_some() { return Err(invalid_request(&id,"after_message_id is POST-only")); }
        let cutoff = query.cutoff_seq.ok_or_else(|| invalid_request(&id,"cutoff_seq is required"))?;
        service.read(input,cutoff).await
    }.map_err(|e| application_error_response(&id,e))?;
    Ok(([(axum::http::header::CACHE_CONTROL,"no-store")],
        Json(Envelope::success(20_000,"OK",result,id.0))).into_response())
}
async fn prepare(State(state): State<ApiState>, Extension(caller): Extension<AuthenticatedCaller>,
    Extension(id): Extension<RequestId>, path: Result<Path<String>, PathRejection>, query: Result<Query<BriefQuery>, QueryRejection>)
    -> Result<Response, ErrorResponse> {
    let Path(session) = path.map_err(|e| invalid_request(&id,e.body_text()))?;
    let Query(query) = query.map_err(|e| invalid_request(&id,e.body_text()))?;
    run(state,caller,id,session,query,true).await
}
async fn read(State(state): State<ApiState>, Extension(caller): Extension<AuthenticatedCaller>,
    Extension(id): Extension<RequestId>, path: Result<Path<String>, PathRejection>, query: Result<Query<BriefQuery>, QueryRejection>)
    -> Result<Response, ErrorResponse> {
    let Path(session) = path.map_err(|e| invalid_request(&id,e.body_text()))?;
    let Query(query) = query.map_err(|e| invalid_request(&id,e.body_text()))?;
    run(state,caller,id,session,query,false).await
}
