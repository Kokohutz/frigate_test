mod cleanup;
mod config;
mod db;
mod heatmap;
mod maintainer;
mod storage;
mod zmq;

use cleanup::{
    retention::{expire_recordings, RetentionConfig},
    wal::check_and_truncate_wal_or_warn,
};
use db::recordings::{fetch_distinct_cameras, open as open_db};
use storage::pressure::{check_and_relieve_pressure, PressureState};

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use anyhow::Result;
use dashmap::DashMap;
use rand::distributions::Alphanumeric;
use rand::Rng;
use tokio::sync::mpsc;
use tokio::time::sleep;
use tracing::{error, info, warn};

use config::Config;
use frigate_common::zmq_types::{RecordingInsert, RetainMode};
use maintainer::{
    compute_segment_info, move_segment, prune_old_frames, record_audio_frame, record_video_frame,
    scan_cache, segment_size_mb, validate_segment, CameraAudioFrames, CameraVideoFrames,
};
use zmq::{spawn_detection_subscriber, DetectionEvent, IpcClient};

/// Retention mode to use when no camera-specific config is available.
/// In shadow mode this doesn't affect files — it only affects logged decisions.
const DEFAULT_RETAIN_MODE: RetainMode = RetainMode::Motion;

/// How often to scan the cache directory (seconds).
const SCAN_INTERVAL_SECS: u64 = 5;

/// How far back to keep detection frames in memory (seconds).
/// Frames older than this relative to now are pruned.
const FRAME_RETENTION_SECS: f64 = 120.0;

