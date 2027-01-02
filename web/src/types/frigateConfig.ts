import type { LibraryModelConfig } from "./modelLibrary";
import { IconName } from "@/components/icons/IconPicker";
import { TriggerAction, TriggerType } from "./trigger";
import { LivePlayerMode } from "./live";
import type { HomeAssistantConfig } from "./homeAssistant";
import type { Channel, MessagesConfig } from "./messages";

export interface UiConfig {
  timezone?: string;
  time_format?: "browser" | "12hour" | "24hour";
  dashboard: boolean;
  review: boolean;
  order: number;
  unit_system?: "metric" | "imperial";
}

export interface BirdseyeConfig {
  enabled: boolean;
  height: number;
  modes: BirdseyeMode[];
  quality: number;
  restream: boolean;
  width: number;
}

export type BirdseyeMode =
  "continuous" | "motion" | "all_objects" | "alerts" | "detections";

export interface FaceRecognitionConfig {
  enabled: boolean;
  device?: string | null;
  model_size: SearchModelSize;
  unknown_score: number;
  detection_threshold: number;
  recognition_threshold: number;
}

// a GenAI provider name is also accepted by the backend
export type SearchModel = "jinav1" | "jinav2" | (string & NonNullable<unknown>);
export type SearchModelSize = "small" | "large";

export type DetectResolutionSource = "config" | "probed" | "default";

export type LiveTranscodeQuality = {
  height: number;
  bitrate: number;
};

export type LiveTranscodeConfig = {
  enabled: boolean;
  source?: string | null;
  qualities: LiveTranscodeQuality[];
};

