use super::*;
use bcs_domain::{
    MessageViewScope, MessageVisibilityDomain, PersistedMessage, PersistedMessageStatus,
    STATE_MACHINE_HUMAN_INPUT_PROMPT_MESSAGE_TYPE, STATE_MACHINE_HUMAN_INPUT_RESPONSE_MESSAGE_TYPE,
    STATE_MACHINE_OUTPUT_MESSAGE_TYPE, SenderType,
};
use bcs_service_api::types::minutes::{MinutesActivity, MinutesSource, MinutesSourcePage};

// Cache only a numeric lower bound. Every page still reauthorizes the caller,
// checks the history epoch and applies the canonical per-message filters.
#[derive(Default)]
pub(super) struct MinutesWindows(std::sync::Mutex<std::collections::HashMap<String, i64>>);

impl MinutesWindows {
    async fn resolve<E>(
        &self,
        key: String,
        query: impl Future<Output = Result<i64, E>>,
    ) -> Result<i64, E> {
        if let Some(start) = self.0.lock().unwrap().get(&key).copied() {
            return Ok(start);
        }
        let start = query.await?;
        let mut windows = self.0.lock().unwrap();
        if windows.len() >= 256 {
            windows.clear();
        }
        windows.insert(key, start);
        Ok(start)
    }
}

