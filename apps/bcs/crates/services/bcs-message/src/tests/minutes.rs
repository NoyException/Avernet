use super::*;

#[tokio::test]
async fn minutes_chat_projection_orders_and_skips_private_sources() {
    let (service, repo, _sessions, _fallback, session) = service_fixture(GroupStrategy::Chat,0,0,Vec::new()).await;
    _sessions.add_participant(&session,Participant::bot("mgr",ParticipantRole::Driver)).await.unwrap();
    append_history(&repo,"group-1",&session,"mgr","public-one",None).await;
    append_history(&repo,"group-1",&session,"worker-a","private-a",Some("worker-a")).await;
    append_history(&repo,"group-1",&session,"mgr","public-two",None).await;
    let page = service.minutes_sources(session_cmd("group-1",&session,Some("mgr")),0).await.unwrap();
    assert_eq!(page.events.iter().map(|e| e.text.as_str()).collect::<Vec<_>>(), vec!["public-one","public-two"]);
    assert_eq!(page.scanned_through_seq,3);
    assert!(page.events.iter().all(|e|e.reference_readers.is_empty()), "Chat must not multiply per-reader join-window reads");
    assert!(page.events.windows(2).all(|p|p[0].seq<p[1].seq));
    let meta = service.minutes_sources(session_cmd("group-1",&session,Some("mgr")),-1).await.unwrap();
    assert!(meta.events.is_empty());
    assert_eq!(meta.view_key,page.view_key);
    let next = service.minutes_sources(session_cmd("group-1",&session,Some("mgr")),3).await.unwrap();
    assert!(next.events.is_empty());
    assert_eq!(page.view_key,next.view_key);
    _sessions.add_participant(&session,Participant::bot("another",ParticipantRole::Consultant)).await.unwrap();
    let later=service.minutes_sources(session_cmd("group-1",&session,Some("mgr")),-1).await.unwrap();
    assert_eq!(later.view_key,page.view_key);
    assert!(service.minutes_sources(session_cmd("group-1",&session,Some("stranger")),0).await.is_err());
}

#[tokio::test]
async fn minutes_never_falls_back_before_canonical_cutoff() {
    let (service, _repo, _sessions, fallback, session) = service_fixture(GroupStrategy::ManagerWorker,0,u64::MAX,Vec::new()).await;
    _sessions.add_participant(&session,Participant::bot("mgr",ParticipantRole::Manager)).await.unwrap();
    assert!(service.minutes_sources(session_cmd("group-1",&session,Some("mgr")),0).await.is_err());
    assert_eq!(*fallback.session_calls.lock().await,0);
}

#[tokio::test]
async fn minutes_empty_session_keeps_view_when_first_message_arrives() {
    let (service, repo, sessions, _fallback, _) = service_fixture(GroupStrategy::Chat,0,0,Vec::new()).await;
    let session = "group-1:abcde123";
    sessions.create("group-1",NewSessionParams {
        id:Some(session.into()),session_kind:SessionKind::Chat,
        participants:vec![Participant::bot("mgr",ParticipantRole::Driver)],..Default::default()
    }).await.unwrap();
    let empty = service.minutes_sources(session_cmd("group-1",session,Some("mgr")),-1).await.unwrap();
    append_history(&repo,"group-1",session,"mgr","first message",None).await;
    let first = service.minutes_sources(session_cmd("group-1",session,Some("mgr")),0).await.unwrap();
    assert_eq!(empty.view_key,first.view_key,"None and seq=1 lower bounds grant the same positive source range");
    assert_eq!(first.events.len(),1);
}


use bcs_domain::{MessageAudience, MessageViewScope, MessageVisibilityDomain as Domain,
    STATE_MACHINE_OUTPUT_MESSAGE_TYPE, STATE_MACHINE_HUMAN_INPUT_RESPONSE_MESSAGE_TYPE};

