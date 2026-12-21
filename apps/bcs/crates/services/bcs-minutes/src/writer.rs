mod layout;

use super::*;
use pulldown_cmark::{CodeBlockKind, Event, Options, Parser, Tag};
use serde_json::Value;
use std::collections::BTreeSet;

const SYSTEM: &str = include_str!("writer_system.txt");
const RELEASE_SYSTEM: &str = concat!(
    include_str!("writer_system.txt"),
    "\n本轮存在可选解除候选。每条旧依据必须二选一：仍在对应正文块引用，或在 released 中原样列出获准解除的对象。",
    "示例（仅在有相应候选且语义相符时）：甲报上午开馆（A），立即改口下午（B），无人据此行动。",
    r#"{"tail_blocks":[{"markdown":"甲说明下午开馆。","evidence_ids":["B"]}],"released":[{"evidence_id":"A","replacement_id":"B","reason":"immediate_correction"}]}"#
);
const RECOVERY_SYSTEM: &str = concat!(
    include_str!("writer_system.txt"),
    "\n本轮是检查点重试，必须返回完整的替换稿，不是补丁。请以输入 TAIL_BLOCKS 数组的全部元素为底稿，按顺序处理：",
    "\n1. 与本轮更新无关的块，原样输出 markdown 和 evidence_ids，包括长表、标题、列表及说明。即使这些块比最新议题早，也仍然属于尾段，省略会导致正文消失。只有 READ_ONLY_WINDOW 中的块已固定。",
    "\n2. 相关块就地整合新内容和引用。新增议题在其后成块。若同一依据同时支持固定表与尾段说明，只保留尾段中的独有内容，不重新生成已固定的表。",
    "\n3. 不输出 released，保留每个旧块的依据和全部新增依据。一个元素只放一个排版单元；说明段、表格、列表分别成块。允许标题紧贴第一个正文单元。核对全部 TAIL_BLOCKS 都有去向后再返回。"
);

pub(super) fn ids(blocks: &[MinutesBlock]) -> Vec<String> {
    blocks
        .iter()
        .flat_map(|b| b.evidence_ids.iter().cloned())
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect()
}

fn replacements(active: &[&Evidence], fresh: &[Evidence]) -> Vec<TailRelease> {
    // A history link identifies an utterance, not one of its extracted facts.
    // Count all active primary bindings, including decisions and multi-source claims.
    let mut bindings = std::collections::BTreeMap::new();
    for source in active.iter().flat_map(|e| &e.sources).filter(|s| !s.context) {
        *bindings.entry(&source.event_id).or_insert(0) += 1;
    }
    let mut candidates = Vec::new();
    for old in active {
        let mut primary = old.sources.iter().filter(|s| !s.context);
        let Some(first) = primary.next() else {
            continue;
        };
        if primary.next().is_some() || first.activity.is_some() {
            continue;
        }
        for new in fresh {
            let mut current = new.sources.iter().filter(|s| !s.context);
            let Some(next) = current.next() else { continue };
            if current.next().is_some() || next.activity.is_some() || first.speaker != next.speaker
            {
                continue;
            }
            let reason = if old.statement == new.statement
                && old.detail == new.detail
                && old.statement_type == new.statement_type
                && first.event_id == next.event_id
            {
                "duplicate"
            } else if bindings.get(&first.event_id) == Some(&1)
                && old.statement_type != "decision_constraint"
                && first.seq.checked_add(1) == Some(next.seq)
                && new
                    .sources
                    .iter()
                    .any(|s| s.context && s.event_id == first.event_id)
            {
                "immediate_correction"
            } else {
                continue;
            };
            candidates.push(TailRelease {
                evidence_id: old.evidence_id.clone(),
                replacement_id: new.evidence_id.clone(),
                reason: reason.into(),
            });
        }
    }
    candidates
}

// A long utterance can span several two-update checkpoints. Point out its
// editable siblings without treating a shared history citation as a new act.
fn same_message_groups<'a>(old: &[&'a Evidence], updates: &'a [Evidence]) -> Vec<Vec<&'a str>> {
    let mut groups = std::collections::BTreeMap::new();
    for item in old.iter().copied().chain(updates) {
        let mut primary = item.sources.iter().filter(|s| !s.context);
        if let (Some(source), None) = (primary.next(), primary.next()) {
            groups.entry((source.seq, &source.event_id)).or_insert_with(Vec::new)
                .push(item.evidence_id.as_str());
        }
    }
    groups.into_values().filter(|ids| ids.len() > 1).collect()
}

