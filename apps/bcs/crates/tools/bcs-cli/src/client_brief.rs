//! Private historical brief HTTP helper.
use super::*;

impl BcsClient {
    /// Prepare current cutoff or poll an exact historical snapshot.
    /// Native self mode uses existing BotSelf authentication; --bot-id requires Gateway Human/owned-Bot identity.
    pub async fn session_brief(&self, session: &str, bot: Option<&str>, cutoff: Option<i64>) -> Result<serde_json::Value> {
        let base = self.base_url.trim_end_matches('/');
        let base = base.strip_suffix("/api/v1/collaboration")
            .or_else(|| base.strip_suffix("/openapi/v1/collaboration")).unwrap_or(base);
        let prefix = if bot.is_some() { "openapi" } else { "api" };
        let mut url = reqwest::Url::parse(&format!("{base}/{prefix}/v1/collaboration/sessions/{}/bot-brief", urlencoding::encode(session)))?;
        if let Some(bot) = bot { url.query_pairs_mut().append_pair("bot_id",bot); }
        if let Some(cutoff) = cutoff { url.query_pairs_mut().append_pair("cutoff_seq",&cutoff.to_string()); }
        let request = if cutoff.is_some() { self.http_client.get(url) } else { self.http_client.post(url) };
        let request = if bot.is_none() && self.token.is_some() {
            let mut native = self.clone();
            native.oauth_headers = None;
            native.add_headers(request)
        } else { self.add_auth(request) };
        let response = request.send().await.context("Bot history brief request failed")?;
        if !response.status().is_success() {
            return Err(anyhow!("Bot history brief rejected (HTTP {}); check Gateway authentication, membership and configuration",response.status().as_u16()));
        }
        let value: serde_json::Value = response.json().await.context("Invalid Bot brief response")?;
        if value["code"] != 20000 { return Err(anyhow!("Bot history brief was rejected")); }
        Ok(value["data"].clone())
    }
}
