use super::*;
use bcs_service_api::application::v1::{ReadBotBrief, MinutesSourcePage};

#[async_trait]
impl SessionMessageService for SessionServiceImpl {
    async fn bot_brief_sources(&self, query: ReadBotBrief, after: i64) -> Result<MinutesSourcePage, ApplicationError> {
        use sha2::{Digest, Sha256};
        if !self.principal_can_act_as(&query.caller, &query.bot_id).await? {
            return Err(ApplicationError::forbidden("Cannot read another Bot's brief"));
        }
        let session = self.load_session(&query.session_id).await?;
        if !session.participants.iter().any(|p| p.bot_uuid == query.bot_id && p.is_bot()) {
            return Err(ApplicationError::forbidden("Target Bot is not a Session participant"));
        }
        let mut page = self.history.minutes_sources(SessionHistoryCommand {
            caller: CallerContext::Bot(bcs_service_api::BotActor { bot_uuid: query.bot_id.clone() }),
            group_id: session.group_id, session_id: query.session_id,
            session_participants: session.participants, view_bot_id: Some(query.bot_id.clone()),
            limit: 20, before: None,
        }, after).await.map_err(map_group_use_case_error)?;
        page.view_key = format!("{:x}", Sha256::digest(serde_json::json!([
            self.config.relation_env, query.caller.tenant(), query.bot_id, page.view_key, "bot-handover-v1"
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
            self.config.relation_env, user.id, actor, page.view_key, "focus5-full-example-n12-collaboration-v2"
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
