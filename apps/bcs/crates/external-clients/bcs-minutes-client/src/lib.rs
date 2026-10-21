//! Internal Worker transport. Configuration is operator-owned, never request supplied.
use std::time::Duration;
use async_trait::async_trait;
use bcs_service_api::application::v1::{ApplicationError, MinutesSourcePage, MinutesWorkerPort, SessionMinutes};

pub struct HttpMinutesWorker {
    base: url::Url,
    token: String,
    client: reqwest::Client,
}

impl HttpMinutesWorker {
    pub fn new(endpoint: &str, token: String) -> Result<Self, String> {
        let mut base = url::Url::parse(endpoint).map_err(|_| "Invalid minutes worker URL")?;
        let loopback = matches!(base.host_str(), Some("127.0.0.1" | "localhost" | "[::1]"));
        if !(base.scheme() == "https" || (base.scheme() == "http" && loopback))
            || !base.username().is_empty() || base.password().is_some() || base.query().is_some()
            || base.fragment().is_some() || token.trim().len() < 24 {
            return Err("Minutes worker requires HTTPS or loopback HTTP, no URL credentials/query, and a token".into());
        }
        if !base.path().ends_with('/') { base.set_path(&format!("{}/", base.path())); }
        let client = reqwest::Client::builder().timeout(Duration::from_secs(10))
            .redirect(reqwest::redirect::Policy::none()).build().map_err(|_| "Minutes client unavailable")?;
        Ok(Self { base, token, client })
    }
    fn error() -> ApplicationError { ApplicationError::internal("Minutes worker unavailable") }
}

#[async_trait]
impl MinutesWorkerPort for HttpMinutesWorker {
    async fn prepare_brief(&self, key: &str, bot: &str, cutoff: i64) -> Result<(), ApplicationError> {
        let response = self.client.post(self.base.join("brief").map_err(|_| Self::error())?)
            .bearer_auth(&self.token).json(&serde_json::json!({"view_key":key,"bot_id":bot,"cutoff_seq":cutoff,"protocol":bcs_service_api::application::v1::BOT_BRIEF_PROTOCOL}))
            .send().await.map_err(|_| Self::error())?;
        if !response.status().is_success() { return Err(Self::error()); }
        Ok(())
    }
    async fn read_brief(&self, key: &str) -> Result<bcs_service_api::application::v1::BotBrief, ApplicationError> {
        if key.len() != 64 || !key.bytes().all(|c| c.is_ascii_hexdigit()) { return Err(Self::error()); }
        let response = self.client.get(self.base.join(&format!("brief/{key}")).map_err(|_| Self::error())?)
            .bearer_auth(&self.token).send().await.map_err(|_| Self::error())?;
        if !response.status().is_success() { return Err(Self::error()); }
        let bytes = response.bytes().await.map_err(|_| Self::error())?;
        if bytes.len() > 131072 { return Err(Self::error()); }
        serde_json::from_slice(&bytes).map_err(|_| Self::error())
    }

    async fn retry(&self, key: &str) -> Result<(), ApplicationError> {
        let response = self.client.post(self.base.join("retry").map_err(|_| Self::error())?)
            .bearer_auth(&self.token).json(&serde_json::json!({"view_key":key}))
            .send().await.map_err(|_| Self::error())?;
        if !response.status().is_success() { return Err(Self::error()); }
        Ok(())
    }

    async fn read(&self, key: &str) -> Result<SessionMinutes, ApplicationError> {
        if key.len() != 64 || !key.bytes().all(|c| c.is_ascii_hexdigit()) { return Err(Self::error()); }
        let url = self.base.join(&format!("views/{key}")).map_err(|_| Self::error())?;
        let response = self.client.get(url).bearer_auth(&self.token).send().await.map_err(|_| Self::error())?;
        if !response.status().is_success() { return Err(Self::error()); }
        let bytes = response.bytes().await.map_err(|_| Self::error())?;
        if bytes.len() > 2_097_152 { return Err(Self::error()); }
        // Deserialization errors must not log the response body.
        serde_decode(&bytes)
    }
    async fn ingest(&self, page: MinutesSourcePage) -> Result<(), ApplicationError> {
        let url = self.base.join("ingest").map_err(|_| Self::error())?;
        let response = self.client.post(url).bearer_auth(&self.token).json(&page)
            .send().await.map_err(|_| Self::error())?;
        if !response.status().is_success() { return Err(Self::error()); }
        Ok(())
    }
}

fn serde_decode(bytes: &[u8]) -> Result<SessionMinutes, ApplicationError> {
    serde_json::from_slice(bytes).map_err(|_| HttpMinutesWorker::error())
}

#[cfg(test)]
mod tests {
    use super::*;
    const TOKEN: &str = "test-only-minutes-worker-token";
    #[test]
    fn rejects_remote_plaintext_and_url_secrets() {
        for url in ["http://example.com", "https://user:secret@example.com", "https://example.com/?token=x", "file:///tmp/worker"] {
            assert!(HttpMinutesWorker::new(url,TOKEN.into()).is_err());
        }
    }
    #[test]
    fn accepts_configured_loopback_without_weak_tokens() {
        assert!(HttpMinutesWorker::new("http://127.0.0.1:18931",TOKEN.into()).is_ok());
        assert!(HttpMinutesWorker::new("http://127.0.0.1:18931","".into()).is_err());
    }
    #[test]
    fn malformed_response_is_not_exposed_in_error() {
        let error=serde_decode(b"private meeting text").unwrap_err().to_string();
        assert!(!error.contains("private meeting"));
    }
}
