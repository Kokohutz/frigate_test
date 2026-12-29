import { useTranslation } from "react-i18next";
import type { CameraConfig } from "@/types/frigateConfig";

/** Tells what the server has found out about the time shift of a camera. */
export function MeasuredShift({ camera }: { camera?: CameraConfig }) {
  const { t } = useTranslation(["views/explore"]);
  const measured = camera?.measured_shift;

  if (!measured) {
    return t("trackingDetails.annotationSettings.offset.notMeasured");
  }

  const offset = `${measured.offset > 0 ? "+" : ""}${measured.offset}`;
  return t("trackingDetails.annotationSettings.offset.measured", {
    offset,
    count: measured.objects,
  });
}
