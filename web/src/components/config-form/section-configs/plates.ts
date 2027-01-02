import { hasPlate, looksForVehicles } from "@/lib/plates";
import type { SectionConfigOverrides } from "./types";

const plates: SectionConfigOverrides = {
  base: {
    sectionDocs: "/usage/plates",
    messages: [
      {
        key: "no-vehicles",
        messageKey: "configMessages.plates.noVehicles",
        severity: "info",
        condition: ({ level, formData, fullCameraConfig, fullConfig }) =>
          formData?.enabled === true &&
          level === "camera" &&
          !fullCameraConfig?.objects.track.some(hasPlate) &&
          // otherwise, the page for all cameras helps
          looksForVehicles(fullConfig),
      },
    ],
    restartRequired: [],
    fieldOrder: ["enabled"],
    advancedFields: [],
    uiSchema: {
      enabled: {
        "ui:after": { render: "PlateReaders" },
      },
    },
  },
};

export default plates;