impl MessageService {
    pub(super) async fn read_minutes_sources(
        &self,
        cmd: SessionHistoryCommand,
        after: i64,
        through: Option<i64>,
    ) -> Result<MinutesSourcePage, GroupUseCaseError> {
        let fail = |s: &str| GroupUseCaseError::Forbidden(s.into());
        // Session and its authorization snapshot are separate reads. Retry the
        // entire authorization once on roster drift, never a denial or missing target.
        let mut retried = false;
        let (session, group, auth) = loop {
            let session = self
                .session_repo
                .try_get(&cmd.session_id)
                .await?
                .ok_or_else(|| fail("Session unavailable"))?;
            let group = self
                .group
                .try_get(&session.group_id)
                .await?
                .ok_or_else(|| fail("Group unavailable"))?;
            self.authorize_provider_scope(&group, Some(&session), &cmd.caller)
                .await?;
            let auth = self
                .session_repo
                .read_authorization_snapshot(&session.id)
                .await?
                .ok_or_else(|| fail("Session authorization unavailable"))?;
            if !auth.live || !auth.participants.iter().any(|p| {
                Some(p.actor_id.as_str()) == cmd.view_bot_id.as_deref()
            }) {
                return Err(fail("Minutes view unavailable"));
            }
            let inconsistent = auth.id != session.id
                || auth.group_id != group.id
                || auth.status != session.status
                || auth.session_kind != session.session_kind
                || auth.message_visibility_version != session.message_visibility_version
                || auth.participant_join_seq != session.participant_join_seq
                || auth.participants.len() != session.participants.len()
                || auth
                    .participants
                    .iter()
                    .zip(&session.participants)
                    .any(|(a, p)| {
                        a.actor_id != p.bot_uuid
                            || a.actor_kind != p.actor_kind
                            || a.role != p.role
                            || a.message_view_scope != p.message_view_scope
                            || a.effective_mode != p.effective_mode()
                    });
            if !inconsistent {
                break (session, group, auth);
            }
            if retried {
                return Err(ServiceError::Conflict("Session authorization changed".into()).into());
            }
            retried = true;
        };
        let canonical_sm = self.persisted_state_machine_history
            && session.created_at >= self.state_machine_cutoff_timestamp;
        let canonical = match group.group_strategy {
            GroupStrategy::Chat | GroupStrategy::ManagerWorker => {
                self.should_use_new_path(&group, Some(&session))
            }
            GroupStrategy::StateMachine => canonical_sm,
        };
        if cmd.group_id != group.id || !canonical {
            return Err(fail("Minutes require canonical persisted Session history"));
        }
        let actor = cmd
            .view_bot_id
            .as_deref()
            .ok_or_else(|| fail("Minutes require a view actor"))?;
        let participant = session
            .participants
            .iter()
            .find(|p| p.bot_uuid == actor)
            .ok_or_else(|| fail("View actor is not a Session participant"))?;
        let head = self
            .message_repo
            .get_current_seq(&session.id)
            .await
            .map_err(|e| ServiceError::InternalError(e.to_string()))?;
        if after < -1 || after > head || through.is_some_and(|v| v < after || v > head) {
            return Err(fail("Invalid minutes cursor"));
        }
        let anchor = session
            .participant_join_seq
            .as_ref()
            .and_then(|m| m.get(actor))
            .and_then(serde_json::Value::as_i64);
        // A manual marker may precede the Chat join anchor. Supplemental rows
        // up to that anchor can still affect the authorized lower bound.
        let window_anchor = (group.group_strategy == GroupStrategy::Chat)
            .then_some(anchor.unwrap_or(head));
        let epoch = self
            .message_repo
            .minutes_epoch(&session.id, through.unwrap_or(head), window_anchor)
            .await
            .map_err(|e| ServiceError::InternalError(e.to_string()))?;
        let (mut owner, mut from) = Self::compute_session_history_query(
            head,
            &group,
            &session,
            Some(actor),
            self.new_participant_visible_limit,
        )?;
        // The anchor, limit and mutation epoch determine the exact history
        // window. Never paginate supplemental rows on GET or renewal.
        let window = if group.group_strategy == GroupStrategy::Chat {
            from.unwrap_or(1)
        } else {
            1
        };
        if after >= 0 && group.group_strategy == GroupStrategy::Chat && from.is_some() {
            let anchor = anchor.unwrap_or(head);
            let key = serde_json::json!([
                session.id,
                session.created_at,
                actor,
                participant,
                auth.message_visibility_version,
                anchor,
                self.new_participant_visible_limit,
                epoch
            ])
            .to_string();
            from = Some(
                self.minutes_windows
                    .resolve(
                        key,
                        self.message_repo.resolve_history_window_start(
                            &session.id,
                            anchor,
                            self.new_participant_visible_limit,
                        ),
                    )
                    .await
                    .map_err(|e| ServiceError::InternalError(e.to_string()))?,
            );
        }
        let human = Self::human_message_view(&group, Some(&session), Some(actor));
        if group.group_strategy == GroupStrategy::StateMachine {
            // Runtime history has no Chat join-window/owner filter. Human audience still applies.
            owner = MessageOwnerFilter::Any;
            from = None;
        } else if group.group_strategy != GroupStrategy::Chat
            && human
                .as_ref()
                .is_some_and(|h| h.scope == MessageViewScope::Participant)
        {
            // Match classified history: directed Human records may have a Bot owner.
            owner = MessageOwnerFilter::Any;
        }
        // Bound physical positions before cancellation filtering, including empty pages.
        let scanned = if after == -1 {
            0
        } else {
            through.unwrap_or(head).min(after.saturating_add(20))
        };
        let rows = if after == -1 {
            Vec::new()
        } else {
            self.message_repo
                .scan_minutes_sources(&session.id, after, scanned, 20)
                .await
                .map_err(|e| ServiceError::InternalError(e.to_string()))?
        };
        // MW/SM reader rules are in-memory. Ordinary Chat keeps same-lane
        // context until join-window resolution has a batch port: the existing
        // SQL helper may itself paginate, so calling it for every participant
        // would multiply DB work even on a bounded source page.
        let stable_readers =
            session.participants.len() <= 64 && group.group_strategy != GroupStrategy::Chat;
        let mut rules = Vec::new();
        for p in session
            .participants
            .iter()
            .filter(|_| stable_readers && !rows.is_empty())
        {
            let id = p.bot_uuid.as_str();
            let (mut own, mut lower) = Self::compute_session_history_query(
                head,
                &group,
                &session,
                Some(id),
                self.new_participant_visible_limit,
            )?;
            let h = Self::human_message_view(&group, Some(&session), Some(id));
            if group.group_strategy == GroupStrategy::StateMachine {
                own = MessageOwnerFilter::Any;
                lower = None;
            } else if h
                .as_ref()
                .is_some_and(|h| h.scope == MessageViewScope::Participant)
            {
                own = MessageOwnerFilter::Any;
            }
            rules.push((id.to_string(), own, lower, h));
        }

        let mut events = Vec::new();
        for m in rows {
            if m.group_id != group.id || !visible(&m, actor, &owner, from, human.as_ref()) {
                continue;
            }
            // Immutable business text only. No tools/run_reply/panel/opening feedback loop.
            if m.status != PersistedMessageStatus::Normal {
                return Err(fail("Minutes invalidated by a non-normal source"));
            }
            if !business_source(&m, group.group_strategy, canonical_sm) {
                continue;
            };
            let text = m
                .content
                .get("queue_display_text")
                .or_else(|| m.content.get("text"))
                .and_then(serde_json::Value::as_str)
                .or_else(|| m.content.as_str())
                .ok_or_else(|| fail("Unsupported canonical business body"))?;
            // Preserve complete text. The engine can defer oversized human
            // sources for authorized lookup, but never truncate model input.
            if text.trim().is_empty() {
                continue;
            }
            let mut reference_readers = if stable_readers {
                rules
                    .iter()
                    .filter(|(id, own, lower, h)| visible(&m, id, own, *lower, h.as_ref()))
                    .map(|(id, _, _, _)| id.clone())
                    .collect::<Vec<_>>()
            } else {
                Vec::new()
            };
            reference_readers.sort();
            let activity = activity(&m);
            let event_id = bcs_domain::state_machine_history::project_state_machine_message(&m)
                .map(|p| p.id)
                .unwrap_or(m.message_id);
            events.push(MinutesSource {
                deferred: false,
                activity,
                reference_readers,
                event_id,
                seq: m.session_seq,
                speaker_name: session
                    .participants
                    .iter()
                    .find(|p| p.bot_uuid == m.sender_id)
                    .and_then(|p| p.bot_name.clone())
                    .filter(|name| !name.trim().is_empty()),
                speaker: m.sender_id,
                text: text.to_owned(),
                occurred_at: m.created_at,
                lane: serde_json::json!([m.owner_bot_id, m.visibility_domain, m.audience])
                    .to_string(),
            });
        }
        // No current_msg_seq/status/updated_at: ordinary appends must not reset a view.
        // Chat references are same-lane only. Adding another participant
        // cannot change this reader's scope or invalidate an in-flight join.
        // For classified histories the reader set also governs references.
        let readers = (group.group_strategy != GroupStrategy::Chat)
            .then_some((&session.participants, &session.participant_join_seq));
        let policy = serde_json::json!([
            session.id,
            session.created_at,
            epoch,
            auth.message_visibility_version,
            readers,
            anchor,
            group.group_strategy,
            participant,
            window,
            self.persisted_state_machine_history,
            self.state_machine_cutoff_timestamp,
            self.new_participant_visible_limit,
            bcs_service_api::types::minutes::MINUTES_PROJECTION
        ])
        .to_string();
        Ok(MinutesSourcePage {
            limited_coverage: !canonical_sm,
            view_key: policy,
            session_id: session.id,
            after_seq: after.max(0),
            scanned_through_seq: scanned,
            head_seq: head,
            completed: session.status == bcs_service_api::SessionStatus::Completed,
            events,
        })
    }
}

