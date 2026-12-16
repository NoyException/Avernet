use super::*;
use std::collections::{BTreeMap, HashSet};
use tokio::sync::Mutex;

#[derive(Default)]
pub struct MemoryMinutesRepo(Mutex<BTreeMap<String, Row>>);

struct Row {
    job: MinutesJob,
    lease: i64,
    identities: HashSet<String>,
    data: MinutesDelta,
}

fn renew(map: &mut BTreeMap<String, Row>, job: &MinutesJob, now: i64) {
    let row = map.entry(job.key.clone()).or_insert_with(|| Row {
        job: job.clone(),
        lease: 0,
        identities: HashSet::new(),
        data: MinutesDelta::default(),
    });
    if job.owner.cutoff.is_some() && job.owner.join.is_none()
        && row.job.owner == job.owner && row.lease <= now
    {
        match row.job.progress.status.as_str() {
            "expired" => {
                let generation = row.job.generation + 1;
                row.job = job.clone();
                row.job.generation = generation;
                row.lease = 0;
                row.identities.clear();
                row.data = MinutesDelta::default();
            }
            "blocked" => {
                row.job.progress.status = "pending".into();
                row.job.due = now;
            }
            _ => {}
        }
    }
    if row.job.until <= now || (row.job.due == i64::MAX && row.job.until != i64::MAX) {
        row.job.due = now;
    }
    row.job.until = row.job.until.max(job.until);
}

#[async_trait]
impl MinutesRepoPort for MemoryMinutesRepo {
    async fn renew(&self, job: &MinutesJob, now: i64) -> ServiceResult<()> {
        let mut map = self.0.lock().await;
        renew(&mut map, job, now);
        Ok(())
    }

    async fn move_observation(&self, retired: &MinutesJob, new_key: &str, now: i64) -> ServiceResult<()> {
        let mut target = new_view(retired, new_key, now)?;
        let mut map = self.0.lock().await;
        let old = map.get_mut(&retired.key).ok_or_else(conflict)?;
        if old.job.generation != retired.generation || old.lease <= now
            || old.job.owner != retired.owner || old.job.until <= now
        {
            return Err(conflict());
        }
        target.until = old.job.until;
        old.job.progress = retired.progress.clone();
        old.job.due = retired.due;
        old.job.generation += 1;
        old.lease = 0;
        renew(&mut map, &target, now);
        Ok(())
    }

    async fn claim(&self, now: i64, lease_until: i64) -> ServiceResult<Option<MinutesJob>> {
        let mut map = self.0.lock().await;
        Ok(map
            .values_mut()
            .filter(|r| r.job.due <= now && r.lease <= now && r.job.until > now)
            .min_by_key(|r| r.job.due)
            .map(|r| {
                r.lease = lease_until;
                r.job.generation += 1;
                r.job.clone()
            }))
    }

    async fn load(&self, key: &str) -> ServiceResult<Option<MinutesJob>> {
        Ok(self.0.lock().await.get(key).map(|r| r.job.clone()))
    }

    async fn release(&self, job: &MinutesJob) -> ServiceResult<()> {
        if let Some(row) = self.0.lock().await.get_mut(&job.key) {
            if row.job.generation == job.generation {
                row.lease = 0;
                row.job.generation += 1;
            }
        }
        Ok(())
    }

    async fn save(&self, job: &MinutesJob, delta: MinutesDelta, now: i64) -> ServiceResult<()> {
        let mut map = self.0.lock().await;
        let r = map.get_mut(&job.key).ok_or_else(conflict)?;
        if r.lease <= now
            || r.job.until <= now
            || r.job.generation != job.generation
            || r.data.fixed.len() + delta.fixed.len() != job.progress.fixed_count
            || delta
                .evidence
                .iter()
                .enumerate()
                .any(|(i, e)| e.evidence_id != format!("E{}", r.data.evidence.len() + i + 1))
        {
            return Err(conflict());
        }
        r.lease = 0;
        r.job.generation += 1;
        r.job.due = job.due;
        r.job.progress = job.progress.clone();
        for s in delta.sources {
            if r.identities.insert(identity(&s)) {
                r.data.sources.push(s);
            }
        }
        r.data.evidence.extend(delta.evidence);
        r.data.fixed.extend(delta.fixed);
        Ok(())
    }

    async fn originals(&self, key: &str, seq: &[i64]) -> ServiceResult<Vec<MinutesSource>> {
        let map = self.0.lock().await;
        Ok(map
            .get(key)
            .ok_or_else(conflict)?
            .data
            .sources
            .iter()
            .filter(|s| seq.contains(&s.seq))
            .cloned()
            .collect())
    }

    async fn focus(&self, key: &str, after: i64) -> ServiceResult<Vec<MinutesSource>> {
        let map = self.0.lock().await;
        let rows = &map.get(key).ok_or_else(conflict)?.data.sources;
        Ok(rows
            .iter()
            .filter(|s| s.seq > after)
            .take(6)
            .cloned()
            .collect())
    }

    async fn references(
        &self,
        key: &str,
        first: &MinutesSource,
    ) -> ServiceResult<Vec<MinutesSource>> {
        let map = self.0.lock().await;
        let rows = &map.get(key).ok_or_else(conflict)?.data.sources;
        let safe = rows.iter().rev().filter(|s| {
            s.seq < first.seq
                && if first.reference_readers.is_empty() {
                    s.lane == first.lane
                } else {
                    first
                        .reference_readers
                        .iter()
                        .all(|id| s.reference_readers.contains(id))
                }
        });
        Ok(safe
            .clone()
            .take(10)
            .chain(safe.filter(|s| s.lane == first.lane).take(5))
            .cloned()
            .collect())
    }

    async fn evidence(&self, key: &str, ids: &[String]) -> ServiceResult<Vec<Evidence>> {
        let map = self.0.lock().await;
        let rows = &map.get(key).ok_or_else(conflict)?.data.evidence;
        ids.iter()
            .map(|id| {
                rows.get(evidence_pos(id)? as usize - 1)
                    .cloned()
                    .ok_or_else(conflict)
            })
            .collect()
    }

    async fn blocks(
        &self,
        key: &str,
        start: usize,
        end: usize,
    ) -> ServiceResult<Vec<MinutesBlock>> {
        let map = self.0.lock().await;
        Ok(map
            .get(key)
            .ok_or_else(conflict)?
            .data
            .fixed
            .get(start..end)
            .ok_or_else(conflict)?
            .to_vec())
    }
}
