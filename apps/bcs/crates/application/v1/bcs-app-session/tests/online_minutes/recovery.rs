use super::*;
use bcs_service_api::{port::repo::minutes::MinutesRepoPort, types::minutes::MinutesRecovery};
use serde_json::{Value, json};

const PRICES: &str = "| 场地 | 报价 |\n|---|---:|\n| 松厅 | 3,800 元 |\n| 竹廊 | 4,200 元 |\n| 溪台 | 4,600 元 |";

fn event(seq: i64) -> MinutesSource {
    let text = match seq {
        1 => "松厅报价 3,800 元，竹廊 4,200 元，溪台 4,600 元。".into(),
        2 => format!("设备费用另计，竹廊需加收 600 元。\n{}\n请以最终确认的合同为准。",
            "设备清单：投影、音响、话筒；仅供询价参考，尚未预订。\n".repeat(900)),
        22 => "确认选竹廊，预算调整为 6,500 元。".into(),
        23 => "小王负责周五前完成预订，目前还没下单。".into(),
        _ => "收到，谢谢".into(),
    };
    MinutesSource {
        deferred: false, activity: None, lane: "room".into(), speaker_name: None,
        speaker: if seq < 3 { "调研助手" } else { "主持人" }.into(),
        event_id: format!("m{seq}"), seq, occurred_at: 1_784_100_000_000 + seq as u64 * 1000,
        text, reference_readers: vec![],
    }
}

#[derive(Default)]
struct History {
    head: AtomicUsize,
    drift: AtomicUsize,
    revoked: AtomicBool,
    extra_long: AtomicBool,
    scans: std::sync::Mutex<Vec<i64>>,
}

#[async_trait]
impl SessionMessageService for History {
    async fn list(&self, _: ListSessionMessages) -> Result<Vec<GroupMessage>, ApplicationError> {
        panic!("no alternate source")
    }
    async fn minutes_sources(&self, q: ReadSessionMinutes, after: i64) -> Result<MinutesSourcePage, ApplicationError> {
        if self.revoked.load(Ordering::SeqCst) {
            return Err(ApplicationError::forbidden("revoked"));
        }
        assert_eq!(q.caller.user.unwrap().id, "a");
        let head = self.head.load(Ordering::SeqCst) as i64;
        let through = if after < 0 { 0 } else { (after + 20).min(head) };
        let mut page = MinutesSourcePage {
            view_key: "view".into(), session_id: q.session_id, head_seq: head, completed: head == 23,
            after_seq: after.max(0), scanned_through_seq: through, limited_coverage: false,
            // Physical positions 3..20 are not visible to this reader.
            events: (after.max(0) + 1..=through).filter(|s| !(3..=20).contains(s)).map(event).collect(),
        };
        if self.extra_long.load(Ordering::SeqCst) && after >= 0 && after < 3 && through >= 3 {
            page.events.push(MinutesSource { text: "追加报告".repeat(4000), ..event(3) });
        }
        if after >= 0 {
            self.scans.lock().unwrap().push(after);
            match self.drift.load(Ordering::SeqCst) {
                1 => page.events.clear(),
                2 => page.events[0].event_id = "other".into(),
                3 => page.view_key = "other".into(),
                4 => self.revoked.store(true, Ordering::SeqCst),
                5 => page.events.last_mut().unwrap().occurred_at += 1,
                6 => page.session_id = "other".into(),
                _ => {}
            }
        }
        Ok(page)
    }
}

#[derive(Default)]
struct ScriptedModel(std::sync::Mutex<Vec<i64>>);

