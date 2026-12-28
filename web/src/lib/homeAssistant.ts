import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import { capitalizeAll } from "@/utils/stringUtil";

/** Where Home Assistant can load the automations from, as it has to reach them. */
const AUTOMATIONS =
  "https://raw.githubusercontent.com/kokohutz/frigate_test/dev/web/public/home-assistant";

/** The automations that come with Frigate, by the names of their files. */
export const AUTOMATION_NAMES = ["somebody-stays", "alert"] as const;
export type AutomationName = (typeof AUTOMATION_NAMES)[number];

export const getAutomationUrl = (name: AutomationName) =>
  `${AUTOMATIONS}/${name}.yaml`;

/**
 * Get a link that opens a page of somebody's own Home Assistant. It only leads there, the
 * address of their Home Assistant stays in their browser.
 */
export function getHomeAssistantLink(
  page: string,
  params: Record<string, string> = {},
): string {
  const query = new URLSearchParams(params).toString();
  return `https://my.home-assistant.io/redirect/${page}/${query && `?${query}`}`;
}

/** Tells whether only programs on the same computer or in the same Compose file get there. */
export function isOnlyNearby(host: string): boolean {
  return (
    /^(localhost|127\.\d+\.\d+\.\d+|::1|\[::1\])$/i.test(host) ||
    // the name of a container
    (host !== "" && !/[.:]/.test(host) && !/^home-?assistant$/i.test(host))
  );
}

/** Get the video of each camera that go2rtc passes on, by the name of the camera. */
export function getVideoAddresses(
  config: FrigateConfig,
  cameras: string[],
  host: string,
): Record<string, string> {
  // there's nothing at all if nobody has set it up
  const streams = config.go2rtc?.streams ?? {};

  return Object.fromEntries(
    cameras.flatMap((camera) => {
      const stream = Object.values(config.cameras[camera].live.streams).find(
        (name) => name in streams,
      );
      return stream
        ? [[camera, `rtsp://${host}:8554/${encodeURIComponent(stream)}`]]
        : [];
    }),
  );
}

/** Whether something is found at once, and if not, what helps. */
export type Attention =
  "always" | "modal" | "couldUseModal" | "needsModal" | "watched";

/** Tells who looks for people while nobody has a live view open. */
export function getAttention(config: FrigateConfig): Attention {
  if (config.browser_detection?.on_server ?? true) {
    return "always";
  }

  if (config.local_mode) {
    return "watched";
  }

  if (!config.modal?.enabled) {
    return "needsModal";
  }

  return config.modal.unwatched ? "modal" : "couldUseModal";
}

/** Add a value that was entered elsewhere, so that it can be seen. */
export function withOwn(usual: number[], own: number): number[] {
  return usual.includes(own)
    ? usual
    : [...usual, own].sort((one, other) => one - other);
}

/** Get the name that a camera has in Home Assistant. */
export const getDeviceName = ({ friendly_name, name }: CameraConfig) =>
  friendly_name || capitalizeAll(name);