pub(super) async fn business_row(repo: &MemoryMessageRepo, session: &str, sender: &str,
    owner: Option<&str>, domain: Domain, audience: MessageAudience,
    kind: &str, client: Option<&str>, text: &str) {
    repo.append_message(NewMessage {
        group_id:"group-1".into(), session_id:session.into(), sender_id:sender.into(),
        sender_type:if sender.starts_with("human_") { SenderType::Human } else { SenderType::Bot },
        message_type:kind.into(), content:serde_json::json!({"text":text}),
        client_msg_id:client.map(str::to_string), owner_bot_id:owner.map(str::to_string),
        visibility_domain:domain, audience:Some(audience), created_at:1792540800000,
        run_id:"synthetic-run".into(),
    }).await.unwrap();
}

#[tokio::test]
async fn minutes_mw_worker_and_manager_match_history_ownership_without_run_reply_duplicates() {
    let (service, repo, sessions, fallback, session) = service_fixture(GroupStrategy::ManagerWorker,0,0,Vec::new()).await;
    for (id,role) in [("mgr",ParticipantRole::Manager),("worker-a",ParticipantRole::Worker)] {
        sessions.add_participant(&session,Participant::bot(id,role)).await.unwrap();
    }
    for (sender,owner,audience,kind,client,text) in [
        ("mgr",None,MessageAudience::Public,"chat",None,"公开：周五提交方案"),
        ("mgr",Some("worker-a"),MessageAudience::directed(["mgr","worker-a"]).unwrap(),"chat",None,"核算护理套餐产能"),
        ("worker-a",None,MessageAudience::FullOnly,"run_reply",Some("task-result:a"),"内部回执不得重复总结"),
        ("worker-a",None,MessageAudience::FullOnly,"chat",Some("task-display:a"),"日产能最多20单，超出需延期"),
        ("worker-b",None,MessageAudience::FullOnly,"chat",Some("task-display:b"),"另一Worker的库存结果"),
        ("mgr",Some("worker-b"),MessageAudience::directed(["mgr","worker-b"]).unwrap(),"chat",None,"另一Worker的私有任务"),
    ] {
        business_row(&repo,&session,sender,owner,Domain::ManagerWorker,audience,kind,client,text).await;
    }
    let worker = service.minutes_sources(session_cmd("group-1",&session,Some("worker-a")),0).await.unwrap();
    export_bot_page("mw-worker", &worker);
    assert_eq!(worker.events.iter().map(|e|e.text.as_str()).collect::<Vec<_>>(),vec!["核算护理套餐产能","日产能最多20单，超出需延期"]);
    let manager = service.minutes_sources(session_cmd("group-1",&session,Some("mgr")),0).await.unwrap();
    export_bot_page("mw-manager", &manager);
    assert_eq!(manager.events.len(),3);
    assert!(!manager.events.iter().any(|e|e.text.contains("内部回执")));
    assert_eq!(manager.scanned_through_seq,6);
    assert_ne!(worker.view_key,manager.view_key);
    assert_ne!(worker.events[0].lane,worker.events[1].lane);
    assert_eq!(*fallback.session_calls.lock().await,0);
}

#[tokio::test]
async fn minutes_mw_human_participant_respects_directed_audiences_and_scope_changes() {
    let (service, repo, sessions, _fallback, session) = service_fixture(GroupStrategy::ManagerWorker,0,0,Vec::new()).await;
    let mut human = Participant::human("human_1",ParticipantRole::Observer);
    human.message_view_scope = MessageViewScope::Participant;
    sessions.add_participant(&session,human).await.unwrap();
    for (owner,audience,text) in [
        (None,MessageAudience::Public,"公开：品质不变"),
        (Some("worker-a"),MessageAudience::directed(["human_1","worker-a"]).unwrap(),"本人的定向事项"),
        (None,MessageAudience::directed(["human_2"]).unwrap(),"其他人的秘密决定"),
        (None,MessageAudience::FullOnly,"内部测算：成本35元"),
    ] {
        business_row(&repo,&session,"mgr",owner,Domain::ManagerWorker,audience,"chat",None,text).await;
    }
    let page = service.minutes_sources(session_cmd("group-1",&session,Some("human_1")),0).await.unwrap();
    assert_eq!(page.events.iter().map(|e|e.text.as_str()).collect::<Vec<_>>(),vec!["公开：品质不变","本人的定向事项"]);
    export_synthetic_page("mw-participant", &page);
    sessions.update_participant_message_view_scope(&session,"human_1",MessageViewScope::Full).await.unwrap();
    let full = service.minutes_sources(session_cmd("group-1",&session,Some("human_1")),0).await.unwrap();
    assert_ne!(page.view_key,full.view_key);
    // Full retains MW's pre-existing owner filter; it is not carte blanche over private copies.
    export_synthetic_page("mw-full", &full);
    assert_eq!(full.events.len(),3);
    assert!(!full.events.iter().any(|e|e.text.contains("本人的定向")));
}

