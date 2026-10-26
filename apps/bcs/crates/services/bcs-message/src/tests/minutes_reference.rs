//! Host-side containment and fresh permission-projected business streams.
use super::*;
use super::minutes::business_row;
use bcs_domain::{MessageAudience as A, MessageVisibilityDomain as D, MessageViewScope,
    STATE_MACHINE_OUTPUT_MESSAGE_TYPE as OUT, STATE_MACHINE_HUMAN_INPUT_RESPONSE_MESSAGE_TYPE as REPLY};

async fn export(service: &MessageService, session: &str, name: &str, actor: &str) {
    let mut after = 0;
    let mut pages = Vec::new();
    loop {
        let page=service.minutes_sources(session_cmd("group-1",session,Some(actor)),after).await.unwrap();
        assert!(page.events.iter().all(|e|e.reference_readers.iter().any(|r|r==actor)));
        assert!(page.events.iter().all(|e|e.reference_readers.windows(2).all(|w|w[0]<w[1])));
        after=page.scanned_through_seq;
        let done=after==page.head_seq;
        pages.push(page);
        if done {break;}
    }
    if let Ok(path)=std::env::var("BCS_REFERENCE_REALISTIC_PAGES") {
        use std::io::Write;
        let mut f=std::fs::OpenOptions::new().create(true).append(true).open(path).unwrap();
        writeln!(f,"{}",serde_json::json!({"name":name,"actor":actor,"pages":pages})).unwrap();
    }
}

#[tokio::test]
async fn minutes_reference_mw_realistic_stream() {
    let (service,repo,sessions,_,session)=service_fixture(GroupStrategy::ManagerWorker,0,0,Vec::new()).await;
    for (id,role) in [("mgr",ParticipantRole::Manager),("worker-a",ParticipantRole::Worker),("worker-b",ParticipantRole::Worker)] {
        sessions.add_participant(&session,Participant::bot(id,role)).await.unwrap();
    }
    let mut h=Participant::human("human_1",ParticipantRole::Observer);h.message_view_scope=MessageViewScope::Participant;
    sessions.add_participant(&session,h).await.unwrap();
    sessions.add_participant(&session,Participant::human("human_full",ParticipantRole::Observer)).await.unwrap();
    for (sender,owner,audience,text) in [
        ("mgr",None,A::Public,"本次巡检覆盖南厂配电间，由小周周四17点前交报告。预算上限2400元，不含税。"),
        ("mgr",Some("worker-a"),A::directed(["worker-a","human_1"]).unwrap(),"请核对南厂配电间6台备用电源，逐台测电压，标出故障编号。"),
        ("worker-a",Some("worker-a"),A::directed(["worker-a","human_1"]).unwrap(),"6台已测完，2号和5号偏低；当前只能用4台，尚未获准更换。"),
        ("worker-b",Some("worker-b"),A::directed(["worker-b"]).unwrap(),"内部底价731元，口令紫杉不可外传。"),
        ("mgr",Some("worker-a"),A::directed(["worker-a","human_1"]).unwrap(),"先不要采购，等财务批准；缺口2台，由小周周三询价。"),
    ] {business_row(&repo,&session,sender,owner,D::ManagerWorker,audience,"chat",None,text).await;}
    for text in ["会议室改到二楼。","签到链接稍后发。","资料带电子版。","记录用北京时间。","手机静音。","水在入口处。","午餐自行安排。","进出登记在门口。","投影仪正常。","无线网络已连接。","带走个人物品。","停车走东门。"] {
        business_row(&repo,&session,"mgr",None,D::ManagerWorker,A::Public,"chat",None,text).await;
    }
    business_row(&repo,&session,"worker-a",Some("worker-a"),D::ManagerWorker,A::directed(["worker-a","human_1"]).unwrap(),"chat",None,
        "刚才的缺口已问到，两台合计1680元，含税运；有效期到周三18点，财务仍未批准。").await;
    business_row(&repo,&session,"worker-a",None,D::ManagerWorker,A::FullOnly,"chat",Some("task-display:reference-a"),
        "核查结果：6台中2号、5号电压偏低，只有4台可用；更换尚待财务批准。").await;
    business_row(&repo,&session,"human_1",None,D::ManagerWorker,A::Public,"chat",None,
        "报告期限改成周五12点，预算保持2400元不含税；这不代表批准采购。").await;
    business_row(&repo,&session,"worker-a",Some("worker-a"),D::ManagerWorker,A::directed(["worker-a","human_1"]).unwrap(),"chat",None,
        "供应商只保留到周三18点，仍须小周确认；若错过则重新询价。").await;
    business_row(&repo,&session,"mgr",None,D::ManagerWorker,A::Public,"chat",None,
        "另一事项是北厂消防演练，由小林下周一组织，不能与南厂巡检混在一起。").await;
    for (name,actor) in [("mw-full","human_full"),("mw-participant","human_1"),("mw-worker","worker-a")] {
        export(&service,&session,name,actor).await;
    }
    let full=service.minutes_sources(session_cmd("group-1",&session,Some("human_full")),0).await.unwrap();
    assert!(!full.events[0].reference_readers.contains(&"worker-a".to_string()),"MW public is not Worker history");
    assert!(!full.events.iter().any(|e|e.text.contains("731")));
    let worker=service.minutes_sources(session_cmd("group-1",&session,Some("worker-a")),0).await.unwrap();
    assert!(!worker.events.iter().any(|e|e.text.contains("2400")||e.text.contains("731")));
}

