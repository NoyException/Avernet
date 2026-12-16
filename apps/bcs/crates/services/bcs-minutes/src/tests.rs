use super::*;
use bcs_service_api::types::minutes::MinutesSource;

fn source(seq: i64, text: &str) -> MinutesSource {
    MinutesSource {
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
            markdown: "甲称周四交合同".into(),
            evidence_ids: vec!["E1".into()],
        }],
        ..Default::default()
    };
    let plan = writer::plan(&p, &cross, &[], &prior).unwrap();
    let Stage::Write {
        updates,
        allowed,
        candidates,
    } = plan.stage
    else {
        panic!()
    };
    let mut draft = json!({"tail_blocks":[{"markdown":"甲说明周五交合同","evidence_ids":["E2"]}]});
    let parse = |draft: &serde_json::Value| {
        writer::parse(&draft.to_string(), &updates, &allowed, &p.tail, &candidates)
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
            markdown: prior[0].statement.clone(),
            evidence_ids: vec!["E1".into()],
        }],
        ..Default::default()
    };
    let plan = writer::plan(&p, &new, &[], &prior).unwrap();
    let Stage::Write {
        updates,
        allowed,
        candidates,
    } = plan.stage
    else {
        panic!()
    };
    let parse = |draft: serde_json::Value| {
        writer::parse(&draft.to_string(), &updates, &allowed, &p.tail, &candidates)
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
    assert!(
        history
            .iter()
            .all(|h| h.text.starts_with('始') && h.text.ends_with('终'))
    );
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
    let ids = ["E1".into()];
    let (fixed, tail) = writer::parse(&draft.to_string(), &ids, &ids, &[], &[]).unwrap();
    assert_eq!(fixed.len(), 2);
    assert!(body(&fixed).contains(table) && body(&fixed).contains(list));
    assert_eq!(body(&tail), code);
    for text in ["## 孤立标题", "\n", "一段\n\n二段", "```rust\nunclosed"] {
        let draft = json!({"tail_blocks":[{"markdown":text,"evidence_ids":["E1"]}]});
        assert!(
            writer::parse(&draft.to_string(), &ids, &ids, &[], &[]).is_err(),
            "{text}"
        );
    }
    let split = json!({"tail_blocks":[{"markdown":"- 甲","evidence_ids":["E1"]},{"markdown":"- 乙","evidence_ids":["E1"]}]});
    assert!(writer::parse(&split.to_string(), &ids, &ids, &[], &[]).is_err());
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
            markdown: text,
            evidence_ids: vec!["E1".into()],
        }];
        let plan = writer::plan(&p, &ev[1..], &fixed, &ev[..1]).unwrap();
        let Stage::Write {
            updates,
            allowed,
            candidates,
        } = plan.stage
        else {
            panic!()
        };
        assert_eq!(
            writer::parse(&draft.to_string(), &updates, &allowed, &p.tail, &candidates).is_ok(),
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
        let Stage::Write {
            updates,
            allowed,
            candidates,
        } = plan.stage
        else {
            panic!()
        };
        assert_eq!(
            writer::parse(
                &duplicate.to_string(),
                &updates,
                &allowed,
                &p.tail,
                &candidates
            )
            .is_ok(),
            same_event
        );
    }
}
