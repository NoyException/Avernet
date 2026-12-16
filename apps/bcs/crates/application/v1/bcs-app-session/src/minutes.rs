//! Human observation is demand-driven. Reads only expose committed authorized views.
use super::minutes_dispatch::now_ms;
use super::{map_service_error, require_authenticated_user};
use async_trait::async_trait;
use bcs_service_api::{
    application::v1::*,
    core::minutes::{MinutesCoreService, MinutesOwner},
};
use std::sync::Arc;

pub struct SessionMinutesServiceImpl {
    sources: Arc<dyn SessionMessageService>,
    engine: Arc<dyn MinutesCoreService>,
}

impl SessionMinutesServiceImpl {
    pub fn new(
        sources: Arc<dyn SessionMessageService>,
        engine: Arc<dyn MinutesCoreService>,
    ) -> Self {
        Self { sources, engine }
    }

    async fn check(&self, query: ReadSessionMinutes, key: &str) -> Result<(), ApplicationError> {
        if self.sources.minutes_sources(query, -1).await?.view_key != key {
            return Err(changed());
        }
        Ok(())
    }
}

fn changed() -> ApplicationError {
    ApplicationError::conflict("minutes_view_changed", "Refresh minutes")
}

#[async_trait]
impl SessionMinutesService for SessionMinutesServiceImpl {
    async fn read(&self, query: ReadSessionMinutes) -> Result<SessionMinutes, ApplicationError> {
        let meta = self.sources.minutes_sources(query.clone(), -1).await?;
        let mut doc = self
            .engine
            .document(&meta.view_key, now_ms())
            .await
            .map_err(map_service_error)?;
        self.check(query, &meta.view_key).await?;
        doc.limited_coverage |= meta.limited_coverage;
        Ok(doc)
    }

    async fn citations(
        &self,
        query: ReadSessionMinutes,
        document: String,
        revision: u64,
        block: usize,
    ) -> Result<Vec<MinutesCitation>, ApplicationError> {
        self.check(query.clone(), &document).await?;
        let rows = self
            .engine
            .citations(&document, revision, block)
            .await
            .map_err(map_service_error)?
            .ok_or_else(changed)?;
        self.check(query, &document).await?;
        Ok(rows)
    }

    async fn start(&self, query: ReadSessionMinutes) -> Result<SessionMinutes, ApplicationError> {
        let key = self
            .sources
            .minutes_sources(query.clone(), -1)
            .await?
            .view_key;
        let user = require_authenticated_user(&query.caller)?;
        let owner = MinutesOwner {
            tenant: query.caller.tenant.clone(),
            user: Some(user.id.clone()),
            actor: query
                .view_bot_id
                .clone()
                .unwrap_or_else(|| format!("human_{}", user.id)),
            session: query.session_id.clone(),
            policy: key.clone(),
            cutoff: None,
            join: None,
        };
        self.engine
            .schedule(&key, owner, now_ms())
            .await
            .map_err(map_service_error)?;
        let doc = self
            .engine
            .document(&key, now_ms())
            .await
            .map_err(map_service_error)?;
        self.check(query, &key).await?;
        Ok(doc)
    }
}
