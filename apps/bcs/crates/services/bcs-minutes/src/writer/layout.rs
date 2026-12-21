//! Bounded, citation-preserving edits to the human writer's validated draft.
use super::*;
use std::collections::BTreeMap;

// Use exactly the server's selected window, not a second storage read or a
// model-supplied copy. The optional grouping hint may not have fit the budget.
#[derive(Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
struct Window {
    read_only_window: Vec<MinutesBlock>,
    #[serde(default)]
    same_message_groups: Vec<Vec<String>>,
}

// Blocks have already passed the single-unit check. Only look through an
// attached heading, never through a quote, list item or fenced code block.
fn unit(text: &str) -> Option<(&str, Tag<'_>, &str)> {
    let mut end = 0;
    for (event, span) in Parser::new_ext(text, Options::ENABLE_TABLES).into_offset_iter() {
        if span.start < end {
            continue;
        }
        if let Event::Start(tag) = event {
            if matches!(tag, Tag::Heading { .. }) {
                end = span.end;
            } else {
                return Some((text[..span.start].trim(), tag, &text[span]));
            }
        }
    }
    None
}

type Rows = Vec<Vec<String>>;

fn cells(line: &str) -> impl Iterator<Item = &str> {
    let line = line.trim();
    let line = line.strip_prefix('|').unwrap_or(line);
    let line = line.strip_suffix('|').unwrap_or(line);
    line.split('|').map(str::trim)
}

// Preserve cell markup, order, units, punctuation and internal whitespace.
// Normalize only simple pipe padding and the alignment rule. For escaped
// pipes, inline code or ragged rows compare the whole raw table literally.
fn rows(table: &str, width: usize) -> Rows {
    let literal = || vec![vec![table.trim().to_owned()]];
    if table.contains(['\\', '`']) {
        return literal();
    }
    let mut rows = Vec::new();
    for (i, line) in table.lines().enumerate() {
        if i == 1 {
            continue;
        }
        let cells: Vec<_> = cells(line).map(str::to_owned).collect();
        if cells.len() != width {
            return literal();
        }
        rows.push(cells);
    }
    rows
}

// A comparison can move only over its own adjacent, individually headed
// detail lists. Never sort whole topics, decisions, steps, or other speakers.
fn detail_count(
    before: &[MinutesBlock],
    rows: &Rows,
    ids: &[String],
    groups: &[Vec<String>],
) -> usize {
    let n = ids.len();
    if n < 2 || before.len() < n || rows.len() != n + 1
        || !groups.iter().any(|g| ids.iter().all(|id| g.contains(id)))
    {
        return 0;
    }
    let mut seen = BTreeSet::new();
    let mut names = BTreeSet::new();
    for (detail, row) in before[before.len() - n..].iter().zip(&rows[1..]) {
        let [id] = detail.evidence_ids.as_slice() else { return 0 };
        let Some((heading, Tag::List(None), _)) = unit(&detail.markdown) else { return 0 };
        let name = row[0].trim_matches('*').trim();
        if name.is_empty() || !heading.contains(name) || !names.insert(name)
            || !ids.contains(id) || !seen.insert(id)
        {
            return 0;
        }
    }
    n
}

