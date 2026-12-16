use super::*;
use bcs_db_api::DbTransactionStepResult;
use bcs_service_api::core::minutes::JOIN_HANDOVER_MS;
use bcs_service_api::port::repo::minutes::MinutesJoinRepoPort;
use bcs_service_api::types::minutes::MinutesJoin;

fn failed(_: impl std::fmt::Display) -> ServiceError {
    ServiceError::InternalError("Session minutes outbox persistence failed".into())
}

impl MySqlSessionStore {
    /// Bind grants to the exact projection and history configuration at admission.
    /// Unconfigured stores cannot mint or consume automatic grants.
    pub fn with_minutes_history(
        mut self,
        limit: u64,
        chat_since: u64,
        mw_since: u64,
        sm_since: u64,
        sm_enabled: bool,
    ) -> Self {
        self.minutes_history = serde_json::json!([
            bcs_service_api::types::minutes::MINUTES_PROJECTION,
            limit,
            chat_since,
            mw_since,
            sm_since,
            sm_enabled
        ])
        .to_string();
        self
    }

    // Called inside the transaction that acquired the Session row. Initial
    // participants, duplicates, Human additions and mode changes never call this.
    pub(super) fn append_minutes_join(
        &self,
        session: &Session,
        steps: &mut Vec<DbTransactionStep>,
    ) {
        if self.minutes_history.is_empty() {
            return;
        }
        let Some(bot) = session.participants.last().filter(|p| p.is_bot()) else {
            return;
        };
        steps.push(DbTransactionStep::Execute(DbStatement::with_params(
            "INSERT INTO bcs_minutes_joins
             (env,join_id,session_id,bot_id,policy,membership_json,history_policy,phase,view_key,cutoff,created_ms,due_ms)
             SELECT env,?,session_id,?,minutes_policy,?,?,'waiting','',current_msg_seq,?,0
             FROM bcs_group_sessions WHERE env=? AND session_id=? AND minutes_policy IS NOT NULL",
            vec![
                uuid::Uuid::new_v4().to_string().into(),
                bot.bot_uuid.as_str().into(),
                serde_json::json!([
                    bot.role, bot.effective_mode(), bot.message_view_scope,
                    session.message_visibility_version
                ]).to_string().into(),
                self.minutes_history.as_str().into(),
                (session.updated_at as i64).into(),
                self.env.as_str().into(),
                session.id.as_str().into(),
            ],
        )));
    }

