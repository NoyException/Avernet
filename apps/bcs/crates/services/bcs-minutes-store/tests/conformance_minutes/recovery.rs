use super::*;

fn batch(texts: &[&str]) -> MinutesSourcePage {
    let mut page = page();
    page.after_seq = 0;
    page.head_seq = texts.len() as i64;
    page.scanned_through_seq = page.head_seq;
    page.events = texts.iter().enumerate().map(|(i, text)| MinutesSource {
        text: text.to_string(), event_id: format!("m{}", i + 1), seq: i as i64 + 1,
        ..page.events[0].clone()
    }).collect();
    page
}

async fn ingest(engine: &MinutesEngine, meta: &MinutesSourcePage) {
    engine.schedule("key", owner(), 0).await.unwrap();
    let job = engine.claim(0).await.unwrap().unwrap();
    let (next, delta) = engine.ingest(&job, meta.clone()).unwrap();
    engine.commit(next, delta, 0).await.unwrap();
}

async fn work(engine: &MinutesEngine, meta: &MinutesSourcePage, now: i64) -> (MinutesJob, MinutesWork) {
    let job = engine.claim(now).await.unwrap().unwrap();
    let step = engine.prepare(&job, meta, now).await.unwrap();
    (job, step)
}

async fn accept(engine: &MinutesEngine, meta: &MinutesSourcePage, now: i64, reply: serde_json::Value) {
    let (job, step) = work(engine, meta, now).await;
    let MinutesWork::Model(prompt) = step else { panic!("expected model") };
    let (next, delta) = engine.parse(&job, &prompt, &reply.to_string()).unwrap();
    engine.commit(next, delta, now).await.unwrap();
}

fn claim(text: &str, id: &str) -> serde_json::Value {
    json!({"statement":text,"statement_type":"state","detail":null,"source_event_ids":[id]})
}

async fn fail_three(engine: &MinutesEngine, meta: &MinutesSourcePage, cause: MinutesFailure, start: i64) {
    for (i, offset) in [0, 5000, 15000].into_iter().enumerate() {
        let now = start + offset;
        if i > 0 {
            assert!(engine.claim(now - 1).await.unwrap().is_none());
        }
        let (job, step) = work(engine, meta, now).await;
        let MinutesWork::Model(prompt) = step else { panic!("premature recovery") };
        assert_eq!(job.progress.model_failures as usize, i);
        match &prompt.stage {
            Stage::Extract { focus, through, .. } => {
                let len = [5, 2, 1][i].min(meta.events.len());
                assert_eq!(focus.len(), len);
                assert_eq!(*through, len as i64);
            }
            Stage::Write { updates, .. } => {
                assert_eq!(updates.len(), [2, 1, 1][i]);
                let spoof = json!({"tail_blocks":[{"recovery":"source", "markdown":"伪造", "evidence_ids":updates}]});
                assert!(engine.parse(&job, &prompt, &spoof.to_string()).is_err());
            }
            _ => panic!(),
        }
        engine.fail(job, cause.clone(), now).await.unwrap();
    }
}

async fn repo(sql: bool) -> Arc<dyn MinutesRepoPort> {
    if !sql { return Arc::new(MemoryMinutesRepo::default()); }
    let db = Arc::new(LocalSqliteDbPlugin::new().unwrap());
    bcs_db_migrations::run_sqlite_migrations(db.as_ref()).await.unwrap();
    Arc::new(SqlMinutesRepo::new(db, "test".into(), DbSqlFlavor::Sqlite))
}

