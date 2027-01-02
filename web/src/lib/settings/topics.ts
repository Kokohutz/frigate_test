import type { settingsViewGroups, SettingsType } from "@/types/settings";

/**
 * How the settings are shown: by topic, with one page for everything that
 * belongs together.
 *
 * `settingsViewGroups` still says which views exist. Here, each of them gets its
 * place on a page, so that addresses like `?page=cameraDetect` stay the same.
 */

/** Settings that exist for all cameras, for a single one, or for both. */
export type SettingsPart = { all?: SettingsType; camera?: SettingsType };

export type SettingsPage = {
  key: string;
  parts: readonly SettingsPart[];
};

export type SettingsTopic = { key: string; pages: readonly SettingsPage[] };

const TOPICS = [
  {
    key: "cameras",
    pages: [
      { key: "build", parts: [{ all: "builder" }] },
      { key: "cameraList", parts: [{ all: "cameraManagement" }] },
      {
        key: "video",
        parts: [
          { all: "globalFfmpeg", camera: "cameraFfmpeg" },
          { all: "globalLivePlayback", camera: "cameraLivePlayback" },
          { all: "systemGo2rtcStreams" },
          { all: "globalTimestampStyle", camera: "cameraTimestampStyle" },
        ],
      },
      {
        key: "motion",
        parts: [{ all: "globalMotion", camera: "cameraMotion" }],
      },
      { key: "turnAndZoom", parts: [{ camera: "cameraOnvif" }] },
      { key: "vpn", parts: [{ all: "vpnTunnels" }] },
      {
        key: "allOnOne",
        parts: [{ all: "systemBirdseye", camera: "cameraBirdseye" }],
      },
    ],
  },
  {
    key: "detection",
    pages: [
      {
        key: "whatToFind",
        parts: [{ all: "globalObjects", camera: "cameraObjects" }],
      },
      { key: "moreModels", parts: [{ all: "modelLibrary" }] },
      { key: "areas", parts: [{ camera: "masksAndZones" }] },
      {
        key: "whoDetects",
        parts: [
          { all: "whoDetects" },
          { all: "systemDetectorsAndModel" },
          { all: "systemModal" },
        ],
      },
      {
        key: "howOften",
        parts: [{ all: "globalDetect", camera: "cameraDetect" }],
      },
      {
        key: "sounds",
        parts: [
          { all: "globalSounds", camera: "cameraSounds" },
          { all: "globalAudioEvents", camera: "cameraAudioEvents" },
          {
            all: "integrationAudioTranscription",
            camera: "cameraAudioTranscription",
          },
        ],
      },
      {
        key: "faces",
        parts: [
          { all: "recognition" },
          {
            all: "integrationFaceRecognition",
            camera: "cameraFaceRecognition",
          },
        ],
      },
      {
        key: "plates",
        parts: [
          { all: "globalPlates", camera: "cameraPlates" },
          { all: "integrationLpr", camera: "cameraLpr" },
        ],
      },
      {
        key: "packages",
        parts: [{ all: "globalPackages", camera: "cameraPackages" }],
      },
      {
        key: "wordSearch",
        parts: [
          { all: "globalPictureSearch" },
          { all: "integrationSemanticSearch" },
          { camera: "triggers" },
        ],
      },
      { key: "ownKinds", parts: [{ all: "integrationObjectClassification" }] },
      { key: "descriptions", parts: [{ all: "integrationGenerativeAi" }] },
    ],
  },
  {
    key: "recording",
    pages: [
      {
        key: "whatToKeep",
        parts: [
          { all: "globalRecording", camera: "cameraRecording" },
          { all: "globalSecondDisk" },
        ],
      },
      {
        key: "snapshots",
        parts: [{ all: "globalSnapshots", camera: "cameraSnapshots" }],
      },
    ],
  },
  {
    key: "alerts",
    pages: [
      {
        key: "whatCounts",
        parts: [{ all: "globalReview", camera: "cameraReview" }],
      },
      {
        key: "tellMe",
        parts: [
          { all: "messages" },
          { all: "notifications", camera: "cameraNotifications" },
        ],
      },
      {
        key: "smartHome",
        parts: [
          { all: "homeAssistant" },
          { all: "systemMqtt", camera: "cameraMqttConfig" },
        ],
      },
    ],
  },
  {
    key: "people",
    pages: [
      { key: "users", parts: [{ all: "users" }, { all: "roles" }] },
      {
        key: "signIn",
        parts: [{ all: "webauthn" }, { all: "systemAuthentication" }],
      },
      {
        key: "assistants",
        parts: [{ all: "assistants" }, { all: "mcpServer" }],
      },
      { key: "keepAtHome", parts: [{ all: "localMode" }] },
    ],
  },
  {
    key: "system",
    pages: [
      { key: "look", parts: [{ all: "uiSettings" }, { all: "systemUi" }] },
      { key: "profiles", parts: [{ all: "profiles" }] },
      { key: "frigatePlus", parts: [{ all: "frigateplus" }] },
    ],
  },
  {
    key: "advanced",
    pages: [
      { key: "database", parts: [{ all: "systemDatabase" }] },
      { key: "certificates", parts: [{ all: "systemTls" }] },
      { key: "network", parts: [{ all: "systemNetworking" }] },
      { key: "proxy", parts: [{ all: "systemProxy" }] },
      { key: "logs", parts: [{ all: "systemLogging" }] },
      { key: "variables", parts: [{ all: "systemEnvironmentVariables" }] },
      { key: "telemetry", parts: [{ all: "systemTelemetry" }] },
      { key: "tidyUp", parts: [{ all: "mediaSync" }] },
      { key: "regions", parts: [{ camera: "regionGrid" }] },
    ],
  },
] as const satisfies readonly SettingsTopic[];

