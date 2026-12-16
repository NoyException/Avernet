//! Synthetic-only native probes. A successful replay checks structure and
//! provenance. Human reviewers still score each layer against the case rubric.
use super::*;
use bcs_minutes::MinutesEngine;
use bcs_minutes_store::MemoryMinutesRepo;
use bcs_service_api::types::minutes::{
    MINUTES_ALGORITHM, MINUTES_PROMPTS, MinutesSource, MinutesSourcePage,
};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{collections::BTreeMap, fs, path::Path};

struct Probes {
    model: String,
    draft: bool,
    replay: Option<BTreeMap<String, String>>,
    records: Vec<Value>,
}

impl Probes {
    fn request(
        &mut self,
        case: &Value,
        layer: &str,
        prompt: &MinutesPrompt,
        mock: Value,
    ) -> String {
        let request = model_request(&self.model, prompt);
        let key = format!(
            "{:x}",
            Sha256::digest(
                json!([
                    case["id"],
                    layer,
                    MINUTES_ALGORITHM,
                    MINUTES_PROMPTS,
                    request
                ])
                .to_string()
            )
        );
        if let Some(forbidden) = case["forbidden"].as_str() {
            assert!(!prompt.user.contains(forbidden));
        }
        let recorded = self.replay.as_mut().and_then(|rows| rows.remove(&key));
        let (reply, mode) = match recorded {
            Some(value) => (value, "replay"),
            None if self.replay.is_none() || self.draft => (mock.to_string(), "synthetic"),
            None => panic!("missing or stale reply for {} {layer} {key}", case["id"]),
        };
        self.records.push(json!({
            "key":key, "case":case["id"], "layer":layer, "checks":case["checks"],
            "algorithm":MINUTES_ALGORITHM, "prompts":MINUTES_PROMPTS,
            "request":request, "reply":reply, "mode":mode
        }));
        reply
    }
}

fn expand(rows: &Value, events: &mut Vec<MinutesSource>) {
    for row in rows.as_array().unwrap() {
        let count = row["repeat"].as_i64().unwrap_or(1);
        for i in 1..=count {
            let seq = events.len() as i64 + 1;
            let mut id = row["event_id"].as_str().unwrap().to_owned();
            if count > 1 {
                id.push_str(&format!("-{i}"));
            }
            events.push(MinutesSource {
                activity: serde_json::from_value(row["activity"].clone()).unwrap(),
                event_id: id,
                seq,
                speaker: row["speaker"].as_str().unwrap().into(),
                speaker_name: None,
                text: row["text"].as_str().unwrap().into(),
                lane: row["lane"].as_str().unwrap().into(),
                occurred_at: row["occurred_at"].as_u64().unwrap_or(seq as u64),
                reference_readers: serde_json::from_value(row["reference_readers"].clone())
                    .unwrap(),
            });
        }
    }
}

