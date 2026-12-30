import useSWR from "swr";

export type HistoryJob = {
  id: string;
  status: "queued" | "running" | "success" | "failed" | "cancelled";
  source_camera: string;
  target_camera: string;
  /** From 0 to 1. */
  progress: number;
  skipped: number;
  error_message: string | null;
};

export type HistoryPlan = {
  recordings: number;
  /** In MiB. */
  size: number;
  start: number | null;
  end: number | null;
  objects: number;
  reviews: number;
  exports: number;
  /** Seconds of video that stay, as the new camera has recorded as well. */
  staying: number;
  unreachable: number;
  /** What the new camera keeps for fewer days: [there, here] */
  shorter: Partial<Record<KeptThing, [number, number]>>;
  is_recording: boolean;
};

export type KeptThing =
  "continuous" | "motion" | "alerts" | "detections" | "snapshots";

type CameraHistory = {
  /** Also cameras that aren't in the config any more. */
  cameras: { name: string; in_config: boolean }[];
  job: HistoryJob | null;
};

export const isMoving = (job?: HistoryJob | null) =>
  job?.status === "queued" || job?.status === "running";

export function useCameraHistory() {
  return useSWR<CameraHistory>("camera_history", {
    refreshInterval: (history) => (isMoving(history?.job) ? 1000 : 0),
  });
}
