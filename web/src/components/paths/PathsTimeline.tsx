import { memo, useMemo } from "react";
import { useTranslation } from "react-i18next";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useTimeText } from "@/hooks/use-time-text";
import { Bin, isLongTime, labelTimes } from "@/lib/paths/bins";
import { KINDS } from "@/lib/paths/kinds";
import { TimeSpan } from "@/lib/paths/search";
import { cn } from "@/lib/utils";
import { KIND_BACKGROUND } from "./kindStyles";
import PartSlider from "./PartSlider";

const HOUR = 3600;
const DAY = 24 * HOUR;

/** In pixels. */
const HEIGHT = 56;
const MIN_HEIGHT = 2;
const LABEL_WIDTH = 72;
/** A label at the end needs so much of that at least. */
const LABEL_ROOM = 44;

type PathsTimelineProps = {
  bins: Bin[];
  /** How wide the timeline is, in pixels. */
  width: number;
  /** The part that's shown, all of the time if it's null. */
  part: TimeSpan | null;
  /** @param isDone Whether it will stay there for now */
  onPart: (part: TimeSpan | null, isDone: boolean) => void;
  timezone?: string;
};

/** Tells when it happened, and lets people choose a part of the time. */
function PathsTimeline({
  bins,
  width,
  part,
  onPart,
  timezone,
}: PathsTimelineProps) {
  const { t, i18n } = useTranslation(["views/paths"]);
  const timeText = useTimeText();
  const after = bins[0].start;
  const before = bins[bins.length - 1].end;
  const max = Math.max(...bins.map(({ total }) => total));
  const highest = bins.findIndex(({ total }) => total === max);
  const isLong = isLongTime(after, before);

  const labels = useMemo(
    () =>
      labelTimes(
        after,
        before,
        Math.max(1, width / LABEL_WIDTH),
        timezone,
      ).filter(
        (time) => ((before - time) / (before - after)) * width >= LABEL_ROOM,
      ),
    [after, before, width, timezone],
  );

  // the bars have moved on if the part was chosen some time ago
  const from = part ? nearestBar(bins, part.after) : 0;
  const to = part
    ? Math.max(from, nearestBar(bins, part.before - 1)) + 1
    : bins.length;

  const choose = (from: number, to: number, isDone: boolean) =>
    onPart(
      from === 0 && to === bins.length
        ? null
        : { after: bins[from].start, before: bins[to - 1].end },
      isDone,
    );

  const moment = (time: number) =>
    isLong
      ? t("time.onDay", {
          day: timeText(time, "day"),
          time: timeText(time, "minute"),
        })
      : timeText(time, "minute");

  const span = ({ start, end }: Bin) => {
    if (end - start > DAY + HOUR) {
      return t("time.span", {
        from: timeText(start, "day"),
        to: timeText(end - 1, "day"),
      });
    }

    return end - start >= DAY - HOUR
      ? timeText(start, "day")
      : t("time.span", { from: moment(start), to: timeText(end, "minute") });
  };

  return (
    <div className="select-none">
      <div className="relative h-4 text-xs tabular-nums text-muted-foreground">
        {max > 0 && (
          <span
            className="absolute -translate-x-1/2"
            style={{ left: `${((highest + 0.5) / bins.length) * 100}%` }}
            aria-hidden
          >
            {max.toLocaleString(i18n.language)}
          </span>
        )}
      </div>
      <div
        className="flex items-end gap-0.5"
        style={{ height: HEIGHT }}
        role="group"
        aria-label={t("timeline.title")}
      >
        {bins.map((bin, i) => {
          const isShown = from <= i && i < to;
          const isOnly = i === from && i === to - 1;

          return (
            <Tooltip key={bin.start} delayDuration={0}>
              <TooltipTrigger asChild>
                <button
                  className="flex h-full min-w-0 flex-1 flex-col justify-end gap-0.5 rounded-sm hover:bg-primary/10"
                  // the slider is the quicker way to do this with keys
                  tabIndex={-1}
                  aria-pressed={isOnly && bins.length > 1}
                  aria-label={t("timeline.bar", {
                    time: span(bin),
                    count: bin.total,
                  })}
                  onClick={() =>
                    isOnly
                      ? choose(0, bins.length, true)
                      : choose(i, i + 1, true)
                  }
                >
                  {KINDS.filter((kind) => bin.counts[kind] > 0).map((kind) => (
                    <span
                      key={kind}
                      className={cn(
                        "block w-full transition-opacity first:rounded-t-sm",
                        KIND_BACKGROUND[kind],
                        !isShown && "opacity-30",
                      )}
                      style={{
                        height: Math.max(
                          MIN_HEIGHT,
                          (bin.counts[kind] / max) * HEIGHT,
                        ),
                      }}
                    />
                  ))}
                </button>
              </TooltipTrigger>
              <TooltipContent>
                <div className="text-muted-foreground">{span(bin)}</div>
                {bin.total === 0 && t("timeline.nothing")}
                {KINDS.filter((kind) => bin.counts[kind] > 0).map((kind) => (
                  <div key={kind} className="flex items-center gap-2">
                    <span
                      className={cn("size-2 rounded-sm", KIND_BACKGROUND[kind])}
                    />
                    <span className="tabular-nums">
                      {t(`kinds.${kind}`, { count: bin.counts[kind] })}
                    </span>
                  </div>
                ))}
              </TooltipContent>
            </Tooltip>
          );
        })}
      </div>
      <PartSlider
        count={bins.length}
        from={from}
        to={to}
        onChange={choose}
        textAt={(edge) => moment(bins[edge]?.start ?? before)}
      />
      <div className="relative h-4 overflow-hidden text-xs tabular-nums text-muted-foreground">
        {labels.map((time) => (
          <span
            key={time}
            className="absolute whitespace-nowrap border-l border-border pl-1"
            style={{ left: `${((time - after) / (before - after)) * 100}%` }}
          >
            {timeText(time, isLong ? "day" : "hour")}
          </span>
        ))}
      </div>
    </div>
  );
}

export default memo(PathsTimeline);

/** Find the bar for a time. */
function nearestBar(bins: Bin[], time: number): number {
  const index = bins.findIndex(({ end }) => time < end);
  return index === -1 ? bins.length - 1 : index;
}
