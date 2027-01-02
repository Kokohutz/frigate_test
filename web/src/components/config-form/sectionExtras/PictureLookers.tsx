import { useTranslation } from "react-i18next";
import { LuMonitorSmartphone, LuMoon, LuSearch } from "react-icons/lu";
import { Link } from "react-router-dom";
import Helpers from "@/components/detection/Helpers";
import { Skeleton } from "@/components/ui/skeleton";
import {
  usePictureLookers,
  usePictureSearch,
} from "@/hooks/use-picture-search";
import type { PictureSearchState } from "@/types/pictureSearch";
import { Line, LINE_LINK } from "./Line";
import type { SectionRendererProps } from "./registry";

/** Who looks at saved pictures, what happens when nobody is there, and where to search. */
export default function PictureLookers({ formContext }: SectionRendererProps) {
  const { t } = useTranslation(["views/settings"]);
  const state = usePictureSearch();
  const config = formContext?.fullConfig;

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
        <Line icon={LuMonitorSmartphone}>{t("pictureSearch.noModel")}</Line>
      </ul>
    );
  }

  // it isn't saved yet
  if (!state.enabled) {
    return null;
  }

  const isModalLooking =
    config.modal?.enabled && config.modal.recordings && !config.local_mode;

  return (
    <ul className="flex w-full max-w-prose flex-col gap-3 text-sm text-primary-variant">
      <Line icon={LuMonitorSmartphone}>
        <Progress state={state} />
      </Line>
      <Line icon={LuMoon}>
        {t(
          isModalLooking
            ? "pictureSearch.away.modal"
            : "pictureSearch.away.nobody",
        )}{" "}
        {!isModalLooking && !config.local_mode && (
          <Link className={LINE_LINK} to="/settings?page=systemModal">
            {t("pictureSearch.away.useModal")}
          </Link>
        )}
      </Line>
      <Line icon={LuSearch}>
        <Link className={LINE_LINK} to="/explore">
          {t("pictureSearch.search")}
        </Link>
      </Line>
    </ul>
  );
}

/** How many pictures can be found, how many still wait, and who looks at them. */
function Progress({ state }: { state: PictureSearchState }) {
  const { t, i18n } = useTranslation(["views/settings"]);
  const { canHelp, ...lookers } = usePictureLookers(state);
  const isAnybodyAtIt = lookers.others > 0 || lookers.isAtModal;
  const count = (key: string, count: number) =>
    t(key, { count, number: count.toLocaleString(i18n.language) });

  return (
    <div className="flex flex-col gap-2">
      <p className="tabular-nums">
        {count("pictureSearch.done", state.done)}{" "}
        {state.waiting > 0 && count("pictureSearch.waiting", state.waiting)}
      </p>
      {state.waiting > 0 &&
        (canHelp || isAnybodyAtIt ? (
          <Helpers {...lookers} />
        ) : (
          <p className="text-pretty text-muted-foreground">
            {t("pictureSearch.phone")}
          </p>
        ))}
    </div>
  );
}
