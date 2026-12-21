//! Opt-in canonical Chat/ManagerWorker/StateMachine minutes. All source reads are authorized by the Session facade.
use super::{ApplicationError, AuthenticatedCaller};
use async_trait::async_trait;

#[derive(Debug, Clone)]
pub struct ReadSessionMinutes {
    pub caller: AuthenticatedCaller,
    pub session_id: String,
    pub view_bot_id: Option<String>,
}

pub use crate::types::minutes::{
    DocumentBlock, MinutesActivity, MinutesCitation, MinutesDocument, MinutesSource,
    MinutesSourcePage,
};

#[async_trait]
pub trait SessionMinutesService: Send + Sync {
    async fn citations(
        &self,
        query: ReadSessionMinutes,
        document: String,
        revision: u64,
        block: usize,
    ) -> Result<Vec<MinutesCitation>, ApplicationError>;
    /// Read does not enable generation. Every read rechecks the current view.
    async fn read(&self, query: ReadSessionMinutes) -> Result<MinutesDocument, ApplicationError>;
    /// Enable a bounded, renewable observation lease; does not alter chat routing.
    async fn start(&self, query: ReadSessionMinutes) -> Result<MinutesDocument, ApplicationError>;
}
