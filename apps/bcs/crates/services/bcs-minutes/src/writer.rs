use super::*;
use pulldown_cmark::{CodeBlockKind, Event, Options, Parser, Tag};
use std::collections::BTreeSet;

const SYSTEM: &str = include_str!("writer_system.txt");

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
        let fresh: Vec<_> = updates.iter().map(|e| e.evidence_id.clone()).collect();
        allowed.extend_from_slice(&fresh);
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
                "VISIBLE_TAIL":body(&p.tail), "TAIL_SUPPORT":old, "NEW_UPDATES":updates,
                "READ_ONLY_WINDOW":window, "REFERENCE_ONLY":refs,
                "ARCHIVE":{"total_blocks":p.fixed_count, "total_bytes":p.fixed_bytes,
                    "omitted_blocks":p.fixed_count-n, "omitted_bytes":p.fixed_bytes-spent}})
            .to_string();
            if size(SYSTEM, &user) > MAX {
                break;
            }
            best = Some((user, reference_ids));
        }
        if let Some((user, reference_ids)) = best {
            // Only the final, serialized archive window may support a new claim.
            allowed.extend(reference_ids);
            return Ok(MinutesPrompt {
                system: SYSTEM,
                user,
                stage: Stage::Write {
                    updates: fresh,
                    candidates,
                    allowed,
                },
            });
        }
    }
    Err(MinutesFailure::Capacity)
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
                    let marker = opening.chars().next().ok_or(MinutesFailure::Invalid)?;
                    let count = opening.chars().take_while(|c| *c == marker).count();
                    let closing = lines
                        .last()
                        .unwrap_or_default()
                        .trim()
                        .trim_start_matches('>')
                        .trim();
                    if closing.len() < count || !closing.chars().all(|c| c == marker) {
                        return Err(MinutesFailure::Invalid);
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
        return Err(MinutesFailure::Invalid);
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

pub(super) fn parse(
    text: &str,
    updates: &[String],
    allowed: &[String],
    previous: &[MinutesBlock],
    candidates: &[TailRelease],
) -> WorkResult<(Vec<MinutesBlock>, Vec<MinutesBlock>)> {
    let Reply {
        mut tail_blocks,
        released,
    } = decode(text)?;
    let last = tail_blocks
        .len()
        .checked_sub(1)
        .ok_or(MinutesFailure::Invalid)?;
    let mut starts = Vec::new();
    let mut offset = 0;
    for (i, b) in tail_blocks.iter_mut().enumerate() {
        if !unique(&b.evidence_ids)
            || b.evidence_ids.iter().any(|id| !allowed.contains(id))
            || b.markdown.contains('\r')
            || b.markdown.starts_with('\n')
        {
            return Err(MinutesFailure::Invalid);
        }
        let spans = units(&b.markdown)?;
        if spans.len() != 1 {
            return Err(MinutesFailure::Invalid);
        }
        starts.push(offset + spans[0]);
        if i < last {
            while !b.markdown.ends_with("\n\n") {
                b.markdown.push('\n');
            }
        }
        offset += b.markdown.len();
    }
    let support = ids(&tail_blocks);
    let mut missing: BTreeSet<_> = ids(previous)
        .into_iter()
        .filter(|id| !support.contains(id))
        .collect();
    for release in released {
        if !candidates.contains(&release)
            || !updates.contains(&release.replacement_id)
            || !missing.remove(&release.evidence_id)
        {
            return Err(MinutesFailure::Invalid);
        }
    }
    if !missing.is_empty()
        || updates.iter().any(|e| !support.contains(e))
        || starts != units(&body(&tail_blocks))?
        || json!({"tail_blocks":tail_blocks}).to_string().len() > MAX
    {
        return Err(MinutesFailure::Invalid);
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