#[async_trait]
impl LlmChatCompletionPort for ScriptedModel {
    async fn complete(&self, r: LlmChatCompletionRequest) -> Result<LlmChatCompletionResponse, LlmError> {
        let raw = r.messages[1].content.as_str().unwrap();
        assert!(!raw.contains("source_only"));
        let input: Value = serde_json::from_str(raw).unwrap();
        let reply = if input.get("ORIGINAL_MESSAGE").is_some() {
            let id = input["NEW_EVIDENCE_ID"].as_str().unwrap();
            let event_id = input["ORIGINAL_MESSAGE"]["event_id"].as_str().unwrap();
            let seq = input["ORIGINAL_MESSAGE"]["seq"].as_i64().unwrap();
            let mut tail = input["CURRENT_MINUTES"]["TAIL_BLOCKS"].as_array().cloned().unwrap_or_default();
            tail.push(json!({"markdown": if seq == 2 { "设备费用另计，竹廊需加收600元。" } else { "原文内容待核对。" },
                "evidence_ids":[id]}));
            json!({"evidence":{"statement": if seq == 2 { "设备费用另计，竹廊需加收600元。" } else { "原文包含可整理内容。" },
                "statement_type":"state","detail":null,"source_event_ids":[event_id]}, "tail_blocks":tail})
        } else if let Some(focus) = input["NEW"].as_array() {
            if focus.iter().any(|row| row["seq"] == 2) {
                assert!(raw.contains("【原文分片 1/6】"));
            }
            let mut claims = vec![];
            for row in focus {
                let seq = row["seq"].as_i64().unwrap();
                self.0.lock().unwrap().push(seq);
                if seq != 21 {
                    let statement = if seq == 2 {
                        "设备费用另计，竹廊需加收600元，设备清单仅供询价参考。"
                    } else {
                        row["text"].as_str().unwrap_or("原文内容")
                    };
                    claims.push(json!({"statement":statement, "statement_type":"state",
                        "source_event_ids":[row["event_id"]], "detail":null}));
                }
            }
            json!({"evidences":claims})
        } else {
            if input["NEW_UPDATES"][0]["source_seq"] == 22 {
                assert_eq!(input["READ_ONLY_WINDOW"], json!([]));
                assert_eq!(input["REFERENCE_ONLY"], json!([]));
            }
            let mut blocks = input["TAIL_BLOCKS"].as_array().cloned().unwrap_or_default();
            blocks.extend(input["NEW_UPDATES"].as_array().unwrap().iter().map(|e| {
                let text = if e["source_seq"] == 1 { PRICES } else { e["statement"].as_str().unwrap() };
                json!({"markdown":text, "evidence_ids":[e["evidence_id"]]})
            }));
            json!({"tail_blocks":blocks})
        };
        Ok(LlmChatCompletionResponse { content: reply.to_string(), raw: Default::default() })
    }
}

#[tokio::test]
async fn catches_up_before_and_after_start_across_hidden_positions_and_reauthorizes_large_original() {
    let history = Arc::new(History::default());
    history.head.store(22, Ordering::SeqCst);
    let llm = Arc::new(ScriptedModel::default());
    let store = Arc::new(MemoryMinutesRepo::default());
    let engine = Arc::new(MinutesEngine::new(store.clone()));
    let app = SessionMinutesServiceImpl::new(history.clone(), engine.clone());
    let d = MinutesDispatcher { engine, sources: history.clone(), joins: None, llm: llm.clone(), model: "test".into() };
    let start = app.start(query()).await.unwrap();
    assert_eq!(start.status, "pending");
    assert!(history.scans.lock().unwrap().is_empty());
    history.head.store(23, Ordering::SeqCst);
    for _ in 0..12 {
        if !d.dispatch_one().await.unwrap() { break; }
    }
    let doc = app.read(query()).await.unwrap();
    assert_eq!(doc.status, "complete");
    assert_eq!(*history.scans.lock().unwrap(), [0, 1, 20]);
    assert_eq!(*llm.0.lock().unwrap(), [1, 2, 21, 22, 23]);
    assert_eq!(doc.blocks.len(), 4);
    assert_eq!(doc.blocks[0].markdown.trim(), PRICES);
    assert!(doc.blocks[1].recovery.is_none());
    assert!(doc.blocks[1].markdown.contains("设备费用") || doc.blocks[1].markdown.contains("竹廊"));
    assert!(doc.blocks[2].markdown.contains("6,500"));
    assert!(doc.blocks[3].markdown.contains("还没下单"));
    assert_eq!(store.load("view").await.unwrap().unwrap().progress.rendered, 23);
    let lookup = || app.citations(query(), doc.document_id.clone(), doc.revision, 1);
    let rows = lookup().await.unwrap();
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0].text, Some(event(2).text));
    assert_eq!(*history.scans.lock().unwrap(), [0, 1, 20, 1]);
    for drift in 1..=4 {
        history.drift.store(drift, Ordering::SeqCst);
        assert!(lookup().await.is_err());
    }
    assert!(app.read(query()).await.is_err());
}

