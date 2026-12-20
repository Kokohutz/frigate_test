// Axum HTTP server on 127.0.0.1:5002.
// Serves encrypted .mp4 files with transparent range-request decryption.
// Nginx proxies read requests from the Frigate API to this server.
//
// Supports HTTP Range header: decrypt only the requested byte range.
// Response headers: Content-Type: video/mp4, Accept-Ranges: bytes.

use crate::cipher::Cipher;
use crate::file_format;
use anyhow::Result;
use axum::{
    body::Body,
    extract::{Path, State},
    http::{header, HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    routing::get,
    Router,
};
use std::{path::PathBuf, sync::Arc};
use tracing::{error, info, warn};

#[derive(Clone)]
struct AppState {
    record_dir: PathBuf,
    cipher: Arc<dyn Cipher + Send + Sync>,
    key_id: [u8; 32],
}

/// Parse a `Range: bytes=N-M` header. Returns `(start, end_inclusive)`.
/// M may be omitted (meaning to the end of the file); `bytes=-N` requests the
/// last N bytes (RFC 9110 suffix range).
fn parse_range(header_value: &str, file_len: usize) -> Option<(usize, usize)> {
    let stripped = header_value.strip_prefix("bytes=")?;
    let (start_str, end_str) = stripped.split_once('-')?;

    if start_str.trim().is_empty() {
        let suffix_len: usize = end_str.trim().parse().ok()?;
        if suffix_len == 0 || file_len == 0 {
            return None;
        }
        return Some((file_len.saturating_sub(suffix_len), file_len - 1));
    }

    let start: usize = start_str.trim().parse().ok()?;
    let end: usize = if end_str.trim().is_empty() {
        file_len.saturating_sub(1)
    } else {
        end_str.trim().parse().ok()?
    };

    if start > end || start >= file_len {
        return None;
    }

    let clamped_end = end.min(file_len.saturating_sub(1));
    Some((start, clamped_end))
}

async fn health_handler() -> impl IntoResponse {
    (StatusCode::OK, "ok")
}

/// Resolve a request path below `record_dir`, rejecting anything that could
/// escape it (`..`, absolute paths, root/prefix components). Axum has already
/// percent-decoded the path, so `..%2F` arrives here as `../`.
fn resolve_recording_path(record_dir: &std::path::Path, path: &str) -> Option<PathBuf> {
    let rel = std::path::Path::new(path);
    if rel.as_os_str().is_empty()
        || !rel
            .components()
            .all(|c| matches!(c, std::path::Component::Normal(_)))
    {
        return None;
    }
    Some(record_dir.join(rel))
}

async fn recordings_handler(
    State(state): State<AppState>,
    Path(path): Path<String>,
    headers: HeaderMap,
) -> Response {
    let Some(file_path) = resolve_recording_path(&state.record_dir, &path) else {
        warn!("Rejected recording path outside record dir: {path:?}");
        return (StatusCode::BAD_REQUEST, "invalid path").into_response();
    };

    // Read the file
    let data = match tokio::fs::read(&file_path).await {
        Ok(d) => d,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            warn!("File not found: {}", file_path.display());
            return (StatusCode::NOT_FOUND, "file not found").into_response();
        }
        Err(e) => {
            error!("Failed to read file {}: {}", file_path.display(), e);
            return (StatusCode::INTERNAL_SERVER_ERROR, "failed to read file").into_response();
        }
    };

    // Check if it's an encrypted FRGE file
    if !file_format::is_encrypted(&data) {
        warn!(
            "Requested file is not an FRGE-encrypted file: {}",
            file_path.display()
        );
        return (StatusCode::BAD_REQUEST, "not an encrypted FRGE file").into_response();
    }

    // Decrypt the file (whole-segment AEAD — CPU-bound, keep it off the runtime)
    let cipher = Arc::clone(&state.cipher);
    let key_id = state.key_id;
    let decrypted = tokio::task::spawn_blocking(move || {
        file_format::decrypt_file(cipher.as_ref(), &key_id, &data)
    })
    .await;
    let plaintext = match decrypted {
        Ok(Ok(p)) => p,
        Ok(Err(e)) => {
            error!("Decryption failed for {}: {}", file_path.display(), e);
            return (StatusCode::INTERNAL_SERVER_ERROR, "decryption failed").into_response();
        }
        Err(e) => {
            error!("Decryption task failed for {}: {}", file_path.display(), e);
            return (StatusCode::INTERNAL_SERVER_ERROR, "decryption failed").into_response();
        }
    };

    let total_len = plaintext.len();

    // Handle Range header
    if let Some(range_val) = headers.get(header::RANGE) {
        let range_str = match range_val.to_str() {
            Ok(s) => s,
            Err(_) => {
                return (StatusCode::BAD_REQUEST, "invalid Range header").into_response();
            }
        };

        match parse_range(range_str, total_len) {
            Some((start, end)) => {
                let slice = plaintext[start..=end].to_vec();
                let content_range = format!("bytes {}-{}/{}", start, end, total_len);
                let content_len = slice.len().to_string();

                Response::builder()
                    .status(StatusCode::PARTIAL_CONTENT)
                    .header(header::CONTENT_TYPE, "video/mp4")
                    .header(header::ACCEPT_RANGES, "bytes")
                    .header(header::CONTENT_RANGE, content_range)
                    .header(header::CONTENT_LENGTH, content_len)
                    .body(Body::from(slice))
                    .unwrap_or_else(|e| {
                        error!("Failed to build range response: {}", e);
                        (StatusCode::INTERNAL_SERVER_ERROR, "response build error").into_response()
                    })
            }
            None => {
                // Range not satisfiable
                let content_range = format!("bytes */{}", total_len);
                Response::builder()
                    .status(StatusCode::RANGE_NOT_SATISFIABLE)
                    .header("Content-Range", content_range)
                    .body(Body::empty())
                    .unwrap_or_else(|_| StatusCode::RANGE_NOT_SATISFIABLE.into_response())
            }
        }
    } else {
        // Full response
        let content_len = total_len.to_string();
        Response::builder()
            .status(StatusCode::OK)
            .header(header::CONTENT_TYPE, "video/mp4")
            .header(header::ACCEPT_RANGES, "bytes")
            .header(header::CONTENT_LENGTH, content_len)
            .body(Body::from(plaintext))
            .unwrap_or_else(|e| {
                error!("Failed to build response: {}", e);
                (StatusCode::INTERNAL_SERVER_ERROR, "response build error").into_response()
            })
    }
}