export interface CameraConfig {
  /** How far the recordings are behind live detection, once that was measured. */
  measured_shift?: {
    /** Milliseconds */
    offset: number;
    /** How many objects it was measured with. */
    objects: number;
    /** False if somebody has set the offset by hand. */
    is_used: boolean;
  };
  friendly_name: string;
  audio: {
    enabled: boolean;
    enabled_in_config: boolean;
    filters: string[] | null;
    listen: string[];
    max_not_heard: number;
    min_volume: number;
    num_threads: number;
  };
  /** Recognizing sounds on viewing devices and at Modal. */
  sounds?: {
    enabled: boolean;
    listen: string[];
  };
  /** Reading license plates on viewing devices and at Modal. */
  plates?: {
    enabled: boolean;
  };
  /** Noticing on viewing devices and at Modal what somebody has left or taken. */
  packages?: {
    enabled: boolean;
  };
  audio_transcription: {
    enabled: boolean;
    enabled_in_config: boolean;
    live_enabled: boolean;
  };
  best_image_timeout: number;
  birdseye: {
    enabled: boolean;
    modes: BirdseyeMode[];
    order: number;
  };
  detect: {
    annotation_offset: number;
    cpu_saver: {
      enabled: boolean;
      max_delay: number;
      rest: boolean;
      rest_while_watched: boolean;
    };
    enabled: boolean;
    fps: number;
    height: number;
    max_disappeared: number;
    min_initialized: number;
    scene: string;
    stationary: {
      interval: number;
      max_frames: {
        default: number | null;
        objects: Record<string, unknown>;
      };
      threshold: number;
    };
    width: number;
  };
  enabled: boolean;
  enabled_in_config: boolean;
  face_recognition: {
    enabled: boolean;
    min_area: number;
  };
  ffmpeg: {
    global_args: string[];
    hwaccel_args: string | string[];
    input_args: string;
    inputs: {
      global_args: string[];
      hwaccel_args: string | string[];
      input_args: string;
      path: string;
      roles: string[];
    }[];
    output_args: {
      detect: string[];
      record: string;
      record_sub: string | string[];
      rtmp: string;
    };
    retry_interval: number;
  };
  ffmpeg_cmds: {
    cmd: string;
    roles: string[];
  }[];
  detect_resolution_source?: DetectResolutionSource;
  live: {
    height: number;
    quality: number;
    streams: { [key: string]: string };
    transcode: LiveTranscodeConfig;
  };
  lpr: {
    enabled: boolean;
    expire_time: number;
    min_area: number;
    enhancement: number;
  };
  motion: {
    contour_area: number;
    delta_alpha: number;
    frame_alpha: number;
    frame_height: number;
    improve_contrast: boolean;
    lightning_threshold: number;
    skip_motion_threshold: number | null;
    mask: {
      [maskId: string]: {
        friendly_name?: string;
        enabled: boolean;
        enabled_in_config?: boolean;
        coordinates: string;
      };
    };
    mqtt_off_delay: number;
    threshold: number;
  };
  mqtt: {
    bounding_box: boolean;
    crop: boolean;
    enabled: boolean;
    height: number;
    quality: number;
    required_zones: string[];
    timestamp: boolean;
  };
  name: string;
  notifications: {
    enabled: boolean;
    email?: string;
    only_unusual: boolean;
    enabled_in_config: boolean;
  };
  objects: {
    filters: {
      [objectName: string]: {
        mask: {
          [maskId: string]: {
            friendly_name?: string;
            enabled: boolean;
            enabled_in_config?: boolean;
            coordinates: string;
          };
        };
        max_area: number;
        max_ratio: number;
        min_area: number;
        min_ratio: number;
        min_score: number;
        threshold: number;
      };
    };
    mask: {
      [maskId: string]: {
        friendly_name?: string;
        enabled: boolean;
        enabled_in_config?: boolean;
        coordinates: string;
      };
    };
    track: string[];
    genai: {
      enabled: boolean;
      enabled_in_config: boolean;
      prompt: string;
      object_prompts: { [key: string]: string };
      required_zones: string[];
      objects: string[];
    };
  };
  onvif: {
    autotracking: {
      calibrate_on_startup: boolean;
      enabled: boolean;
      enabled_in_config: boolean;
      movement_weights: string[];
      required_zones: string[];
      return_preset: string;
      timeout: number;
      track: string[];
      zoom_factor: number;
      zooming: string;
    };
    host: string;
    password: string | null;
    port: number;
    user: string | null;
    tls_insecure: boolean;
  };
  record: {
    enabled: boolean;
    enabled_in_config: boolean;
    alerts: {
      post_capture: number;
      pre_capture: number;
      retain: {
        days: number;
        mode: string;
      };
    };
    detections: {
      post_capture: number;
      pre_capture: number;
      retain: {
        days: number;
        mode: string;
      };
    };
    expire_interval: number;
    export: {
      timelapse_args: string;
    };
    preview: {
      quality: string;
    };
    retain: {
      days: number;
      mode: string;
    };
    continuous?: {
      days: number;
    };
    motion?: {
      days: number;
    };
    sub: {
      enabled: boolean;
    };
  };
  review: {
    alerts: {
      enabled: boolean;
      required_zones: string[];
      labels: string[];
      retain: {
        days: number;
        mode: string;
      };
    };
    detections: {
      enabled: boolean;
      required_zones: string[];
      labels: string[];
      retain: {
        days: number;
        mode: string;
      };
    };
    genai?: {
      enabled: boolean;
      enabled_in_config: boolean;
      alerts: boolean;
      detections: boolean;
    };
    unusual: {
      enabled: boolean;
    };
  };
  rtmp: {
    enabled: boolean;
  };
  semantic_search: {
    triggers: {
      [triggerName: string]: {
        enabled: boolean;
        type: TriggerType;
        data: string;
        threshold: number;
        actions: TriggerAction[];
        friendly_name: string;
      };
    };
  };
  snapshots: {
    bounding_box: boolean;
    crop: boolean;
    enabled: boolean;
    height: number | null;
    quality: number;
    required_zones: string[];
    retain: {
      default: number;
      mode: string;
      objects: Record<string, unknown>;
    };
    timestamp: boolean;
  };
  timestamp_style: {
    color: {
      blue: number;
      green: number;
      red: number;
    };
    effect: string | null;
    format: string;
    position: string;
    thickness: number;
  };
  type: string;
  ui: UiConfig;
  webui_url: string | null;
  zones: {
    [zoneName: string]: {
      coordinates: string;
      distances: string[];
      enabled: boolean;
      enabled_in_config?: boolean;
      filters: Record<string, unknown>;
      inertia: number;
      loitering_time: number;
      speed_threshold: number;
      objects: string[];
      color: number[];
      friendly_name?: string;
    };
  };
  profiles?: Record<string, CameraProfileConfig>;
  /** Pre-profile base section configs, present only when a profile is active */
  base_config?: Record<string, Record<string, unknown>>;
}

