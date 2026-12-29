import { camerasKeepingNothing, hasBatches } from "@/lib/who-detects/checks";
import type { SectionConfigOverrides } from "./types";

// it has no form, but a page where one can try it all out. This is what the
// health checks go by
const browserDetection: SectionConfigOverrides = {
  base: {
    sectionDocs: "/configuration/browser_detection",
    messages: [
      {
        key: "nobody-detects",
        messageKey: "configMessages.browserDetection.nobodyDetects",
        severity: "warning",
        docLink: "/configuration/modal",
        condition: ({ formData, fullConfig }) =>
          formData?.on_server === false && !hasBatches(fullConfig),
        health: true,
      },
      {
        key: "no-recordings",
        messageKey: "configMessages.browserDetection.noRecordings",
        severity: "warning",
        docLink: "/configuration/record",
        condition: ({ formData, fullConfig }) =>
          formData?.on_server === false &&
          hasBatches(fullConfig) &&
          camerasKeepingNothing(fullConfig).length > 0,
        health: true,
      },
    ],
  },
};

export default browserDetection;