async fn run_case(case: &Value, probes: &mut Probes) {
    let mut events = Vec::new();
    expand(&case["history"], &mut events);
    let history_end = events.len() as i64;
    expand(&case["focus"], &mut events);
    let head = events.len() as i64;
    let end = case["cutoff"].as_i64().unwrap_or(head);
    let engine = MinutesEngine::new(Arc::new(MemoryMinutesRepo::default()));
    let owner = MinutesOwner {
        session: "synthetic".into(),
        user: None,
        tenant: None,
        actor: "A".into(),
        policy: "view".into(),
        cutoff: Some(end),
        join: None,
    };
    let mut page = MinutesSourcePage {
        view_key: owner.policy.clone(),
        session_id: owner.session.clone(),
        head_seq: head,
        completed: true,
        limited_coverage: false,
        after_seq: 0,
        scanned_through_seq: 0,
        events: Vec::new(),
    };
    engine.schedule("view", owner, 0).await.unwrap();
    for batch in events.chunks(20) {
        let job = engine.claim(0).await.unwrap().unwrap();
        page.after_seq = job.progress.observed;
        page.scanned_through_seq = batch.last().unwrap().seq;
        page.events = batch.to_vec();
        let (mut next, delta) = engine.ingest(&job, page.clone()).unwrap();
        next.progress.extracted = history_end.min(next.progress.observed);
        engine.commit(next, delta, 0).await.unwrap();
    }
    let job = engine.claim(0).await.unwrap().unwrap();
    let MinutesWork::Model(prompt) = engine.prepare(&job, &page, 0).await.unwrap() else {
        panic!()
    };
    let Stage::Extract { history, focus, .. } = &prompt.stage else {
        panic!()
    };
    let ids: Vec<_> = history.iter().map(|s| s.event_id.clone()).collect();
    assert_eq!(json!(ids), case["reference_event_ids"], "{}", case["id"]);
    assert_eq!(focus.len() as i64, end - history_end);
    let standard = json!({"evidences":case["gold_evidences"]});
    let reply = probes.request(case, "extraction", &prompt, standard.clone());
    let (_, extracted) = engine.parse(&job, &prompt, &reply).unwrap();
    probes.records.last_mut().unwrap()["parsed"] = json!(extracted.evidence);

    // Parse the rubric independently. Never feed a model's extraction errors
    // into either writing or handover. Both consume the same authorized basis.
    let (next, delta) = engine.parse(&job, &prompt, &standard.to_string()).unwrap();
    let gold = delta.evidence.clone();
    assert_eq!(gold.len(), case["gold_evidences"].as_array().unwrap().len());
    engine.commit(next, delta, 0).await.unwrap();
    let job = engine.claim(0).await.unwrap().unwrap();
    let brief = match engine.prepare(&job, &page, 0).await.unwrap() {
        MinutesWork::Model(prompt) => {
            let refs: Vec<_> = (1..=gold.len()).map(|n| format!("S{n}")).collect();
            let mock = json!({"matters":[{"subject":case["title"],
                "summary":{"text":gold.iter().map(|e| e.statement.as_str()).collect::<String>(),
                    "refs":refs},"remaining":[]}]});
            let reply = probes.request(case, "brief", &prompt, mock);
            let (next, _) = engine.parse(&job, &prompt, &reply).unwrap();
            next.progress.brief.unwrap()
        }
        MinutesWork::Commit(next, _) if gold.is_empty() => next.progress.brief.unwrap(),
        _ => panic!(),
    };
    assert_eq!(brief.cutoff_seq, end);
    if gold.is_empty() {
        assert!(brief.matters.is_empty());
        probes
            .records
            .push(json!({"case":case["id"],"layer":"brief","parsed":brief,"no_call":true}));
        probes
            .records
            .push(json!({"case":case["id"],"layer":"minutes","parsed":[],"no_call":true}));
        return;
    }
    probes.records.last_mut().unwrap()["parsed"] = json!(brief);

    // Run each real writer batch against the previous validated tail.
    let writer = MinutesEngine::new(Arc::new(MemoryMinutesRepo::default()));
    writer
        .schedule(
            "view",
            MinutesOwner {
                cutoff: None,
                ..job.owner.clone()
            },
            0,
        )
        .await
        .unwrap();
    let mut seed = writer.claim(0).await.unwrap().unwrap();
    seed.progress = job.progress.clone();
    writer
        .commit(
            seed,
            MinutesDelta {
                evidence: gold.clone(),
                ..Default::default()
            },
            0,
        )
        .await
        .unwrap();
    let mut job = writer.claim(0).await.unwrap().unwrap();
    let mut fixed = Vec::new();
    while job.progress.written < gold.len() {
        let MinutesWork::Model(prompt) = writer.prepare(&job, &page, 0).await.unwrap() else {
            panic!()
        };
        let Stage::Write { updates, .. } = &prompt.stage else {
            panic!()
        };
        let mut tail = job.progress.tail.clone();
        for id in updates {
            let e = gold.iter().find(|e| &e.evidence_id == id).unwrap();
            tail.push(MinutesBlock {
                markdown: e.statement.clone(),
                evidence_ids: vec![id.clone()],
            });
        }
        let reply = probes.request(case, "minutes", &prompt, json!({"tail_blocks":tail}));
        let (next, delta) = writer.parse(&job, &prompt, &reply).unwrap();
        fixed.extend(delta.fixed.iter().cloned());
        probes.records.last_mut().unwrap()["parsed"] =
            json!({"fixed":fixed,"tail":next.progress.tail});
        writer.commit(next, delta, 0).await.unwrap();
        job = writer.claim(0).await.unwrap().unwrap();
    }
    assert_eq!(job.progress.rendered, end);
}

