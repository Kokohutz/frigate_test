import {
  ReactNode,
  useCallback,
  useDeferredValue,
  useMemo,
  useState,
} from "react";
import { useTranslation } from "react-i18next";
import {
  LuPentagon,
  LuPlay,
  LuRoute,
  LuSlash,
  LuSquare,
  LuUserPen,
} from "react-icons/lu";
import { Link } from "react-router-dom";
import useSWR from "swr";
import TellMe from "@/components/messages/TellMe";
import NameChips from "@/components/names/NameChips";
import NamePicker from "@/components/names/NamePicker";
import LabelChips from "@/components/paths/LabelChips";
import PathClip, { Clip } from "@/components/paths/PathClip";
import PathsList from "@/components/paths/PathsList";
import PathsPicture from "@/components/paths/PathsPicture";
import PathsTimeline from "@/components/paths/PathsTimeline";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { useTimezone } from "@/hooks/use-date-utils";
import useDeepMemo from "@/hooks/use-deep-memo";
import { useHabits } from "@/hooks/use-habits";
import { useIsAdmin } from "@/hooks/use-is-admin";
import useKeyboardListener from "@/hooks/use-keyboard-listener";
import { PathsState } from "@/hooks/use-paths-address";
import { useSize } from "@/hooks/use-size";
import { useTimeText } from "@/hooks/use-time-text";
import { useUserPersistence } from "@/hooks/use-user-persistence";
import { useWallClock } from "@/hooks/use-wall-clock";
import { useWays } from "@/hooks/use-ways";
import { makeRule, withPlace } from "@/lib/messages/rules";
import { canHaveName } from "@/lib/packages";
import { countHits, splitTime, startOfHour } from "@/lib/paths/bins";
import { Hit, keyOf } from "@/lib/paths/hits";
import { kindOf } from "@/lib/paths/kinds";
import { countNames, nameKeyOf } from "@/lib/paths/names";
import { placeArea, placeLine } from "@/lib/paths/placement";
import {
  countLabels,
  countSides,
  HitFinder,
  TimeSpan,
} from "@/lib/paths/search";
import { readShape, Shape, writePlaces } from "@/lib/paths/shape";
import { Way } from "@/lib/paths/way";
import { cn } from "@/lib/utils";
import { CameraConfig, FrigateConfig } from "@/types/frigateConfig";

const HOUR = 3600;

/** How wide a bar of the timeline is at least, in pixels. */
const BAR_WIDTH = 10;

/** How long to show the ones after each other, in seconds. */
const AFTER_CROSSING = 5;
const AFTER_STAY = 2;
const MAX_STAY = 20;

/** As many as the server names at once. */
const MAX_NAMED = 200;

type Mode = "all" | Shape["kind"];

/** The last line and area on each camera, the way they're in the address. */
type SavedShapes = Record<string, Partial<Record<Shape["kind"], string>>>;

/** What somebody is just dragging to another place. */
type Draft = { shape?: Shape; part?: TimeSpan | null };

type PathsViewProps = {
  camera: CameraConfig;
  state: PathsState;
  update: (changes: Partial<PathsState>) => void;
};