#[tokio::test]
async fn one_table_can_cite_inline_and_multiple_deferred_originals_with_one_page_read() {
    let history = Arc::new(History::default());
    history.head.store(3, Ordering::SeqCst);
    history.extra_long.store(true, Ordering::SeqCst);
    let engine = Arc::new(MinutesEngine::new(Arc::new(MemoryMinutesRepo::default())));
    let app = SessionMinutesServiceImpl::new(history.clone(), engine.clone());
    app.start(query()).await.unwrap();
    let meta = history.minutes_sources(query(), -1).await.unwrap();
    let page = history.minutes_sources(query(), 0).await.unwrap();
    let job = engine.claim(wall_ms()).await.unwrap().unwrap();
    let (next, delta) = engine.ingest(&job, page.clone()).unwrap();
    engine.commit(next, delta, wall_ms()).await.unwrap();
    for n in 1..=3 {
        let job = engine.claim(wall_ms()).await.unwrap().unwrap();
        let step = engine.prepare_with_sources(&job, &meta, &page.events, wall_ms()).await.unwrap();
        let MinutesWork::Model(prompt) = step else { panic!() };
        let statement = match n {
            1 => "调研助手报告松厅报价3,800元、竹廊4,200元、溪台4,600元。",
            2 => "调研助手报告设备费用另计，竹廊需加收600元。",
            _ => "收到，谢谢",
        };
        let reply = json!({"evidences":[{"statement":statement,"statement_type":"state",
            "detail":null,"source_event_ids":[format!("m{n}")] }]});
        let (next, delta) = engine.parse(&job, &prompt, &reply.to_string()).unwrap();
        engine.commit(next, delta, wall_ms()).await.unwrap();
        let job = engine.claim(wall_ms()).await.unwrap().unwrap();
        let MinutesWork::Model(prompt) = engine.prepare(&job, &meta, wall_ms()).await.unwrap() else { panic!() };
        let ids: Vec<_> = (1..=n).map(|i| format!("E{i}")).collect();
        let reply = json!({"tail_blocks":[{"markdown":PRICES,"evidence_ids":ids}]});
        let (next, delta) = engine.parse(&job, &prompt, &reply.to_string()).unwrap();
        engine.commit(next, delta, wall_ms()).await.unwrap();
    }
    let doc = app.read(query()).await.unwrap();
    let lookup = || app.citations(query(), doc.document_id.clone(), doc.revision, 0);
    let rows = lookup().await.unwrap();
    assert_eq!(*history.scans.lock().unwrap(), [0, 1]);
    assert_eq!(rows.len(), 3);
    for (row, original) in rows.iter().zip(page.events) {
        assert_eq!(row.text.as_ref(), Some(&original.text));
    }
    for drift in [5, 6, 1, 4] {
        history.drift.store(drift, Ordering::SeqCst);
        assert!(lookup().await.is_err(), "do not disclose a partial result");
    }
}