// One report can quote its earlier comparison and append extra fields in a
// later batch. Keep the object column and all new or changed fields. Do not
// infer equivalent labels, units, decimal precision, or scope across speakers.
fn supplemental(
    table: &str,
    current: &Rows,
    baseline: &Rows,
) -> Option<String> {
    if current.len() < 3 || current.len() != baseline.len()
        || current.iter().zip(baseline).any(|(a, b)| a[0].is_empty() || a[0] != b[0])
    {
        return None;
    }
    let labels = |rows: &Rows| rows[0].iter().collect::<BTreeSet<_>>().len();
    if labels(current) != current[0].len() || labels(baseline) != baseline[0].len()
        || current[1..].iter().map(|r| &r[0]).collect::<BTreeSet<_>>().len() != current.len() - 1
    {
        return None;
    }
    let mut keep = vec![0];
    for (i, label) in current[0].iter().enumerate().skip(1) {
        let same = baseline[0].iter().position(|v| v == label).is_some_and(|j| {
            j > 0 && !label.is_empty() && current.iter().zip(baseline).all(|(a, b)| a[i] == b[j])
        });
        if !same {
            keep.push(i);
        }
    }
    if keep.len() < 2 || keep.len() == current[0].len() {
        return None;
    }
    let mut lines = Vec::new();
    for line in table.lines() {
        let values: Vec<_> = cells(line).collect();
        if values.len() != current[0].len() {
            return None;
        }
        let selected: Vec<_> = keep.iter().map(|&i| values[i]).collect();
        lines.push(format!("| {} |", selected.join(" | ")));
    }
    let mut projected = lines.join("\n");
    if table.ends_with('\n') {
        projected.push('\n');
    }
    Some(projected)
}

#[derive(Clone, PartialEq, Eq, PartialOrd, Ord)]
struct Comparison {
    ids: Vec<String>,
    rows: Rows,
}

fn comparison(block: &MinutesBlock) -> Option<(Comparison, &str, &str)> {
    let (heading, Tag::Table(columns), table) = unit(&block.markdown)? else { return None };
    let mut ids = block.evidence_ids.clone();
    ids.sort_unstable();
    Some((Comparison { ids, rows: rows(table, columns.len()) }, heading, table))
}

// A changed heading might carry a qualification. Retry rather than
// silently discarding the new wording or publishing two copies.
fn repeated(tables: &BTreeMap<Comparison, String>, key: &Comparison, heading: &str) -> WorkResult<bool> {
    let Some(prior) = tables.get(key) else { return Ok(false) };
    if !heading.is_empty() && prior != heading {
        return Err(MinutesFailure::ModelInvalid);
    }
    Ok(true)
}

pub(super) fn arrange(blocks: &mut Vec<MinutesBlock>, input: &str) -> WorkResult<bool> {
    if !blocks.iter().any(|b| b.markdown.contains('|')) {
        return Ok(false);
    }
    // The input is our own serialized request, not a model answer.
    let window: Window = serde_json::from_str(input).map_err(|_| MinutesFailure::Invalid)?;
    let mut tables = BTreeMap::new();
    let frozen: Vec<_> = window.read_only_window.iter().filter_map(comparison).collect();
    for (key, heading, _) in &frozen {
        tables.insert(key.clone(), (*heading).to_owned());
    }
    let mut output = Vec::with_capacity(blocks.len());
    let mut changed = false;
    let groups = &window.same_message_groups;
    for mut block in blocks.drain(..) {
        let Some((mut key, heading, table)) = comparison(&block) else {
            output.push(block);
            continue;
        };
        if repeated(&tables, &key, heading)? {
            changed = true;
            continue;
        }
        let heading = heading.to_owned();
        if groups.iter().any(|g| key.ids.iter().all(|id| g.contains(id))) {
            let delta = frozen.iter().rev().find_map(|(old, title, _)| {
                if *title != heading || !old.ids.iter().all(|id| key.ids.contains(id)) {
                    return None;
                }
                supplemental(table, &key.rows, &old.rows)
            });
            if let Some(delta) = delta {
                block.markdown = block.markdown.replacen(table, &delta, 1);
                key = comparison(&block).ok_or(MinutesFailure::Invalid)?.0;
                changed = true;
                if repeated(&tables, &key, &heading)? {
                    continue;
                }
            }
        }
        let lift = if heading.is_empty() {
            0
        } else {
            detail_count(&output, &key.rows, &key.ids, groups)
        };
        tables.insert(key, heading);
        changed |= lift != 0;
        output.insert(output.len() - lift, block);
    }
    *blocks = output;
    Ok(changed)
}
