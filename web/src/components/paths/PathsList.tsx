import { memo, ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuCheck, LuHistory, LuImage, LuUserPen } from "react-icons/lu";
import { Link } from "react-router-dom";
import { baseUrl } from "@/api/baseUrl";
import NamePicker from "@/components/names/NamePicker";
import { Button } from "@/components/ui/button";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { REASON_ICONS } from "@/components/unusual/reasonIcons";
import { useDirectionText } from "@/hooks/use-direction-text";
import { useGrowingCount } from "@/hooks/use-growing-count";
import { useTimeText } from "@/hooks/use-time-text";
import { useUnusualText } from "@/hooks/use-unusual-text";
import { titleOf } from "@/lib/auto-view/title";
import { canHaveName } from "@/lib/packages";
import { angleTo } from "@/lib/paths/direction";
import { Hit, keyOf } from "@/lib/paths/hits";
import { kindOf } from "@/lib/paths/kinds";
import { Shape } from "@/lib/paths/shape";
import { Way } from "@/lib/paths/way";
import { UnusualReason } from "@/lib/unusual";
import { cn } from "@/lib/utils";
import { formatElapsedTime } from "@/utils/dateUtil";
import { getIconForLabel } from "@/utils/iconUtil";
import { RECORDING_REVIEW_LINK_PARAM } from "@/utils/recordingReviewUrl";
import DirectionArrow from "./DirectionArrow";
import { KIND_TEXT } from "./kindStyles";

/** How many to show at first, and whenever somebody has scrolled to the end. */
const PAGE = 50;

type PathsListProps = {
  camera: string;
  /** The newest first. */
  hits: Hit[];
  shape: Shape | null;
  aspect: number;
  /** The one that's played. */
  playedKey: string | null;
  /** Whether something about it was unusual that nobody has called normal. */
  isUnusual: (way: Way) => boolean;
  onPlay: (hit: Hit) => void;
  onMark: (way: Way | null) => void;
  /** Those that somebody has picked to name them, unless they are just looking. */
  picked: string[] | null;
  onPick: (id: string) => void;
  onNamed: (ids: string[], name: string) => void;
};

/** Everybody who counts, to be played with a click. */
function PathsList({
  camera,
  hits,
  shape,
  aspect,
  playedKey,
  isUnusual,
  onPlay,
  onMark,
  picked,
  onPick,
  onNamed,
}: PathsListProps) {
  const { t } = useTranslation(["views/paths"]);
  const timeText = useTimeText();
  const [count, end] = useGrowingCount(PAGE);
  const playedIndex = useMemo(
    () => hits.findIndex((hit) => keyOf(hit) === playedKey),
    [hits, playedKey],
  );
  // "play all" may have gone further than somebody has scrolled
  const shown = hits.slice(0, Math.max(count, playedIndex + 2));

  const rows: ReactNode[] = [];
  let day = "";

  for (const hit of shown) {
    const hitDay = timeText(hit.time, "day");

    if (hitDay !== day) {
      day = hitDay;
      rows.push(
        <li
          key={day}
          // right below the number of all of them
          className="sticky top-10 z-10 bg-background px-2 py-1 text-xs text-muted-foreground"
        >
          {day}
        </li>,
      );
    }

    rows.push(
      <ListItem
        key={keyOf(hit)}
        camera={camera}
        hit={hit}
        shape={shape}
        aspect={aspect}
        isPlayed={keyOf(hit) === playedKey}
        isUnusual={isUnusual(hit.way)}
        onPlay={onPlay}
        onMark={onMark}
        isPicked={picked?.includes(hit.way.object.id) ?? null}
        onPick={onPick}
        onNamed={onNamed}
      />,
    );
  }

  return (
    <ul
      className="flex flex-col"
      aria-label={t("list.title")}
      onPointerLeave={() => onMark(null)}
    >
      {rows}
      {shown.length < hits.length && (
        <li key={shown.length} ref={end} className="h-8" aria-hidden />
      )}
    </ul>
  );
}

// it has nothing to do with it when somebody points at a way on the picture
export default memo(PathsList);

type ListItemProps = Pick<
  PathsListProps,
  "camera" | "shape" | "aspect" | "onPlay" | "onMark" | "onPick" | "onNamed"
> & {
  hit: Hit;
  isPlayed: boolean;
  isUnusual: boolean;
  isPicked: boolean | null;
};