#[tokio::test]
async fn run_isolates_a_fatal_claim_from_other_sessions() {
    let (sources, llm, app, dispatch) = setup();
    let broken = MinutesOwner { session: "broken".into(), actor: "human_a".into(),
        tenant: None, user: Some("a".into()), policy: "bad".into(), cutoff: None, join: None };
    dispatch.engine.schedule("bad", broken, wall_ms() - 1000).await.unwrap();
    app.start(query()).await.unwrap();
    llm.resume.notify_one();
    dispatch.run();
    tokio::time::timeout(std::time::Duration::from_secs(6), async {
        while app.read(query()).await.unwrap().blocks.is_empty() {
            tokio::time::sleep(std::time::Duration::from_millis(50)).await;
        }
    }).await.expect("a bad first claim must not stop the scheduler");
    let bad = dispatch.engine.document("bad", wall_ms()).await.unwrap();
    assert_eq!(bad.status, "pending");
    assert!(bad.blocks.is_empty());
    assert_eq!(sources.pages.load(Ordering::SeqCst), 1);
    assert_eq!(llm.calls.load(Ordering::SeqCst), 2);
}

struct ProviderFailure { unavailable: bool }

#[async_trait]
impl LlmChatCompletionPort for ProviderFailure {
    async fn complete(&self, _: LlmChatCompletionRequest) -> Result<LlmChatCompletionResponse, LlmError> {
        // Identical text: only the typed provider signal may affect recovery.
        Err(if self.unavailable { LlmError::Unavailable("fixture".into()) }
            else { LlmError::Request("fixture".into()) })
    }
}

#[tokio::test]
async fn only_an_explicit_provider_outage_can_spend_the_fallback_budget() {
    for unavailable in [false, true] {
        let sources = Arc::new(Sources::default());
        let repo = Arc::new(MemoryMinutesRepo::default());
        let engine = Arc::new(MinutesEngine::new(repo.clone()));
        let app = SessionMinutesServiceImpl::new(sources.clone(), engine.clone());
        let dispatch = MinutesDispatcher { engine, sources, joins: None, model: "fixture".into(),
            llm: Arc::new(ProviderFailure { unavailable }) };
        app.start(query()).await.unwrap();
        assert!(dispatch.dispatch_one().await.unwrap());
        let result = dispatch.dispatch_one().await;
        let p = repo.load("original").await.unwrap().unwrap().progress;
        assert_eq!((p.rendered, p.fixed_count, p.evidence_count), (0, 0, 0));
        if unavailable {
            assert_eq!(result, Ok(true));
            assert_eq!((p.status.as_str(), p.model_failures, p.transport_failures), ("retrying", 1, 1));
        } else {
            assert_eq!(result, Err(MinutesFailure::Fatal));
            assert_eq!((p.status.as_str(), p.model_failures, p.transport_failures), ("pending", 0, 0));
        }
    }
}

struct InvalidReply;

#[async_trait]
impl LlmChatCompletionPort for InvalidReply {
    async fn complete(&self, _: LlmChatCompletionRequest) -> Result<LlmChatCompletionResponse, LlmError> {
        Ok(LlmChatCompletionResponse { content: "not json".into(), raw: Default::default() })
    }
}

#[tokio::test]
async fn fatal_source_error_is_not_checkpointed_as_retry_or_fallback() {
    let (sources, _, app, d) = setup();
    app.start(query()).await.unwrap();
    sources.fatal.store(true, Ordering::SeqCst);

    assert_eq!(d.dispatch_one().await, Err(MinutesFailure::Fatal));
    let document = d.engine.document("original", wall_ms()).await.unwrap();
    assert_eq!(document.status, "pending");
    assert!(document.blocks.is_empty());
}

