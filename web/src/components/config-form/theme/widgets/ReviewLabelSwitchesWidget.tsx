// Review Label Switches Widget - For selecting review alert/detection labels via switches.
// Combines object labels (from objects.track) and the labels of sounds (from
// sounds.listen and audio.listen) since review labels can include both types.
import type { WidgetProps } from "@rjsf/utils";
import { SwitchesWidget } from "./SwitchesWidget";
import type { FormContext } from "./SwitchesWidget";
import { getSoundLabels, isAlwaysAlert, isSound } from "@/lib/sounds";
import { getTranslatedLabel } from "@/utils/i18n";
import type { FrigateConfig } from "@/types/frigateConfig";
import type { JsonObject } from "@/types/configForm";

function getReviewLabels(context: FormContext): string[] {
  const labels = new Set<string>();
  const fullConfig = context.fullConfig as FrigateConfig | undefined;
  const fullCameraConfig = context.fullCameraConfig;

  // Object labels from tracked objects (camera-level, falling back to global)
  const trackLabels =
    fullCameraConfig?.objects?.track ?? fullConfig?.objects?.track;
  if (Array.isArray(trackLabels)) {
    trackLabels.forEach((label: string) => labels.add(label));
  }

  // Sounds, apart from those that are always alerts
  const hearing = fullCameraConfig ?? fullConfig;
  getSoundLabels(hearing ?? {})
    .filter((label) => !isAlwaysAlert(hearing ?? {}, label))
    .forEach((label) => labels.add(label));

  // Include any labels already in the review form data (alerts + detections)
  // so that previously saved labels remain visible even if tracking config changed
  if (context.formData && typeof context.formData === "object") {
    const formData = context.formData as JsonObject;
    for (const section of ["alerts", "detections"] as const) {
      const sectionData = formData[section];
      if (sectionData && typeof sectionData === "object") {
        const sectionLabels = (sectionData as JsonObject).labels;
        if (Array.isArray(sectionLabels)) {
          sectionLabels.forEach((label) => {
            if (typeof label === "string") {
              labels.add(label);
            }
          });
        }
      }
    }
  }

  return [...labels].sort();
}

function getReviewLabelDisplayName(
  label: string,
  context?: FormContext,
): string {
  const hearing =
    context?.fullCameraConfig ??
    (context?.fullConfig as FrigateConfig | undefined);
  return getTranslatedLabel(
    label,
    isSound(hearing ?? {}, label) ? "audio" : "object",
  );
}

export function ReviewLabelSwitchesWidget(props: WidgetProps) {
  return (
    <SwitchesWidget
      {...props}
      options={{
        ...props.options,
        getEntities: getReviewLabels,
        getDisplayLabel: getReviewLabelDisplayName,
        i18nKey: "reviewLabels",
        allowCustomEntries: true,
        listClassName:
          "relative max-h-none overflow-visible md:max-h-64 md:overflow-y-auto md:overscroll-contain md:scrollbar-container",
      }}
    />
  );
}
