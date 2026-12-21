use super::*;
use bcs_domain::{DeliveryType, MessageOwnerFilter, MessageQuery, MessageVisibilityDomain, NewMessage, SenderType};
use bcs_domain::message_delivery::{DeliveryFlowKind, MessageDeliveryStatus as S};
use bcs_service_api::port::repo::MessageRepoPort;
use bcs_service_api::port::repo::message_delivery::{AdmitMessageDeliveries, DeliveryAdmissionTarget, DeliveryCompareAndSet, MessageDeliveryRepoPort};

async fn contract<R: MessageRepoPort + MessageDeliveryRepoPort>(repo: &R) {
    let session = "contract-group:abcd1234";
    let cases: Vec<(Vec<(S, bool)>, bool)> = vec![
        (vec![(S::Cancelled, false)], false),
        (vec![(S::Cancelled, false), (S::Queued, false)], true),
        (vec![(S::Cancelled, false), (S::Cancelled, true)], true),
        (vec![(S::Cancelled, false), (S::DiscardedContext, false)], false),
        (vec![(S::Cancelled, false), (S::Completed, true)], true),
        (vec![(S::Cancelled, false), (S::Unknown, false)], true),
        (vec![(S::Cancelled, false), (S::Bound, false)], true),
        (vec![(S::Expired, false)], true),
        (vec![(S::Completed, true), (S::DiscardedContext, false)], true),
        (vec![(S::Cancelled, false), (S::RejectedCapacity, false)], false),
        (vec![], true), // Legacy canonical message without managed deliveries.
    ];
    let mut expected = Vec::new();
    for (index, (states, visible)) in cases.into_iter().enumerate() {
        let id = format!("message-{index}");
        let admitted = repo.admit(AdmitMessageDeliveries {
            display_message: None, message_id: id.clone(),
            message: NewMessage {
                group_id: "contract-group".into(), session_id: session.into(),
                sender_id: "human_a".into(), sender_type: SenderType::Human,
                message_type: "chat".into(), content: serde_json::json!({"text":"duplicate content"}),
                client_msg_id: Some(format!("client-{index}")), owner_bot_id: None,
                visibility_domain: MessageVisibilityDomain::Chat, audience: None,
                created_at: index as u64 + 1, run_id: String::new(),
            },
            flow_kind: DeliveryFlowKind::Group, now_ms: 1, expire_at_ms: None, event: None,
            targets: states.iter().enumerate().map(|(target, _)| DeliveryAdmissionTarget {
                target_bot_id: format!("bot-{target}"), kind: DeliveryType::Send,
                max_queued: 100, semantic_projection_json: serde_json::json!({"version":1}),
                run_id: None, rejection: None,
            }).collect(),
        }).await.unwrap();
        let changes = admitted.deliveries.into_iter().zip(states).map(|(mut delivery, (status, sent))| {
            let expected_state_version = delivery.state.state_version;
            delivery.state.status = status;
            delivery.state.may_have_been_sent = sent;
            delivery.state.state_version += 1;
            DeliveryCompareAndSet { expected_state_version, delivery }
        }).collect();
        let before = repo.minutes_epoch(session, i64::MAX, None).await.unwrap();
        // A manual preview can precede the join anchor. Later delivery status
        // changes cannot alter the physical positions counted by that window.
        let cutoff = index as i64;
        let earlier = repo.minutes_epoch(session, cutoff, Some(2000)).await.unwrap();
        repo.commit_transition(changes, None).await.unwrap();
        assert_eq!(before == repo.minutes_epoch(session, i64::MAX, None).await.unwrap(), visible, "{id}");
        assert_eq!(earlier, repo.minutes_epoch(session, cutoff, Some(2000)).await.unwrap(), "{id}");
        assert!(repo.get_message_by_id(session, &id).await.unwrap().is_some(), "raw message must be retained");
        if visible { expected.push(id); }
    }
    let minutes = repo.scan_minutes_sources(session, 0, 11, 20).await.unwrap();
    assert_eq!(minutes.iter().map(|m| m.message_id.clone()).collect::<Vec<_>>(), expected);
    expected.reverse();
    let mut found = Vec::new();
    let mut before = None;
    loop {
        let page = repo.list_session_history(session, MessageOwnerFilter::Any, None, None, before, 2).await.unwrap();
        found.extend(page.messages.iter().map(|m| m.message_id.clone()));
        if !page.has_more { break; }
        assert_eq!(page.messages.len(), 2, "filter before LIMIT, never return an empty middle page");
        before = page.next_cursor;
    }
    assert_eq!(found, expected);
    let page = repo.query_messages(MessageQuery {
        group_id: "contract-group".into(), session_id: session.into(), cursor: None, limit: 100,
        keyword: None, sender_id: None, message_type: None, owner_filter: MessageOwnerFilter::Any,
        time_range: None, visible_from_seq: None, human_view: None,
    }).await.unwrap();
    assert_eq!(page.messages.iter().map(|m| m.message_id.clone()).collect::<Vec<_>>(), expected);
}

