/** How what was read travels to the server, see frigate/plates/answers.py. */
import type { PlateLook } from "./protocol";

export type PackedPlate = {
  looks: { shares: string; width: number }[];
  /** The plate where it's the widest. */
  picture: string | null;
};

/** The server doesn't take larger ones. In bytes. */
const MAX_PICTURE = 24 * 1024;

function toBase64(bytes: Uint8Array): string {
  return btoa(String.fromCharCode(...bytes));
}

export function pack(looks: PlateLook[]): PackedPlate {
  const [widest] = looks
    .filter(({ picture }) => picture.length <= MAX_PICTURE)
    .sort((a, b) => b.width - a.width);

  return {
    looks: looks.map(({ shares, width }) => ({
      shares: toBase64(shares),
      width: Math.round(width * 10) / 10,
    })),
    picture: widest ? toBase64(widest.picture) : null,
  };
}
