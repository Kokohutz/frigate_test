use std::collections::HashSet;

use anyhow::{Context, Result};
use rusqlite::{params, params_from_iter, types::Value as SqlValue, Connection, ErrorCode};
use serde_json::Value;
use tracing::{debug, warn};

pub fn open(db_path: &str) -> Result<Connection> {
    let conn = Connection::open(db_path).with_context(|| format!("open SQLite at {db_path}"))?;
    conn.execute_batch(
        "PRAGMA journal_mode=WAL;
         PRAGMA busy_timeout=30000;
         PRAGMA synchronous=NORMAL;",
    )?;
    Ok(conn)
}

/// JSON value the way Peewee stores it: lists and objects as JSON text,
/// booleans as 0 and 1.
fn sql_value(value: &Value) -> SqlValue {
    match value {
        Value::Null => SqlValue::Null,
        Value::Bool(b) => SqlValue::Integer((*b).into()),
        Value::Number(n) => match n.as_i64() {
            Some(i) => SqlValue::Integer(i),
            None => SqlValue::Real(n.as_f64().unwrap_or_default()),
        },
        Value::String(s) => SqlValue::Text(s.clone()),
        Value::Array(_) | Value::Object(_) => SqlValue::Text(value.to_string()),
    }
}

/// Insert `row` with every column it carries, so that a column added to the
/// Python models is stored without a change here. `on_conflict` gets the columns
/// and returns the end of the statement.
fn insert_row(
    conn: &Connection,
    table: &str,
    row: &Value,
    on_conflict: impl Fn(&[&str]) -> String,
) -> Result<()> {
    let row = row
        .as_object()
        .with_context(|| format!("{table} row is not a JSON object"))?;
    let known = conn
        .prepare_cached("SELECT name FROM pragma_table_info(?1)")?
        .query_map([table], |r| r.get(0))?
        .collect::<rusqlite::Result<HashSet<String>>>()?;

    let mut columns = Vec::with_capacity(row.len());
    let mut values = Vec::with_capacity(row.len());
    for (name, value) in row {
        if known.contains(name) {
            columns.push(name.as_str());
            values.push(sql_value(value));
        } else {
            warn!(table, column = name, "skipping an unknown column");
        }
    }

    let sql = format!(
        "INSERT INTO {table} ({}) VALUES ({}) {}",
        columns.join(", "),
        vec!["?"; columns.len()].join(", "),
        on_conflict(&columns),
    );
    conn.prepare_cached(&sql)?
        .execute(params_from_iter(values))?;
    Ok(())
}

/// The row breaks a rule of the table: it is already stored, or incomplete.
fn is_refused(error: &anyhow::Error) -> bool {
    error
        .downcast_ref::<rusqlite::Error>()
        .and_then(rusqlite::Error::sqlite_error_code)
        == Some(ErrorCode::ConstraintViolation)
}

/// Insert a batch of recording rows. One the table refuses is skipped, so that
/// the others are still stored.
pub fn insert_many_recordings(conn: &Connection, payload: &Value) -> Result<Vec<u8>> {
    let rows = payload
        .as_array()
        .context("insert_many_recordings payload is not a JSON array")?;

    for row in rows {
        match insert_row(conn, "recordings", row, |_| String::new()) {
            Err(e) if is_refused(&e) => warn!(path = %row["path"], "skipping a recording: {e}"),
            result => result?,
        }
    }

    debug!(count = rows.len(), "insert_many_recordings done");
    Ok(b"[]".to_vec())
}

/// Insert a single preview row. One that is already stored is skipped.
pub fn insert_preview(conn: &Connection, payload: &Value) -> Result<Vec<u8>> {
    insert_row(conn, "previews", payload, |_| {
        "ON CONFLICT DO NOTHING".into()
    })?;

    debug!(id = %payload["id"], "insert_preview done");
    Ok(b"[]".to_vec())
}

/// UPSERT a review segment row (Python uses insert().on_conflict(update=payload)).
pub fn upsert_review_segment(conn: &Connection, payload: &Value) -> Result<Vec<u8>> {
    insert_row(conn, "reviewsegment", payload, |columns| {
        let updates: Vec<String> = columns
            .iter()
            .map(|c| format!("{c}=excluded.{c}"))
            .collect();
        format!("ON CONFLICT(id) DO UPDATE SET {}", updates.join(", "))
    })?;

    debug!(id = %payload["id"], "upsert_review_segment done");
    Ok(b"[]".to_vec())
}

