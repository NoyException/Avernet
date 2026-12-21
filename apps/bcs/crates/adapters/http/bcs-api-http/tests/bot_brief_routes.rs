//! Native credential and Gateway history-brief transport conformance.
use std::sync::Arc;
use async_trait::async_trait;
use axum::http::StatusCode;
use bcs_service_api::application::v1::*;
use tower::ServiceExt;
#[allow(dead_code)]
mod register_support;
use register_support::test_state;
#[path = "register_support/requests.rs"]
mod requests;
use requests::{bare_request, response_json};
#[path = "register_support/authenticated_requests.rs"]
mod authenticated_requests;

struct UnusedRegister;
#[async_trait]
impl RegisterService for UnusedRegister {
    async fn issue_register_token(&self,_:IssueRegisterToken)->Result<RegisterTokenView,ApplicationError>{unreachable!()}
    async fn register_bot(&self,_:RegisterBot)->Result<BotRegistration,ApplicationError>{unreachable!()}
}
struct Brief;
#[async_trait]
impl SelfBotBriefService for Brief {
    async fn prepare(&self,q:SelfBotBriefQuery)->Result<BotBrief,ApplicationError>{self.read(q,7).await}
    async fn read(&self,q:SelfBotBriefQuery,cutoff:i64)->Result<BotBrief,ApplicationError>{
        if q.credential!="test-bot" {return Err(ApplicationError::Unauthenticated);}
        if q.actor_id.as_deref().is_some_and(|v|v!="bot-a") {return Err(ApplicationError::forbidden("Wrong actor"));}
        assert_eq!(q.session_id,"g:s");
        Ok(BotBrief {bot_id:"bot-a".into(),cutoff_seq:cutoff,status:"ready".into(),protocol:BOT_BRIEF_PROTOCOL.into(),
            matters:vec![BriefMatter {subject:"测试与放行".into(),summary:BriefItem {text:"测试通过".into(),refs:vec!["S1".into()]},remaining:vec![]}],..Default::default()})
    }
}
fn app()->axum::Router {
    bcs_api_http::router(test_state(Arc::new(UnusedRegister)).with_self_bot_brief_service(Arc::new(Brief)))
}
#[tokio::test]
async fn prepare_and_read_use_native_identity_without_gateway_principal() {
    for (method,url) in [("POST","/api/v1/collaboration/sessions/g%3As/bot-brief"),("GET","/api/v1/collaboration/sessions/g%3As/bot-brief?cutoff_seq=7")] {
        let mut req=bare_request(method,url);req.headers_mut().insert("authorization","Bearer test-bot".parse().unwrap());
        let response=app().oneshot(req).await.unwrap();assert_eq!(response.status(),StatusCode::OK);
        assert_eq!(response.headers()["cache-control"],"no-store");
        let body=response_json(response).await;assert_eq!(body["data"]["bot_id"],"bot-a");assert_eq!(body["data"]["cutoff_seq"],7);
        assert_eq!(body["data"]["protocol"],BOT_BRIEF_PROTOCOL);
        assert_eq!(body["data"]["matters"][0]["subject"],"测试与放行");
    }
}
#[tokio::test]
async fn native_requests_cannot_choose_another_target_or_supply_prepare_cutoff() {
    for (method,query) in [("POST","?bot_id=other"),("POST","?cutoff_seq=7"),("GET",""),("GET","?cutoff_seq=abc")] {
        let mut req=bare_request(method,&format!("/api/v1/collaboration/sessions/g%3As/bot-brief{query}"));
        req.headers_mut().insert("authorization","Bearer test-bot".parse().unwrap());
        let response=app().oneshot(req).await.unwrap();assert_eq!(response.status(),StatusCode::BAD_REQUEST);
        assert_eq!(response.headers()["cache-control"],"no-store");
    }
}
#[tokio::test]
async fn unauthenticated_duplicate_and_forged_actor_fail_closed() {
    for token in [None,Some("Bearer bad"),Some("Basic test-bot")] {
        let mut req=bare_request("POST","/api/v1/collaboration/sessions/g%3As/bot-brief");
        if let Some(token)=token {req.headers_mut().insert("authorization",token.parse().unwrap());}
        assert_eq!(app().oneshot(req).await.unwrap().status(),StatusCode::UNAUTHORIZED);
    }
    let mut req=bare_request("POST","/api/v1/collaboration/sessions/g%3As/bot-brief");
    req.headers_mut().append("authorization","Bearer test-bot".parse().unwrap());
    req.headers_mut().append("authorization","Bearer test-bot".parse().unwrap());
    assert_eq!(app().oneshot(req).await.unwrap().status(),StatusCode::UNAUTHORIZED);
    let mut req=bare_request("POST","/api/v1/collaboration/sessions/g%3As/bot-brief");
    req.headers_mut().insert("authorization","Bearer test-bot".parse().unwrap());
    req.headers_mut().insert("x-bcn-actor-bot-id","other-bot".parse().unwrap());
    assert_eq!(app().oneshot(req).await.unwrap().status(),StatusCode::FORBIDDEN);
}
#[tokio::test]
async fn openapi_target_route_still_requires_signed_gateway_identity() {
    let mut req=bare_request("POST","/openapi/v1/collaboration/sessions/g%3As/bot-brief?bot_id=bot-a");
    req.headers_mut().insert("authorization","Bearer test-bot".parse().unwrap());
    assert_eq!(app().oneshot(req).await.unwrap().status(),StatusCode::UNAUTHORIZED);
}

