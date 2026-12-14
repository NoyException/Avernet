use std::sync::{Arc, atomic::{AtomicUsize, Ordering}};
use async_trait::async_trait;
use bcs_app_session::SessionMinutesServiceImpl;
use bcs_service_api::application::v1::*;
use bcs_service_api::GroupMessage;

struct Sources { calls: AtomicUsize, change_on_second: bool, deny: bool }
#[async_trait]
impl SessionMessageService for Sources {
    async fn list(&self, _: ListSessionMessages) -> Result<Vec<GroupMessage>,ApplicationError> { Ok(vec![]) }
    async fn minutes_sources(&self, _:ReadSessionMinutes, after:i64) -> Result<MinutesSourcePage,ApplicationError> {
        if self.deny { return Err(ApplicationError::forbidden("not a participant")); }
        let n = self.calls.fetch_add(1,Ordering::SeqCst);
        Ok(MinutesSourcePage { view_key: if self.change_on_second && n > 0 { "b" } else { "a" }.repeat(64),
            session_id:"s".into(), after_seq:after, scanned_through_seq:after,head_seq:after,completed:false,events:vec![] })
    }
}
#[derive(Default)]
struct Worker { reads:AtomicUsize }
#[async_trait]
impl MinutesWorkerPort for Worker {
    async fn read(&self,_:&str)->Result<SessionMinutes,ApplicationError> {
        self.reads.fetch_add(1,Ordering::SeqCst);
        Ok(SessionMinutes { editable_markdown:"private minutes".into(),..Default::default() })
    }
    async fn ingest(&self,_:MinutesSourcePage)->Result<(),ApplicationError> { Ok(()) }
}
fn query()->ReadSessionMinutes {
    ReadSessionMinutes { caller:AuthenticatedCaller {tenant:None,user:None,bot:None,app:None,access_key:None},
        session_id:"s".into(),view_bot_id:None }
}
#[tokio::test]
async fn denied_read_never_reaches_worker() {
    let worker=Arc::new(Worker::default());
    let app=SessionMinutesServiceImpl::new(Arc::new(Sources {calls:AtomicUsize::new(0),change_on_second:false,deny:true}),worker.clone());
    assert!(app.read(query()).await.is_err());
    assert!(app.start(query()).await.is_err());
    assert_eq!(worker.reads.load(Ordering::SeqCst),0);
}
#[tokio::test]
async fn changed_view_during_result_read_discards_private_markdown() {
    let app=SessionMinutesServiceImpl::new(Arc::new(Sources {calls:AtomicUsize::new(0),change_on_second:true,deny:false}),Arc::new(Worker::default()));
    assert!(matches!(app.read(query()).await,Err(ApplicationError::Conflict {..})));
}
#[tokio::test]
async fn stable_view_returns_worker_result_after_reauthorization() {
    let sources=Arc::new(Sources {calls:AtomicUsize::new(0),change_on_second:false,deny:false});
    let app=SessionMinutesServiceImpl::new(sources.clone(),Arc::new(Worker::default()));
    assert_eq!(app.read(query()).await.unwrap().editable_markdown,"private minutes");
    assert_eq!(sources.calls.load(Ordering::SeqCst),2);
}


struct RecoveringWorker { ingests: AtomicUsize, deny: bool }
#[async_trait]
impl MinutesWorkerPort for RecoveringWorker {
    async fn read(&self,_:&str)->Result<SessionMinutes,ApplicationError> {
        Ok(SessionMinutes {status:"live".into(),..Default::default()})
    }
    async fn ingest(&self,_:MinutesSourcePage)->Result<(),ApplicationError> {
        let n = self.ingests.fetch_add(1,Ordering::SeqCst);
        if self.deny { return Err(ApplicationError::forbidden("permission revoked")); }
        if n < 6 { return Err(ApplicationError::internal("temporary worker outage")); }
        Ok(())
    }
}

#[tokio::test(start_paused = true)]
async fn active_observer_recovers_after_more_than_five_transient_failures() {
    let worker=Arc::new(RecoveringWorker {ingests:AtomicUsize::new(0),deny:false});
    let app=SessionMinutesServiceImpl::new(Arc::new(Sources {calls:AtomicUsize::new(0),change_on_second:false,deny:false}),worker.clone());
    app.start(query()).await.unwrap();
    for _ in 0..8 {
        tokio::task::yield_now().await;
        tokio::time::advance(std::time::Duration::from_secs(60)).await;
    }
    tokio::task::yield_now().await;
    assert!(worker.ingests.load(Ordering::SeqCst)>=7,"Observer must survive its fifth failure");
    assert_eq!(app.read(query()).await.unwrap().status,"live");
}

#[tokio::test(start_paused = true)]
async fn recovery_never_retries_authorization_failure() {
    let worker=Arc::new(RecoveringWorker {ingests:AtomicUsize::new(0),deny:true});
    let app=SessionMinutesServiceImpl::new(Arc::new(Sources {calls:AtomicUsize::new(0),change_on_second:false,deny:false}),worker.clone());
    app.start(query()).await.unwrap();
    tokio::task::yield_now().await;
    tokio::time::advance(std::time::Duration::from_secs(300)).await;
    tokio::task::yield_now().await;
    assert_eq!(worker.ingests.load(Ordering::SeqCst),1);
    assert_eq!(app.read(query()).await.unwrap().status,"paused");
}
