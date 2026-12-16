//! Native minutes. Pure model preparation/validation, short checkpoint transactions.
mod brief;
mod joins;
pub use joins::JoinService;
mod extract;
mod writer;

use async_trait::async_trait;
use bcs_service_api::types::minutes::{
    BOT_BRIEF_PROTOCOL, BotBrief, DocumentBlock, MinutesCitation, MinutesSourcePage, SessionMinutes,
};
use bcs_service_api::{
    ServiceError, ServiceResult, core::minutes::*, port::repo::minutes::MinutesRepoPort,
};
use serde::Deserialize;
use serde_json::json;
use std::sync::Arc;

const MAX: usize = 98304;
const STOP: i64 = i64::MAX;
pub struct MinutesEngine {
    repo: Arc<dyn MinutesRepoPort>,
}

fn body(blocks: &[MinutesBlock]) -> String {
    blocks.iter().map(|b| b.markdown.as_str()).collect()
}

fn unique(ids: &[String]) -> bool {
    !ids.is_empty() && ids.iter().collect::<std::collections::HashSet<_>>().len() == ids.len()
}

fn size(system: &str, user: &str) -> usize {
    json!([{"role":"system","content":system},{"role":"user","content":user}])
        .to_string()
        .len()
}

fn decode<T: serde::de::DeserializeOwned>(raw: &str) -> WorkResult<T> {
    if raw.len() > MAX {
        return Err(MinutesFailure::Invalid);
    }
    let mut text = raw.trim();
    if text.starts_with("```") {
        text = text
            .split_once('\n')
            .ok_or(MinutesFailure::Invalid)?
            .1
            .trim();
        text = text.strip_suffix("```").unwrap_or(text);
    }
    serde_json::from_str(text).map_err(|_| MinutesFailure::Invalid)
}

fn storage<T>(r: ServiceResult<T>) -> WorkResult<T> {
    r.map_err(|_| MinutesFailure::Storage)
}

fn freeze(p: &mut Progress, mut blocks: Vec<MinutesBlock>) -> MinutesDelta {
    if let Some(last) = blocks.last_mut() {
        while !last.markdown.ends_with("\n\n") {
            last.markdown.push('\n');
        }
    }
    p.fixed_count += blocks.len();
    p.fixed_bytes += blocks.iter().map(|b| b.markdown.len()).sum::<usize>();
    MinutesDelta {
        fixed: blocks,
        ..Default::default()
    }
}

impl MinutesEngine {
    pub fn new(repo: Arc<dyn MinutesRepoPort>) -> Self {
        Self { repo }
    }

    async fn active(&self, job: &MinutesJob, now: i64) -> ServiceResult<bool> {
        if now < job.until {
            return Ok(true);
        }
        // Renewal extends the stored deadline without replacing the claim.
        Ok(self.repo.load(&job.key).await?
            .is_some_and(|current| current.generation == job.generation && current.until > now))
    }

    async fn writer(&self, key: &str, p: &Progress) -> WorkResult<MinutesPrompt> {
        let fixed = storage(
            self.repo
                .blocks(key, p.fixed_count.saturating_sub(64), p.fixed_count)
                .await,
        )?;
        let mut needed = writer::ids(&p.tail);
        let mut archive_bytes = 0;
        for b in fixed.iter().rev() {
            archive_bytes += b.markdown.len();
            if archive_bytes > 32768 {
                break;
            }
            for id in &b.evidence_ids {
                if !needed.contains(id) {
                    needed.push(id.clone());
                }
            }
        }
        let updates: Vec<_> = (p.written + 1..=p.evidence_count.min(p.written + 2))
            .map(|i| format!("E{i}"))
            .collect();
        let mut all = updates.clone();
        all.extend(needed);
        let evidence = storage(self.repo.evidence(key, &all).await)?;
        if all.len() != evidence.len() {
            return Err(MinutesFailure::Storage);
        }
        // Repositories may preserve request order or order each SQL batch
        // independently. E1..En encode extraction position, even across batches.
        let mut ordered = std::collections::BTreeMap::new();
        for item in evidence {
            let pos = item.evidence_id.strip_prefix('E')
                .and_then(|n| n.parse::<usize>().ok())
                .ok_or(MinutesFailure::Storage)?;
            if ordered.insert(pos, item).is_some() {
                return Err(MinutesFailure::Storage);
            }
        }
        let (new, old): (Vec<_>, Vec<_>) = ordered
            .into_values()
            .partition(|e| updates.contains(&e.evidence_id));
        writer::plan(p, &new, &fixed, &old)
    }
}

