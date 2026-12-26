import type { FrigateConfig } from "@/types/frigateConfig";
import type { SectionConfigOverrides } from "./types";

/** For how many days at least one camera keeps recordings. */
function longestRetention(config: FrigateConfig): number {
  return Math.max(
    0,
    ...Object.values(config.cameras).flatMap(({ record }) =>
      record.enabled_in_config
        ? [
            record.continuous?.days ?? 0,
            record.motion?.days ?? 0,
            record.alerts.retain.days,
            record.detections.retain.days,
          ]
        : [],
    ),
  );
}

const secondDisk: SectionConfigOverrides = {
  base: {
    sectionDocs: "/configuration/second_disk",
    fieldDocs: { path: "/configuration/second_disk#add-the-disk" },
    fieldMessages: [
      {
        key: "kept-shorter",
        field: "after_days",
        messageKey: "configMessages.secondDisk.keptShorter",
        severity: "info",
        position: "after",
        docLink: "/configuration/record",
        condition: ({ formData, fullConfig }) => {
          const longest = longestRetention(fullConfig);
          return (
            formData?.enabled === true &&
            longest > 0 &&
            Number(formData.after_days) >= longest
          );
        },
      },
    ],
    restartRequired: [],
    fieldOrder: [
      "enabled",
      "path",
      "after_days",
      "hour",
      "first_max_gb",
      "max_gb",
    ],
    advancedFields: ["first_max_gb", "max_gb"],
    uiSchema: {
      enabled: { "ui:before": { render: "SecondDisk" } },
      path: { "ui:widget": "diskFolder", "ui:options": { size: "md" } },
      after_days: { "ui:widget": "TextWidget", "ui:options": { size: "xs" } },
      hour: {
        "ui:widget": "optionalField",
        // at night, when hardly anybody watches recordings
        "ui:options": { innerWidget: "hour", size: "xs", initialValue: 3 },
      },
      first_max_gb: { "ui:options": { size: "xs" } },
      max_gb: { "ui:options": { size: "xs" } },
    },
  },
};

export default secondDisk;
