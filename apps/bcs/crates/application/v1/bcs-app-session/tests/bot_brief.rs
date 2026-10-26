//! Conformance for fixed-cutoff private prepare/read with real orchestration.
use std::sync::{Arc, Mutex, atomic::{AtomicUsize, Ordering}};
use async_trait::async_trait;
use bcs_app_session::BotBriefServiceImpl;
use bcs_service_api::application::v1::*;
use bcs_service_api::GroupMessage;

struct Sources { calls: AtomicUsize, deny: bool, change: bool, growing: bool, stall: bool }
#[async_trait]
impl SessionMessageService for Sources {
    async fn list(&self, _:ListSessionMessages)->Result<Vec<GroupMessage>,ApplicationError> { Ok(vec![]) }
    async fn bot_brief_sources(&self, _:ReadBotBrief, after:i64)->Result<MinutesSourcePage,ApplicationError> {
        let n=self.calls.fetch_add(1,Ordering::SeqCst);
        if self.deny { return Err(ApplicationError::forbidden("not a participant")); }
        let head=if self.growing && n>0 {3} else {2};
        Ok(MinutesSourcePage { view_key:if self.change && n>0 {"changed"} else {"stable"}.into(),
            session_id:"s".into(),after_seq:after.max(0),scanned_through_seq:if self.stall {after.max(0)} else {head},head_seq:head,
            completed:false,events:if after<0 {vec![]} else {(1..=head).map(|seq|MinutesSource { reference_readers: vec![],
                seq,event_id:format!("m{seq}"),speaker:"human_1".into(),text:format!("source{seq}"),lane:"public".into(),occurred_at:1,
            }).collect()} })
    }
}
#[derive(Default)]
struct Worker { pages:Mutex<Vec<MinutesSourcePage>>, reads:AtomicUsize, job:Mutex<Option<(String,String,i64)>>, wrong_binding:bool, wrong_protocol:bool }
#[async_trait]
impl MinutesWorkerPort for Worker {
    async fn read(&self,_:&str)->Result<SessionMinutes,ApplicationError> { Ok(SessionMinutes::default()) }
    async fn ingest(&self,page:MinutesSourcePage)->Result<(),ApplicationError> { self.pages.lock().unwrap().push(page); Ok(()) }
    async fn prepare_brief(&self,key:&str,bot:&str,cutoff:i64)->Result<(),ApplicationError> {
        *self.job.lock().unwrap()=Some((key.into(),bot.into(),cutoff)); Ok(())
    }
    async fn read_brief(&self,_:&str)->Result<BotBrief,ApplicationError> {
        self.reads.fetch_add(1,Ordering::SeqCst);
        Ok(BotBrief {bot_id:if self.wrong_binding {"other"} else {"new-bot"}.into(),cutoff_seq:self.job.lock().unwrap().as_ref().map(|j| j.2).unwrap_or(2),status:"ready".into(),protocol:if self.wrong_protocol {"handover-v1"} else {BOT_BRIEF_PROTOCOL}.into(),markdown:"private brief".into(),..Default::default()})
    }
}
fn query()->ReadBotBrief { ReadBotBrief {session_id:"s".into(),bot_id:"new-bot".into(),caller:Principal::bot("new-bot","local",Default::default())} }
fn sources()->Sources { Sources {calls:AtomicUsize::new(0),deny:false,change:false,growing:false,stall:false} }
#[tokio::test]
async fn denied_target_never_contacts_worker() {
    let worker=Arc::new(Worker::default()); let mut s=sources();s.deny=true;
    let app=BotBriefServiceImpl::new(Arc::new(s),worker.clone());
    assert!(app.prepare(query()).await.is_err());assert!(app.read(query(),2).await.is_err());
    assert!(worker.job.lock().unwrap().is_none());assert_eq!(worker.reads.load(Ordering::SeqCst),0);
}
#[tokio::test]
async fn prepare_fixes_b_and_filters_future_sources_even_if_head_grows() {
    let worker=Arc::new(Worker::default());let mut s=sources();s.growing=true;
    let app=BotBriefServiceImpl::new(Arc::new(s),worker.clone());
    let out=app.prepare(query()).await.unwrap();assert_eq!(out.cutoff_seq,2);
    use sha2::{Digest, Sha256};
    let old_key = format!("{:x}", Sha256::digest("stable:handover-v1:2"));
    assert_ne!(worker.job.lock().unwrap().as_ref().unwrap().0, old_key);
    let pages=worker.pages.lock().unwrap();assert_eq!(pages.len(),1);
    assert_eq!(pages[0].head_seq,2);assert_eq!(pages[0].scanned_through_seq,2);assert!(pages[0].completed);
    assert_eq!(pages[0].events.iter().map(|e|e.seq).collect::<Vec<_>>(),vec![1,2]);
}
#[tokio::test]
async fn policy_changes_before_ingestion_discard_snapshot() {
    let worker=Arc::new(Worker::default());let mut s=sources();s.change=true;
    let app=BotBriefServiceImpl::new(Arc::new(s),worker.clone());assert!(app.prepare(query()).await.is_err());
    assert!(worker.job.lock().unwrap().is_none());
}
#[tokio::test]
async fn policy_changes_during_read_discard_private_result() {
    let mut s=sources();s.change=true;
    let app=BotBriefServiceImpl::new(Arc::new(s),Arc::new(Worker::default()));
    assert!(app.read(query(),2).await.is_err());
}
#[tokio::test]
async fn future_and_negative_cutoffs_fail_before_worker_read() {
    let worker=Arc::new(Worker::default());let app=BotBriefServiceImpl::new(Arc::new(sources()),worker.clone());
    for cutoff in [-1,3] {assert!(app.read(query(),cutoff).await.is_err());}
    assert_eq!(worker.reads.load(Ordering::SeqCst),0);
}
#[tokio::test]
async fn worker_cannot_return_another_bots_result() {
    let app=BotBriefServiceImpl::new(Arc::new(sources()),Arc::new(Worker {wrong_binding:true,..Default::default()}));
    assert!(app.read(query(),2).await.is_err());
}
#[tokio::test]
async fn stalled_scan_does_not_start_or_loop_forever() {
    let worker=Arc::new(Worker::default());let mut s=sources();s.stall=true;
    let app=BotBriefServiceImpl::new(Arc::new(s),worker.clone());assert!(app.prepare(query()).await.is_err());
    assert!(worker.job.lock().unwrap().is_none());
}