export type CameraProfileConfig = {
  enabled?: boolean;
  audio?: Partial<CameraConfig["audio"]>;
  birdseye?: Partial<CameraConfig["birdseye"]>;
  detect?: Partial<CameraConfig["detect"]>;
  face_recognition?: Partial<CameraConfig["face_recognition"]>;
  lpr?: Partial<CameraConfig["lpr"]>;
  motion?: Partial<CameraConfig["motion"]>;
  notifications?: Partial<CameraConfig["notifications"]>;
  objects?: Partial<CameraConfig["objects"]>;
  record?: Partial<CameraConfig["record"]>;
  review?: Partial<CameraConfig["review"]>;
  snapshots?: Partial<CameraConfig["snapshots"]>;
  zones?: Partial<CameraConfig["zones"]>;
};

export type ProfileDefinitionConfig = {
  friendly_name: string;
};

export type CameraGroupConfig = {
  cameras: string[];
  icon: IconName;
  order: number;
};

export type StreamType = "no-streaming" | "smart" | "continuous";

export type CameraStreamingSettings = {
  streamName: string;
  streamType: StreamType;
  playerMode?: LivePlayerMode;
  compatibilityMode: boolean;
  playAudio: boolean;
  volume: number;
};

export type CustomClassificationModelConfig = {
  enabled: boolean;
  name: string;
  threshold: number;
  save_attempts?: number;
  object_config?: {
    objects: string[];
    classification_type: string;
  };
  state_config?: {
    cameras: {
      [cameraName: string]: {
        crop: [number, number, number, number];
      };
    };
    motion: boolean;
    interval?: number;
  };
};

export type GroupStreamingSettings = {
  [cameraName: string]: CameraStreamingSettings;
};

export type AllGroupsStreamingSettings = {
  [groupName: string]: GroupStreamingSettings;
};

export type GenAIRole = "chat" | "descriptions" | "embeddings" | "transcribe";

export type GenAIAgentConfig = {
  api_key?: string;
  base_url?: string;
  model: string;
  provider?: string;
  roles: GenAIRole[];
  /** Who looks at pictures for it. */
  pictures_by?: string | null;
  provider_options?: Record<string, unknown>;
  runtime_options?: Record<string, unknown>;
};

export type DetectionModelConfig = {
  scene: string;
  devices: string[];
  height: number;
  input_pixel_format: string;
  input_tensor: string;
  labelmap: Record<string, unknown>;
  labelmap_path: string | null;
  model_type: string;
  path: string | null;
  width: number;
  colormap: { [key: string]: [number, number, number] };
  attributes_map: { [key: string]: string[] };
  all_attributes: string[];
  plus?: {
    name: string;
    id: string;
    trainDate: string;
    baseModel: string;
    isBaseModel: boolean;
    supportedDetectors: string[];
    // which Hailo device a Hailo model was built for, absent on every other model
    hailoDevice?: string;
    width: number;
    height: number;
  } | null;
};

export interface FrigateConfig {
  version: string;
  safe_mode: boolean;
  local_mode: boolean;