#[tokio::main]
async fn main() -> Result<()> {
    // Handle --version flag
    let args: Vec<String> = std::env::args().collect();
    if args.get(1).map(|s| s.as_str()) == Some("--version") {
        println!("storage-daemon {}", env!("CARGO_PKG_VERSION"));
        return Ok(());
    }

    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "storage_daemon=info,frigate_common=info".into()),
        )
        .init();

    let config = Config::from_env();

    let metrics = frigate_common::metrics::MetricsRegistry::new();
    metrics.register_counter(
        "storage_daemon_segments_scanned_total",
        "Total recording segments scanned",
    );
    metrics.register_counter(
        "storage_daemon_segments_inserted_total",
        "Total segments inserted into DB",
    );
    metrics.register_gauge(
        "storage_daemon_db_size_bytes",
        "SQLite database file size in bytes",
    );
    let metrics_port: u16 = std::env::var("STORAGE_DAEMON_METRICS_PORT")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(9091);
    frigate_common::metrics::spawn_metrics_server(metrics.clone(), metrics_port).await;

    if config.shadow_mode {
        info!(
            "storage-daemon starting in SHADOW MODE — will log decisions but not move files. \
             Set FRIGATE_RUST_SHADOW=0 to enable full operation."
        );
    } else {
        info!("storage-daemon starting in ACTIVE MODE");
    }

    info!(
        cache_dir = %config.cache_dir.display(),
        record_dir = %config.record_dir.display(),
        db_path = %config.db_path.display(),
        "Configuration loaded"
    );

    // Shared per-camera detection frame accumulators
    let video_frames: Arc<CameraVideoFrames> = Arc::new(DashMap::new());
    let audio_frames: Arc<CameraAudioFrames> = Arc::new(DashMap::new());

    // ZMQ detection subscriber channel
    let (det_tx, mut det_rx) = mpsc::channel::<DetectionEvent>(4096);

    // Spawn background thread for ZMQ SUB (ZMQ is not async-safe)
    spawn_detection_subscriber(det_tx);

    // Task 1: consume detection events and accumulate per-camera frame data
    let vf = Arc::clone(&video_frames);
    let af = Arc::clone(&audio_frames);
    tokio::spawn(async move {
        while let Some(event) = det_rx.recv().await {
            match event {
                DetectionEvent::Video {
                    camera,
                    frame_time,
                    tracked_objects,
                    motion_boxes,
                    regions,
                } => {
                    record_video_frame(
                        &vf,
                        &camera,
                        frame_time,
                        tracked_objects,
                        motion_boxes,
                        regions,
                    );
                }
                DetectionEvent::Audio {
                    camera,
                    frame_time,
                    db_fs,
                    audio_labels,
                } => {
                    record_audio_frame(&af, &camera, frame_time, db_fs, audio_labels);
                }
            }
        }
    });

    // Task 2: periodic cache scan + segment validation
    // In active mode: move segments and insert into DB via ZMQ IPC.
    // In shadow mode: log only.
    let config_arc = Arc::new(config);
    let vf = Arc::clone(&video_frames);
    let af = Arc::clone(&audio_frames);
    let cfg = Arc::clone(&config_arc);

    // Create IpcClient once if in active mode (blocking ZMQ, lives in spawn_blocking)
    let ipc_client: Option<Arc<std::sync::Mutex<IpcClient>>> = if !cfg.shadow_mode {
        match IpcClient::new() {
            Ok(client) => {
                info!("IpcClient connected to ZMQ REP/REQ socket");
                Some(Arc::new(std::sync::Mutex::new(client)))
            }
            Err(e) => {
                error!("Failed to create IpcClient: {e} — will proceed without DB inserts");
                None
            }
        }
    } else {
        None
    };

    let shutdown = Arc::new(AtomicBool::new(false));
    let shutdown_notify = Arc::new(tokio::sync::Notify::new());
    let scan_shutdown = Arc::clone(&shutdown);
    let scan_notify = Arc::clone(&shutdown_notify);
    let scan_task = tokio::spawn(async move {
        // Track which segments we've already processed (by path string)
        let processed: DashMap<String, bool> = DashMap::new();

        loop {
            let cycle_start = Instant::now();

            match run_scan_cycle(&cfg, &vf, &af, &processed, &ipc_client, &scan_shutdown).await {
                Ok(count) => {
                    if count > 0 {
                        info!("Scan cycle: processed {count} segments");
                    }
                }
                Err(e) => {
                    warn!("Scan cycle error: {e}");
                }
            }

            // Prune old frames (> FRAME_RETENTION_SECS seconds old)
            let cutoff = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs_f64() - FRAME_RETENTION_SECS)
                .unwrap_or(0.0);
            prune_old_frames(&vf, &af, cutoff);

            // Wait remainder of SCAN_INTERVAL_SECS
            let elapsed = cycle_start.elapsed();
            let wait = Duration::from_secs(SCAN_INTERVAL_SECS).saturating_sub(elapsed);
            if scan_shutdown.load(Ordering::Relaxed) {
                break;
            }
            tokio::select! {
                _ = sleep(wait) => {}
                _ = scan_notify.notified() => {}
            }
            if scan_shutdown.load(Ordering::Relaxed) {
                break;
            }
        }
    });

    // Task 3 & 4: cleanup + storage pressure (only when FRIGATE_RUST_CLEANUP=1)
    if config_arc.cleanup_enabled {
        info!(
            continuous_retain_days = config_arc.continuous_retain_days,
            motion_retain_days = config_arc.motion_retain_days,
            "Cleanup enabled — Rust owns WAL truncation, retention, and disk pressure"
        );

        let cfg = Arc::clone(&config_arc);
        tokio::spawn(async move {
            let conn = match open_db(&cfg.db_path).await {
                Ok(c) => c,
                Err(e) => {
                    tracing::error!("Cleanup: failed to open DB: {e}");
                    return;
                }
            };
            let retention_cfg = RetentionConfig {
                continuous_retain_days: cfg.continuous_retain_days,
                motion_retain_days: cfg.motion_retain_days,
            };
            let mut wal_counter = 0u64;
            loop {
                // WAL check every loop iteration (60s)
                check_and_truncate_wal_or_warn(&cfg.db_path).await;

                // Retention sweep hourly (every 60 iterations × 60s)
                wal_counter += 1;
                if wal_counter.is_multiple_of(60) {
                    // Cameras list is empty in Phase B; cleanup still runs for all
                    // cameras it finds in the DB.
                    let cameras = cleanup_cameras(&cfg, &conn).await;
                    if let Err(e) = expire_recordings(&conn, &cameras, &retention_cfg).await {
                        warn!("Retention sweep failed: {e}");
                    }
                }

                sleep(Duration::from_secs(60)).await;
            }
        });

        let cfg = Arc::clone(&config_arc);
        tokio::spawn(async move {
            let conn = match open_db(&cfg.db_path).await {
                Ok(c) => c,
                Err(e) => {
                    tracing::error!("Storage pressure: failed to open DB: {e}");
                    return;
                }
            };
            let mut state = PressureState::new();
            loop {
                // Without cameras the bandwidth estimate is 0 and pressure relief
                // never runs, so discover them from the DB when none are configured.
                let cameras = cleanup_cameras(&cfg, &conn).await;
                if let Err(e) =
                    check_and_relieve_pressure(&conn, &cfg.record_dir, &mut state, &cameras).await
                {
                    warn!("Storage pressure check failed: {e}");
                }
                sleep(Duration::from_secs(300)).await;
            }
        });
    }

    // Keep main alive until SIGINT/SIGTERM. On shutdown, let the scan task
    // finish the segment it is working on (move + DB insert) so we never exit
    // between deleting the cache file and recording the segment in the DB.
    shutdown_signal().await;
    info!("storage-daemon shutting down");
    shutdown.store(true, Ordering::Relaxed);
    shutdown_notify.notify_one();
    if tokio::time::timeout(Duration::from_secs(25), scan_task)
        .await
        .is_err()
    {
        warn!("scan task did not finish within 25s — exiting anyway");
    }
    Ok(())
}

