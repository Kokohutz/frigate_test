import { useTranslation } from "react-i18next";
import { LuCheck, LuPersonStanding, LuPlus } from "react-icons/lu";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { baseUrl } from "@/api/baseUrl";
import TimeAgo from "@/components/dynamic/TimeAgo";
import { Skeleton } from "@/components/ui/skeleton";
import { resolveCameraName } from "@/hooks/use-camera-friendly-name";
import { useTimezone } from "@/hooks/use-date-utils";
import { noticesPackages } from "@/lib/packages";
import { canSearchByWords, searchesWithDevices } from "@/lib/search";
import { readsPlates } from "@/lib/plates";
import { cn } from "@/lib/utils";
import type { Event } from "@/types/event";
import type { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import type { ReviewSummary } from "@/types/review";
import { getTranslatedLabel } from "@/utils/i18n";
import { capitalizeAll } from "@/utils/stringUtil";
import Station from "./Station";

const SUMMARY_INTERVAL = 30_000;
const LATEST_INTERVAL = 10_000;
/** Two rows of pictures. */
const LATEST = 8;

type FoundStationProps = {
  config?: FrigateConfig;
  cameras: CameraConfig[];
};

/** What came out of the search, and what else is done with it. */
export default function FoundStation({ config, cameras }: FoundStationProps) {
  const { t } = useTranslation(["views/pipeline"]);

  return (
    <Station
      area="found"
      icon={LuPersonStanding}
      title={t("found.title")}
      to="/review"
      settings={{
        to: "/settings?page=globalObjects",
        text: t("found.settings"),
      }}
    >
      <Counts config={config} />
      <Latest config={config} />
      {config && <Steps config={config} cameras={cameras} />}
    </Station>
  );
}

function Counts({ config }: { config?: FrigateConfig }) {
  const { t, i18n } = useTranslation(["views/pipeline"]);
  const timezone = useTimezone(config);
  const { data: summary } = useSWR<ReviewSummary>(
    timezone ? ["review/summary", { timezone }] : null,
    { refreshInterval: SUMMARY_INTERVAL, revalidateOnFocus: false },
  );
  // it's empty for those who may not see any camera
  const alerts = summary?.last24Hours?.total_alert ?? 0;
  const detections = summary?.last24Hours?.total_detection ?? 0;

  if (!summary) {
    return <Skeleton className="h-14 w-full rounded-lg" />;
  }

  return (
    <div>
      <ul className="flex flex-wrap gap-x-5">
        {[
          {
            count: alerts,
            text: t("found.alert", { count: alerts }),
            color: "bg-severity_alert",
          },
          {
            count: detections,
            text: t("found.detection", { count: detections }),
            color: "bg-severity_detection",
          },
        ].map(({ count, text, color }) => (
          <li key={color} className="flex items-baseline gap-1.5">
            <span className="text-3xl font-semibold tabular-nums text-primary">
              {count.toLocaleString(i18n.language)}
            </span>
            <span className="flex items-center gap-1.5 text-muted-foreground">
              <span aria-hidden className={cn("size-2 rounded-[3px]", color)} />
              {text}
            </span>
          </li>
        ))}
      </ul>
      <p className="text-xs text-muted-foreground">{t("found.since")}</p>
    </div>
  );
}

function Latest({ config }: { config?: FrigateConfig }) {
  const { t } = useTranslation(["views/pipeline"]);
  const { data: events } = useSWR<Event[]>(
    ["events", { limit: LATEST, include_thumbnails: 0 }],
    { refreshInterval: LATEST_INTERVAL, revalidateOnFocus: false },
  );

  if (!events) {
    return <Skeleton className="h-32 w-full rounded-lg" />;
  }

  if (events.length === 0) {
    return (
      <p className="text-pretty text-muted-foreground">{t("found.nothing")}</p>
    );
  }

  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-xs text-muted-foreground">{t("found.latest")}</h3>
      <ul className="grid grid-cols-4 gap-2">
        {events.map(({ id, label, sub_label, camera, start_time }) => {
          const text = t("found.object", {
            label: capitalizeAll(sub_label ?? getTranslatedLabel(label)),
            camera: capitalizeAll(resolveCameraName(config, camera)),
          });

          return (
            <li key={id} className="min-w-0">
              <Link
                to={`/explore?event_id=${id}`}
                title={text}
                className="group block rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected"
              >
                <img
                  className="aspect-square w-full rounded-lg bg-black object-contain transition-opacity duration-200 group-hover:opacity-80"
                  src={`${baseUrl}api/events/${id}/thumbnail.webp`}
                  alt={text}
                  loading="lazy"
                />
                <span className="mt-0.5 block truncate text-center text-xs tabular-nums text-muted-foreground">
                  <TimeAgo time={start_time * 1000} dense />
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

type StepsProps = {
  config: FrigateConfig;
  cameras: CameraConfig[];
};

/** What Frigate can find out about somebody or something afterwards. */
function Steps({ config, cameras }: StepsProps) {
  const { t } = useTranslation(["views/pipeline"]);
  const steps = [
    {
      name: t("found.step.people"),
      isOn: config.people?.enabled || config.face_recognition.enabled,
      page: "recognition",
    },
    {
      name: t("found.step.plates"),
      isOn: readsPlates(config) || config.lpr.enabled,
      page: "globalPlates",
    },
    {
      name: t("found.step.packages"),
      isOn: noticesPackages(config),
      page: "globalPackages",
    },
    {
      name: t("found.step.descriptions"),
      isOn:
        Object.values(config.genai ?? {}).some(({ roles }) =>
          roles.includes("descriptions"),
        ) &&
        cameras.some(
          ({ objects, review }) =>
            objects.genai.enabled || review.genai?.enabled,
        ),
      page: "integrationGenerativeAi",
    },
    {
      name: t("found.step.search"),
      isOn: canSearchByWords(config),
      page:
        config.semantic_search.enabled && !searchesWithDevices(config)
          ? "integrationSemanticSearch"
          : "globalPictureSearch",
    },
    {
      name: t("found.step.classes"),
      isOn:
        config.classification.bird.enabled ||
        Object.values(config.classification.custom).some(
          ({ enabled }) => enabled,
        ),
      page: "integrationObjectClassification",
    },
    {
      name: t("found.step.unusual"),
      isOn: cameras.some(({ review }) => review.unusual?.enabled),
      page: "globalReview",
    },
  ];

  return (
    <div className="flex flex-col gap-2">
      <h3 className="text-xs text-muted-foreground">{t("found.steps")}</h3>
      <ul className="flex flex-wrap gap-1.5">
        {steps.map(({ name, isOn, page }) => {
          const Icon = isOn ? LuCheck : LuPlus;

          return (
            <li key={page}>
              <Link
                to={`/settings?page=${page}`}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs transition-colors duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected",
                  isOn
                    ? "border-transparent bg-secondary text-primary hover:bg-secondary/80"
                    : "border-dashed border-muted-foreground/50 text-muted-foreground hover:border-muted-foreground hover:text-primary",
                )}
              >
                <Icon aria-hidden className="size-3 shrink-0" />
                {name}
                {!isOn && <span className="sr-only">{t("found.isOff")}</span>}
              </Link>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
