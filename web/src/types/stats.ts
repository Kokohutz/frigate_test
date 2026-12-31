export interface FrigateStats {
  cameras: { [camera_name: string]: CameraStats };
  cpu_usages: { [pid: string]: CpuStats };
  detectors: { [detectorKey: string]: DetectorStats };
  embeddings?: EmbeddingsStats;
  gpu_usages?: { [gpuKey: string]: GpuStats };
  npu_usages?: { [npuKey: string]: NpuStats };
  processes: { [processKey: string]: ExtraProcessStats };
  service: ServiceStats;
  camera_fps: number;
  process_fps: number;
  skipped_fps: number;
  detection_fps: number;
  /** What devices that show the UI do instead of the server. */
  device_detection_fps?: number;
}

/** What keeps a camera from ever resting. */
export type RestObstacle =
  | "replay"
  | "autotracking"
  | "hardware"
  | "arguments"
  | "decoder"
  | "keyframes";

/** How a camera saves decoding while nothing moves. */
export type RestStats = {
  obstacle: RestObstacle | null;
  /** In spite of the obstacle, it rests while a device shows it live. */
  only_watched?: boolean;
  resting: boolean;
  /** Share of the last minutes. */
  rested_pct: number;
  /** Seconds between two complete pictures, 0 while that isn't known. */
  keyframe_interval: number;
  /** Percent of a core that capturing takes, 0 while that isn't known. */
  awake_cpu: number;
  resting_cpu: number;
};

export type CameraStats = {
  audio_dBFPS: number;
  audio_rms: number;
  camera_fps: number;
  capture_pid: number;
  detection_enabled: number;
  detection_fps: number;
  detection_work?: number | null;
  detection_work_saved?: number | null;
  ffmpeg_pid: number;
  pid: number;
  process_fps: number;
  /** Null if the camera isn't meant to rest. */
  rest?: RestStats | null;
  skipped_fps: number;
  skipped_pct: number;
  connection_quality: "excellent" | "fair" | "poor" | "unusable";
  expected_fps: number;
  reconnects_last_hour: number;
  stalls_last_hour: number;
  ffmpeg_cpu?: string;
  capture_cpu?: string;
  detect_cpu?: string;
};

export type HelpingDeviceStatus =
  "measuring" | "ready" | "watching" | "slow" | "doubted" | "lost";

/** A phone or computer that shows the UI and looks at pictures for the server. */
export type HelpingDevice = {
  id: number;
  /** Tells which page it is, see serverLink. */
  page: string;
  user: string;
  /** It's a GPU at Modal, and nobody's browser. */
  is_rented: boolean;
  /** The cameras that it shows live, and where it tells everything that it follows. */
  tracks: string[];
  kind: "gpu" | "cpu";
  vendor: string | null;
  browser: string;
  system: string;
  connected_at: number;
  status: HelpingDeviceStatus;
  /** Pictures per second, and how many so far. */
  rate: number;
  answers: number;
  misses: number;
  /** Milliseconds for a picture, and from asking to the answer. */
  work_time: number | null;
  answer_time: number | null;
};

/** How a camera is watched. All costs are in percent of a CPU core. */
export type CameraWatching = {
  /** By a device, or by the server, which can rest or looks at every picture. */
  state: "off" | "followed" | "resting" | "awake";
  /** The device that follows what moves. */
  device: number | null;
  /** Seconds between two looks of the server while it doesn't look at every picture. */
  interval: number | null;
  /** Why the server looks at every picture. */
  reason: RestObstacle | "setting" | "viewer" | "movement" | null;
  /** On average in the last minute. */
  cost: number | null;
  /** What it takes to look at every picture. */
  awake_cost: number | null;
  saves: number | null;
};

/** Who looks at the pictures of the cameras. */
export type DetectionWorkers = {
  server_rate: number;
  /** How many the server has, null right after a start. */
  cores: number | null;
  cameras: Record<string, CameraWatching>;
  devices: HelpingDevice[];
};

/** Why something at Kaggle didn't work. */
export type KaggleProblem =
  | "login"
  | "offline"
  | "quota"
  | "unverified"
  | "refused"
  | "failed"
  | "unfit"
  | "late";

export type KaggleStep = "upload" | "wait" | "look" | "save";