pub(super) fn plan(
    p: &Progress,
    updates: &[Evidence],
    fixed: &[MinutesBlock],
    support: &[Evidence],
) -> WorkResult<MinutesPrompt> {
    let active = ids(&p.tail);
    let old: Vec<_> = support
        .iter()
        .filter(|e| active.contains(&e.evidence_id))
        .collect();
    if old.len() != active.len() {
        return Err(MinutesFailure::Storage);
    }
    for count in (1..=updates.len().min(2)).rev() {
        let updates = &updates[..count];
        let mut allowed = active.clone();
        let candidates = replacements(&old, updates);
        let system = if candidates.is_empty() { SYSTEM } else { RELEASE_SYSTEM };
        let fresh: Vec<_> = updates.iter().map(|e| e.evidence_id.clone()).collect();
        allowed.extend_from_slice(&fresh);
        let required: Vec<_> = old.iter()
            .map(|e| &e.evidence_id)
            .filter(|id| !candidates.iter().any(|c| &c.evidence_id == *id))
            .chain(&fresh)
            .collect();
        let mut best = None;
        let mut spent = 0;
        for n in 0..=fixed.len().min(64) {
            let window = &fixed[fixed.len() - n..];
            if n > 0 {
                spent += window[0].markdown.len();
            }
            if spent > 32768 {
                break;
            }
            let reference_ids = ids(window);
            let refs: Vec<_> = support
                .iter()
                .filter(|e| {
                    reference_ids.contains(&e.evidence_id) && !active.contains(&e.evidence_id)
                })
                .collect();
            if reference_ids
                .iter()
                .any(|id| !active.contains(id) && !refs.iter().any(|e| e.evidence_id == *id))
            {
                break;
            }
            let user = json!({"protocol":"tail-blocks-v2", "RELEASE_CANDIDATES":candidates, "TAIL_BLOCKS":p.tail,
                "REQUIRED_EVIDENCE_IDS":required, "TAIL_SUPPORT":old, "NEW_UPDATES":updates,
                "READ_ONLY_WINDOW":window, "REFERENCE_ONLY":refs,
                "ARCHIVE":{"total_blocks":p.fixed_count, "total_bytes":p.fixed_bytes,
                    "omitted_blocks":p.fixed_count-n, "omitted_bytes":p.fixed_bytes-spent}});
            let serialized = user.to_string();
            if size(system, &serialized) > MAX {
                break;
            }
            best = Some((user, serialized, reference_ids));
        }
        if let Some((mut input, mut user, reference_ids)) = best {
            // Only the final, serialized archive window may support a new claim.
            let shared: Vec<_> = old.iter()
                .map(|e| &e.evidence_id)
                .filter(|id| reference_ids.binary_search(id).is_ok())
                .collect();
            allowed.extend(reference_ids);
            // Do not feed a rejected reply back, shrink the authorized window or
            // exceed the request budget when re-planning a failed checkpoint.
            let system = if p.model_failures > 0 && size(RECOVERY_SYSTEM, &user) <= MAX {
                RECOVERY_SYSTEM
            } else {
                system
            };
            // Hints only describe the selected window. Shared support can
            // still justify editable details; it is not a release candidate.
            // Never displace evidence, the window or the retry instruction.
            let groups = same_message_groups(&old, updates);
            for (key, hint) in [
                ("SHARED_WITH_FIXED", json!(shared)),
                ("SAME_MESSAGE_GROUPS", json!(groups)),
            ] {
                if hint.as_array().is_some_and(|v| !v.is_empty()) {
                    input[key] = hint;
                    let enriched = input.to_string();
                    if size(system, &enriched) <= MAX {
                        user = enriched;
                    } else {
                        input.as_object_mut().ok_or(MinutesFailure::Invalid)?.remove(key);
                    }
                }
            }
            return Ok(MinutesPrompt {
                system,
                user,
                stage: Stage::Write {
                    updates: fresh,
                    candidates,
                    allowed,
                },
            });
        }
    }
    Err(MinutesFailure::ModelCapacity)
}

