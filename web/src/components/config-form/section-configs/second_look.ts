import type { SectionConfigOverrides } from "./types";

/** Nothing of this matters as long as it's off. */
const appliesTo = (kaggle: { enabled?: boolean } | undefined) =>
  kaggle?.enabled === true;

const secondLook: SectionConfigOverrides = {
  base: {
    sectionDocs: "/configuration/browser_detection#second-look",
    fieldDocs: { kaggle: "/configuration/browser_detection#kaggle" },
    restartRequired: [],
    fieldOrder: ["enabled", "days", "kaggle"],
    advancedFields: [],
    uiSchema: {
      kaggle: {
        "ui:options": { disableCollapsible: true },
        "ui:order": [
          "enabled",
          "token",
          "start_hour",
          "max_upload",
          "hours_per_week",
        ],
        token: {
          "ui:widget": "kaggleToken",
          "ui:options": { size: "md", appliesTo },
        },
        start_hour: {
          "ui:widget": "hour",
          "ui:options": { size: "xs", appliesTo },
        },
        max_upload: {
          "ui:widget": "TextWidget",
          "ui:options": { size: "xs", appliesTo },
        },
        hours_per_week: {
          "ui:widget": "TextWidget",
          "ui:options": { size: "xs", appliesTo },
        },
      },
    },
  },
};

export default secondLook;
