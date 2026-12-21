//! Entry points for reconstructing a queued delivery, including the bounded
//! ordinary context page and the optional handover deadline.
use super::*;

pub(super) const MAX_HANDOVER_LOOKUP: Duration = Duration::from_millis(100);

impl QueuedGroupPreparation {
    pub(super) async fn prepare_delivery(
        &self,
        delivery: &PersistedMessageDelivery,
        handover_window: Duration,
    ) -> ServiceResult<PreparedManagedDelivery> {
        // Count context reads and authorization against the optional window.
        // A slow mandatory read must not start a fresh wait for the handover.
        let handover_deadline = Instant::now() + handover_window;
        let flow = self
            .flow
            .upgrade()
            .ok_or_else(|| invalid("queue owner stopped"))?;
        if delivery.flow_kind == DeliveryFlowKind::DirectA2a {
            return flow.direct_chat.as_ref()
                .ok_or_else(|| invalid("direct queue preparation unavailable"))?
                .prepare_direct(&flow, delivery).await;
        }
        let limits = match &flow.delivery_policy {
            Some(p) => p.snapshot.read().await.policy.clone(),
            None => Default::default(),
        };
        let max_messages = delivery.context_selection_json.as_ref()
            .and_then(|v| v.get("max_messages"))
            .and_then(|v| v.as_u64())
            .unwrap_or(limits.max_context_messages as u64);
        let contexts = self
            .deliveries
            .bounded_contexts(&delivery.delivery_id, max_messages as usize + 1)
            .await
            .map_err(|_| invalid("queue context lookup failed"))?;
        prepare_queued_group_bounded(
            &flow,
            delivery,
            &contexts.rows,
            contexts.total,
            handover_deadline,
        )
        .await
    }
}

/// Prepare a caller-supplied context page without a scheduler budget.
/// The same independent handover cap and Inject restrictions still apply.
pub async fn prepare_queued_group(
    flow: &BcsMessageFlow,
    row: &PersistedMessageDelivery,
    contexts: &[PersistedMessageDelivery],
) -> ServiceResult<PreparedManagedDelivery> {
    prepare_queued_group_bounded(
        flow, row, contexts, contexts.len() as u64, Instant::now() + MAX_HANDOVER_LOOKUP,
    ).await
}
