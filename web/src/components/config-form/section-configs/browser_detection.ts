import type { FrigateConfig } from "@/types/frigateConfig";
import type { MessageConditionContext, SectionConfigOverrides } from "./types";

function isServerOff({ formData }: MessageConditionContext) {
  return formData?.on_server === false;
}

/** Whether a GPU at Modal finds what nobody was there to look at. */
function hasBatches({ modal, second_look }: FrigateConfig) {
  return Boolean(modal?.enabled && modal.recordings && second_look?.enabled);
}

/** Whether some camera doesn't keep recordings until they are looked at. */
function losesRecordings({ cameras }: FrigateConfig) {
  return Object.values(cameras).some(
    ({ enabled_in_config, record }) =>
      enabled_in_config &&
      (!record.enabled_in_config ||
        !(record.continuous?.days || record.motion?.days)),
  );
}

/** Whether something else than detection still runs AI models on the server. */
function hasOtherModels(config: FrigateConfig) {
  return (
    config.semantic_search?.enabled ||
    config.face_recognition?.enabled ||
    config.lpr?.enabled ||
    config.audio?.enabled_in_config ||
    Object.values(config.cameras).some(({ audio }) => audio.enabled_in_config)
  );
}

const browserDetection: SectionConfigOverrides = {
  base: {
    sectionDocs: "/configuration/browser_detection",
    fieldDocs: { on_server: "/configuration/browser_detection#weak-servers" },
    fieldMessages: [
      {
        key: "nobody-detects",
        field: "on_server",
        messageKey: "configMessages.browserDetection.nobodyDetects",
        severity: "warning",
        position: "after",
        docLink: "/configuration/modal",
        condition: (context) =>
          isServerOff(context) && !hasBatches(context.fullConfig),
        health: true,
      },
      {
        key: "no-recordings",
        field: "on_server",
        messageKey: "configMessages.browserDetection.noRecordings",
        severity: "warning",
        position: "after",
        docLink: "/configuration/record",
        condition: (context) =>
          isServerOff(context) &&
          hasBatches(context.fullConfig) &&
          losesRecordings(context.fullConfig),
        health: true,
      },
      {
        key: "other-models",
        field: "on_server",
        messageKey: "configMessages.browserDetection.otherModels",
        severity: "info",
        position: "after",
        condition: (context) =>
          isServerOff(context) && Boolean(hasOtherModels(context.fullConfig)),
      },
    ],
    // the others only matter to the devices, which hear about them at once
    restartRequired: ["on_server"],
    fieldOrder: ["enabled", "save", "on_server"],
    advancedFields: [],
    // it has a page of its own, where they can be dragged
    hiddenFields: ["order"],
  },
};

export default browserDetection;
