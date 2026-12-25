/**
 * What takes the server's CPU time, and what would save some of it, see
 * frigate/tune_up. All costs are in percent of one core.
 */

/** What each of the ways to save needs to be explained. */
type SavingParams = {
  saver: Record<string, never>;
  rest: { delay: number };
  delay: { interval: number; delay: number; new_delay: number };
  keyframes: { interval: number; fps: number };
  stream: {
    /** What detection gets, 0 while that isn't known. */
    width: number;
    height: number;
    /** What it works with. */
    detect_width: number;
    detect_height: number;
    has_looked: boolean;
    /** What there is instead, if somebody has looked for it. */
    new_width?: number;
    new_height?: number;
  };
  detect_fps: { fps: number; new_fps: number };
  camera_fps: { fps: number; new_fps: number; is_recorded: boolean };
  model: Record<string, never>;
};

export type SavingKind = keyof SavingParams;

type OfEachKind<T> = {
  [K in SavingKind]: { id: string; kind: K; params: SavingParams[K] } & T;
}[SavingKind];

/** Something that would save CPU time. */
export type Saving = OfEachKind<{
  /** Null if it's for all of them. */
  camera: string | null;
  /** An estimate. */
  saves: number;
  /** Whether Frigate can do it by itself. */
  can_apply: boolean;
  needs_restart: boolean;
  is_hidden: boolean;
}>;

/** Something that somebody has already changed to save CPU time. */
export type SavingDone = OfEachKind<{
  camera: string;
  changed_at: number;
  needs_restart: boolean;
  /** Whether that restart is still to come. */
  is_pending: boolean;
  /** All that the camera takes, null while that isn't known yet. */
  cost_before: number;
  cost_now: number | null;
}>;

export type CameraCosts = {
  /** Getting pictures out of the video. */
  video: number;
  /** Finding objects in them. */
  look: number;
  /** Noticing motion, and following objects. */
  follow: number;
  /** Share of the last minutes, null if the camera isn't meant to rest. */
  rested_pct: number | null;
  /** The video, null while that isn't known. */
  width: number | null;
  height: number | null;
  fps: number | null;
};

export type ServerLoad = {
  cores: number;
  /** How many of them Frigate may use at once. */
  limit: number;
  /** Share of the time that it had to wait because of that. */
  held_back: number;
  total: number;
  frigate: number;
  /** Share of the time in which it got less than it needs. */
  short_pct: number;
  /** What isn't done for a single camera. */
  parts: Record<string, number>;
};

export type TuneUp = {
  updated_at: number | null;
  /** How long the time is that all of this is about. */
  minutes: number;
  /** Null right after a start. */
  server: ServerLoad | null;
  cameras: Record<string, CameraCosts>;
  /** What saves most comes first. */
  advice: Saving[];
  /** The latest comes first. */
  changes: SavingDone[];
};
