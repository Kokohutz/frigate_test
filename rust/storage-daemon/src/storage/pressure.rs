// Disk pressure detection and relief.
// Port of StorageMaintainer.check_storage_needs_cleanup() and reduce_storage_consumption().

use std::collections::HashMap;
use std::path::Path;

use anyhow::Result;
use tokio_rusqlite::Connection;
use tracing::{debug, error, info, warn};

use crate::db::recordings::{
    compute_camera_bandwidth, delete_recordings_batch, fetch_oldest_recordings,
    fetch_retained_events, total_recordings_count, update_events_has_clip, EventRow, RecordingRow,
};

/// Per-camera bandwidth state (MB/hr).
pub struct PressureState {
    /// MB/hr estimate per camera name.
    pub camera_bandwidth: HashMap<String, f64>,
    /// Whether each camera's estimate needs refreshing (< 50 segments).
    pub needs_refresh: HashMap<String, bool>,
}

impl PressureState {
    pub fn new() -> Self {
        Self {
            camera_bandwidth: HashMap::new(),
            needs_refresh: HashMap::new(),
        }
    }

    pub fn total_hourly_mb(&self) -> f64 {
        self.camera_bandwidth.values().sum()
    }
}

/// Refresh bandwidth estimates for cameras that need it.
pub async fn refresh_bandwidths(
    conn: &Connection,
    state: &mut PressureState,
    cameras: &[String],
) -> Result<()> {
    for camera in cameras {
        let needs = state.needs_refresh.get(camera).copied().unwrap_or(true);
        if !needs {
            continue;
        }

        let count = total_recordings_count(conn, camera.clone()).await?;
        let needs_refresh_next = count < 50;

        let bw = compute_camera_bandwidth(conn, camera.clone()).await?;
        // Cap at Python's MAX_CALCULATED_BANDWIDTH (10,000 MB/hr = ~10 GB/hr)
        let bw = bw.min(10_000.0);

        debug!(camera, bandwidth_mb_hr = bw, "camera bandwidth estimate");

        state.camera_bandwidth.insert(camera.clone(), bw);
        state
            .needs_refresh
            .insert(camera.clone(), needs_refresh_next);
    }
    Ok(())
}

/// Return free disk space in MB for the filesystem containing `dir`.
/// Falls back to 0 on error (conservative — triggers cleanup).
pub fn free_space_mb(dir: &Path) -> f64 {
    use sysinfo::Disks;
    let disks = Disks::new_with_refreshed_list();

    // Find the disk whose mount point is the longest prefix of `dir`
    let best = disks
        .iter()
        .filter(|d| dir.starts_with(d.mount_point()))
        .max_by_key(|d| d.mount_point().as_os_str().len());

    match best {
        Some(disk) => disk.available_space() as f64 / (1024.0 * 1024.0),
        None => {
            warn!(
                "Could not determine disk for {}, assuming full",
                dir.display()
            );
            0.0
        }
    }
}

/// Check whether disk pressure exists and relieve it if so.
/// Mirrors StorageMaintainer.run() logic: runs every 5 minutes in the caller.
pub async fn check_and_relieve_pressure(
    conn: &Connection,
    record_dir: &Path,
    state: &mut PressureState,
    cameras: &[String],
) -> Result<()> {
    refresh_bandwidths(conn, state, cameras).await?;

    let hourly_bandwidth = state.total_hourly_mb();
    // sysinfo enumerates mounts and calls statvfs — keep it off the runtime.
    let dir = record_dir.to_owned();
    let free_mb = tokio::task::spawn_blocking(move || free_space_mb(&dir)).await?;

    debug!(
        free_mb,
        hourly_bandwidth_mb = hourly_bandwidth,
        "storage pressure check"
    );

    if hourly_bandwidth == 0.0 || free_mb >= hourly_bandwidth {
        return Ok(());
    }

    info!(
        free_mb,
        hourly_bandwidth_mb = hourly_bandwidth,
        "Less than 1 hour of recording space left, running storage maintenance"
    );

    relieve_pressure(conn, state, hourly_bandwidth).await
}

async fn relieve_pressure(
    conn: &Connection,
    state: &mut PressureState,
    hourly_bandwidth: f64,
) -> Result<()> {
    // Fetch events retained indefinitely (must skip their recordings)
    let retained_events = fetch_retained_events(conn).await?;

    // Fetch oldest recordings in large batches
    let recordings = fetch_oldest_recordings(conn, 100_000).await?;

    // Selection + unlinking touches up to 100k files: run it on the blocking pool.
    let (retained_events, deleted_recordings) = tokio::task::spawn_blocking(move || {
        let deleted = select_and_unlink(&retained_events, recordings, hourly_bandwidth);
        (retained_events, deleted)
    })
    .await?;

    if deleted_recordings.is_empty() {
        return Ok(());
    }

    // Mark cameras with deleted segments as needing bandwidth refresh
    for r in &deleted_recordings {
        state.needs_refresh.insert(r.camera.clone(), true);
    }

    // Find overlapping events to clear has_clip
    let deleted_refs: Vec<&RecordingRow> = deleted_recordings.iter().collect();
    let events_to_clear = find_overlapping_events(&retained_events, &deleted_refs);
    if !events_to_clear.is_empty() {
        update_events_has_clip(conn, events_to_clear).await?;
    }

    // Delete recording rows
    let ids: Vec<String> = deleted_recordings.iter().map(|r| r.id.clone()).collect();
    let deleted = delete_recordings_batch(conn, ids).await?;
    info!(deleted, "Removed recording rows after pressure relief");

    Ok(())
}

