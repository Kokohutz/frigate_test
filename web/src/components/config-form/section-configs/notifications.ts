import type { SectionConfigOverrides } from "./types";

const notifications: SectionConfigOverrides = {
  base: {
    sectionDocs: "/configuration/notifications",
    restartRequired: [],
    fieldOrder: ["enabled", "email", "only_unusual"],
    fieldGroups: {},
    hiddenFields: ["enabled_in_config"],
    advancedFields: ["ttl"],
    fieldMessages: [
      {
        key: "profile-base-notifications-disabled",
        field: "enabled",
        messageKey: "configMessages.notifications.profileBaseDisabled",
        severity: "warning",
        position: "after",
        condition: (ctx) =>
          !!ctx.profileName &&
          ctx.formData?.enabled === true &&
          !Object.values(ctx.fullConfig.cameras).some(
            (camera) =>
              camera.enabled_in_config &&
              camera.notifications.enabled_in_config,
          ),
      },
      {
        key: "notifications-ttl-delay",
        field: "ttl",
        messageKey: "configMessages.notifications.ttlDelay",
        severity: "warning",
        position: "after",
        condition: (ctx) => ctx.formData?.ttl === "reliable",
      },
      {
        key: "notifications-nothing-unusual",
        field: "only_unusual",
        messageKey: "configMessages.notifications.nothingUnusual",
        severity: "warning",
        position: "after",
        docLink: "/usage/unusual",
        condition: (ctx) => {
          const cameras =
            ctx.level === "camera" && ctx.fullCameraConfig
              ? [ctx.fullCameraConfig]
              : Object.values(ctx.fullConfig.cameras);

          return (
            ctx.formData?.only_unusual === true &&
            cameras.every(({ review }) => !review.unusual.enabled)
          );
        },
      },
    ],
  },
  global: {
    uiSchema: {
      "ui:before": { render: "NotificationsSettingsExtras" },
      enabled: { "ui:widget": "hidden" },
      email: { "ui:widget": "hidden" },
      ttl: { "ui:options": { enumI18nPrefix: "notificationTtl" } },
      cooldown: { "ui:widget": "hidden" },
      enabled_in_config: { "ui:widget": "hidden" },
    },
  },
  camera: {
    hiddenFields: ["enabled_in_config", "email", "ttl"],
  },
};

export default notifications;
