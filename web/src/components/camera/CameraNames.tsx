import { useTranslation } from "react-i18next";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import type { CameraConfig } from "@/types/frigateConfig";

/** Lists cameras in a sentence. */
export function CameraNames({ cameras }: { cameras: CameraConfig[] }) {
  const { i18n } = useTranslation();

  return new Intl.ListFormat(i18n.language)
    .formatToParts(
      cameras.map((camera) => resolveCameraName(undefined, camera)),
    )
    .map(({ type, value }, index) =>
      type === "element" ? (
        <span key={index} className="smart-capitalize">
          {value}
        </span>
      ) : (
        value
      ),
    );
}
