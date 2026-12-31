/** How descriptions of people travel to the server, see frigate/api/people.py. */
import type { Description } from "./portrait";

export type PackedDescription = {
  clothes?: string;
  face?: { numbers: string; width: number };
};

/** All devices with a browser store numbers in the same order. */
function toBase64({ buffer }: Float32Array): string {
  return btoa(String.fromCharCode(...new Uint8Array(buffer as ArrayBuffer)));
}

export function pack({ clothes, face }: Description): PackedDescription {
  return {
    ...(clothes && { clothes: toBase64(clothes) }),
    ...(face && {
      face: {
        numbers: toBase64(face.numbers),
        width: Math.round(face.width * 10) / 10,
      },
    }),
  };
}
