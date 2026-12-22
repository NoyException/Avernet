use super::*;
use bcs_service_api::types::minutes::{MinutesCitation, MinutesSource};
use serde_json::Value;
use super::grounding::supported;

const SYSTEM: &str = include_str!("extract_source_complete.txt");
pub(super) fn message(m: &MinutesSource) -> Value {
    let event_description = m.activity.as_ref().map(|a| match a.event.as_str() {
        "output" => "节点产出（不等于验收通过）",
        "input_request" => "待人类确认",
        "input_response" => "人类回复",
        "published" => "公开发布",
        _ => "其他事件",
    });
    json!({"event_description":event_description, "speaker_name":m.speaker_name, "event_id":m.event_id, "speaker":m.speaker, "seq":m.seq, "text":m.text,
        "occurred_at":m.occurred_at, "activity":m.activity})
}

fn input(focus: &[MinutesSource], history: &[MinutesSource]) -> String {
    json!({"NEW":focus.iter().map(message).collect::<Vec<_>>(),
        "HISTORY":history.iter().map(message).collect::<Vec<_>>()})
    .to_string()
}

fn chunked(text: &str, limit: usize) -> String {
    if text.len() <= limit {
        return text.to_owned();
    }
    // Keep several bounded, labelled slices rather than only head/tail. This
    // is still an excerpt (not proof of completeness), but gives the model a
    // chance to see a middle row of a long report without exceeding MAX.
    let chunks = 6usize;
    let label = |i: usize| {
        if i == 0 {
            format!("【原文分片 {}/{}】\n", i + 1, chunks)
        } else {
            format!("\n【原文分片 {}/{}】\n", i + 1, chunks)
        }
    };
    let labels = (0..chunks).map(|i| label(i).len()).sum::<usize>();
    let each = limit.saturating_sub(labels) / chunks;
    if each < 4 {
        return text[..text.floor_char_boundary(limit)].to_owned();
    }
    let mut out = String::new();
    for i in 0..chunks {
        let (start, end) = if i == 0 {
            (0, text.floor_char_boundary(each.min(text.len())))
        } else if i + 1 == chunks {
            (text.ceil_char_boundary(text.len() - each), text.len())
        } else {
            let start = text.floor_char_boundary(text.len().saturating_mul(i) / chunks);
            let end = text.floor_char_boundary(start.saturating_add(each).min(text.len()));
            (start, end)
        };
        out.push_str(&label(i));
        out.push_str(&text[start..end]);
    }
    out
}

fn pack(candidates: &[&MinutesSource], mut budget: usize) -> Vec<MinutesSource> {
    let mut kept = Vec::new();
    for source in candidates {
        let min = source.text.len().min(1024);
        if budget >= min {
            kept.push((*source, min));
            budget -= min;
        }
    }
    while budget > 0 {
        let pending = kept.iter().filter(|(s, n)| s.text.len() > *n).count();
        if pending == 0 {
            break;
        }
        let share = (budget / pending).max(1);
        for (source, size) in &mut kept {
            let added = share.min(budget).min(source.text.len() - *size);
            budget -= added;
            *size += added;
        }
    }
    kept.sort_by_key(|(s, _)| s.seq);
    kept.into_iter()
        .map(|(source, size)| {
            let mut row = source.clone();
            if row.text.len() > size {
                row.text = chunked(&row.text, size);
            }
            row
        })
        .collect()
}