#[tokio::test]
async fn minutes_reference_sm_realistic_stream() {
    let (service,repo,sessions,_,session)=service_fixture(GroupStrategy::StateMachine,0,0,Vec::new()).await;
    let service=service.with_persisted_state_machine_history(true,0);
    for id in ["human_1","human_2"] {
        let mut h=Participant::human(id,ParticipantRole::Observer);h.message_view_scope=MessageViewScope::Participant;
        sessions.add_participant(&session,h).await.unwrap();
    }
    sessions.add_participant(&session,Participant::human("human_full",ParticipantRole::Observer)).await.unwrap();
    sessions.add_participant(&session,Participant::bot("mgr",ParticipantRole::Manager)).await.unwrap();
    for (sender,audience,kind,text) in [
        ("mgr",A::Public,"chat","东站机房升级采用双机方案，4台设备预算总计36000元，周六22点切换，回退窗口30分钟。"),
        ("human_1",A::directed(["human_1"]).unwrap(),REPLY,"同意该方案及切换时间，回退窗口也照此执行；采购仍须财务审批。"),
        ("worker-a",A::FullOnly,OUT,"演练发现回退实际需45分钟，原30分钟窗口不足；尚未做生产切换。"),
        ("human_2",A::directed(["human_2"]).unwrap(),REPLY,"内部报价9137元及口令银杏，仅用于本人的评审。"),
        ("mgr",A::Public,"chat","修订：东站4台设备仍按36000元总预算，切换改到周日23点，回退窗口改为60分钟。旧时间和旧回退窗口不再适用。"),
        ("human_1",A::directed(["human_1"]).unwrap(),REPLY,"同意刚才的修订，执行人仍由小陈担当；未批准额外费用。"),
        ("mgr",A::Public,"chat","另一事项：西站只更换2条光纤，预算800元，周二白天完成，不进行服务器切换。"),
        ("human_1",A::directed(["human_1"]).unwrap(),REPLY,"西站的这项也同意，由小许负责；不要把东站的切换时间用于这里。"),
        ("worker-a",A::FullOnly,OUT,"东站演练通过不代表生产验收，生产切换仍未执行。"),
        ("mgr",A::Public,"chat","东站财务尚未签字，付款不能发起。西站已确认库存，但尚未施工。"),
    ] {business_row(&repo,&session,sender,None,D::StateMachine,audience,kind,None,text).await;}
    for (name,actor) in [("sm-full","human_full"),("sm-participant","human_1"),("sm-bot","mgr")] {
        export(&service,&session,name,actor).await;
    }
    let page=service.minutes_sources(session_cmd("group-1",&session,Some("human_1")),0).await.unwrap();
    assert!(!page.events.iter().any(|e|e.text.contains("9137")||e.text.contains("45分钟")));
    let public=page.events.iter().find(|e|e.seq==5).unwrap();
    let approval=page.events.iter().find(|e|e.seq==6).unwrap();
    assert!(approval.reference_readers.iter().all(|id|public.reference_readers.contains(id)));
    let private=page.events.iter().find(|e|e.seq==2).unwrap();
    assert!(!public.reference_readers.iter().all(|id|private.reference_readers.contains(id)));
}

// Opt-in replay of a real live-Bot canonical capture. Non-business bodies were
// redacted by the capture utility; they still consume their original positions.
#[tokio::test]
async fn minutes_reference_captured_real_bots() {
    let Ok(path)=std::env::var("BCS_REFERENCE_LIVE_CAPTURE") else {return;};
    let value:serde_json::Value=serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    let (service,repo,sessions,_,session)=service_fixture(GroupStrategy::ManagerWorker,0,0,Vec::new()).await;
    let participants:Vec<Participant>=serde_json::from_value(value["participants"].clone()).unwrap();
    for p in &participants {sessions.add_participant(&session,p.clone()).await.unwrap();}
    for (i,item) in value["messages"].as_array().unwrap().iter().enumerate() {
        let mut msg:NewMessage=serde_json::from_value(item.clone()).unwrap();
        msg.group_id="group-1".into();msg.session_id=session.clone();
        let inserted=repo.append_message(msg).await.unwrap();
        assert_eq!(inserted.session_seq,(i+1) as i64);
    }
    for (i,p) in participants.iter().enumerate() {
        export(&service,&session,&format!("real-view-{i}"),&p.bot_uuid).await;
    }
}