/// Unlink the file of `recording`. Returns `Some(freed_mb)` when the row should
/// be deleted: the file was removed, or it was already missing (a stale row
/// that would otherwise sit at the head of the oldest-first list forever).
fn unlink_recording(recording: &RecordingRow) -> Option<f64> {
    match std::fs::remove_file(&recording.path) {
        Ok(()) => Some(recording.segment_size),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Some(0.0),
        Err(e) => {
            warn!(path = %recording.path, "unlink failed: {e}");
            None
        }
    }
}

/// Pick recordings to delete (oldest first, skipping those overlapping retained
/// events unless still short of space), unlink them, and return the deleted rows.
fn select_and_unlink(
    retained_events: &[EventRow],
    recordings: Vec<RecordingRow>,
    hourly_bandwidth: f64,
) -> Vec<RecordingRow> {
    let mut deleted_size_mb = 0.0f64;
    let mut deleted = vec![false; recordings.len()];

    let mut event_start = 0usize;

    for (idx, recording) in recordings.iter().enumerate() {
        if deleted_size_mb >= hourly_bandwidth {
            break;
        }

        let mut keep = false;
        let mut new_event_start = event_start;
        for (i, ev) in retained_events[event_start..].iter().enumerate() {
            let abs_idx = event_start + i;
            if ev.start_time > recording.end_time {
                keep = false;
                break;
            }
            if ev.end_time.is_none_or(|et| et >= recording.start_time) {
                keep = true;
                break;
            }
            if ev.end_time.is_some_and(|et| et < recording.start_time) {
                new_event_start = abs_idx;
            }
        }
        event_start = new_event_start;

        if !keep {
            if let Some(freed) = unlink_recording(recording) {
                deleted_size_mb += freed;
                deleted[idx] = true;
            }
        }
    }

    // If still short, delete retained recordings too
    if deleted_size_mb < hourly_bandwidth {
        error!(
            freed_mb = deleted_size_mb,
            needed_mb = hourly_bandwidth,
            "Could not clear enough space from non-retained recordings; deleting retained"
        );
        for (idx, recording) in recordings.iter().enumerate() {
            if deleted_size_mb >= hourly_bandwidth {
                break;
            }
            if deleted[idx] {
                continue;
            }
            if let Some(freed) = unlink_recording(recording) {
                deleted_size_mb += freed;
                deleted[idx] = true;
            }
        }
    } else {
        info!(freed_mb = deleted_size_mb, "Storage cleanup complete");
    }

    recordings
        .into_iter()
        .zip(deleted)
        .filter_map(|(r, d)| d.then_some(r))
        .collect()
}

/// Collect event IDs that overlap with any deleted recording time range.
/// We need to query separately since retained_events only has retain_indefinitely=1 events.
/// For simplicity, we mark the retained events that overlap.
fn find_overlapping_events(retained_events: &[EventRow], deleted: &[&RecordingRow]) -> Vec<String> {
    let mut ids = Vec::new();
    for ev in retained_events {
        let ev_end = ev.end_time.unwrap_or(f64::MAX);
        for rec in deleted {
            if ev.start_time < rec.end_time && ev_end > rec.start_time {
                ids.push(ev.id.clone());
                break;
            }
        }
    }
    ids
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rec(id: &str, path: &str, start: f64, size: f64) -> RecordingRow {
        RecordingRow {
            id: id.to_string(),
            camera: "cam".to_string(),
            path: path.to_string(),
            start_time: start,
            end_time: start + 10.0,
            motion: 0,
            objects: 0,
            db_fs: 0,
            segment_size: size,
        }
    }

    #[test]
    fn missing_files_are_reported_deleted_and_existing_ones_unlinked() {
        let dir = std::env::temp_dir().join(format!("sd-pressure-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let existing = dir.join("a.mp4");
        std::fs::write(&existing, b"x").unwrap();

        let recordings = vec![
            rec("gone", dir.join("missing.mp4").to_str().unwrap(), 0.0, 5.0),
            rec("a", existing.to_str().unwrap(), 10.0, 5.0),
        ];
        let deleted = select_and_unlink(&[], recordings, 4.0);
        let ids: Vec<&str> = deleted.iter().map(|r| r.id.as_str()).collect();
        // The stale row is removed too, and its size is not counted as freed.
        assert_eq!(ids, vec!["gone", "a"]);
        assert!(!existing.exists());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn retained_recordings_are_kept_when_enough_space_is_freed() {
        let dir = std::env::temp_dir().join(format!("sd-pressure-ret-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let kept = dir.join("kept.mp4");
        let freed = dir.join("freed.mp4");
        std::fs::write(&kept, b"x").unwrap();
        std::fs::write(&freed, b"x").unwrap();

        let events = vec![EventRow {
            id: "ev".to_string(),
            camera: "cam".to_string(),
            start_time: 0.0,
            end_time: Some(5.0),
        }];
        let recordings = vec![
            rec("kept", kept.to_str().unwrap(), 0.0, 5.0),
            rec("freed", freed.to_str().unwrap(), 100.0, 5.0),
        ];
        let deleted = select_and_unlink(&events, recordings, 4.0);
        assert_eq!(deleted.len(), 1);
        assert_eq!(deleted[0].id, "freed");
        assert!(kept.exists());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
