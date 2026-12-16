use super::*;
use bcs_db_api::{
    DbPlugin, DbRow, DbSqlFlavor, DbStatement, DbTransactionParam, DbTransactionStep, DbValue, db_get_column,
};
use serde::{Serialize, de::DeserializeOwned};
use std::sync::Arc;

pub struct SqlMinutesRepo {
    db: Arc<dyn DbPlugin>,
    env: String,
    flavor: DbSqlFlavor,
}

fn failed(_: impl std::fmt::Display) -> ServiceError {
    ServiceError::InternalError("Minutes database or checkpoint error".into())
}

fn json(value: &impl Serialize) -> ServiceResult<String> {
    serde_json::to_string(value).map_err(failed)
}

fn decode<T: DeserializeOwned>(row: &DbRow, field: &str) -> ServiceResult<T> {
    serde_json::from_str(&db_get_column::<String>(row, field).map_err(failed)?).map_err(failed)
}

fn read_job(row: &DbRow) -> ServiceResult<MinutesJob> {
    Ok(MinutesJob {
        key: db_get_column(row, "view_key").map_err(failed)?,
        owner: decode(row, "owner_json")?,
        progress: decode(row, "progress_json")?,
        generation: db_get_column(row, "generation").map_err(failed)?,
        until: db_get_column(row, "observe_until").map_err(failed)?,
        due: db_get_column(row, "due_ms").map_err(failed)?,
    })
}

const JOB: &str = "SELECT view_key, owner_json, progress_json, generation, observe_until, due_ms
    FROM bcs_minutes_jobs WHERE env = ?";

impl SqlMinutesRepo {
    pub fn new(db: Arc<dyn DbPlugin>, env: String, flavor: DbSqlFlavor) -> Self {
        Self { db, env, flavor }
    }

