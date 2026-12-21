//! Environment-scoped durable scheduling and append-only derived rows.
use crate::ServiceResult;
use crate::types::minutes::{
    Evidence, MinutesBlock, MinutesDelta, MinutesJob, MinutesJoin, MinutesSource,
};
use async_trait::async_trait;

#[async_trait]
pub trait MinutesRepoPort: Send + Sync {
    async fn renew(&self, job: &MinutesJob, now: i64) -> ServiceResult<()>;
    /// Retire the matching human claim and schedule its new authorized view
    /// atomically. Inherit the stored observation deadline, never the old rows.
    async fn move_observation(&self, retired: &MinutesJob, new_key: &str, now: i64) -> ServiceResult<()>;
    async fn claim(&self, now: i64, lease_until: i64) -> ServiceResult<Option<MinutesJob>>;
    async fn load(&self, key: &str) -> ServiceResult<Option<MinutesJob>>;
    /// Release only the matching claim without changing its last checkpoint or a concurrent renewal.
    async fn release(&self, job: &MinutesJob) -> ServiceResult<()>;
    /// Fence both expired and superseded claims. Insert rows and advance progress atomically.
    async fn save(&self, job: &MinutesJob, delta: MinutesDelta, now: i64) -> ServiceResult<()>;
    async fn originals(&self, key: &str, seq: &[i64]) -> ServiceResult<Vec<MinutesSource>>;
    async fn focus(&self, key: &str, after: i64) -> ServiceResult<Vec<MinutesSource>>;
    async fn references(
        &self,
        key: &str,
        first: &MinutesSource,
    ) -> ServiceResult<Vec<MinutesSource>>;
    async fn evidence(&self, key: &str, ids: &[String]) -> ServiceResult<Vec<Evidence>>;
    /// Return the exact, ordered half-open range. A missing committed block
    /// is a repository error, not a shorter document or stale reader revision.
    async fn blocks(&self, key: &str, start: usize, end: usize)
    -> ServiceResult<Vec<MinutesBlock>>;
}

#[async_trait]
pub trait MinutesJoinRepoPort: Send + Sync {
    async fn policy(
        &self,
        session: &str,
        tenant: Option<&str>,
        enabled: Option<bool>,
    ) -> ServiceResult<bool>;
    async fn pending(&self, now: i64) -> ServiceResult<Option<MinutesJoin>>;
    async fn current(&self, session: &str, bot: &str) -> ServiceResult<Option<MinutesJoin>>;
    /// For ready -> sending, check the stored admission time under the write
    /// lock. An expired or stale grant returns false without changing phase.
    async fn advance(
        &self,
        join: &MinutesJoin,
        phase: &str,
        view: &str,
        due: i64,
    ) -> ServiceResult<bool>;
}
