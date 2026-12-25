import { useTranslation } from "react-i18next";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import { MetricsCard } from "@/components/card/MetricsCard";
import type { CameraCosts, ServerLoad, TuneUp } from "@/types/tuneUp";
import { formatShare, getLargestParts } from "@/utils/tuneUp";
import { CostBar, Swatch } from "./CostBar";

// percent of the server that a part of Frigate has to take to be listed by itself
const MIN_SHARE = 0.1;

const PARTS = ["video", "look", "follow"] as const;

/** The name, what it takes for each of the parts, and in total. */
const COLUMNS =
  "grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-3 sm:grid-cols-[minmax(0,1fr)_repeat(3,4.75rem)_3.25rem]";

type CostsCardProps = {
  tuneUp: TuneUp;
  server: ServerLoad;
};

/** What Frigate takes for each camera, and for everything else. */
export default function CostsCard({ tuneUp, server }: CostsCardProps) {
  const { t, i18n } = useTranslation(["views/system"]);
  const { cores } = server;
  const format = (cost: number) => formatShare(cost / cores, i18n.language);

  const cameras = Object.entries(tuneUp.cameras).sort(
    ([, a], [, b]) => getTotal(b) - getTotal(a),
  );
  const { parts, others } = getLargestParts(server.parts, MIN_SHARE * cores);
  // all bars are drawn to the same scale
  const max = Math.max(
    ...cameras.map(([, costs]) => getTotal(costs)),
    ...parts.map(([, cost]) => cost),
    others,
    // so that next to nothing doesn't look like a lot
    cores,
  );

  return (
    <MetricsCard
      title={t("tuneUp.costs.title")}
      description={t("tuneUp.costs.description")}
    >
      {cameras.length > 0 && (
        <>
          <div
            className={`${COLUMNS} mb-3 hidden text-right text-xs text-muted-foreground sm:grid`}
            aria-hidden
          >
            <span className="text-left">{t("tuneUp.costs.camera")}</span>
            {PARTS.map((part) => (
              <span
                key={part}
                className="flex items-center justify-end gap-1.5"
              >
                <Swatch part={part} />
                {t(`tuneUp.part.${part}`)}
              </span>
            ))}
            <span>{t("tuneUp.costs.total")}</span>
          </div>
          <ul className="flex flex-col gap-4">
            {cameras.map(([name, costs]) => (
              <CameraRow
                key={name}
                name={name}
                costs={costs}
                max={max}
                format={format}
              />
            ))}
          </ul>
        </>
      )}
      <ul className="mt-5 flex flex-col gap-2.5">
        {parts.map(([part, cost]) => (
          <PartRow
            key={part}
            name={t(`tuneUp.costs.part.${part}`, { defaultValue: part })}
            cost={cost}
            max={max}
            format={format}
          />
        ))}
        {others > 0 && (
          <PartRow
            name={t("tuneUp.costs.part.everythingElse")}
            cost={others}
            max={max}
            format={format}
          />
        )}
      </ul>
    </MetricsCard>
  );
}

function getTotal({ video, look, follow }: CameraCosts): number {
  return video + look + follow;
}

type RowProps = {
  max: number;
  format: (cost: number) => string;
};

function CameraRow({
  name,
  costs,
  max,
  format,
}: RowProps & { name: string; costs: CameraCosts }) {
  const { t, i18n } = useTranslation(["views/system"]);
  const { width, height, fps, rested_pct } = costs;

  const details = [
    ...(width && height
      ? [
          fps
            ? t("tuneUp.costs.stream", { width, height, fps: Math.round(fps) })
            : `${width}×${height}`,
        ]
      : []),
    ...(rested_pct
      ? [
          t("tuneUp.costs.rested", {
            share: formatShare(Math.round(rested_pct), i18n.language),
          }),
        ]
      : []),
  ];

  return (
    <li className="text-sm" data-testid={`camera-costs-${name}`}>
      <div className={COLUMNS}>
        <CameraNameLabel camera={name} className="truncate smart-capitalize" />
        <span className="order-1 text-right font-medium tabular-nums sm:order-last">
          {format(getTotal(costs))}
        </span>
        {PARTS.map((part) => (
          <span
            key={part}
            className="hidden text-right tabular-nums text-muted-foreground sm:inline"
          >
            <span className="sr-only">{t(`tuneUp.part.${part}`)} </span>
            {format(costs[part])}
          </span>
        ))}
      </div>
      <CostBar
        className="my-1.5"
        costs={PARTS.map((part) => [part, costs[part]])}
        max={max}
      />
      <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-muted-foreground">
        {PARTS.map((part) => (
          <span
            key={part}
            className="flex items-center gap-1.5 tabular-nums sm:hidden"
          >
            <Swatch part={part} />
            {t(`tuneUp.part.${part}`)} {format(costs[part])}
          </span>
        ))}
        {details.length > 0 && (
          <span className="tabular-nums">{details.join(" · ")}</span>
        )}
      </div>
    </li>
  );
}

function PartRow({
  name,
  cost,
  max,
  format,
}: RowProps & { name: string; cost: number }) {
  return (
    <li className="text-sm">
      <p className="flex justify-between gap-3">
        <span className="truncate">{name}</span>
        <span className="tabular-nums">{format(cost)}</span>
      </p>
      <CostBar className="mt-1 h-1" costs={[["rest", cost]]} max={max} />
    </li>
  );
}
