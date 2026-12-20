use std::path::{Path, PathBuf};

use anyhow::{Context, Result};
use chrono::{DateTime, Utc};
use tracing::{error, info};

/// Move a validated cache segment to permanent storage.
///
/// Cache path:     /tmp/cache/{camera}@{YYYYMMDDHHMMSS+UTC}.mp4
/// Permanent path: {record_dir}/{YYYY-MM-DD}/{HH}/{camera}/{MM.SS}.mp4
///
/// The segment is remuxed with `-movflags +faststart` via ffmpeg, then the
/// cache file is deleted.  Returns the permanent path on success.
pub async fn move_segment(
    cache_path: &Path,
    camera: &str,
    start_time: DateTime<Utc>,
    record_dir: &Path,
    ffmpeg_path: &Path,
) -> Result<PathBuf> {
    // The camera name comes from a cache filename; it is joined into the
    // permanent path, so it must be a single plain path component.
    if !is_safe_camera_name(camera) {
        anyhow::bail!("refusing to move segment with unsafe camera name {camera:?}");
    }
    let perm_path = build_permanent_path(record_dir, camera, start_time);

    // Create parent directories
    if let Some(parent) = perm_path.parent() {
        tokio::fs::create_dir_all(parent)
            .await
            .with_context(|| format!("create_dir_all: {}", parent.display()))?;
    }

    // Remux with faststart via ffmpeg.
    // Validate UTF-8 explicitly so we get a clear error rather than silently
    // passing an empty string to ffmpeg if either path is non-UTF-8.
    let cache_str = cache_path
        .to_str()
        .with_context(|| format!("cache path is not valid UTF-8: {}", cache_path.display()))?;
    let perm_str = perm_path
        .to_str()
        .with_context(|| format!("permanent path is not valid UTF-8: {}", perm_path.display()))?;

    let output = tokio::process::Command::new(ffmpeg_path)
        .args([
            "-y",
            "-i",
            cache_str,
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            perm_str,
        ])
        .output()
        .await
        .with_context(|| format!("ffmpeg spawn failed for {}", cache_path.display()))?;

    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        error!(
            cache_path = %cache_path.display(),
            perm_path = %perm_path.display(),
            stderr = %stderr,
            "ffmpeg remux failed"
        );
        // Don't leave a truncated file behind in permanent storage.
        let _ = tokio::fs::remove_file(&perm_path).await;
        return Err(anyhow::anyhow!(
            "ffmpeg failed (exit {:?}) for {}",
            output.status.code(),
            cache_path.display()
        ));
    }

    // The cache lives on tmpfs, so once it is unlinked the permanent copy is
    // the only one: make it durable (file data + directory entry) first.
    let sync_path = perm_path.clone();
    tokio::task::spawn_blocking(move || sync_file_and_parent(&sync_path))
        .await
        .context("fsync task panicked")?
        .with_context(|| format!("fsync {}", perm_path.display()))?;

    info!(
        from = %cache_path.display(),
        to = %perm_path.display(),
        "segment moved to permanent storage"
    );

    // Remove the cache file
    tokio::fs::remove_file(cache_path)
        .await
        .with_context(|| format!("remove_file: {}", cache_path.display()))?;

    Ok(perm_path)
}

/// A camera name is safe to join into a path if it is exactly one normal
/// component (no separators, not `.`/`..`, not empty).
fn is_safe_camera_name(camera: &str) -> bool {
    let mut comps = Path::new(camera).components();
    matches!(
        (comps.next(), comps.next()),
        (Some(std::path::Component::Normal(c)), None) if c == camera
    )
}

/// fsync a file and its parent directory (blocking).
fn sync_file_and_parent(path: &Path) -> std::io::Result<()> {
    std::fs::File::open(path)?.sync_all()?;
    if let Some(parent) = path.parent() {
        std::fs::File::open(parent)?.sync_all()?;
    }
    Ok(())
}

/// Build the permanent storage path for a segment.
///
/// Format: `{record_dir}/{YYYY-MM-DD}/{HH}/{camera}/{MM.SS}.mp4`
/// where `{MM.SS}` = minute and second, zero-padded, separated by a dot.
fn build_permanent_path(record_dir: &Path, camera: &str, start_time: DateTime<Utc>) -> PathBuf {
    let date = start_time.format("%Y-%m-%d").to_string();
    let hour = start_time.format("%H").to_string();
    let minute_second = start_time.format("%M.%S").to_string();

    record_dir
        .join(date)
        .join(hour)
        .join(camera)
        .join(format!("{minute_second}.mp4"))
}

/// Return the segment size in MB (file size / 1024²).
///
/// Returns 0.0 if the file cannot be read (e.g. already deleted).
pub async fn segment_size_mb(path: &Path) -> f64 {
    match tokio::fs::metadata(path).await {
        Ok(meta) => meta.len() as f64 / (1024.0 * 1024.0),
        Err(_) => 0.0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use chrono::TimeZone;

    #[test]
    fn test_build_permanent_path() {
        let record_dir = Path::new("/media/frigate/recordings");
        let start = Utc.with_ymd_and_hms(2025, 5, 5, 14, 5, 30).unwrap();
        let path = build_permanent_path(record_dir, "front_door", start);
        assert_eq!(
            path,
            PathBuf::from("/media/frigate/recordings/2025-05-05/14/front_door/05.30.mp4")
        );
    }

    #[test]
    fn test_safe_camera_name() {
        assert!(is_safe_camera_name("front_door"));
        assert!(!is_safe_camera_name(""));
        assert!(!is_safe_camera_name(".."));
        assert!(!is_safe_camera_name("."));
        assert!(!is_safe_camera_name("a/b"));
        assert!(!is_safe_camera_name("/etc"));
    }

    #[tokio::test]
    async fn test_move_segment_rejects_traversal_camera() {
        let start = Utc.with_ymd_and_hms(2025, 1, 1, 0, 0, 0).unwrap();
        let err = move_segment(
            Path::new("/tmp/cache/..@20250101000000+0000.mp4"),
            "..",
            start,
            Path::new("/media/frigate/recordings"),
            Path::new("ffmpeg"),
        )
        .await
        .unwrap_err();
        assert!(err.to_string().contains("unsafe camera name"));
    }

    #[test]
    fn test_build_permanent_path_midnight() {
        let record_dir = Path::new("/media/frigate/recordings");
        let start = Utc.with_ymd_and_hms(2025, 1, 1, 0, 0, 0).unwrap();
        let path = build_permanent_path(record_dir, "back_yard", start);
        assert_eq!(
            path,
            PathBuf::from("/media/frigate/recordings/2025-01-01/00/back_yard/00.00.mp4")
        );
    }
}
