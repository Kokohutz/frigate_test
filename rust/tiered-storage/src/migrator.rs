// Background segment migration (hot → cold).
// Uses tokio::fs::copy + remove_file (works across filesystem boundaries).
// Updates Recordings.path in SQLite after successful copy.
// Preserves relative path structure: {YYYY-MM-DD}/{HH}/{camera}/{MM.SS}.mp4

use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};

use anyhow::{Context, Result};
use tokio_rusqlite::Connection;
use tracing::{debug, error, info, warn};

use crate::policy;
use crate::tiers::TierConfig;

pub struct MigrationResult {
    pub migrated: usize,
    pub failed: usize,
    pub bytes_moved: u64,
}

/// Migrate one recording: copy the file to the cold path, fsync it, update
/// the DB, then delete the hot file.  Uses copy-then-unlink so it works across
/// filesystem boundaries (e.g. NVMe → NAS).
///
/// Returns the number of bytes moved (file size before deletion), or 0 if the
/// recording was deleted / changed concurrently and nothing was migrated.
pub async fn migrate_recording(
    conn: &Connection,
    id: String,
    hot_path: &Path,
    cold_path: &Path,
) -> Result<u64> {
    let hot_path_str = hot_path
        .to_str()
        .with_context(|| format!("hot path is not valid UTF-8: {}", hot_path.display()))?
        .to_owned();
    let cold_path_str = cold_path
        .to_str()
        .with_context(|| format!("cold path is not valid UTF-8: {}", cold_path.display()))?
        .to_owned();

    // Ensure parent directory exists on cold storage.
    if let Some(parent) = cold_path.parent() {
        tokio::fs::create_dir_all(parent)
            .await
            .with_context(|| format!("create cold dir {}", parent.display()))?;
    }

    // Copy the file (works across filesystems).
    let bytes = tokio::fs::copy(hot_path, cold_path)
        .await
        .with_context(|| format!("copy {} → {}", hot_path.display(), cold_path.display()))?;

    // The DB is about to point at the cold copy and the hot copy will be
    // deleted: make the cold copy durable first (data + directory entry).
    let sync_path = cold_path.to_owned();
    let synced = tokio::task::spawn_blocking(move || sync_file_and_parent(&sync_path))
        .await
        .context("fsync task panicked")
        .and_then(|r| r.with_context(|| format!("fsync {}", cold_path.display())));
    if let Err(e) = synced {
        let _ = tokio::fs::remove_file(cold_path).await;
        return Err(e);
    }

    // Update the DB path — only if the row still points at the hot file we
    // copied. If cleanup deleted the recording (or it was changed) meanwhile,
    // the cold copy is an orphan and the hot file is not ours to delete.
    let updated = {
        let id_clone = id.clone();
        conn.call(move |c| {
            c.execute(
                "UPDATE recordings SET path = ?1 WHERE id = ?2 AND path = ?3",
                rusqlite::params![cold_path_str, id_clone, hot_path_str],
            )
            .map_err(|e| tokio_rusqlite::Error::Other(e.into()))
        })
        .await
        .context("update recordings.path in DB")
    };
    match updated {
        Ok(1) => {}
        Ok(_) => {
            warn!(
                id = %id,
                hot = %hot_path.display(),
                "recording deleted or moved during migration — discarding cold copy"
            );
            let _ = tokio::fs::remove_file(cold_path).await;
            return Ok(0);
        }
        Err(e) => {
            let _ = tokio::fs::remove_file(cold_path).await;
            return Err(e);
        }
    }

    // Remove the hot file.
    tokio::fs::remove_file(hot_path)
        .await
        .with_context(|| format!("remove hot file {}", hot_path.display()))?;

    debug!(
        id = %id,
        bytes,
        hot = %hot_path.display(),
        cold = %cold_path.display(),
        "migrated recording"
    );

    Ok(bytes)
}

/// fsync a file and its parent directory (blocking).
fn sync_file_and_parent(path: &Path) -> std::io::Result<()> {
    std::fs::File::open(path)?.sync_all()?;
    if let Some(parent) = path.parent() {
        std::fs::File::open(parent)?.sync_all()?;
    }
    Ok(())
}

/// Candidate recording returned from the DB.
struct Candidate {
    id: String,
    path: String,
    end_time: f64,
}