/** What a large model at Kaggle does with recordings. All times are in seconds. */
export type KaggleState = {
  enabled: boolean;
  /** Everything is there that it takes. */
  is_ready: boolean;
  is_starting: boolean;
  is_stopping: boolean;
  next_start: number | null;
  run: {
    step: KaggleStep;
    started_at: number;
    recordings: number;
    pictures: number;
    /** Bytes that are uploaded already, and that may be uploaded. */
    size: number;
    max_size: number;
    /** What they are called at Kaggle. */
    dataset: string | null;
    script: string | null;
  } | null;
  /** How the last run went. */
  report: {
    finished_at: number;
    recordings: number;
    found: number;
    gpu_time: number;
    problem: KaggleProblem | null;
    /** What Kaggle has to say about it. */
    message: string;
    was_stopped: boolean;
  } | null;
  /** Datasets that couldn't be deleted yet. */
  leftovers: string[];
};

/** How far the second look at recordings has got. */
export type SecondLookProgress = {
  enabled: boolean;
  /** Whether devices that show the UI may help. */
  devices_enabled: boolean;
  /** How far it goes back. */
  days: number;
  /** Counts recordings with motion. */
  cameras: Record<string, { done: number; total: number }>;
  /** What is being looked at right now, by the page that does it. */
  active: {
    page: string;
    camera: string;
    start_time: number;
    end_time: number;
  }[];
  total_found: number;
  kaggle: KaggleState;
};

export type CpuStats = {
  cmdline: string;
  cpu: string;
  cpu_average: string;
  mem: string;
};

export type DetectorStats = {
  detection_start: number;
  inference_speed: number;
  pid: number;
  temperature?: number;
  cpu?: string;
  mem?: string;
};

export type EmbeddingsStats = {
  image_embedding_speed: number;
  face_embedding_speed: number;
  plate_recognition_speed: number;
  text_embedding_speed: number;
  face_recognition_speed?: number;
  yolov9_plate_detection_speed?: number;
  devices?: Record<string, string>;
};

export type ExtraProcessStats = {
  pid: number;
  cpu?: string;
  mem?: string;
};

export type GpuVendor = "intel" | "amd" | "nvidia" | "rockchip" | "rpi";

export type GpuStats = {
  vendor?: GpuVendor;
  gpu: string;
  mem: string;
  enc?: string;
  dec?: string;
  compute?: string;
  pstate?: string;
  temp?: number;
  clients?: { [pid: string]: string };
};

export type NpuStats = {
  npu: number;
  mem: string;
  temp?: number;
};

export type GpuInfo = "vainfo" | "nvinfo";

export type ServiceStats = {
  last_updated: number;
  storage: { [path: string]: StorageStats };
  uptime: number;
  latest_version: string;
  version: string;
  retention_unmet: boolean;
  /** Clips, previews and exports in MiB. Only counted if there's a storage limit. */
  other_files_size?: number | null;
  storage_limit_too_small?: boolean;
  /** Null if there is no MQTT broker. */
  mqtt_connected?: boolean | null;
};

export type StorageStats = {
  free: number;
  total: number;
  used: number;
  mount_type: string;
  min_shm?: number;
  shm_frame_count?: number;
};

export type StreamStorage = {
  usage: number;
  bandwidth: number | null;
};

export type CameraStorage = {
  [camera: string]: {
    bandwidth: number;
    usage: number;
    usage_percent: number;
    // absent for stream types with no segments on disk
    streams?: {
      main?: StreamStorage;
      sub?: StreamStorage;
    };
  };
};

export type ProblemSeverity = "error" | "warning" | "info";

export type PotentialProblem = {
  text: string;
  severity: ProblemSeverity;
  relevantLink?: string;
};

export type Vainfo = {
  return_code: number;
  stdout: string;
  stderr: string;
};

export type Nvinfo = {
  [key: string]: {
    name: string;
    driver: string;
    cuda_compute: string;
    vbios: string;
  };
};

export type Ffprobe = {
  return_code: number;
  stderr: string;
  stdout: {
    programs: string[];
    streams: {
      avg_frame_rate: string;
      codec_long_name: string;
      height?: number;
      width?: number;
    }[];
  };
};

export type KeyframeSeverity =
  "ok" | "warning" | "error" | "unknown" | "record_disabled";

export type KeyframeGapPattern = "fixed" | "variable";

export type KeyframeAnalysis = {
  severity: KeyframeSeverity;
  stream_index?: number;
  keyframe_count?: number;
  max_gap?: number | null;
  mean_gap?: number | null;
  min_gap?: number | null;
  pattern?: KeyframeGapPattern | null;
  duration_observed?: number | null;
  segment_time?: number;
  thresholds?: { warning: number; error: number };
};
