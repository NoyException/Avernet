use super::*;
use bcs_service_api::types::minutes::MinutesSource;

fn draft_prompt(updates: &[&str], allowed: &[&str]) -> MinutesPrompt {
    MinutesPrompt {
        system: "",
        user: json!({"READ_ONLY_WINDOW":[]}).to_string(),
        stage: Stage::Write {
            updates: updates.iter().map(|id| (*id).into()).collect(),
            allowed: allowed.iter().map(|id| (*id).into()).collect(),
            candidates: vec![],
        },
    }
}

fn source(seq: i64, text: &str) -> MinutesSource {
    MinutesSource {
        deferred: false,
        speaker_name: None,
        activity: None,
        event_id: format!("m{seq}"),
        seq,
        speaker: "甲".into(),
        text: text.into(),
        lane: "room".into(),
        occurred_at: seq as u64,
        reference_readers: vec!["a".into()],
    }
}

fn row(statement: &str, ids: &[&str]) -> serde_json::Value {
    json!({"statement":statement,"statement_type":"judgment","detail":null,"source_event_ids":ids})
}

#[test]
fn immediate_correction_can_drop_old_value_and_old_evidence_binding() {
    let old = source(1, "周四交合同");
    let fix = source(2, "是周五，刚才说错了");
    let reply = json!({"evidences":[row("甲说明周五交合同",&["m2","m1"])]});
    let same = extract::parse(&reply.to_string(), &[old.clone(), fix.clone()], &[], 0).unwrap();
    assert_eq!(same.len(), 1);
    let cross = extract::parse(&reply.to_string(), &[fix], std::slice::from_ref(&old), 1).unwrap();
    assert!(cross[0].sources[0].context && !cross[0].sources[1].context);
    let prior = extract::parse(
        &json!({"evidences":[row("甲称周四交合同",&["m1"])]}).to_string(),
        &[old],
        &[],
        0,
    )
    .unwrap();
    let p = Progress {
        tail: vec![MinutesBlock {
            recovery: None,
            markdown: "甲称周四交合同".into(),
            evidence_ids: vec!["E1".into()],
        }],
        ..Default::default()
    };
    let plan = writer::plan(&p, &cross, &[], &prior).unwrap();
    let input: serde_json::Value = serde_json::from_str(&plan.user).unwrap();
    assert_eq!(input["REQUIRED_EVIDENCE_IDS"], json!(["E2"]));
    assert_eq!(input["RELEASE_CANDIDATES"][0]["evidence_id"], "E1");
    let mut draft = json!({"tail_blocks":[{"markdown":"甲说明周五交合同","evidence_ids":["E2"]}]});
    let parse = |draft: &serde_json::Value| {
        writer::parse(&draft.to_string(), &p.tail, &plan)
    };
    assert!(parse(&draft).is_err());
    draft["released"] =
        json!([{"evidence_id":"E1","replacement_id":"E2","reason":"immediate_correction"}]);
    let (_, tail) = parse(&draft).unwrap();
    assert_eq!(writer::ids(&tail), ["E2"]);
    assert!(!body(&tail).contains("周四"));
    draft["released"][0]["reason"] = json!("duplicate");
    assert!(parse(&draft).is_err());
}

#[test]
fn unrelated_update_cannot_retire_an_active_decision() {
    let old = source(1, "决定周五发货");
    let mut next = source(2, "茶水已备好");
    next.speaker = "乙".into();
    let mut claim = row("甲决定周五发货", &["m1"]);
    claim["statement_type"] = json!("decision_constraint");
    let prior = extract::parse(&json!({"evidences":[claim]}).to_string(), &[old], &[], 0).unwrap();
    let new = extract::parse(
        &json!({"evidences":[row("乙报告茶水已备好",&["m2"])]}).to_string(),
        &[next],
        &[],
        1,
    )
    .unwrap();
    let p = Progress {
        tail: vec![MinutesBlock {
            recovery: None,
            markdown: prior[0].statement.clone(),
            evidence_ids: vec!["E1".into()],
        }],
        ..Default::default()
    };
    let plan = writer::plan(&p, &new, &[], &prior).unwrap();
    let parse = |draft: serde_json::Value| {
        writer::parse(&draft.to_string(), &p.tail, &plan)
    };
    let update = json!({"markdown":"乙报告茶水已备好","evidence_ids":["E2"]});
    assert!(parse(json!({"tail_blocks":[update]})).is_err());
    assert!(
        parse(json!({"tail_blocks":[update], "released":[
        {"evidence_id":"E1","replacement_id":"E2","reason":"immediate_correction"}]}))
        .is_err()
    );
    assert!(parse(json!({"tail_blocks":[p.tail[0],update]})).is_ok());
}

#[test]
fn extraction_rejects_unsupported_amount_condition() {
    let original = source(1, "确认选竹廊，预算调整为 6,500 元。设备费另加 600 元。");
    let unsupported = row("预算调整为 6,500 元（含设备费）", &["m1"]);
    assert!(extract::parse(
        &json!({"evidences":[unsupported]}).to_string(),
        std::slice::from_ref(&original),
        &[],
        0,
    )
    .is_err());

    let supported = row("预算调整为 6,500 元，设备费另加 600 元", &["m1"]);
    assert!(extract::parse(
        &json!({"evidences":[supported]}).to_string(),
        &[original],
        &[],
        0,
    )
    .is_ok());
}

