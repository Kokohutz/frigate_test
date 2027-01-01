/** Tries out for real whether a block works, before it's saved. */
import axios from "axios";
import { CantDetect, lookAt } from "@/lib/browser-detection/still";
import type { Area } from "@/lib/paths/hits";
import type { Way } from "@/lib/paths/way";
import { getDailySize, MIB_PER_GB } from "@/lib/storageLimit";
import type { CameraConfig } from "@/types/frigateConfig";
import type { Channel, MessageRule, TestAnswer } from "@/types/messages";
import type { CameraStorage, FrigateStats } from "@/types/stats";
import { findPlace, judgeIgnored, judgeZone, type Verdict } from "./areas";
import type { BlockKind } from "./blocks";
import type { AreaCard, Card, LastDay, Scope } from "./cards";
import type { Settings } from "./changes";

/** What to offer when a block doesn't work. */
export type Fix =
  | { kind: "days"; days: number }
  | { kind: "people" }
  /** Somewhere in the picture, the area would be right. */
  | { kind: "place"; area: Area }
  /** One of several ways doesn't work. */
  | { kind: "channel"; without: Channel }
  | { kind: "page"; page: "whoDetects" | "messages" };

export type Finding =
  | {
      kind: "seen";
      label: string;
      pictures: number;
      of: number;
      camera: string;
    }
  | { kind: "seenBefore"; count: number }
  | { kind: "nobodyYet" }
  | { kind: "serverLooks" }
  | { kind: "noPicture"; camera: string }
  | { kind: "nobodyLooks" }
  | { kind: "area"; verdict: Verdict }
  | {
      kind: "recorded";
      /** How long it took until there was a file, in seconds. */
      seconds: number | null;
      /** MiB for all these days, if that's known. */
      size: number | null;
      /** For how many days the disk or the limit has room. */
      room: number | null;
    }
  | { kind: "clipsOnly" }
  | { kind: "noRecording"; camera: string }
  | { kind: "noStream"; camera: string }
  | { kind: "tooBig"; days: number; size: number; space: number; room: number }
  /** Not even one day fits. */
  | { kind: "tooFull"; size: number; space: number }
  | {
      kind: "sound";
      cameras: string[];
      silent: string[];
      /** When somebody listens: only live, if nothing is recorded. */
      listeners: "devices" | "modal" | "live";
    }
  | { kind: "noSound" }
  /** There's sound, but not in the video that's recorded. */
  | { kind: "soundElsewhere"; camera: string }
  | { kind: "nothingToTell" }
  | { kind: "arrived"; channels: Channel[] }
  | { kind: "sent"; channels: Channel[] }
  | { kind: "notSent"; channel: Channel; answer: TestAnswer }
  | { kind: "notArrived" }
  | { kind: "error"; message: string };

export type Outcome = {
  state: "good" | "bad" | "ask";
  finding: Finding;
  fix?: Fix;
  /** Whether somebody may want it all the same. */
  canSave?: boolean;
};

/** What each kind does one after the other, for the text next to the bar. */
export const STEPS = {
  people: ["pictures", "looks", "lastDay"],
  cars: ["pictures", "looks", "lastDay"],
  animals: ["pictures", "looks", "lastDay"],
  sounds: ["streams"],
  known: [],
  zone: ["ways", "compare"],
  ignore: ["ways", "compare"],
  record: ["start", "file", "space"],
  message: ["send"],
} as const satisfies Record<BlockKind, readonly string[]>;

export type Step = (typeof STEPS)[BlockKind][number];

export type Trial = {
  settings: Settings;
  scope: Scope;
  /** The cameras that it's about. */
  cameras: CameraConfig[];
  lastDay: LastDay | undefined;
  loadWays: () => Promise<Way[]>;
  signal: AbortSignal;
  /** @param share How much of this step is done */
  onStep: (step: Step, share: number, detail?: string) => void;
};

const LOOKS = 10;
const MIN_SCORE = 0.5;
/** Live pictures have to differ. */
const LOOK_PAUSE = 200;

/** A step that's over too soon can't be seen, in milliseconds. */
const SHORTEST_STEP = 350;

/** In seconds. A segment of a recording takes 10 of them. */
const RECORD_LIMIT = 75;
const RECORD_USUAL = 25;
const ASK_INTERVAL = 1500;
/** A file this young shows that a camera is recording already. */
const RECENT = 90;
/** Whoever only changes the number of days doesn't have to wait for a file again. */
const RATE_AGE = 10 * 60;

/** What the last trials measured, by camera. */
const lastRates = new Map<
  string,
  { rate: number; seconds: number; at: number }
>();

/** How much Frigate keeps free, as it deletes the oldest hours below that. */
const HOURS_KEPT_FREE = 1;