/** Where everybody went on a camera, and who crossed a line or was in an area. */
export default function PathsView({ camera, state, update }: PathsViewProps) {
  const { t } = useTranslation(["views/paths", "components/names"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const timezone = useTimezone(config);
  const timeText = useTimeText();
  const isAdmin = useIsAdmin();
  const aspect = camera.detect.width / camera.detect.height;
  const [timelineRef, { width }] = useSize();
  const [savedShapes, setSavedShapes, hasSavedShapes] =
    useUserPersistence<SavedShapes>("paths-shapes");

  // until a new address is there, what's being dragged is already shown

  const [draft, setDraft] = useState<Draft>({});
  const [lastState, setLastState] = useState(state);

  if (state !== lastState) {
    setLastState(state);
    setDraft({});
  }

  const shape = useDeepMemo(draft.shape ?? state.shape);
  const part = useDeepMemo(draft.part === undefined ? state.part : draft.part);
  const { labels, names, isOnlyUnusual, side, played } = state;

  // the time that's asked for, a day until now unless somebody chose another one

  const hour = startOfHour(useWallClock(HOUR * 1000) / 1000, timezone);
  const { after, before } = useDeepMemo(
    state.days ?? { after: hour - 24 * HOUR, before: hour + HOUR },
  );
  const { ways, progress, since, hasFailed, retry, rename } = useWays(
    camera.name,
    after,
    before,
  );

  // who counts

  const searchedShape = useDeferredValue(shape);
  const searchedPart = useDeferredValue(part);
  const finder = useMemo(
    () => new HitFinder(searchedShape, aspect),
    [searchedShape, aspect],
  );
  const found = useMemo(
    () => finder.find(ways, { after, before }),
    [finder, ways, after, before],
  );
  const { normal } = useHabits();
  const hasLabel = useCallback(
    ({ object }: Way) => !labels.length || labels.includes(object.label),
    [labels],
  );
  const isUnusual = useCallback(
    ({ object }: Way) =>
      object.unusual !== null && normal !== undefined && !normal.has(object.id),
    [normal],
  );
  const hasName = useCallback(
    ({ object }: Way) =>
      !names.length || names.includes(nameKeyOf(object) as string),
    [names],
  );
  const isWanted = useCallback(
    (way: Way) =>
      hasLabel(way) && hasName(way) && (!isOnlyUnusual || isUnusual(way)),
    [hasLabel, hasName, isUnusual, isOnlyUnusual],
  );
  const wanted = useMemo(
    () => found.filter(({ way }) => isWanted(way)),
    [found, isWanted],
  );
  const inPart = useMemo(
    () => wanted.filter((hit) => isDuring(hit.time, searchedPart)),
    [wanted, searchedPart],
  );
  // how many there would be of each with everything else that's chosen
  const [labelCounts, unusualCount, nameCounts] = useMemo(() => {
    const during = found.filter((hit) => isDuring(hit.time, searchedPart));
    return [
      countLabels(
        ways,
        during.filter(
          ({ way }) => hasName(way) && (!isOnlyUnusual || isUnusual(way)),
        ),
      ),
      during.filter(
        ({ way }) => hasLabel(way) && hasName(way) && isUnusual(way),
      ).length,
      countNames(
        during.filter(
          ({ way }) => hasLabel(way) && (!isOnlyUnusual || isUnusual(way)),
        ),
      ),
    ];
  }, [ways, found, searchedPart, hasLabel, hasName, isUnusual, isOnlyUnusual]);
  const hits = useMemo(
    () =>
      inPart
        .filter((hit) => !side || hit.side === side)
        .sort((a, b) => b.time - a.time),
    [inPart, side],
  );
  const chosenWays = useMemo(
    () => [...new Set(hits.map(({ way }) => way))].reverse(),
    [hits],
  );
  const allWays = useMemo(
    () =>
      ways.filter(
        (way) => isWanted(way) && isDuring(way.object.start_time, searchedPart),
      ),
    [ways, isWanted, searchedPart],
  );

  // the same search, for whatever comes next

  const rule = useMemo(
    () =>
      withPlace(
        makeRule({
          cameras: [camera.name],
          objects: labels,
          only_unusual: isOnlyUnusual,
          direction: side ?? "any",
        }),
        { shape: searchedShape },
      ),
    [camera.name, labels, isOnlyUnusual, side, searchedShape],
  );

  // when it was

  const edges = useMemo(
    () => splitTime(after, before, Math.max(1, width / BAR_WIDTH), timezone),
    [after, before, width, timezone],
  );
  const bins = useMemo(
    () =>
      countHits(
        wanted.filter((hit) => !side || hit.side === side),
        edges,
      ),
    [wanted, side, edges],
  );

  // the one that somebody points at

  const [markedId, setMarkedId] = useState<string | null>(null);
  const marked = useMemo(
    () => ways.find(({ object }) => object.id === markedId) ?? null,
    [ways, markedId],
  );
  const mark = useCallback(
    (way: Way | null) => setMarkedId(way?.object.id ?? null),
    [],
  );

  // telling who they are, several at once

  const [picked, setPicked] = useState<string[] | null>(null);
  const withNames = useMemo(
    () => chosenWays.filter(({ object }) => canHaveName(object.label)),
    [chosenWays],
  );
  const listed = useMemo(
    () =>
      picked ? hits.filter(({ way }) => canHaveName(way.object.label)) : hits,
    [hits, picked],
  );
  const togglePicked = useCallback(
    (id: string) =>
      setPicked((picked) =>
        !picked || picked.includes(id)
          ? (picked?.filter((other) => other !== id) ?? null)
          : picked.length < MAX_NAMED
            ? [...picked, id]
            : picked,
      ),
    [],
  );
  const pickedLabel =
    ways.find(({ object }) => object.id === picked?.[0])?.object.label ??
    "person";

  // the one that's played

  const [isPlayingAll, setIsPlayingAll] = useState(false);
  const playedIndex = useMemo(
    () =>
      played
        ? hits.findIndex((hit) => isSame(hit, played.id, played.time))
        : -1,
    [hits, played],
  );
  const play = useCallback(
    (hit: Hit) => {
      mark(null);
      update({ played: { id: hit.way.object.id, time: hit.time } });
    },
    [mark, update],
  );
  const close = () => {
    setIsPlayingAll(false);
    update({ played: null });
  };
  const clip = useMemo<Clip | null>(() => {
    if (!played) {
      return null;
    }

    const { id, time } = played;
    return {
      way: ways.find(({ object }) => object.id === id) ?? null,
      time,
      end: isPlayingAll ? endOf(hits[playedIndex], time) : null,
    };
  }, [played, ways, hits, playedIndex, isPlayingAll]);

  useKeyboardListener(["Escape"], (_, { down }) => {
    if (played && down) {
      close();
      return true;
    }

    return false;
  });

  const changeShape = (next: Shape, isDone: boolean) => {
    setDraft((draft) => ({ ...draft, shape: next }));

    if (!isDone) {
      return;
    }

    update({ shape: next });
    setSavedShapes({
      ...savedShapes,
      [camera.name]: {
        ...savedShapes?.[camera.name],
        [next.kind]: writePlaces(next.places),
      },
    });
  };

  const changePart = useCallback(
    (part: TimeSpan | null, isDone: boolean) => {
      setDraft((draft) => ({ ...draft, part }));

      if (isDone) {
        update({ part });
      }
    },
    [update],
  );
  const changeLabels = useCallback(
    (labels: string[]) => update({ labels }),
    [update],
  );
  const changeNames = useCallback(
    (names: string[]) => update({ names }),
    [update],
  );
  const changeOnlyUnusual = useCallback(
    (isOnlyUnusual: boolean) => update({ isOnlyUnusual }),
    [update],
  );

  const changeMode = (mode: Mode) => {
    if (mode === "all") {
      update({ shape: null, side: null });
      return;
    }

    const saved = savedShapes?.[camera.name]?.[mode] ?? null;
    const before =
      mode === "line" ? readShape(saved, null) : readShape(null, saved);
    const placed: Shape =
      mode === "line"
        ? { kind: "line", places: placeLine(allWays, aspect) }
        : { kind: "area", places: placeArea(allWays, aspect) };
    update({ shape: before ?? placed, side: null });
  };

  let message: ReactNode = null;

  if (hasFailed) {
    message = (
      <span className="pointer-events-auto flex items-center gap-3">
        {t("message.failed")}
        <Button size="sm" onClick={retry}>
          {t("button.retry", { ns: "common" })}
        </Button>
      </span>
    );
  } else if (progress === 1 && ways.length === 0) {
    message = camera.detect.enabled ? (
      t("message.nobody")
    ) : (
      <>
        {t("message.off")}{" "}
        {isAdmin && (
          <Link
            className="pointer-events-auto underline underline-offset-4"
            to={`/settings?page=cameraDetect&camera=${camera.name}`}
          >
            {t("message.turnOn")}
          </Link>
        )}
      </>
    );
  } else if (progress === 1 && hits.length === 0) {
    message = shape
      ? t(`message.nobodyThere.${shape.kind}`)
      : t("message.nobody");
  } else if (shape && !draft.shape && hasSavedShapes && !savedShapes) {
    // they have never moved one
    message = t(`message.firstTime.${shape.kind}`);
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2 short:flex-row lg:tall:grid lg:tall:grid-cols-[minmax(0,1fr)_20rem] lg:tall:grid-rows-[auto_minmax(0,1fr)_auto] lg:tall:gap-x-4">
      <div
        className="relative aspect-[var(--aspect)] max-h-[45dvh] w-full shrink-0 short:aspect-auto short:h-full short:max-h-none short:w-1/2 lg:tall:row-start-2 lg:tall:aspect-auto lg:tall:max-h-none"
        style={{ "--aspect": aspect } as React.CSSProperties}
      >
        {clip ? (
          <PathClip
            camera={camera}
            clip={clip}
            shape={shape}
            onEnded={() => {
              const next = hits[playedIndex + 1];

              if (next) {
                play(next);
              } else {
                close();
              }
            }}
            onClose={close}
          />
        ) : (
          <PathsPicture
            camera={camera.name}
            aspect={aspect}
            version={hour}
            ways={allWays}
            chosen={chosenWays}
            shape={shape}
            onShape={changeShape}
            counts={countSides(inPart)}
            total={hits.length}
            side={side}
            onSide={(side) => update({ side })}
            marked={marked}
            onMark={mark}
            onPlay={(way) => {
              // the first time, as the newest ones are in front
              const [hit] = hits.filter((hit) => hit.way === way).slice(-1);

              if (hit) {
                play(hit);
              }
            }}
            message={message}
          />
        )}
        {progress < 1 && !hasFailed && (
          <div
            className="pointer-events-none absolute inset-x-2 top-0 h-0.5 overflow-hidden rounded-full"
            role="progressbar"
            aria-label={t("message.loading")}
            aria-valuenow={Math.round(progress * 100)}
          >
            <div
              className="h-full bg-selected transition-[width]"
              style={{ width: `${Math.max(5, progress * 100)}%` }}
            />
          </div>
        )}
      </div>
      {/* it's a bit wider, as the slider reaches out at both ends */}
      <div className="scrollbar-container -mx-2 min-h-0 flex-1 overflow-y-auto px-2 lg:tall:contents">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 lg:tall:col-start-1 lg:tall:row-start-1">
          <ToggleGroup
            className="shrink-0 *:gap-2 *:rounded-md *:px-3 *:py-4"
            type="single"
            size="sm"
            value={shape?.kind ?? "all"}
            onValueChange={(mode: Mode) => {
              if (mode) {
                changeMode(mode);
              }
            }}
            aria-label={t("mode.title")}
          >
            {(
              [
                ["all", LuRoute],
                ["line", LuSlash],
                ["area", LuPentagon],
              ] as const
            ).map(([mode, Icon]) => (
              <ToggleGroupItem
                key={mode}
                className={cn(
                  mode !== (shape?.kind ?? "all") && "text-muted-foreground",
                )}
                value={mode}
              >
                <Icon className="size-4" />
                {t(`mode.${mode}`)}
              </ToggleGroupItem>
            ))}
          </ToggleGroup>
          <LabelChips
            counts={labelCounts}
            chosen={labels}
            onChange={changeLabels}
            unusualCount={unusualCount}
            isOnlyUnusual={isOnlyUnusual}
            onOnlyUnusual={changeOnlyUnusual}
          />
          <NameChips
            counts={nameCounts}
            chosen={names}
            onChange={changeNames}
          />
        </div>
        <div
          ref={timelineRef}
          className="mt-2 lg:tall:col-start-1 lg:tall:row-start-3 lg:tall:mt-0"
        >
          {width > 0 && (
            <PathsTimeline
              bins={bins}
              width={width}
              part={part}
              timezone={timezone}
              onPart={changePart}
            />
          )}
        </div>
        <div className="scrollbar-container min-h-0 lg:tall:col-start-2 lg:tall:row-span-3 lg:tall:row-start-1 lg:tall:overflow-y-auto">
          <div className="sticky top-0 z-20 flex h-10 items-center justify-between gap-2 bg-background px-2">
            <span className="text-sm font-medium tabular-nums">
              {t(`list.count.${shape?.kind ?? "all"}`, { count: hits.length })}
            </span>
            {hits.length > 0 && (
              <Button
                size="sm"
                className="h-8 gap-2"
                onClick={() => {
                  if (isPlayingAll) {
                    close();
                  } else {
                    setIsPlayingAll(true);

                    // the one that's played already is as good as any
                    if (playedIndex === -1) {
                      play(hits[0]);
                    }
                  }
                }}
              >
                {isPlayingAll ? (
                  <LuSquare className="size-4" />
                ) : (
                  <LuPlay className="size-4" />
                )}
                {isPlayingAll ? t("list.stop") : t("list.playAll")}
              </Button>
            )}
          </div>
          {isAdmin && withNames.length > 0 && (
            <div className="mb-1 flex min-h-9 flex-wrap items-center gap-2 px-2">
              {picked ? (
                <>
                  <span className="min-w-0 flex-1 text-sm" aria-live="polite">
                    {picked.length === 0
                      ? t("several.hint", { ns: "components/names" })
                      : picked.length === MAX_NAMED
                        ? t("several.tooMany", {
                            ns: "components/names",
                            count: MAX_NAMED,
                          })
                        : t("several.chosen", {
                            ns: "components/names",
                            count: picked.length,
                          })}
                  </span>
                  {picked.length === 0 && withNames.length <= MAX_NAMED && (
                    <Button
                      size="sm"
                      onClick={() =>
                        setPicked(withNames.map(({ object }) => object.id))
                      }
                    >
                      {t("several.all", {
                        ns: "components/names",
                        count: withNames.length,
                      })}
                    </Button>
                  )}
                  {picked.length > 0 && (
                    <NamePicker
                      ids={picked}
                      label={pickedLabel}
                      onNamed={(name) => {
                        rename(picked, name);
                        setPicked([]);
                      }}
                      onUndone={(former) =>
                        former.forEach(({ ids, name }) => rename(ids, name))
                      }
                    >
                      <Button size="sm" variant="select">
                        {t(
                          kindOf(pickedLabel) === "people"
                            ? "title.person"
                            : "title.other",
                          { ns: "components/names" },
                        )}
                      </Button>
                    </NamePicker>
                  )}
                  <Button size="sm" onClick={() => setPicked(null)}>
                    {t("several.stop", { ns: "components/names" })}
                  </Button>
                </>
              ) : (
                <button
                  className="flex h-9 items-center gap-2 rounded-md text-sm text-selected hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected"
                  onClick={() => setPicked([])}
                >
                  <LuUserPen className="size-4" />
                  {t("several.start", { ns: "components/names" })}
                </button>
              )}
            </div>
          )}
          {isAdmin && (shape || labels.length > 0 || isOnlyUnusual) && (
            <TellMe className="mb-1 w-full px-2" rule={rule} />
          )}
          {since > after && (
            <p className="px-2 pb-2 text-xs text-muted-foreground">
              {t("list.tooMany", { day: timeText(since, "day") })}
            </p>
          )}
          {progress < 1 && ways.length === 0 && !hasFailed ? (
            <div className="flex flex-col gap-2 p-2">
              {Array.from({ length: 6 }, (_, i) => (
                <Skeleton key={i} className="h-12 w-full rounded-md" />
              ))}
            </div>
          ) : (
            <PathsList
              // another search starts at the top again
              key={`${shape?.kind}-${side}-${labels.join()}-${names.join()}-${isOnlyUnusual}-${part?.after}`}
              camera={camera.name}
              hits={listed}
              shape={searchedShape}
              aspect={aspect}
              playedKey={hits[playedIndex] ? keyOf(hits[playedIndex]) : null}
              isUnusual={isUnusual}
              onPlay={play}
              onMark={mark}
              picked={picked}
              onPick={togglePicked}
              onNamed={rename}
            />
          )}
        </div>
      </div>
    </div>
  );
}

function isDuring(time: number, part: TimeSpan | null): boolean {
  return !part || (part.after <= time && time < part.before);
}

function isSame({ way, time }: Hit, id: string, otherTime: number): boolean {
  return way.object.id === id && Math.abs(time - otherTime) < 0.1;
}

/** When it's the turn of the next one. */
function endOf(hit: Hit | undefined, time: number): number {
  return hit?.end === undefined
    ? time + AFTER_CROSSING
    : Math.min(hit.end + AFTER_STAY, time + MAX_STAY);
}
