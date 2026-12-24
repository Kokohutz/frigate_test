//! ONNX Runtime session manager using the `ort` crate.
//! Gated behind the `with-onnx` feature flag.
//!
//! When `with-onnx` is not enabled (e.g. in CI without network access),
//! the stub below is used — it logs a warning and returns empty detections.

#[cfg(not(feature = "with-onnx"))]
pub mod ort_impl {
    use crate::chain::Detection;
    use std::path::Path;
    use tracing::warn;

    pub fn run_onnx(
        model_path: &Path,
        tensor: &[u8],
        w: u32,
        h: u32,
    ) -> anyhow::Result<Vec<Detection>> {
        warn!(
            model = %model_path.display(),
            "detection-bridge compiled without with-onnx feature — returning empty detections"
        );
        let _ = (tensor, w, h);
        Ok(vec![])
    }
}

#[cfg(feature = "with-onnx")]
pub mod ort_impl {
    use crate::chain::Detection;
    use anyhow::{anyhow, bail, Context, Result};
    use dashmap::DashMap;
    use ort::session::{builder::GraphOptimizationLevel, Session};
    use ort::value::Tensor;
    use std::path::Path;
    use std::sync::{Arc, Mutex, OnceLock};
    use tracing::info;

    const MIN_CONFIDENCE: f32 = 0.25;

    /// A session runs one picture at a time.
    type SharedSession = Arc<Mutex<Session>>;

    static SESSIONS: OnceLock<DashMap<String, SharedSession>> = OnceLock::new();

    fn sessions() -> &'static DashMap<String, SharedSession> {
        SESSIONS.get_or_init(DashMap::new)
    }

    fn load_session(model_path: &Path) -> ort::Result<Session> {
        Session::builder()?
            .with_optimization_level(GraphOptimizationLevel::Level3)?
            .with_intra_threads(2)?
            .commit_from_file(model_path)
    }

    fn get_or_load_session(model_path: &Path) -> Result<SharedSession> {
        let key = model_path.to_string_lossy().into_owned();
        if let Some(sess) = sessions().get(&key) {
            return Ok(Arc::clone(&sess));
        }
        info!(model = %model_path.display(), "loading ONNX model");
        let session = load_session(model_path)
            .with_context(|| format!("loading ONNX model {}", model_path.display()))?;
        let session = Arc::new(Mutex::new(session));
        sessions().insert(key, Arc::clone(&session));
        Ok(session)
    }

    /// Run ONNX inference on a raw RGB/BGR frame tensor.
    ///
    /// `tensor` is raw bytes: H×W×3 uint8, row-major.
    /// Returns bounding boxes in normalized [0,1] coordinates.
    pub fn run_onnx(model_path: &Path, tensor: &[u8], w: u32, h: u32) -> Result<Vec<Detection>> {
        let session = get_or_load_session(model_path)?;

        let (ww, hh) = (w as usize, h as usize);
        if tensor.len() != hh * ww * 3 {
            bail!(
                "tensor size mismatch: got {} bytes for {hh}×{ww}×3",
                tensor.len()
            );
        }

        let input = Tensor::from_array(([1, 3, hh, ww], to_planes(tensor)))?;
        let mut session = session
            .lock()
            .map_err(|_| anyhow!("an earlier run of this model crashed"))?;
        let outputs = session.run(ort::inputs![input])?;
        let (shape, values) = outputs[0].try_extract_tensor::<f32>()?;

        match shape[..] {
            [1, rows, anchors] if rows > 4 => Ok(decode(values, anchors as usize, w, h)),
            _ => bail!("expected the output of a YOLOv8 model, but its shape is {shape}"),
        }
    }

    /// Convert HWC uint8 → CHW float32 from 0 to 1.
    fn to_planes(tensor: &[u8]) -> Vec<f32> {
        (0..3)
            .flat_map(|channel| tensor.iter().skip(channel).step_by(3))
            .map(|&value| f32::from(value) / 255.0)
            .collect()
    }

    /// Decode the output of YOLOv8: cx, cy, w and h of every anchor in pixels,
    /// followed by its score for each class.
    fn decode(values: &[f32], anchors: usize, w: u32, h: u32) -> Vec<Detection> {
        let rows: Vec<&[f32]> = values.chunks_exact(anchors).collect();

        (0..anchors)
            .filter_map(|i| {
                let (class_id, confidence) = rows[4..]
                    .iter()
                    .map(|scores| scores[i])
                    .enumerate()
                    .max_by(|a, b| a.1.total_cmp(&b.1))?;

                if confidence < MIN_CONFIDENCE {
                    return None;
                }

                let [cx, cy, bw, bh] = [rows[0][i], rows[1][i], rows[2][i], rows[3][i]];
                Some(Detection {
                    class_id: class_id as f32,
                    confidence,
                    x_min: ((cx - bw / 2.0) / w as f32).clamp(0.0, 1.0),
                    y_min: ((cy - bh / 2.0) / h as f32).clamp(0.0, 1.0),
                    x_max: ((cx + bw / 2.0) / w as f32).clamp(0.0, 1.0),
                    y_max: ((cy + bh / 2.0) / h as f32).clamp(0.0, 1.0),
                })
            })
            .collect()
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        #[test]
        fn planes_hold_one_color_each() {
            let pixels = [255, 0, 51, 0, 255, 102];
            assert_eq!(to_planes(&pixels), [1.0, 0.0, 0.0, 1.0, 0.2, 0.4]);
        }

        #[test]
        fn decode_keeps_the_best_class_of_sure_anchors() {
            // two anchors, two classes: the second anchor isn't sure enough
            let values = [
                50.0, 10.0, // cx
                100.0, 10.0, // cy
                20.0, 5.0, // w
                40.0, 5.0, // h
                0.3, 0.1, // class 0
                0.9, 0.2, // class 1
            ];
            let found = decode(&values, 2, 100, 200);

            assert_eq!(found.len(), 1);
            assert_eq!(found[0].class_id, 1.0);
            assert_eq!(found[0].confidence, 0.9);
            assert!((found[0].x_min - 0.4).abs() < 1e-6);
            assert!((found[0].y_min - 0.4).abs() < 1e-6);
            assert!((found[0].x_max - 0.6).abs() < 1e-6);
            assert!((found[0].y_max - 0.6).abs() < 1e-6);
        }
    }
}
