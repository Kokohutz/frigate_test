import { baseUrl } from "@/api/baseUrl";

/**
 * The website with Frigate's documentation doesn't know what this version adds.
 * So these pages of the documentation are part of the app, which also works
 * without internet access.
 */
export const guides = [
  { slug: "camera-blocks", page: "configuration/camera_blocks" },
  { slug: "auto-view", page: "usage/auto_view" },
  { slug: "zoom", page: "usage/zoom" },
  { slug: "people", page: "usage/people" },
  { slug: "plates", page: "usage/plates" },
  { slug: "packages", page: "usage/packages" },
  { slug: "search", page: "usage/search" },
  { slug: "paths", page: "usage/paths" },
  { slug: "sounds", page: "usage/sounds" },
  { slug: "unusual", page: "usage/unusual" },
  { slug: "messages", page: "configuration/messages" },
  { slug: "local-mode", page: "configuration/local_mode" },
  { slug: "viewing-devices", page: "configuration/browser_detection" },
  { slug: "smooth-motion", page: "configuration/smooth_motion" },
  { slug: "modal", page: "configuration/modal" },
  { slug: "model-library", page: "configuration/model_library" },
  { slug: "cpu-saver", page: "configuration/cpu_saver" },
  { slug: "storage-location", page: "configuration/storage_location" },
  { slug: "second-disk", page: "configuration/second_disk" },
  { slug: "vpn", page: "configuration/vpn" },
  { slug: "assistants", page: "integrations/assistants" },
  { slug: "home-assistant", page: "integrations/home_assistant_devices" },
  { slug: "ai-providers", page: "configuration/genai/genai_providers" },
  { slug: "account-pools", page: "configuration/genai/genai_router" },
  { slug: "ai-agents", page: "integrations/mcp" },
] as const;

export type GuideSlug = (typeof guides)[number]["slug"];

/** Finds the guide that is shown for a page of the documentation. */
export function findGuide(page: string): GuideSlug | undefined {
  return guides.find((guide) => guide.page === page)?.slug;
}

/** The address of a page of the documentation in this app, if it has one. */
export function getGuideUrl(path: string): string | undefined {
  const [, page, anchor] = path.match(/^\/?([^#]*?)\/?(#.*)?$/) ?? [];
  const slug = findGuide(page);

  return slug && `${baseUrl}guides/${slug}${anchor ?? ""}`;
}
