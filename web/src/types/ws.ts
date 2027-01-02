import { SavedPath } from "@/lib/browser-detection/identify";
import { Unusual } from "@/lib/unusual";
import { ReviewSegment } from "./review";

type FrigateObjectState = {
  id: string;
  camera: string;
  frame_time: number;
  snapshot_time: number;
  label: string;
  /** With how sure that is. */
  sub_label: [string, number | null] | null;
  recognized_license_plate?: [string, number] | null;
  top_score: number;
  false_positive: boolean;
  start_time: number;
  end_time: number | null;
  score: number;
  box: [number, number, number, number];
  area: number;
  ratio: number;
  region: [number, number, number, number];
  current_zones: string[];
  entered_zones: string[];
  thumbnail: string | null;
  has_snapshot: boolean;
  has_clip: boolean;
  stationary: boolean;
  motionless_count: number;
  position_changes: number;
  attributes: {
    [key: string]: number;
  };
  /** Where it stood when, as shares of the picture's width and height. */
  path_data?: SavedPath;
  /** What it was at most so far, null as long as it doesn't matter. */
  max_severity?: "alert" | "detection" | null;
  /** What stood out so far, null if nothing did. */
  unusual?: Unusual | null;
};

export interface FrigateReview {
  type: "new" | "update" | "end" | "genai";
  before: ReviewSegment;
  after: ReviewSegment;
}

export interface FrigateEvent {
  type: "new" | "update" | "end";
  before: FrigateObjectState;
  after: FrigateObjectState;
}

export type ObjectType = {
  id: string;
  label: string;
  stationary: boolean;
  area: number;
  ratio: number;
  score: number;
  /** In pixels of the camera's detect resolution, only in the first state. */
  box?: [number, number, number, number];
  /** Only in the first state, too. */
  start_time?: number;
  severity?: "alert" | "detection" | null;
  sub_label: string;
  /** What its license plate says, if that's certain. */
  plate?: string | null;
  /** Null or missing if nothing stands out. */
  unusual?: Unusual | null;
};

export type AudioDetection = {
  id: string;
  label: string;
  score: number;
};

export interface FrigateCameraState {
  config: {
    enabled: boolean;
    detect: boolean;
    snapshots: boolean;
    record: boolean;
    audio: boolean;
    audio_transcription: boolean;
    notifications: boolean;
    notifications_suspended: number;
    autotracking: boolean;
    alerts: boolean;
    detections: boolean;
    object_descriptions: boolean;
    review_descriptions: boolean;
  };
  motion: boolean;
  objects: ObjectType[];
  audio_detections: AudioDetection[];
}

/** What can be heard at a camera, by the names of the sounds. */
export type CameraSounds = {
  [label: string]: { id: string; score: number; last_detection: number };
};

export type FrigateSounds = { [camera: string]: CameraSounds };

export type ModelState =
  | "not_downloaded"
  | "downloading"
  | "downloaded"
  | "error"
  | "training"
  | "complete"
  | "failed";

export type EmbeddingsReindexProgressType = {
  thumbnails: number;
  descriptions: number;
  processed_objects: number;
  total_objects: number;
  time_remaining: number;
  status: string;
};

export type ToggleableSetting = "ON" | "OFF";

export type TrackedObjectUpdateType =
  "description" | "lpr" | "transcription" | "face";

export type TrackedObjectUpdateReturnType = {
  type: TrackedObjectUpdateType;
  id: string;
  camera: string;
  description?: string;
  name?: string;
  plate?: string;
  score?: number;
  timestamp?: number;
  text?: string;
} | null;

export type TriggerStatus = {
  name: string;
  camera: string;
  event_id: string;
  type: string;
  score: number;
};

export type MediaSyncStats = {
  files_checked: number;
  orphans_found: number;
  orphans_deleted: number;
  bytes_reclaimed: number;
  aborted: boolean;
  error: string | null;
};

export type MediaSyncTotals = {
  files_checked: number;
  orphans_found: number;
  orphans_deleted: number;
  bytes_reclaimed: number;
};

export type MediaSyncResults = {
  [mediaType: string]: MediaSyncStats | MediaSyncTotals;
  totals: MediaSyncTotals;
};

export type Job<TResults = unknown> = {
  id: string;
  job_type: string;
  status: string;
  results?: TResults;
  start_time?: number;
  end_time?: number;
  error_message?: string;
  dry_run?: boolean;
};