  assistants?: AssistantsConfig;
  browser_detection?: {
    enabled: boolean;
    save: boolean;
    /** Whether the server has a detector of its own. */
    on_server: boolean;
    /** Who goes first. */
    order?: ("device" | "modal" | "server")[];
  };
  smooth_video?: {
    enabled: boolean;
    by_default: boolean;
  };
  /** Where older recordings go. */
  second_disk?: {
    enabled: boolean;
    path: string;
    after_days: number;
    /** Undefined if they move at any time. */
    hour?: number | null;
    first_max_gb?: number | null;
    max_gb?: number | null;
  };
  picture_search?: {
    enabled: boolean;
  };

  /** What a camera with a speaker can say. */
  speaking?: {
    voice: string;
    sentences: string[];
  };

  second_look?: {
    enabled: boolean;
    /** How many days it goes back. */
    days: number;
    kaggle: {
      enabled: boolean;
      token?: string;
      start_hour: number;
      max_upload: number;
      hours_per_week: number;
    };
  };
  /** Recognizing people who have a name. */
  people?: {
    enabled: boolean;
    /** Whether a face that fits is enough to give the name right away. */
    name_by_face: boolean;
  };
  model_library?: {
    models: Record<string, LibraryModelConfig>;
  };

  modal?: {
    enabled: boolean;
    gpu: string;
    region: string;
    live: boolean;
    unwatched: boolean;
    recordings: boolean;
    sounds: boolean;
    batch_minutes: number;
    smooth_clips: boolean;
    smooth_share: number;
    daily_limit?: number | null;
    /** Only admins get to see them. */
    accounts?: {
      name: string;
      enabled: boolean;
      token_id?: string;
      token_secret?: string;
      monthly_limit: number;
    }[];
  };
  mcp?: {
    enabled: boolean;
    max_token_days: number;
  };
  /** What people get messages about. Only admins get to see it. */
  messages?: MessagesConfig;

  audio: {
    enabled: boolean;
    enabled_in_config: boolean | null;
    filters: string[] | null;
    listen: string[];
    max_not_heard: number;
    min_volume: number;
    num_threads: number;
  };

  sounds?: {
    enabled: boolean;
    listen: string[];
  };

  plates?: {
    enabled: boolean;
  };

  packages?: {
    enabled: boolean;
  };

  audio_transcription: {
    enabled: boolean;
    device: "GPU" | "CPU";
    model: "whisper" | string;
    model_size: "small" | "large" | null;
    language: string | null;
  };

  auth: {
    enabled: boolean;
    roles: {
      [roleName: string]: string[];
    };
  };

  birdseye: BirdseyeConfig;

  cameras: {
    [cameraName: string]: CameraConfig;
  };

  classification: {
    bird: {
      enabled: boolean;
      threshold: number;
    };
    custom: {
      [modelKey: string]: CustomClassificationModelConfig;
    };
  };

  database: {
    path: string;
  };

  detect: {
    annotation_offset: number;
    cpu_saver: {
      enabled: boolean;
      max_delay: number;
      rest: boolean;
      rest_while_watched: boolean;
    };
    enabled: boolean;
    fps: number;
    height: number | null;
    max_disappeared: number | null;
    min_initialized: number | null;
    scene: string;
    stationary: {
      interval: number | null;
      max_frames: {
        default: number | null;
        objects: Record<string, unknown>;
      };
      threshold: number | null;
    };
    width: number | null;
  };

  environment_vars: Record<string, unknown>;

  face_recognition: FaceRecognitionConfig;

  ffmpeg: {
    global_args: string[];
    hwaccel_args: string | string[];
    input_args: string;
    output_args: {
      detect: string[];
      record: string;
      record_sub: string | string[];
      rtmp: string;
    };
    retry_interval: number;
  };

  genai: Record<string, GenAIAgentConfig>;

  go2rtc: {
    streams: Record<string, string | string[]>;
    webrtc: {
      candidates: string[];
      ice_servers?: {
        urls: string | string[];
        username?: string;
        credential?: string;
      }[];
    };
  };

  camera_groups: { [groupName: string]: CameraGroupConfig };

  profiles: { [profileName: string]: ProfileDefinitionConfig };

