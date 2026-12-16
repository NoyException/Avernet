//! View-bound checkpoints for asynchronous minutes. All timestamps are Unix milliseconds.
use crate::ServiceResult;
use crate::types::minutes::{
    BotBrief, MinutesCitation, MinutesSource, MinutesSourcePage, SessionMinutes,
};
pub use crate::types::minutes::{
    Evidence, MinutesBlock, MinutesDelta, MinutesJob, MinutesJoin, MinutesOwner, Progress,
};
use async_trait::async_trait;

pub const OBSERVATION_MS: i64 = 1_800_000;
/// Automatic handovers have a fixed window from admission, independent
/// of renewable human observations. The upper bound is exclusive.
pub const JOIN_HANDOVER_MS: i64 = 1_800_000;

impl MinutesJoin {
    pub fn within_handover_window(&self, now: i64) -> bool {
        now.checked_sub(self.created)
            .is_some_and(|age| (0..JOIN_HANDOVER_MS).contains(&age))
    }
}

#[derive(Clone, Debug)]
pub struct MinutesPrompt {
    pub system: &'static str,
    pub user: String,
    pub stage: Stage,
}

/// Only server-nominated replacements may retire active tail evidence.
#[derive(Clone, Debug, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TailRelease {
    pub evidence_id: String,
    pub replacement_id: String,
    pub reason: String,
}

#[derive(Clone, Debug)]
pub enum Stage {
    Extract {
        focus: Vec<MinutesSource>,
        history: Vec<MinutesSource>,
        through: i64,
    },
    Write {
        updates: Vec<String>,
        allowed: Vec<String>,
        candidates: Vec<TailRelease>,
    },
    Handover {
        evidence: Vec<Evidence>,
    },
}

pub enum MinutesWork {
    Scan,
    Model(MinutesPrompt),
    Commit(MinutesJob, MinutesDelta),
    Deliver(BotBrief),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MinutesFailure {
    /// The same human still has access, but must read a new projection.
    ViewChanged(String),
    Capacity,
    Invalid,
    Storage,
    Paused,
    Revoked,
    Transient,
}

pub type WorkResult<T> = Result<T, MinutesFailure>;

/// One claim performs one bounded step. No IO lock survives a model request.
#[async_trait]
pub trait MinutesCoreService: Send + Sync {
    async fn schedule(&self, key: &str, owner: MinutesOwner, now: i64) -> ServiceResult<()>;
    async fn claim(&self, now: i64) -> ServiceResult<Option<MinutesJob>>;
    /// Check human observation just before model I/O, honoring in-flight renewals.
    async fn check_observation(&self, job: &MinutesJob, now: i64) -> WorkResult<()>;
    async fn prepare(
        &self,
        job: &MinutesJob,
        meta: &MinutesSourcePage,
        now: i64,
    ) -> WorkResult<MinutesWork>;
    fn ingest(
        &self,
        job: &MinutesJob,
        page: MinutesSourcePage,
    ) -> WorkResult<(MinutesJob, MinutesDelta)>;
    fn parse(
        &self,
        job: &MinutesJob,
        prompt: &MinutesPrompt,
        reply: &str,
    ) -> WorkResult<(MinutesJob, MinutesDelta)>;
    async fn commit(&self, job: MinutesJob, delta: MinutesDelta, now: i64) -> ServiceResult<()>;
    async fn fail(&self, job: MinutesJob, cause: MinutesFailure, now: i64) -> ServiceResult<()>;
    async fn document(&self, key: &str, now: i64) -> ServiceResult<SessionMinutes>;
    async fn citations(
        &self,
        key: &str,
        revision: u64,
        block: usize,
    ) -> ServiceResult<Option<Vec<MinutesCitation>>>;
    async fn brief(&self, key: &str) -> ServiceResult<Option<BotBrief>>;
}

#[async_trait]
pub trait MinutesJoinCoreService: Send + Sync {
    async fn policy(
        &self,
        session: &str,
        tenant: Option<&str>,
        enabled: Option<bool>,
    ) -> ServiceResult<bool>;
    async fn pending(&self, now: i64) -> ServiceResult<Option<MinutesJoin>>;
    async fn current(&self, session: &str, bot: &str) -> ServiceResult<Option<MinutesJoin>>;
    async fn advance(
        &self,
        join: &MinutesJoin,
        phase: &str,
        view: &str,
        due: i64,
    ) -> ServiceResult<bool>;
}
