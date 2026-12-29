import { useTranslation } from "react-i18next";
import AutoUpdatingCameraImage from "@/components/camera/AutoUpdatingCameraImage";
import { type MotionTrial, useMotionTrial } from "@/hooks/use-motion-trial";
import type { CameraConfig } from "@/types/frigateConfig";
import type { SectionRendererProps } from "./registry";

const SHOW_MOTION = new URLSearchParams({ motion: "1" });

/** What a camera takes for motion right now, with the settings of the form. */
export default function MotionPreview({ formContext }: SectionRendererProps) {
  const camera = formContext?.fullCameraConfig;

  // a profile may count at another time, so it can't be seen now
  if (!camera?.enabled || formContext?.isProfile) {
    return null;
  }

  return (
    <Preview
      camera={camera}
      wanted={pick(formContext?.formData)}
      saved={pick(formContext?.baselineFormData)}
    />
  );
}

function pick(motion: unknown): MotionTrial {
  const { threshold, contour_area, improve_contrast } = motion as MotionTrial;
  return { threshold, contour_area: contour_area ?? 0, improve_contrast };
}

type PreviewProps = {
  camera: CameraConfig;
  wanted: MotionTrial;
  saved: MotionTrial;
};

function Preview({ camera, wanted, saved }: PreviewProps) {
  const { t } = useTranslation(["views/settings"]);
  const { threshold, contour_area, improve_contrast } = wanted;
  const isChanged =
    threshold !== saved.threshold ||
    contour_area !== saved.contour_area ||
    improve_contrast !== saved.improve_contrast;
  useMotionTrial(camera.name, isChanged ? wanted : null);

  const { width, height } = camera.detect;
  const ratio = width / height;

  return (
    <>
      {/* stays in sight next to whatever is changed */}
      <div className="sticky top-0 z-10 bg-background pb-2">
        <div
          className="max-w-full overflow-hidden rounded-lg"
          style={{ aspectRatio: ratio, width: `calc(40dvh * ${ratio})` }}
        >
          <AutoUpdatingCameraImage
            camera={camera.name}
            searchParams={SHOW_MOTION}
            showFps={false}
            className="size-full"
            cameraClasses="relative flex size-full justify-center"
          />
        </div>
      </div>
      <p className="max-w-prose text-pretty pb-4 text-sm text-muted-foreground">
        {t("motionPreview")}
      </p>
    </>
  );
}
