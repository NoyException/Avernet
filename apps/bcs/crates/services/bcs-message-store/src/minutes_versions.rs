//! Cutoff versions for minutes. Keep the radix and the visibility predicate
//! aligned with the SQLite 049 / MySQL 052 triggers and cancelled_history.
use bcs_db_api::{DbStatement, DbValue};
use bcs_domain::message_delivery::{MessageDeliveryStatus, PersistedMessageDelivery};
use std::collections::HashMap;

fn prefix_ranges(end: i64) -> impl Iterator<Item = (u32, i64, i64)> {
    (0..=60).step_by(4).filter_map(move |shift| {
        let high = end >> shift;
        let low = high & !15;
        (high > 0 && low < high).then_some((shift, low, high))
    })
}

// Split [0, end) into aligned base-16 ranges. Each nonzero digit needs one
// primary-key range of <=15 blocks, independent of cancellation density.
// Sum the counters in one statement so the two prefixes see one snapshot.
pub(super) fn version_query(env: &str, session: &str, through: i64, anchor: Option<i64>) -> DbStatement {
    let physical = through.max(anchor.unwrap_or(through));
    let mut ranges = Vec::new();
    let mut params = Vec::<DbValue>::new();
    let mut prefix = |end: i64, columns: &str| {
        for (shift, low, high) in prefix_ranges(end) {
            ranges.push(format!(
                "SELECT {columns} FROM bcs_minutes_ranges
                 WHERE env=? AND session_id=? AND shift_bits=? AND block_no>=? AND block_no<?"
            ));
            params.extend([DbValue::from(env), session.into(), i64::from(shift).into(), low.into(), high.into()]);
        }
    };
    if physical == through {
        prefix(through, "edits, visibility");
    } else {
        // Only physical mutations beyond a manual cutoff can move its Chat window.
        prefix(through, "0 AS edits, visibility");
        prefix(physical, "edits, 0 AS visibility");
    }
    if ranges.is_empty() {
        return DbStatement::new("SELECT 0 AS edits, 0 AS visibility");
    }
    DbStatement::with_params(format!(
        "SELECT CAST(COALESCE(SUM(edits),0) AS SIGNED) AS edits,
                CAST(COALESCE(SUM(visibility),0) AS SIGNED) AS visibility
         FROM ({}) AS prefixes", ranges.join(" UNION ALL ")
    ), params)
}

#[derive(Clone, Debug, Default)]
pub(super) struct MemoryVersions {
    targets: HashMap<i64, (i64, i64)>,
    changes: HashMap<(u32, i64), u64>,
}

impl MemoryVersions {
    pub fn record(&mut self, previous: Option<&PersistedMessageDelivery>, next: &PersistedMessageDelivery) {
        let counts = |row: &PersistedMessageDelivery| (
            i64::from(row.state.status == MessageDeliveryStatus::Cancelled),
            i64::from(!row.state.is_unsent_terminal()),
        );
        let old = previous.map(counts).unwrap_or_default();
        let new = counts(next);
        if old == new {
            return;
        }
        let seq = next.source_session_seq;
        let (cancelled, live) = self.targets.entry(seq).or_default();
        let hidden = *cancelled > 0 && *live == 0;
        *cancelled += new.0 - old.0;
        *live += new.1 - old.1;
        if hidden != (*cancelled > 0 && *live == 0) {
            for shift in (0..=60).step_by(4) {
                *self.changes.entry((shift, (seq - 1) >> shift)).or_default() += 1;
            }
        }
    }

    pub fn through(&self, end: i64) -> u64 {
        prefix_ranges(end)
            .flat_map(|(shift, low, high)| (low..high).map(move |block| (shift, block)))
            .filter_map(|key| self.changes.get(&key))
            .sum()
    }
}

#[test]
fn indexed_ranges_cover_the_exact_prefix_without_overlap() {
    for end in (0..=4096).chain([65535, 65536, 65537, 1 << 48, i64::MAX]) {
        let mut left = end;
        for (shift, low, high) in prefix_ranges(end) {
            assert!(high - low <= 15);
            assert_eq!(high << shift, left);
            left = low << shift;
        }
        assert_eq!(left, 0);
    }
}
