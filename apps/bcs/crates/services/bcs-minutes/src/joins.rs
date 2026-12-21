use super::*;
use bcs_service_api::port::repo::minutes::MinutesJoinRepoPort;

pub struct JoinService(Arc<dyn MinutesJoinRepoPort>);

impl JoinService {
    pub fn new(repo: Arc<dyn MinutesJoinRepoPort>) -> Self {
        Self(repo)
    }
}

#[async_trait]
impl MinutesJoinCoreService for JoinService {
    async fn policy(
        &self,
        session: &str,
        tenant: Option<&str>,
        enabled: Option<bool>,
    ) -> ServiceResult<bool> {
        self.0.policy(session, tenant, enabled).await
    }
    async fn pending(&self, now: i64) -> ServiceResult<Option<MinutesJoin>> {
        self.0.pending(now).await
    }
    async fn current(&self, session: &str, bot: &str) -> ServiceResult<Option<MinutesJoin>> {
        self.0.current(session, bot).await
    }
    async fn advance(
        &self,
        join: &MinutesJoin,
        phase: &str,
        view: &str,
        due: i64,
    ) -> ServiceResult<bool> {
        let valid = matches!(
            (join.phase.as_str(), phase),
            ("waiting" | "scheduled", "scheduled" | "expired" | "blocked")
                | ("waiting", "waiting")
                | ("scheduled", "ready")
                | ("ready", "sending")
        );
        if !valid || (!join.view.is_empty() && view != join.view) {
            return Err(ServiceError::Conflict(
                "Invalid minutes join transition".into(),
            ));
        }
        self.0.advance(join, phase, view, due).await
    }
}
