import { modelsInLocalMode } from "./local_mode";
import type { SectionConfigOverrides } from "./types";

type Provider = { provider?: string } | undefined;

const isRouter = (data: Provider) => data?.provider === "router";
const isAnthropic = (data: Provider) => data?.provider === "anthropic";
const isNoRouter = (data: Provider) => !isRouter(data);

const genai: SectionConfigOverrides = {
  base: {
    sectionDocs: "/configuration/genai/genai_config",
    messages: [modelsInLocalMode],
    advancedFields: ["*.base_url", "*.provider_options", "*.runtime_options"],
    // the jobs above the form say who looks at pictures for whom
    hiddenFields: ["genai.enabled_in_config", "*.pictures_by"],
    fieldDocs: {
      "*.router": "/configuration/genai/genai_router",
    },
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
          // a pool's accounts sit right under its provider
          "router",
          "anthropic_api",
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
      "*.anthropic_api": {
        "ui:widget": "claudeConnection",
        "ui:options": { appliesTo: isAnthropic, suppressDescription: true },
      },
      "*.api_key": {
        "ui:widget": "password",
        "ui:options": { size: "lg", appliesTo: isNoRouter },
      },
      "*.base_url": {
        "ui:options": { size: "lg", appliesTo: isNoRouter },
      },
      "*.model": {
        "ui:widget": "genaiModel",
        "ui:options": { size: "xs", appliesTo: isNoRouter },
      },
      "*.provider": {
        "ui:options": { size: "xs" },
      },
      "*.router": {
        "ui:options": { appliesTo: isRouter },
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
              "anthropic_api",
              "model",
              "api_key",
              "base_url",
              "limits",
              "*",
            ],
            anthropic_api: {
              "ui:widget": "claudeConnection",
              "ui:options": {
                appliesTo: isAnthropic,
                suppressDescription: true,
              },
            },
            api_key: { "ui:widget": "password", "ui:options": { size: "lg" } },
            base_url: { "ui:options": { size: "lg" } },
            provider_options: { "ui:field": "DictAsYamlField" },
            runtime_options: { "ui:field": "DictAsYamlField" },
          },
        },
      },
      "*.provider_options": {
        "ui:field": "DictAsYamlField",
        "ui:options": { appliesTo: isNoRouter },
      },
      "*.runtime_options": {
        "ui:field": "DictAsYamlField",
        "ui:options": { appliesTo: isNoRouter },
      },
    },
  },
};

export default genai;
