import { useTranslation } from "react-i18next";
import {
  LuMonitorSmartphone,
  LuMoon,
  LuPackage,
  LuPersonStanding,
} from "react-icons/lu";
import { Link } from "react-router-dom";
import Helpers from "@/components/detection/Helpers";
import { Trouble } from "@/components/detection/HelpObstacle";
import TellMe from "@/components/messages/TellMe";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { usePackageFinders, usePackagesState } from "@/hooks/use-packages";
import { makeRule } from "@/lib/messages/rules";
import { PACKAGES } from "@/lib/packages";
import type { PackagesState } from "@/types/packages";
import { Line, LINE_LINK } from "./Line";
import type { SectionRendererProps } from "./registry";

/** Who notices packages, what happens when nobody is there, and what was found. */
export default function PackageFinders({ formContext }: SectionRendererProps) {
  const { t } = useTranslation(["views/settings"]);
  const state = usePackagesState();
  const config = formContext?.fullConfig;
  const camera = formContext?.cameraName;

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

  if (!state.available) {
    return (
      <ul className="w-full max-w-prose text-sm text-primary-variant">
        <Line icon={LuMonitorSmartphone}>{t("packages.noModel")}</Line>
      </ul>
    );
  }

  const isModalLooking =
    config.modal?.enabled && config.modal.recordings && !config.local_mode;
  const looksForPeople = Object.values(config.cameras).some(
    ({ enabled, detect, objects }) =>
      enabled && detect.enabled && objects.track.includes("person"),
  );
  const found = new URLSearchParams({ labels: PACKAGES.join(",") });

  if (camera) {
    found.set("cameras", camera);
  }

  return (
    <div className="flex w-full max-w-prose flex-col items-start gap-3">
      <ul className="flex w-full flex-col gap-3 text-sm text-primary-variant">
        {!looksForPeople && (
          <Line icon={LuPersonStanding}>
            <Trouble text={t("packages.noPeople")}>
              <Button asChild size="sm" variant="select">
                <Link to="/settings?page=globalObjects">
                  {t("packages.lookForPeople")}
                </Link>
              </Button>
            </Trouble>
          </Line>
        )}
        {!camera && state.enabled && (
          <>
            <Line icon={LuMonitorSmartphone}>
              <Progress state={state} />
            </Line>
            <Line icon={LuMoon}>
              {t(
                isModalLooking ? "packages.away.modal" : "packages.away.nobody",
              )}{" "}
              {!isModalLooking && !config.local_mode && (
                <Link className={LINE_LINK} to="/settings?page=systemModal">
                  {t("packages.away.useModal")}
                </Link>
              )}
            </Line>
          </>
        )}
        <Line icon={LuPackage}>
          <Link className={LINE_LINK} to={`/explore?${found}`}>
            {t("packages.show")}
          </Link>
        </Line>
      </ul>
      {state.enabled && (
        <TellMe
          about="package"
          className="-ml-3 gap-3"
          rule={makeRule({
            objects: PACKAGES,
            cameras: camera ? [camera] : [],
          })}
        />
      )}
    </div>
  );
}

/** How many visits still wait, and who checks them. */
function Progress({ state }: { state: PackagesState }) {
  const { t } = useTranslation(["views/settings"]);
  const { canHelp, ...finders } = usePackageFinders(state);
  const isAnybodyAtIt = finders.others > 0 || finders.isAtModal;

  return (
    <div className="flex flex-col gap-2">
      <p className="tabular-nums">
        {state.waiting > 0
          ? t("packages.waiting", { count: state.waiting })
          : t("packages.done")}
      </p>
      {!canHelp && !isAnybodyAtIt ? (
        <p className="text-pretty text-muted-foreground">
          {t("packages.phone")}
        </p>
      ) : (
        state.waiting > 0 && <Helpers {...finders} />
      )}
    </div>
  );
}
