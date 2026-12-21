//! Manual prepare/pull never authorizes automatic delivery.
use async_trait::async_trait;
use super::{ApplicationError, Principal};

pub use crate::types::minutes::{BOT_BRIEF_PROTOCOL, BotBrief, BriefItem, BriefMatter};

#[derive(Debug, Clone)]
pub struct ReadBotBrief {
    /// Verified identity from the Gateway or BotSelf application boundary.
    pub caller: Principal,
    pub session_id: String,
    pub bot_id: String,
}

#[async_trait]
pub trait BotBriefService: Send + Sync {
    /// Fix current B. Source ingestion only; model processing is asynchronous.
    async fn prepare(&self, query: ReadBotBrief) -> Result<BotBrief, ApplicationError>;
    /// Inclusive historical preview under current authorization, not a join grant.
    /// Marker must be a target-visible durable business source.
    async fn prepare_after(&self, _query: ReadBotBrief, _message_id: String) -> Result<BotBrief, ApplicationError> {
        Err(ApplicationError::invalid("brief_unsupported", "Historical Bot brief preview is not configured"))
    }
    /// Reauthorizes target membership/policy before and after reading private data.
    async fn read(&self, query: ReadBotBrief, cutoff: i64) -> Result<BotBrief, ApplicationError>;
}

/// Raw credentials stay only in the authentication/use-case boundary, never Worker input.
pub struct SelfBotBriefQuery {
    pub credential: String,
    pub actor_id: Option<String>,
    pub session_id: String,
}
#[async_trait]
pub trait SelfBotBriefService: Send + Sync {
    async fn prepare(&self, query: SelfBotBriefQuery) -> Result<BotBrief, ApplicationError>;
    async fn read(&self, query: SelfBotBriefQuery, cutoff: i64) -> Result<BotBrief, ApplicationError>;
}