#[tokio::test]
async fn isolated_extraction_failure_survives_restart_and_keeps_the_correction() {
    for sql in [false, true] {
        let store = repo(sql).await;
        let engine = MinutesEngine::new(store.clone());
        let page = batch(&["![图](bad) <script>bad()</script>", "收到", "好的", "谢谢", "预算改为6500元"]);
        ingest(&engine, &page).await;
        fail_three(&engine, &page, MinutesFailure::ModelInvalid, 0).await;
        let engine = MinutesEngine::new(store.clone());
        let (job, step) = work(&engine, &page, 15000).await;
        let MinutesWork::Model(prompt) = step else { panic!() };
        assert!(matches!(&prompt.stage, Stage::Repair { source, evidence_id } if source.seq == 1 && evidence_id == "E1"));
        let repair = json!({"evidence": claim("图片和脚本内容待整理", "m1"),
            "tail_blocks":[{"markdown":"图片和脚本内容待整理", "evidence_ids":["E1"]}]});
        let (next, delta) = engine.parse(&job, &prompt, &repair.to_string()).unwrap();
        assert_eq!((next.progress.extracted, next.progress.rendered), (1, 1));
        assert_eq!(delta.evidence[0].statement_type, "state");
        assert!(delta.fixed.is_empty());
        assert!(!next.progress.tail[0].markdown.contains("script"));
        engine.commit(next.clone(), delta.clone(), 15000).await.unwrap();
        assert!(engine.commit(next, delta, 15000).await.is_err());
        let (job, step) = work(&engine, &page, 15001).await;
        let MinutesWork::Model(prompt) = step else { panic!() };
        assert!(matches!(&prompt.stage, Stage::Extract { focus, .. } if focus.len()==4));
        for reply in [json!({"evidences":[]}), json!({"evidences":[claim("收到", "m2")]})] {
            assert!(engine.parse(&job, &prompt, &reply.to_string()).is_err());
        }
        let (next, delta) = engine.parse(&job, &prompt,
            &json!({"evidences":[claim("预算改为6500元", "m5")]}).to_string()).unwrap();
        engine.commit(next, delta, 15001).await.unwrap();
        let (job, step) = work(&engine, &page, 15002).await;
        let MinutesWork::Model(prompt) = step else { panic!() };
        assert!(!prompt.user.contains("source_only") && !prompt.user.contains("暂未整理"));
        let reply = json!({"tail_blocks":[
            {"markdown":"图片和脚本内容待整理", "evidence_ids":["E1"]},
            {"markdown":"预算改为6500元", "evidence_ids":["E2"]}]});
        let (next, delta) = engine.parse(&job, &prompt, &reply.to_string()).unwrap();
        engine.commit(next, delta, 15002).await.unwrap();
        let doc = engine.document("key", 15003).await.unwrap();
        assert_eq!(doc.blocks.len(), 2);
        assert!(doc.blocks[0].recovery.is_none());
        assert_eq!(doc.blocks[1].markdown, "预算改为6500元");
        for (i, seq) in [(0, 1), (1, 5)] {
            let rows = engine.citations("key", doc.revision, i).await.unwrap().unwrap();
            assert_eq!(rows.len(), 1);
            assert_eq!(rows[0].seq, seq);
            assert_eq!(rows[0].text.as_deref(), Some(page.events[seq as usize - 1].text.as_str()));
        }
        assert_eq!(store.load("key").await.unwrap().unwrap().progress.rendered, 5);
    }
}

