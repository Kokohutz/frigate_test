import type { GuideSlug } from "./guides";
import { parseGuide, type GuideContent } from "./parse";

// the pages come from the documentation when the app is built, and are only
// loaded when somebody opens them
const SOURCES: Record<GuideSlug, () => Promise<{ default: string }>> = {
  "camera-blocks": () => import("@docs/configuration/camera_blocks.md?raw"),
  "auto-view": () => import("@docs/usage/auto_view.md?raw"),
  zoom: () => import("@docs/usage/zoom.md?raw"),
  people: () => import("@docs/usage/people.md?raw"),
  plates: () => import("@docs/usage/plates.md?raw"),
  packages: () => import("@docs/usage/packages.md?raw"),
  search: () => import("@docs/usage/search.md?raw"),
  paths: () => import("@docs/usage/paths.md?raw"),
  sounds: () => import("@docs/usage/sounds.md?raw"),
  unusual: () => import("@docs/usage/unusual.md?raw"),
  messages: () => import("@docs/configuration/messages.md?raw"),
  "local-mode": () => import("@docs/configuration/local_mode.md?raw"),
  "viewing-devices": () =>
    import("@docs/configuration/browser_detection.md?raw"),
  "smooth-motion": () => import("@docs/configuration/smooth_motion.md?raw"),
  modal: () => import("@docs/configuration/modal.md?raw"),
  "model-library": () => import("@docs/configuration/model_library.md?raw"),
  "cpu-saver": () => import("@docs/configuration/cpu_saver.md?raw"),
  "storage-location": () =>
    import("@docs/configuration/storage_location.md?raw"),
  "second-disk": () => import("@docs/configuration/second_disk.md?raw"),
  vpn: () => import("@docs/configuration/vpn.md?raw"),
  assistants: () => import("@docs/integrations/assistants.md?raw"),
  "home-assistant": () =>
    import("@docs/integrations/home_assistant_devices.md?raw"),
  "ai-providers": () => import("@docs/configuration/genai/providers.md?raw"),
  "account-pools": () => import("@docs/configuration/genai/router.md?raw"),
  "ai-agents": () => import("@docs/integrations/mcp.md?raw"),
};

const loaded = new Map<GuideSlug, Promise<GuideContent>>();

/** Loads a guide. Returns the same promise each time, so that `use` can take it. */
export function loadGuide(slug: GuideSlug): Promise<GuideContent> {
  const known = loaded.get(slug);
  if (known) {
    return known;
  }

  const guide = SOURCES[slug]().then((source) => parseGuide(source.default));
  loaded.set(slug, guide);
  // the next visit may have a better connection
  guide.catch(() => loaded.delete(slug));

  return guide;
}
