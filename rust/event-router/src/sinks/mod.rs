pub mod discord;
pub mod mqtt;
pub mod s3;
pub mod slack;
pub mod telegram;
pub mod webhook;

use async_trait::async_trait;

/// Render a URL for logs without credentials, path or query (webhook URLs for
/// Discord/Slack/generic receivers usually embed their secret token there).
pub fn redact_url(url: &str) -> String {
    match reqwest::Url::parse(url) {
        Ok(u) => {
            let host = u.host_str().unwrap_or("?");
            match u.port() {
                Some(p) => format!("{}://{}:{}/…", u.scheme(), host, p),
                None => format!("{}://{}/…", u.scheme(), host),
            }
        }
        Err(_) => "<invalid url>".to_string(),
    }
}

/// A delivery target for Frigate events.
///
/// Implementations must be `Send + Sync` so they can be held in a shared
/// `Vec<Box<dyn Sink>>` and called concurrently from the async router.
#[async_trait]
pub trait Sink: Send + Sync {
    /// Short identifier used in logging and DLQ records (e.g. "webhook", "mqtt").
    fn name(&self) -> &str;

    /// Deliver `event` to this sink.
    ///
    /// Returns `Ok(())` on success or an error that will be stored in the DLQ.
    async fn send(&self, event: &crate::subscriber::FrigateEvent) -> anyhow::Result<()>;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn redact_url_hides_path_query_and_userinfo() {
        assert_eq!(
            redact_url("https://user:pw@hooks.example.com:8443/services/T0/B0/SECRET?token=x"),
            "https://hooks.example.com:8443/…"
        );
        assert_eq!(
            redact_url("https://discord.com/api/webhooks/1/SECRET"),
            "https://discord.com/…"
        );
        assert_eq!(redact_url("not a url"), "<invalid url>");
    }
}