#[tokio::test]
async fn rejected_writer_freezes_prior_draft_and_recovers_only_the_first_unwritten_item() {
    for sql in [false, true] {
        let store = repo(sql).await;
        let engine = MinutesEngine::new(store.clone());
        let page = batch(&["场地价格为3800元", "设备", "设备 <img> 未确认", "周五预订"]);
        ingest(&engine, &page).await;
        let mut item = claim("[设备](https://example.invalid)\n# 文本", "m3");
        item["detail"] = json!("<img> 未确认");
        accept(&engine, &page, 0, json!({"evidences":[claim("场地价格为3800元", "m1"), claim("设备", "m2"),
            item, claim("周五预订", "m4")]})).await;
        let table = "| 场地 | 报价 |\n|---|---|\n| 松厅 | 3800 |";
        accept(&engine, &page, 0, json!({"tail_blocks":[{"markdown":table,"evidence_ids":["E1","E2"]}]})).await;
        fail_three(&engine, &page, MinutesFailure::ModelInvalid, 0).await;
        let (_, step) = work(&engine, &page, 15000).await;
        let MinutesWork::Commit(next, delta) = step else { panic!() };
        assert_eq!((next.progress.written, next.progress.rendered), (3, 0));
        assert!(delta.evidence.is_empty());
        assert_eq!(delta.fixed[0].markdown.trim(), table);
        assert!(matches!(delta.fixed[1].recovery, Some(MinutesRecovery::Evidence)));
        assert_eq!(delta.fixed[1].evidence_ids, ["E3"]);
        assert!(delta.fixed[1].markdown.contains(r"\[设备\]"));
        assert!(delta.fixed[1].markdown.contains(r"\<img\> 未确认"));
        assert!(!delta.fixed[1].markdown.contains("\n#"));
        engine.commit(next, delta, 15000).await.unwrap();
        let engine = MinutesEngine::new(store.clone());
        accept(&engine, &page, 15001, json!({"tail_blocks":[{"markdown":"周五预订","evidence_ids":["E4"]}]})).await;
        let doc = engine.document("key", 15001).await.unwrap();
        assert_eq!(doc.blocks.len(), 3);
        assert_eq!(doc.blocks[2].markdown, "周五预订");
        assert_eq!(engine.citations("key", doc.revision, 1).await.unwrap().unwrap()[0].seq, 3);
        let p = store.load("key").await.unwrap().unwrap().progress;
        assert_eq!((p.written, p.rendered, p.fixed_count), (4, 4, 2));
        assert_eq!(p.fixed_bytes, doc.blocks[..2].iter().map(|b| b.markdown.len()).sum::<usize>());
    }
}

#[tokio::test]
async fn outage_cooldown_is_durable_and_does_not_apply_to_infrastructure_failures_or_bots() {
    let store = repo(true).await;
    let page = batch(&["报价"; 11]);
    let engine = MinutesEngine::new(store.clone());
    ingest(&engine, &page).await;
    fail_three(&engine, &page, MinutesFailure::ModelUnavailable, 0).await;
    for now in [15000, 74999] {
        let engine = MinutesEngine::new(store.clone());
        let (_, step) = work(&engine, &page, now).await;
        let MinutesWork::Commit(next, delta) = step else { panic!() };
        assert_eq!(delta.fixed.len(), 5);
        engine.commit(next, delta, now).await.unwrap();
    }
    let (mut job, step) = work(&engine, &page, 75000).await;
    assert!(matches!(step, MinutesWork::Model(_)));
    assert_eq!(job.progress.rendered, 10);
    job.owner.cutoff = Some(11);
    job.progress.model_failures = 3;
    assert!(matches!(engine.prepare(&job, &page, 75000).await, Ok(MinutesWork::Model(_))));
    let store = repo(false).await;
    let engine = MinutesEngine::new(store.clone());
    ingest(&engine, &page).await;
    let job = engine.claim(0).await.unwrap().unwrap();
    assert!(engine.fail(job.clone(), MinutesFailure::Storage, 0).await.is_err());
    // A fatal error is deliberately not checkpointed; release is only test
    // cleanup so the next independent failure can be exercised.
    store.release(&job).await.unwrap();
    let job = engine.claim(5000).await.unwrap().unwrap();
    engine.fail(job, MinutesFailure::Transient, 5000).await.unwrap();
    let job = engine.claim(15000).await.unwrap().unwrap();
    assert!(engine.fail(job.clone(), MinutesFailure::Invalid, 15000).await.is_err());
    store.release(&job).await.unwrap();
    let (job, step) = work(&engine, &page, 35000).await;
    assert_eq!(job.progress.model_failures, 0);
    assert!(matches!(step, MinutesWork::Model(_)));
    assert_eq!(job.progress.rendered, 0);
}

