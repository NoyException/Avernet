//! Native minutes. Pure model preparation/validation, short checkpoint transactions.
mod brief;
mod joins;
pub use joins::JoinService;
mod extract;
mod grounding;
mod recovery;
mod writer;

use async_trait::async_trait;
use bcs_service_api::types::minutes::{
    BOT_BRIEF_PROTOCOL, BotBrief, DocumentBlock, MINUTES_SOURCE_BYTES, MinutesCitation,
    MinutesDocument, MinutesRecovery, MinutesSource, MinutesSourcePage,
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
        return Err(MinutesFailure::ModelInvalid);
    }
    let text = raw.trim();
    let text = if text.starts_with("```") {
        let (opening, body) = text.split_once('\n').ok_or(MinutesFailure::ModelInvalid)?;
        if !matches!(opening.trim_end(), "```" | "```json") {
            return Err(MinutesFailure::ModelInvalid);
        }
        body.strip_suffix("```").ok_or(MinutesFailure::ModelInvalid)?
    } else {
        text
    };
    serde_json::from_str(text).map_err(|_| MinutesFailure::ModelInvalid)
}

fn storage<T>(r: ServiceResult<T>) -> WorkResult<T> {
    r.map_err(|_| MinutesFailure::Storage)
}

fn invalid_document() -> ServiceError {
    ServiceError::InternalError("Inconsistent minutes document".into())
}

fn finish_block(blocks: &mut [MinutesBlock]) {
    if let Some(last) = blocks.last_mut() {
        while !last.markdown.ends_with("\n\n") {
            last.markdown.push('\n');
        }
    }
}