#[test]
fn risk_guard_distinguishes_units_additions_and_pending_status() {
    let source = source(1, "预算为6,500.00元，设备费另加600元，待确认是否含税。");
    let accepted = row("预算为6500元，设备费另加600元，待确认是否含税", &["m1"]);
    assert!(extract::parse(
        &json!({"evidences":[accepted]}).to_string(),
        std::slice::from_ref(&source),
        &[],
        0,
    )
    .is_ok());
    assert!(extract::risk_supported("1. 事项\n2. 另一项", "事项 另一项"));
    assert!(extract::risk_supported("## 1. 事项", "事项"));
    for statement in [
        "预算为6500美元，设备费另加600元，待确认是否含税",
        "预算为6500元，设备费不含600元，待确认是否含税",
        "预算为6500元，设备费另加600元，已下单含税",
    ] {
        assert!(extract::parse(
            &json!({"evidences":[row(statement, &["m1"])]}).to_string(),
            std::slice::from_ref(&source),
            &[],
            0,
        )
        .is_err(), "unsupported risk rewrite: {statement}");
    }
}

#[test]
fn writer_rejects_condition_invented_by_combining_evidence() {
    let budget = source(1, "预算调整为 6,500 元");
    let equipment = source(2, "设备费另加 600 元");
    let evidence = extract::parse(
        &json!({"evidences":[
            row("预算调整为 6,500 元", &["m1"]),
            row("设备费另加 600 元", &["m2"])
        ]})
        .to_string(),
        &[budget, equipment],
        &[],
        0,
    )
    .unwrap();
    let plan = writer::plan(&Progress::default(), &evidence, &[], &[]).unwrap();
    let bad = json!({"tail_blocks":[{
        "markdown":"预算调整为 6,500 元（含设备费）。",
        "evidence_ids":["E1","E2"]
    }]});
    assert!(writer::parse(&bad.to_string(), &[], &plan).is_err());

    let good = json!({"tail_blocks":[{
        "markdown":"预算调整为 6,500 元，设备费另加 600 元。",
        "evidence_ids":["E1","E2"]
    }]});
    assert!(writer::parse(&good.to_string(), &[], &plan).is_ok());
}

#[test]
fn validate_all_before_discarding_history_only_claims() {
    let history = [source(1, "甲报告A")];
    let new = [source(2, "甲转述乙认为B")];
    let valid = json!({"evidences":[row("旧判断",&["m1"]),row("甲转述乙认为B",&["m2"])]});
    let items = extract::parse(&valid.to_string(), &new, &history, 0).unwrap();
    assert_eq!(items.len(), 1);
    assert_eq!(items[0].sources[0].speaker, "甲");
    assert_eq!(items[0].context_event_ids, ["m1"]);
    for bad in [
        row("未知", &["m0"]),
        row("重复", &["m1", "m1"]),
        row("", &["m1"]),
        json!({"statement":"缺字段","statement_type":"state","source_event_ids":["m1"]}),
    ] {
        let mut reply = valid.clone();
        reply["evidences"][0] = bad;
        assert!(extract::parse(&reply.to_string(), &new, &history, 0).is_err());
    }
}

#[test]
fn visibility_precedes_reference_limit_and_focus_remains_whole() {
    let long = "始".to_owned() + &"中".repeat(10000) + "终";
    let mut past = Vec::new();
    for n in 1..=30 {
        let mut item = source(n, &long);
        if n > 5 {
            item.lane = "public".into();
        }
        if n > 20 {
            item.reference_readers = vec!["foreign".into()];
            item.text = "不可见".into();
        }
        past.push(item);
    }
    let rows = [source(31, &long), source(32, &long)];
    let prompt = extract::plan(&rows, &past, 32).unwrap();
    assert!(size(prompt.system, &prompt.user) <= MAX);
    assert!(!prompt.user.contains("不可见") && !prompt.user.contains("foreign"));
    let Stage::Extract {
        focus,
        history,
        through,
    } = prompt.stage
    else {
        panic!()
    };
    assert_eq!(focus.len(), 1);
    assert_eq!(through, 31);
    assert_eq!(focus[0].text, long);
    assert_eq!(history.len(), 15);
    assert_eq!(history[4].seq, 5);
    assert_eq!(history[5].seq, 11);
    assert!(history.iter().map(|h| h.text.len()).sum::<usize>() <= 32768);
    assert!(history.iter().all(|h| {
        let text = h
            .text
            .strip_prefix("【原文分片 1/6】\n")
            .unwrap_or(&h.text);
        text.starts_with('始') && text.ends_with('终')
    }));
    let mut private = source(33, "另一个受众");
    private.lane = "private".into();
    let rows = [source(32, "前一条"), private, source(34, "后一条")];
    assert!(matches!(
        extract::plan(&rows, &[], 34).unwrap().stage,
        Stage::Extract { through: 32, .. }
    ));
}