#[tokio::test]
async fn native_minutes_acceptance() {
    let root =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../../../../minutes-verify/acceptance");
    let load = |name: &str| -> Value {
        serde_json::from_slice(&fs::read(root.join(name)).unwrap()).unwrap()
    };
    let suite = load("suite.json");
    let mut cases: Vec<_> = suite["cases"]
        .as_array()
        .unwrap()
        .iter()
        .map(|path| load(path.as_str().unwrap()))
        .collect();
    assert_eq!(cases.len(), 10);
    let supplemental: Vec<Value> = serde_json::from_str(include_str!(
        "../../../../test-support/fixtures/native_minutes_acceptance.json"
    ))
    .unwrap();
    assert_eq!(supplemental.len(), 8);
    cases.extend(supplemental);
    let mut probes = Probes {
        draft: std::env::var("BCS_MINUTES_ACCEPTANCE_DRAFT").as_deref() == Ok("1"),
        model: std::env::var("BCS_MINUTES_ACCEPTANCE_MODEL").unwrap_or_else(|_| "synthetic".into()),
        replay: std::env::var_os("BCS_MINUTES_ACCEPTANCE_REPLAY").map(|path| {
            let mut replies = BTreeMap::new();
            for line in fs::read_to_string(path).unwrap().lines() {
                let row: Value = serde_json::from_str(line).unwrap();
                if row["no_call"] == true {
                    continue;
                }
                let key = row["key"].as_str().unwrap().to_owned();
                assert!(
                    replies
                        .insert(key, row["reply"].as_str().unwrap().into())
                        .is_none()
                );
            }
            replies
        }),
        records: vec![],
    };
    for case in &cases {
        run_case(case, &mut probes).await;
        for layer in ["extraction", "minutes", "brief"] {
            assert!(
                probes
                    .records
                    .iter()
                    .any(|r| r["case"] == case["id"] && r["layer"] == layer)
            );
        }
    }
    for scenario in ["slip", "two-facts", "acted"] {
        cross_batch(scenario, &mut probes).await;
    }
    assert!(probes.replay.as_ref().is_none_or(BTreeMap::is_empty));
    if let Some(path) = std::env::var_os("BCS_MINUTES_ACCEPTANCE_OUTPUT") {
        use std::io::Write;
        let mut file = fs::File::create_new(path).unwrap();
        for mut row in probes.records {
            if row["no_call"] == true {
                row["mode"] = json!("no_call");
                row["algorithm"] = json!(MINUTES_ALGORITHM);
                row["prompts"] = json!(MINUTES_PROMPTS);
            }
            writeln!(file, "{row}").unwrap();
        }
    }
}

