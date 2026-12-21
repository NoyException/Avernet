//! Manual, private previews are separate from automatic join grants.
use super::{map_service_error, minutes_dispatch::now_ms};
use async_trait::async_trait;
use bcs_service_api::{
    application::v1::*,
    core::minutes::{MinutesCoreService, MinutesOwner},
};
use sha2::{Digest, Sha256};
use std::sync::Arc;

pub struct BotBriefServiceImpl {
    sources: Arc<dyn SessionMessageService>,
    engine: Arc<dyn MinutesCoreService>,
}

pub(crate) fn brief_key(policy: &str, cutoff: i64, join: Option<&str>) -> String {
    format!(
        "{:x}",
        Sha256::digest(serde_json::json!([policy, BOT_BRIEF_PROTOCOL, cutoff, join]).to_string())
    )
}

impl BotBriefServiceImpl {
    pub fn new(
        sources: Arc<dyn SessionMessageService>,
        engine: Arc<dyn MinutesCoreService>,
    ) -> Self {
        Self { sources, engine }
    }
    async fn metadata(
        &self,
        query: &ReadBotBrief,
        cutoff: Option<i64>,
    ) -> Result<MinutesSourcePage, ApplicationError> {
        let meta = self.sources.bot_brief_slice(query.clone(), -1, cutoff).await?;
        if meta.session_id != query.session_id {
            return Err(ApplicationError::forbidden("Bot brief view expired"));
        }
        Ok(meta)
    }

    async fn check(&self, query: &ReadBotBrief, cutoff: i64, policy: &str) -> Result<(), ApplicationError> {
        let meta = self.metadata(query, Some(cutoff)).await?;
        if meta.view_key != policy || meta.head_seq < cutoff {
            return Err(ApplicationError::forbidden("Bot brief view expired"));
        }
        Ok(())
    }

    async fn schedule(
        &self,
        query: ReadBotBrief,
        marker: Option<String>,
    ) -> Result<BotBrief, ApplicationError> {
        let (cutoff, meta) = match marker {
            Some(id) if !id.is_empty() && id.len() <= 256 => {
                let seq = self.sources.bot_brief_marker(query.clone(), &id).await?;
                (seq, self.metadata(&query, Some(seq)).await?)
            }
            Some(_) => return Err(ApplicationError::invalid("brief_marker", "Invalid marker")),
            None => {
                let page = self.metadata(&query, None).await?;
                (page.head_seq, page)
            }
        };
        if !(0..=2000).contains(&cutoff) || cutoff > meta.head_seq {
            return Err(ApplicationError::invalid(
                "brief_capacity",
                "Invalid or oversized snapshot",
            ));
        }
        self.check(&query, cutoff, &meta.view_key).await?;
        let key = brief_key(&meta.view_key, cutoff, None);
        let owner = MinutesOwner {
            policy: meta.view_key,
            cutoff: Some(cutoff),
            join: None,
            actor: query.bot_id.clone(),
            session: query.session_id.clone(),
            tenant: query.caller.tenant().map(str::to_owned),
            user: query.caller.authenticated_user().map(|u| u.id.clone()),
        };
        self.engine
            .schedule(&key, owner, now_ms())
            .await
            .map_err(map_service_error)?;
        self.read(query, cutoff).await
    }
}
#[async_trait]
impl BotBriefService for BotBriefServiceImpl {
    async fn prepare(&self, query: ReadBotBrief) -> Result<BotBrief, ApplicationError> {
        self.schedule(query, None).await
    }
    async fn prepare_after(
        &self,
        query: ReadBotBrief,
        id: String,
    ) -> Result<BotBrief, ApplicationError> {
        self.schedule(query, Some(id)).await
    }
    async fn read(&self, query: ReadBotBrief, cutoff: i64) -> Result<BotBrief, ApplicationError> {
        let meta = self.metadata(&query, Some(cutoff)).await?;
        if cutoff < 0 || cutoff > meta.head_seq {
            return Err(ApplicationError::invalid(
                "brief_cutoff",
                "Invalid historical cutoff",
            ));
        }
        let key = brief_key(&meta.view_key, cutoff, None);
        let result = self.engine.brief(&key).await.map_err(map_service_error)?;
        self.check(&query, cutoff, &meta.view_key).await?;
        let Some(result) = result else {
            return Ok(BotBrief {
                status: "not_started".into(),
                bot_id: query.bot_id,
                cutoff_seq: cutoff,
                protocol: BOT_BRIEF_PROTOCOL.into(),
                ..Default::default()
            });
        };
        if result.protocol != BOT_BRIEF_PROTOCOL
            || result.bot_id != query.bot_id
            || result.cutoff_seq != cutoff
        {
            return Err(ApplicationError::internal("Invalid brief snapshot binding"));
        }
        Ok(result)
    }
}