#[tokio::test]
async fn memory_cancelled_queue_messages_do_not_reappear_after_refresh() {
    contract(&MemoryMessageRepo::new()).await;
}

#[tokio::test]
async fn sqlite_cancelled_queue_messages_do_not_reappear_after_refresh() {
    let db = sqlite_db().await;
    let repo = MySqlMessageStore::sqlite(db.clone(), "dev".into());
    contract(&repo).await;
    mutation_contract(&repo, db.as_ref()).await;
}

struct QueryProbe {
    inner: Arc<dyn DbPlugin>,
    queries: std::sync::Mutex<Vec<DbStatement>>,
    returned: std::sync::atomic::AtomicUsize,
}

#[async_trait::async_trait]
impl DbPlugin for QueryProbe {
    async fn query(&self, statement: DbStatement) -> bcs_db_api::DbResult<Vec<bcs_db_api::DbRow>> {
        self.queries.lock().unwrap().push(statement.clone());
        let rows = self.inner.query(statement).await?;
        self.returned.fetch_add(rows.len(), std::sync::atomic::Ordering::SeqCst);
        Ok(rows)
    }
    async fn execute(&self, _: DbStatement) -> bcs_db_api::DbResult<bcs_db_api::DbExecuteResult> { panic!("history is read only") }
    async fn transaction(&self, _: Vec<bcs_db_api::DbTransactionStep>) -> bcs_db_api::DbResult<Vec<bcs_db_api::DbTransactionStepResult>> { panic!("history is read only") }
    async fn health_check(&self) -> bcs_db_api::DbResult<bcs_db_api::DbHealth> { self.inner.health_check().await }
}

#[tokio::test]
async fn sqlite_cancellation_history_is_one_indexed_query_and_storage_failures_propagate() {
    let db = sqlite_db().await;
    contract(&MySqlMessageStore::sqlite(db.clone(), "dev".into())).await;
    let probe = Arc::new(QueryProbe { inner: db.clone(), queries: Default::default(), returned: Default::default() });
    let reader = MySqlMessageStore::sqlite(probe.clone(), "dev".into());
    reader.list_session_history("contract-group:abcd1234", MessageOwnerFilter::Any, None, None, None, 100).await.unwrap();
    let queries = probe.queries.lock().unwrap().clone();
    assert_eq!(queries.len(), 1, "no per-message DB lookups");
    let plan = db.query(DbStatement::with_params(format!("EXPLAIN QUERY PLAN {}", queries[0].sql()), queries[0].params().to_vec())).await.unwrap();
    let detail = plan.iter().map(|row| bcs_db_api::db_get_column::<String>(row, "detail").unwrap()).collect::<Vec<_>>().join("; ");
    // Either per-message index serves the aggregate; the Session-scoped one
    // (043) matches all three equality columns of the correlated subquery.
    assert_eq!(detail.matches("idx_delivery_source").count() + detail.matches("idx_delivery_session_message").count(), 1,
        "the per-message delivery aggregate must be indexed: {detail}");
    assert!(!detail.contains("SCAN history_delivery"), "{detail}");
    db.execute(DbStatement::new("DROP TABLE bcs_message_deliveries")).await.unwrap();
    assert!(reader.list_session_history("contract-group:abcd1234", MessageOwnerFilter::Any, None, None, None, 100).await.is_err());
}

#[path = "../../../../test-support/authority_mysql_chain.rs"]
mod mysql_chain;

#[tokio::test]
#[ignore = "requires an empty disposable BCS_TEST_MYSQL_URL"]
async fn mysql_cancellation_epoch_tracks_display_history() {
    use bcs_service_api::port::repo::{NewSessionParams, SessionRepoPort};
    let db = mysql_chain::MysqlConformanceDb::open_empty().await;
    db.apply_full_migration_chain().await;
    bcs_session_store::MySqlSessionStore::new(db.plugin.clone(), "dev".into())
        .create("contract-group", NewSessionParams {
            id: Some("contract-group:abcd1234".into()), ..Default::default()
        }).await.unwrap();
    let repo = MySqlMessageStore::new(db.plugin.clone(), "dev".into());
    contract(&repo).await;
    mutation_contract(&repo, db.plugin.as_ref()).await;
    db.close().await;
}

