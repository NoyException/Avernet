//! Private Bot history summary client contract; no business messages are dispatched.
use bcs_cli::BcsClient;
use wiremock::{Mock,MockServer,ResponseTemplate,matchers::{method,path,query_param,bearer_token}};

#[tokio::test]
async fn native_prepare_and_read_use_same_bot_credential_and_fixed_cutoff() {
    let server=MockServer::start().await;
    let client=BcsClient::with_token(server.uri(),"test-only-native-credential");
    Mock::given(method("POST")).and(path("/api/v1/collaboration/sessions/g%3As/bot-brief"))
        .and(bearer_token("test-only-native-credential"))
        .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({"code":20000,"data":{"bot_id":"new-bot","cutoff_seq":9,"status":"pending"}})))
        .expect(1).mount(&server).await;
    Mock::given(method("GET")).and(path("/api/v1/collaboration/sessions/g%3As/bot-brief"))
        .and(query_param("cutoff_seq","9")).and(bearer_token("test-only-native-credential"))
        .respond_with(ResponseTemplate::new(200).set_body_json(serde_json::json!({"code":20000,"data":{"bot_id":"new-bot","cutoff_seq":9,"status":"ready"}})))
        .expect(1).mount(&server).await;
    assert_eq!(client.session_brief("g:s",None,None).await.unwrap()["status"],"pending");
    assert_eq!(client.session_brief("g:s",None,Some(9)).await.unwrap()["status"],"ready");
}
#[tokio::test]
async fn explicit_human_target_uses_gateway_boundary_and_hides_error_body() {
    let server=MockServer::start().await;
    let client=BcsClient::with_token(format!("{}/api/v1/collaboration",server.uri()),"test-only-human-credential");
    Mock::given(method("POST")).and(path("/openapi/v1/collaboration/sessions/s/bot-brief"))
        .and(query_param("bot_id","target-bot"))
        .respond_with(ResponseTemplate::new(403).set_body_string("PRIVATE_CANARY"))
        .expect(1).mount(&server).await;
    let error=client.session_brief("s",Some("target-bot"),None).await.unwrap_err().to_string();
    assert!(!error.contains("PRIVATE_CANARY"));
}