#[test]
fn tables_lists_and_fences_freeze_as_whole_units() {
    let table = "| 项目 | 数量 |\n|---|---|\n| A | 1 |\n| B | 2 |";
    let list = "- 任务\n  - 联系甲\n  - 审核";
    let code = format!("```text\n{}```", "甲报告\n".repeat(12));
    let draft = json!({"tail_blocks":([table,list,code.as_str()]).map(|text|json!({"markdown":text,"evidence_ids":["E1"]}))});
    let plan = draft_prompt(&["E1"], &["E1"]);
    let (fixed, tail) = writer::parse(&draft.to_string(), &[], &plan).unwrap();
    assert_eq!(fixed.len(), 2);
    assert!(body(&fixed).contains(table) && body(&fixed).contains(list));
    assert_eq!(body(&tail), code);
    for text in ["## 孤立标题", "\n", "一段\n\n二段", "```rust\nunclosed"] {
        let draft = json!({"tail_blocks":[{"markdown":text,"evidence_ids":["E1"]}]});
        assert!(
            writer::parse(&draft.to_string(), &[], &plan).is_err(),
            "{text}"
        );
    }
    let split = json!({"tail_blocks":[{"markdown":"- 甲","evidence_ids":["E1"]},{"markdown":"- 乙","evidence_ids":["E1"]}]});
    assert!(writer::parse(&split.to_string(), &[], &plan).is_err());
}

#[test]
fn cutoff_prevents_new_decision_and_unsupported_remaining_action() {
    let owner = MinutesOwner {
        session: "s".into(),
        tenant: None,
        user: None,
        actor: "bot".into(),
        policy: "p".into(),
        cutoff: Some(44),
        join: Some("j".into()),
    };
    let input = [source(44, "撤回库存判断")];
    let e = extract::parse(
        &json!({"evidences":[row("甲撤回库存判断",&["m44"])]}).to_string(),
        &input,
        &[],
        0,
    )
    .unwrap();
    let mut reply = json!({"matters":[{"subject":"库存","summary":{"text":"甲撤回判断","refs":["S1"]},"remaining":[]}]});
    let b = brief::parse(&owner, &reply.to_string(), &e).unwrap();
    assert_eq!(b.references["S1"], ["m44"]);
    assert!(!b.markdown.contains("周一"));
    reply["matters"][0]["remaining"] = json!([{"text":"周一上线","refs":["S2"]}]);
    assert!(brief::parse(&owner, &reply.to_string(), &e).is_err());
}

#[test]
fn reversal_can_cite_only_the_frozen_evidence_in_the_actual_window() {
    let inputs = [source(1, "同意周五上线"), source(2, "改周一")];
    let ev = extract::parse(
        &json!({"evidences":[row("甲决定周五上线",&["m1"]),
        row("甲改为周一上线",&["m2"])]})
        .to_string(),
        &inputs,
        &[],
        0,
    )
    .unwrap();
    let draft =
        json!({"tail_blocks":[{"markdown":"甲将原定周五上线改为周一","evidence_ids":["E1","E2"]}]});
    for (text, visible) in [
        ("原定周五上线".to_owned(), true),
        ("过长".repeat(6000), false),
    ] {
        let p = Progress {
            fixed_count: 1,
            fixed_bytes: text.len(),
            ..Default::default()
        };
        let fixed = [MinutesBlock {
            recovery: None,
            markdown: text,
            evidence_ids: vec!["E1".into()],
        }];
        let plan = writer::plan(&p, &ev[1..], &fixed, &ev[..1]).unwrap();
        assert_eq!(
            writer::parse(&draft.to_string(), &p.tail, &plan).is_ok(),
            visible
        );
    }
}

#[test]
fn duplicate_release_requires_the_same_source_occurrence() {
    let mut ev = extract::parse(
        &json!({"evidences":[
            row("甲决定发货", &["m1"]), row("甲决定发货", &["m2"])
        ]})
        .to_string(),
        &[source(1, "决定发货"), source(2, "决定发货")],
        &[],
        0,
    )
    .unwrap();
    let p = Progress {
        tail: vec![MinutesBlock {
            recovery: None,
            markdown: ev[0].statement.clone(),
            evidence_ids: vec!["E1".into()],
        }],
        ..Default::default()
    };
    let duplicate = json!({"tail_blocks":[{"markdown":"甲决定发货","evidence_ids":["E2"]}],
        "released":[{"evidence_id":"E1","replacement_id":"E2","reason":"duplicate"}]});
    for same_event in [false, true] {
        if same_event {
            ev[1].sources = ev[0].sources.clone();
            ev[1].source_seq = ev[0].source_seq;
        }
        let plan = writer::plan(&p, &ev[1..], &[], &ev[..1]).unwrap();
        assert_eq!(
            writer::parse(&duplicate.to_string(), &p.tail, &plan).is_ok(),
            same_event
        );
    }
}