struct Preview;
#[async_trait]
impl BotBriefService for Preview {
    async fn prepare(&self,_:ReadBotBrief)->Result<BotBrief,ApplicationError>{unreachable!()}
    async fn prepare_after(&self,q:ReadBotBrief,id:String)->Result<BotBrief,ApplicationError>{
        assert_eq!(q.session_id,"g:s");assert_eq!(q.bot_id,"bot-a");assert_eq!(id,"message-1");
        Ok(BotBrief{bot_id:q.bot_id,cutoff_seq:3,status:"pending".into(),protocol:BOT_BRIEF_PROTOCOL.into(),..Default::default()})
    }
    async fn read(&self,_:ReadBotBrief,_:i64)->Result<BotBrief,ApplicationError>{unreachable!()}
}
#[tokio::test]
async fn signed_gateway_historical_preview_dispatches_marker_and_is_no_store() {
    let state=test_state(Arc::new(UnusedRegister)).with_bot_brief_service(Arc::new(Preview));
    let req=authenticated_requests::authenticated_request("POST",
        "/openapi/v1/collaboration/sessions/g%3As/bot-brief?bot_id=bot-a&after_message_id=message-1",serde_json::json!({}));
    let response=bcs_api_http::router(state).oneshot(req).await.unwrap();
    assert_eq!(response.status(),StatusCode::OK);assert_eq!(response.headers()["cache-control"],"no-store");
    let body=response_json(response).await;assert_eq!(body["data"]["cutoff_seq"],3);assert_eq!(body["data"]["status"],"pending");
}
#[tokio::test]
async fn historical_preview_rejects_conflicting_or_get_marker_arguments() {
    for (method,query) in [("POST","bot_id=bot-a&after_message_id=message-1&cutoff_seq=3"),
                           ("GET","bot_id=bot-a&after_message_id=message-1&cutoff_seq=3")] {
        let state=test_state(Arc::new(UnusedRegister)).with_bot_brief_service(Arc::new(Preview));
        let req=authenticated_requests::authenticated_request(method,
            &format!("/openapi/v1/collaboration/sessions/g%3As/bot-brief?{query}"),serde_json::json!({}));
        assert_eq!(bcs_api_http::router(state).oneshot(req).await.unwrap().status(),StatusCode::BAD_REQUEST);
    }
}

struct Minutes;

