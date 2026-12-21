//! Single matter protocol; source identifiers remain separate from reading text.
use bcs_service_api::application::v1::BotBrief;
use serde_json::json;

fn envelope() -> serde_json::Value {
    json!({"bot_id":"bot-a","cutoff_seq":7,"status":"ready", "markdown":"summary",
           "evidence_count":2,"references":{"S1":["source-event-1"],"S2":["source-event-2"]}})
}

#[test]
fn missing_protocol_and_four_column_payloads_are_rejected() {
    assert!(serde_json::from_value::<BotBrief>(envelope()).is_err());
    let mut value = envelope();
    value["protocol"] = json!("matter-handover-v1");
    value["matters"] = json!([]);
    value["sections"] = json!({});
    assert!(serde_json::from_value::<BotBrief>(value).is_err());
    let mut value = envelope();
    value["protocol"] = json!("unsupported");
    value["matters"] = json!([]);
    assert!(serde_json::from_value::<BotBrief>(value).is_err());
}

#[test]
fn matter_summary_and_remaining_round_trip_without_losing_provenance() {
    let mut value = envelope();
    value["protocol"] = json!("matter-handover-v1");
    value["matters"] = json!([{"subject":"测试与放行","summary":{"text":"测试通过，审批尚未完成","refs":["S1","S2"]},
                            "remaining":[{"text":"审批放行","refs":["S2"]}]}]);
    let result: BotBrief = serde_json::from_value(value).unwrap();
    assert_eq!(result.matters[0].remaining[0].refs,vec!["S2"]);
    assert_eq!(result.references["S1"],vec!["source-event-1"]);
    let again: BotBrief = serde_json::from_value(serde_json::to_value(&result).unwrap()).unwrap();
    assert_eq!(again.protocol,"matter-handover-v1");
    assert_eq!(again.matters,result.matters);
    assert_eq!(again.references,result.references);
}
