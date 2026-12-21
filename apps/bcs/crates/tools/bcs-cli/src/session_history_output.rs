//! Display private Bot brief without credential/body error logging.
use anyhow::Result;
use bcs_cli::BcsClient;

pub async fn brief(client: &BcsClient, session: &str, bot: Option<&str>, cutoff: Option<i64>, json: bool) -> Result<()> {
    let result = client.session_brief(session, bot, cutoff).await?;
    if json { println!("{}",serde_json::to_string(&result)?); }
    else {
        println!("Bot history brief: {} | cutoff_seq={} | status={}",result["bot_id"],result["cutoff_seq"],result["status"]);
        if result["status"] == "ready" { println!("{}",result["markdown"].as_str().unwrap_or("")); }
        else if result["status"] == "pending" {
            println!("Use the same session brief command with --cutoff-seq {} to read this snapshot; do not prepare a new one each poll.",result["cutoff_seq"]);
        }
    }
    Ok(())
}