#[tokio::test]
async fn dispatcher_classifies_invalid_output_and_rechecks_scope_before_recovery() {
    for revoke in [false, true] {
        let sources = Arc::new(Sources::default());
        let repo = Arc::new(MemoryMinutesRepo::default());
        let engine = Arc::new(MinutesEngine::new(repo.clone()));
        let app = SessionMinutesServiceImpl::new(sources.clone(), engine.clone());
        let d = MinutesDispatcher { engine: engine.clone(), sources: sources.clone(), joins: None,
            llm: Arc::new(InvalidReply), model: "fixture".into() };
        let now = wall_ms() - 20000;
        engine.schedule("original", MinutesOwner { actor: "human_a".into(), user: Some("a".into()),
            session: "s".into(), policy: "original".into(), tenant: None, cutoff: None, join: None }, now).await.unwrap();
        let job = engine.claim(now).await.unwrap().unwrap();
        let (job, delta) = engine.ingest(&job, sources.minutes_sources(query(), 0).await.unwrap()).unwrap();
        engine.commit(job, delta, now).await.unwrap();
        for offset in [0, 5000] {
            let job = engine.claim(now + offset).await.unwrap().unwrap();
            engine.fail(job, MinutesFailure::ModelInvalid, now + offset).await.unwrap();
        }
        assert!(d.dispatch_one().await.unwrap());
        let p = repo.load("original").await.unwrap().unwrap().progress;
        assert_eq!((p.model_failures, p.rendered), (3, 0));
        if revoke {
            sources.deny.store(true, Ordering::SeqCst);
            assert!(d.dispatch_one().await.unwrap());
            let p = repo.load("original").await.unwrap().unwrap().progress;
            assert_eq!(p.status, "expired");
            assert_eq!((p.fixed_count, p.evidence_count, p.rendered), (0, 0, 0));
        } else {
            assert!(d.dispatch_one().await.unwrap());
            let p = repo.load("original").await.unwrap().unwrap().progress;
            assert_eq!((p.model_failures, p.rendered), (4, 0));
            assert!(d.dispatch_one().await.unwrap());
            let doc = app.read(query()).await.unwrap();
            assert!(matches!(doc.blocks[0].recovery, Some(MinutesRecovery::Source)));
            assert_eq!(app.citations(query(), doc.document_id, doc.revision, 0).await.unwrap()[0].seq, 1);
        }
    }
}

// The opt-in probe accepts no source input. The parent supplies only model
// replies over stdin and never passes credentials to this test process.
struct ProbeModel;

fn emit(value: Value) {
    use std::io::Write;
    println!("RECOVERY:{value}");
    std::io::stdout().flush().unwrap();
}

#[async_trait]
impl LlmChatCompletionPort for ProbeModel {
    async fn complete(&self, request: LlmChatCompletionRequest) -> Result<LlmChatCompletionResponse, LlmError> {
        let payload = request.messages[1].content.as_str().unwrap();
        let _: Value = serde_json::from_str(payload).unwrap();
        emit(json!({"request": request}));
        let mut line = String::new();
        std::io::stdin().read_line(&mut line).unwrap();
        let content = serde_json::from_str::<String>(&line).unwrap();
        Ok(LlmChatCompletionResponse { content, raw: Default::default() })
    }
}

#[tokio::test]
#[ignore = "synthetic only: an external model probe supplies model replies"]
async fn synthetic_dispatch_probe() {
    let history = Arc::new(History::default());
    history.head.store(22, Ordering::SeqCst);
    let store = Arc::new(MemoryMinutesRepo::default());
    let engine = Arc::new(MinutesEngine::new(store.clone()));
    let app = SessionMinutesServiceImpl::new(history.clone(), engine.clone());
    let d = MinutesDispatcher { engine, sources: history.clone(), joins: None,
        llm: Arc::new(ProbeModel), model: "synthetic".into() };
    emit(json!({"sources":([1, 2, 21, 22, 23].map(event))}));
    app.start(query()).await.unwrap();
    history.head.store(23, Ordering::SeqCst);
    for _ in 0..48 {
        assert!(d.dispatch_one().await.unwrap());
        let doc = app.read(query()).await.unwrap();
        let mut refs = vec![];
        for i in 0..doc.blocks.len() {
            refs.push(app.citations(query(), doc.document_id.clone(), doc.revision, i).await.unwrap());
        }
        emit(json!({"doc":doc, "refs":refs}));
        if doc.status == "complete" {
            assert_eq!(store.load("view").await.unwrap().unwrap().progress.rendered, 23);
            return;
        }
        if doc.status == "retrying" {
            wait_through(store.load("view").await.unwrap().unwrap().due).await;
        }
    }
    panic!("synthetic checkpoint did not drain");
}