fn visible(
    m: &PersistedMessage,
    actor: &str,
    owner: &MessageOwnerFilter,
    from: Option<i64>,
    human: Option<&HumanMessageView>,
) -> bool {
    if !owner.allows_history(m, from, human) {
        return false;
    }
    if human.is_some() {
        return true;
    }
    // A public owner slot does not make a directed event public. A temporary
    // execution role never gives the Bot the Human Full history.
    match m.audience.as_ref() {
        Some(a @ bcs_domain::MessageAudience::Directed { .. }) => a.contains(actor),
        Some(bcs_domain::MessageAudience::FullOnly) => {
            m.visibility_domain == Some(MessageVisibilityDomain::ManagerWorker)
                && m.client_msg_id
                    .as_deref()
                    .is_some_and(|id| id.starts_with("task-display:"))
        }
        None => m.visibility_domain == Some(MessageVisibilityDomain::Chat),
        _ => true,
    }
}

fn activity(m: &PersistedMessage) -> Option<MinutesActivity> {
    if m.visibility_domain != Some(MessageVisibilityDomain::StateMachine) {
        return None;
    }
    let metadata = &m.content["metadata"];
    let key = bcs_domain::state_machine_history::StateMachineHistoryKey::from_metadata(metadata);
    let event = match m.message_type.as_str() {
        "chat" => "published",
        STATE_MACHINE_HUMAN_INPUT_PROMPT_MESSAGE_TYPE => "input_request",
        STATE_MACHINE_HUMAN_INPUT_RESPONSE_MESSAGE_TYPE => "input_response",
        _ if m.sender_type == SenderType::Human => "input_response",
        _ => "output",
    };
    let loop_path =
        serde_json::from_value(metadata["state_machine"]["execution"]["loop_path"].clone())
            .unwrap_or_default();
    Some(MinutesActivity {
        run_id: key
            .as_ref()
            .map(|k| k.run_id.clone())
            .unwrap_or_else(|| m.run_id.clone()),
        node: key.and_then(|k| k.node),
        event: event.into(),
        loop_path,
    })
}

fn business_source(m: &PersistedMessage, strategy: GroupStrategy, persisted_sm: bool) -> bool {
    if !matches!(m.sender_type, SenderType::Human | SenderType::Bot) {
        return false;
    }
    match m.visibility_domain {
        Some(MessageVisibilityDomain::Chat) => {
            strategy == GroupStrategy::Chat && m.message_type == "chat"
        }
        Some(MessageVisibilityDomain::ManagerWorker) => {
            strategy == GroupStrategy::ManagerWorker && m.message_type == "chat"
        }
        Some(MessageVisibilityDomain::StateMachine) if persisted_sm => {
            match m.message_type.as_str() {
                "chat" => strategy != GroupStrategy::StateMachine,
                STATE_MACHINE_OUTPUT_MESSAGE_TYPE
                | STATE_MACHINE_HUMAN_INPUT_PROMPT_MESSAGE_TYPE
                | STATE_MACHINE_HUMAN_INPUT_RESPONSE_MESSAGE_TYPE => true,
                _ => false,
            }
        }
        _ => false,
    }
}