/// SET end_time=now() for all review segments where end_time IS NULL.
pub fn clear_ongoing_review_segments(conn: &Connection) -> Result<Vec<u8>> {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);

    let n = conn.execute(
        "UPDATE reviewsegment SET end_time=?1 WHERE end_time IS NULL",
        params![now],
    )?;

    debug!(cleared = n, "clear_ongoing_review_segments done");
    Ok(b"[]".to_vec())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// The tables as the migrations leave them.
    fn database() -> Connection {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute_batch(
            "CREATE TABLE recordings (
                id VARCHAR(30) NOT NULL PRIMARY KEY, camera VARCHAR(20) NOT NULL,
                path VARCHAR(255) NOT NULL UNIQUE, start_time DATETIME NOT NULL,
                end_time DATETIME NOT NULL, duration REAL NOT NULL, objects INTEGER,
                motion INTEGER, segment_size REAL NOT NULL, dBFS INTEGER, regions INTEGER,
                motion_heatmap TEXT, stream_type VARCHAR(8) NOT NULL DEFAULT 'main',
                has_audio INTEGER, audio_rate INTEGER, audio_codec VARCHAR(20),
                video_codec VARCHAR(20), keyframes TEXT, audio_duration REAL);
             CREATE TABLE previews (
                id VARCHAR(30) NOT NULL PRIMARY KEY, camera VARCHAR(20) NOT NULL,
                path VARCHAR(255) NOT NULL UNIQUE, start_time DATETIME NOT NULL,
                end_time DATETIME NOT NULL, duration REAL NOT NULL);
             CREATE TABLE reviewsegment (
                id VARCHAR(30) NOT NULL PRIMARY KEY, camera VARCHAR(20) NOT NULL,
                start_time DATETIME NOT NULL, end_time DATETIME,
                severity VARCHAR(30) NOT NULL, thumb_path VARCHAR(255) NOT NULL UNIQUE,
                data TEXT NOT NULL);",
        )
        .unwrap();
        conn
    }

    /// What `RecordingMaintainer.move_segment` sends.
    fn recording() -> Value {
        json!({
            "id": "1798041701.25-abc123", "camera": "yard", "stream_type": "sub",
            "path": "/media/frigate/recordings/2026-12-23/16/yard@sub/01.41.mp4",
            "start_time": 1798041701.25, "end_time": 1798041711.27, "duration": 10.02,
            "motion": 278, "objects": 0, "regions": 83, "dBFS": -31, "segment_size": 1.89,
            "motion_heatmap": {"45": 3}, "has_audio": true, "audio_rate": 16000,
            "audio_codec": "aac", "video_codec": "h264", "keyframes": [0, 4000, 8000],
            "audio_duration": 9.98,
        })
    }

    /// The first row of `table`, read back as JSON.
    fn stored(conn: &Connection, table: &str) -> Value {
        conn.query_row(&format!("SELECT * FROM {table}"), [], |row| {
            let mut out = serde_json::Map::new();
            for (i, name) in row.as_ref().column_names().iter().enumerate() {
                let value = match row.get::<_, SqlValue>(i)? {
                    SqlValue::Integer(v) => json!(v),
                    SqlValue::Real(v) => json!(v),
                    SqlValue::Text(v) => json!(v),
                    _ => Value::Null,
                };
                out.insert(name.to_string(), value);
            }
            Ok(Value::Object(out))
        })
        .unwrap()
    }

    #[test]
    fn a_recording_keeps_every_column() {
        let conn = database();
        insert_many_recordings(&conn, &json!([recording()])).unwrap();

        let mut expected = recording();
        expected["has_audio"] = json!(1);
        expected["keyframes"] = json!("[0,4000,8000]");
        expected["motion_heatmap"] = json!("{\"45\":3}");
        assert_eq!(stored(&conn, "recordings"), expected);
    }

    #[test]
    fn a_column_the_database_lacks_does_not_lose_the_recording() {
        let conn = database();
        let mut row = recording();
        row["from_a_newer_version"] = json!(1);
        insert_many_recordings(&conn, &json!([row])).unwrap();
        assert_eq!(stored(&conn, "recordings")["camera"], "yard");
    }

    #[test]
    fn a_refused_recording_does_not_stop_the_batch() {
        let conn = database();
        let incomplete = json!({"camera": "yard"});
        let mut second = recording();
        second["id"] = json!("other");
        second["path"] = json!("/other.mp4");
        insert_many_recordings(&conn, &json!([recording()])).unwrap();
        insert_many_recordings(&conn, &json!([recording(), incomplete, second])).unwrap();
        let count: i64 = conn
            .query_row("SELECT COUNT(*) FROM recordings", [], |r| r.get(0))
            .unwrap();
        assert_eq!(count, 2);
    }

    #[test]
    fn other_errors_are_reported() {
        let conn = Connection::open_in_memory().unwrap();
        assert!(insert_many_recordings(&conn, &json!([recording()])).is_err());
    }

    #[test]
    fn a_review_segment_is_updated_in_place() {
        let conn = database();
        let mut segment = json!({
            "id": "r1", "camera": "yard", "start_time": 10.5, "end_time": null,
            "severity": "detection", "thumb_path": "/t.webp", "data": {"objects": ["person"]},
        });
        upsert_review_segment(&conn, &segment).unwrap();
        assert_eq!(stored(&conn, "reviewsegment")["end_time"], Value::Null);

        segment["end_time"] = json!(20.5);
        segment["severity"] = json!("alert");
        upsert_review_segment(&conn, &segment).unwrap();
        segment["data"] = json!("{\"objects\":[\"person\"]}");
        assert_eq!(stored(&conn, "reviewsegment"), segment);
    }

    #[test]
    fn a_preview_is_stored() {
        let conn = database();
        let preview = json!({
            "id": "p1", "camera": "yard", "path": "/p.mp4",
            "start_time": 1.5, "end_time": 2.5, "duration": 1.0,
        });
        insert_preview(&conn, &preview).unwrap();
        assert_eq!(stored(&conn, "previews"), preview);
    }
}