/// Wait for SIGINT (Ctrl-C) or SIGTERM (docker stop / s6).
async fn shutdown_signal() {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };
    #[cfg(unix)]
    {
        match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            Ok(mut sigterm) => {
                tokio::select! {
                    _ = ctrl_c => {}
                    _ = sigterm.recv() => {}
                }
            }
            Err(e) => {
                warn!("failed to install SIGTERM handler: {e}");
                ctrl_c.await;
            }
        }
    }
    #[cfg(not(unix))]
    ctrl_c.await;
}

/// Cameras to run cleanup / pressure relief for: the configured list, or every
/// camera present in the recordings table when none is configured (Phase B).
async fn cleanup_cameras(cfg: &Config, conn: &tokio_rusqlite::Connection) -> Vec<String> {
    if !cfg.cameras.is_empty() {
        return cfg.cameras.iter().map(|c| c.name.clone()).collect();
    }
    match fetch_distinct_cameras(conn).await {
        Ok(cams) => cams,
        Err(e) => {
            warn!("failed to list cameras from DB: {e}");
            Vec::new()
        }
    }
}

/// Generate a random 6-character alphanumeric ID suffix.
fn random_id_suffix() -> String {
    rand::thread_rng()
        .sample_iter(&Alphanumeric)
        .take(6)
        .map(char::from)
        .collect()
}

/// Build a `RecordingInsert` from segment metadata and the permanent path.
fn build_recording_insert(
    camera: &str,
    perm_path: &std::path::Path,
    start_time: chrono::DateTime<chrono::Utc>,
    end_time: chrono::DateTime<chrono::Utc>,
    seg_info: &frigate_common::zmq_types::SegmentInfo,
    size_mb: f64,
) -> RecordingInsert {
    let start_ts =
        start_time.timestamp() as f64 + start_time.timestamp_subsec_millis() as f64 / 1000.0;
    let end_ts = end_time.timestamp() as f64 + end_time.timestamp_subsec_millis() as f64 / 1000.0;

    RecordingInsert {
        id: format!("{}-{}", start_time.timestamp(), random_id_suffix()),
        camera: camera.to_string(),
        path: perm_path.to_string_lossy().into_owned(),
        start_time: start_ts,
        end_time: end_ts,
        duration: end_ts - start_ts,
        motion: seg_info.motion_count,
        objects: seg_info.active_object_count,
        regions: seg_info.region_count,
        db_fs: seg_info.average_db_fs,
        segment_size: size_mb,
        motion_heatmap: seg_info.motion_heatmap.clone(),
    }
}