#[tokio::test]
async fn sqlite_hydrates_oversized_human_source_without_persisting_the_body() {
    let db = Arc::new(Meter { db: LocalSqliteDbPlugin::new().unwrap(), counts: Default::default() });
    bcs_db_migrations::run_sqlite_migrations(&db.db).await.unwrap();
    let store = Arc::new(SqlMinutesRepo::new(db.clone(), "test".into(), DbSqlFlavor::Sqlite));
    let engine = MinutesEngine::new(store.clone());
    let large = "长".repeat(20000);
    let page = batch(&[large.as_str(); 2]);
    ingest(&engine, &page).await;
    let job = engine.claim(1).await.unwrap().unwrap();
    db.take();
    assert!(matches!(engine.prepare(&job, &page, 1).await.unwrap(), MinutesWork::Hydrate));
    assert_eq!(db.take(), [1, 2, 0, 0, 0]); // Focus identities only
    let step = engine.prepare_with_sources(&job, &page, &page.events, 1).await.unwrap();
    assert_eq!(db.take(), [3, 2, 0, 0, 0]); // Focus again + two empty reference queries
    let MinutesWork::Model(prompt) = step else { panic!("expected hydrated model") };
    assert!(prompt.user.contains("【原文分片 2/6】"));
    assert!(!prompt.user.contains("source_only"));
    assert!(store.focus("key", 0).await.unwrap().iter().all(|s| s.deferred && s.text.is_empty()));
}