#[async_trait]
impl SessionMinutesService for Minutes {
    async fn read(&self, query: ReadSessionMinutes) -> Result<MinutesDocument, ApplicationError> {
        assert_eq!(query.session_id, "g:s");
        Ok(MinutesDocument { status: "not_started".into(), ..Default::default() })
    }

    async fn start(&self, query: ReadSessionMinutes) -> Result<MinutesDocument, ApplicationError> {
        assert_eq!(query.session_id, "g:s");
        Ok(MinutesDocument { status: "pending".into(), ..Default::default() })
    }

    async fn citations(&self, query: ReadSessionMinutes, document: String, revision: u64, block: usize)
        -> Result<Vec<MinutesCitation>, ApplicationError> {
        assert_eq!(query.session_id, "g:s");
        assert_eq!(query.view_bot_id.as_deref(), Some("bot-a"));
        if document != "view" || revision != 7 || block != 0 {
            return Err(ApplicationError::conflict("minutes_view_changed", "Refresh minutes"));
        }
        Ok(vec![MinutesCitation {
            speaker_name: None,
            event_id: "m42".into(), seq: 42, speaker: "甲".into(), occurred_at: 500,
            text: Some("决定周五上线".into()), context: false, activity: None,
        }])
    }
}

#[async_trait]
impl SessionMessageService for Minutes {
    async fn list(&self, _: ListSessionMessages)
        -> Result<Vec<bcs_service_api::GroupMessage>, ApplicationError> {
        unreachable!()
    }

    async fn minutes_policy(&self, _: AuthenticatedCaller, id: &str, enabled: Option<bool>)
        -> Result<bool, ApplicationError> {
        assert_eq!(id, "g:s");
        Ok(enabled.unwrap_or(false))
    }
}

#[tokio::test]
async fn signed_minutes_routes_bind_the_reader_document_and_revision() {
    use serde_json::json;
    let mut state = test_state(Arc::new(UnusedRegister))
        .with_minutes_service(Arc::new(Minutes))
        .with_bot_brief_service(Arc::new(Preview));
    state.message_service = Arc::new(Minutes);
    let router = bcs_api_http::router(state);
    let path = "/openapi/v1/collaboration/sessions/g%3As/minutes";
    let sources = "/sources?view_bot_id=bot-a&document_id=view&block=0&revision=7";
    for (method, suffix, body, pointer, expected) in [
        ("GET", "", json!({}), "/status", json!("not_started")),
        ("POST", "", json!({}), "/status", json!("pending")),
        ("GET", sources, json!({}), "/0/speaker", json!("甲")),
        ("GET", "/join-brief", json!({}), "/enabled", json!(false)),
        ("POST", "/join-brief", json!({"enabled":true}), "/enabled", json!(true)),
    ] {
        let request = authenticated_requests::authenticated_request(method, &format!("{path}{suffix}"), body);
        let response = router.clone().oneshot(request).await.unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        assert_eq!(response.headers()["cache-control"], "no-store");
        let body = response_json(response).await;
        if suffix.is_empty() {
            let keys: std::collections::BTreeSet<_> = body["data"]
                .as_object()
                .expect("minutes document object")
                .keys()
                .map(String::as_str)
                .collect();
            assert_eq!(keys, [
                "blocks", "document_id", "limited_coverage", "revision", "status",
            ].into_iter().collect());
        }
        assert_eq!(body["data"].pointer(pointer), Some(&expected));
    }
    for (method, suffix, body, status) in [
        ("GET", "/sources", json!({}), StatusCode::BAD_REQUEST),
        ("GET", "/sources?view_bot_id=bot-a&document_id=view&block=0&revision=6", json!({}), StatusCode::CONFLICT),
        ("POST", "/join-brief", json!({"enabled":"true"}), StatusCode::BAD_REQUEST),
        ("POST", "/join-brief", json!({"enabled":true, "bot_id":"bot-b"}), StatusCode::BAD_REQUEST),
    ] {
        let request = authenticated_requests::authenticated_request(method, &format!("{path}{suffix}"), body);
        assert_eq!(router.clone().oneshot(request).await.unwrap().status(), status);
    }
}