// Feed two real extraction/writing rounds through the same checkpoint. The
// reference extraction isolates writer acceptance from extraction quality.
async fn cross_batch(scenario: &str, probes: &mut Probes) {
    use bcs_service_api::port::repo::minutes::MinutesRepoPort;
    let (first, criterion) = match scenario {
        "slip" => ("暂估周四交合同。", "允许只写甲预计周五交合同，核对即时纠正的解除对象。"),
        "two-facts" => ("暂估周四交合同，库存还有8台。", "保留甲对合同日期的更正，第二轮应能看出预计周五交付。"),
        "acted" => ("暂估周四交合同。", "保留周四的原安排、乙据此预约和甲改期的经过。"),
        _ => unreachable!(),
    };
    let mut checks = vec![json!({"id":"correction","criterion":criterion,
        "layers":["extraction","minutes"],"severity":"major","dimension":"coverage"})];
    if scenario == "two-facts" {
        // These are separate human scores. The parser can check IDs but cannot
        // establish that the corresponding assertion survived in the prose.
        checks.push(json!({"id":"inventory_present","dimension":"coverage",
            "criterion":"正文是否仍保留甲报告的库存 8 台？只列 E2 不算保留。",
            "layers":["minutes"],"severity":"major","source_event_ids":["date"]}));
        checks.push(json!({"id":"inventory_source","dimension":"support",
            "criterion":"库存陈述所在段落是否通过 E2 指向甲报告库存的原话 date？漏写库存或只在日期段罗列 E2 均不通过。",
            "layers":["minutes"],"severity":"major","source_event_ids":["date"]}));
    }
    let case = json!({"id":scenario,"checks":checks});
    let repo = Arc::new(MemoryMinutesRepo::default());
    let engine = MinutesEngine::new(repo.clone());
    engine.schedule("view", MinutesOwner {
        session:"synthetic".into(), policy:"view".into(), user:Some("reader".into()),
        actor:"reader".into(), tenant:None, cutoff:None, join:None,
    }, 0).await.unwrap();
    let event = |id: &str, speaker: &str, text: &str| json!({
        "event_id":id, "speaker":speaker, "text":text, "lane":"room", "reference_readers":[]
    });
    let fact = |text: &str, ids: &[&str]| json!({
        "statement":text, "statement_type":"state", "source_event_ids":ids, "detail":null
    });
    let block = |text: &str, ids: &[&str]| json!({"markdown":text, "evidence_ids":ids});
    let mut rows = vec![event("date","甲",first)];
    let mut facts = vec![fact("甲预计周四交合同。",&["date"])];
    let mut blocks = vec![block("甲预计周四交合同。",&["E1"])];
    if scenario == "two-facts" {
        facts.push(fact("甲报库存8台。",&["date"]));
        blocks.push(block("甲报库存8台。",&["E2"]));
    } else if scenario == "acted" {
        rows.push(event("booking","乙","我已经按周四预约了签收。"));
        facts.push(fact("乙已按周四预约签收。",&["booking"]));
        blocks.push(block("乙已按周四预约签收。",&["E2"]));
    }
    let mut events = Vec::new();
    expand(&json!(rows), &mut events);
    let split = events.len();
    let correction = if scenario == "acted" { "撤回周四的安排，合同是周五交。" }
        else { "口误，合同是周五交。" };
    expand(&json!([event("fix","甲",correction)]), &mut events);
    for (start, end) in [(0,split),(split,events.len())] {
        let page = MinutesSourcePage {
            view_key:"view".into(), session_id:"synthetic".into(), completed:false,
            limited_coverage:false, after_seq:start as i64, scanned_through_seq:end as i64,
            head_seq:end as i64, events:events[start..end].to_vec(),
        };
        let job = engine.claim(0).await.unwrap().unwrap();
        let (job, delta) = engine.ingest(&job, page.clone()).unwrap();
        engine.commit(job, delta, 0).await.unwrap();
        let job = engine.claim(0).await.unwrap().unwrap();
        let MinutesWork::Model(p) = engine.prepare(&job, &page, 0).await.unwrap() else { panic!() };
        let gold = if start == 0 { json!({"evidences":facts}) } else {
            json!({"evidences":[fact("甲改为周五交合同。",&["date","fix"])]})
        };
        let reply = probes.request(&case, "extraction", &p, gold.clone());
        let (_, parsed) = engine.parse(&job, &p, &reply).unwrap();
        probes.records.last_mut().unwrap()["parsed"] = json!(parsed.evidence);
        let (job, delta) = engine.parse(&job, &p, &gold.to_string()).unwrap();
        engine.commit(job, delta, 0).await.unwrap();

        let job = engine.claim(0).await.unwrap().unwrap();
        let MinutesWork::Model(p) = engine.prepare(&job, &page, 0).await.unwrap() else { panic!() };
        let Stage::Write { candidates, .. } = &p.stage else { panic!() };
        let mut draft = json!({"tail_blocks":blocks});
        if start > 0 {
            let friday = "甲预计周五交合同。";
            if scenario == "slip" {
                assert_eq!(candidates.len(), 1);
                assert_eq!(candidates[0].evidence_id, "E1");
                draft = json!({"tail_blocks":[block(friday,&["E2"])],"released":candidates});
            } else {
                assert!(candidates.is_empty());
                if scenario == "acted" {
                    draft = json!({"tail_blocks":[&blocks[0],&blocks[1],
                        block("甲撤回原安排，改为周五交合同。",&["E3"])]});
                } else {
                    let release = |id: &str| json!({"reason":"immediate_correction",
                        "evidence_id":id,"replacement_id":"E3"});
                    for invalid in [
                        json!({"tail_blocks":[block(friday,&["E1","E3"])],"released":[release("E2")]}),
                        json!({"tail_blocks":[block(friday,&["E3"])],"released":[release("E1"),release("E2")]}),
                    ] {
                        assert!(engine.parse(&job, &p, &invalid.to_string()).is_err());
                        let saved = repo.load("view").await.unwrap().unwrap();
                        assert_eq!((saved.progress.rendered, saved.progress.written), (1, 2));
                    }
                    draft = json!({"tail_blocks":[block(friday,&["E1","E3"]),&blocks[1]]});
                }
            }
        }
        let reply = probes.request(&case, "minutes", &p, draft);
        let (job, delta) = engine.parse(&job, &p, &reply).unwrap();
        probes.records.last_mut().unwrap()["parsed"] = json!({"fixed":delta.fixed,"tail":job.progress.tail});
        engine.commit(job, delta, 0).await.unwrap();
        let doc = engine.document("view", 0).await.unwrap();
        assert_eq!(doc.rendered_through_seq, end as i64);
        if start > 0 && probes.records.last().unwrap()["mode"] == "synthetic" {
            assert!(doc.editable_markdown.contains("周五"));
            assert_eq!(doc.editable_markdown.contains("周四"), scenario == "acted");
            if scenario == "two-facts" {
                assert!(doc.blocks[1].markdown.contains("库存8台"));
                let cites = engine.citations("view", doc.revision, 1).await.unwrap().unwrap();
                assert_eq!(cites[0].event_id, "date");
                assert!(cites[0].text.as_ref().unwrap().contains("库存"));
            }
        }
    }
}

