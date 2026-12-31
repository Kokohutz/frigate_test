/** Cuts somebody out of a live picture, to show whom something is about. */
import type { Box } from "@/lib/browser-detection/boxes";
import { Picture, pictureSize } from "@/lib/browser-detection/detector";

/** What's around them is shown as well, as a share of their height. */
const MARGIN = 0.05;
/** In pixels. */
const MAX_HEIGHT = 384;

/** @returns A small picture of whoever is in the box, as an address */
export function cutOut(
  picture: Picture,
  [left, top, right, bottom]: Box,
): string | null {
  const { width, height } = pictureSize(picture);
  const margin = MARGIN * (bottom - top) * height;
  const x = Math.max(0, left * width - margin);
  const y = Math.max(0, top * height - margin);
  const cutWidth = Math.min(width, right * width + margin) - x;
  const cutHeight = Math.min(height, bottom * height + margin) - y;
  const scale = Math.min(1, MAX_HEIGHT / cutHeight);
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(cutWidth * scale));
  canvas.height = Math.max(1, Math.round(cutHeight * scale));
  const context = canvas.getContext("2d");

  if (!context) {
    return null;
  }

  context.imageSmoothingQuality = "high";
  context.drawImage(
    picture,
    x,
    y,
    cutWidth,
    cutHeight,
    0,
    0,
    canvas.width,
    canvas.height,
  );
  return canvas.toDataURL("image/jpeg", 0.9);
}