#[async_trait]
impl MinutesCoreService for MinutesEngine {
    async fn schedule(&self, key: &str, owner: MinutesOwner, now: i64) -> ServiceResult<()> {
        let until = if owner.cutoff.is_some() {
            STOP
        } else {
            now + OBSERVATION_MS
        };
        let job = MinutesJob {
            owner,
            key: key.into(),
            generation: 0,
            until,
            due: now,
            progress: Progress {
                status: "pending".into(),
                ..Default::default()
            },
        };
        self.repo.renew(&job, now).await
    }

    async fn claim(&self, now: i64) -> ServiceResult<Option<MinutesJob>> {
        self.repo.claim(now, now + 180_000).await
    }

    async fn check_observation(&self, job: &MinutesJob, now: i64) -> WorkResult<()> {
        if storage(self.active(job, now).await)? {
            Ok(())
        } else {
            Err(MinutesFailure::Paused)
        }
    }

    async fn prepare(
        &self,
        job: &MinutesJob,
        meta: &MinutesSourcePage,
        now: i64,
    ) -> WorkResult<MinutesWork> {
        self.check_observation(job, now).await?;
        let p = &job.progress;
        let cutoff = job.owner.cutoff;
        let head = cutoff.unwrap_or(meta.head_seq);
        if job.owner.policy != meta.view_key
            || meta.session_id != job.owner.session
            || head > meta.head_seq
            || p.observed > head
        {
            return Err(MinutesFailure::Revoked);
        }
        if let Some(result) = &p.brief {
            if job.owner.join.is_some() && !result.matters.is_empty() {
                return Ok(MinutesWork::Deliver(result.clone()));
            }
            return Err(MinutesFailure::Revoked);
        }
        if cutoff.is_none() && p.written < p.evidence_count {
            return Ok(MinutesWork::Model(self.writer(&job.key, p).await?));
        }
        // Check the whole Bot source budget before the first model request.
        if p.observed < head && (cutoff.is_some() || p.observed == p.extracted) {
            return Ok(MinutesWork::Scan);
        }
        let mut next = job.clone();
        next.progress.limited = meta.limited_coverage;
        let mut delta = MinutesDelta::default();
        if p.extracted < p.observed {
            let rows = storage(self.repo.focus(&job.key, p.extracted).await)?;
            if let Some(first) = rows.first() {
                let history = storage(self.repo.references(&job.key, first).await)?;
                return Ok(MinutesWork::Model(extract::plan(
                    &rows, &history, p.observed,
                )?));
            }
            next.progress.extracted = p.observed;
            if cutoff.is_none() {
                next.progress.rendered = p.observed;
            }
        } else if cutoff.is_some() {
            if p.evidence_count > MAX / 32 {
                return Err(MinutesFailure::Capacity);
            }
            if p.evidence_count > 0 {
                let ids: Vec<_> = (1..=p.evidence_count).map(|i| format!("E{i}")).collect();
                let items = storage(self.repo.evidence(&job.key, &ids).await)?;
                if items.len() != ids.len() {
                    return Err(MinutesFailure::Storage);
                }
                return Ok(MinutesWork::Model(brief::plan(&job.owner, items)?));
            }
            next.progress.brief = Some(brief::parse(&job.owner, r#"{"matters":[]}"#, &[])?);
            next.progress.rendered = head;
            next.progress.status = "ready".into();
            next.due = STOP;
        } else {
            next.due = now + 3000;
            if meta.completed {
                let tail = std::mem::take(&mut next.progress.tail);
                delta = freeze(&mut next.progress, tail);
                next.progress.status = "complete".into();
                next.due = now + 30000;
            } else {
                next.progress.status = "observing".into();
            }
        }
        Ok(MinutesWork::Commit(next, delta))
    }

    fn ingest(
        &self,
        job: &MinutesJob,
        page: MinutesSourcePage,
    ) -> WorkResult<(MinutesJob, MinutesDelta)> {
        let mut next = job.clone();
        let p = &mut next.progress;
        let head = job.owner.cutoff.unwrap_or(page.head_seq);
        let through = page.scanned_through_seq.min(head);
        if job.owner.policy != page.view_key
            || page.session_id != job.owner.session
            || page.head_seq < head
        {
            return Err(MinutesFailure::Revoked);
        }
        if page.after_seq != p.observed
            || through <= p.observed
            || through > p.observed + 20
            || page.events.windows(2).any(|w| w[0].seq >= w[1].seq)
            || page.events.iter().any(|e| {
                e.seq <= p.observed
                    || e.seq > page.scanned_through_seq
                    || e.speaker.is_empty()
                    || e.event_id.is_empty()
            })
        {
            return Err(MinutesFailure::Invalid);
        }
        let sources: Vec<_> = page
            .events
            .into_iter()
            .filter(|e| e.seq <= through)
            .collect();
        if sources.iter().any(|s| s.text.len() > 32768) {
            return Err(MinutesFailure::Capacity);
        }
        p.visible_bytes += sources.iter().map(|e| e.text.len()).sum::<usize>();
        if job.owner.cutoff.is_some() && (head > 2000 || p.visible_bytes > 524288) {
            return Err(MinutesFailure::Capacity);
        }
        p.observed = through;
        p.limited = page.limited_coverage;
        p.status = "pending".into();
        Ok((
            next,
            MinutesDelta {
                sources,
                ..Default::default()
            },
        ))
    }

    fn parse(
        &self,
        job: &MinutesJob,
        prompt: &MinutesPrompt,
        text: &str,
    ) -> WorkResult<(MinutesJob, MinutesDelta)> {
        let mut next = job.clone();
        let p = &mut next.progress;
        p.status = "pending".into();
        let mut delta = MinutesDelta::default();
        match &prompt.stage {
            Stage::Extract {
                focus,
                history,
                through,
            } => {
                delta.evidence = extract::parse(text, focus, history, p.evidence_count)?;
                p.extracted = *through;
                p.evidence_count += delta.evidence.len();
                if job.owner.cutoff.is_none() && p.evidence_count == p.written {
                    p.rendered = *through;
                }
            }
            Stage::Write {
                updates,
                allowed,
                candidates,
            } => {
                let (fixed, tail) = writer::parse(text, updates, allowed, &p.tail, candidates)?;
                delta = freeze(p, fixed);
                p.tail = tail;
                p.written += updates.len();
                if p.written == p.evidence_count {
                    p.rendered = p.extracted;
                }
            }
            Stage::Handover { evidence } => {
                let result = brief::parse(&job.owner, text, evidence)?;
                if job.owner.join.is_none() || result.matters.is_empty() {
                    next.due = STOP;
                }
                p.status = "ready".into();
                p.brief = Some(result);
                p.rendered = p.extracted;
            }
        }
        Ok((next, delta))
    }

    async fn commit(
        &self,
        mut job: MinutesJob,
        delta: MinutesDelta,
        now: i64,
    ) -> ServiceResult<()> {
        let p = &mut job.progress;
        if p.rendered > p.extracted || p.extracted > p.observed || p.written > p.evidence_count {
            return Err(ServiceError::InternalError(
                "Invalid minutes checkpoint".into(),
            ));
        }
        if !delta.fixed.is_empty() || p.status == "pending" || p.status == "ready" {
            p.revision += 1;
        }
        p.failures = 0;
        job.due = job.due.max(now);
        self.repo.save(&job, delta, now).await
    }

    async fn fail(
        &self,
        mut job: MinutesJob,
        cause: MinutesFailure,
        now: i64,
    ) -> ServiceResult<()> {
        if cause == MinutesFailure::Paused || !self.active(&job, now).await? {
            return self.repo.release(&job).await;
        }
        job.due = STOP;
        if let MinutesFailure::ViewChanged(key) = cause {
            job.progress.status = "expired".into();
            return self.repo.move_observation(&job, &key, now).await;
        }
        let p = &mut job.progress;
        p.status = match cause {
            MinutesFailure::Revoked => "expired",
            MinutesFailure::Capacity => "blocked",
            _ => {
                job.due = now + (5000_i64 << p.failures.min(6)).min(300_000);
                p.failures = p.failures.saturating_add(1);
                "retrying"
            }
        }
        .into();
        self.repo.save(&job, MinutesDelta::default(), now).await
    }

    async fn document(&self, key: &str, now: i64) -> ServiceResult<SessionMinutes> {
        let Some(job) = self.repo.load(key).await? else {
            return Ok(SessionMinutes {
                status: "not_started".into(),
                ..Default::default()
            });
        };
        let p = job.progress;
        if p.status == "expired" {
            return Ok(SessionMinutes {
                status: "expired".into(),
                ..Default::default()
            });
        }
        let fixed = self.repo.blocks(key, 0, p.fixed_count).await?;
        let blocks = fixed
            .iter()
            .chain(&p.tail)
            .enumerate()
            .map(|(i, b)| DocumentBlock {
                markdown: b.markdown.clone(),
                fixed: i < p.fixed_count,
            })
            .collect();
        Ok(SessionMinutes {
            revision: p.revision,
            document_id: key.into(),
            blocks,
            limited_coverage: p.limited,
            observed_through_seq: p.observed,
            extracted_through_seq: p.extracted,
            rendered_through_seq: p.rendered,
            fixed_markdown: body(&fixed),
            editable_markdown: body(&p.tail),
            evidence_count: p.evidence_count,
            status: if job.until <= now && p.status != "complete" {
                "paused".into()
            } else {
                p.status
            },
        })
    }

    async fn citations(
        &self,
        key: &str,
        revision: u64,
        block: usize,
    ) -> ServiceResult<Option<Vec<MinutesCitation>>> {
        let Some(job) = self.repo.load(key).await? else {
            return Ok(None);
        };
        let p = job.progress;
        if p.status == "expired" || p.revision != revision {
            return Ok(None);
        }
        let item = if block < p.fixed_count {
            self.repo.blocks(key, block, block + 1).await?.pop()
        } else {
            p.tail.get(block - p.fixed_count).cloned()
        };
        let Some(item) = item else { return Ok(None) };
        let evidence = self.repo.evidence(key, &item.evidence_ids).await?;
        if evidence.len() != item.evidence_ids.len() {
            return Ok(None);
        }
        let mut rows: Vec<_> = evidence.into_iter().flat_map(|e| e.sources).collect();
        rows.sort_by_key(|r| (r.seq, r.context));
        rows.dedup_by_key(|r| r.seq);
        let seq: Vec<_> = rows.iter().map(|r| r.seq).collect();
        let originals = self.repo.originals(key, &seq).await?;
        if originals.len() != rows.len() {
            return Ok(None);
        }
        for (citation, source) in rows.iter_mut().zip(originals) {
            if citation.event_id != source.event_id
                || citation.seq != source.seq
                || citation.speaker != source.speaker
            {
                return Ok(None);
            }
            citation.text = Some(source.text);
        }
        if self
            .repo
            .load(key)
            .await?
            .is_none_or(|j| j.progress.status == "expired" || j.progress.revision != revision)
        {
            return Ok(None);
        }
        Ok(Some(rows))
    }

    async fn brief(&self, key: &str) -> ServiceResult<Option<BotBrief>> {
        let Some(job) = self.repo.load(key).await? else {
            return Ok(None);
        };
        if job.progress.status == "expired" {
            return Ok(None);
        }
        Ok(Some(job.progress.brief.unwrap_or_else(|| BotBrief {
            bot_id: job.owner.actor,
            cutoff_seq: job.owner.cutoff.unwrap_or_default(),
            status: job.progress.status,
            protocol: BOT_BRIEF_PROTOCOL.into(),
            ..Default::default()
        })))
    }
}

#[cfg(test)]
mod tests;
