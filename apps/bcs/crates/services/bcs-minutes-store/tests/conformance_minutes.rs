use bcs_db_api::DbSqlFlavor;
use bcs_db_local::LocalSqliteDbPlugin;
use bcs_minutes::MinutesEngine;
use bcs_minutes_store::{MemoryMinutesRepo, SqlMinutesRepo};
use bcs_service_api::{core::minutes::*, port::repo::minutes::MinutesRepoPort, types::minutes::*};
use serde_json::json;
use std::sync::Arc;

#[path = "../../../test-support/authority_mysql_chain.rs"]
mod mysql_chain;

fn owner() -> MinutesOwner {
    MinutesOwner {
        session: "s".into(),
        tenant: None,
        user: Some("a".into()),
        actor: "human_a".into(),
        policy: "key".into(),
        cutoff: None,
        join: None,
    }
}

fn page() -> MinutesSourcePage {
    let events = [
        ("甲", "库存够，建议周五上线"),
        ("乙", "决定周五上线"),
        ("丙", "设备 <img> 未确认"),
        ("甲", "看错仓库，撤回判断"),
        ("乙", "改下周一，暂缓通知"),
    ]
    .into_iter()
    .enumerate()
    .map(|(i, (name, text))| MinutesSource {
        deferred: false,
        speaker_name: None,
        activity: None,
        seq: 41 + i as i64,
        event_id: format!("m{}", 41 + i),
        text: text.into(),
        speaker: name.into(),
        occurred_at: 100 + i as u64,
        lane: "room".into(),
        reference_readers: vec!["a".into()],
    })
    .collect();
    MinutesSourcePage {
        view_key: "key".into(),
        session_id: "s".into(),
        completed: true,
        limited_coverage: false,
        after_seq: 40,
        scanned_through_seq: 45,
        head_seq: 45,
        events,
    }
}

