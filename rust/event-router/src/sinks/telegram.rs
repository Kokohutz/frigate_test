use anyhow::Result;
use async_trait::async_trait;
use serde_json::json;
use tracing::debug;

use super::Sink;
use crate::subscriber::FrigateEvent;

/// Telegram Bot API sink.
///
/// Sends a text notification to a Telegram chat via `sendMessage`.
/// Requires a bot token and a chat ID.
pub struct TelegramSink {
    bot_token: String,
    chat_id: String,
    client: reqwest::Client,
    api_base: String,
}

impl TelegramSink {
    pub fn new(bot_token: String, chat_id: String) -> Self {
        let client = reqwest::Client::builder()
            .timeout(std::time::Duration::from_secs(10))
            .build()
            .expect("failed to build reqwest client");
        Self {
            bot_token,
            chat_id,
            client,
            api_base: "https://api.telegram.org".to_string(),
        }
    }

    fn api_url(&self) -> String {
        format!("{}/bot{}/sendMessage", self.api_base, self.bot_token)
    }
}

#[async_trait]
impl Sink for TelegramSink {
    fn name(&self) -> &str {
        "telegram"
    }

    async fn send(&self, event: &FrigateEvent) -> Result<()> {
        let text = format!(
            "Frigate: Camera {} — {} {}",
            event.camera, event.event_type, event.event_state
        );
        debug!("TelegramSink: sending to chat_id={}", self.chat_id);

        let body = json!({
            "chat_id": self.chat_id,
            "text":    text,
        });

        // The API URL embeds the bot token; reqwest errors include the URL, and
        // those errors are logged and persisted in the DLQ — strip it.
        let resp = self
            .client
            .post(self.api_url())
            .json(&body)
            .send()
            .await
            .map_err(|e| e.without_url())?;

        if resp.status().is_success() {
            Ok(())
        } else {
            let status = resp.status();
            let err_body = resp.text().await.unwrap_or_default();
            anyhow::bail!("telegram API returned HTTP {}: {}", status, err_body)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dummy_event() -> FrigateEvent {
        FrigateEvent {
            topic: "event/finalized".to_string(),
            camera: "driveway".to_string(),
            event_id: Some("tg1".to_string()),
            event_type: "object".to_string(),
            event_state: "end".to_string(),
            payload: serde_json::Value::Array(vec![]),
        }
    }

    #[test]
    fn test_telegram_sink_name() {
        let s = TelegramSink::new("bot_token_123".to_string(), "-100456789".to_string());
        assert_eq!(s.name(), "telegram");
    }

    #[test]
    fn test_telegram_api_url_format() {
        let s = TelegramSink::new("mytoken".to_string(), "0".to_string());
        assert_eq!(
            s.api_url(),
            "https://api.telegram.org/botmytoken/sendMessage"
        );
        // Silence unused-variable lint in test
        let _ = dummy_event();
    }

    #[tokio::test]
    async fn test_telegram_error_does_not_leak_token() {
        let mut s = TelegramSink::new("123:SECRET_BOT_TOKEN".to_string(), "1".to_string());
        // Point at an unreachable endpoint with the same URL shape.
        s.api_base = "http://127.0.0.1:1".to_string();
        let err = s.send(&dummy_event()).await.unwrap_err();
        assert!(!format!("{err:#}").contains("SECRET_BOT_TOKEN"), "{err:#}");
    }
}
