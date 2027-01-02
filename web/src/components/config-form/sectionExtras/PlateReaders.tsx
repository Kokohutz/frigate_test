import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  LuCar,
  LuMonitorSmartphone,
  LuMoon,
  LuRectangleEllipsis,
} from "react-icons/lu";
import { Link } from "react-router-dom";
import { Trouble } from "@/components/detection/HelpObstacle";
import PlatesProgress from "@/components/plates/PlatesProgress";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { usePlatesSettings, usePlatesState } from "@/hooks/use-plates";
import { linkToPlates } from "@/lib/people";
import { looksForVehicles } from "@/lib/plates";
import { Line, LINE_LINK } from "./Line";
import type { SectionRendererProps } from "./registry";

/** Who reads the plates, what happens when nobody is there, and where they are. */
export default function PlateReaders({ formContext }: SectionRendererProps) {
  const { t } = useTranslation(["views/settings"]);
  const state = usePlatesState();
  const config = formContext?.fullConfig;
  const isForCamera = !!formContext?.cameraName;

  if (!config || !formContext.formData?.enabled || state === null) {
    return null;
  }

  if (!state) {
    return (
      <div className="flex max-w-prose flex-col gap-3">
        <Skeleton className="h-5 w-4/5" />
        <Skeleton className="h-5 w-3/5" />
      </div>
    );
  }

  const isModalReading =
    config.modal?.enabled && config.modal.recordings && !config.local_mode;

  return (
    <ul className="flex w-full max-w-prose flex-col gap-3 text-sm text-primary-variant">
      {!looksForVehicles(config) && <NoVehicles />}
      {!state.available ? (
        <Line icon={LuMonitorSmartphone}>{t("plates.noModel")}</Line>
      ) : (
        !isForCamera &&
        state.enabled && (
          <>
            <Line icon={LuMonitorSmartphone}>
              <PlatesProgress state={state} />
            </Line>
            <Line icon={LuMoon}>
              {t(isModalReading ? "plates.away.modal" : "plates.away.nobody")}{" "}
              {!isModalReading && !config.local_mode && (
                <Link className={LINE_LINK} to="/settings?page=systemModal">
                  {t("plates.away.useModal")}
                </Link>
              )}
            </Line>
          </>
        )
      )}
      {state.available && (
        <Line icon={LuRectangleEllipsis}>
          <Link className={LINE_LINK} to={linkToPlates()}>
            {t("plates.show")}
          </Link>
        </Line>
      )}
    </ul>
  );
}

/** There's nothing to read as long as no camera looks for vehicles. */
function NoVehicles() {
  const { t } = useTranslation(["views/settings"]);
  const { turn } = usePlatesSettings();
  const [isBusy, setIsBusy] = useState(false);

  return (
    <Line icon={LuCar}>
      <Trouble text={t("plates.noVehicles.text")}>
        <Button
          size="sm"
          variant="select"
          disabled={isBusy}
          onClick={() => {
            setIsBusy(true);
            void turn(true).finally(() => setIsBusy(false));
          }}
        >
          {t("plates.noVehicles.button")}
        </Button>
      </Trouble>
    </Line>
  );
}
