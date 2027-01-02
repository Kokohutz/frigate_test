/**
 * The Settings page section index.
 *
 * This is the single source for which sections exist, what order they appear
 * in, and which group each one belongs to. It lives outside
 * `pages/Settings.tsx` so that callers which only need to link to a section
 * (the command menu) do not pull every settings view into their bundle.
 * `pages/Settings.tsx` maps these keys onto the components that render them.
 */

export const settingsViewGroups = [
  {
    label: "general",
    views: ["uiSettings", "localMode"],
  },
  {
    label: "globalConfig",
    views: [
      "profiles",
      "builder",
      "cameraManagement",
      "vpnTunnels",
      "globalDetect",
      "globalObjects",
      "globalMotion",
      "globalFfmpeg",
      "globalRecording",
      "globalSecondDisk",
      "globalSnapshots",
      "globalReview",
      "globalSounds",
      "globalPlates",
      "globalPackages",
      "globalAudioEvents",
      "globalLivePlayback",
      "globalTimestampStyle",
    ],
  },
  {
    label: "cameras",
    views: [
      "cameraDetect",
      "cameraObjects",
      "cameraMotion",
      "cameraFfmpeg",
      "cameraRecording",
      "cameraSnapshots",
      "masksAndZones",
      "cameraReview",
      "cameraSounds",
      "cameraPlates",
      "cameraPackages",
      "cameraAudioEvents",
      "cameraAudioTranscription",
      "cameraBirdseye",
      "cameraLivePlayback",
      "cameraNotifications",
      "cameraFaceRecognition",
      "cameraLpr",
      "cameraOnvif",
      "cameraMqttConfig",
      "cameraTimestampStyle",
    ],
  },
  {
    label: "enrichments",
    views: [
      "globalPictureSearch",
      "integrationSemanticSearch",
      "integrationGenerativeAi",
      "assistants",
      "mcpServer",
      "recognition",
      "integrationFaceRecognition",
      "integrationLpr",
      "integrationObjectClassification",
      "triggers",
      "integrationAudioTranscription",
    ],
  },
  {
    label: "system",
    views: [
      "systemGo2rtcStreams",
      "whoDetects",
      "systemDetectorsAndModel",
      "systemModal",
      "modelLibrary",
      "systemDatabase",
      "homeAssistant",
      "systemMqtt",
      "systemBirdseye",
      "systemTls",
      "systemAuthentication",
      "systemNetworking",
      "systemProxy",
      "systemUi",
      "systemLogging",
      "systemEnvironmentVariables",
      "systemTelemetry",
    ],
  },
  {
    label: "users",
    views: ["users", "roles", "webauthn"],
  },
  {
    label: "notifications",
    views: ["notifications", "messages"],
  },
  {
    label: "frigateplus",
    views: ["frigateplus"],
  },
  {
    label: "maintenance",
    views: ["mediaSync", "regionGrid"],
  },
] as const;

/** A part of a view that has its own heading, and may be folded. */
export type SettingsSection = "secondLook" | "smoothVideo";

/**
 * Views that have become a part of another one. Links to them still work, and
 * lead right to that part. `label` is the group that they were in.
 */
export const mergedSettingsViews = {
  motionTuner: { label: "cameras", view: "cameraMotion", section: undefined },
  systemBrowserDetection: {
    label: "system",
    view: "whoDetects",
    section: undefined,
  },
  modelConverter: {
    label: "maintenance",
    view: "modelLibrary",
    section: undefined,
  },
  systemSecondLook: {
    label: "system",
    view: "whoDetects",
    section: "secondLook",
  },
  systemSmoothVideo: {
    label: "system",
    view: "whoDetects",
    section: "smoothVideo",
  },
} as const satisfies Record<
  string,
  {
    label: (typeof settingsViewGroups)[number]["label"];
    view: (typeof settingsViewGroups)[number]["views"][number];
    section?: SettingsSection;
  }
>;

export type MergedView = keyof typeof mergedSettingsViews;

/** `enrichments` and `debug` are reachable in the UI but have no menu entry. */
export type SettingsType =
  | (typeof settingsViewGroups)[number]["views"][number]
  | "enrichments"
  | "debug";

export const allSettingsViews: SettingsType[] = [
  ...settingsViewGroups.flatMap((group) => group.views),
  "enrichments",
  "debug",
];

/** Sections a viewer may open. Everything else is admin only. */
export const ALLOWED_VIEWS_FOR_VIEWER: SettingsType[] = [
  "uiSettings",
  "notifications",
];
