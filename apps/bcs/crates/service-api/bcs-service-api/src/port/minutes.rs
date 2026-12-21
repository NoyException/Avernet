//! Optional private context for an already admitted, single-recipient carrier.
use async_trait::async_trait;

#[async_trait]
pub trait MinutesContextPort: Send + Sync {
    /// Returns an opaque join ID and authorized text. No public message is created.
    /// This read may be cancelled at the preparation deadline. It must leave
    /// an unconsumed grant available to a later eligible carrier.
    async fn pending_context(&self, session: &str, bot: &str) -> Option<(String, String)>;
    /// Final authorization and one-way send fence. An ambiguous send cannot be replayed.
    async fn consume(&self, session: &str, bot: &str, join: &str) -> bool;
}