    fn renewal(&self, job: &MinutesJob, now: i64, until: DbTransactionParam) -> ServiceResult<DbStatement> {
        use DbTransactionParam as Param;
        let sql = match self.flavor {
            DbSqlFlavor::Mysql => "ON DUPLICATE KEY UPDATE
                due_ms=IF(observe_until<=? OR (due_ms=? AND observe_until<>?),?,due_ms),
                observe_until=GREATEST(observe_until,?)",
            DbSqlFlavor::Sqlite => "ON CONFLICT(env,view_key) DO UPDATE SET
                due_ms=CASE WHEN observe_until<=? OR (due_ms=? AND observe_until<>?) THEN ? ELSE due_ms END,
                observe_until=MAX(observe_until,?)",
        };
        let insert = format!("INSERT INTO bcs_minutes_jobs
            (env,view_key,session_id,owner_json,progress_json,generation,observe_until,lease_until,due_ms)
            VALUES (?,?,?,?,?,0,?,0,?) {sql}");
        Ok(DbStatement::with_transaction_params(insert, vec![
            Param::value(self.env.as_str()), Param::value(job.key.as_str()),
            Param::value(job.owner.session.as_str()), Param::value(json(&job.owner)?),
            Param::value(json(&job.progress)?), until.clone(), Param::value(now),
            Param::value(now), Param::value(i64::MAX), Param::value(i64::MAX),
            Param::value(now), until,
        ]))
    }

    async fn rows<T: DeserializeOwned>(
        &self,
        key: &str,
        kind: &str,
        predicate: &str,
        args: Vec<DbValue>,
    ) -> ServiceResult<Vec<T>> {
        let mut params = vec![self.env.as_str().into(), key.into(), kind.into()];
        params.extend(args);
        let query = format!(
            "SELECT payload FROM bcs_minutes_rows WHERE env=? AND view_key=? AND kind=? AND {predicate}"
        );
        self.db
            .query(DbStatement::with_params(query, params))
            .await
            .map_err(failed)?
            .iter()
            .map(|r| decode(r, "payload"))
            .collect()
    }

    fn append(
        &self,
        steps: &mut Vec<DbTransactionStep>,
        key: &str,
        kind: &str,
        data: Vec<Vec<DbValue>>,
    ) {
        for chunk in data.chunks(64) {
            let mut params = Vec::new();
            for row in chunk {
                params.push(DbValue::from(self.env.as_str()));
                params.push(key.into());
                params.push(kind.into());
                params.extend_from_slice(row);
            }
            let mut sql = format!(
                "INSERT INTO bcs_minutes_rows
                (env,view_key,kind,pos,identity_hash,lane_hash,readers,payload) VALUES {}",
                vec!["(?,?,?,?,?,?,?,?)"; chunk.len()].join(",")
            );
            if kind == "s" {
                sql.push(' ');
                sql.push_str(&self.flavor.on_conflict_nothing(&[
                    "env",
                    "view_key",
                    "kind",
                    "identity_hash",
                ]));
            }
            steps.push(DbTransactionStep::Execute(DbStatement::with_params(
                sql, params,
            )));
        }
    }
}

#[async_trait]
impl MinutesRepoPort for SqlMinutesRepo {
    async fn renew(&self, job: &MinutesJob, now: i64) -> ServiceResult<()> {
        let statement = self.renewal(job, now, DbTransactionParam::value(job.until))?;
        self.db.execute(statement).await.map_err(failed)?;
        // Only a reauthorized manual POST may restart an expired preview.
        // Lock the job before its rows. A concurrent POST sees pending and stops
        // before DELETE. A blocked preview retains its existing checkpoint.
        if job.owner.cutoff.is_some() && job.owner.join.is_none() {
            let params = vec![
                now.into(), self.env.as_str().into(), job.key.as_str().into(),
                json(&job.owner)?.into(), now.into(),
            ];
            let wake = DbStatement::with_params(
                "UPDATE bcs_minutes_jobs SET due_ms=?,
                    progress_json=JSON_SET(progress_json,'$.status','pending')
                 WHERE env=? AND view_key=? AND owner_json=? AND lease_until<=?
                   AND JSON_EXTRACT(progress_json,'$.status')='blocked'",
                params.clone(),
            );
            let mut restart_params = vec![json(&job.progress)?.into()];
            restart_params.extend(params);
            let restart = DbStatement::with_params(
                "UPDATE bcs_minutes_jobs SET generation=generation+1, lease_until=0,
                    progress_json=?, due_ms=?
                 WHERE env=? AND view_key=? AND owner_json=? AND lease_until<=?
                   AND JSON_EXTRACT(progress_json,'$.status')='expired'",
                restart_params,
            ).with_transaction_stop_on_no_rows();
            let clear = DbStatement::with_params(
                "DELETE FROM bcs_minutes_rows WHERE env=? AND view_key=?",
                vec![self.env.as_str().into(), job.key.as_str().into()],
            );
            self.db.transaction(vec![
                DbTransactionStep::Execute(wake),
                DbTransactionStep::Execute(restart),
                DbTransactionStep::Execute(clear),
            ]).await.map_err(failed)?;
        }
        Ok(())
    }

    async fn move_observation(&self, retired: &MinutesJob, new_key: &str, now: i64) -> ServiceResult<()> {
        let target = new_view(retired, new_key, now)?;
        // Lock and fence the old row first. No renewal can interleave the
        // deadline read, target upsert and retirement. A later POST to the
        // old view wakes it for a fresh authorization check.
        let retire = DbStatement::with_params(
            "UPDATE bcs_minutes_jobs SET progress_json=?, due_ms=?, lease_until=0, generation=generation+1
             WHERE env=? AND view_key=? AND generation=? AND lease_until>? AND observe_until>? AND owner_json=?",
            vec![json(&retired.progress)?.into(), retired.due.into(), self.env.as_str().into(),
                retired.key.as_str().into(), retired.generation.into(), now.into(), now.into(),
                json(&retired.owner)?.into()],
        );
        let deadline = DbStatement::with_params(
            "SELECT observe_until FROM bcs_minutes_jobs WHERE env=? AND view_key=?",
            vec![self.env.as_str().into(), retired.key.as_str().into()],
        );
        let schedule = self.renewal(&target, now, DbTransactionParam::query_result(1, 0, "observe_until"))?;
        self.db.transaction(vec![
            DbTransactionStep::ExecuteChecked { statement: retire, expected_affected_rows: 1 },
            DbTransactionStep::Query(deadline),
            DbTransactionStep::Execute(schedule),
        ]).await.map_err(failed)?;
        Ok(())
    }