// CommonMark spans keep tables, loose lists, quotes and nested fences atomic.
// A heading attaches to the next unit. The parser accepts unclosed fences at
// EOF for display, but a mutable checkpoint must never freeze one.
fn units(text: &str) -> WorkResult<Vec<usize>> {
    let mut depth = 0;
    let mut heading = None;
    let mut offsets = Vec::new();
    for (event, span) in Parser::new_ext(text, Options::ENABLE_TABLES).into_offset_iter() {
        match event {
            Event::Start(tag) => {
                if let Tag::CodeBlock(CodeBlockKind::Fenced(_)) = &tag {
                    let mut lines = text[span.clone()].lines();
                    let opening = lines.next().unwrap_or_default();
                    let marker = opening.chars().next().ok_or(MinutesFailure::ModelInvalid)?;
                    let count = opening.chars().take_while(|c| *c == marker).count();
                    let closing = lines
                        .last()
                        .unwrap_or_default()
                        .trim()
                        .trim_start_matches('>')
                        .trim();
                    if closing.len() < count || !closing.chars().all(|c| c == marker) {
                        return Err(MinutesFailure::ModelInvalid);
                    }
                }
                if depth == 0 {
                    if matches!(tag, Tag::Heading { .. }) {
                        heading.get_or_insert(span.start);
                    } else {
                        offsets.push(heading.take().unwrap_or(span.start));
                    }
                }
                depth += 1;
            }
            Event::End(_) => depth -= 1,
            Event::Rule if depth == 0 => offsets.push(heading.take().unwrap_or(span.start)),
            _ => {}
        }
    }
    if heading.is_some() {
        return Err(MinutesFailure::ModelInvalid);
    }
    Ok(offsets)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reply {
    tail_blocks: Vec<MinutesBlock>,
    #[serde(default)]
    released: Vec<TailRelease>,
}

// Validate the original answer before doing layout work, and the final
// boundaries again if moving/removing a block changed its neighbours.
fn support_text(value: &Value) -> Option<(String, String)> {
    Some((
        value.get("evidence_id")?.as_str()?.to_owned(),
        [
            value.get("statement")?.as_str()?,
            value.get("detail").and_then(Value::as_str).unwrap_or_default(),
        ]
        .join(" "),
    ))
}

// Evidence IDs prove attribution, not semantic entailment. Before accepting a
// draft, conservatively reject new values and condition/status relations that
// are absent from the selected Evidence statements. This intentionally does
// not attempt to prove every paraphrase.
fn validate_risky_content(
    blocks: &[MinutesBlock],
    previous: &[MinutesBlock],
    prompt: &MinutesPrompt,
) -> WorkResult<()> {
    let input: Value = serde_json::from_str(&prompt.user).map_err(|_| MinutesFailure::Invalid)?;
    if !matches!(&prompt.stage, Stage::Write { .. }) {
        let original = input
            .get("ORIGINAL_MESSAGE")
            .and_then(|message| message.get("text"))
            .and_then(Value::as_str)
            .unwrap_or_default();
        if original.is_empty() {
            return Ok(());
        }
        let support = format!("{} {}", original, body(previous));
        for block in blocks {
            if !extract::risk_supported(&block.markdown, &support) {
                return Err(MinutesFailure::ModelInvalid);
            }
        }
        return Ok(());
    };

    let mut by_id = BTreeSet::new();
    let mut support_by_id = std::collections::BTreeMap::new();
    for key in ["TAIL_SUPPORT", "NEW_UPDATES", "REFERENCE_ONLY"] {
        let Some(values) = input.get(key).and_then(Value::as_array) else {
            continue;
        };
        for value in values {
            if let Some((id, text)) = support_text(value) {
                by_id.insert(id.clone());
                support_by_id.insert(id, text);
            }
        }
    }
    // Small unit-level callers may construct a minimal prompt without the
    // serialized Evidence arrays. Keep those callers focused on Markdown
    // structure; production plans always include the arrays above.
    if by_id.is_empty() {
        return Ok(());
    }
    for block in blocks {
        if previous.iter().any(|old| {
            old.evidence_ids == block.evidence_ids && old.markdown.trim() == block.markdown.trim()
        }) {
            continue;
        }
        let support = block
            .evidence_ids
            .iter()
            .filter_map(|id| support_by_id.get(id))
            .cloned()
            .collect::<Vec<_>>()
            .join(" ");
        if support.is_empty() || !extract::risk_supported(&block.markdown, &support) {
            return Err(MinutesFailure::ModelInvalid);
        }
    }
    Ok(())
}

fn validate_units(blocks: &mut [MinutesBlock]) -> WorkResult<()> {
    let last = blocks.len().checked_sub(1).ok_or(MinutesFailure::ModelInvalid)?;
    let mut starts = Vec::new();
    let mut offset = 0;
    for (i, b) in blocks.iter_mut().enumerate() {
        let spans = units(&b.markdown)?;
        if spans.len() != 1 || b.markdown.contains('\r') || b.markdown.starts_with('\n') {
            return Err(MinutesFailure::ModelInvalid);
        }
        starts.push(offset + spans[0]);
        if i < last {
            while !b.markdown.ends_with("\n\n") {
                b.markdown.push('\n');
            }
        }
        offset += b.markdown.len();
    }
    if starts != units(&body(blocks))? || json!({"tail_blocks":blocks}).to_string().len() > MAX {
        return Err(MinutesFailure::ModelInvalid);
    }
    Ok(())
}

pub(super) fn parse(
    text: &str,
    previous: &[MinutesBlock],
    prompt: &MinutesPrompt,
) -> WorkResult<(Vec<MinutesBlock>, Vec<MinutesBlock>)> {
    let Reply { tail_blocks, released } = decode(text)?;
    validate(tail_blocks, released, previous, prompt)
}

pub(super) fn validate(
    mut tail_blocks: Vec<MinutesBlock>,
    released: Vec<TailRelease>,
    previous: &[MinutesBlock],
    prompt: &MinutesPrompt,
) -> WorkResult<(Vec<MinutesBlock>, Vec<MinutesBlock>)> {
    let active = ids(previous);
    let repair_ids;
    let (updates, allowed, candidates): (&[_], &[_], &[_]) = match &prompt.stage {
        Stage::Write { updates, allowed, candidates } => (updates, allowed, candidates),
        Stage::Repair { evidence_id, .. } => {
            repair_ids = active.iter().chain([evidence_id]).cloned().collect::<Vec<_>>();
            (std::slice::from_ref(evidence_id), &repair_ids, &[])
        }
        _ => return Err(MinutesFailure::Invalid),
    };
    for b in &tail_blocks {
        // A frozen-only reference needs a new claim in the same block.
        let has_update = b.evidence_ids.iter().any(|id| updates.contains(id));
        if b.recovery.is_some()
            || (!has_update && b.evidence_ids.iter().any(|id| !active.contains(id)))
            || !unique(&b.evidence_ids)
            || b.evidence_ids.iter().any(|id| !allowed.contains(id))
        {
            return Err(MinutesFailure::ModelInvalid);
        }
    }
    validate_units(&mut tail_blocks)?;
    validate_risky_content(&tail_blocks, previous, prompt)?;
    let support = ids(&tail_blocks);
    let mut missing: BTreeSet<_> = active
        .into_iter()
        .filter(|id| !support.contains(id))
        .collect();
    for release in released {
        if !candidates.contains(&release)
            || !updates.contains(&release.replacement_id)
            || !missing.remove(&release.evidence_id)
        {
            return Err(MinutesFailure::ModelInvalid);
        }
    }
    if !missing.is_empty() || updates.iter().any(|e| !support.contains(e)) {
        return Err(MinutesFailure::ModelInvalid);
    }
    if layout::arrange(&mut tail_blocks, &prompt.user)? {
        if ids(&tail_blocks) != support {
            return Err(MinutesFailure::ModelInvalid);
        }
        validate_units(&mut tail_blocks)?;
    }
    let mut lines = 0;
    let mut cut = 0;
    for (i, b) in tail_blocks.iter().enumerate().rev() {
        lines += b.markdown.lines().count();
        if lines >= 12 {
            cut = i;
            break;
        }
    }
    let tail = tail_blocks.split_off(cut);
    Ok((tail_blocks, tail))
}