#[test]
fn frozen_references_cannot_create_standalone_blocks_in_the_tail() {
    let plan = draft_prompt(&["E3"], &["E1", "E2", "E3"]);
    let previous = [MinutesBlock {
        recovery: None,
        markdown: "乙也报告已签收。".into(),
        evidence_ids: vec!["E2".into()],
    }];
    let parse = |draft: serde_json::Value| {
        writer::parse(&draft.to_string(), &previous, &plan)
    };
    let update = json!({"markdown":"甲更正：只签收了一份。","evidence_ids":["E1","E3"]});
    // Even a paraphrase or a completely different position is still read-only.
    let copy = json!({"markdown":"此前甲已签收。","evidence_ids":["E1"]});
    assert!(parse(json!({"tail_blocks":[previous[0], copy, update]})).is_err());
    let mixed = json!({"markdown":"甲和乙都已签收。","evidence_ids":["E1","E2"]});
    assert!(parse(json!({"tail_blocks":[mixed, update]})).is_err());
    assert!(parse(json!({"tail_blocks":[previous[0], update]})).is_ok());
    // Equal text from a distinct source must not be silently deduplicated.
    let same = json!({"markdown":previous[0].markdown,"evidence_ids":["E3"]});
    let (_, tail) = parse(json!({"tail_blocks":[previous[0], same]})).unwrap();
    assert_eq!(tail.len(), 2);
}

#[test]
fn multi_fact_corrections_keep_all_ids_even_when_replanning_after_failure() {
    let event = source(1, "周四到货，运费十元");
    let prior = extract::parse(
        &json!({"evidences":[row("周四到货", &["m1"]), row("运费十元", &["m1"])]}).to_string(),
        std::slice::from_ref(&event), &[], 0,
    ).unwrap();
    let correction = extract::parse(
        &json!({"evidences":[row("改为周五到货", &["m2", "m1"])]}).to_string(),
        &[source(2, "更正为周五到货")], &[event], 2,
    ).unwrap();
    let mut p = Progress {
        tail: prior.iter().map(|e| MinutesBlock {
            recovery: None,
            markdown: e.statement.clone(), evidence_ids: vec![e.evidence_id.clone()],
        }).collect(),
        ..Default::default()
    };
    let first = writer::plan(&p, &correction, &[], &prior).unwrap();
    p.failures = 1;
    assert_eq!(writer::plan(&p, &correction, &[], &prior).unwrap().system, first.system);
    p.model_failures = 1;
    let retry = writer::plan(&p, &correction, &[], &prior).unwrap();
    assert_eq!(retry.user, first.user);
    assert_ne!(retry.system, first.system);
    assert!(size(retry.system, &retry.user) <= MAX);
    let input: serde_json::Value = serde_json::from_str(&first.user).unwrap();
    assert_eq!(input["RELEASE_CANDIDATES"], json!([]));
    assert_eq!(input["REQUIRED_EVIDENCE_IDS"], json!(["E1", "E2", "E3"]));
    let mut draft = json!({"tail_blocks":[
        {"markdown":"甲更正为周五到货。","evidence_ids":["E3"]}, p.tail[1]
    ]});
    let parse = |value: &serde_json::Value| {
        writer::parse(&value.to_string(), &p.tail, &retry)
    };
    assert!(parse(&draft).is_err());
    draft["tail_blocks"][0]["evidence_ids"] = json!(["E1","E3"]);
    assert!(parse(&draft).is_ok());
}

#[test]
fn headed_comparison_can_grow_and_freeze_without_splitting_its_references() {
    let table = "## 甲报告的打样进度\n\n| 样本 | 数量 | 状态 |\n|---|---|---|\n| A | 3 张 | 未验收 |\n| B | 4 张 | 已验收 |";
    let previous = [MinutesBlock {
        recovery: None,
        markdown: table.into(),
        evidence_ids: vec!["E1".into()],
    }];
    let expanded = format!("{table}\n| C | 6 张 | 待送样 |");
    let steps = (1..=12).map(|n| format!("{n}. 复核第 {n} 批\n")).collect::<String>();
    let draft = json!({"tail_blocks":[
        {"markdown":expanded,"evidence_ids":["E1","E2"]},
        {"markdown":steps,"evidence_ids":["E3"]}
    ]});
    let plan = draft_prompt(&["E2", "E3"], &["E1", "E2", "E3"]);
    let (fixed, tail) = writer::parse(&draft.to_string(), &previous, &plan).unwrap();
    assert_eq!(fixed.len(), 1);
    assert_eq!(fixed[0].markdown.trim_end(), expanded);
    assert_eq!(fixed[0].evidence_ids, ["E1", "E2"]);
    assert_eq!(tail.len(), 1);
    assert_eq!(tail[0].markdown, steps);
}

