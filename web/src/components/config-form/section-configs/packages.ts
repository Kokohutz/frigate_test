import type { SectionConfigOverrides } from "./types";

const packages: SectionConfigOverrides = {
  base: {
    sectionDocs: "/usage/packages",
    messages: [
      {
        key: "no-people",
        messageKey: "configMessages.packages.noPeople",
        severity: "warning",
        condition: ({ level, formData, fullCameraConfig }) =>
          formData?.enabled === true &&
          level === "camera" &&
          !fullCameraConfig?.objects.track.includes("person"),
      },
      {
        key: "no-recordings",
        messageKey: "configMessages.packages.noRecordings",
        severity: "warning",
        condition: ({ level, formData, fullCameraConfig }) =>
          formData?.enabled === true &&
          level === "camera" &&
          fullCameraConfig?.record.enabled === false,
      },
    ],
    restartRequired: [],
    fieldOrder: ["enabled"],
    advancedFields: [],
    uiSchema: {
      enabled: {
        "ui:after": { render: "PackageFinders" },
      },
    },
  },
};

export default packages;
