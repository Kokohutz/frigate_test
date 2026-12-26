import type { ConditionalMessage, FieldConditionalMessage } from "./types";

/** Says why a detector on another computer may get no pictures. */
export const detectorsInLocalMode: ConditionalMessage = {
  key: "local-mode-detectors",
  messageKey: "configMessages.localMode.detectors",
  severity: "info",
  condition: ({ fullConfig }) =>
    fullConfig.local_mode &&
    fullConfig.models.some(({ devices }) =>
      devices.some((device) => device.startsWith("zmq:tcp:")),
    ),
};

/** Says why the AI providers in this form may not be used. */
export const modelsInLocalMode: ConditionalMessage = {
  key: "local-mode-models",
  messageKey: "configMessages.localMode.models",
  severity: "info",
  condition: ({ fullConfig }) => fullConfig.local_mode,
};

/** Says why the AI provider that is chosen as a model may not be used. */
export const providerInLocalMode: FieldConditionalMessage = {
  key: "local-mode-provider",
  field: "model",
  position: "after",
  messageKey: "configMessages.localMode.provider",
  severity: "info",
  condition: ({ fullConfig, formData }) =>
    fullConfig.local_mode &&
    typeof formData?.model === "string" &&
    formData.model in (fullConfig.genai ?? {}),
};

/** Says why nothing may arrive at the MQTT broker. */
export const brokerInLocalMode: ConditionalMessage = {
  key: "local-mode-broker",
  messageKey: "configMessages.localMode.mqtt",
  severity: "info",
  condition: ({ fullConfig, level, formData }) =>
    fullConfig.local_mode && level === "global" && formData?.enabled === true,
};

/** Says why no analytics are sent. */
export const analyticsInLocalMode: FieldConditionalMessage = {
  key: "local-mode-analytics",
  field: "analytics",
  position: "after",
  messageKey: "configMessages.localMode.analytics",
  severity: "info",
  condition: ({ fullConfig, formData }) =>
    fullConfig.local_mode && formData?.analytics === true,
};
