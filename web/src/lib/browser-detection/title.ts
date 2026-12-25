import { getTranslatedLabel } from "@/utils/i18n";
import { TrackedObject } from "./tracker";

/** Who it is, or else what it is. */
export function titleOf({
  label,
  name,
}: Pick<TrackedObject, "label" | "name">): string {
  return name ?? getTranslatedLabel(label);
}