function ListItem({
  camera,
  hit,
  shape,
  aspect,
  isPlayed,
  isUnusual,
  onPlay,
  onMark,
  isPicked,
  onPick,
  onNamed,
}: ListItemProps) {
  const { t } = useTranslation(["views/paths", "components/names"]);
  const isAdmin = useIsAdmin();
  const timeText = useTimeText();
  const directionText = useDirectionText();
  const element = useRef<HTMLLIElement | null>(null);
  const { way, time, end, side } = hit;
  const { id, label, name, unusual } = way.object;
  const angle =
    side && shape?.kind === "line" ? angleTo(side, shape.places, aspect) : null;
  let stay: string | null = null;

  if (end === Infinity) {
    stay = t("list.stillThere");
  } else if (end !== undefined) {
    stay = formatElapsedTime(Math.max(1, Math.round(end - time)));
  }

  useEffect(() => {
    if (isPlayed) {
      element.current?.scrollIntoView({ block: "nearest" });
    }
  }, [isPlayed]);

  return (
    <li
      ref={element}
      className={cn(
        "scroll-mt-16 rounded-lg transition-colors",
        isPicked || (isPlayed && isPicked === null)
          ? "bg-secondary"
          : "hover:bg-secondary/60",
      )}
      onPointerEnter={() => onMark(way)}
    >
      <button
        className="flex w-full items-center gap-3 rounded-lg p-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
        aria-pressed={isPicked ?? isPlayed}
        onFocus={() => onMark(way)}
        onBlur={() => onMark(null)}
        onClick={() => (isPicked === null ? onPlay(hit) : onPick(id))}
      >
        {isPicked !== null && (
          <span
            className={cn(
              "flex size-5 shrink-0 items-center justify-center rounded border",
              isPicked
                ? "border-selected bg-selected text-white"
                : "border-muted-foreground",
            )}
            aria-hidden
          >
            {isPicked && <LuCheck className="size-3.5" />}
          </span>
        )}
        <Thumbnail key={id} id={id} label={label} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium smart-capitalize">
            {titleOf({ kind: "object", label, name })}
          </span>
          <span className="block truncate text-xs tabular-nums text-muted-foreground">
            {[timeText(time, "second"), stay].filter(Boolean).join(" · ")}
          </span>
          {unusual && isUnusual && <Reason reason={unusual.reason} />}
        </span>
        {angle !== null && (
          <>
            <DirectionArrow className="text-muted-foreground" angle={angle} />
            <span className="sr-only">{directionText(angle)}</span>
          </>
        )}
      </button>
      {isPlayed && isPicked === null && (
        <div className="flex flex-wrap gap-2 px-2 pb-2">
          {isAdmin && canHaveName(label) && (
            <NamePicker
              ids={[id]}
              label={label}
              name={name}
              onNamed={(name) => onNamed([id], name)}
              onUndone={(former) =>
                former.forEach(({ ids, name }) => onNamed(ids, name))
              }
            >
              <Button
                size="sm"
                variant={name ? "default" : "select"}
                className="h-8 w-full gap-2"
              >
                <LuUserPen className="size-4" />
                {t(
                  name
                    ? "change"
                    : kindOf(label) === "people"
                      ? "title.person"
                      : "title.other",
                  { ns: "components/names" },
                )}
              </Button>
            </NamePicker>
          )}
          <Button size="sm" className="h-8 flex-1 gap-2" asChild>
            <Link
              to={`/review?${RECORDING_REVIEW_LINK_PARAM}=${camera}_${Math.floor(time)}`}
            >
              <LuHistory className="size-4" />
              {t("list.history")}
            </Link>
          </Button>
          <Button size="sm" className="h-8 flex-1 gap-2" asChild>
            <Link to={`/explore?event_id=${id}`}>
              <LuImage className="size-4" />
              {t("list.details")}
            </Link>
          </Button>
        </div>
      )}
    </li>
  );
}

function Reason({ reason }: { reason: UnusualReason }) {
  const { reasonText } = useUnusualText();
  const Icon = REASON_ICONS[reason];

  return (
    <span className="flex items-center gap-1 text-xs text-primary">
      <Icon className="size-3 shrink-0" />
      <span className="truncate">{reasonText(reason)}</span>
    </span>
  );
}

function Thumbnail({ id, label }: { id: string; label: string }) {
  const [hasFailed, setHasFailed] = useState(false);
  const icon = (size: string) =>
    getIconForLabel(label, "object", cn(size, KIND_TEXT[kindOf(label)]));

  if (hasFailed) {
    return (
      <span className="flex size-12 shrink-0 items-center justify-center rounded-md bg-secondary">
        {icon("size-6")}
      </span>
    );
  }

  return (
    <span className="relative block size-12 shrink-0">
      <img
        className="size-full rounded-md bg-secondary object-cover"
        src={`${baseUrl}api/events/${id}/thumbnail.webp`}
        alt=""
        loading="lazy"
        onError={() => setHasFailed(true)}
      />
      <span className="absolute -bottom-1 -right-1 rounded-full bg-background p-0.5">
        {icon("size-3.5")}
      </span>
    </span>
  );
}