async fn mutation_contract(repo: &MySqlMessageStore, db: &dyn DbPlugin) {
    let session = "contract-group:abcd1234";
    let cutoff = repo.minutes_epoch(session, 10, None).await.unwrap();
    let mut version = repo.minutes_epoch(session, i64::MAX, None).await.unwrap();
    let mut anchored = repo.minutes_epoch(session, 10, Some(11)).await.unwrap();
    for mutation in ["UPDATE bcs_messages SET content='{}'", "DELETE FROM bcs_messages"] {
        db.execute(DbStatement::new(format!(
            "{mutation} WHERE env='dev' AND session_id='{session}' AND session_seq=11"
        ))).await.unwrap();
        let next = repo.minutes_epoch(session, i64::MAX, None).await.unwrap();
        assert_ne!(version, next);
        assert_eq!(repo.minutes_epoch(session, 10, None).await.unwrap(), cutoff);
        let updated = repo.minutes_epoch(session, 10, Some(11)).await.unwrap();
        assert_ne!(updated, anchored, "physical mutations can shift an anchored window");
        anchored = updated;
        version = next;
    }
}

#[tokio::test]
async fn metadata_reads_one_indexed_version_even_for_dense_cancellations() {
    use std::sync::atomic::Ordering;
    let db = sqlite_db().await;
    let probe = Arc::new(QueryProbe {
        inner: db.clone(), queries: Default::default(), returned: Default::default(),
    });
    let reader = MySqlMessageStore::sqlite(probe.clone(), "dev".into());
    let session = "dense";
    db.execute(DbStatement::new(
        "WITH RECURSIVE x(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM x WHERE n<2000)
         INSERT INTO bcs_messages(message_id, group_id, session_id, session_seq, env,
             sender_id, sender_type, message_type, content, created_at)
         SELECT 'm'||n,'g','dense',n,'dev','bot','bot','chat','{}',n FROM x"
    )).await.unwrap();
    let base = reader.minutes_epoch(session, 2000, None).await.unwrap();
    for (lo, hi) in [(0,0), (0,200), (200,2000)] {
        for (target, status) in [("a","completed"), ("b","cancelled")] {
            db.execute(DbStatement::new(format!(
                "INSERT INTO bcs_message_deliveries (
                    env,delivery_id,source_message_id,source_session_seq,session_id,group_id,
                    target_bot_id,flow_kind,kind,status,state_version,may_have_been_sent,
                    available_at_ms,created_at_ms,updated_at_ms,attempt_no,semantic_projection_json)
                 SELECT 'dev','{target}'||session_seq,message_id,session_seq,session_id,'g',
                    '{target}','group','send','{status}',0,0,0,0,0,0,'{{}}' FROM bcs_messages
                 WHERE session_id='dense' AND session_seq>{lo} AND session_seq<={hi}"
            ))).await.unwrap();
        }
        probe.queries.lock().unwrap().clear();
        probe.returned.store(0, Ordering::SeqCst);
        for _ in 0..2 {
            assert_eq!(reader.minutes_epoch(session, 2000, None).await.unwrap(), base);
        }
        assert_eq!(probe.queries.lock().unwrap().len(), 2);
        assert_eq!(probe.returned.load(Ordering::SeqCst), 2);
    }

    // Populate all ranges with actual changes, including both sides of the
    // cutoff. A single aggregate result alone would not prove bounded work.
    db.execute(DbStatement::new(
        "DELETE FROM bcs_message_deliveries WHERE session_id='dense' AND target_bot_id='a'"
    )).await.unwrap();
    for cutoff in [0, 1, 15, 16, 17, 255, 256, 257, 1999, 2000, 2001] {
        assert_eq!(reader.minutes_epoch(session, cutoff, Some(2000)).await.unwrap(),
            format!("v3:0:{}", cutoff.min(2000)));
    }
    assert_eq!(reader.minutes_epoch(session, 2000, None).await.unwrap(), "v3:0:2000");
    let query = probe.queries.lock().unwrap().last().unwrap().clone();
    let plan = db.query(DbStatement::with_params(
        format!("EXPLAIN QUERY PLAN {}", query.sql()), query.params().to_vec()
    )).await.unwrap();
    let detail = plan.iter().map(|row| bcs_db_api::db_get_column::<String>(row, "detail").unwrap())
        .collect::<Vec<_>>().join(" / ");
    // 2000 = 0x7d0. Two indexed ranges of 7 and 13 blocks.
    assert_eq!(detail.matches("SEARCH bcs_minutes_ranges").count(), 2, "{detail}");
    assert_eq!(detail.matches("block_no>? AND block_no<?").count(), 2, "{detail}");
    assert!(!detail.contains("SCAN bcs_minutes"), "{detail}");
    db.execute(DbStatement::new("DROP TABLE bcs_minutes_ranges")).await.unwrap();
    assert!(reader.minutes_epoch(session, 2000, None).await.is_err());
}
