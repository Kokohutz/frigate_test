use tokio::sync::mpsc;
use tracing::{debug, error, warn};

use frigate_common::zmq_types::SOCKET_SUB;

/// A parsed Frigate event from the ZMQ event/ pub/sub topics.
///
/// Serializable so the full envelope (not just the payload) can be stored in
/// the dead-letter queue and replayed faithfully.
#[derive(Debug, Clone, serde::Serialize, serde::Deserialize)]
pub struct FrigateEvent {
    pub topic: String, // "event/update" or "event/finalized"
    pub camera: String,
    pub event_id: Option<String>,
    pub event_type: String,  // "tracked_object", "api"
    pub event_state: String, // "start", "update", "end" ("finalized" for event/finalized)
    pub payload: serde_json::Value,
}

/// Spawn a background thread (ZMQ is not async) that subscribes to event/ topics.
///
/// Wire format: `"{topic} {json_payload}"` (single space separator)
///
/// Topics (see frigate/track/object_processing.py and frigate/events/maintainer.py):
///   event/update    → [source_type, event_state, camera_or_null, frame_name, event_data]
///   event/finalized → [event_id, camera, updated_db]
pub fn spawn_event_subscriber(tx: mpsc::Sender<FrigateEvent>) {
    std::thread::spawn(move || {
        let ctx = zmq::Context::new();
        let socket = match ctx.socket(zmq::SUB) {
            Ok(s) => s,
            Err(e) => {
                error!("Failed to create ZMQ SUB socket: {e}");
                return;
            }
        };

        if let Err(e) = socket.connect(SOCKET_SUB) {
            error!("Failed to connect ZMQ SUB to {SOCKET_SUB}: {e}");
            return;
        }

        if let Err(e) = socket.set_subscribe(b"event/") {
            error!("Failed to set SUB filter: {e}");
            return;
        }

        tracing::info!("ZMQ event subscriber connected to {SOCKET_SUB}");

        loop {
            match socket.recv_string(0) {
                Ok(Ok(msg)) => {
                    let Some((topic, payload_str)) = msg.split_once(' ') else {
                        warn!("Malformed ZMQ message (no space separator): {msg:?}");
                        continue;
                    };

                    match parse_event_message(topic, payload_str) {
                        Ok(Some(event)) => {
                            if tx.blocking_send(event).is_err() {
                                // Receiver dropped — main task shut down
                                break;
                            }
                        }
                        Ok(None) => {
                            debug!("Ignoring unknown event topic: {topic}");
                        }
                        Err(e) => {
                            warn!("Failed to parse event message on {topic}: {e}");
                        }
                    }
                }
                Ok(Err(bytes)) => {
                    warn!("Received non-UTF8 ZMQ message ({} bytes)", bytes.len());
                }
                // Interrupted by a signal delivered to this thread — just retry.
                Err(zmq::Error::EINTR) => continue,
                Err(e) => {
                    error!("ZMQ recv error: {e}");
                    break;
                }
            }
        }
    });
}

/// Parse a raw "event/{subtype}" message into a FrigateEvent.
/// Returns None for unrecognised subtopics.
fn parse_event_message(topic: &str, payload_str: &str) -> anyhow::Result<Option<FrigateEvent>> {
    use anyhow::Context;

    let subtype = topic.strip_prefix("event/").unwrap_or("");
    if subtype != "update" && subtype != "finalized" {
        return Ok(None);
    }

    let payload: serde_json::Value =
        serde_json::from_str(payload_str).context("JSON parse error")?;

    let arr = payload
        .as_array()
        .context("event payload is not a JSON array")?;

    if subtype == "update" {
        // EventUpdatePublisher: (source_type, event_state, camera | None, frame_name, event_data)
        if arr.len() < 5 {
            anyhow::bail!("{topic}: expected 5 elements, got {}", arr.len());
        }
        let event_type = arr[0]
            .as_str()
            .context("source_type is not a string")?
            .to_string();
        let event_state = arr[1]
            .as_str()
            .context("event_state is not a string")?
            .to_string();
        let data = &arr[4];
        // camera is null for API "end" events; fall back to the data dict.
        let camera = arr[2]
            .as_str()
            .or_else(|| data.get("camera").and_then(|v| v.as_str()))
            .unwrap_or("")
            .to_string();
        let event_id = data.get("id").and_then(|v| v.as_str()).map(str::to_string);

        Ok(Some(FrigateEvent {
            topic: topic.to_string(),
            camera,
            event_id,
            event_type,
            event_state,
            payload,
        }))
    } else {
        // EventEndPublisher: (event_id, camera, updated_db)
        if arr.len() < 2 {
            anyhow::bail!("{topic}: expected 3 elements, got {}", arr.len());
        }
        let event_id = arr[0]
            .as_str()
            .context("event_id is not a string")?
            .to_string();
        let camera = arr[1]
            .as_str()
            .context("camera is not a string")?
            .to_string();

        Ok(Some(FrigateEvent {
            topic: topic.to_string(),
            camera,
            event_id: Some(event_id),
            // Only tracked objects are finalized (events/maintainer.py).
            event_type: "tracked_object".to_string(),
            event_state: "finalized".to_string(),
            payload,
        }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_parse_event_update_tracked_object() {
        // Exactly what EventUpdatePublisher sends via Publisher.publish (json.dumps of the tuple).
        let payload = r#"["tracked_object", "update", "front_door", "front_door1700000000.123456", {"id": "1700000000.1-abc", "camera": "front_door", "label": "person"}]"#;
        let event = parse_event_message("event/update", payload)
            .unwrap()
            .unwrap();
        assert_eq!(event.topic, "event/update");
        assert_eq!(event.event_type, "tracked_object");
        assert_eq!(event.event_state, "update");
        assert_eq!(event.event_id, Some("1700000000.1-abc".to_string()));
        assert_eq!(event.camera, "front_door");
    }

    #[test]
    fn test_parse_event_update_api_end_null_camera() {
        let payload = r#"["api", "end", null, "", {"id": "manual-1", "end_time": 1700000000.0}]"#;
        let event = parse_event_message("event/update", payload)
            .unwrap()
            .unwrap();
        assert_eq!(event.event_type, "api");
        assert_eq!(event.event_state, "end");
        assert_eq!(event.event_id, Some("manual-1".to_string()));
        assert_eq!(event.camera, "");
    }

    #[test]
    fn test_parse_event_finalized() {
        // EventEndPublisher: (event_id, camera, updated_db)
        let payload = r#"["xyz789", "front", true]"#;
        let event = parse_event_message("event/finalized", payload)
            .unwrap()
            .unwrap();
        assert_eq!(event.topic, "event/finalized");
        assert_eq!(event.event_id, Some("xyz789".to_string()));
        assert_eq!(event.camera, "front");
        assert_eq!(event.event_state, "finalized");
    }

    #[test]
    fn test_parse_event_update_too_short_is_err() {
        assert!(parse_event_message("event/update", r#"["a","b","c","d"]"#).is_err());
    }

    #[test]
    fn test_unknown_topic_returns_none() {
        let result = parse_event_message("event/unknown", "[\"a\",\"b\",\"c\",\"d\"]").unwrap();
        assert!(result.is_none());
    }

    #[test]
    fn test_malformed_payload_returns_err() {
        let result = parse_event_message("event/update", "not json");
        assert!(result.is_err());
    }
}