/// Run a full migration sweep.
///
/// Fetches up to 1000 recordings whose path starts with the hot prefix and
/// whose `end_time` is older than `hot_max_days`.  For each candidate,
/// `policy::should_migrate` is re-evaluated (guard against clock skew),
/// the cold path is computed, and the file is migrated.
pub async fn run_migration_sweep(
    conn: &Connection,
    tier_config: &TierConfig,
    now: f64,
    shutdown: &AtomicBool,
) -> Result<MigrationResult> {
    let hot_max_days = tier_config.hot.max_days;
    let expire_ts = now - hot_max_days * 86_400.0;

    let hot_path_str = tier_config
        .hot
        .path
        .to_str()
        .context("hot path is not valid UTF-8")?
        .to_owned();

    let like_pattern = format!("{hot_path_str}%");

    // Fetch candidates from the DB.
    let candidates: Vec<Candidate> = conn
        .call(move |c| {
            let mut stmt = c.prepare_cached(
                "SELECT id, path, end_time \
                 FROM recordings \
                 WHERE path LIKE ?1 \
                   AND end_time < ?2 \
                 ORDER BY end_time ASC \
                 LIMIT 1000",
            )?;
            let rows = stmt
                .query_map(rusqlite::params![like_pattern, expire_ts], |row| {
                    Ok(Candidate {
                        id: row.get(0)?,
                        path: row.get(1)?,
                        end_time: row.get(2)?,
                    })
                })?
                .collect::<rusqlite::Result<Vec<_>>>()?;
            Ok(rows)
        })
        .await
        .context("fetch migration candidates")?;

    if candidates.is_empty() {
        debug!("migration sweep: no candidates");
        return Ok(MigrationResult {
            migrated: 0,
            failed: 0,
            bytes_moved: 0,
        });
    }

    info!("migration sweep: {} candidates", candidates.len());

    let mut migrated = 0usize;
    let mut failed = 0usize;
    let mut bytes_moved = 0u64;

    for candidate in candidates {
        // Stop between files on shutdown; never abandon a file mid-migration.
        if shutdown.load(Ordering::Relaxed) {
            info!("shutdown requested — stopping migration sweep early");
            break;
        }

        // Re-check policy (defensive guard).
        if !policy::should_migrate(candidate.end_time, now, hot_max_days) {
            continue;
        }

        let hot_file = std::path::Path::new(&candidate.path);
        let cold_file =
            match policy::cold_path(hot_file, &tier_config.hot.path, &tier_config.cold.path) {
                Ok(p) => p,
                Err(e) => {
                    warn!(id = %candidate.id, "cold_path error: {e:#}");
                    failed += 1;
                    continue;
                }
            };

        match migrate_recording(conn, candidate.id.clone(), hot_file, &cold_file).await {
            Ok(0) => {}
            Ok(bytes) => {
                migrated += 1;
                bytes_moved += bytes;
            }
            Err(e) => {
                error!(id = %candidate.id, "migration failed: {e:#}");
                failed += 1;
            }
        }
    }

    info!(migrated, failed, bytes_moved, "migration sweep complete");

    Ok(MigrationResult {
        migrated,
        failed,
        bytes_moved,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    async fn mem_db(id: &str, path: &str) -> Connection {
        let conn = Connection::open_in_memory().await.unwrap();
        let (id, path) = (id.to_string(), path.to_string());
        conn.call(move |c| {
            c.execute_batch(
                "CREATE TABLE recordings (id TEXT PRIMARY KEY, path TEXT, end_time REAL);",
            )?;
            c.execute(
                "INSERT INTO recordings (id, path, end_time) VALUES (?1, ?2, 0)",
                rusqlite::params![id, path],
            )?;
            Ok(())
        })
        .await
        .unwrap();
        conn
    }

    async fn db_path(conn: &Connection, id: &str) -> Option<String> {
        let id = id.to_string();
        conn.call(move |c| {
            Ok(
                c.query_row("SELECT path FROM recordings WHERE id = ?1", [id], |r| {
                    r.get(0)
                })
                .ok(),
            )
        })
        .await
        .unwrap()
    }

    #[tokio::test]
    async fn migrate_moves_file_and_updates_db() {
        let dir = tempfile::tempdir().unwrap();
        let hot = dir.path().join("hot/2024-01-01/00/cam/00.00.mp4");
        let cold = dir.path().join("cold/2024-01-01/00/cam/00.00.mp4");
        std::fs::create_dir_all(hot.parent().unwrap()).unwrap();
        std::fs::write(&hot, b"video").unwrap();
        let conn = mem_db("r1", hot.to_str().unwrap()).await;

        let bytes = migrate_recording(&conn, "r1".into(), &hot, &cold)
            .await
            .unwrap();
        assert_eq!(bytes, 5);
        assert!(!hot.exists());
        assert_eq!(std::fs::read(&cold).unwrap(), b"video");
        assert_eq!(db_path(&conn, "r1").await.unwrap(), cold.to_str().unwrap());
    }

    #[tokio::test]
    async fn migrate_skips_recording_changed_concurrently() {
        let dir = tempfile::tempdir().unwrap();
        let hot = dir.path().join("hot/a.mp4");
        let cold = dir.path().join("cold/a.mp4");
        std::fs::create_dir_all(hot.parent().unwrap()).unwrap();
        std::fs::write(&hot, b"video").unwrap();
        // The row no longer points at `hot` (e.g. deleted + re-inserted elsewhere).
        let conn = mem_db("r1", "/somewhere/else.mp4").await;

        let bytes = migrate_recording(&conn, "r1".into(), &hot, &cold)
            .await
            .unwrap();
        assert_eq!(bytes, 0);
        assert!(hot.exists(), "hot file must not be deleted");
        assert!(!cold.exists(), "orphan cold copy must be removed");
        assert_eq!(db_path(&conn, "r1").await.unwrap(), "/somewhere/else.mp4");
    }
}
