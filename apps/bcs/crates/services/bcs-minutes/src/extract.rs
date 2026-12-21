use super::*;
use bcs_service_api::types::minutes::{MinutesCitation, MinutesSource};
use serde_json::Value;
use std::collections::BTreeSet;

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

fn normalize_number(raw: &str) -> String {
    let raw = raw.replace(',', "");
    let (whole, fraction) = raw.split_once('.').unwrap_or((&raw, ""));
    let whole = whole.trim_start_matches('0');
    let whole = if whole.is_empty() { "0" } else { whole };
    let fraction = fraction.trim_end_matches('0');
    if fraction.is_empty() {
        whole.to_owned()
    } else {
        format!("{whole}.{fraction}")
    }
}

fn markdown_ordinal(text: &str, start: usize, end: usize) -> bool {
    let line_start = text[..start].rfind('\n').map_or(0, |i| i + 1);
    let mut prefix = text[line_start..start].trim_start();
    if let Some(rest) = prefix.strip_prefix("- ") {
        prefix = rest.trim_start();
    }
    while let Some(rest) = prefix.strip_prefix('#') {
        prefix = rest.trim_start();
    }
    if !prefix.is_empty() {
        return false;
    }
    let rest = &text[end..];
    (text[start..end].ends_with('.') && rest.chars().next().is_some_and(char::is_whitespace))
        || (rest.starts_with(')') && rest[1..].chars().next().is_some_and(char::is_whitespace))
}

fn quantity_tokens(text: &str) -> BTreeSet<(String, String)> {
    const UNITS: &[&str] = &[
        "人民币", "美元", "欧元", "英镑", "日元", "小时", "分钟", "毫秒", "公里", "厘米",
        "平方米", "公斤", "元", "万", "千", "百", "十", "个", "台", "套", "件", "人", "天",
        "周", "月", "年", "日", "时", "秒", "米", "吨", "克", "升", "页", "条", "项", "批",
        "次", "位", "座", "间", "本", "盏", "块", "箱", "%",
    ];
    let chars: Vec<_> = text.char_indices().collect();
    let mut found = BTreeSet::new();
    let mut index = 0;
    while index < chars.len() {
        let (_, ch) = chars[index];
        if !ch.is_ascii_digit() {
            index += 1;
            continue;
        }
        let start = chars[index].0;
        let mut end_index = index + 1;
        while end_index < chars.len() {
            let next = chars[end_index].1;
            if next.is_ascii_digit() || next == ',' || next == '.' {
                end_index += 1;
            } else {
                break;
            }
        }
        let end = if end_index < chars.len() { chars[end_index].0 } else { text.len() };
        if markdown_ordinal(text, start, end) {
            index = end_index;
            continue;
        }
        let mut unit_start = end;
        while unit_start < text.len() {
            let ch = text[unit_start..].chars().next().expect("unit boundary");
            if ch.is_whitespace() {
                unit_start += ch.len_utf8();
            } else {
                break;
            }
        }
        let unit = UNITS
            .iter()
            .find(|unit| text[unit_start..].starts_with(**unit))
            .copied()
            .unwrap_or_default()
            .to_owned();
        found.insert((normalize_number(&text[start..end]), unit));
        index = end_index;
    }
    found
}

fn has_positive_inclusion(text: &str) -> bool {
    ["包括", "包含", "内含", "含有"].iter().any(|term| text.contains(term))
        || text.match_indices('含').any(|(index, _)| {
            let previous: String = text[..index].chars().rev().take(1).collect();
            previous != "不" && previous != "另"
        })
}

fn has_positive_word(text: &str, word: &str) -> bool {
    text.match_indices(word).any(|(index, _)| {
        let before: String = text[..index]
            .chars()
            .rev()
            .take(2)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect();
        !["待", "未", "不", "尚", "需", "要", "请", "建议", "提议"]
            .iter()
            .any(|blocked| before.ends_with(blocked))
    })
}

fn risk_flags(text: &str) -> u16 {
    const INCLUSION: u16 = 1;
    const NOT_INCLUDED: u16 = 2;
    const ADDITIONAL: u16 = 4;
    const CHANGE: u16 = 8;
    const NEGATIVE: u16 = 16;
    const POSITIVE: u16 = 32;
    const CONDITION: u16 = 64;
    let not_included = ["不含", "不包括", "不包含", "不计"]
        .iter()
        .any(|term| text.contains(term));
    let additional = ["另计", "另加", "加收", "额外", "另收", "附加"]
        .iter()
        .any(|term| text.contains(term));
    let mut flags = 0;
    if has_positive_inclusion(text) && !not_included && !additional {
        flags |= INCLUSION;
    }
    if not_included {
        flags |= NOT_INCLUDED;
    }
    if additional {
        flags |= ADDITIONAL;
    }
    if ["更正", "改为", "改成", "调整为", "变为", "改", "撤回", "取消", "口误", "说错", "修正", "纠正"]
        .iter()
        .any(|term| text.contains(term))
    {
        flags |= CHANGE;
    }
    if [
        "尚未", "未完成", "未发送", "未下单", "未确认", "未通过", "未采用", "未发布", "未决定",
        "还没", "没发", "没完成", "没确认", "暂不", "暂缓", "取消", "撤回", "待确认",
        "待核实", "待决定", "不再", "无法", "不能",
    ]
    .iter()
    .any(|term| text.contains(term))
    {
        flags |= NEGATIVE;
    }
    if ["至少", "最多", "不超过", "不低于", "不少于", "上限", "下限", "含税", "未税"]
        .iter()
        .any(|term| text.contains(term))
    {
        flags |= CONDITION;
    }
    if ["确认", "决定", "同意", "批准"]
        .iter()
        .any(|term| has_positive_word(text, term))
        || [
            "已经", "已完成", "已发送", "已下单", "已确认", "已通过", "已采用", "已发布", "已决定",
            "已同意", "已批准",
        ]
        .iter()
        .any(|term| text.contains(term))
    {
        flags |= POSITIVE;
    }
    flags
}

/// Reject only high-risk details that have no lexical support in the selected
/// source material. This is deliberately conservative: it is not an entailment
/// proof, but it blocks unsupported values and condition/status reversals before
/// they become durable Evidence or prose.
pub(super) fn risk_supported(output: &str, support: &str) -> bool {
    let output_quantities = quantity_tokens(output);
    let support_quantities = quantity_tokens(support);
    let support_numbers: BTreeSet<_> = support_quantities
        .iter()
        .map(|(number, _)| number)
        .collect();
    if output_quantities.iter().any(|(number, unit)| {
        !support_numbers.contains(number)
            || (!unit.is_empty()
                && !support_quantities
                    .iter()
                    .any(|(supported_number, supported_unit)| {
                        supported_number == number && supported_unit == unit
                    }))
    }) {
        return false;
    }
    let output_flags = risk_flags(output);
    let support_flags = risk_flags(support);
    output_flags & !support_flags == 0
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
            && !risk_supported(
                &claim_text(&item),
                &raw_sources.iter().map(|s| s.text.as_str()).collect::<Vec<_>>().join(" "),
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