#[tokio::test]
async fn minutes_state_machine_includes_business_outputs_and_human_confirmation_only() {
    for strategy in [GroupStrategy::StateMachine,GroupStrategy::Chat,GroupStrategy::ManagerWorker] {
        let (service, repo, sessions, fallback, session) = service_fixture(strategy,0,0,Vec::new()).await;
        let service = service.with_persisted_state_machine_history(true,0);
        let mut human = Participant::human("human_1",ParticipantRole::Observer);
        human.message_view_scope = MessageViewScope::Participant;
        sessions.add_participant(&session,human).await.unwrap();
        for (sender,audience,kind,text) in [
            ("worker-a",MessageAudience::FullOnly,STATE_MACHINE_OUTPUT_MESSAGE_TYPE,"测算：单日20单，尚待复核"),
            ("bcs_state_machine",MessageAudience::directed(["human_1"]).unwrap(),STATE_MACHINE_HUMAN_INPUT_PROMPT_MESSAGE_TYPE,"是否接受周五提交？"),
            ("human_1",MessageAudience::directed(["human_1"]).unwrap(),STATE_MACHINE_OUTPUT_MESSAGE_TYPE,"接受周五提交，尚未执行采购"),
            ("human_2",MessageAudience::directed(["human_2"]).unwrap(),STATE_MACHINE_HUMAN_INPUT_RESPONSE_MESSAGE_TYPE,"其他人的私有回复"),
            ("mgr",MessageAudience::Public,"chat","验收已接受；采购仍待外部执行"),
            ("bcs_state_machine",MessageAudience::Public,STATE_MACHINE_PANEL_MESSAGE_TYPE,"内部运行面板"),
            ("mgr",MessageAudience::Public,"tool_call","内部工具参数"),
            ("mgr",MessageAudience::Public,"run_reply","内部重复回执"),
        ] {
            business_row(&repo,&session,sender,None,Domain::StateMachine,audience,kind,None,text).await;
        }
        // Direct A2A is not promoted into a collaboration summary even if visible.
        business_row(&repo,&session,"human_1",None,Domain::DirectA2a,
            MessageAudience::directed(["human_1"]).unwrap(),"chat",None,"私聊不纳入").await;
        let page = service.minutes_sources(session_cmd("group-1",&session,Some("human_1")),0).await.unwrap();
        let standalone = strategy == GroupStrategy::StateMachine;
        let ids = |p: &bcs_service_api::application::v1::MinutesSourcePage|
            p.events.iter().map(|e| e.seq).collect::<Vec<_>>();
        assert_eq!(ids(&page), if standalone { vec![2, 3] } else { vec![2, 3, 5] });
        assert_eq!(page.events[0].text, "是否接受周五提交？");
        assert_eq!(page.events[0].activity.as_ref().unwrap().event, "input_request");
        assert_eq!(page.events[1].text, "接受周五提交，尚未执行采购");
        assert_eq!(page.events[1].activity.as_ref().unwrap().event, "input_response");
        if !standalone { assert!(page.events[2].text.contains("采购仍待外部执行")); }
        assert_eq!(page.scanned_through_seq,9);
        assert!(!page.completed,"run artifacts do not complete the containing Session");
        if strategy == GroupStrategy::StateMachine { export_synthetic_page("sm-participant", &page); }
        sessions.update_participant_message_view_scope(&session,"human_1",MessageViewScope::Full).await.unwrap();
        let full = service.minutes_sources(session_cmd("group-1",&session,Some("human_1")),0).await.unwrap();
        assert_eq!(ids(&full), if standalone { vec![1, 3, 4] } else { vec![1, 3, 4, 5] });
        let history = if standalone {
            repo.list_state_machine_history("group-1", &session, None, None, 50).await.unwrap()
        } else {
            repo.query_messages(MessageQuery {
                group_id: "group-1".into(), session_id: session.clone(), cursor: None, limit: 50,
                keyword: None, sender_id: None, message_type: None, time_range: None,
                visible_from_seq: None, owner_filter: MessageOwnerFilter::IsNull, human_view: None,
            }).await.unwrap()
        };
        assert!(full.events.iter().all(|e| history.messages.iter().any(|m| m.session_seq == e.seq)));
        sessions.add_participant(&session, Participant::bot("mgr", ParticipantRole::Manager)).await.unwrap();
        let bot = service.minutes_sources(session_cmd("group-1",&session,Some("mgr")),0).await.unwrap();
        assert_eq!(ids(&bot), if standalone { vec![] } else { vec![5] });
        assert!(bot.events.iter().all(|e| e.activity.as_ref().unwrap().event == "published"));
        if strategy == GroupStrategy::StateMachine { export_synthetic_page("sm-full", &full); }
        assert_eq!(full.events[0].text, "测算：单日20单，尚待复核");
        assert_eq!(full.events[0].activity.as_ref().unwrap().event, "output");
        assert!(!full.events.iter().any(|e|e.text.contains("内部运行面板") || e.text.contains("私聊不纳入")));
        assert_eq!(*fallback.session_calls.lock().await,0);
    }
}

