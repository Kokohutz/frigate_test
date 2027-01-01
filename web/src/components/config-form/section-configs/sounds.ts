import type { SectionConfigOverrides } from "./types";

const sounds: SectionConfigOverrides = {
  base: {
    sectionDocs: "/usage/sounds",
    restartRequired: [],
    fieldOrder: ["enabled", "listen"],
    advancedFields: [],
    uiSchema: {
      enabled: {
        "ui:after": { render: "SoundListeners" },
      },
      listen: {
        "ui:widget": "soundSwitches",
        "ui:options": { forceSplitLayout: true },
      },
    },
  },
};

export default sounds;
