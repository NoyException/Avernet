use super::*;
use bcs_service_api::port::repo::minutes::MinutesJoinRepoPort;
use bcs_service_api::types::minutes::MinutesJoin;

#[derive(Default)]
pub(super) struct Outbox {
    enabled: HashMap<String, Option<String>>,
    joins: HashMap<(String, String), (MinutesJoin, i64)>,
}

impl Outbox {
    pub(super) fn add(&mut self, session: &Session) {
        let Some(tenant) = self.enabled.get(&session.id) else {
            return;
        };
        let Some(bot) = session.participants.last().filter(|p| p.is_bot()) else {
            return;
        };
        let join = MinutesJoin {
            id: uuid::Uuid::new_v4().to_string(),
            session: session.id.clone(),
            bot: bot.bot_uuid.clone(),
            tenant: tenant.clone(),
            membership: serde_json::json!([
                bot.role,
                bot.effective_mode(),
                bot.message_view_scope,
                session.message_visibility_version
            ])
            .to_string(),
            cutoff: session.current_msg_seq,
            created: session.updated_at as i64,
            phase: "waiting".into(),
            view: String::new(),
        };
        self.joins
            .insert((join.session.clone(), join.bot.clone()), (join, 0));
    }

    pub(super) fn leave(&mut self, session: &str, bot: &str) {
        self.joins.remove(&(session.into(), bot.into()));
    }

    pub(super) fn clear(&mut self, session: &str) {
        self.enabled.remove(session);
        self.joins.retain(|(s, _), _| s != session);
    }
}

#[async_trait]
impl MinutesJoinRepoPort for MemorySessionRepo {
    async fn policy(
        &self,
        session: &str,
        tenant: Option<&str>,
        enabled: Option<bool>,
    ) -> ServiceResult<bool> {
        let mut state = self.state.write().await;
        if !state.sessions.contains_key(session) {
            return Err(ServiceError::SessionNotFound(session.into()));
        }
        let out = &mut state.minutes;
        match enabled {
            Some(true) => {
                out.enabled
                    .entry(session.into())
                    .or_insert_with(|| tenant.map(str::to_owned));
            }
            Some(false) => out.clear(session),
            None => {}
        }
        Ok(out.enabled.contains_key(session))
    }
    async fn pending(&self, now: i64) -> ServiceResult<Option<MinutesJoin>> {
        Ok(self
            .state
            .read()
            .await
            .minutes
            .joins
            .values()
            .filter(|(_, due)| *due <= now)
            .min_by_key(|(_, due)| *due)
            .map(|(j, _)| j.clone()))
    }
    async fn current(&self, session: &str, bot: &str) -> ServiceResult<Option<MinutesJoin>> {
        Ok(self
            .state
            .read()
            .await
            .minutes
            .joins
            .get(&(session.into(), bot.into()))
            .map(|(j, _)| j.clone()))
    }
    async fn advance(
        &self,
        join: &MinutesJoin,
        phase: &str,
        view: &str,
        due: i64,
    ) -> ServiceResult<bool> {
        let mut state = self.state.write().await;
        let Some((j, d)) = state
            .minutes
            .joins
            .get_mut(&(join.session.clone(), join.bot.clone()))
        else {
            return Ok(false);
        };
        if j != join || (phase == "sending"
            && (j.phase != "ready" || j.view != view || !j.within_handover_window(now_ms() as i64)))
        {
            return Ok(false);
        }
        j.phase = phase.into();
        j.view = view.into();
        *d = due;
        Ok(true)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use bcs_service_api::core::minutes::JOIN_HANDOVER_MS;

    #[tokio::test]
    async fn expired_while_waiting_for_memory_write_lock() {
        let repo = MemorySessionRepo::new();
        let mut state = repo.state.write().await;
        let grant = MinutesJoin {
            id: "join".into(), session: "s".into(), bot: "bot".into(), tenant: None,
            view: "view".into(), phase: "ready".into(), membership: "worker".into(),
            cutoff: 1, created: now_ms() as i64 - JOIN_HANDOVER_MS + 100,
        };
        state.minutes.joins.insert(("s".into(), "bot".into()), (grant.clone(), i64::MAX));
        let send = repo.advance(&grant, "sending", &grant.view, i64::MAX);
        tokio::pin!(send);
        tokio::select! {
            biased;
            result = &mut send => panic!("write lock bypassed: {result:?}"),
            _ = tokio::time::sleep(std::time::Duration::from_millis(120)) => {}
        }
        drop(state);
        assert!(!send.await.unwrap());
        assert_eq!(repo.current("s", "bot").await.unwrap(), Some(grant.clone()));
    }
}
