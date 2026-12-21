//! Human observation is demand-driven. Reads only expose committed authorized views.
use super::minutes_dispatch::now_ms;
use super::{map_service_error, require_authenticated_user};
use async_trait::async_trait;
use bcs_service_api::{
    application::v1::*,
    core::minutes::{MinutesCoreService, MinutesOwner},
    types::minutes::MINUTES_SOURCE_BYTES,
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

    // GET and POST expose the same committed view. Before the first worker
    // checkpoint, only the authorized source metadata knows coverage is limited.
    async fn committed(
        &self,
        query: ReadSessionMinutes,
        meta: MinutesSourcePage,
    ) -> Result<MinutesDocument, ApplicationError> {
        let mut doc = self.engine.document(&meta.view_key, now_ms()).await
            .map_err(map_service_error)?;
        self.check(&query, &meta.view_key).await?;
        doc.limited_coverage |= meta.limited_coverage;
        Ok(doc)
    }

    async fn metadata(&self, query: &ReadSessionMinutes) -> Result<MinutesSourcePage, ApplicationError> {
        let meta = self.sources.minutes_sources(query.clone(), -1).await?;
        if meta.session_id != query.session_id {
            return Err(changed());
        }
        Ok(meta)
    }

    async fn check(&self, query: &ReadSessionMinutes, key: &str) -> Result<(), ApplicationError> {
        if self.metadata(query).await?.view_key != key {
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
    async fn read(&self, query: ReadSessionMinutes) -> Result<MinutesDocument, ApplicationError> {
        let meta = self.metadata(&query).await?;
        self.committed(query, meta).await
    }

    async fn citations(
        &self,
        query: ReadSessionMinutes,
        document: String,
        revision: u64,
        block: usize,
    ) -> Result<Vec<MinutesCitation>, ApplicationError> {
        self.check(&query, &document).await?;
        let mut rows = self
            .engine
            .citations(&document, revision, block)
            .await
            .map_err(map_service_error)?
            .ok_or_else(changed)?;
        // Citations are sorted by position. Reuse a page for adjacent deferred
        // originals; never fill a hole from another view or a global lookup.
        let mut page: Option<MinutesSourcePage> = None;
        for row in rows.iter_mut().filter(|r| r.text.is_none()) {
            if row.context || row.seq < 1 {
                return Err(ApplicationError::internal("Invalid deferred citation"));
            }
            if page.as_ref().is_none_or(|p| p.scanned_through_seq < row.seq) {
                let next = self.sources.minutes_sources(query.clone(), row.seq - 1).await?;
                if next.view_key != document || next.session_id != query.session_id
                    || next.after_seq != row.seq - 1 || next.scanned_through_seq < row.seq
                    || next.scanned_through_seq > next.after_seq.saturating_add(20)
                {
                    return Err(changed());
                }
                page = Some(next);
            }
            let source = page.as_mut().and_then(|p| p.events.iter_mut().find(|s| s.seq == row.seq))
                .filter(|s| s.event_id == row.event_id && s.speaker == row.speaker
                    && s.occurred_at == row.occurred_at && !s.deferred && s.text.len() > MINUTES_SOURCE_BYTES)
                .ok_or_else(changed)?;
            row.text = Some(std::mem::take(&mut source.text));
        }
        self.check(&query, &document).await?;
        Ok(rows)
    }

    async fn start(&self, query: ReadSessionMinutes) -> Result<MinutesDocument, ApplicationError> {
        let meta = self.metadata(&query).await?;
        let user = require_authenticated_user(&query.caller)?;
        let owner = MinutesOwner {
            tenant: query.caller.tenant.clone(),
            user: Some(user.id.clone()),
            actor: query
                .view_bot_id
                .clone()
                .unwrap_or_else(|| format!("human_{}", user.id)),
            session: query.session_id.clone(),
            policy: meta.view_key.clone(),
            cutoff: None,
            join: None,
        };
        self.engine
            .schedule(&meta.view_key, owner, now_ms())
            .await
            .map_err(map_service_error)?;
        self.committed(query, meta).await
    }
}