pub async fn run_server(
    bind_addr: &str,
    record_dir: PathBuf,
    cipher: Arc<dyn Cipher + Send + Sync>,
    key_id: [u8; 32],
) -> Result<()> {
    let state = AppState {
        record_dir,
        cipher,
        key_id,
    };

    let app = Router::new()
        .route("/health", get(health_handler))
        .route("/recordings/*path", get(recordings_handler))
        .with_state(state);

    let listener = tokio::net::TcpListener::bind(bind_addr).await?;
    info!("encrypted-storage HTTP server listening on {}", bind_addr);

    axum::serve(listener, app).await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_range_full() {
        assert_eq!(parse_range("bytes=0-99", 200), Some((0, 99)));
    }

    #[test]
    fn test_parse_range_open_end() {
        assert_eq!(parse_range("bytes=100-", 200), Some((100, 199)));
    }

    #[test]
    fn test_parse_range_clamp_end() {
        // End extends beyond file length — clamp to last byte
        assert_eq!(parse_range("bytes=0-999", 200), Some((0, 199)));
    }

    #[test]
    fn test_parse_range_invalid_start() {
        // Start beyond file length
        assert_eq!(parse_range("bytes=500-999", 200), None);
    }

    #[test]
    fn test_parse_range_start_gt_end() {
        assert_eq!(parse_range("bytes=50-10", 200), None);
    }

    #[test]
    fn test_parse_range_suffix() {
        assert_eq!(parse_range("bytes=-50", 200), Some((150, 199)));
        assert_eq!(parse_range("bytes=-500", 200), Some((0, 199)));
        assert_eq!(parse_range("bytes=-0", 200), None);
        assert_eq!(parse_range("bytes=-10", 0), None);
    }

    #[test]
    fn test_resolve_recording_path_rejects_traversal() {
        let root = std::path::Path::new("/media/frigate/recordings");
        assert_eq!(
            resolve_recording_path(root, "2024-01-01/12/cam/00.00.mp4"),
            Some(root.join("2024-01-01/12/cam/00.00.mp4"))
        );
        assert_eq!(resolve_recording_path(root, "../../etc/passwd"), None);
        assert_eq!(resolve_recording_path(root, "a/../../b"), None);
        assert_eq!(resolve_recording_path(root, "/etc/passwd"), None);
        assert_eq!(resolve_recording_path(root, "./a"), None);
        assert_eq!(resolve_recording_path(root, ""), None);
    }

    #[test]
    fn test_parse_range_bad_format() {
        assert_eq!(parse_range("bytes=abc-def", 200), None);
        assert_eq!(parse_range("invalid", 200), None);
    }
}
