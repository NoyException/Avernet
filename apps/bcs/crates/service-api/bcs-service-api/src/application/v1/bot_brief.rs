//! Private explicit prepare/pull. No automatic join ordering or delivery claim.
use async_trait::async_trait;
use serde::{Deserialize, Serialize};
use super::{ApplicationError, Principal};

/// Selected Bot handover output protocol; also binds derived snapshot cache keys.
pub const BOT_BRIEF_PROTOCOL: &str = "matter-handover-v1";

#[derive(Debug, Clone)]
pub struct ReadBotBrief {
    /// Verified identity from the Gateway or BotSelf application boundary.
    pub caller: Principal,
    pub session_id: String,
    pub bot_id: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct BriefItem { pub text: String, pub refs: Vec<String> }
#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct BriefSections {
    pub overview: Vec<BriefItem>,
    pub decisions_constraints: Vec<BriefItem>,
    pub results: Vec<BriefItem>,
    pub open_items: Vec<BriefItem>,
}
/// A snapshot-local work matter, not a canonical source Event or a Fact identity.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct BriefMatter {
    pub subject: String,
    pub summary: BriefItem,
    pub remaining: Vec<BriefItem>,
}

fn legacy_brief_protocol() -> String { "handover-v1".into() }

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct BotBrief {
    pub bot_id: String,
    pub cutoff_seq: i64,
    pub status: String,
    #[serde(default = "legacy_brief_protocol")]
    pub protocol: String,
    /// Legacy four-column results; empty for the matter protocol.
    #[serde(default)]
    pub sections: BriefSections,
    #[serde(default)]
    pub matters: Vec<BriefMatter>,
    pub markdown: String,
    pub evidence_count: usize,
    pub references: std::collections::BTreeMap<String, Vec<String>>,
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
