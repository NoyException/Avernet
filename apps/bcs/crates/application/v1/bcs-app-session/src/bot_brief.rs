//! Bounded explicit snapshot orchestration; no locks across source/Worker I/O.
use std::sync::Arc;
use async_trait::async_trait;
use sha2::{Digest, Sha256};
use bcs_service_api::application::v1::*;

pub struct BotBriefServiceImpl {
    sources: Arc<dyn SessionMessageService>,
    worker: Arc<dyn MinutesWorkerPort>,
}
impl BotBriefServiceImpl {
    pub fn new(sources: Arc<dyn SessionMessageService>, worker: Arc<dyn MinutesWorkerPort>) -> Self {
        Self { sources, worker }
    }
    fn key(policy: &str, cutoff: i64) -> String {
        format!("{:x}", Sha256::digest(format!("{policy}:{BOT_BRIEF_PROTOCOL}:{cutoff}")))
    }
    fn unchanged(expected: &str, actual: &str) -> Result<(), ApplicationError> {
        if expected != actual { return Err(ApplicationError::forbidden("Bot brief view expired")); }
        Ok(())
    }
}
impl BotBriefServiceImpl {
    async fn prepare_snapshot(&self, query: ReadBotBrief, marker: Option<String>) -> Result<BotBrief, ApplicationError> {
        let meta = self.sources.bot_brief_sources(query.clone(), -1).await?;
        if marker.as_ref().is_some_and(|s| s.is_empty() || s.len() > 256) {
            return Err(ApplicationError::invalid("brief_marker", "Invalid historical message marker"));
        }
        let mut cutoff = meta.head_seq;
        let mut found = marker.is_none();
        // At most 100 indexed pages / 2000 scanned rows / 512 KiB visible text.
        // Buffer only this bounded snapshot, so incomplete scans never start a job.
        let mut after = 0;
        let mut bytes = 0;
        let mut pages = Vec::new();
        loop {
            let mut page = self.sources.bot_brief_sources(query.clone(), after).await?;
            Self::unchanged(&meta.view_key, &page.view_key)?;
            if let Some(id) = marker.as_ref() {
                if let Some(event) = page.events.iter().find(|e| &e.event_id == id && e.seq <= cutoff) {
                    cutoff = event.seq;
                    found = true;
                }
            }
            page.events.retain(|e| e.seq <= cutoff);
            page.scanned_through_seq = page.scanned_through_seq.min(cutoff);
            if page.scanned_through_seq < after || (after < cutoff && page.scanned_through_seq == after) {
                return Err(ApplicationError::conflict("brief_scan", "Source scan did not advance"));
            }
            bytes += page.events.iter().map(|e| e.text.len()).sum::<usize>();
            after = page.scanned_through_seq;
            page.head_seq = cutoff;
            page.completed = after == cutoff;
            pages.push(page);
            if bytes > 524288 || (pages.len() == 100 && after < cutoff) {
                return Err(ApplicationError::invalid("brief_capacity", "Visible history exceeds brief snapshot budget"));
            }
            if after == cutoff { break; }
        }
        if !found {
            return Err(ApplicationError::invalid("brief_marker", "Message is not an authorized business source"));
        }
        let key = Self::key(&meta.view_key, cutoff);
        let current = self.sources.bot_brief_sources(query.clone(), -1).await?;
        Self::unchanged(&meta.view_key, &current.view_key)?;
        self.worker.prepare_brief(&key, &query.bot_id, cutoff).await?;
        for mut page in pages {
            page.view_key = key.clone();
            page.head_seq = cutoff;
            page.completed = page.scanned_through_seq == cutoff;
            let current = self.sources.bot_brief_sources(query.clone(), -1).await?;
            Self::unchanged(&meta.view_key, &current.view_key)?;
            self.worker.ingest(page).await?;
        }
        self.read(query, cutoff).await
    }
}
#[async_trait]
impl BotBriefService for BotBriefServiceImpl {
    async fn prepare(&self, query: ReadBotBrief) -> Result<BotBrief, ApplicationError> {
        self.prepare_snapshot(query, None).await
    }
    async fn prepare_after(&self, query: ReadBotBrief, message_id: String) -> Result<BotBrief, ApplicationError> {
        self.prepare_snapshot(query, Some(message_id)).await
    }
    async fn read(&self, query: ReadBotBrief, cutoff: i64) -> Result<BotBrief, ApplicationError> {
        let before = self.sources.bot_brief_sources(query.clone(), -1).await?;
        if cutoff < 0 || cutoff > before.head_seq {
            return Err(ApplicationError::invalid("brief_cutoff", "Invalid historical cutoff"));
        }
        let result = self.worker.read_brief(&Self::key(&before.view_key, cutoff)).await?;
        let after = self.sources.bot_brief_sources(query.clone(), -1).await?;
        Self::unchanged(&before.view_key, &after.view_key)?;
        if result.status != "not_started" && result.protocol != BOT_BRIEF_PROTOCOL {
            return Err(ApplicationError::internal("Invalid brief protocol binding"));
        }
        if result.status != "not_started" && (result.bot_id != query.bot_id || result.cutoff_seq != cutoff) {
            return Err(ApplicationError::internal("Invalid brief snapshot binding"));
        }
        if result.status == "not_started" {
            return Ok(BotBrief { bot_id:query.bot_id, cutoff_seq:cutoff, protocol:BOT_BRIEF_PROTOCOL.into(), ..result });
        }
        Ok(result)
    }
}
