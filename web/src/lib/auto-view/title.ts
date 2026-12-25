import { t } from "i18next";
import { ReviewSegment } from "@/types/review";
import { getTranslatedLabel } from "@/utils/i18n";
import { formatList } from "@/utils/stringUtil";
import { Happening } from "./happenings";

/** Who it is, or else what it is. */
export function titleOf({
  kind,
  label,
  name,
}: Pick<Happening, "kind" | "label" | "name">): string {
  if (name) {
    return name;
  }

  switch (kind) {
    case "sound":
      return getTranslatedLabel(label, "audio");
    case "event":
      // another system has named it
      return label || t("autoView.event", { ns: "views/live" });
    default:
      return getTranslatedLabel(label);
  }
}

/** Tell who and what was there at that time. */
export function titleOfReview({ data }: ReviewSegment): string {
  const names = data.sub_labels ?? [];
  const labels = data.objects
    // a name says more
    .filter((label) => !label.endsWith("-verified"))
    .map((label) => getTranslatedLabel(label));
  const sounds = data.audio.map((label) => getTranslatedLabel(label, "audio"));

  return formatList([...new Set([...names, ...labels, ...sounds])]);
}
