/** How descriptions of people travel to the server, see frigate/api/people.py. */
import { rounded } from "../browser-detection/boxes";
import type { Description } from "./protocol";

export type PackedDescription = {
  box?: number[];
  clothes?: string;
  face?: { numbers: string; width: number; detail: number; box: number[] };
};

/** All devices with a browser store numbers in the same order. */
function toBase64({ buffer }: Float32Array): string {
  return btoa(String.fromCharCode(...new Uint8Array(buffer as ArrayBuffer)));
}

export function pack({ box, clothes, face }: Description): PackedDescription {
  return {
    box: box.map(rounded),
    ...(clothes && { clothes: toBase64(clothes) }),
    ...(face && {
      face: {
        numbers: toBase64(face.numbers),
        width: Math.round(face.width * 10) / 10,
        detail: Math.round(face.detail * 1000) / 1000,
        box: face.box.map(rounded),
      },
    }),
  };
}