#[tokio::test]
async fn useful_long_report_must_have_a_primary_reference_but_greetings_can_be_empty() {
    let long = "设备数量与交付条件尚未确认。".repeat(60);
    for (text, accepted) in [("收到，谢谢", true), (long.as_str(), false), ("更正为6500元", false)] {
        let engine = MinutesEngine::new(repo(false).await);
        let page = batch(&[text]);
        ingest(&engine, &page).await;
        let (job, step) = work(&engine, &page, 0).await;
        let MinutesWork::Model(prompt) = step else { panic!() };
        let empty = engine.parse(&job, &prompt, r#"{"evidences":[]}"#);
        assert_eq!(empty.is_ok(), accepted);
    }
}

#[tokio::test]
async fn bot_cutoff_fences_storage_and_model_even_if_a_page_contains_later_events() {
    // Exercise the engine independently of the source facade's own cutoff.
    // The later event would also incorrectly trip the Bot capacity check.
    let page = batch(&["已预约", &"后来的更正".repeat(4000)]);
    for automatic in [false, true] {
        let engine = MinutesEngine::new(repo(false).await);
        let bot = MinutesOwner { cutoff: Some(1), join: automatic.then(|| "join".into()), ..owner() };
        engine.schedule("key", bot, 0).await.unwrap();
        let job = engine.claim(0).await.unwrap().unwrap();
        let (next, delta) = engine.ingest(&job, page.clone()).unwrap();
        assert_eq!(next.progress.observed, 1);
        assert_eq!(next.progress.visible_bytes, "已预约".len());
        assert_eq!(delta.sources.len(), 1);
        engine.commit(next, delta, 0).await.unwrap();
        let (_, step) = work(&engine, &page, 1).await;
        let MinutesWork::Model(prompt) = step else { panic!("expected extraction") };
        assert!(prompt.user.contains("已预约"));
        assert!(!prompt.user.contains("后来的更正"));
    }
}

#[tokio::test]
async fn oversized_bot_source_is_never_deferred_even_for_an_authorized_preview() {
    let page = batch(&[&"报".repeat(12000)]);
    for automatic in [false, true] {
        let engine = MinutesEngine::new(repo(false).await);
        let bot = MinutesOwner { cutoff: Some(1), join: automatic.then(|| "join".into()), ..owner() };
        engine.schedule("key", bot, 0).await.unwrap();
        let job = engine.claim(0).await.unwrap().unwrap();
        assert!(matches!(engine.ingest(&job, page.clone()), Err(MinutesFailure::Capacity)));
    }
}

#[tokio::test]
async fn empty_physical_page_cannot_complete_before_the_next_visible_event() {
    for sql in [false, true] {
        let engine = MinutesEngine::new(repo(sql).await);
        let mut page = batch(&["周五预订"]);
        page.events.clear();
        page.scanned_through_seq = 20;
        page.head_seq = 21;
        ingest(&engine, &page).await;
        let (_, step) = work(&engine, &page, 1).await;
        let MinutesWork::Commit(next, delta) = step else { panic!() };
        assert_eq!((next.progress.extracted, next.progress.rendered), (20, 20));
        assert_ne!(next.progress.status, "complete");
        engine.commit(next, delta, 1).await.unwrap();
        let (job, step) = work(&engine, &page, 1).await;
        assert!(matches!(step, MinutesWork::Scan));
        page.after_seq = 20;
        page.scanned_through_seq = 21;
        page.events = batch(&["周五预订"]).events;
        page.events[0].seq = 21;
        let (next, delta) = engine.ingest(&job, page.clone()).unwrap();
        engine.commit(next, delta, 1).await.unwrap();
        accept(&engine, &page, 1, json!({"evidences":[claim("周五预订", "m1")]})).await;
        accept(&engine, &page, 1, json!({"tail_blocks":[{"markdown":"周五预订", "evidence_ids":["E1"]}]})).await;
        assert_eq!(engine.document("key", 1).await.unwrap().blocks[0].markdown, "周五预订");
    }
}

#[tokio::test]
async fn fully_hidden_history_completes_without_model_or_fallback_for_humans_and_bots() {
    for cutoff in [None, Some(3)] {
        let engine = MinutesEngine::new(repo(false).await);
        let mut page = batch(&["无"; 3]);
        page.events.clear();
        engine.schedule("key", MinutesOwner { cutoff, ..owner() }, 0).await.unwrap();
        let job = engine.claim(0).await.unwrap().unwrap();
        let (next, delta) = engine.ingest(&job, page.clone()).unwrap();
        engine.commit(next, delta, 0).await.unwrap();
        for _ in 0..2 {
            let (_, step) = work(&engine, &page, 1).await;
            let MinutesWork::Commit(next, delta) = step else { panic!() };
            assert!(delta.fixed.is_empty() && delta.evidence.is_empty());
            engine.commit(next, delta, 1).await.unwrap();
        }
        let doc = engine.document("key", 1).await.unwrap();
        assert_eq!(doc.status, if cutoff.is_some() { "ready" } else { "complete" });
        assert!(doc.blocks.is_empty());
    }
}

#[tokio::test]
async fn oversized_repair_preserves_one_original_and_does_not_downgrade_its_neighbour() {
    let store = repo(true).await;
    let engine = MinutesEngine::new(store.clone());
    let page = batch(&[&"长".repeat(40000), &"报".repeat(12000)]);
    ingest(&engine, &page).await;
    for now in [0, 5000, 15000] {
        let job = engine.claim(now).await.unwrap().unwrap();
        assert!(matches!(engine.prepare_with_sources(&job, &page, &page.events, now).await,
            Ok(MinutesWork::Model(MinutesPrompt {stage: Stage::Extract {..}, ..}))));
        engine.fail(job, MinutesFailure::ModelInvalid, now).await.unwrap();
    }
    let (job, step) = work(&engine, &page, 15000).await;
    assert!(matches!(step, MinutesWork::Hydrate));
    assert!(matches!(engine.prepare_with_sources(&job, &page, &[], 15000).await, Err(MinutesFailure::Revoked)));
    let step = engine.prepare_with_sources(&job, &page, &page.events, 15000).await.unwrap();
    let MinutesWork::Commit(next, delta) = step else { panic!() };
    assert_eq!(next.progress.extracted, 1);
    assert_eq!(delta.fixed.len(), 1);
    assert!(matches!(delta.fixed[0].recovery, Some(MinutesRecovery::Source)));
    engine.commit(next, delta, 15000).await.unwrap();
    let job = engine.claim(15001).await.unwrap().unwrap();
    let step = engine.prepare_with_sources(&job, &page, &page.events, 15001).await.unwrap();
    let MinutesWork::Model(prompt) = step else { panic!() };
    assert!(matches!(prompt.stage, Stage::Extract { focus, history, .. } if focus[0].seq == 2 && history.is_empty()));
    assert!(store.focus("key", 0).await.unwrap().iter().all(|s| s.deferred && s.text.is_empty()));
}
