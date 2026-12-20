use anyhow::Result;
use tracing::{debug, error, info, warn};

use crate::db;
use crate::forwarder::Forwarder;

/// Run the REP server loop in a blocking thread.
///
/// Binds ZMQ REP at `ipc:///tmp/cache/comms`, receives `["topic", payload]` JSON
/// messages, dispatches to native DB handlers or forwards to the Python fallback,
/// and sends back the reply.
///
/// Exits when a message arrives on `shutdown`.
pub fn run(
    db_path: &str,
    python_addr: &str,
    shutdown: std::sync::mpsc::Receiver<()>,
) -> Result<()> {
    let conn = db::open(db_path)?;
    let mut forwarder = Forwarder::new(python_addr)?;

    let ctx = zmq::Context::new();
    let mut rep = bind_rep(&ctx)?;

    info!("ZMQ REP bound at {SOCKET_REP}");

    loop {
        if shutdown.try_recv().is_ok() {
            info!("shutdown signal received, stopping REP loop");
            break;
        }

        let msg = match rep.recv_bytes(0) {
            Ok(b) => b,
            // 1 s timeout elapsed, or a signal interrupted the call: re-check shutdown.
            Err(zmq::Error::EAGAIN) | Err(zmq::Error::EINTR) => continue,
            Err(e) => {
                error!("REP recv failed: {e} — recreating socket");
                rep = rebind_rep(&ctx, rep)?;
                continue;
            }
        };

        let reply = dispatch(&conn, &mut forwarder, &msg);

        let mut sent = rep.send(&reply, 0);
        if matches!(sent, Err(zmq::Error::EINTR)) {
            sent = rep.send(&reply, 0);
        }
        if let Err(e) = sent {
            error!("REP send failed: {e} — recreating socket");
            // The REP state machine cannot recover from a failed send. Exiting
            // the thread would leave the process alive but deaf (every Python
            // REQ would hang), so rebind a fresh socket instead.
            rep = rebind_rep(&ctx, rep)?;
        }
    }

    Ok(())
}

const SOCKET_REP: &str = "ipc:///tmp/cache/comms";

fn bind_rep(ctx: &zmq::Context) -> Result<zmq::Socket> {
    let rep = ctx.socket(zmq::REP)?;
    rep.set_linger(0)?;
    rep.set_rcvtimeo(1000)?; // 1 s poll — lets us check shutdown flag
    rep.set_sndtimeo(5000)?;
    rep.bind(SOCKET_REP)?;
    Ok(rep)
}

/// Close `old` and bind a fresh REP socket, retrying briefly (the ipc endpoint
/// is released asynchronously by the ZMQ I/O thread).
fn rebind_rep(ctx: &zmq::Context, old: zmq::Socket) -> Result<zmq::Socket> {
    drop(old);
    let mut last_err = None;
    for _ in 0..50 {
        match bind_rep(ctx) {
            Ok(s) => return Ok(s),
            Err(e) => {
                last_err = Some(e);
                std::thread::sleep(std::time::Duration::from_millis(100));
            }
        }
    }
    Err(last_err.expect("at least one attempt"))
}

fn dispatch(conn: &rusqlite::Connection, forwarder: &mut Forwarder, msg: &[u8]) -> Vec<u8> {
    let raw: serde_json::Value = match serde_json::from_slice(msg) {
        Ok(v) => v,
        Err(e) => {
            warn!("bad JSON from REQ client: {e}");
            return b"[]".to_vec();
        }
    };

    let arr = match raw.as_array() {
        Some(a) if a.len() == 2 => a,
        _ => {
            warn!("expected [topic, payload] 2-element array");
            return b"[]".to_vec();
        }
    };

    let topic = match arr[0].as_str() {
        Some(s) => s,
        None => {
            warn!("topic is not a string");
            return b"[]".to_vec();
        }
    };
    let payload = &arr[1];

    debug!(topic, "dispatching");

    let result = match topic {
        "insert_many_recordings" => db::insert_many_recordings(conn, payload),
        "insert_preview" => db::insert_preview(conn, payload),
        "upsert_review_segment" => db::upsert_review_segment(conn, payload),
        "clear_ongoing_review_segments" => db::clear_ongoing_review_segments(conn),
        other => {
            debug!(topic = other, "forwarding to Python fallback");
            forwarder.forward(msg)
        }
    };

    match result {
        Ok(reply) => reply,
        Err(e) => {
            error!(topic, "handler error: {e:#}");
            b"[]".to_vec()
        }
    }
}
