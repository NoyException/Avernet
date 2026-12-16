use super::*;
use bcs_service_api::application::v1::{AuthenticatedUser, ReadBotBrief, MinutesSourcePage};

// A prompt or algorithm change must invalidate both human and Bot projections.
use bcs_service_api::types::minutes::{MINUTES_ALGORITHM, MINUTES_PROMPTS};

#[async_trait]
impl SessionMessageService for SessionServiceImpl {
    async fn minutes_policy(&self, caller: AuthenticatedCaller, session: &str, enable: Option<bool>)
        -> Result<bool, ApplicationError> {
        let user = require_authenticated_user(&caller)?;
        let principal = Principal::human(AuthenticatedUser { id:user.id.clone(), username:user.username.clone(),
            display_name:None, full_name:None },caller.tenant.clone(),Default::default());
        self.load_session_for_manage(&principal, session).await?;
        let store = self.session_repo.clone().minutes_joins()
            .ok_or_else(|| ApplicationError::internal("Join outbox unavailable"))?;
        store.policy(session, caller.tenant.as_deref(), enable).await.map_err(map_service_error)
    }

    async fn validate_minutes_join(&self, join: &bcs_service_api::core::minutes::MinutesJoin) -> Result<(), ApplicationError> {
        let invalid = || ApplicationError::forbidden("Expired Bot membership");
        let session = self.session_repo.read_authorization_snapshot(&join.session).await
            .map_err(map_service_error)?.ok_or_else(invalid)?;
        if !session.live || !session.participants.iter().any(|p| p.actor_id==join.bot && p.actor_kind==ActorKind::Bot
            && serde_json::json!([p.role, p.effective_mode, p.message_view_scope,
                session.message_visibility_version]).to_string()==join.membership)
            || session.participant_join_seq.as_ref().and_then(|v| v.get(&join.bot)).and_then(|v| v.as_i64())!=Some(join.cutoff) {
            return Err(invalid());
        }
        Ok(())
    }

    async fn bot_brief_marker(&self, query: ReadBotBrief, id: &str) -> Result<i64, ApplicationError> {
        let unavailable = || ApplicationError::invalid("brief_marker", "Unknown or invisible marker");
        let meta = self.bot_brief_sources(query.clone(), -1).await?;
        let seq = self.history.minutes_marker(&query.session_id, id).await.map_err(map_group_use_case_error)?
            .filter(|seq| *seq > 0 && *seq <= meta.head_seq).ok_or_else(unavailable)?;
        let meta = self.bot_brief_slice(query.clone(), -1, Some(seq)).await?;
        let page = self.bot_brief_slice(query, seq-1, Some(seq)).await?;
        if page.view_key != meta.view_key || !page.events.iter().any(|e| e.seq==seq && e.event_id==id) {
            return Err(unavailable());
        }
        Ok(seq)
    }

    async fn bot_brief_sources(&self, query: ReadBotBrief, after: i64) -> Result<MinutesSourcePage, ApplicationError> {
        self.bot_brief_slice(query,after,None).await
    }

    async fn bot_brief_slice(&self, query: ReadBotBrief, after: i64, through: Option<i64>) -> Result<MinutesSourcePage, ApplicationError> {
        use sha2::{Digest, Sha256};
        if !self.principal_can_act_as(&query.caller, &query.bot_id).await? {
            return Err(ApplicationError::forbidden("Cannot read another Bot's brief"));
        }
        let session = self.load_session(&query.session_id).await?;
        if !session.participants.iter().any(|p| p.bot_uuid == query.bot_id && p.is_bot()) {
            return Err(ApplicationError::forbidden("Target Bot is not a Session participant"));
        }
        let mut page = self.history.minutes_slice(SessionHistoryCommand {
            caller: CallerContext::Bot(bcs_service_api::BotActor { bot_uuid: query.bot_id.clone() }),
            group_id: session.group_id, session_id: query.session_id,
            session_participants: session.participants, view_bot_id: Some(query.bot_id.clone()),
            limit: 20, before: None,
        }, after, through).await.map_err(map_group_use_case_error)?;
        page.view_key = format!("{:x}", Sha256::digest(serde_json::json!([
            self.env, query.caller.tenant(), query.caller.actor_id(), query.bot_id, page.view_key, MINUTES_ALGORITHM, MINUTES_PROMPTS, "native-handover-v1"
        ]).to_string().as_bytes()));
        Ok(page)
    }