#[tokio::test]
async fn minutes_state_machine_requires_enabled_persistence_and_its_own_cutoff() {
    let (service, _repo, sessions, fallback, session) = service_fixture(GroupStrategy::StateMachine,0,0,Vec::new()).await;
    sessions.add_participant(&session,Participant::human("human_1",ParticipantRole::Observer)).await.unwrap();
    assert!(service.minutes_sources(session_cmd("group-1",&session,Some("human_1")),0).await.is_err());
    let service=service.with_persisted_state_machine_history(true,u64::MAX);
    assert!(service.minutes_sources(session_cmd("group-1",&session,Some("human_1")),0).await.is_err());
    assert_eq!(*fallback.session_calls.lock().await,0);
}

#[tokio::test]
async fn minutes_hidden_page_advances_then_reads_later_visible_business() {
    let (service, repo, sessions, _fallback, session)=service_fixture(GroupStrategy::ManagerWorker,0,0,Vec::new()).await;
    let mut human=Participant::human("human_1",ParticipantRole::Observer);
    human.message_view_scope=MessageViewScope::Participant;
    sessions.add_participant(&session,human).await.unwrap();
    for _ in 0..21 {
        business_row(&repo,&session,"worker-a",None,Domain::ManagerWorker,MessageAudience::FullOnly,"chat",None,"隐藏产能").await;
    }
    business_row(&repo,&session,"mgr",None,Domain::ManagerWorker,MessageAudience::Public,"chat",None,"公开结论").await;
    let first=service.minutes_sources(session_cmd("group-1",&session,Some("human_1")),0).await.unwrap();
    assert!(first.events.is_empty());
    assert_eq!(first.scanned_through_seq,20);
    let second=service.minutes_sources(session_cmd("group-1",&session,Some("human_1")),20).await.unwrap();
    assert_eq!(second.events.len(),1);
    assert_eq!(second.events[0].seq,22);
    assert_eq!(first.view_key,second.view_key);
}


// Explicit opt-in export of synthetic, permission-projected sources for the paid model probe.
fn export_synthetic_page(name: &str, page: &bcs_service_api::application::v1::MinutesSourcePage) {
    use std::io::Write;
    if let Ok(path) = std::env::var("BCS_MINUTES_SYNTHETIC_PAGES") {
        let mut file=std::fs::OpenOptions::new().create(true).append(true).open(path).unwrap();
        writeln!(file,"{}",serde_json::json!({"name":name,"page":page})).unwrap();
    }
}