export function wait(milliseconds: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(() => {
      signal.removeEventListener("abort", stop);
      resolve();
    }, milliseconds);
    const stop = () => {
      window.clearTimeout(timer);
      reject(signal.reason);
    };

    if (signal.aborted) {
      stop();
    } else {
      signal.addEventListener("abort", stop, { once: true });
    }
  });
}

export async function tryCard(card: Card, trial: Trial): Promise<Outcome> {
  switch (card.kind) {
    case "zone":
    case "ignore":
      return tryArea(card, trial);
    case "record":
      return tryRecord(card.days, trial);
    case "sounds":
      return trySounds(trial);
    case "message":
      return tryMessage(card.rule, trial);
    default:
      return tryLook(card.labels, trial);
  }
}

async function getStats(signal: AbortSignal): Promise<FrigateStats> {
  return (await axios.get<FrigateStats>("stats", { signal })).data;
}

/** Look at live pictures, the same way as it's done once the block is in place. */
async function tryLook(
  labels: string[],
  { settings, cameras, lastDay, signal, onStep }: Trial,
): Promise<Outcome> {
  onStep("pictures", 0);
  const stats = await getStats(signal);
  const online = cameras.filter(
    ({ name }) => (stats.cameras[name]?.camera_fps ?? 0) > 0,
  );

  if (online.length === 0) {
    return {
      state: "bad",
      finding: { kind: "noPicture", camera: cameras[0]?.name ?? "" },
      canSave: true,
    };
  }

  const found = new Map<string, { label: string; pictures: number }>();
  let canDetect = true;

  try {
    for (let i = 0; i < LOOKS; i++) {
      const { name } = online[i % online.length];
      onStep("looks", i / LOOKS, `${i + 1}/${LOOKS}`);
      const { data } = await axios.get<Blob>(`${name}/latest.webp`, {
        params: { cache: Date.now() },
        responseType: "blob",
        signal,
      });
      const detections = await lookAt(data, MIN_SCORE, signal);
      const label = labels.find((label) =>
        detections.some((detection) => detection.label === label),
      );

      if (label) {
        const before = found.get(name)?.pictures ?? 0;
        found.set(name, { label, pictures: before + 1 });
      }

      await wait(LOOK_PAUSE, signal);
    }
  } catch (error) {
    if (!(error instanceof CantDetect)) {
      throw error;
    }

    canDetect = false;
  }

  onStep("lastDay", 0.5);
  await wait(SHORTEST_STEP, signal);

  const [seen] = [...found].sort(([, a], [, b]) => b.pictures - a.pictures);

  if (seen) {
    const [camera, { label, pictures }] = seen;
    return {
      state: "good",
      finding: {
        kind: "seen",
        label,
        camera,
        pictures,
        of: Math.ceil(LOOKS / online.length),
      },
    };
  }

  const count = countLastDay(lastDay, cameras, labels);

  if (count > 0) {
    return { state: "good", finding: { kind: "seenBefore", count } };
  }

  if (canDetect) {
    return { state: "good", finding: { kind: "nobodyYet" } };
  }

  const { browser_detection, modal } = settings.config;
  return browser_detection?.on_server || modal?.enabled
    ? { state: "good", finding: { kind: "serverLooks" } }
    : {
        state: "bad",
        finding: { kind: "nobodyLooks" },
        fix: { kind: "page", page: "whoDetects" },
        canSave: true,
      };
}

export function countLastDay(
  lastDay: LastDay | undefined,
  cameras: CameraConfig[],
  labels: string[],
): number {
  return cameras.reduce(
    (sum, { name }) =>
      labels.reduce(
        (sum, label) => sum + (lastDay?.[name]?.objects[label] ?? 0),
        sum,
      ),
    0,
  );
}

async function tryArea(card: AreaCard, trial: Trial): Promise<Outcome> {
  const { cameras, lastDay, loadWays, signal, onStep } = trial;
  onStep("ways", 0.3);
  const [ways] = await Promise.all([loadWays(), wait(SHORTEST_STEP, signal)]);
  onStep("compare", 0.5);
  await wait(SHORTEST_STEP, signal);
  const [{ name, detect }] = cameras;
  const movement = lastDay?.[name]?.movement ?? {};
  const outcome = judgeArea(card, ways, movement);

  if (outcome.state === "good") {
    return outcome;
  }

  const area = findPlace(
    card.kind,
    ways,
    movement,
    detect.width / detect.height,
  );
  return judgeArea({ ...card, area }, ways, movement).state === "good"
    ? { ...outcome, fix: { kind: "place", area } }
    : outcome;
}

