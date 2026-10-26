use super::*;
use bcs_domain::{MessageViewScope, PersistedMessage, PersistedMessageStatus, SenderType, MessageVisibilityDomain,
    STATE_MACHINE_OUTPUT_MESSAGE_TYPE, STATE_MACHINE_HUMAN_INPUT_PROMPT_MESSAGE_TYPE,
    STATE_MACHINE_HUMAN_INPUT_RESPONSE_MESSAGE_TYPE};
use bcs_service_api::application::v1::{MinutesSource, MinutesSourcePage};

impl MessageService {
    pub(super) async fn read_minutes_sources(&self, cmd: SessionHistoryCommand, after: i64)
        -> Result<MinutesSourcePage, GroupUseCaseError> {
        let fail = |s: &str| GroupUseCaseError::Forbidden(s.into());
        let session = self.session_repo.try_get(&cmd.session_id).await?
            .ok_or_else(|| fail("Session unavailable"))?;
        let group = self.group.try_get(&session.group_id).await?
            .ok_or_else(|| fail("Group unavailable"))?;
        let canonical_sm = self.persisted_state_machine_history
            && session.created_at >= self.state_machine_cutoff_timestamp;
        let canonical = match group.group_strategy {
            GroupStrategy::Chat | GroupStrategy::ManagerWorker => self.should_use_new_path(&group, Some(&session)),
            GroupStrategy::StateMachine => canonical_sm,
        };
        if cmd.group_id != group.id || !canonical {
            return Err(fail("Minutes require canonical persisted Session history"));
        }
        let actor = cmd.view_bot_id.as_deref().ok_or_else(|| fail("Minutes require a view actor"))?;
        let participant = session.participants.iter().find(|p| p.bot_uuid == actor)
            .ok_or_else(|| fail("View actor is not a Session participant"))?;
        let head = self.message_repo.get_current_seq(&session.id).await
            .map_err(|e| ServiceError::InternalError(e.to_string()))?;
        if after < -1 || after > head { return Err(fail("Invalid minutes cursor")); }
        let (mut owner, mut from) = Self::compute_session_history_query(
            head, &group, &session, Some(actor), self.new_participant_visible_limit)?;
        if group.group_strategy == GroupStrategy::Chat && from.is_some() {
            let anchor = session.participant_join_seq.as_ref()
                .and_then(|m| m.get(actor)).and_then(serde_json::Value::as_i64).unwrap_or(head);
            from = Some(self.message_repo.resolve_history_window_start(
                &session.id, anchor, self.new_participant_visible_limit).await
                .map_err(|e| ServiceError::InternalError(e.to_string()))?);
        }
        let human = Self::human_message_view(&group, Some(&session), Some(actor));
        if group.group_strategy == GroupStrategy::StateMachine {
            // Runtime history has no Chat join-window/owner filter. Human audience still applies.
            owner = MessageOwnerFilter::Any;
            from = None;
        } else if group.group_strategy != GroupStrategy::Chat
            && human.as_ref().is_some_and(|h| h.scope == MessageViewScope::Participant) {
            // Match classified history: directed Human records may have a Bot owner.
            owner = MessageOwnerFilter::Any;
        }
        let rows = if after == -1 { Vec::new() } else {
            self.message_repo.scan_minutes_sources(&session.id, after, head, 20).await
                .map_err(|e| ServiceError::InternalError(e.to_string()))?
        };
        let scanned = if after == -1 { 0 } else if rows.len() < 20 { head } else { rows.last().unwrap().session_seq };
        // MW/SM reader rules are in-memory. Ordinary Chat keeps same-lane
        // context until join-window resolution has a batch port: the existing
        // SQL helper may itself paginate, so calling it for every participant
        // would multiply DB work even on a bounded source page.
        let stable_readers = session.participants.len() <= 64
            && group.group_strategy != GroupStrategy::Chat;
        let mut rules = Vec::new();
        for p in session.participants.iter().filter(|_| stable_readers && !rows.is_empty()) {
            let id = p.bot_uuid.as_str();
            let (mut own, mut lower) = Self::compute_session_history_query(
                head, &group, &session, Some(id), self.new_participant_visible_limit)?;
            let h = Self::human_message_view(&group, Some(&session), Some(id));
            if group.group_strategy == GroupStrategy::StateMachine {
                own = MessageOwnerFilter::Any;
                lower = None;
            } else if h.as_ref().is_some_and(|h| h.scope == MessageViewScope::Participant) {
                own = MessageOwnerFilter::Any;
            }
            rules.push((id.to_string(), own, lower, h));
        }

        let mut events = Vec::new();
        for m in rows {
            if !owner_allows(&m, &owner) || from.is_some_and(|v| m.session_seq < v)
                || human.as_ref().is_some_and(|h| !h.allows(&m)) { continue; }
            // Immutable business text only. No tools/run_reply/panel/opening feedback loop.
            if m.status != PersistedMessageStatus::Normal {
                return Err(fail("Minutes invalidated by a non-normal source"));
            }
            let Some(prefix) = business_source(&m, group.group_strategy, canonical_sm) else { continue; };
            let text = m.content.get("queue_display_text").or_else(|| m.content.get("text"))
                .and_then(serde_json::Value::as_str).or_else(|| m.content.as_str())
                .ok_or_else(|| fail("Unsupported canonical business body"))?;
            if prefix.len() + text.len() > 32768 { return Err(fail("Minutes source exceeds 32 KiB")); }
            if text.trim().is_empty() { continue; }
            let mut reference_readers = if stable_readers { rules.iter().filter(|(_, own, lower, h)|
                owner_allows(&m, own) && lower.is_none_or(|n| m.session_seq >= n)
                    && h.as_ref().is_none_or(|h|h.allows(&m)))
                .map(|(id, _, _, _)|id.clone()).collect::<Vec<_>>() } else { Vec::new() };
            reference_readers.sort();
            events.push(MinutesSource { reference_readers, event_id: m.message_id, seq: m.session_seq,
                speaker: m.sender_id, text: format!("{prefix}{text}"), occurred_at: m.created_at,
                lane: serde_json::json!([m.owner_bot_id, m.visibility_domain, m.audience]).to_string() });
        }
        // No current_msg_seq/status/updated_at: ordinary appends must not reset a view.
        let policy = serde_json::json!([session.id, session.created_at, session.participants,
            session.participant_join_seq, group.group_strategy, participant, from.unwrap_or(1),
            self.persisted_state_machine_history, self.state_machine_cutoff_timestamp, self.new_participant_visible_limit, "collaboration-sources-v3-reference-readers"]).to_string();
        Ok(MinutesSourcePage { view_key: policy, session_id: session.id, after_seq: after.max(0),
            scanned_through_seq: scanned, head_seq: head,
            completed: session.status == bcs_service_api::SessionStatus::Completed, events })
    }
}

