//! View-bound checkpoints for asynchronous minutes. All timestamps are Unix milliseconds.
use crate::ServiceResult;
use crate::types::minutes::{
    BotBrief, MinutesCitation, MinutesDocument, MinutesSource, MinutesSourcePage,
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
    /// Re-edit the current human tail directly from one authorized raw message.
    Repair {
        source: MinutesCitation,
        evidence_id: String,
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
    /// The engine found an oversized deferred human source. The application
    /// must re-read it through the normal authorized history facade.
    Hydrate,
    Model(MinutesPrompt),
    Commit(MinutesJob, MinutesDelta),
    Deliver(BotBrief),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MinutesFailure {
    /// The same human still has access, but must read a new projection.
    ViewChanged(String),
    /// A hard domain limit that cannot be safely represented by a minutes job.
    /// This is a terminal `blocked` state, never a content fallback.
    Capacity,
    /// The model request or generated draft cannot fit the bounded model budget.
    /// Human jobs may use the explicitly designed source/evidence fallback.
    ModelCapacity,
    /// A server-owned checkpoint or protocol invariant is broken.
    Invalid,
    Storage,
    /// An application or protocol invariant failed. It must escape the worker;
    /// persisting a retrying/blocked document would hide a product bug.
    Fatal,
    Paused,
    Revoked,
    Transient,
    /// Only a rejected model reply is eligible for content retries.
    ModelInvalid,
    ModelUnavailable,
}

impl MinutesFailure {
    /// Failures that must not be turned into a persisted business status.
    pub fn is_fatal(&self) -> bool {
        matches!(self, Self::Fatal | Self::Invalid | Self::Storage)
    }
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
    /// Continue a Hydrate step with an authorized page containing the full
    /// original. Implementations must not persist the hydrated body.
    async fn prepare_with_sources(
        &self,
        job: &MinutesJob,
        meta: &MinutesSourcePage,
        sources: &[MinutesSource],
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
    /// Committed blocks only; the application must reauthorize the view before returning them.
    async fn document(&self, key: &str, now: i64) -> ServiceResult<MinutesDocument>;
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
