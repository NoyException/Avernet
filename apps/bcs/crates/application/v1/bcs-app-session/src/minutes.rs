//! Bounded opt-in observation leases; no message-path or model I/O under a lock.
use std::{collections::HashMap, sync::Arc, time::{Duration, Instant}};
use async_trait::async_trait;
use tokio::sync::Mutex;
use bcs_service_api::application::v1::{ApplicationError, MinutesWorkerPort, ReadSessionMinutes,
    SessionMessageService, SessionMinutes, SessionMinutesService};

#[derive(Clone)]
pub struct SessionMinutesServiceImpl {
    sources: Arc<dyn SessionMessageService>,
    worker: Arc<dyn MinutesWorkerPort>,
    leases: Arc<Mutex<HashMap<String, Instant>>>,
}

impl SessionMinutesServiceImpl {
    pub fn new(sources: Arc<dyn SessionMessageService>, worker: Arc<dyn MinutesWorkerPort>) -> Self {
        Self { sources, worker, leases: Arc::new(Mutex::new(HashMap::new())) }
    }

    async fn checked_read(&self, query: ReadSessionMinutes) -> Result<SessionMinutes, ApplicationError> {
        let before = self.sources.minutes_sources(query.clone(), -1).await?;
        let mut result = self.worker.read(&before.view_key).await?;
        let after = self.sources.minutes_sources(query, -1).await?;
        if before.view_key != after.view_key {
            return Err(ApplicationError::conflict("minutes_view_changed", "View changed; reload minutes"));
        }
        let active = self.leases.lock().await.get(&before.view_key)
            .is_some_and(|t| t.elapsed() < Duration::from_secs(1800));
        if !active && !matches!(result.status.as_str(), "complete" | "not_started")
            && !result.status.starts_with("failed") {
            result.status = "paused".into();
        }
        Ok(result)
    }

    async fn observe(self, key: String, query: ReadSessionMinutes) {
        let mut failures = 0u32;
        loop {
            let active = self.leases.lock().await.get(&key).is_some_and(|t| t.elapsed() < Duration::from_secs(1800));
            if !active { break; }
            let result = self.tick(&key, &query).await;
            match result {
                Ok(()) => failures = 0,
                Err(ApplicationError::Forbidden(_) | ApplicationError::NotFound { .. }
                    | ApplicationError::Unauthenticated) => break,
                Err(_) => {
                    failures = failures.saturating_add(1);
                    tracing::warn!(view_tag = %key.get(..12).unwrap_or("invalid"), failures, "minutes_observer_retry");
                }
            }
            // Transient source/Worker outages must not silently remove an active observation lease.
            let delay = if failures == 0 { 3 } else { 15 * (1 << (failures - 1).min(2)) };
            tokio::time::sleep(Duration::from_secs(delay)).await;
        }
        self.leases.lock().await.remove(&key);
    }

    async fn tick(&self, key: &str, query: &ReadSessionMinutes) -> Result<(), ApplicationError> {
        // Authorize before contacting the worker and again before exposing sources.
        let authorized = self.sources.minutes_sources(query.clone(), -1).await?;
        if authorized.view_key != key { return Err(ApplicationError::forbidden("Minutes view expired")); }
        let state = self.worker.read(key).await?;
        let page = self.sources.minutes_sources(query.clone(), state.observed_through_seq).await?;
        if page.view_key != key { return Err(ApplicationError::forbidden("Minutes view expired")); }
        self.worker.ingest(page).await
    }
}

#[async_trait]
impl SessionMinutesService for SessionMinutesServiceImpl {
    async fn read(&self, query: ReadSessionMinutes) -> Result<SessionMinutes, ApplicationError> {
        self.checked_read(query).await
    }

    async fn start(&self, query: ReadSessionMinutes) -> Result<SessionMinutes, ApplicationError> {
        let page = self.sources.minutes_sources(query.clone(), -1).await?;
        let key = page.view_key;
        self.worker.retry(&key).await?;
        let mut leases = self.leases.lock().await;
        if let Some(lease) = leases.get_mut(&key) { *lease = Instant::now(); }
        else {
            if leases.len() >= 16 {
                return Err(ApplicationError::invalid("minutes_capacity", "At most 16 minutes views may be observed"));
            }
            leases.insert(key.clone(), Instant::now());
            tokio::spawn(self.clone().observe(key, query.clone()));
        }
        drop(leases);
        self.checked_read(query).await
    }
}
