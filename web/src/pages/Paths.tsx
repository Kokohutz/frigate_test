import { useEffect, useMemo } from "react";
import { DateRange } from "react-day-picker";
import { useTranslation } from "react-i18next";
import { IoMdArrowRoundBack } from "react-icons/io";
import { LuCircleHelp } from "react-icons/lu";
import { useNavigate } from "react-router-dom";
import useSWR from "swr";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import { CalendarRangeFilterButton } from "@/components/filter/CalendarFilterButton";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import Heading from "@/components/ui/heading";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
} from "@/components/ui/select";
import { Toaster } from "@/components/ui/sonner";
import { useAllowedCameras } from "@/hooks/use-allowed-cameras";
import { useTimezone } from "@/hooks/use-date-utils";
import { useDocDomain } from "@/hooks/use-doc-domain";
import { usePathsAddress } from "@/hooks/use-paths-address";
import { startOfDay } from "@/lib/paths/bins";
import { TimeSpan } from "@/lib/paths/search";
import { FrigateConfig } from "@/types/frigateConfig";
import PathsView from "@/views/paths/PathsView";

/** Where everybody went in the picture of a camera. */
export default function Paths() {
  const { t } = useTranslation(["views/paths"]);
  const navigate = useNavigate();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const timezone = useTimezone(config);
  const allowedCameras = useAllowedCameras();
  const { getLocaleDocUrl } = useDocDomain();
  const [state, update] = usePathsAddress();

  useEffect(() => {
    document.title = t("documentTitle");
  }, [t]);

  const cameras = useMemo(
    () =>
      Object.values(config?.cameras ?? {})
        .filter(
          ({ name, enabled_in_config, ui }) =>
            enabled_in_config &&
            ui.review !== false &&
            allowedCameras.includes(name),
        )
        .sort((a, b) => a.ui.order - b.ui.order),
    [config, allowedCameras],
  );
  const camera =
    cameras.find(({ name }) => name === state.camera) ??
    // the others have nobody to show
    cameras.find(({ detect }) => detect.enabled) ??
    cameras[0];

  if (!config) {
    return (
      <ActivityIndicator className="absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2" />
    );
  }

  return (
    <div className="flex size-full flex-col px-2 pb-2">
      <Toaster position="top-center" closeButton={true} />
      <div className="flex h-12 shrink-0 items-center gap-2">
        {window.history.state?.idx > 0 && (
          <Button
            className="flex items-center gap-2.5 rounded-lg"
            aria-label={t("label.back", { ns: "common" })}
            size="sm"
            onClick={() => navigate(-1)}
          >
            <IoMdArrowRoundBack className="size-5 text-secondary-foreground" />
          </Button>
        )}
        <Heading as="h3" className="my-0 max-sm:sr-only">
          {t("title")}
        </Heading>
        {camera && (
          <Select
            value={camera.name}
            onValueChange={(name) =>
              update({
                ...{ camera: name, labels: [], shape: null, side: null },
                played: null,
              })
            }
          >
            <SelectTrigger
              className="h-9 w-auto min-w-0 gap-2 border-0 bg-secondary sm:ml-2"
              aria-label={t("camera")}
            >
              <span className="truncate smart-capitalize">
                <CameraNameLabel camera={camera.name} />
              </span>
            </SelectTrigger>
            <SelectContent>
              {cameras.map(({ name }) => (
                <SelectItem
                  key={name}
                  className="cursor-pointer smart-capitalize"
                  value={name}
                >
                  <CameraNameLabel camera={name} />
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {/* on a phone, there's only room for it in the menu */}
          <Button
            asChild
            variant="ghost"
            size="icon"
            className="size-8 text-muted-foreground max-sm:hidden"
          >
            <a
              href={getLocaleDocUrl("usage/paths")}
              target="_blank"
              rel="noreferrer"
              aria-label={t("guide")}
              title={t("guide")}
            >
              <LuCircleHelp className="size-4" />
            </a>
          </Button>
          <CalendarRangeFilterButton
            range={toRange(state.days)}
            defaultText={t("calendarFilter.last24Hours", {
              ns: "views/events",
            })}
            updateSelectedRange={(range) =>
              update({
                days: toDays(range, timezone),
                part: null,
                played: null,
              })
            }
          />
        </div>
      </div>
      {camera ? (
        <PathsView
          key={camera.name}
          camera={camera}
          state={state}
          update={update}
        />
      ) : (
        <p className="m-auto text-muted-foreground">{t("message.noCamera")}</p>
      )}
    </div>
  );
}

function toRange(days: TimeSpan | null): DateRange | undefined {
  return days
    ? {
        from: new Date(days.after * 1000),
        // the calendar means days, and this is already the start of the next one
        to: new Date(days.before * 1000 - 1),
      }
    : undefined;
}

/** From the start of the first day to the end of the last one. */
function toDays(
  range: DateRange | undefined,
  timezone: string | undefined,
): TimeSpan | null {
  if (!range?.from) {
    return null;
  }

  const last = range.to ?? range.from;
  return {
    after: startOfDay(range.from.getTime() / 1000, timezone),
    before: startOfDay(last.getTime() / 1000, timezone, 1),
  };
}
