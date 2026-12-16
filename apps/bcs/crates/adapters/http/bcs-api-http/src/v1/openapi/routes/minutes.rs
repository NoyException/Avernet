use crate::v1::common::{
    ApiState, Envelope, ErrorResponse, RequestId, application_error_response, invalid_request,
};
use axum::extract::rejection::{PathRejection, QueryRejection};
use axum::{
    Json, Router,
    extract::{Extension, Path, Query, State},
    response::{IntoResponse, Response},
    routing::get,
};
use bcs_service_api::application::v1::{ApplicationError, AuthenticatedCaller, ReadSessionMinutes};
use serde::Deserialize;

#[derive(Deserialize)]
pub struct MinutesQuery {
    pub view_bot_id: Option<String>,
}

pub fn router() -> Router<ApiState> {
    Router::new()
        .route("/sessions/{session_id}/minutes", get(read).post(start))
        .route("/sessions/{session_id}/minutes/sources", get(sources))
        .route(
            "/sessions/{session_id}/minutes/join-brief",
            get(policy).post(update_policy),
        )
}

async fn run(
    state: ApiState,
    caller: AuthenticatedCaller,
    id: RequestId,
    session_id: String,
    query: MinutesQuery,
    start: bool,
) -> Result<Response, ErrorResponse> {
    let service = state.minutes_service.ok_or_else(|| {
        application_error_response(
            &id,
            ApplicationError::invalid("minutes_disabled", "Online minutes are not configured"),
        )
    })?;
    let input = ReadSessionMinutes {
        caller,
        session_id,
        view_bot_id: query.view_bot_id,
    };
    let result = if start {
        service.start(input).await
    } else {
        service.read(input).await
    }
    .map_err(|e| application_error_response(&id, e))?;
    Ok((
        [(axum::http::header::CACHE_CONTROL, "no-store")],
        Json(Envelope::success(20_000, "OK", result, id.0)),
    )
        .into_response())
}

async fn read(
    State(state): State<ApiState>,
    Extension(caller): Extension<AuthenticatedCaller>,
    Extension(id): Extension<RequestId>,
    path: Result<Path<String>, PathRejection>,
    query: Result<Query<MinutesQuery>, QueryRejection>,
) -> Result<Response, ErrorResponse> {
    let Path(session) = path.map_err(|e| invalid_request(&id, e.body_text()))?;
    let Query(query) = query.map_err(|e| invalid_request(&id, e.body_text()))?;
    run(state, caller, id, session, query, false).await
}

async fn start(
    State(state): State<ApiState>,
    Extension(caller): Extension<AuthenticatedCaller>,
    Extension(id): Extension<RequestId>,
    path: Result<Path<String>, PathRejection>,
    query: Result<Query<MinutesQuery>, QueryRejection>,
) -> Result<Response, ErrorResponse> {
    let Path(session) = path.map_err(|e| invalid_request(&id, e.body_text()))?;
    let Query(query) = query.map_err(|e| invalid_request(&id, e.body_text()))?;
    run(state, caller, id, session, query, true).await
}

#[derive(Deserialize)]
struct CitationQuery {
    view_bot_id: Option<String>,
    document_id: String,
    revision: u64,
    block: usize,
}

async fn sources(
    State(state): State<ApiState>,
    Extension(caller): Extension<AuthenticatedCaller>,
    Extension(id): Extension<RequestId>,
    Path(session_id): Path<String>,
    query: Result<Query<CitationQuery>, QueryRejection>,
) -> Result<Response, ErrorResponse> {
    let Query(query) = query.map_err(|e| invalid_request(&id, e.body_text()))?;
    let service = state
        .minutes_service
        .ok_or_else(|| invalid_request(&id, "Minutes unavailable"))?;
    let input = ReadSessionMinutes {
        caller,
        session_id,
        view_bot_id: query.view_bot_id,
    };
    let result = service
        .citations(input, query.document_id, query.revision, query.block)
        .await
        .map_err(|e| application_error_response(&id, e))?;
    Ok((
        [(axum::http::header::CACHE_CONTROL, "no-store")],
        Json(Envelope::success(20_000, "OK", result, id.0)),
    )
        .into_response())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct JoinPolicy {
    enabled: bool,
}

async fn policy(
    State(state): State<ApiState>,
    Extension(caller): Extension<AuthenticatedCaller>,
    Extension(id): Extension<RequestId>,
    Path(session): Path<String>,
) -> Result<Response, ErrorResponse> {
    manage(state, caller, id, session, None).await
}

async fn update_policy(
    State(state): State<ApiState>,
    Extension(caller): Extension<AuthenticatedCaller>,
    Extension(id): Extension<RequestId>,
    Path(session): Path<String>,
    body: Result<Json<JoinPolicy>, axum::extract::rejection::JsonRejection>,
) -> Result<Response, ErrorResponse> {
    let Json(policy) = body.map_err(|e| invalid_request(&id, e.body_text()))?;
    manage(state, caller, id, session, Some(policy.enabled)).await
}

async fn manage(
    state: ApiState,
    caller: AuthenticatedCaller,
    id: RequestId,
    session: String,
    setting: Option<bool>,
) -> Result<Response, ErrorResponse> {
    if setting == Some(true) && state.bot_brief_service.is_none() {
        return Err(invalid_request(&id, "Brief generation unavailable"));
    }
    let enabled = state
        .message_service
        .minutes_policy(caller, &session, setting)
        .await
        .map_err(|e| application_error_response(&id, e))?;
    Ok((
        [(axum::http::header::CACHE_CONTROL, "no-store")],
        Json(Envelope::success(
            20_000,
            "OK",
            serde_json::json!({"enabled":enabled}),
            id.0,
        )),
    )
        .into_response())
}