fn freeze(p: &mut Progress, mut blocks: Vec<MinutesBlock>) -> MinutesDelta {
    finish_block(&mut blocks);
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

    async fn fixed_window(&self, job: &MinutesJob, limit: usize) -> WorkResult<Vec<MinutesBlock>> {
        let (key, p) = (&job.key, &job.progress);
        let mut fixed = storage(
            self.repo
                .blocks(key, p.fixed_count.saturating_sub(limit), p.fixed_count)
                .await,
        )?;
        // Recovery blocks are reader-facing only. Do not promote their text
        // or synthetic source references to read-only model evidence.
        // A missing original might have superseded earlier terms. Do not
        // treat the disconnected archive prefix as continuous context.
        if let Some(gap) = fixed.iter().rposition(|b| matches!(b.recovery, Some(MinutesRecovery::Source))) {
            fixed.drain(..=gap);
        }
        fixed.retain(|block| block.recovery.is_none());
        Ok(fixed)
    }

    async fn writer(&self, job: &MinutesJob, now: i64) -> WorkResult<MinutesWork> {
        let (key, p) = (&job.key, &job.progress);
        if recovery::exhausted(p, now) {
            let id = format!("E{}", p.written + 1);
            let items = storage(self.repo.evidence(key, &[id]).await)?;
            let [item] = items.as_slice() else { return Err(MinutesFailure::Storage) };
            return recovery::evidence(job, item);
        }
        let fixed = self.fixed_window(job, 64).await?;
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
        let limit = if p.model_failures == 0 { 2 } else { 1 };
        let updates: Vec<_> = (p.written + 1..=p.evidence_count.min(p.written + limit))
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
        if new.len() != updates.len() || !new.iter().zip(&updates).all(|(e, id)| e.evidence_id == *id) {
            return Err(MinutesFailure::Storage);
        }
        match writer::plan(p, &new, &fixed, &old) {
            Ok(prompt) => Ok(MinutesWork::Model(prompt)),
            // Only the writer's own bounded model budget permits the cited
            // evidence fallback. Hard job capacity and invariant failures must
            // not be rewritten as a successful document.
            Err(MinutesFailure::ModelCapacity) => recovery::evidence(job, &new[0]),
            Err(err) => Err(err),
        }
    }

    async fn extraction(
        &self,
        job: &MinutesJob,
        mut rows: Vec<MinutesSource>,
        hydrated: Option<&[MinutesSource]>,
        now: i64,
    ) -> WorkResult<MinutesWork> {
        let p = &job.progress;
        let human = recovery::human(job);
        let first = rows.first_mut().ok_or(MinutesFailure::Invalid)?;
        if first.deferred {
            if !human || !first.text.is_empty() {
                return Err(MinutesFailure::Storage);
            }
            let Some(page) = hydrated else { return Ok(MinutesWork::Hydrate) };
            let full = page.iter().find(|source| source.seq == first.seq)
                .filter(|source| {
                    source.event_id == first.event_id && source.speaker == first.speaker
                        && source.occurred_at == first.occurred_at && !source.deferred
                        && source.lane == first.lane && source.reference_readers == first.reference_readers
                        && source.text.len() > MINUTES_SOURCE_BYTES
                }).ok_or(MinutesFailure::Revoked)?;
            first.text.clone_from(&full.text);
            first.deferred = false;
        }
        if human && recovery::exhausted(p, now) {
            if recovery::can_repair(p, now) {
                let fixed = self.fixed_window(job, 32).await?;
                match recovery::repair(job, first, &fixed) {
                    Ok(prompt) => return Ok(MinutesWork::Model(prompt)),
                    Err(MinutesFailure::ModelCapacity) => {} // full original + tail cannot fit
                    Err(err) => return Err(err),
                }
            }
            return recovery::sources(job, &rows, now);
        }
        let mut history = storage(self.repo.references(&job.key, first).await)?;
        if human {
            history.retain(|source| source.seq > p.last_source_gap);
        }
        // Keep the first unselected position as a fence: the planner
        // must not interpret a retry slice as the end of the page.
        let limit = match p.model_failures {
            0 => 5,
            1 => 2,
            _ => 1,
        };
        let through = rows.get(limit).map_or(p.observed, |row| row.seq - 1);
        match extract::plan(&rows[..rows.len().min(limit)], &history, through) {
            Ok(prompt) => Ok(MinutesWork::Model(prompt)),
            Err(MinutesFailure::ModelCapacity) if human => recovery::sources(job, &rows, now),
            Err(err) => Err(err),
        }
    }

    async fn prepare_inner(
        &self,
        job: &MinutesJob,
        meta: &MinutesSourcePage,
        hydrated: Option<&[MinutesSource]>,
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
            return self.writer(job, now).await;
        }
        // Check the whole Bot source budget before the first model request.
        if p.observed < head && (cutoff.is_some() || p.observed == p.extracted) {
            return Ok(MinutesWork::Scan);
        }
        if p.extracted < p.observed {
            let rows = storage(self.repo.focus(&job.key, p.extracted).await)?;
            if rows.is_empty() {
                let mut next = job.clone();
                // Scans count physical positions, not visible events. Filtering,
                // deduplication or a repaired last event can leave an empty suffix.
                // Commit only this scanned interval, never an unscanned head.
                next.progress.extracted = p.observed;
                if cutoff.is_none() {
                    next.progress.rendered = p.observed;
                }
                return Ok(MinutesWork::Commit(next, MinutesDelta::default()));
            }
            return self.extraction(job, rows, hydrated, now).await;
        }
        let mut next = job.clone();
        next.progress.limited = meta.limited_coverage;
        let mut delta = MinutesDelta::default();
        if cutoff.is_some() {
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
        self.prepare_inner(job, meta, None, now).await
    }

    async fn prepare_with_sources(
        &self,
        job: &MinutesJob,
        meta: &MinutesSourcePage,
        sources: &[MinutesSource],
        now: i64,
    ) -> WorkResult<MinutesWork> {
        self.prepare_inner(job, meta, Some(sources), now).await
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
        // A lagging history read can temporarily return no physical progress.
        // Only that exact case is retryable; a malformed page is an invariant error.
        if page.after_seq == p.observed && through == p.observed && head > through && page.events.is_empty() {
            return Err(MinutesFailure::Transient);
        }
        if page.after_seq != p.observed
            || through <= p.observed
            || through > p.observed + 20
            || page.events.windows(2).any(|w| w[0].seq >= w[1].seq)
            || page.events.iter().any(|e| {
                e.seq <= p.observed
                    || e.seq > page.scanned_through_seq
                    || e.deferred
                    || e.speaker.is_empty()
                    || e.event_id.is_empty()
            })
        {
            return Err(MinutesFailure::Invalid);
        }
        let mut sources: Vec<_> = page
            .events
            .into_iter()
            .filter(|e| e.seq <= through)
            .collect();
        for source in &mut sources {
            p.visible_bytes = p.visible_bytes.saturating_add(source.text.len());
            if source.text.len() > MINUTES_SOURCE_BYTES {
                if !recovery::human(job) {
                    return Err(MinutesFailure::Capacity);
                }
                source.text = String::new();
                source.deferred = true;
            }
        }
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
                if recovery::human(job) && focus.iter().any(|s| {
                    recovery::needs_review(s) && !delta.evidence.iter().any(|e| {
                        e.sources.iter().any(|c| !c.context && c.event_id == s.event_id)
                    })
                }) {
                    return Err(MinutesFailure::ModelInvalid);
                }
                p.extracted = *through;
                p.evidence_count += delta.evidence.len();
                if job.owner.cutoff.is_none() && p.evidence_count == p.written {
                    p.rendered = *through;
                }
            }
            Stage::Write { updates, .. } => {
                let (fixed, tail) = writer::parse(text, &p.tail, prompt)?;
                delta = freeze(p, fixed);
                p.tail = tail;
                p.written += updates.len();
                if p.written == p.evidence_count {
                    p.rendered = p.extracted;
                }
            }
            Stage::Repair { source, .. } => {
                let (fixed, tail, evidence) = recovery::parse_repair(text, &p.tail, prompt)?;
                delta = freeze(p, fixed);
                p.tail = tail;
                p.evidence_count += 1;
                p.written += 1;
                p.extracted = source.seq;
                if p.written == p.evidence_count {
                    p.rendered = p.extracted;
                }
                delta.evidence.push(evidence);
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
        p.model_failures = 0;
        p.transport_failures = 0;
        job.due = job.due.max(now);
        self.repo.save(&job, delta, now).await
    }

    async fn fail(
        &self,
        mut job: MinutesJob,
        cause: MinutesFailure,
        now: i64,
    ) -> ServiceResult<()> {
        if !cause.is_fatal() && !self.active(&job, now).await? {
            return self.repo.release(&job).await;
        }
        job.due = STOP;
        let human = recovery::human(&job);
        let p = &mut job.progress;
        p.status = match cause {
            MinutesFailure::Fatal | MinutesFailure::Invalid | MinutesFailure::Storage => {
                return Err(ServiceError::InternalError("Unrecoverable minutes step failure".into()));
            }
            MinutesFailure::Paused => return self.repo.release(&job).await,
            MinutesFailure::ViewChanged(key) => {
                p.status = "expired".into();
                return self.repo.move_observation(&job, &key, now).await;
            }
            MinutesFailure::Revoked => "expired",
            MinutesFailure::Capacity | MinutesFailure::ModelCapacity => "blocked",
            MinutesFailure::Transient | MinutesFailure::ModelInvalid | MinutesFailure::ModelUnavailable => {
                let model_failure = human && cause != MinutesFailure::Transient;
                if model_failure {
                    recovery::model_failed(p, &cause, now);
                }
                job.due = if model_failure && recovery::exhausted(p, now) {
                    now // reauthorize before planning repair or committing a fallback
                } else {
                    now + (5000_i64 << p.failures.min(6)).min(300_000)
                };
                p.failures = p.failures.saturating_add(1);
                "retrying"
            }
        }
        .into();
        self.repo.save(&job, MinutesDelta::default(), now).await
    }

    async fn document(&self, key: &str, now: i64) -> ServiceResult<MinutesDocument> {
        let Some(job) = self.repo.load(key).await? else {
            return Ok(MinutesDocument {
                status: "not_started".into(),
                ..Default::default()
            });
        };
        let p = job.progress;
        if p.status == "expired" {
            return Ok(MinutesDocument {
                status: "expired".into(),
                ..Default::default()
            });
        }
        let fixed = self.repo.blocks(key, 0, p.fixed_count).await?;
        // Move the owned strings straight into the projection. Joining a second
        // Markdown body here would copy the entire archive on every reader poll.
        let blocks = fixed.into_iter().chain(p.tail).enumerate()
            .map(|(index, block)| DocumentBlock {
                recovery: block.recovery,
                markdown: block.markdown,
                fixed: index < p.fixed_count,
            })
            .collect();
        Ok(MinutesDocument {
            revision: p.revision,
            document_id: key.into(),
            blocks,
            limited_coverage: p.limited,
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
            Some(self.repo.blocks(key, block, block + 1).await?.pop().ok_or_else(invalid_document)?)
        } else {
            p.tail.get(block - p.fixed_count).cloned()
        };
        let Some(item) = item else { return Ok(None) };
        let evidence = self.repo.evidence(key, &item.evidence_ids).await?;
        if evidence.is_empty() || evidence.len() != item.evidence_ids.len() {
            return Err(invalid_document());
        }
        let mut rows: Vec<_> = evidence.into_iter().flat_map(|e| e.sources).collect();
        rows.sort_by_key(|r| (r.seq, r.context));
        rows.dedup_by_key(|r| r.seq);
        let seq: Vec<_> = rows.iter().map(|r| r.seq).collect();
        let originals = self.repo.originals(key, &seq).await?;
        if rows.is_empty() || originals.len() != rows.len() {
            return Err(invalid_document());
        }
        for (citation, source) in rows.iter_mut().zip(originals) {
            if citation.event_id != source.event_id
                || citation.seq != source.seq
                || citation.speaker != source.speaker
                || citation.occurred_at != source.occurred_at
                || citation.text.is_some()
            {
                return Err(invalid_document());
            }
            if source.deferred {
                // Only primary human citations can be re-read by the Session
                // facade; one table may legitimately cite several originals.
                if citation.context || !source.text.is_empty() || job.owner.cutoff.is_some() {
                    return Err(invalid_document());
                }
            } else {
                citation.text = Some(source.text);
            }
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
        let cutoff_seq = job.owner.cutoff.ok_or_else(invalid_document)?;
        Ok(Some(job.progress.brief.unwrap_or_else(|| BotBrief {
            bot_id: job.owner.actor,
            cutoff_seq,
            status: job.progress.status,
            protocol: BOT_BRIEF_PROTOCOL.into(),
            ..Default::default()
        })))
    }
}

#[cfg(test)]
mod tests;