#[test]
fn cross_round_comparison_regroups_editable_prose_but_not_frozen_or_context_claims() {
    let prior = source(1, "甲报甲型12元、乙型18元、丙型15元，还需复核运费");
    let new = source(2, "暂不下单");
    let facts = extract::parse(
        &json!({"evidences":[row("还需复核运费", &["m1"]), row("甲型12元", &["m1"]),
            row("乙型18元", &["m1"]), row("丙型15元", &["m1"])]}).to_string(),
        std::slice::from_ref(&prior), &[], 0,
    ).unwrap();
    let action = extract::parse(
        &json!({"evidences":[row("甲要求暂不下单", &["m1", "m2"])]}).to_string(),
        &[new], &[prior], 4,
    ).unwrap();
    let paragraph = |e: &Evidence| MinutesBlock {
        recovery: None,
        markdown: format!("{}。\n\n", e.statement),
        evidence_ids: vec![e.evidence_id.clone()],
    };
    let fixed = [paragraph(&facts[0])];
    let p = Progress {
        fixed_count: 1, fixed_bytes: body(&fixed).len(),
        tail: facts[1..3].iter().map(paragraph).collect(), ..Default::default()
    };
    let updates = [facts[3].clone(), action[0].clone()];
    let plan = writer::plan(&p, &updates, &fixed, &facts[..3]).unwrap();
    let input: serde_json::Value = serde_json::from_str(&plan.user).unwrap();
    assert_eq!(input["TAIL_BLOCKS"], json!(p.tail));
    assert!(input.get("VISIBLE_TAIL").is_none());
    assert!(input.get("SHARED_WITH_FIXED").is_none());
    assert_eq!(input["SAME_MESSAGE_GROUPS"], json!([["E2", "E3", "E4"]]));
    assert_eq!(input["REFERENCE_ONLY"][0]["evidence_id"], "E1");
    let mut draft = json!({"tail_blocks":[
        {"markdown":"## 甲的报价\n\n| 型号 | 单价（元） |\n|---|---:|\n| 甲 | 12 |\n| 乙 | 18 |\n| 丙 | 15 |", "evidence_ids":["E2", "E3", "E4"]},
        {"markdown":"甲要求暂不下单。", "evidence_ids":["E5"]}
    ]});
    let parse = |reply: &serde_json::Value| writer::parse(&reply.to_string(), &p.tail, &plan);
    let (frozen, tail) = parse(&draft).unwrap();
    assert!(frozen.is_empty());
    assert_eq!(tail.len(), 2);
    assert_eq!(tail[0].evidence_ids, ["E2", "E3", "E4"]);
    draft["tail_blocks"][0]["evidence_ids"] = json!(["E2", "E4"]);
    assert!(parse(&draft).is_err());
}

#[test]
fn optional_layout_index_never_displaces_an_update_at_the_request_limit() {
    let mut facts = extract::parse(
        &json!({"evidences":[row("甲型12元", &["m1"]), row("乙型18元", &["m1"])]}).to_string(),
        &[source(1, "甲型12元、乙型18元")], &[], 0,
    ).unwrap();
    let p = Progress::default();
    let first = writer::plan(&p, &facts, &[], &[]).unwrap();
    let mut input: serde_json::Value = serde_json::from_str(&first.user).unwrap();
    assert!(input.as_object_mut().unwrap().remove("SAME_MESSAGE_GROUPS").is_some());
    // Pad metadata, not the limited statement/detail fields, to exercise the wire budget.
    let padding = MAX - size(first.system, &input.to_string());
    facts[0].sources[0].speaker.push_str(&"x".repeat(padding));
    let prompt = writer::plan(&p, &facts, &[], &[]).unwrap();
    assert_eq!(size(prompt.system, &prompt.user), MAX);
    assert!(!prompt.user.contains("SAME_MESSAGE_GROUPS"));
    assert!(matches!(prompt.stage, Stage::Write { updates, .. } if updates.len() == 2));
}

fn block(text: &str, ids: &[&str]) -> MinutesBlock {
    MinutesBlock {
        recovery: None,
        markdown: text.into(),
        evidence_ids: ids.iter().map(|id| (*id).into()).collect(),
    }
}

const COMPARISON: &str = "## 场地报价\n\n| 场地 | 单场（元） |\n|---|---:|\n| 松厅 | 900 |\n| 竹廊 | 650 |\n| 溪台 | 420 |";

#[test]
fn comparison_leads_its_detail_lists_before_the_checkpoint_freezes() {
    let prior = source(1, "松厅900元、竹廊650元、溪台420元");
    let facts = extract::parse(
        &json!({"evidences":[row("松厅900元", &["m1"]), row("竹廊650元", &["m1"]),
            row("溪台420元", &["m1"])]}).to_string(), &[prior], &[], 0,
    ).unwrap();
    let lead = block("以下报价尚未确认。", &["E1"]);
    let p = Progress { tail: vec![lead.clone()], ..Default::default() };
    let plan = writer::plan(&p, &facts[1..], &[], &facts[..1]).unwrap();
    let mut draft = vec![
        lead,
        block("### 松厅\n\n- 照明\n- 雨备", &["E1"]),
        block("### 竹廊\n\n- 遮雨\n- 排队", &["E2"]),
        block("### 溪台\n\n- 防晒\n- 限流", &["E3"]),
        block(COMPARISON, &["E2", "E1", "E3"]),
    ];
    let parse = |draft: &[MinutesBlock], prompt: &MinutesPrompt| {
        writer::parse(&json!({"tail_blocks":draft}).to_string(), &p.tail, prompt).unwrap()
    };
    let (fixed, tail) = parse(&draft, &plan);
    assert_eq!(fixed.len(), 2);
    assert_eq!(fixed[0].markdown.trim(), draft[0].markdown);
    assert_eq!(fixed[1].markdown.trim(), COMPARISON);
    assert_eq!(fixed[1].evidence_ids, draft[4].evidence_ids);
    assert_eq!(tail.len(), 3);
    for (detail, expected) in tail.iter().zip(&draft[1..4]) {
        assert_eq!(detail.markdown.trim(), expected.markdown);
        assert_eq!(detail.evidence_ids, expected.evidence_ids);
    }
    // Without a common primary utterance, or across a different topic, a
    // decision, or an ordered procedure, the writer's order is authoritative.
    let separate = draft_prompt(&["E2", "E3"], &["E1", "E2", "E3"]);
    assert!(body(&parse(&draft, &separate).1).trim().ends_with(COMPARISON));
    for other in ["### 物资\n\n- 复核", "决定暂缓。", "### 竹廊\n\n1. 先核对"] {
        draft[2] = block(other, &["E2"]);
        assert!(body(&parse(&draft, &separate).1).trim().ends_with(COMPARISON));
    }
}

