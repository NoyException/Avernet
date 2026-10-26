use bcs_service_api::application::v1::MinutesSource;
#[test]
fn legacy_source_without_readers_stays_restricted() {
    let mut value=serde_json::json!({"event_id":"e1","seq":1,"speaker":"a","text":"hello","lane":"opaque","occurred_at":1});
    let legacy: MinutesSource=serde_json::from_value(value.clone()).unwrap();
    assert!(legacy.reference_readers.is_empty());
    value["reference_readers"]=serde_json::json!(["a","b"]);
    let new: MinutesSource=serde_json::from_value(value).unwrap();
    let restored: MinutesSource=serde_json::from_value(serde_json::to_value(new).unwrap()).unwrap();
    assert_eq!(restored.reference_readers,vec!["a","b"]);
}