pub(super) fn plan(
    rows: &[MinutesSource],
    candidates: &[MinutesSource],
    observed: i64,
) -> WorkResult<MinutesPrompt> {
    let first = rows.first().ok_or(MinutesFailure::Invalid)?;
    let mut focus = Vec::new();
    let mut bytes: usize = 0;
    for row in rows.iter().take(5) {
        if row.deferred || row.lane != first.lane
            || row.reference_readers != first.reference_readers
        {
            break;
        }
        let mut candidate = row.clone();
        if candidate.text.len() > 49152 {
            candidate.text = chunked(&candidate.text, 49152);
        }
        let next_bytes = bytes.saturating_add(candidate.text.len());
        focus.push(candidate);
        if next_bytes > 49152 || size(SYSTEM, &input(&focus, &[])) > MAX - 1024 {
            focus.pop();
            break;
        }
        bytes = next_bytes;
    }
    if focus.is_empty() {
        return Err(MinutesFailure::ModelCapacity);
    }
    let n = focus.len();
    let through = rows.get(n).map_or(observed, |m| m.seq - 1);
    let mut safe: Vec<_> = candidates
        .iter()
        .filter(|s| {
            !s.deferred && s.seq < first.seq
                && if first.reference_readers.is_empty() {
                    first.lane == s.lane
                } else {
                    first
                        .reference_readers
                        .iter()
                        .all(|r| s.reference_readers.contains(r))
                }
        })
        .collect();
    safe.sort_by_key(|s| std::cmp::Reverse(s.seq));
    safe.dedup_by_key(|s| s.seq);
    let mut selected: Vec<_> = safe
        .iter()
        .copied()
        .filter(|s| s.lane == first.lane)
        .take(5)
        .collect();
    for s in safe.iter().take(10) {
        if !selected.iter().any(|v| v.seq == s.seq) {
            selected.push(*s);
        }
    }
    let mut budget = 32768;
    loop {
        let history = pack(&selected, budget);
        let user = input(&focus, &history);
        let length = size(SYSTEM, &user);
        if length <= MAX {
            return Ok(MinutesPrompt {
                system: SYSTEM,
                user,
                stage: Stage::Extract {
                    focus,
                    history,
                    through,
                },
            });
        }
        if budget == 0 {
            return Err(MinutesFailure::ModelCapacity);
        }
        budget = budget.saturating_sub((length - MAX).max(1024));
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reply {
    evidences: Vec<Claim>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Claim {
    statement: String,
    statement_type: String,
    detail: Value,
    source_event_ids: Vec<String>,
}

pub(super) fn claim_text(claim: &Claim) -> String {
    let mut text = claim.statement.clone();
    if let Some(detail) = claim.detail.as_str() {
        text.push(' ');
        text.push_str(detail);
    }
    text
}

impl Claim {
    // Both Extract and Repair bind model IDs to server-owned citations. A
    // history-only claim has no new event and cannot advance the draft.
    pub(super) fn bind(self, sources: Vec<MinutesCitation>) -> WorkResult<Option<Evidence>> {
        let ids = &self.source_event_ids;
        let detail = match self.detail {
            Value::Null => None,
            Value::String(s) if s.chars().count() <= 4000 => Some(s),
            _ => return Err(MinutesFailure::ModelInvalid),
        };
        if !unique(ids)
            || self.statement.trim().is_empty()
            || self.statement.chars().count() > 500
            || !matches!(
                self.statement_type.as_str(),
                "judgment" | "state" | "proposal" | "decision_constraint"
            )
        {
            return Err(MinutesFailure::ModelInvalid);
        }
        if ids.len() != sources.len() || sources.iter().any(|s| !ids.contains(&s.event_id)) {
            return Err(MinutesFailure::ModelInvalid);
        }
        let Some(seq) = sources.iter().filter(|s| !s.context).map(|s| s.seq).max() else {
            return Ok(None);
        };
        Ok(Some(Evidence {
            evidence_id: String::new(), statement: self.statement, statement_type: self.statement_type,
            detail, source_seq: seq, sources, context_event_ids: vec![],
        }))
    }
}

pub(super) fn citation(s: &MinutesSource, context: bool) -> MinutesCitation {
    MinutesCitation {
        text: None,
        event_id: s.event_id.clone(),
        speaker: s.speaker.clone(),
        speaker_name: s.speaker_name.clone(),
        occurred_at: s.occurred_at,
        seq: s.seq,
        activity: s.activity.clone(),
        context,
    }
}

pub(super) fn parse(
    text: &str,
    focus: &[MinutesSource],
    history: &[MinutesSource],
    offset: usize,
) -> WorkResult<Vec<Evidence>> {
    let first = focus.first().ok_or(MinutesFailure::Invalid)?;
    let reply: Reply = decode(text)?;
    let mut output = Vec::new();
    let mut discarded = 0;
    for item in reply.evidences {
        let ids = &item.source_event_ids;
        let raw_sources: Vec<_> = history
            .iter()
            .chain(focus)
            .filter(|s| ids.contains(&s.event_id))
            .collect();
        if ids.len() == raw_sources.len()
            && !supported(
                &claim_text(&item),
                &raw_sources.iter().map(|s| s.text.as_str()).collect::<Vec<_>>().join("\n"),
            )
        {
            return Err(MinutesFailure::ModelInvalid);
        }
        let sources: Vec<_> = raw_sources
            .iter()
            .map(|s| citation(s, s.seq < first.seq))
            .collect();
        if let Some(mut evidence) = item.bind(sources)? {
            evidence.context_event_ids = history.iter().map(|s| s.event_id.clone()).collect();
            output.push(evidence);
        } else {
            discarded += 1;
        }
    }
    if discarded > 0 {
        tracing::warn!(discarded, "minutes_history_only_discarded");
    }
    output.sort_by_key(|e| e.source_seq);
    for (i, e) in output.iter_mut().enumerate() {
        e.evidence_id = format!("E{}", offset + i + 1);
    }
    Ok(output)
}

#[cfg(test)]
#[test]
fn excerpts_respect_byte_budget_at_mixed_utf8_boundaries() {
    let text = "中a🌲文".repeat(200);
    for limit in 0..=1024 {
        assert!(chunked(&text, limit).len() <= limit, "limit={limit}");
    }
}
