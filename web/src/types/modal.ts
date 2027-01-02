/** What the server says about the GPUs at Modal. All times are in seconds. */

export type ModalProblem = "login" | "offline" | "failed" | "late" | "unfit";

export type ModalPhase = "asleep" | "waking" | "awake";

export type ModalSetupStep = "sign_in" | "publish" | "key" | "remove";

export type ModalSetup = {
  action: "publish" | "remove";
  step: ModalSetupStep | "";
  started_at: number;
  /** Null as long as it goes on. */
  finished_at: number | null;
  problem: ModalProblem | null;
  message: string;
};

export type ModalAccount = {
  name: string;
  enabled: boolean;
  has_login: boolean;
  /** What the account is called at Modal, once that's known. */
  workspace: string | null;
  /** The program is there. */
  is_ready: boolean;
  /** It's published again as soon as it's needed. */
  is_outdated: boolean;
  /** Dollars, from the first of a month to the last. */
  limit: number;
  spent: number;
  spent_today: number;
  /** What it can still pay for today. */
  seconds_left_today: number;
  /** When Modal has told what was spent. Null if it's Frigate's own count. */
  checked_at: number | null;
  /** Dollars that Modal wants to have beyond its credit. */
  billed: number;
  /** Why others do its work for a while. */
  problem: ModalProblem | null;
  setup: ModalSetup | null;
};

export type ModalBatch = {
  started_at: number;
  finished_at: number;
  recordings: number;
  pictures: number;
  found: number;
  /** Smooth copies of clips. Batches from before don't have it. */
  clips?: number;
  /** Those who were described, so that they can be recognized. */
  people?: number;
  /** That didn't work, while everything else did. */
  are_people_missing?: boolean;
  /** Vehicles on whose plates it has looked. */
  plates?: number;
  are_plates_missing?: boolean;
  /** Visits after which it has looked for packages. */
  packages?: number;
  are_packages_missing?: boolean;
  /** Saved pictures that words can find since then. */
  thumbnails?: number;
  are_thumbnails_missing?: boolean;
  dollars: number;
  problem: ModalProblem | null;
  /** The name of who has paid. Batches from before don't have it. */
  account?: string;
};

/** What a small machine without a GPU does, and what came out of it today. */
export type ModalListening = {
  enabled: boolean;
  phase: ModalPhase;
  /** How many it has listened to, and how much it has recognized in them. */
  recordings: number;
  sounds: number;
  /** Dollars. They are part of what the accounts tell. */
  spent: number;
  problem: ModalProblem | null;
  paused_until: number | null;
};

export type ModalState = {
  enabled: boolean;
  /** Local mode is on. */
  is_blocked: boolean;
  /** The file with the costs is damaged. */
  is_count_lost: boolean;
  phase: ModalPhase;
  /** Who pays for the GPU that is, or was, awake. */
  account: string | null;
  gpu: string;
  is_watched: boolean;
  /** Something moves, but the money for when nobody watches is used up for now. */
  is_saving: boolean;
  price_per_hour: number;
  /** When there's new credit. */
  renews_at: number;
  /** Dollars that all accounts together may cost on one day, and have cost today. */
  daily_limit: number | null;
  spent_today: number;
  /** What today is enough for, with what is used already. */
  seconds_today: number;
  /** Seconds between batches, as the credit allows it. */
  batch_pause: number;
  problem: ModalProblem | null;
  paused_until: number | null;
  live: {
    rate: number;
    answers: number;
    misses: number;
    /** Milliseconds on the GPU, and from asking to the answer. */
    work_time: number | null;
    answer_time: number | null;
  } | null;
  accounts: ModalAccount[];
  /** The batch that is going on. */
  batch: ModalBatch | null;
  is_batch_wanted: boolean;
  next_batch: number | null;
  /** The last ones, from the newest on. */
  batches: ModalBatch[];
  listening: ModalListening;
};

/** A copy of an export with 60 pictures per second. */
export type SmoothCopy = {
  status: "waiting" | "failed";
  problem: "too_long" | "unusable" | "failed" | null;
  /** From 0 to 1, while it's being made. */
  progress: number | null;
};

export type SmoothCopies = {
  /** Whether an account at Modal is set up for it. */
  available: boolean;
  /** By the ids of the exports. Those with a finished copy aren't there. */
  clips: Record<string, SmoothCopy>;
};