#[test]
fn shared_support_hint_is_window_scoped_and_does_not_release_editable_details() {
    let facts = extract::parse(
        &json!({"evidences":[row("甲型12元，需复检", &["m1"]), row("乙型18元", &["m1"]),
            row("运费另计", &["m2"]), row("周五前复检", &["m3"])]}).to_string(),
        &[source(1, "甲型12元，需复检，乙型18元"), source(2, "运费另计"),
            source(3, "周五前复检")], &[], 0,
    ).unwrap();
    let fixed = [
        block(&"x".repeat(32768), &["E3"]),
        block("| 型号 | 元 |\n|---|---:|\n| 甲 | 12 |\n| 乙 | 18 |", &["E1", "E2"]),
    ];
    let p = Progress {
        fixed_count: 2, fixed_bytes: body(&fixed).len(),
        tail: vec![block("甲型需复检，运费另计。", &["E1", "E3"])], ..Default::default()
    };
    let plan = writer::plan(&p, &facts[3..], &fixed, &facts[..3]).unwrap();
    let input: serde_json::Value = serde_json::from_str(&plan.user).unwrap();
    assert_eq!(input["ARCHIVE"]["omitted_blocks"], 1);
    assert_eq!(input["SHARED_WITH_FIXED"], json!(["E1"]));
    assert_eq!(input["REFERENCE_ONLY"][0]["evidence_id"], "E2");
    assert_eq!(input["REQUIRED_EVIDENCE_IDS"], json!(["E1", "E3", "E4"]));
    let mut draft = json!({"tail_blocks":[block("甲型周五前复检，运费另计。", &["E3", "E4"])]});
    assert!(writer::parse(&draft.to_string(), &p.tail, &plan).is_err());
    draft["tail_blocks"][0]["evidence_ids"] = json!(["E1", "E3", "E4"]);
    let (_, tail) = writer::parse(&draft.to_string(), &p.tail, &plan).unwrap();
    assert_eq!(tail.len(), 1);
    assert_eq!(tail[0].markdown, "甲型周五前复检，运费另计。");
}

#[test]
fn retry_requires_both_editable_tables_even_when_only_the_last_paragraph_changes() {
    let facts = extract::parse(
        &json!({"evidences":[row("甲型10件", &["m1"]), row("乙型20件", &["m1"]),
            row("甲型置于入口", &["m1"]), row("乙型置于展台", &["m1"]),
            row("登记箱号", &["m2"]), row("复检前登记", &["m3"])]}).to_string(),
        &[source(1, "甲型10件置于入口，乙型20件置于展台"), source(2, "登记箱号"),
            source(3, "复检前登记")], &[], 0,
    ).unwrap();
    let count = block("## 清点\n\n| 型号 | 数量 |\n|---|---:|\n| 甲 | 10 |\n| 乙 | 20 |", &["E1", "E2"]);
    let place = block("## 摆放\n\n| 型号 | 位置 |\n|---|---|\n| 甲 | 入口 |\n| 乙 | 展台 |", &["E3", "E4"]);
    let p = Progress {
        model_failures: 1,
        tail: vec![count.clone(), place.clone(), block("登记箱号。", &["E5"])],
        ..Default::default()
    };
    let retry = writer::plan(&p, &facts[5..], &[], &facts[..5]).unwrap();
    let input: serde_json::Value = serde_json::from_str(&retry.user).unwrap();
    assert_eq!(input["TAIL_BLOCKS"], json!(p.tail));
    assert_eq!(input["READ_ONLY_WINDOW"], json!([]));
    let change = block("复检前登记箱号。", &["E5", "E6"]);
    let patch = json!({"tail_blocks":[change]});
    assert!(writer::parse(&patch.to_string(), &p.tail, &retry).is_err());
    let full = json!({"tail_blocks":[count, place, change]});
    let (mut fixed, tail) = writer::parse(&full.to_string(), &p.tail, &retry).unwrap();
    fixed.extend(tail);
    assert_eq!(fixed.len(), 3);
    assert_eq!(fixed[0].markdown.trim_end(), count.markdown);
    assert_eq!(fixed[1].markdown.trim_end(), place.markdown);
    assert_eq!(fixed[2].markdown, change.markdown);
}

