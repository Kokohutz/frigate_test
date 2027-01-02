import type { SectionConfigOverrides } from "./types";

const pictureSearch: SectionConfigOverrides = {
  base: {
    sectionDocs: "/usage/search",
    restartRequired: [],
    fieldOrder: ["enabled"],
    advancedFields: [],
    uiSchema: {
      enabled: {
        "ui:after": { render: "PictureLookers" },
      },
    },
  },
};

export default pictureSearch;