    async fn consume_minutes_join(&self, join: &MinutesJoin, due: i64) -> ServiceResult<bool> {
        let mut steps = Vec::new();
        let clock = match self.flavor {
            DbSqlFlavor::Mysql => {
                // CURRENT_TIMESTAMP is fixed at statement start. Take the row
                // lock first, so time spent waiting is included in the age.
                steps.push(DbTransactionStep::Query(DbStatement::with_params(
                    "SELECT join_id FROM bcs_minutes_joins WHERE env=? AND join_id=? FOR UPDATE",
                    vec![self.env.as_str().into(), join.id.as_str().into()],
                )));
                "CAST(UNIX_TIMESTAMP(CURRENT_TIMESTAMP(3)) * 1000 AS SIGNED)"
            }
            // The local plugin begins write transactions with BEGIN IMMEDIATE.
            DbSqlFlavor::Sqlite => "CAST(ROUND((julianday('now') - 2440587.5) * 86400000) AS INTEGER)",
        };
        steps.push(DbTransactionStep::Execute(DbStatement::with_params(
            format!("UPDATE bcs_minutes_joins SET phase='sending',due_ms=?
                     WHERE env=? AND join_id=? AND session_id=? AND bot_id=?
                       AND phase='ready' AND view_key=? AND history_policy=? AND created_ms=?
                       AND created_ms <= {clock} AND created_ms > {clock} - ?"),
            vec![
                due.into(), self.env.as_str().into(), join.id.as_str().into(),
                join.session.as_str().into(), join.bot.as_str().into(),
                join.view.as_str().into(), self.minutes_history.as_str().into(),
                join.created.into(), JOIN_HANDOVER_MS.into(),
            ],
        )));
        let result = self.db.transaction(steps).await.map_err(failed)?;
        match result.last() {
            Some(DbTransactionStepResult::Executed(r)) => Ok(r.affected_rows == 1),
            _ => Err(failed("missing join consumption result")),
        }
    }

    async fn lookup_minutes_join(
        &self,
        predicate: &str,
        args: Vec<DbValue>,
    ) -> ServiceResult<Option<MinutesJoin>> {
        if self.minutes_history.is_empty() {
            return Ok(None);
        }
        let mut params = vec![
            DbValue::from(self.env.as_str()),
            self.minutes_history.as_str().into(),
        ];
        params.extend(args);
        let rows = self
            .db
            .query(DbStatement::with_params(
                format!(
                    "SELECT j.* FROM bcs_minutes_joins j JOIN bcs_group_sessions s
             ON j.env=s.env AND j.session_id=s.session_id AND j.policy=s.minutes_policy
             WHERE j.env=? AND j.history_policy=? AND {predicate} LIMIT 1"
                ),
                params,
            ))
            .await
            .map_err(failed)?;
        let Some(r) = rows.first() else {
            return Ok(None);
        };
        let policy: String = db_get_column(r, "policy").map_err(failed)?;
        let (_, tenant): (String, Option<String>) =
            serde_json::from_str(&policy).map_err(failed)?;
        Ok(Some(MinutesJoin {
            id: db_get_column(r, "join_id").map_err(failed)?,
            session: db_get_column(r, "session_id").map_err(failed)?,
            bot: db_get_column(r, "bot_id").map_err(failed)?,
            membership: db_get_column(r, "membership_json").map_err(failed)?,
            tenant,
            cutoff: db_get_column(r, "cutoff").map_err(failed)?,
            created: db_get_column(r, "created_ms").map_err(failed)?,
            phase: db_get_column(r, "phase").map_err(failed)?,
            view: db_get_column(r, "view_key").map_err(failed)?,
        }))
    }
}

#[async_trait]
impl MinutesJoinRepoPort for MySqlSessionStore {
    async fn policy(
        &self,
        session: &str,
        tenant: Option<&str>,
        enabled: Option<bool>,
    ) -> ServiceResult<bool> {
        if let Some(enable) = enabled {
            let (expr, mut args) = if enable {
                (
                    "COALESCE(minutes_policy,?)",
                    vec![DbValue::from(
                        serde_json::json!([uuid::Uuid::new_v4().to_string(), tenant]).to_string(),
                    )],
                )
            } else {
                ("NULL", vec![])
            };
            args.extend([DbValue::from(self.env.as_str()), session.into()]);
            let mut steps = vec![DbTransactionStep::Execute(DbStatement::with_params(
                format!(
                    "UPDATE bcs_group_sessions SET minutes_policy={expr} WHERE env=? AND session_id=?"
                ),
                args,
            ))];
            if !enable {
                steps.push(DbTransactionStep::Execute(DbStatement::with_params(
                    "DELETE FROM bcs_minutes_joins WHERE env=? AND session_id=?",
                    vec![self.env.as_str().into(), session.into()],
                )));
            }
            self.db.transaction(steps).await.map_err(failed)?;
        }
        let rows = self
            .db
            .query(DbStatement::with_params(
                "SELECT CASE WHEN minutes_policy IS NULL THEN 0 ELSE 1 END AS enabled
             FROM bcs_group_sessions WHERE env=? AND session_id=?",
                vec![self.env.as_str().into(), session.into()],
            ))
            .await
            .map_err(failed)?;
        let row = rows
            .first()
            .ok_or_else(|| ServiceError::SessionNotFound(session.into()))?;
        Ok(db_get_column::<i64>(row, "enabled").map_err(failed)? == 1)
    }

    async fn pending(&self, now: i64) -> ServiceResult<Option<MinutesJoin>> {
        self.lookup_minutes_join("j.due_ms<=? ORDER BY j.due_ms", vec![now.into()])
            .await
    }

    async fn current(&self, session: &str, bot: &str) -> ServiceResult<Option<MinutesJoin>> {
        self.lookup_minutes_join(
            "j.session_id=? AND j.bot_id=? ORDER BY j.created_ms DESC",
            vec![session.into(), bot.into()],
        )
        .await
    }

    async fn advance(
        &self,
        join: &MinutesJoin,
        phase: &str,
        view: &str,
        due: i64,
    ) -> ServiceResult<bool> {
        if phase == "sending" {
            if join.phase != "ready" || join.view != view || self.minutes_history.is_empty() {
                return Ok(false);
            }
            return self.consume_minutes_join(join, due).await;
        }
        let r = self
            .db
            .execute(DbStatement::with_params(
                "UPDATE bcs_minutes_joins SET phase=?,view_key=?,due_ms=?
             WHERE env=? AND join_id=? AND phase=? AND view_key=? AND history_policy=?",
                vec![
                    phase.into(),
                    view.into(),
                    due.into(),
                    self.env.as_str().into(),
                    join.id.as_str().into(),
                    join.phase.as_str().into(),
                    join.view.as_str().into(),
                    self.minutes_history.as_str().into(),
                ],
            ))
            .await
            .map_err(failed)?;
        Ok(r.affected_rows == 1)
    }
}