/** The same without steps, for an area that's being moved. */
export function judgeArea(
  { kind, area }: Pick<AreaCard, "kind" | "area">,
  ways: Way[],
  movement: Record<string, number>,
): Outcome {
  const verdict =
    kind === "zone"
      ? judgeZone(area, ways)
      : judgeIgnored(area, ways, movement);
  return {
    state: verdict.isGood ? "good" : "bad",
    finding: { kind: "area", verdict },
    canSave: true,
  };
}

type RecordedFile = {
  start_time: number;
  duration: number;
  /** In MiB. */
  segment_size: number;
};

/** Record until there's a file, and check whether there's room for that many days. */
async function tryRecord(
  days: number,
  { settings, cameras, signal, onStep }: Trial,
): Promise<Outcome> {
  const startedAt = Date.now() / 1000;
  const trials: string[] = [];
  /** MiB per hour by camera. */
  const rates: Record<string, number> = {};
  let seconds: number | null = null;

  onStep("start", 0.5);

  try {
    await Promise.all(
      cameras.map(async ({ name, record }) => {
        const isRecording = record.enabled && !!record.continuous?.days;
        const last = lastRates.get(name);
        let after = startedAt;

        if (!isRecording && last && last.at > startedAt - RATE_AGE) {
          rates[name] = last.rate;
          seconds = Math.max(seconds ?? 0, last.seconds);
          return;
        }

        if (isRecording) {
          after -= RECENT;
        } else {
          trials.push(name);
          const { data } = await axios.post<{ success: boolean }>(
            `builder/record_trial/${name}`,
            { days: Math.max(1, days) },
            { signal },
          );

          if (!data.success) {
            throw new Trouble({ kind: "noStream", camera: name });
          }
        }

        const file = await waitForFile(name, after, signal, (share) =>
          onStep("file", share),
        );

        const taken = Math.round(Date.now() / 1000 - startedAt);

        if (!isRecording) {
          seconds = Math.max(seconds ?? 0, taken);
        }

        if (file.duration > 0 && file.segment_size > 0) {
          rates[name] = (file.segment_size / file.duration) * 3600;

          if (!isRecording) {
            lastRates.set(name, {
              rate: rates[name],
              seconds: taken,
              at: Date.now() / 1000,
            });
          }
        }
      }),
    );

    if (days === 0) {
      return { state: "good", finding: { kind: "clipsOnly" } };
    }

    onStep("space", 0.5);
    const [stats, storage] = await Promise.all([
      getStats(signal),
      getStorage(signal),
      wait(SHORTEST_STEP, signal),
    ]);
    const space = calculateSpace(settings, cameras, rates, stats, storage);
    const size = space.perDay > 0 ? space.perDay * days : null;

    if (size !== null && space.room !== null && space.room < days) {
      if (space.room < 1) {
        return {
          state: "bad",
          finding: { kind: "tooFull", size: space.perDay, space: space.space },
          fix: { kind: "days", days: 0 },
          canSave: true,
        };
      }

      return {
        state: "bad",
        finding: {
          kind: "tooBig",
          days,
          size,
          space: space.space,
          room: space.room,
        },
        fix: { kind: "days", days: space.room },
        canSave: true,
      };
    }

    return {
      state: "good",
      finding: { kind: "recorded", seconds, size, room: space.room },
    };
  } catch (error) {
    if (error instanceof Trouble) {
      return { state: "bad", finding: error.finding };
    }

    throw error;
  }
}

/** End the trials of cameras. What was saved meanwhile stays. */
export function endRecordTrials(cameras: CameraConfig[]): void {
  for (const { name } of cameras) {
    // otherwise, the server does it by itself a moment later
    axios.delete(`builder/record_trial/${name}`).catch(() => undefined);
  }
}

class Trouble extends Error {
  constructor(readonly finding: Finding) {
    super(finding.kind);
  }
}

async function waitForFile(
  camera: string,
  after: number,
  signal: AbortSignal,
  onProgress: (share: number) => void,
): Promise<RecordedFile> {
  const startedAt = Date.now();

  for (;;) {
    const { data } = await axios.get<RecordedFile[]>(`${camera}/recordings`, {
      params: { after },
      signal,
    });
    const file = data.filter(({ start_time }) => start_time >= after).at(-1);

    if (file) {
      return file;
    }

    const seconds = (Date.now() - startedAt) / 1000;

    if (seconds > RECORD_LIMIT) {
      throw new Trouble({ kind: "noRecording", camera });
    }

    // it goes on, but slower and slower
    onProgress(1 - Math.exp((-1.6 * seconds) / RECORD_USUAL));
    await wait(ASK_INTERVAL, signal);
  }
}

async function getStorage(signal: AbortSignal): Promise<CameraStorage> {
  const { data } = await axios.get<CameraStorage>("recordings/storage", {
    signal,
  });
  return data;
}

type Space = {
  /** MiB that the cameras would record in a day. */
  perDay: number;
  /** MiB that there are for them. */
  space: number;
  /** For how many days that's enough, null if that isn't known. */
  room: number | null;
};

