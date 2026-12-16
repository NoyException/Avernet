use super::*;
use bcs_service_api::types::minutes::{MinutesCitation, MinutesSource};
use serde_json::Value;

const SYSTEM: &str = include_str!("extract_source_complete.txt");
const OMISSION: &str = "\n……【因参考窗口预算限制，此处省略原文中段】……\n";

fn message(m: &MinutesSource) -> Value {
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
            let text = &source.text;
            if text.len() > size {
                let n = size - OMISSION.len();
                let head = text.floor_char_boundary(n / 2);
                let tail = text.ceil_char_boundary(text.len() - (n - n / 2));
                row.text = format!("{}{OMISSION}{}", &text[..head], &text[tail..]);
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
    let mut n = 0;
    let mut bytes = 0;
    for row in rows.iter().take(5) {
        bytes += row.text.len();
        if row.lane != first.lane
            || row.reference_readers != first.reference_readers
            || bytes > 49152
            || size(SYSTEM, &input(&rows[..=n], &[])) > MAX - 1024
        {
            break;
        }
        n += 1;
    }
    if n == 0 {
        return Err(MinutesFailure::Capacity);
    }
    let focus = rows[..n].to_vec();
    let through = rows.get(n).map_or(observed, |m| m.seq - 1);
    let mut safe: Vec<_> = candidates
        .iter()
        .filter(|s| {
            s.seq < first.seq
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
            return Err(MinutesFailure::Capacity);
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
struct Claim {
    statement: String,
    statement_type: String,
    detail: Value,
    source_event_ids: Vec<String>,
}

pub(super) fn parse(
    text: &str,
    focus: &[MinutesSource],
    history: &[MinutesSource],
    offset: usize,
) -> WorkResult<Vec<Evidence>> {
    let reply: Reply = decode(text)?;
    let mut output = Vec::new();
    let mut discarded = 0;
    for item in reply.evidences {
        let ids = &item.source_event_ids;
        let detail = match item.detail {
            Value::Null => None,
            Value::String(s) if s.chars().count() <= 4000 => Some(s),
            _ => return Err(MinutesFailure::Invalid),
        };
        if !unique(ids)
            || item.statement.trim().is_empty()
            || item.statement.chars().count() > 500
            || !matches!(
                item.statement_type.as_str(),
                "judgment" | "state" | "proposal" | "decision_constraint"
            )
        {
            return Err(MinutesFailure::Invalid);
        }
        let sources: Vec<_> = history
            .iter()
            .chain(focus)
            .filter(|s| ids.contains(&s.event_id))
            .map(|s| MinutesCitation {
                text: None,
                event_id: s.event_id.clone(),
                speaker: s.speaker.clone(),
                speaker_name: s.speaker_name.clone(),
                occurred_at: s.occurred_at,
                seq: s.seq,
                activity: s.activity.clone(),
                context: s.seq < focus[0].seq,
            })
            .collect();
        if ids.len() != sources.len() {
            return Err(MinutesFailure::Invalid);
        }
        let Some(seq) = sources.iter().filter(|s| !s.context).map(|s| s.seq).max() else {
            discarded += 1;
            continue;
        };
        output.push(Evidence {
            evidence_id: String::new(),
            statement: item.statement,
            statement_type: item.statement_type,
            detail,
            source_seq: seq,
            sources,
            context_event_ids: history.iter().map(|s| s.event_id.clone()).collect(),
        });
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