    async fn minutes_sources(&self, query: bcs_service_api::application::v1::ReadSessionMinutes, after: i64)
        -> Result<MinutesSourcePage, ApplicationError> {
        use sha2::{Digest, Sha256};
        let user = require_authenticated_user(&query.caller)?;
        let actor = self.resolve_view_actor(&query.caller, query.view_bot_id.as_deref()).await?;
        let session = self.load_session(&query.session_id).await?;
        if !session.participants.iter().any(|p| p.bot_uuid == actor) {
            return Err(ApplicationError::forbidden("View actor is not a Session participant"));
        }
        let mut page = self.history.minutes_sources(SessionHistoryCommand {
            caller: CallerContext::Human(HumanActor { actor_id: format!("human_{}", user.id), staff_no: user.id.clone() }),
            group_id: session.group_id, session_id: query.session_id,
            session_participants: session.participants, view_bot_id: Some(actor.clone()),
            limit: 20, before: None,
        }, after).await.map_err(map_group_use_case_error)?;
        page.view_key = format!("{:x}", Sha256::digest(serde_json::json!([
            self.env, query.caller.tenant, user.id, actor, page.view_key, MINUTES_ALGORITHM, MINUTES_PROMPTS, "native-tail-v4"
        ]).to_string().as_bytes()));
        Ok(page)
    }

    async fn list(
        &self,
        query: ListSessionMessages,
    ) -> Result<Vec<GroupMessage>, ApplicationError> {
        self.list_with_options(query, MessageHistoryOptions::default())
            .await
    }

    async fn list_with_options(
        &self,
        query: ListSessionMessages,
        options: MessageHistoryOptions,
    ) -> Result<Vec<GroupMessage>, ApplicationError> {
        if query.limit == 0 || query.limit > 100 {
            return Err(ApplicationError::invalid(
                "invalid_request",
                "limit must be between 1 and 100",
            ));
        }
        let view_actor_id = self
            .resolve_view_actor(&query.caller, query.view_bot_id.as_deref())
            .await?;
        let session = self.load_session(&query.session_id).await?;
        if !session
            .participants
            .iter()
            .any(|participant| participant.bot_uuid == view_actor_id)
        {
            return Err(ApplicationError::forbidden(
                "The selected View Actor is not a Session Participant",
            ));
        }
        let group = self.load_group(&session.group_id).await?;
        let view_participant = session
            .participants
            .iter()
            .find(|participant| participant.bot_uuid == view_actor_id)
            .expect("membership checked above");
        if group.group_strategy == GroupStrategy::StateMachine {
            let history = if view_participant.actor_kind == ActorKind::Human {
                self.collaboration_runtime
                    .get_state_machine_session_history_for_view(
                        &query.session_id,
                        query.limit,
                        query.before,
                        HumanMessageView {
                            actor_id: view_actor_id,
                            scope: view_participant.message_view_scope,
                            allow_legacy_unclassified_chat: false,
                        },
                    )
                    .await
            } else {
                self.collaboration_runtime
                    .get_state_machine_session_history(&query.session_id, query.limit, query.before)
                    .await
            };
            return history
                .map(|result| result.map_or_else(Vec::new, |result| result.messages))
                .map_err(map_runtime_error);
        }

        let user = require_authenticated_user(&query.caller)?;
        let session_id = query.session_id.clone();
        let human_view = (view_participant.actor_kind == ActorKind::Human
            && view_participant.message_view_scope == MessageViewScope::Participant)
            .then(|| HumanMessageView {
                actor_id: view_actor_id.clone(),
                scope: view_participant.message_view_scope,
                allow_legacy_unclassified_chat: false,
            });
        let result = self
            .history
            .get_session_history_with_options(
                SessionHistoryCommand {
                    caller: CallerContext::Human(HumanActor {
                        actor_id: format!("human_{}", user.id),
                        staff_no: user.id.clone(),
                    }),
                    group_id: session.group_id.clone(),
                    session_id: query.session_id,
                    session_participants: session.participants,
                    view_bot_id: Some(view_actor_id),
                    limit: query.limit,
                    before: query.before,
                },
                options,
            )
            .await
            .map_err(map_group_use_case_error)?;
        let Some(human_view) = human_view else {
            return Ok(result.messages);
        };

        // One-shot StateMachine runs can live inside Chat or ManagerWorker
        // Sessions. Responses created before they became durable messages are
        // still present in the run snapshot, so merge the participant-safe
        // projection for backwards compatibility. The runtime projection only
        // contains this Human's own outputs and directed prompts; persisted
        // history remains authoritative when the stable IDs overlap.
        let snapshot = self
            .collaboration_runtime
            .get_state_machine_session_history_for_view(
                &session_id,
                query.limit,
                query.before,
                human_view,
            )
            .await
            .map_err(map_runtime_error)?;
        Ok(merge_participant_state_machine_snapshot(
            result.messages,
            snapshot.map(|history| history.messages),
            query.limit,
        ))
    }
}
