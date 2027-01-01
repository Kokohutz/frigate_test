import { hasSounds } from "@/lib/sounds";
import type { SectionConfigOverrides } from "./types";

const modal: SectionConfigOverrides = {
  base: {
    sectionDocs: "/configuration/modal",
    fieldDocs: { region: "/configuration/modal#region" },
    fieldMessages: [
      {
        key: "server-detects",
        field: "enabled",
        messageKey: "configMessages.modal.serverDetects",
        severity: "info",
        position: "after",
        docLink: "/configuration/browser_detection#weak-servers",
        condition: ({ formData, fullConfig }) =>
          formData?.enabled === true &&
          fullConfig.browser_detection?.on_server === true,
      },
      {
        key: "second-look-off",
        field: "recordings",
        messageKey: "configMessages.modal.secondLookOff",
        severity: "info",
        position: "after",
        docLink: "/configuration/browser_detection#second-look",
        condition: ({ formData, fullConfig }) =>
          formData?.enabled === true &&
          formData.recordings === true &&
          fullConfig.second_look?.enabled === false,
      },
      {
        key: "no-sounds",
        field: "sounds",
        messageKey: "configMessages.modal.noSounds",
        severity: "info",
        position: "after",
        condition: ({ formData, fullConfig }) =>
          formData?.enabled === true &&
          formData.sounds === true &&
          !hasSounds(fullConfig),
      },
    ],
    restartRequired: [],
    fieldOrder: [
      "enabled",
      "live",
      "unwatched",
      "recordings",
      "sounds",
      "smooth_clips",
      "smooth_share",
      "batch_minutes",
      "daily_limit",
      "gpu",
      "region",
      "accounts",
    ],
    advancedFields: [],
    uiSchema: {
      batch_minutes: {
        "ui:widget": "TextWidget",
        "ui:options": { size: "xs" },
      },
      smooth_share: {
        "ui:widget": "TextWidget",
        "ui:options": { size: "xs" },
      },
      daily_limit: {
        "ui:widget": "optionalField",
        // about what $30 a month are enough for
        "ui:options": {
          innerWidget: "TextWidget",
          size: "xs",
          initialValue: 1,
        },
      },
      gpu: { "ui:options": { size: "sm", enumI18nPrefix: "modal.gpu" } },
      region: { "ui:options": { size: "sm", enumI18nPrefix: "modal.region" } },
      accounts: {
        "ui:before": { render: "ModalAccountsTitle" },
        "ui:after": { render: "ModalAccounts" },
        items: {
          "ui:options": { itemTitleField: "name" },
          "ui:order": [
            "name",
            "enabled",
            "token_id",
            "token_secret",
            "monthly_limit",
          ],
          token_id: { "ui:widget": "password", "ui:options": { size: "lg" } },
          token_secret: {
            "ui:widget": "password",
            "ui:options": { size: "lg" },
          },
          monthly_limit: { "ui:options": { size: "xs" } },
        },
      },
    },
  },
};

export default modal;