async fn contract(repo: Arc<dyn MinutesRepoPort>) {
    use bcs_test_support::contract::minutes::{
        minutes_core_service_contract_tests, minutes_repo_port_contract_tests,
    };
    let engine = MinutesEngine::new(repo.clone());
    minutes_repo_port_contract_tests(repo.as_ref()).await;
    minutes_core_service_contract_tests(&engine).await;
    engine.schedule("key", owner(), 100).await.unwrap();
    let old = engine.claim(100).await.unwrap().unwrap();
    assert!(engine.claim(101).await.unwrap().is_none());
    let job = engine.claim(180101).await.unwrap().unwrap();
    assert!(
        engine
            .commit(old, MinutesDelta::default(), 180102)
            .await
            .is_err()
    );
    engine
        .fail(job, MinutesFailure::Transient, 180102)
        .await
        .unwrap();
    assert!(engine.claim(185101).await.unwrap().is_none());
    let mut job = engine.claim(185102).await.unwrap().unwrap();
    job.progress.observed = 40;
    job.progress.extracted = 40;
    job.progress.rendered = 40;
    let (job, delta) = engine.ingest(&job, page()).unwrap();
    engine.commit(job, delta, 185103).await.unwrap();
    let mut later = page().events[4].clone();
    later.seq = 46;
    assert_eq!(
        repo.references("key", &later)
            .await
            .unwrap()
            .iter()
            .map(|s| s.seq)
            .collect::<std::collections::BTreeSet<_>>()
            .len(),
        5
    );
    later.reference_readers.push("foreign".into());
    assert!(repo.references("key", &later).await.unwrap().is_empty());
    // Rebuild the engine after ingestion. There is no process-local queue.
    let engine = MinutesEngine::new(repo.clone());
    for now in 185104..185110 {
        let job = engine.claim(now).await.unwrap().unwrap();
        let work = engine.prepare(&job, &page(), now).await.unwrap();
        let (next, delta) = match work {
            MinutesWork::Model(p) => {
                let reply = match &p.stage {
                    Stage::Extract { focus, .. } => {
                        assert_eq!(focus.len(), 5);
                        assert!(engine.parse(&job,&p,r#"{"evidences":[{"statement":"x","statement_type":"state","source_event_ids":["missing"],"detail":null}]}"#).is_err());
                        json!({"evidences":focus.iter().map(|s|json!({"statement":format!("{}说{}",s.speaker,s.text),
                            "statement_type":"state","source_event_ids":[s.event_id],"detail":null})).collect::<Vec<_>>()})
                    }
                    Stage::Write { updates, .. } => {
                        let mut blocks = job.progress.tail.clone();
                        for id in updates {
                            let s = page().events[id[1..].parse::<usize>().unwrap() - 1].clone();
                            blocks.push(MinutesBlock {
                                recovery: None,
                                markdown: format!("## 讨论\n\n{}说{}", s.speaker, s.text),
                                evidence_ids: vec![id.clone()],
                            });
                        }
                        if !job.progress.tail.is_empty() {
                            let omission =
                                json!({"tail_blocks":&blocks[job.progress.tail.len()..]});
                            assert!(engine.parse(&job, &p, &omission.to_string()).is_err());
                            let saved = repo.load("key").await.unwrap().unwrap();
                            assert_eq!(saved.progress.rendered, job.progress.rendered);
                            assert_eq!(saved.progress.written, job.progress.written);
                        }
                        json!({"tail_blocks":blocks})
                    }
                    _ => panic!(),
                };
                engine.parse(&job, &p, &reply.to_string()).unwrap()
            }
            MinutesWork::Commit(j, d) => (j, d),
            _ => panic!(),
        };
        engine.commit(next, delta, now).await.unwrap();
        let doc = engine.document("key", now).await.unwrap();
        let progress = repo.load("key").await.unwrap().unwrap().progress;
        assert_eq!(doc.revision, progress.revision);
        assert!(progress.rendered <= progress.extracted && progress.extracted <= progress.observed);
        assert_eq!(doc.blocks.len(), progress.fixed_count + progress.tail.len());
        for (index, block) in doc.blocks.iter().enumerate() {
            assert_eq!(block.fixed, index < progress.fixed_count);
        }
        if doc.blocks.len() == 5 {
            assert!(doc.blocks[0].fixed);
            for (i, b) in doc.blocks.iter().enumerate() {
                let c = engine
                    .citations("key", doc.revision, i)
                    .await
                    .unwrap()
                    .unwrap();
                assert_eq!(c[0].seq, 41 + i as i64);
                assert!(b.markdown.contains(&c[0].speaker));
            }
            assert!(
                engine
                    .citations("key", doc.revision - 1, 0)
                    .await
                    .unwrap()
                    .is_none()
            );
        }
        if doc.status == "complete" {
            break;
        }
    }
    let doc = engine.document("key", 185110).await.unwrap();
    assert_eq!(doc.status, "complete");
    assert_eq!(doc.blocks.len(), 5);
    assert!(doc.blocks.iter().all(|block| block.fixed));
    assert_eq!(repo.load("key").await.unwrap().unwrap().progress.rendered, 45);

    // A renewal during the model call keeps the claim. Expiry without a
    // renewal pauses at the last checkpoint, even if a POST races release.
    let at = 190000;
    let human = MinutesOwner { policy: "observer".into(), ..owner() };
    engine.schedule("observer", human.clone(), at).await.unwrap();
    let old = engine.claim(at + OBSERVATION_MS - 1000).await.unwrap().unwrap();
    let extended = old.until - 800;
    engine.schedule("observer", human.clone(), extended).await.unwrap();
    let reply_at = old.until + 1;
    assert!(engine.check_observation(&old, reply_at).await.is_ok());
    engine.commit(old, MinutesDelta::default(), reply_at).await.unwrap();
    // Take a fresh lease just before the extended deadline.
    let deadline = extended + OBSERVATION_MS;
    let active = engine.claim(deadline - 1).await.unwrap().unwrap();
    assert_eq!(engine.check_observation(&active, deadline).await, Err(MinutesFailure::Paused));
    engine.schedule("observer", human.clone(), deadline).await.unwrap();
    engine.fail(active.clone(), MinutesFailure::Paused, deadline).await.unwrap();
    let renewed = engine.claim(deadline).await.unwrap().unwrap();
    assert_eq!(renewed.progress.failures, 0);
    repo.release(&active).await.unwrap();
    assert!(engine.claim(deadline).await.unwrap().is_none(), "stale release must not clear a newer lease");
    engine.fail(renewed, MinutesFailure::Revoked, deadline).await.unwrap();

    let auto = MinutesOwner { cutoff: Some(45), join: Some("old".into()), ..owner() };
    engine.schedule("old-join", auto.clone(), 189990).await.unwrap();
    let revoked = engine.claim(189990).await.unwrap().unwrap();
    engine.fail(revoked, MinutesFailure::Revoked, 189991).await.unwrap();
    engine.schedule("old-join", auto, 189992).await.unwrap();
    assert!(engine.claim(189992).await.unwrap().is_none());

    for (key, automatic) in [("join", true), ("preview", false)] {
        let bound = MinutesOwner {
            cutoff: Some(45),
            join: automatic.then(|| "id".into()),
            ..owner()
        };
        engine.schedule(key, bound.clone(), 190000).await.unwrap();
        let job = engine.claim(190000).await.unwrap().unwrap();
        assert_eq!(job.key, key);
        engine
            .fail(job, MinutesFailure::Transient, 190001)
            .await
            .unwrap();
        engine.schedule(key, bound.clone(), 190002).await.unwrap();
        assert_eq!(engine.brief(key).await.unwrap().unwrap().status, "retrying");
        assert!(engine.claim(190003).await.unwrap().is_none());
        let job = engine.claim(195001).await.unwrap().unwrap();
        engine
            .fail(job, MinutesFailure::Capacity, 195002)
            .await
            .unwrap();
        assert_eq!(engine.brief(key).await.unwrap().unwrap().status, "blocked");
        engine.schedule(key, bound.clone(), 195003).await.unwrap();
        let preview = engine.brief(key).await.unwrap().unwrap();
        assert_eq!(preview.cutoff_seq, 45);
        assert_eq!(
            preview.status,
            if automatic { "blocked" } else { "pending" }
        );
        let retry = engine.claim(195003).await.unwrap();
        assert_eq!(retry.is_some(), !automatic);
        if let Some(mut job) = retry {
            job.progress.observed = 40;
            let (job, delta) = engine.ingest(&job, page()).unwrap();
            engine.commit(job, delta, 195004).await.unwrap();
            let old = engine.claim(195005).await.unwrap().unwrap();
            assert_eq!(repo.focus(key, 0).await.unwrap().len(), 5);
            engine.fail(old.clone(), MinutesFailure::Revoked, 195006).await.unwrap();
            assert!(engine.brief(key).await.unwrap().is_none());
            let stranger = MinutesOwner { user: Some("other".into()), ..bound.clone() };
            engine.schedule(key, stranger, 195007).await.unwrap();
            assert!(engine.claim(195007).await.unwrap().is_none());
            let (one, two) = tokio::join!(
                engine.schedule(key, bound.clone(), 195008),
                engine.schedule(key, bound.clone(), 195008),
            );
            one.unwrap();
            two.unwrap();
            let restarted = engine.claim(195008).await.unwrap().unwrap();
            assert!(restarted.generation > old.generation);
            assert_eq!(restarted.progress.observed, 0);
            assert!(repo.focus(key, 0).await.unwrap().is_empty());
            assert!(engine.commit(old, MinutesDelta::default(), 195009).await.is_err());
            assert!(engine.claim(195010).await.unwrap().is_none());
            engine.fail(restarted, MinutesFailure::Revoked, 195011).await.unwrap();
        }
    }
    view_transfer(repo.as_ref(), &engine).await;
}

#[tokio::test]
async fn memory_checkpoint() {
    contract(Arc::new(MemoryMinutesRepo::default())).await;
}

#[tokio::test]
async fn sqlite_checkpoint() {
    let db = Arc::new(LocalSqliteDbPlugin::new().unwrap());
    bcs_db_migrations::run_sqlite_migrations(db.as_ref())
        .await
        .unwrap();
    contract(Arc::new(SqlMinutesRepo::new(
        db,
        "dev".into(),
        DbSqlFlavor::Sqlite,
    )))
    .await;
}

#[tokio::test]
#[ignore = "requires an empty disposable BCS_TEST_MYSQL_URL"]
async fn mysql_checkpoint() {
    let db = mysql_chain::MysqlConformanceDb::open_empty().await;
    db.apply_full_migration_chain().await;
    contract(Arc::new(SqlMinutesRepo::new(
        db.plugin.clone(),
        "dev".into(),
        DbSqlFlavor::Mysql,
    )))
    .await;
    db.close().await;
}

#[tokio::test]
async fn conformance_join_state() {
    use bcs_minutes::JoinService;
    use bcs_service_api::{Participant, ParticipantRole, port::repo::SessionRepoPort};
    use bcs_session_store::MemorySessionRepo;
    let sessions = Arc::new(MemorySessionRepo::new());
    let s = sessions.create("g", Default::default()).await.unwrap();
    let joins = JoinService::new(sessions.clone().minutes_joins().unwrap());
    joins.policy(&s.id, None, Some(true)).await.unwrap();
    sessions
        .add_participant(&s.id, Participant::bot("new", ParticipantRole::Worker))
        .await
        .unwrap();
    let j = joins.pending(0).await.unwrap().unwrap();
    bcs_test_support::contract::minutes::minutes_join_core_service_contract_tests(&joins, &j).await;
}

struct Meter {
    db: LocalSqliteDbPlugin,
    counts: std::sync::Mutex<[usize; 5]>,
}

impl Meter {
    fn take(&self) -> [usize; 5] {
        std::mem::take(&mut *self.counts.lock().unwrap())
    }
}

use bcs_db_api::{
    DbExecuteResult, DbHealth, DbPlugin, DbResult, DbRow, DbStatement, DbTransactionStep,
    DbTransactionStepResult,
};
#[async_trait::async_trait]
impl DbPlugin for Meter {
    async fn query(&self, s: DbStatement) -> DbResult<Vec<DbRow>> {
        let rows = self.db.query(s).await?;
        let mut counts = self.counts.lock().unwrap();
        counts[0] += 1;
        counts[1] += rows.len();
        Ok(rows)
    }
    async fn execute(&self, s: DbStatement) -> DbResult<DbExecuteResult> {
        self.counts.lock().unwrap()[2] += 1;
        self.db.execute(s).await
    }
    async fn transaction(
        &self,
        steps: Vec<DbTransactionStep>,
    ) -> DbResult<Vec<DbTransactionStepResult>> {
        {
            let mut counts = self.counts.lock().unwrap();
            counts[3] += 1;
            counts[4] += steps.len();
        }
        self.db.transaction(steps).await
    }
    async fn health_check(&self) -> DbResult<DbHealth> {
        self.db.health_check().await
    }
}

#[tokio::test]
async fn sqlite_bounded_roundtrips_and_interrupted_write_recovery() {
    let db = Arc::new(Meter {
        db: LocalSqliteDbPlugin::new().unwrap(),
        counts: Default::default(),
    });
    bcs_db_migrations::run_sqlite_migrations(&db.db)
        .await
        .unwrap();
    let repository = || Arc::new(SqlMinutesRepo::new(db.clone(), "dev".into(), DbSqlFlavor::Sqlite));
    let engine = MinutesEngine::new(repository());
    assert!(engine.claim(1).await.unwrap().is_none());
    assert_eq!(db.take(), [1, 0, 0, 0, 0]);
    engine.schedule("key", owner(), 2).await.unwrap();
    let job = engine.claim(3).await.unwrap().unwrap();
    assert_eq!(db.take(), [1, 1, 2, 0, 0]);
    let mut batch = page();
    batch.after_seq = 0;
    batch.scanned_through_seq = 20;
    batch.head_seq = 20;
    batch.events = (1..=20)
        .map(|seq| MinutesSource {
            seq,
            event_id: format!("m{seq}"),
            ..batch.events[0].clone()
        })
        .collect();
    let (job, delta) = engine.ingest(&job, batch.clone()).unwrap();
    db.db.execute(DbStatement::with_params(
        "CREATE TRIGGER minutes_fault BEFORE INSERT ON bcs_minutes_rows BEGIN SELECT RAISE(ABORT,'fault'); END",
        vec![])).await.unwrap();
    assert!(engine.commit(job, delta, 4).await.is_err());
    assert_eq!(db.take(), [0, 0, 0, 1, 2]);
    drop(engine);
    let reopened = repository();
    assert_eq!(reopened.load("key").await.unwrap().unwrap().progress.observed, 0);
    let recovered = MinutesEngine::new(reopened);
    assert!(recovered.claim(6).await.unwrap().is_none());
    db.db
        .execute(DbStatement::with_params(
            "DROP TRIGGER minutes_fault",
            vec![],
        ))
        .await
        .unwrap();
    let job = recovered.claim(180004).await.unwrap().unwrap();
    db.take();
    let (job, delta) = recovered.ingest(&job, batch.clone()).unwrap();
    recovered.commit(job, delta, 180005).await.unwrap();
    assert_eq!(db.take(), [0, 0, 0, 1, 2]);
    let job = recovered.claim(180006).await.unwrap().unwrap();
    db.take();
    let MinutesWork::Model(prompt) = recovered.prepare(&job, &batch, 180007).await.unwrap() else {
        panic!()
    };
    assert!(matches!(prompt.stage, Stage::Extract { through: 5, .. }));
    assert_eq!(db.take(), [3, 6, 0, 0, 0]);
}

#[tokio::test]
async fn automatic_brief_rejects_oversize_history_before_extraction() {
    let engine = MinutesEngine::new(Arc::new(MemoryMinutesRepo::default()));
    engine
        .schedule(
            "key",
            MinutesOwner {
                cutoff: Some(20),
                join: Some("j".into()),
                ..owner()
            },
            0,
        )
        .await
        .unwrap();
    let job = engine.claim(0).await.unwrap().unwrap();
    let mut batch = page();
    batch.after_seq = 0;
    batch.scanned_through_seq = 20;
    batch.head_seq = 20;
    batch.events = (1..=16)
        .map(|seq| MinutesSource {
            seq,
            event_id: format!("m{seq}"),
            text: "a".repeat(32768),
            ..batch.events[0].clone()
        })
        .collect();
    assert!(engine.ingest(&job, batch.clone()).is_ok());
    batch.events.push(MinutesSource {
        seq: 17,
        event_id: "overflow".into(),
        text: "b".into(),
        ..batch.events[0].clone()
    });
    assert!(matches!(
        engine.ingest(&job, batch),
        Err(MinutesFailure::Capacity)
    ));
    assert!(matches!(
        engine.ingest(
            &MinutesJob {
                owner: MinutesOwner {
                    cutoff: Some(2001),
                    ..job.owner.clone()
                },
                ..job
            },
            MinutesSourcePage {
                after_seq: 0,
                scanned_through_seq: 20,
                head_seq: 2001,
                events: vec![],
                ..page()
            }
        ),
        Err(MinutesFailure::Capacity)
    ));
}

#[tokio::test]
async fn sqlite_preview_restart_rolls_back_when_old_rows_cannot_be_removed() {
    let db = Arc::new(LocalSqliteDbPlugin::new().unwrap());
    bcs_db_migrations::run_sqlite_migrations(db.as_ref()).await.unwrap();
    let repo = Arc::new(SqlMinutesRepo::new(db.clone(), "dev".into(), DbSqlFlavor::Sqlite));
    let engine = MinutesEngine::new(repo.clone());
    let preview = MinutesOwner { cutoff: Some(45), ..owner() };
    engine.schedule("key", preview.clone(), 1).await.unwrap();
    let mut job = engine.claim(1).await.unwrap().unwrap();
    job.progress.observed = 40;
    let (job, delta) = engine.ingest(&job, page()).unwrap();
    engine.commit(job, delta, 2).await.unwrap();
    let job = engine.claim(3).await.unwrap().unwrap();
    engine.fail(job, MinutesFailure::Revoked, 4).await.unwrap();
    let expired = repo.load("key").await.unwrap().unwrap();

    db.execute(DbStatement::new(
        "CREATE TRIGGER fail_purge BEFORE DELETE ON bcs_minutes_rows
         BEGIN SELECT RAISE(ABORT,'fault'); END"
    )).await.unwrap();
    assert!(engine.schedule("key", preview.clone(), 5).await.is_err());
    let still = repo.load("key").await.unwrap().unwrap();
    assert_eq!(still.generation, expired.generation);
    assert_eq!(still.progress.status, "expired");
    assert!(engine.claim(6).await.unwrap().is_none());
    assert_eq!(repo.focus("key", 0).await.unwrap().len(), 5);

    db.execute(DbStatement::new("DROP TRIGGER fail_purge")).await.unwrap();
    engine.schedule("key", preview, 7).await.unwrap();
    assert_eq!(engine.claim(7).await.unwrap().unwrap().progress.observed, 0);
    assert!(repo.focus("key", 0).await.unwrap().is_empty());
}

async fn view_transfer(repo: &dyn MinutesRepoPort, engine: &MinutesEngine) {
    let change = || MinutesFailure::ViewChanged("fresh".into());
    // Reopen the completed document above. Its sources, evidence and fixed
    // blocks make accidental cross-view reuse observable.
    let now = 6_000_000;
    engine.schedule("key", owner(), now).await.unwrap();
    let prior = engine.claim(now).await.unwrap().unwrap();
    assert_eq!(prior.key, "key");
    assert_eq!(prior.progress.fixed_count, 5);
    assert_eq!(prior.progress.evidence_count, 5);
    assert_eq!(repo.focus("key", 0).await.unwrap().len(), 5);

    engine.schedule("key", owner(), now + 1).await.unwrap();
    engine.fail(prior.clone(), change(), now + 2).await.unwrap();
    let fresh = repo.load("fresh").await.unwrap().unwrap();
    assert_eq!(fresh.until, now + 1 + OBSERVATION_MS);
    assert_eq!(fresh.owner, MinutesOwner { policy: "fresh".into(), ..owner() });
    assert_eq!(fresh.progress.observed, 0);
    assert_eq!(fresh.progress.evidence_count, 0);
    assert!(repo.focus("fresh", 0).await.unwrap().is_empty());
    assert!(engine.document("fresh", now + 2).await.unwrap().blocks.is_empty());
    assert_eq!(repo.load("key").await.unwrap().unwrap().progress.status, "expired");
    assert!(engine.commit(prior.clone(), MinutesDelta::default(), now + 3).await.is_err());
    assert!(engine.fail(prior, MinutesFailure::ViewChanged("stale".into()), now + 4).await.is_err());
    assert!(repo.load("stale").await.unwrap().is_none());

    // A renewal serialized after retirement wakes the old key for another
    // authorization. The destination may already have a longer observation.
    let target = engine.claim(now + 5).await.unwrap().unwrap();
    assert_eq!(target.key, "fresh");
    engine.schedule("key", owner(), now + 6).await.unwrap();
    let repeat = engine.claim(now + 7).await.unwrap().unwrap();
    assert_eq!(repeat.key, "key");
    engine.schedule("fresh", fresh.owner, now + 8).await.unwrap();
    engine.fail(repeat, change(), now + 9).await.unwrap();
    let current = repo.load("fresh").await.unwrap().unwrap();
    assert_eq!(current.until, now + 8 + OBSERVATION_MS);
    assert_eq!(current.generation, target.generation);
    assert!(engine.claim(now + 10).await.unwrap().is_none());
    engine.fail(target, MinutesFailure::Revoked, now + 11).await.unwrap();
}

#[tokio::test]
async fn sqlite_view_transfer_rolls_back_retirement_on_target_failure() {
    let db = Arc::new(LocalSqliteDbPlugin::new().unwrap());
    bcs_db_migrations::run_sqlite_migrations(db.as_ref()).await.unwrap();
    let repo = Arc::new(SqlMinutesRepo::new(db.clone(), "dev".into(), DbSqlFlavor::Sqlite));
    let engine = MinutesEngine::new(repo.clone());
    engine.schedule("key", owner(), 1).await.unwrap();
    let job = engine.claim(2).await.unwrap().unwrap();
    engine.schedule("key", owner(), 3).await.unwrap();
    db.execute(DbStatement::new(
        "CREATE TRIGGER fail_move BEFORE INSERT ON bcs_minutes_jobs
         WHEN NEW.view_key='next' BEGIN SELECT RAISE(ABORT,'fault'); END"
    )).await.unwrap();
    let change = || MinutesFailure::ViewChanged("next".into());
    assert!(engine.fail(job.clone(), change(), 4).await.is_err());
    let restored = repo.load("key").await.unwrap().unwrap();
    assert_eq!(restored.generation, job.generation);
    assert_eq!(restored.progress.status, "pending");
    assert_eq!(restored.until, OBSERVATION_MS + 3);
    assert!(repo.load("next").await.unwrap().is_none());
    db.execute(DbStatement::new("DROP TRIGGER fail_move")).await.unwrap();
    engine.fail(job, change(), 5).await.unwrap();
    assert_eq!(repo.load("next").await.unwrap().unwrap().until, OBSERVATION_MS + 3);
}

#[path = "conformance_minutes/recovery.rs"]
mod recovery;
