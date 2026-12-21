//! Native Bot credential use case. Reuses existing BotSelf authentication, not headers as authority.
use std::sync::Arc;
use async_trait::async_trait;
use bcs_service_api::application::v1::*;

pub struct SelfBotBriefServiceImpl {
    identity: Arc<dyn BotSelfService>,
    briefs: Arc<dyn BotBriefService>,
    environment: String,
}
impl SelfBotBriefServiceImpl {
    pub fn new(identity: Arc<dyn BotSelfService>, briefs: Arc<dyn BotBriefService>, environment: String) -> Self {
        Self { identity, briefs, environment }
    }
    async fn authorize(&self, query: &SelfBotBriefQuery) -> Result<ReadBotBrief, ApplicationError> {
        let identity = self.identity.get_me_with_actor(&query.credential, query.actor_id.as_deref()).await?;
        let bot = identity.bot.filter(|_| identity.registration_status == BotRegistrationStatus::Registered)
            .ok_or(ApplicationError::Unauthenticated)?;
        Ok(ReadBotBrief {
            caller: Principal::bot(bot.bot_id.clone(), self.environment.clone(), Default::default()),
            session_id: query.session_id.clone(), bot_id: bot.bot_id,
        })
    }
}
#[async_trait]
impl SelfBotBriefService for SelfBotBriefServiceImpl {
    async fn prepare(&self, query: SelfBotBriefQuery) -> Result<BotBrief, ApplicationError> {
        let authorized = self.authorize(&query).await?;
        let result = self.briefs.prepare(authorized.clone()).await?;
        // Token revocation or Actor rebinding during preparation must discard the result.
        if self.authorize(&query).await?.bot_id != authorized.bot_id { return Err(ApplicationError::Unauthenticated); }
        Ok(result)
    }
    async fn read(&self, query: SelfBotBriefQuery, cutoff: i64) -> Result<BotBrief, ApplicationError> {
        let authorized = self.authorize(&query).await?;
        let result = self.briefs.read(authorized.clone(),cutoff).await?;
        if self.authorize(&query).await?.bot_id != authorized.bot_id { return Err(ApplicationError::Unauthenticated); }
        Ok(result)
    }
}
