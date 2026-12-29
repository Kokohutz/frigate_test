import axios from "axios";
import {
  readSavedObject,
  type SavedObjectAnswer,
} from "@/lib/browser-detection/identify";
import { type Way, wayOf } from "@/lib/paths/way";

export const DAY = 24 * 3600;

/** How long an answer is good enough, in milliseconds. */
const FRESH = 300_000;

const cache = new Map<string, { time: number; ways: Promise<Way[]> }>();

/** Where everybody went on a camera in the last 24 hours. */
export function loadWays(camera: string): Promise<Way[]> {
  const known = cache.get(camera);

  if (known && Date.now() - known.time < FRESH) {
    return known.ways;
  }

  const before = Date.now() / 1000;
  const ways = axios
    .get<SavedObjectAnswer[]>(`${camera}/objects`, {
      params: { after: before - DAY, before },
    })
    .then(({ data }) => data.map(readSavedObject).map(wayOf));
  cache.set(camera, { time: Date.now(), ways });
  ways.catch(() => cache.delete(camera));
  return ways;
}