#[tokio::test]
async fn old_protocol_cannot_be_returned_as_the_selected_snapshot() {
    let app=BotBriefServiceImpl::new(Arc::new(sources()),Arc::new(Worker {wrong_protocol:true,..Default::default()}));
    assert!(app.prepare(query()).await.is_err());
}

#[tokio::test]
async fn historical_marker_is_inclusive_and_never_ingests_future_sources() {
    let worker=Arc::new(Worker::default());let mut s=sources();s.growing=true;
    let app=BotBriefServiceImpl::new(Arc::new(s),worker.clone());
    let out=app.prepare_after(query(),"m1".into()).await.unwrap();
    assert_eq!(out.cutoff_seq,1);
    assert_eq!(worker.job.lock().unwrap().as_ref().unwrap().2,1);
    let pages=worker.pages.lock().unwrap();
    assert_eq!(pages.len(),1);assert_eq!(pages[0].head_seq,1);
    assert_eq!(pages[0].scanned_through_seq,1);assert!(pages[0].completed);
    assert_eq!(pages[0].events.iter().map(|e|e.seq).collect::<Vec<_>>(),vec![1]);
}
#[tokio::test]
async fn hidden_unknown_and_invalid_markers_never_start_worker() {
    for marker in ["unknown".to_string(),"".to_string(),"x".repeat(257)] {
        let worker=Arc::new(Worker::default());
        let app=BotBriefServiceImpl::new(Arc::new(sources()),worker.clone());
        assert!(app.prepare_after(query(),marker).await.is_err());
        assert!(worker.job.lock().unwrap().is_none());assert!(worker.pages.lock().unwrap().is_empty());
    }
}
#[tokio::test]
async fn historical_marker_policy_change_fails_before_worker() {
    let worker=Arc::new(Worker::default());let mut s=sources();s.change=true;
    let app=BotBriefServiceImpl::new(Arc::new(s),worker.clone());
    assert!(app.prepare_after(query(),"m1".into()).await.is_err());
    assert!(worker.job.lock().unwrap().is_none());
}

struct PagedSources;
#[async_trait]
impl SessionMessageService for PagedSources {
    async fn list(&self,_:ListSessionMessages)->Result<Vec<GroupMessage>,ApplicationError>{Ok(vec![])}
    async fn bot_brief_sources(&self,_:ReadBotBrief,after:i64)->Result<MinutesSourcePage,ApplicationError>{
        let end=if after<0 {0} else {(after+2).min(6)};
        Ok(MinutesSourcePage{view_key:"paged".into(),session_id:"s".into(),after_seq:after.max(0),
            head_seq:6,scanned_through_seq:end,completed:false,
            events:if after<0 {vec![]} else {((after+1)..=end).map(|seq|MinutesSource{
                event_id:format!("m{seq}"),seq,speaker:"human".into(),text:"business".into(),lane:"a".into(),occurred_at:1,reference_readers:vec![]}).collect()}})
    }
}
#[tokio::test]
async fn historical_preview_rebinds_all_buffered_pages_to_the_same_cutoff() {
    let worker=Arc::new(Worker::default());let app=BotBriefServiceImpl::new(Arc::new(PagedSources),worker.clone());
    let out=app.prepare_after(query(),"m3".into()).await.unwrap();assert_eq!(out.cutoff_seq,3);
    let pages=worker.pages.lock().unwrap();assert_eq!(pages.len(),2);
    assert!(pages.iter().all(|p|p.head_seq==3));assert!(!pages[0].completed);assert!(pages[1].completed);
    assert_eq!(pages.iter().flat_map(|p|p.events.iter().map(|e|e.seq)).collect::<Vec<_>>(),vec![1,2,3]);
}
