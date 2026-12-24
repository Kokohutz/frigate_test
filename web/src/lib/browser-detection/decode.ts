/**
 * Turns what the models put out into boxes.
 *
 * The anchor model is the server's light CPU model. Everything about its anchors
 * has to match frigate/detectors/elastic.py, which explains them.
 */
import { Box, Detection, dropDuplicates } from "./boxes";
import { CpuModel } from "./protocol";

/** Anchor models only take sizes that are a multiple of this many pixels. */
export const SIDE_STEP = 32;

const ANCHOR_BASE = 320;
const ANCHOR_SCALES = [0.2, 0.35, 0.5, 0.65, 0.8, 0.95, 1.0];
const FEATURE_MAPS = 6;
const CENTER_SCALE = 10;
const SIZE_SCALE = 5;

export const MAX_OVERLAP = 0.6;

const anchorCache = new Map<string, Float32Array>();

/**
 * The boxes that the model's outputs are relative to, as center y, center x,
 * height and width.
 */
export function makeAnchors(height: number, width: number): Float32Array {
  const key = `${height}x${width}`;
  const cached = anchorCache.get(key);

  if (cached) {
    return cached;
  }

  const rows: number[] = [];
  let gridHeight = Math.ceil(height / 16);
  let gridWidth = Math.ceil(width / 16);

  for (let layer = 0; layer < FEATURE_MAPS; layer++) {
    const scale = ANCHOR_SCALES[layer];
    const shapes: [scale: number, ratio: number][] =
      layer === 0
        ? [
            [0.1, 1],
            [scale, 2],
            [scale, 0.5],
          ]
        : [
            [scale, 1],
            [scale, 2],
            [scale, 0.5],
            [scale, 3],
            [scale, 1 / 3],
            [Math.sqrt(scale * ANCHOR_SCALES[layer + 1]), 1],
          ];

    for (let y = 0; y < gridHeight; y++) {
      for (let x = 0; x < gridWidth; x++) {
        for (const [size, ratio] of shapes) {
          rows.push(
            (y + 0.5) / gridHeight,
            (x + 0.5) / gridWidth,
            ((size / Math.sqrt(ratio)) * ANCHOR_BASE) / height,
            (size * Math.sqrt(ratio) * ANCHOR_BASE) / width,
          );
        }
      }
    }

    gridHeight = Math.ceil(gridHeight / 2);
    gridWidth = Math.ceil(gridWidth / 2);
  }

  const anchors = Float32Array.from(rows);

  // sizes repeat, but a window that is being resized goes through many
  if (anchorCache.size > 32) {
    anchorCache.clear();
  }

  anchorCache.set(key, anchors);
  return anchors;
}

function clampBox(
  left: number,
  top: number,
  right: number,
  bottom: number,
): Box {
  return [
    Math.min(1, Math.max(0, left)),
    Math.min(1, Math.max(0, top)),
    Math.min(1, Math.max(0, right)),
    Math.min(1, Math.max(0, bottom)),
  ];
}

/** Reads the light model's outputs, which are whole numbers. */
export function decodeQuantizedAnchors(
  boxes: Int8Array,
  scores: Int8Array,
  model: Pick<CpuModel, "boxes" | "scores" | "classes" | "labels">,
  anchors: Float32Array,
  minScore: number,
): Detection[] {
  const { classes, labels } = model;
  const threshold = minScore / model.scores.scale + model.scores.zero;
  const value = (i: number) =>
    (boxes[i] - model.boxes.zero) * model.boxes.scale;
  const detections: Detection[] = [];

  for (let row = 0; row < anchors.length; row += 4) {
    const first = (row / 4) * classes;
    let best = 0;

    // the first class is the background
    for (let i = 1; i < classes; i++) {
      if (scores[first + i] > scores[first + best] || best === 0) {
        best = i;
      }
    }

    const score = scores[first + best];
    // the server's labels don't count the background
    const label = score >= threshold ? labels[best - 1] : undefined;

    if (!label) {
      continue;
    }

    const anchorHeight = anchors[row + 2];
    const anchorWidth = anchors[row + 3];
    const y = (value(row) / CENTER_SCALE) * anchorHeight + anchors[row];
    const x = (value(row + 1) / CENTER_SCALE) * anchorWidth + anchors[row + 1];
    const height = Math.exp(value(row + 2) / SIZE_SCALE) * anchorHeight;
    const width = Math.exp(value(row + 3) / SIZE_SCALE) * anchorWidth;

    detections.push({
      label,
      score: (score - model.scores.zero) * model.scores.scale,
      box: clampBox(
        x - width / 2,
        y - height / 2,
        x + width / 2,
        y + height / 2,
      ),
    });
  }

  return dropDuplicates(detections, MAX_OVERLAP);
}

/**
 * For models of the DETR family, which name each object only once.
 *
 * Their scores also tell how well the box fits, so they are lower than the ones
 * of the server's light model for objects that are just as certain. The root
 * brings them to the same scale, which is what the cameras' limits are for.
 */
export function decodeQueries(
  logits: Float32Array,
  boxes: Float32Array,
  labels: Record<number, string>,
  minScore: number,
): Detection[] {
  const queries = boxes.length / 4;
  const classes = logits.length / queries;
  // comparing before the sigmoid saves calculating it for every class
  const minLogit = Math.log(minScore ** 2 / (1 - minScore ** 2));
  const detections: Detection[] = [];

  for (let query = 0; query < queries; query++) {
    let best = -1;
    let bestLogit = minLogit;

    for (let i = 0; i < classes; i++) {
      const logit = logits[query * classes + i];

      if (logit >= bestLogit) {
        best = i;
        bestLogit = logit;
      }
    }

    const label = best < 0 ? undefined : labels[best];

    if (!label) {
      continue;
    }

    const [x, y, width, height] = boxes.subarray(query * 4, query * 4 + 4);
    detections.push({
      label,
      score: Math.sqrt(1 / (1 + Math.exp(-bestLogit))),
      box: clampBox(
        x - width / 2,
        y - height / 2,
        x + width / 2,
        y + height / 2,
      ),
    });
  }

  return dropDuplicates(detections, MAX_OVERLAP);
}