    async fn claim(&self, now: i64, lease_until: i64) -> ServiceResult<Option<MinutesJob>> {
        let sql = format!(
            "{JOB} AND due_ms<=? AND lease_until<=? AND observe_until>?
            ORDER BY due_ms,view_key LIMIT 1"
        );
        let rows = self
            .db
            .query(DbStatement::with_params(
                sql,
                vec![self.env.as_str().into(), now.into(), now.into(), now.into()],
            ))
            .await
            .map_err(failed)?;
        let Some(row) = rows.first() else {
            return Ok(None);
        };
        let mut job = read_job(row)?;
        let r = self.db.execute(DbStatement::with_params(
            "UPDATE bcs_minutes_jobs SET generation=generation+1, lease_until=?
             WHERE env=? AND view_key=? AND generation=? AND due_ms<=? AND lease_until<=? AND observe_until>?",
            vec![lease_until.into(),self.env.as_str().into(),job.key.as_str().into(),
                job.generation.into(),now.into(),now.into(),now.into()])).await.map_err(failed)?;
        job.generation += 1;
        Ok((r.affected_rows == 1).then_some(job))
    }

    async fn load(&self, key: &str) -> ServiceResult<Option<MinutesJob>> {
        let rows = self
            .db
            .query(DbStatement::with_params(
                format!("{JOB} AND view_key=?"),
                vec![self.env.as_str().into(), key.into()],
            ))
            .await
            .map_err(failed)?;
        rows.first().map(read_job).transpose()
    }

    async fn release(&self, job: &MinutesJob) -> ServiceResult<()> {
        self.db.execute(DbStatement::with_params(
            "UPDATE bcs_minutes_jobs SET lease_until=0, generation=generation+1
             WHERE env=? AND view_key=? AND generation=?",
            vec![self.env.as_str().into(), job.key.as_str().into(), job.generation.into()],
        )).await.map_err(failed)?;
        Ok(())
    }

    async fn save(&self, job: &MinutesJob, delta: MinutesDelta, now: i64) -> ServiceResult<()> {
        let mut steps = vec![DbTransactionStep::ExecuteChecked {
            statement:DbStatement::with_params(
                "UPDATE bcs_minutes_jobs SET progress_json=?, due_ms=?, lease_until=0, generation=generation+1
                 WHERE env=? AND view_key=? AND generation=? AND lease_until>? AND observe_until>?",
                vec![json(&job.progress)?.into(),job.due.into(),self.env.as_str().into(),job.key.as_str().into(),
                    job.generation.into(),now.into(),now.into()]),
            expected_affected_rows:1,
        }];
        let mut data = Vec::new();
        for s in delta.sources {
            data.push(vec![
                s.seq.into(),
                identity(&s).into(),
                digest(&s.lane).into(),
                json(&s.reference_readers)?.into(),
                json(&s)?.into(),
            ]);
        }
        self.append(&mut steps, &job.key, "s", data);
        let mut data = Vec::new();
        for e in delta.evidence {
            data.push(vec![
                evidence_pos(&e.evidence_id)?.into(),
                e.evidence_id.as_str().into(),
                "".into(),
                "[]".into(),
                json(&e)?.into(),
            ]);
        }
        self.append(&mut steps, &job.key, "e", data);
        let start = job
            .progress
            .fixed_count
            .checked_sub(delta.fixed.len())
            .ok_or_else(conflict)?;
        let mut data = Vec::new();
        for (i, b) in delta.fixed.iter().enumerate() {
            data.push(vec![
                ((start + i) as i64).into(),
                (start + i).to_string().into(),
                "".into(),
                "[]".into(),
                json(b)?.into(),
            ]);
        }
        self.append(&mut steps, &job.key, "b", data);
        self.db.transaction(steps).await.map_err(failed)?;
        Ok(())
    }

