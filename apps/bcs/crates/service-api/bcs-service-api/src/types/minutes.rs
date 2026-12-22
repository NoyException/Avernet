//! Data shared across the native minutes use cases, domain and repositories.
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MinutesActivity {
    pub run_id: String,
    pub event: String,
    pub node: Option<(String, u64)>,
    pub loop_path: Vec<bcs_domain::StateMachineLoopFrame>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MinutesSource {
    /// Store only the identity of an oversized human source. A citation must
    /// re-read its exact authorized event, never a model-generated excerpt.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub deferred: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub activity: Option<MinutesActivity>,
    pub event_id: String,
    pub seq: i64,
    pub speaker: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub speaker_name: Option<String>,
    pub text: String,
    pub lane: String,
    pub occurred_at: u64,
    /// Host-computed readers under the current membership/history policy. Missing
    /// on legacy pages means same-lane-only; never infer readers from lane text.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub reference_readers: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MinutesSourcePage {
    #[serde(default)]
    pub limited_coverage: bool,
    pub view_key: String,
    pub session_id: String,
    pub after_seq: i64,
    pub scanned_through_seq: i64,
    pub head_seq: i64,
    pub completed: bool,
    pub events: Vec<MinutesSource>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MinutesCitation {
    /// Hydrated only by the authorized document-source query.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text: Option<String>,
    pub event_id: String,
    pub seq: i64,
    pub speaker: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub speaker_name: Option<String>,
    pub occurred_at: u64,
    pub context: bool,
    pub activity: Option<MinutesActivity>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MinutesRecovery {
    Source,
    Evidence,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DocumentBlock {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub recovery: Option<MinutesRecovery>,
    pub markdown: String,
    pub fixed: bool,
}

/// The committed human projection, shared by the core and authorized read API.
/// Progress and evidence belong to the checkpoint, not the document. The order
/// of blocks is also the index space for citations at this revision.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MinutesDocument {
    pub document_id: String,
    pub revision: u64,
    pub status: String,
    pub blocks: Vec<DocumentBlock>,
    pub limited_coverage: bool,
}

/// Larger human sources are resolved on demand. Bot sources fail closed.
pub const MINUTES_SOURCE_BYTES: usize = 32 * 1024;

pub const MINUTES_ALGORITHM: &str = "focus5-tail12-v10";
pub const MINUTES_PROMPTS: &str = "attributed-corrections-v17";
pub const MINUTES_PROJECTION: &str = "native-sources-v3";

/// Selected Bot handover output protocol; also binds derived snapshot cache keys.
pub const BOT_BRIEF_PROTOCOL: &str = "matter-handover-v1";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct BriefItem {
    pub text: String,
    pub refs: Vec<String>,
}
/// A snapshot-local work matter, not a canonical source Event or a constraint item.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct BriefMatter {
    pub subject: String,
    pub summary: BriefItem,
    pub remaining: Vec<BriefItem>,
}

fn matter_protocol<'de, D: serde::Deserializer<'de>>(deserializer: D) -> Result<String, D::Error> {
    let value = String::deserialize(deserializer)?;
    if value != BOT_BRIEF_PROTOCOL {
        return Err(serde::de::Error::custom("Unsupported Bot brief protocol"));
    }
    Ok(value)
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BotBrief {
    pub bot_id: String,
    pub cutoff_seq: i64,
    pub status: String,
    #[serde(deserialize_with = "matter_protocol")]
    pub protocol: String,
    pub matters: Vec<BriefMatter>,
    pub markdown: String,
    pub evidence_count: usize,
    pub references: std::collections::BTreeMap<String, Vec<String>>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct MinutesOwner {
    pub session: String,
    pub tenant: Option<String>,
    pub user: Option<String>,
    pub actor: String,
    pub policy: String,
    pub cutoff: Option<i64>,
    /// Set only for automatic delivery, never by a manual preview.
    pub join: Option<String>,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Progress {
    pub revision: u64,
    pub observed: i64,
    pub extracted: i64,
    pub rendered: i64,
    pub written: usize,
    pub evidence_count: usize,
    pub fixed_count: usize,
    pub fixed_bytes: usize,
    pub visible_bytes: usize,
    pub tail: Vec<MinutesBlock>,
    pub brief: Option<BotBrief>,
    pub limited: bool,
    pub status: String,
    pub failures: u32,
    /// Only model attempts at the current checkpoint consume this budget.
    #[serde(default)]
    pub model_failures: u8,
    #[serde(default)]
    pub transport_failures: u8,
    /// View-local circuit breaker; never shared across identities or Bot jobs.
    #[serde(default)]
    pub model_resume_ms: i64,
    /// No model context may bridge an unresolved original or repeat a poison message.
    #[serde(default)]
    pub last_source_gap: i64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct MinutesJob {
    pub key: String,
    pub owner: MinutesOwner,
    pub progress: Progress,
    pub generation: i64,
    pub until: i64,
    pub due: i64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MinutesBlock {
    /// Server only. Model replies cannot mark a block as recovered.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub recovery: Option<MinutesRecovery>,
    pub markdown: String,
    pub evidence_ids: Vec<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Evidence {
    pub evidence_id: String,
    pub statement: String,
    pub statement_type: String,
    pub detail: Option<String>,
    pub source_seq: i64,
    pub sources: Vec<MinutesCitation>,
    pub context_event_ids: Vec<String>,
}

#[derive(Default, Debug, Clone)]
pub struct MinutesDelta {
    pub sources: Vec<MinutesSource>,
    pub evidence: Vec<Evidence>,
    pub fixed: Vec<MinutesBlock>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MinutesJoin {
    pub id: String,
    pub session: String,
    pub bot: String,
    pub membership: String,
    pub tenant: Option<String>,
    pub cutoff: i64,
    pub created: i64,
    pub phase: String,
    pub view: String,
}
