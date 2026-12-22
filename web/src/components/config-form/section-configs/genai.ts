import type { SectionConfigOverrides } from "./types";

const genai: SectionConfigOverrides = {
  base: {
    sectionDocs: "/configuration/genai/genai_config",
    advancedFields: ["*.base_url", "*.provider_options", "*.runtime_options"],
    hiddenFields: ["genai.enabled_in_config"],
    restartRequired: [],
    uiSchema: {
      "ui:options": { disableNestedCard: true },
      "*": {
        "ui:options": {
          disableNestedCard: true,
          additionalPropertyKeyLabel:
            "configForm.additionalProperties.providerNameLabel",
          additionalPropertyKeyPlaceholder:
            "configForm.additionalProperties.providerNamePlaceholder",
          additionalPropertyKeyPattern: "^[a-zA-Z0-9_-]+$",
          preventKeyRename: true,
        },
        "ui:order": [
          "provider",
          // a pool's accounts sit right under its provider; the single
          // provider fields below are unused by a router
          "router",
          "api_key",
          "base_url",
          "model",
          "provider_options",
          "runtime_options",
          "*",
        ],
      },
      "*.roles": {
        "ui:widget": "genaiRoles",
      },
      "*.api_key": {
        "ui:widget": "password",
        "ui:options": { size: "lg" },
      },
      "*.base_url": {
        "ui:options": { size: "lg" },
      },
      "*.model": {
        "ui:widget": "genaiModel",
        "ui:options": { size: "xs" },
      },
      "*.provider": {
        "ui:options": { size: "xs" },
      },
      "*.router": {
        accounts: {
          items: {
            "ui:options": {
              itemTitleField: "name",
              itemSubtitleFields: ["provider", "model"],
            },
            "ui:order": [
              "name",
              "enabled",
              "provider",
              "model",
              "api_key",
              "base_url",
              "limits",
              "*",
            ],
            api_key: { "ui:widget": "password", "ui:options": { size: "lg" } },
            base_url: { "ui:options": { size: "lg" } },
            provider_options: { "ui:field": "DictAsYamlField" },
            runtime_options: { "ui:field": "DictAsYamlField" },
          },
        },
      },
      "*.provider_options": {
        "ui:field": "DictAsYamlField",
      },
      "*.runtime_options": {
        "ui:field": "DictAsYamlField",
      },
    },
  },
};

export default genai;