export type TopicKey = (typeof TOPICS)[number]["key"];

type ViewsOf<Part> =
  | (Part extends { all: infer View } ? View : never)
  | (Part extends { camera: infer View } ? View : never);
type Placed = ViewsOf<
  (typeof TOPICS)[number]["pages"][number]["parts"][number]
>;
type Missing = Exclude<
  (typeof settingsViewGroups)[number]["views"][number],
  Placed
>;

// A view without a place on a page could not be reached. Its name is then part of
// the error that TypeScript reports here.
const everyViewHasAPlace: [Missing] extends [never] ? true : Missing = true;

export const settingsTopics: readonly (SettingsTopic & { key: TopicKey })[] =
  everyViewHasAPlace && TOPICS;

/** Views that run on the server, and need a processor with AVX there. */
export const NEEDS_AVX: ReadonlySet<SettingsType> = new Set<SettingsType>([
  "integrationAudioTranscription",
  "cameraAudioTranscription",
  "integrationFaceRecognition",
  "cameraFaceRecognition",
  "integrationLpr",
  "cameraLpr",
  "integrationSemanticSearch",
  "triggers",
  "integrationObjectClassification",
]);

export type SettingsPlace = {
  topic: TopicKey;
  page: SettingsPage;
  part: SettingsPart;
};

const PLACES = new Map<SettingsType, SettingsPlace>(
  settingsTopics.flatMap(({ key: topic, pages }) =>
    pages.flatMap((page) =>
      page.parts.flatMap((part) =>
        viewsOf(part).map((view): [SettingsType, SettingsPlace] => [
          view,
          { topic, page, part },
        ]),
      ),
    ),
  ),
);

export function viewsOf(part: SettingsPart): SettingsType[] {
  return [part.all, part.camera].filter((view) => view !== undefined);
}

export function getPlace(view: SettingsType): SettingsPlace | undefined {
  return PLACES.get(view);
}

/** The view that names a part. */
export function partKey(part: SettingsPart): SettingsType {
  return viewsOf(part)[0];
}

/** What is left of the topics for somebody who may only open some views. */
export function getVisibleTopics(isVisible: (view: SettingsType) => boolean) {
  const keep = (view?: SettingsType) =>
    view && isVisible(view) ? view : undefined;

  return settingsTopics
    .map((topic) => ({
      ...topic,
      pages: topic.pages
        .map((page) => ({
          ...page,
          parts: page.parts
            .map(({ all, camera }) => ({
              all: keep(all),
              camera: keep(camera),
            }))
            .filter((part) => viewsOf(part).length > 0),
        }))
        .filter((page) => page.parts.length > 0),
    }))
    .filter((topic) => topic.pages.length > 0);
}