  lpr: {
    enabled: boolean;
    device?: string | null;
  };

  logger: {
    default: string;
    logs: Record<string, string>;
  };

  models: DetectionModelConfig[];

  motion: Record<string, unknown> | null;

  mqtt: {
    client_id: string;
    enabled: boolean;
    host: string;
    port: number;
    stats_interval: number;
    tls_ca_certs: string | null;
    tls_client_cert: string | null;
    tls_client_key: string | null;
    tls_insecure: boolean | null;
    topic_prefix: string;
    user?: string | null;
    /** The server only tells that there is one. */
    password?: string | null;
  };

  home_assistant?: HomeAssistantConfig;

  notifications: {
    enabled: boolean;
    email?: string;
    only_unusual: boolean;
    enabled_in_config: boolean;
  };

  objects: {
    filters: {
      [objectName: string]: {
        mask: string[] | null;
        max_area: number;
        max_ratio: number;
        min_area: number;
        min_ratio: number;
        min_score: number;
        threshold: number;
      };
    };
    mask: string[];
    track: string[];
  };

  plus: {
    enabled: boolean;
  };

  proxy: {
    logout_url?: string;
  };

  record: {
    enabled: boolean;
    enabled_in_config: boolean | null;
    /** The most that Frigate may store, in GB. */
    max_gb?: number | null;
    continuous?: { days: number };
    events: {
      objects: string[] | null;
      post_capture: number;
      pre_capture: number;
      required_zones: string[];
      retain: {
        default: number;
        mode: string;
        objects: Record<string, unknown>;
      };
    };
    expire_interval: number;
    export: {
      timelapse_args: string;
    };
    preview: {
      quality: string;
    };
    retain: {
      days: number;
      mode: string;
    };
  };

  rtmp: {
    enabled: boolean;
  };

  semantic_search: {
    enabled: boolean;
    device?: string | null;
    reindex: boolean;
    model: SearchModel;
    model_size: SearchModelSize;
  };

  snapshots: {
    bounding_box: boolean;
    crop: boolean;
    enabled: boolean;
    height: number | null;
    quality: number;
    required_zones: string[];
    retain: {
      default: number;
      mode: string;
      objects: Record<string, unknown>;
    };
    timestamp: boolean;
  };

  telemetry: {
    analytics: boolean;
    network_interfaces: string[];
    stats: {
      amd_gpu_stats: boolean;
      intel_gpu_stats: boolean;
      network_bandwidth: boolean;
    };
    version_check: boolean;
  };

  timestamp_style: {
    color: {
      blue: number;
      green: number;
      red: number;
    };
    effect: string | null;
    format: string;
    position: string;
    thickness: number;
  };

  ui: UiConfig;
}

export type AssistantWatch = {
  name: string;
  camera: string;
  question: string;
  enabled: boolean;
  interval_minutes: number;
  skip_unchanged: boolean;
  notify: "change" | "yes" | "never";
  active_from: string;
  active_to: string;
};

export type AssistantClipRule = {
  name: string;
  cameras: string[];
  labels: string[];
  zones: string[];
  padding_seconds: number;
  enabled: boolean;
};

export type AssistantsConfig = {
  enabled: boolean;
  low_power: boolean;
  busy_cpu_percent: number;
  max_model_calls_per_day: number;
  channels: Channel[];
  home_assistant_discovery: boolean;
  daily_recap: {
    enabled: boolean;
    time: string;
    cameras: string[];
    use_model: boolean;
  };
  away_summary: { enabled: boolean; use_model: boolean };
  alert_review: {
    enabled: boolean;
    labels: string[];
    auto_mark_reviewed: boolean;
    min_confidence: number;
    notify_real: boolean;
  };
  watches: AssistantWatch[];
  auto_clips: {
    enabled: boolean;
    rules: AssistantClipRule[];
    max_gb: number;
    /** It's missing if they stay as long as there's room. */
    keep_days?: number;
  };
};
