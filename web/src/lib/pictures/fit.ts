/** Gets whole pictures ready for the model, and its numbers for the server. */
import { scale, type Pixels } from "../people-recognition/pixels";

/** The rest of the square that the model looks at. */
const GRAY = 127;

/** Put a whole picture into the middle of a square, with values from -1 to 1. */
export function fit(picture: Pixels, side: number): Float32Array {
  const share = side / Math.max(picture.width, picture.height);
  const width = Math.max(1, Math.round(picture.width * share));
  const height = Math.max(1, Math.round(picture.height * share));
  const all = { left: 0, top: 0, width: picture.width, height: picture.height };
  const small = scale(picture, all, width, height);
  const left = Math.floor((side - width) / 2);
  const top = Math.floor((side - height) / 2);
  const square = new Float32Array(3 * side * side).fill(GRAY / 127.5 - 1);

  for (let color = 0; color < 3; color++) {
    for (let y = 0; y < height; y++) {
      const from = (color * height + y) * width;
      const to = (color * side + top + y) * side + left;

      for (let x = 0; x < width; x++) {
        square[to + x] = Math.round(small[from + x]) / 127.5 - 1;
      }
    }
  }

  return square;
}

/** Store numbers as signed bytes in Base64. Only their direction matters. */
export function packNumbers(numbers: Float32Array): string {
  const largest = numbers.reduce(
    (most, value) => Math.max(most, Math.abs(value)),
    0,
  );
  const bytes = Int8Array.from(numbers, (value) =>
    Math.round((value * 127) / largest),
  );
  return btoa(String.fromCharCode(...new Uint8Array(bytes.buffer)));
}