// Same predicate as WorkerHistory in the message repositories. Never include run_reply.
fn worker_task_display(m: &PersistedMessage, actor: &str) -> bool {
    m.owner_bot_id.is_none() && m.sender_id == actor && m.message_type == "chat"
        && m.client_msg_id.as_deref().is_some_and(|id| id.starts_with("task-display:"))
        && m.visibility_domain == Some(MessageVisibilityDomain::ManagerWorker)
        && m.audience == Some(bcs_domain::MessageAudience::FullOnly)
}

fn business_source(m: &PersistedMessage, strategy: GroupStrategy, persisted_sm: bool) -> Option<&'static str> {
    if !matches!(m.sender_type, SenderType::Human | SenderType::Bot) { return None; }
    match m.visibility_domain? {
        MessageVisibilityDomain::Chat if strategy == GroupStrategy::Chat && m.message_type == "chat" => Some(""),
        MessageVisibilityDomain::ManagerWorker if strategy == GroupStrategy::ManagerWorker
            && m.message_type == "chat" => Some(""),
        MessageVisibilityDomain::StateMachine if persisted_sm => match m.message_type.as_str() {
            "chat" => Some(""), // Public run result, distinct from a private node artifact.
            STATE_MACHINE_OUTPUT_MESSAGE_TYPE if m.sender_type == SenderType::Human => Some("人类回复："),
            STATE_MACHINE_OUTPUT_MESSAGE_TYPE => Some("节点产出（不等于验收通过）："),
            STATE_MACHINE_HUMAN_INPUT_PROMPT_MESSAGE_TYPE => Some("待人类确认："),
            STATE_MACHINE_HUMAN_INPUT_RESPONSE_MESSAGE_TYPE => Some("人类回复："),
            _ => None,
        },
        _ => None,
    }
}

// Shared by the current projection and the trusted Reference-reader projection.
fn owner_allows(m: &PersistedMessage, owner: &MessageOwnerFilter) -> bool {
    match owner {
        MessageOwnerFilter::Any => true,
        MessageOwnerFilter::IsNull => m.owner_bot_id.is_none(),
        MessageOwnerFilter::Eq(id) => m.owner_bot_id.as_ref() == Some(id),
        MessageOwnerFilter::WorkerHistory(id) => m.owner_bot_id.as_ref() == Some(id) || worker_task_display(m, id),
        MessageOwnerFilter::WorkerTaskDisplay(id) => worker_task_display(m, id),
        MessageOwnerFilter::PublicOrOwner(id) => m.owner_bot_id.as_ref().is_none_or(|v| v == id),
    }
}
