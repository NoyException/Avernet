//! Display session history and private Bot brief without credential/body error logging.
use anyhow::Result;
use bcs_cli::BcsClient;

pub async fn messages(client: &BcsClient, session: &str, view_bot: Option<&str>, limit: Option<u64>, before: Option<u64>, json: bool) -> Result<()> {
    let result = client
        .session_messages(&session, view_bot, limit, before)
        .await?;


    if json {
        println!("{}", serde_json::to_string(&result)?);
    } else {
        let messages = result.as_array().cloned().unwrap_or_default();
        println!("Messages in session {} ({}):", session, messages.len());
        for msg in messages {
            let ts = msg
                .get("ts")
                .or_else(|| msg.get("timestamp"))
                .and_then(|v| v.as_u64())
                .unwrap_or(0);
            let sender = msg
                .get("sender")
                .or_else(|| msg.get("from"))
                .and_then(|v| v.as_str())
                .unwrap_or("?");
            let content = msg
                .get("content")
                .or_else(|| msg.get("message"))
                .and_then(|v| v.as_str())
                .unwrap_or("");
            // UTF-8 safe truncation per src/bcs/CLAUDE.md
            let preview: &str = match content.char_indices().nth(80) {
                Some((idx, _)) => &content[..idx],
                None => content,
            };
            println!("  [{}] {}: {}", ts, sender, preview);
        }
    }
    Ok(())
}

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
