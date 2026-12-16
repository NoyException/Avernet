use async_trait::async_trait;

use super::{ApplicationError, AuthenticatedCaller};
use crate::MessageHistoryOptions;
use crate::core::GroupMessage;

#[derive(Debug, Clone)]
pub struct ListSessionMessages {
    pub caller: AuthenticatedCaller,
    pub session_id: String,
    /// Exclusive millisecond timestamp bound used by the existing legacy
    /// Session-history capability. Omit on the first page.
    pub before: Option<u64>,
    pub limit: u64,
    /// Optional viewer identity for message history visibility scoping. Omit
    /// for the authenticated User's `human_<id>` Participant view, explicitly
    /// pass that same Human Actor ID, or pass an exact-`created_by` owned Bot.
    /// The selected Actor must be a Session Participant.
    pub view_bot_id: Option<String>,
}

/// Transport-independent session message use cases for BCN OpenAPI v1.
///
/// Delivery adapters translate HTTP requests into these queries. The trait is
/// object-safe so an `Arc<dyn SessionMessageService>` can be shared across
/// routes.
#[async_trait]
pub trait SessionMessageService: Send + Sync {
    async fn minutes_policy(&self, _caller: AuthenticatedCaller, _session: &str, _enable: Option<bool>)
        -> Result<bool, ApplicationError> { Err(ApplicationError::forbidden("Minutes policy unavailable")) }

    async fn validate_minutes_join(&self, _join: &crate::core::minutes::MinutesJoin)
        -> Result<(), ApplicationError> { Err(ApplicationError::forbidden("Minutes membership unavailable")) }

    async fn bot_brief_marker(&self, _query: super::ReadBotBrief, _id: &str)
        -> Result<i64, ApplicationError> {
        Err(ApplicationError::invalid("brief_marker", "Unknown or invisible marker"))
    }

    async fn bot_brief_slice(&self, query: super::ReadBotBrief, after: i64, _through: Option<i64>)
        -> Result<super::MinutesSourcePage, ApplicationError> {
        self.bot_brief_sources(query,after).await
    }

    /// Internal authorized target-Bot projection; never a Human Full view.
    async fn bot_brief_sources(&self, _query: super::ReadBotBrief, _after: i64)
        -> Result<super::MinutesSourcePage, ApplicationError> {
        Err(ApplicationError::invalid("brief_unsupported", "Bot brief sources are not configured"))
    }

    /// after=-1 requests authorization metadata only, with no canonical bodies.
    async fn minutes_sources(&self, _query: super::ReadSessionMinutes, _after: i64)
        -> Result<super::MinutesSourcePage, ApplicationError> {
        Err(ApplicationError::invalid("minutes_unsupported", "Minutes sources are not configured"))
    }

    async fn list(&self, query: ListSessionMessages)
    -> Result<Vec<GroupMessage>, ApplicationError>;

    async fn list_with_options(
        &self,
        query: ListSessionMessages,
        _options: MessageHistoryOptions,
    ) -> Result<Vec<GroupMessage>, ApplicationError> {
        self.list(query).await
    }
}
