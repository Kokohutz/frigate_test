import type { SectionConfigOverrides } from "./types";

const browserDetection: SectionConfigOverrides = {
  base: {
    sectionDocs: "/configuration/browser_detection",
    restartRequired: [],
    fieldOrder: ["enabled", "save"],
    advancedFields: [],
  },
};

export default browserDetection;