#[tokio::test]
async fn long_writer_requests_match_across_memory_and_sqlite() {
    use bcs_db_api::DbSqlFlavor;
    use bcs_db_local::LocalSqliteDbPlugin;
    use bcs_minutes_store::SqlMinutesRepo;
    use bcs_service_api::port::repo::minutes::MinutesRepoPort;

    async fn requests(repo: Arc<dyn MinutesRepoPort>) -> Vec<String> {
        let engine = MinutesEngine::new(repo);
        let owner = MinutesOwner {
            session: "s".into(), policy: "view".into(), actor: "reader".into(),
            user: Some("reader".into()), tenant: None, cutoff: None, join: None,
        };
        engine.schedule("view", owner, 0).await.unwrap();
        let mut requests = Vec::new();
        for seq in 1..=13 {
            let event_id = format!("m{seq}");
            let statement = format!("甲报告第 {seq} 批已签收。");
            let page = MinutesSourcePage {
                session_id: "s".into(), view_key: "view".into(),
                after_seq: seq - 1, scanned_through_seq: seq, head_seq: seq,
                limited_coverage: false, completed: false,
                events: vec![MinutesSource {
                    event_id: event_id.clone(), seq, text: statement.clone(),
                    speaker: "甲".into(), speaker_name: None, occurred_at: seq as u64,
                    lane: "room".into(), activity: None, reference_readers: vec![],
                }],
            };
            let job = engine.claim(0).await.unwrap().unwrap();
            let (job, delta) = engine.ingest(&job, page.clone()).unwrap();
            engine.commit(job, delta, 0).await.unwrap();
            let job = engine.claim(0).await.unwrap().unwrap();
            let MinutesWork::Model(extract) = engine.prepare(&job, &page, 0).await.unwrap() else {
                panic!("expected extraction");
            };
            let reply = json!({"evidences":[{"statement":statement,"statement_type":"state",
                "source_event_ids":[event_id],"detail":null}]});
            let (job, delta) = engine.parse(&job, &extract, &reply.to_string()).unwrap();
            engine.commit(job, delta, 0).await.unwrap();
            let job = engine.claim(0).await.unwrap().unwrap();
            let MinutesWork::Model(writer) = engine.prepare(&job, &page, 0).await.unwrap() else {
                panic!("expected writer");
            };
            requests.push(serde_json::to_string(&model_request("fixture", &writer)).unwrap());
            if seq == 13 {
                assert_eq!(job.progress.fixed_count, 5);
                let input: Value = serde_json::from_str(&writer.user).unwrap();
                let ids = |field: &str| input[field].as_array().unwrap().iter()
                    .map(|e| e["evidence_id"].as_str().unwrap()).collect::<Vec<_>>();
                assert_eq!(ids("TAIL_SUPPORT"), ["E6","E7","E8","E9","E10","E11","E12"]);
                assert_eq!(ids("REFERENCE_ONLY"), ["E1","E2","E3","E4","E5"]);
                assert_eq!(ids("NEW_UPDATES"), ["E13"]);
            }
            let mut tail = job.progress.tail.clone();
            tail.push(MinutesBlock { markdown: statement, evidence_ids: vec![format!("E{seq}")] });
            let reply = json!({"tail_blocks":tail});
            let (job, delta) = engine.parse(&job, &writer, &reply.to_string()).unwrap();
            engine.commit(job, delta, 0).await.unwrap();
        }
        requests
    }

    let db = Arc::new(LocalSqliteDbPlugin::new().unwrap());
    bcs_db_migrations::run_sqlite_migrations(db.as_ref()).await.unwrap();
    let sqlite = SqlMinutesRepo::new(db, "dev".into(), DbSqlFlavor::Sqlite);
    let memory = requests(Arc::new(MemoryMinutesRepo::default())).await;
    let sql = requests(Arc::new(sqlite)).await;
    assert_eq!(sql.len(), 13);
    for (index, (a, b)) in memory.iter().zip(&sql).enumerate() {
        assert_eq!(a, b, "writer request {}", index + 1);
    }
}
