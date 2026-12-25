import { useState } from "react";
import axios from "axios";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button, buttonVariants } from "@/components/ui/button";
import CalledNormal from "@/components/unusual/CalledNormal";
import UsualHours from "@/components/unusual/UsualHours";
import { useCameraFriendlyName } from "@/hooks/use-camera-friendly-name";
import { CameraHabits, useHabits } from "@/hooks/use-habits";
import { daysKnown } from "@/lib/usual-hours";
import { isReplayCamera } from "@/utils/cameraUtil";
import type { SectionRendererProps } from "./registry";

// it takes some seconds to read what's already known when a camera is new
const REFRESH_INTERVAL = 10_000;

/** What's known about what usually happens in front of the cameras. */
export default function UsualActivity({ formContext }: SectionRendererProps) {
  const { habits } = useHabits(REFRESH_INTERVAL);

  if (!habits) {
    return null;
  }

  const { cameraName } = formContext ?? {};

  if (cameraName) {
    const known = habits[cameraName];
    // goes by what is running, which the form only matches once it is saved
    return known?.enabled && <OneCamera camera={cameraName} known={known} />;
  }

  return (
    <AllCameras
      known={Object.entries(habits).flatMap(([camera, known]) =>
        known.enabled && !isReplayCamera(camera) ? [known] : [],
      )}
    />
  );
}

/** Whether there's a kind of objects of which it can tell what's unusual. */
function isKnown({ ready, days_needed, objects }: CameraHabits): boolean {
  return (
    ready &&
    Object.values(objects).some((habit) => daysKnown(habit) >= days_needed)
  );
}

function AllCameras({ known }: { known: CameraHabits[] }) {
  const { t } = useTranslation(["views/settings"]);
  const ready = known.filter(isKnown).length;
  const learning = known.length - ready;

  if (known.length === 0) {
    return null;
  }

  return (
    <p className="text-sm tabular-nums text-primary-variant">
      {ready > 0 && t("usualActivity.cameras.known", { count: ready })}{" "}
      {learning > 0 && t("usualActivity.cameras.learning", { count: learning })}
    </p>
  );
}

function OneCamera({ camera, known }: { camera: string; known: CameraHabits }) {
  const { t } = useTranslation(["views/settings"]);
  const { startAnew } = useHabits();
  const cameraName = useCameraFriendlyName(camera);
  const [isBusy, setIsBusy] = useState(false);

  const showError = (error: unknown) => {
    const message =
      (axios.isAxiosError(error) && error.response?.data?.message) ||
      String(error);
    toast.error(t("usualActivity.failed", { error: message }), {
      position: "top-center",
    });
  };
  const forget = () => {
    setIsBusy(true);
    startAnew(camera)
      .catch(showError)
      .finally(() => setIsBusy(false));
  };

  if (!known.ready) {
    return (
      <p className="flex items-center gap-2 text-sm text-primary-variant">
        <ActivityIndicator className="size-4" />
        {t("usualActivity.reading")}
      </p>
    );
  }

  return (
    <div className="flex max-w-2xl flex-col gap-5 pt-2">
      <UsualHours objects={known.objects} daysNeeded={known.days_needed} />
      <CalledNormal objects={known.objects} onError={showError} />
      <AlertDialog>
        <AlertDialogTrigger asChild>
          <Button
            className="self-start"
            variant="outline"
            size="sm"
            disabled={isBusy}
          >
            {t("usualActivity.startAnew.button")}
          </Button>
        </AlertDialogTrigger>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {t("usualActivity.startAnew.title", { camera: cameraName })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {t("usualActivity.startAnew.description", {
                count: known.days_needed,
              })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>
              {t("button.cancel", { ns: "common" })}
            </AlertDialogCancel>
            <AlertDialogAction
              className={buttonVariants({ variant: "destructive" })}
              onClick={forget}
            >
              {t("usualActivity.startAnew.confirm")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