#[test]
fn frozen_table_shared_with_active_explanations_cannot_be_republished() {
    let ids = ["E1", "E2", "E3"];
    let table = block(COMPARISON, &ids);
    let details = block("三个地点的排队动线都需现场复核。", &ids);
    let update = block("暂不订场。", &["E4"]);
    let mut plan = draft_prompt(&["E4"], &["E1", "E2", "E3", "E4"]);
    plan.user = json!({"READ_ONLY_WINDOW":[table]}).to_string();
    let parse = |blocks: &[MinutesBlock]| writer::parse(
        &json!({"tail_blocks":blocks}).to_string(), std::slice::from_ref(&details), &plan,
    );
    let copy = block(&COMPARISON.replace(" | ", "|").replace("---:", ":---"), &["E3", "E2", "E1"]);
    let (_, tail) = parse(&[copy.clone(), details.clone(), update.clone()]).unwrap();
    assert_eq!(tail.len(), 2);
    assert_eq!(tail[0].evidence_ids, ids);
    assert_eq!(tail[0].markdown.trim(), details.markdown);
    // Deletion cannot stand in for releasing an ID or hide invalid bindings.
    assert!(parse(&[copy, update.clone()]).is_err());
    let invalid = block(COMPARISON, &["E1", "E1", "E2", "E3"]);
    assert!(parse(&[invalid, details.clone(), update.clone()]).is_err());
    // A new heading might carry a limit. Retry instead of either reprinting
    // the body or discarding the new wording. A clean retry can advance.
    let retitled = block(&COMPARISON.replace("场地报价", "场地报价与分配"), &ids);
    assert!(parse(&[retitled, details.clone(), update.clone()]).is_err());
    assert!(parse(&[details.clone(), update]).is_ok());
}

#[test]
fn tail_dedup_keeps_different_occurrences_values_and_non_table_units() {
    let plan = draft_prompt(&["E1", "E2"], &["E1", "E2"]);
    let table = block(COMPARISON, &["E1"]);
    let same_text = block(COMPARISON, &["E2"]);
    let changed = block(&COMPARISON.replace("420", "420（不含税）"), &["E1"]);
    let quote = block(&COMPARISON.lines().map(|l| format!("> {l}\n")).collect::<String>(), &["E1"]);
    let fence = block(&format!("```md\n{COMPARISON}\n```"), &["E1"]);
    let reply = json!({"tail_blocks":[table, table, same_text, changed, quote, fence]});
    let (mut all, tail) = writer::parse(&reply.to_string(), &[], &plan).unwrap();
    all.extend(tail);
    assert_eq!(all.len(), 5);
    for (actual, expected) in all.iter().zip([table, same_text, changed, quote, fence]) {
        assert_eq!(actual.markdown.trim(), expected.markdown.trim());
        assert_eq!(actual.evidence_ids, expected.evidence_ids);
    }
}

#[test]
fn removing_a_copy_must_not_fuse_two_distinct_lists() {
    let plan = draft_prompt(&["E1"], &["E1"]);
    let table = block(COMPARISON, &["E1"]);
    let list = block("- 核对报价", &["E1"]);
    let reply = json!({"tail_blocks":[table, list, table, list]});
    assert!(writer::parse(&reply.to_string(), &[], &plan).is_err());
}

#[test]
fn layout_does_not_synthesize_a_table_from_price_sentences() {
    let mut plan = draft_prompt(&["E1", "E2", "E3"], &["E1", "E2", "E3"]);
    plan.user = json!({
        "READ_ONLY_WINDOW": [],
        "SAME_MESSAGE_GROUPS": [["E1", "E2", "E3"]]
    })
    .to_string();
    let reply = json!({"tail_blocks":[
        {"markdown":"松厅每场 900 元。", "evidence_ids":["E1"]},
        {"markdown":"竹廊每场 650 元。", "evidence_ids":["E2"]},
        {"markdown":"溪台每场 420 元。", "evidence_ids":["E3"]}
    ]});
    let (_, tail) = writer::parse(&reply.to_string(), &[], &plan).unwrap();
    assert_eq!(tail.len(), 3);
    assert!(tail.iter().all(|block| !block.markdown.contains('|')));
    assert_eq!(
        tail.iter().map(|block| block.markdown.trim()).collect::<Vec<_>>(),
        ["松厅每场 900 元。", "竹廊每场 650 元。", "溪台每场 420 元。"]
    );
}

#[test]
fn layout_does_not_silently_remove_repeated_paragraphs() {
    let plan = draft_prompt(&["E1", "E2"], &["E1", "E2"]);
    let repeated = "甲说方案仍待确认。";
    let reply = json!({"tail_blocks":[
        {"markdown":repeated, "evidence_ids":["E1"]},
        {"markdown":repeated, "evidence_ids":["E2"]}
    ]});
    let (_, tail) = writer::parse(&reply.to_string(), &[], &plan).unwrap();
    assert_eq!(tail.len(), 2);
    assert_eq!(tail[0].markdown.trim(), repeated);
    assert_eq!(tail[1].markdown.trim(), repeated);
    assert_eq!(tail[0].evidence_ids, ["E1"]);
    assert_eq!(tail[1].evidence_ids, ["E2"]);
}

