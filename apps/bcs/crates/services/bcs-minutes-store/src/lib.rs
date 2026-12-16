//! Atomic checkpoints scoped by environment and authorized view.
mod memory;
mod sql;
pub use memory::MemoryMinutesRepo;
pub use sql::SqlMinutesRepo;

use async_trait::async_trait;
use bcs_service_api::{
    ServiceError, ServiceResult, port::repo::minutes::MinutesRepoPort, types::minutes::*,
};
use sha2::{Digest, Sha256};

fn digest(data: &str) -> String {
    format!("{:x}", Sha256::digest(data))
}

fn identity(source: &MinutesSource) -> String {
    if let Some(a) = &source.activity {
        if let Some(node) = &a.node {
            if a.event != "published" && !a.run_id.is_empty() {
                let event = if a.event == "input_response" {
                    "output"
                } else {
                    &a.event
                };
                return digest(&serde_json::json!([a.run_id, node, event]).to_string());
            }
        }
    }
    digest(&source.event_id)
}

fn conflict() -> ServiceError {
    ServiceError::Conflict("Minutes lease expired".into())
}

// Construct only the empty target. The source deadline is supplied under
// the repository lock, so a renewal during model I/O cannot be lost.
fn new_view(retired: &MinutesJob, key: &str, now: i64) -> ServiceResult<MinutesJob> {
    let owner = &retired.owner;
    if owner.user.is_none() || owner.cutoff.is_some() || owner.join.is_some()
        || retired.key != owner.policy || key.is_empty() || key == retired.key
        || retired.due != i64::MAX || retired.progress.status != "expired"
    {
        return Err(conflict());
    }
    Ok(MinutesJob {
        key: key.into(),
        owner: MinutesOwner { policy: key.into(), ..owner.clone() },
        progress: Progress { status: "pending".into(), ..Default::default() },
        due: now,
        generation: 0,
        until: 0,
    })
}

fn evidence_pos(id: &str) -> ServiceResult<i64> {
    id.strip_prefix('E')
        .and_then(|s| s.parse().ok())
        .filter(|n: &i64| *n > 0 && format!("E{n}") == id)
        .ok_or_else(|| ServiceError::InternalError("Invalid minutes evidence index".into()))
}