#[tokio::test]
async fn minutes_one_shot_obeys_state_machine_persistence_and_cutoff_in_mixed_sessions() {
    for strategy in [GroupStrategy::Chat,GroupStrategy::ManagerWorker] {
        for (enabled,cutoff) in [(false,0),(true,u64::MAX)] {
            let (service,repo,sessions,_fallback,session)=service_fixture(strategy,0,0,Vec::new()).await;
            let service=service.with_persisted_state_machine_history(enabled,cutoff);
            sessions.add_participant(&session,Participant::bot("mgr",ParticipantRole::Manager)).await.unwrap();
            let domain=if strategy == GroupStrategy::Chat { Domain::Chat } else { Domain::ManagerWorker };
            business_row(&repo,&session,"mgr",None,domain,MessageAudience::Public,"chat",None,"正常业务文本").await;
            business_row(&repo,&session,"worker-a",None,Domain::StateMachine,MessageAudience::FullOnly,
                STATE_MACHINE_OUTPUT_MESSAGE_TYPE,None,"旧状态机旁路产出").await;
            let page=service.minutes_sources(session_cmd("group-1",&session,Some("mgr")),0).await.unwrap();
            assert_eq!(page.events.len(),1);
            assert_eq!(page.events[0].text,"正常业务文本");
            assert_eq!(page.scanned_through_seq,2);
        }
    }
}


fn export_bot_page(name: &str, page: &bcs_service_api::application::v1::MinutesSourcePage) {
    use std::io::Write;
    if let Ok(path) = std::env::var("BCS_BRIEF_SYNTHETIC_PAGES") {
        let mut file=std::fs::OpenOptions::new().create(true).append(true).open(path).unwrap();
        writeln!(file,"{}",serde_json::json!({"name":name,"page":page})).unwrap();
    }
}

#[tokio::test]
async fn minutes_chat_resolves_window_once_per_authorized_anchor_and_epoch() {
    let (mut service, repo, sessions, _, _) = service_fixture(GroupStrategy::Chat,0,0,vec![]).await;
    let session = "group-1:abcde124";
    let mut manager = Participant::bot("mgr", ParticipantRole::Driver);
    manager.bot_name = Some("负责人".into());
    sessions.create("group-1", NewSessionParams {
        id: Some(session.into()), session_kind: SessionKind::Chat,
        participants: vec![manager, Participant::bot("worker-a", ParticipantRole::Worker)],
        ..Default::default()
    }).await.unwrap();
    for _ in 0..2000 {
        append_history(&repo, "group-1", session, "mgr", "消息", None).await;
    }
    let counted = Arc::new(CountingMessageRepo::new(repo));
    service.message_repo = counted.clone();
    service.new_participant_visible_limit = 2000;
    let cmd = || session_cmd("group-1", session, Some("mgr"));
    service.minutes_sources(cmd(), -1).await.unwrap();
    assert!(counted.window_calls.lock().await.is_empty());
    for after in (0..2000).step_by(20) {
        let page = service.minutes_sources(cmd(), after).await.unwrap();
        assert_eq!(page.events.len(), 20);
        assert_eq!(page.events[0].speaker, "mgr");
        assert_eq!(page.events[0].speaker_name.as_deref(), Some("负责人"));
    }
    assert_eq!(*counted.window_calls.lock().await, [(2000, 2000)]);
    *counted.epoch.lock().await = 1;
    service.minutes_sources(cmd(), 0).await.unwrap();
    service.minutes_sources(session_cmd("group-1",session,Some("worker-a")), 0).await.unwrap();
    service.new_participant_visible_limit = 10;
    assert!(service.minutes_sources(cmd(), 0).await.unwrap().events.is_empty());
    assert_eq!(*counted.window_calls.lock().await,
        [(2000, 2000), (2000, 2000), (2000, 2000), (2000, 10)]);
}

#[path = "minutes_roster.rs"]
mod roster;
