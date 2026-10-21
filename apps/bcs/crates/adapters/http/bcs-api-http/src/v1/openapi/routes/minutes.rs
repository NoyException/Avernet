use axum::{Router, Json, extract::{State, Path, Query, Extension}, routing::get, response::{Response, IntoResponse}};
use serde::Deserialize;
use axum::extract::rejection::{PathRejection, QueryRejection};
use bcs_service_api::application::v1::{ApplicationError, AuthenticatedCaller, ReadSessionMinutes};
use crate::v1::common::{ApiState, Envelope, ErrorResponse, RequestId, application_error_response, invalid_request};

#[derive(Deserialize)]
pub struct MinutesQuery { pub view_bot_id: Option<String> }

pub fn router() -> Router<ApiState> {
    Router::new().route("/sessions/{session_id}/minutes", get(read).post(start))
}

async fn run(state: ApiState, caller: AuthenticatedCaller, id: RequestId, session_id: String,
    query: MinutesQuery, start: bool) -> Result<Response, ErrorResponse> {
    let service = state.minutes_service.ok_or_else(|| application_error_response(&id,
        ApplicationError::invalid("minutes_disabled", "Online minutes are not configured")))?;
    let input = ReadSessionMinutes { caller, session_id, view_bot_id: query.view_bot_id };
    let result = if start { service.start(input).await } else { service.read(input).await }
        .map_err(|e| application_error_response(&id, e))?;
    Ok(([(axum::http::header::CACHE_CONTROL, "no-store")],
        Json(Envelope::success(20_000, "OK", result, id.0))).into_response())
}

async fn read(State(state): State<ApiState>, Extension(caller): Extension<AuthenticatedCaller>,
    Extension(id): Extension<RequestId>, path: Result<Path<String>, PathRejection>, query: Result<Query<MinutesQuery>, QueryRejection>)
    -> Result<Response, ErrorResponse> {
    let Path(session) = path.map_err(|e| invalid_request(&id,e.body_text()))?;
    let Query(query) = query.map_err(|e| invalid_request(&id,e.body_text()))?;
    run(state, caller, id, session, query, false).await
}

async fn start(State(state): State<ApiState>, Extension(caller): Extension<AuthenticatedCaller>,
    Extension(id): Extension<RequestId>, path: Result<Path<String>, PathRejection>, query: Result<Query<MinutesQuery>, QueryRejection>)
    -> Result<Response, ErrorResponse> {
    let Path(session) = path.map_err(|e| invalid_request(&id,e.body_text()))?;
    let Query(query) = query.map_err(|e| invalid_request(&id,e.body_text()))?;
    run(state, caller, id, session, query, true).await
}
