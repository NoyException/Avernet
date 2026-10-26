//! Opt-in canonical Chat/ManagerWorker/StateMachine minutes. All source reads are authorized by the Session facade.
use async_trait::async_trait;
use serde::{Deserialize, Serialize};
use super::{ApplicationError, AuthenticatedCaller};

#[derive(Debug, Clone)]
pub struct ReadSessionMinutes {
    pub caller: AuthenticatedCaller,
    pub session_id: String,
    pub view_bot_id: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MinutesSource {
    pub event_id: String,
    pub seq: i64,
    pub speaker: String,
    pub text: String,
    pub lane: String,
    pub occurred_at: u64,
    /// Host-computed readers under the current membership/history policy. Missing
    /// on legacy pages means same-lane-only; never infer readers from lane text.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub reference_readers: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MinutesSourcePage {
    pub view_key: String,
    pub session_id: String,
    pub after_seq: i64,
    pub scanned_through_seq: i64,
    pub head_seq: i64,
    pub completed: bool,
    pub events: Vec<MinutesSource>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct SessionMinutes {
    pub revision: u64,
    pub observed_through_seq: i64,
    pub extracted_through_seq: i64,
    pub rendered_through_seq: i64,
    pub fixed_markdown: String,
    pub editable_markdown: String,
    pub evidence_count: usize,
    pub status: String,
}

#[async_trait]
pub trait SessionMinutesService: Send + Sync {
    /// Read does not enable generation. Every read rechecks the current view.
    async fn read(&self, query: ReadSessionMinutes) -> Result<SessionMinutes, ApplicationError>;
    /// Enable a bounded, renewable observation lease; does not alter chat routing.
    async fn start(&self, query: ReadSessionMinutes) -> Result<SessionMinutes, ApplicationError>;
}

#[async_trait]
pub trait MinutesWorkerPort: Send + Sync {
    async fn prepare_brief(&self, _key: &str, _bot: &str, _cutoff: i64) -> Result<(), ApplicationError> {
        Err(ApplicationError::invalid("brief_unsupported", "Bot brief worker is not configured"))
    }
    async fn read_brief(&self, _key: &str) -> Result<super::BotBrief, ApplicationError> {
        Err(ApplicationError::invalid("brief_unsupported", "Bot brief worker is not configured"))
    }

    /// Explicit user retry only; periodic ingestion must not reset exhausted failures.
    async fn retry(&self, _view_key: &str) -> Result<(), ApplicationError> { Ok(()) }

    async fn read(&self, view_key: &str) -> Result<SessionMinutes, ApplicationError>;
    /// Persist before acknowledging; duplicate pages must be idempotent.
    async fn ingest(&self, page: MinutesSourcePage) -> Result<(), ApplicationError>;
}
