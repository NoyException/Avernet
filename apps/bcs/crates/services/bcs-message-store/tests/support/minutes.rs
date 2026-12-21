use super::*;
use bcs_service_api::port::repo::MessageRepoPort;
use bcs_domain::{MessageVisibilityDomain, NewMessage, SenderType};

async fn contract(repo: &dyn MessageRepoPort) {
    let session = "contract-group:abcd1234";
    for i in 0..5 {
        repo.append_message(NewMessage {
            group_id: "contract-group".into(), session_id: session.into(), sender_id: "human_1".into(),
            sender_type: SenderType::Human, message_type: "chat".into(),
            content: serde_json::json!({"text":format!("message-{i}")}),
            client_msg_id: None, owner_bot_id: None, visibility_domain: MessageVisibilityDomain::Chat,
            audience: None, created_at: 100, run_id: String::new(),
        }).await.unwrap();
    }
    let head = repo.get_current_seq(session).await.unwrap();
    let first = repo.scan_minutes_sources(session, 0, head, 2).await.unwrap();
    assert_eq!(first.iter().map(|m| m.session_seq).collect::<Vec<_>>(), vec![1,2]);
    let last = repo.scan_minutes_sources(session, 2, 4, 20).await.unwrap();
    assert_eq!(last.iter().map(|m| m.session_seq).collect::<Vec<_>>(), vec![3,4]);
    assert!(repo.scan_minutes_sources(session, head, head, 20).await.unwrap().is_empty());
    assert!(repo.scan_minutes_sources("another-session", 0, head, 20).await.unwrap().is_empty());
    for (after,through,limit) in [(-1,5,2),(3,2,2),(0,5,0),(0,5,101)] {
        assert!(repo.scan_minutes_sources(session,after,through,limit).await.is_err());
    }
}

#[tokio::test]
async fn memory_minutes_sources_contract() { contract(&MemoryMessageRepo::new()).await; }

#[tokio::test]
async fn sqlite_minutes_sources_contract_and_environment_head() {
    let db = sqlite_db().await;
    let repo = MySqlMessageStore::sqlite(db.clone(), "dev".into());
    contract(&repo).await;
    let other = MySqlMessageStore::sqlite(db, "other".into());
    assert_eq!(other.get_current_seq("contract-group:abcd1234").await.unwrap(),0);
    assert!(other.scan_minutes_sources("contract-group:abcd1234",0,10,20).await.unwrap().is_empty());
}
