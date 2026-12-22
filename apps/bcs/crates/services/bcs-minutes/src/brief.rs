use super::*;
use bcs_service_api::types::minutes::{BOT_BRIEF_PROTOCOL, BriefMatter};

const SYSTEM: &str = include_str!("brief_matters_system.txt");

pub(super) fn plan(owner: &MinutesOwner, evidence: Vec<Evidence>) -> WorkResult<MinutesPrompt> {
    let basis: Vec<_> = evidence
        .iter()
        .enumerate()
        .map(|(i, e)| {
            json!({
                "ref":format!("S{}",i+1),"statement":e.statement, "detail":e.detail,
                "statement_type":e.statement_type, "source_seq":e.source_seq, "sources":e.sources
            })
        })
        .collect();
    let user = json!({"bot_id":owner.actor, "cutoff_seq":owner.cutoff, "output_char_budget":6000,
        "basis":basis, "role_description":""})
    .to_string();
    if size(SYSTEM, &user) > MAX {
        return Err(MinutesFailure::Capacity);
    }
    Ok(MinutesPrompt {
        system: SYSTEM,
        user,
        stage: Stage::Handover { evidence },
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reply {
    matters: Vec<BriefMatter>,
}

fn length(text: &str) -> WorkResult<usize> {
    if text.trim().is_empty() || text.contains(['\n', '\r']) {
        return Err(MinutesFailure::ModelInvalid);
    }
    Ok(text.chars().count())
}

pub(super) fn parse(
    owner: &MinutesOwner,
    text: &str,
    evidence: &[Evidence],
) -> WorkResult<BotBrief> {
    let Reply { matters } = decode(text)?;
    let mut references = std::collections::BTreeMap::new();
    let mut sections = Vec::new();
    let mut total = 0;
    for m in &matters {
        total += length(&m.subject)?;
        let mut matter_support = std::collections::BTreeSet::new();
        for item in std::iter::once(&m.summary).chain(&m.remaining) {
            total += length(&item.text)?;
            if total > 6000 || !unique(&item.refs) {
                return Err(MinutesFailure::ModelInvalid);
            }
            let mut support = Vec::new();
            for id in &item.refs {
                let n = id
                    .strip_prefix('S')
                    .and_then(|s| s.parse::<usize>().ok())
                    .filter(|n| id == &format!("S{n}") && *n > 0 && *n <= evidence.len())
                    .ok_or(MinutesFailure::ModelInvalid)?;
                let basis = &evidence[n - 1];
                support.push(basis.statement.as_str());
                support.extend(basis.detail.as_deref());
                references.entry(id.clone()).or_insert_with(|| {
                    basis.sources.iter().map(|s| s.event_id.clone()).collect()
                });
            }
            if !grounding::supported_brief(&item.text, &support.join("\n")) {
                return Err(MinutesFailure::ModelInvalid);
            }
            matter_support.extend(support);
        }
        // Subjects have no independent refs; only this matter's items may support them.
        let basis = matter_support.into_iter().collect::<Vec<_>>().join("\n");
        if !grounding::supported_brief(&m.subject, &basis) {
            return Err(MinutesFailure::ModelInvalid);
        }
        let mut section = format!("## {}\n\n{}", m.subject, m.summary.text);
        if !m.remaining.is_empty() {
            section.push_str("\n\n**后续动作与问题**");
            for item in &m.remaining {
                section.push_str(&format!("\n- {}", item.text));
            }
        }
        sections.push(section);
    }
    Ok(BotBrief {
        bot_id: owner.actor.clone(),
        cutoff_seq: owner.cutoff.ok_or(MinutesFailure::Invalid)?,
        status: "ready".into(),
        protocol: BOT_BRIEF_PROTOCOL.into(),
        matters,
        references,
        evidence_count: evidence.len(),
        markdown: sections.join("\n\n"),
    })
}