/** Calculate how many days would fit, next to what all others record. */
export function calculateSpace(
  { config, cameras: all }: Pick<Settings, "config" | "cameras">,
  cameras: CameraConfig[],
  measured: Record<string, number>,
  stats: Pick<FrigateStats, "service">,
  storage: CameraStorage,
): Space {
  const names = cameras.map(({ name }) => name);
  const rateOf = (name: string) =>
    storage[name]?.bandwidth || measured[name] || 0;
  const perDay = getDailySize(
    Object.fromEntries(
      names.map((name) => [
        name,
        { bandwidth: rateOf(name), usage: 0, usage_percent: 0 },
      ]),
    ),
  );
  const disk = stats.service.storage["/media/frigate/recordings"];

  if (!disk || perDay === 0) {
    return { perDay, space: 0, room: null };
  }

  const used = Object.values(storage).reduce(
    (sum, { usage }) => sum + (usage || 0),
    0,
  );
  const allRates = all.reduce((sum, { name }) => sum + rateOf(name), 0);
  const others = all
    .filter(({ name, record }) => !names.includes(name) && record.enabled)
    .reduce(
      (sum, { name, record }) =>
        sum + rateOf(name) * 24 * (record.continuous?.days ?? 0),
      0,
    );
  const limit = config.record.max_gb
    ? config.record.max_gb * MIB_PER_GB
    : Infinity;
  const space = Math.max(
    0,
    Math.min(limit, used + disk.free - allRates * HOURS_KEPT_FREE) - others,
  );

  return { perDay, space, room: Math.floor(space / perDay) };
}

type Probe = {
  return_code: number;
  stdout: { streams?: { codec_type?: string }[] } | "";
};

/** Find out which cameras send sound at all, and with the video that counts. */
async function trySounds({
  settings,
  cameras,
  signal,
  onStep,
}: Trial): Promise<Outcome> {
  const { modal, local_mode } = settings.config;
  const loud = new Set<string>();
  const elsewhere = new Set<string>();
  let done = 0;
  onStep("streams", 0.1);

  await Promise.all([
    wait(SHORTEST_STEP, signal),
    ...cameras.map(async ({ name, ffmpeg, record }) => {
      const { data } = await axios.get<Probe[]>("ffprobe", {
        params: { paths: `camera:${name}` },
        signal,
      });
      const hasSound = data.map(
        ({ stdout }) =>
          !!stdout &&
          !!stdout.streams?.some(({ codec_type }) => codec_type === "audio"),
      );
      const isRecorded = ffmpeg.inputs.some(
        ({ roles }, i) => roles.includes("record") && hasSound[i],
      );

      if (record.enabled ? isRecorded : hasSound.includes(true)) {
        loud.add(name);
      } else if (hasSound.includes(true)) {
        elsewhere.add(name);
      }

      done++;
      onStep("streams", done / cameras.length);
    }),
  ]);

  const heard = cameras.filter(({ name }) => loud.has(name));

  if (heard.length > 0) {
    return {
      state: "good",
      finding: {
        kind: "sound",
        cameras: heard.map(({ name }) => name),
        silent: cameras
          .map(({ name }) => name)
          .filter((name) => !loud.has(name)),
        listeners: !heard.some(({ record }) => record.enabled)
          ? "live"
          : modal?.enabled && modal.sounds && !local_mode
            ? "modal"
            : "devices",
      },
    };
  }

  const [camera] = elsewhere;
  return {
    state: "bad",
    finding: camera ? { kind: "soundElsewhere", camera } : { kind: "noSound" },
  };
}

/** Only who should get a message can tell whether it has arrived. */
async function tryMessage(
  { channels, sounds }: MessageRule,
  { cameras, signal, onStep }: Trial,
): Promise<Outcome> {
  if (
    sounds.length === 0 &&
    !cameras.some(({ objects }) => objects.track.length > 0)
  ) {
    return {
      state: "bad",
      finding: { kind: "nothingToTell" },
      fix: { kind: "people" },
    };
  }

  for (const [i, channel] of channels.entries()) {
    onStep("send", (i + 0.4) / channels.length);
    const [{ data }] = await Promise.all([
      axios.post<TestAnswer>(
        "messages/test",
        { channel, settings: {}, camera: cameras[0].name },
        { signal },
      ),
      wait(SHORTEST_STEP, signal),
    ]);

    if (!data.success) {
      return {
        state: "bad",
        finding: { kind: "notSent", channel, answer: data },
        fix:
          channels.length > 1
            ? { kind: "channel", without: channel }
            : { kind: "page", page: "messages" },
      };
    }
  }

  return { state: "ask", finding: { kind: "sent", channels } };
}
