use super::*;
use bcs_db_local::LocalSqliteDbPlugin;

#[tokio::test]
async fn minutes_upgrade_tracks_cancellations_that_predate_the_first_claim() -> DbResult<()> {
    let db = LocalSqliteDbPlugin::new()?;
    run_sqlite_bootstrap_tables(&db).await?;
    for migration in SQLITE_VERSIONED_MIGRATIONS
        .iter()
        .filter(|m| m.version < 49)
    {
        apply_sqlite_migration(&db, migration).await?;
    }
    db.execute(DbStatement::new(
        "INSERT INTO bcs_message_deliveries (
            env,delivery_id,source_message_id,source_session_seq,session_id,group_id,target_bot_id,
            flow_kind,kind,status,state_version,may_have_been_sent,available_at_ms,created_at_ms,
            updated_at_ms,attempt_no,semantic_projection_json)
         VALUES ('dev','d1','old',3,'s','g','a','group','send','cancelled',0,0,0,0,0,0,'{}'),
                ('dev','d2','old',3,'s','g','b','group','send','bound',0,0,0,0,0,0,'{}'),
                ('dev','d3','ordinary',4,'s','g','a','group','send','expired',0,0,0,0,0,0,'{}')",
    ))
    .await?;
    run_sqlite_migrations(&db).await?;
    run_sqlite_migrations(&db).await?;
    let rows = db
        .query(DbStatement::new(
            "SELECT source_seq,epoch,cancelled,live_targets FROM bcs_minutes_epochs WHERE cancelled>0 AND env='dev' AND session_id='s'",
        ))
        .await?;
    assert_eq!(rows.len(), 1);
    assert_eq!(db_get_column::<i64>(&rows[0], "source_seq")?, 3);
    assert_eq!(db_get_column::<i64>(&rows[0], "epoch")?, 0);
    assert_eq!(db_get_column::<i64>(&rows[0], "live_targets")?, 1);
    assert!(db.query(DbStatement::new("SELECT * FROM bcs_minutes_ranges")).await?.is_empty());
    db.execute(DbStatement::new("UPDATE bcs_message_deliveries SET status='expired' WHERE delivery_id='d2'")).await?;
    let versions = db.query(DbStatement::new(
        "SELECT visibility FROM bcs_minutes_ranges WHERE env='dev' AND session_id='s' AND shift_bits=0 AND block_no=2"
    )).await?;
    assert_eq!(db_get_column::<i64>(&versions[0], "visibility")?, 1);
    Ok(())
}