    async fn originals(&self, key: &str, seq: &[i64]) -> ServiceResult<Vec<MinutesSource>> {
        let mut items = Vec::new();
        for chunk in seq.chunks(128) {
            let predicate = format!("pos IN ({}) ORDER BY pos", vec!["?"; chunk.len()].join(","));
            items.extend(
                self.rows::<MinutesSource>(
                    key,
                    "s",
                    &predicate,
                    chunk.iter().copied().map(DbValue::from).collect(),
                )
                .await?,
            );
        }
        Ok(items)
    }

    async fn focus(&self, key: &str, after: i64) -> ServiceResult<Vec<MinutesSource>> {
        self.rows(key, "s", "pos>? ORDER BY pos LIMIT 6", vec![after.into()])
            .await
    }

    async fn references(
        &self,
        key: &str,
        first: &MinutesSource,
    ) -> ServiceResult<Vec<MinutesSource>> {
        let lane = digest(&first.lane);
        if first.reference_readers.is_empty() {
            return self
                .rows(
                    key,
                    "s",
                    "pos<? AND lane_hash=? ORDER BY pos DESC LIMIT 10",
                    vec![first.seq.into(), lane.into()],
                )
                .await;
        }
        let safe = match self.flavor {
            DbSqlFlavor::Sqlite => {
                "NOT EXISTS (SELECT 1 FROM json_each(?) t WHERE NOT EXISTS
                (SELECT 1 FROM json_each(readers) r WHERE r.value=t.value))"
            }
            DbSqlFlavor::Mysql => "JSON_CONTAINS(readers,?)",
        };
        let args = vec![first.seq.into(), json(&first.reference_readers)?.into()];
        let mut recent = self
            .rows(
                key,
                "s",
                &format!("pos<? AND {safe} ORDER BY pos DESC LIMIT 10"),
                args.clone(),
            )
            .await?;
        let mut same = args;
        same.push(lane.into());
        recent.extend(
            self.rows::<MinutesSource>(
                key,
                "s",
                &format!("pos<? AND {safe} AND lane_hash=? ORDER BY pos DESC LIMIT 5"),
                same,
            )
            .await?,
        );
        Ok(recent)
    }

    async fn evidence(&self, key: &str, ids: &[String]) -> ServiceResult<Vec<Evidence>> {
        let mut items = Vec::new();
        for chunk in ids.chunks(256) {
            let mut positions = Vec::new();
            for id in chunk {
                positions.push(evidence_pos(id)?.into());
            }
            items.extend(
                self.rows::<Evidence>(
                    key,
                    "e",
                    &format!(
                        "pos IN ({}) ORDER BY pos",
                        vec!["?"; positions.len()].join(",")
                    ),
                    positions,
                )
                .await?,
            );
        }
        Ok(items)
    }

    async fn blocks(
        &self,
        key: &str,
        start: usize,
        end: usize,
    ) -> ServiceResult<Vec<MinutesBlock>> {
        if start == end {
            return Ok(Vec::new());
        }
        let result = self
            .rows(
                key,
                "b",
                "pos>=? AND pos<? ORDER BY pos",
                vec![(start as i64).into(), (end as i64).into()],
            )
            .await?;
        if result.len() != end - start {
            return Err(failed("missing block"));
        }
        Ok(result)
    }
}