#[test]
fn longer_report_supplement_keeps_only_changed_and_new_columns_of_the_same_comparison() {
    let first = "| 地点 | 报价（元） | 席位 |\n|---|---:|---:|\n| 甲厅 | 900 | 48 |\n| 乙廊 | 650 | 32 |";
    let expanded = "| 地点 | 席位 | 报价（元） | 风险 |\n|---|---:|---:|:---|\n| 甲厅 | 48 | 900 | 雨 |\n| 乙廊 | 28 | 650 | 风 |";
    let details = block("预案待确认。", &["E1", "E2"]);
    let old = block(first, &["E1", "E2"]);
    let parse = |text: &str, same_message: bool| {
        let mut plan = draft_prompt(&["E3"], &["E1", "E2", "E3"]);
        let mut input = json!({"READ_ONLY_WINDOW":[old]});
        if same_message {
            input["SAME_MESSAGE_GROUPS"] = json!([["E1", "E2", "E3"]]);
        }
        plan.user = input.to_string();
        let table = block(text, &["E1", "E2", "E3"]);
        let reply = json!({"tail_blocks":[table, details]});
        let (_, tail) = writer::parse(&reply.to_string(), std::slice::from_ref(&details), &plan).unwrap();
        assert_eq!(tail[0].evidence_ids, table.evidence_ids);
        tail[0].markdown.trim_end().to_owned()
    };
    assert_eq!(parse(expanded, true),
        "| 地点 | 席位 | 风险 |\n| --- | ---: | :--- |\n| 甲厅 | 48 | 雨 |\n| 乙廊 | 28 | 风 |");
    assert_eq!(parse(expanded, false), expanded);
    for different in [expanded.replace("元", "美元"), expanded.replace("甲厅", "乙廊"),
        expanded.replace("900", "900（含税）"), format!("## 另一批次\n\n{expanded}"),
        expanded.replace("风", "`风`"), expanded.replace("风", r"风\|雨")] {
        assert_eq!(parse(&different, true), different);
    }
}


#[test]
fn extraction_exhaustion_can_revise_tail_from_the_raw_message() {
    let source = source(2, "甲补充松厅3800元、竹廊4200元，竹廊设备费另加600元。");
    let previous = vec![block("| 场地 | 报价 |\n|---|---:|\n| 松厅 | 3800 |", &["E1"])];
    let job = MinutesJob {
        key: "view".into(),
        owner: MinutesOwner {
            session: "s".into(), tenant: None, user: Some("u".into()),
            actor: "human_u".into(), policy: "view".into(), cutoff: None, join: None,
        },
        progress: Progress {
            observed: 2, extracted: 1, evidence_count: 1, written: 1,
            model_failures: 3, tail: previous.clone(), ..Default::default()
        },
        generation: 0, until: i64::MAX, due: 0,
    };
    let prompt = recovery::repair(&job, &source, &[]).unwrap();
    assert!(matches!(&prompt.stage, Stage::Repair { evidence_id, .. } if evidence_id == "E2"));
    assert!(prompt.user.contains("竹廊设备费另加600元"));
    assert!(!prompt.user.contains("reference_readers") && !prompt.user.contains("lane"));
    let crowded = recovery::repair(&job, &source, &[block(&"a".repeat(MAX), &["E0"])]).unwrap();
    assert_eq!(crowded.user, prompt.user, "omit optional archive, not the tail or original");
    let reply = json!({
        "evidence": {
            "statement": "甲补充竹廊设备费另加600元。",
            "statement_type": "state",
            "detail": null,
            "source_event_ids": ["m2"]
        },
        "tail_blocks": [{
            "markdown": "| 场地 | 报价 | 备注 |\n|---|---:|---|\n| 松厅 | 3800 | — |\n| 竹廊 | 4200 | 设备费另加600元 |",
            "evidence_ids": ["E1", "E2"]
        }]
    });
    let (fixed, tail, evidence) = recovery::parse_repair(&reply.to_string(), &previous, &prompt).unwrap();
    assert!(fixed.is_empty());
    assert_eq!(tail[0].evidence_ids, ["E1", "E2"]);
    assert_eq!(evidence.sources[0].event_id, "m2");
}

#[test]
fn very_long_message_uses_labelled_stratified_chunks() {
    let long = source(1, &("开头".to_owned() + &"中间条目".repeat(30000) + "结尾"));
    let prompt = extract::plan(&[long], &[], 1).unwrap();
    let Stage::Extract { focus, .. } = prompt.stage else { panic!() };
    assert!(focus[0].text.len() <= 49152);
    for i in 1..=6 {
        assert!(focus[0].text.contains(&format!("【原文分片 {i}/6】")));
    }
    assert!(focus[0].text.starts_with("【原文分片 1/6】\n开头"));
    assert!(focus[0].text.ends_with("结尾"));
}


#[test]
fn server_protocol_bugs_and_rejected_model_tables_are_different_errors() {
    let mut prompt = draft_prompt(&["E1"], &["E1"]);
    let reply = json!({"tail_blocks":[block(COMPARISON, &["E1"])]}).to_string();
    assert!(matches!(writer::parse("not json", &[], &prompt), Err(MinutesFailure::ModelInvalid)));
    assert!(writer::parse(&format!("```json\n{reply}\n```"), &[], &prompt).is_ok());
    assert!(matches!(writer::parse(&format!("```json\n{reply}"), &[], &prompt), Err(MinutesFailure::ModelInvalid)));
    prompt.user = "not json".into();
    assert!(matches!(writer::parse(&reply, &[], &prompt), Err(MinutesFailure::Invalid)));
}