/// One iteration of the cache scan loop.
/// Scans /tmp/cache/, validates each new segment, logs the retention decision.
/// In active mode (shadow_mode = false): moves files and inserts into DB.
async fn run_scan_cycle(
    config: &Config,
    video_frames: &CameraVideoFrames,
    audio_frames: &CameraAudioFrames,
    processed: &DashMap<String, bool>,
    ipc_client: &Option<Arc<std::sync::Mutex<IpcClient>>>,
    shutdown: &AtomicBool,
) -> Result<usize> {
    // scan_cache walks /proc/*/fd and the cache dir with std::fs — blocking.
    let cache_dir = config.cache_dir.clone();
    let segments = tokio::task::spawn_blocking(move || scan_cache(&cache_dir)).await??;
    let mut count = 0;

    // Forget segments that are no longer in the cache (moved, deleted, or
    // cleaned up by Python) so `processed` doesn't grow without bound.
    let present: std::collections::HashSet<String> = segments
        .iter()
        .map(|s| s.path.to_string_lossy().into_owned())
        .collect();
    processed.retain(|path, _| present.contains(path));

    // Group by camera and sort by start_time (oldest first)
    let mut by_camera: std::collections::HashMap<String, Vec<_>> = std::collections::HashMap::new();
    for seg in segments {
        by_camera.entry(seg.camera.clone()).or_default().push(seg);
    }
    for segs in by_camera.values_mut() {
        segs.sort_by_key(|s| s.start_time);
    }

    for camera_segs in by_camera.values() {
        // The newest segment is still being written — skip it (last in sorted order)
        let to_validate = if camera_segs.len() > 1 {
            &camera_segs[..camera_segs.len() - 1]
        } else {
            &[]
        };

        for seg in to_validate {
            if shutdown.load(Ordering::Relaxed) {
                return Ok(count);
            }
            let path_str = seg.path.to_string_lossy().into_owned();

            // Skip already-processed segments
            if processed.contains_key(&path_str) {
                continue;
            }

            // Validate the segment
            let validation = tokio::task::spawn_blocking({
                let path = seg.path.clone();
                let ffmpeg = config.ffmpeg_path.clone();
                move || validate_segment(&path, &ffmpeg)
            })
            .await??;

            if !validation.is_valid() {
                warn!(
                    path = %seg.path.display(),
                    duration = validation.duration_secs,
                    has_video = validation.has_video,
                    "segment invalid — discarding"
                );
                processed.insert(path_str, false);
                // In active mode, delete the invalid cache file
                if !config.shadow_mode {
                    if let Err(e) = tokio::fs::remove_file(&seg.path).await {
                        warn!(path = %seg.path.display(), "failed to delete invalid segment: {e}");
                    }
                }
                count += 1;
                continue;
            }

            // Compute end time from duration
            let end_time = seg.start_time
                + chrono::Duration::milliseconds((validation.duration_secs * 1000.0) as i64);

            // Compute segment info from accumulated detection data
            let seg_info = compute_segment_info(
                &seg.camera,
                seg.start_time,
                end_time,
                video_frames,
                audio_frames,
            );

            // Apply retention decision
            let should_discard = seg_info.should_discard(DEFAULT_RETAIN_MODE);

            info!(
                path = %seg.path.display(),
                camera = %seg.camera,
                duration = %format!("{:.2}s", validation.duration_secs),
                motion = seg_info.motion_count,
                objects = seg_info.active_object_count,
                db_fs = seg_info.average_db_fs,
                retain_mode = ?DEFAULT_RETAIN_MODE,
                decision = if should_discard { "DISCARD" } else { "KEEP" },
                shadow = config.shadow_mode,
                "segment decision"
            );

            if config.shadow_mode {
                // Shadow mode: log only, do not move or delete
                processed.insert(path_str, !should_discard);
            } else if should_discard {
                // Active mode: discard — delete the cache file
                if let Err(e) = tokio::fs::remove_file(&seg.path).await {
                    warn!(path = %seg.path.display(), "failed to delete discarded segment: {e}");
                }
                processed.insert(path_str, false);
            } else {
                // Active mode: keep — move to permanent storage and insert into DB
                match move_segment(
                    &seg.path,
                    &seg.camera,
                    seg.start_time,
                    &config.record_dir,
                    &config.ffmpeg_path,
                )
                .await
                {
                    Ok(perm_path) => {
                        let size_mb = segment_size_mb(&perm_path).await;
                        let insert = build_recording_insert(
                            &seg.camera,
                            &perm_path,
                            seg.start_time,
                            end_time,
                            &seg_info,
                            size_mb,
                        );

                        // Insert into DB via ZMQ IPC (blocking call — use spawn_blocking)
                        if let Some(client_arc) = ipc_client {
                            let client = Arc::clone(client_arc);
                            let insert_clone = insert.clone();
                            let result = tokio::task::spawn_blocking(move || {
                                // A poisoned lock only means an earlier insert panicked;
                                // the client itself reconnects on error, so keep using it.
                                client
                                    .lock()
                                    .unwrap_or_else(|p| p.into_inner())
                                    .insert_recordings(&[insert_clone])
                            })
                            .await
                            .map_err(anyhow::Error::from)
                            .and_then(|r| r);
                            if let Err(e) = result {
                                error!(
                                    path = %perm_path.display(),
                                    "DB insert failed: {e} — segment moved but not recorded in DB"
                                );
                            } else {
                                info!(
                                    path = %perm_path.display(),
                                    camera = %seg.camera,
                                    size_mb = %format!("{size_mb:.2}"),
                                    "segment inserted into DB"
                                );
                            }
                        }

                        processed.insert(path_str, true);
                    }
                    Err(e) => {
                        error!(
                            path = %seg.path.display(),
                            "failed to move segment: {e} — skipping"
                        );
                        // Mark as processed to avoid retrying a broken segment indefinitely
                        processed.insert(path_str, false);
                    }
                }
            }

            count += 1;
        }
    }

    Ok(count)
}
