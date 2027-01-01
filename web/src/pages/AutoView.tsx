import { isEqual } from "lodash";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Trans, useTranslation } from "react-i18next";
import { LuVideoOff, LuWifiOff } from "react-icons/lu";
import { Link } from "react-router-dom";
import useSWR from "swr";
import AutoViewBar from "@/components/auto-view/AutoViewBar";
import AutoViewTile from "@/components/auto-view/AutoViewTile";
import DarkScreen from "@/components/auto-view/DarkScreen";
import { EmptyCard } from "@/components/card/EmptyCard";
import TimeAgo from "@/components/dynamic/TimeAgo";
import { Button } from "@/components/ui/button";
import { useResizeObserver } from "@/hooks/resize-observer";
import { useAutoView } from "@/hooks/use-auto-view";
import {
  resolveCameraName,
  useCameraFriendlyName,
} from "@/hooks/use-camera-friendly-name";
import { useChime } from "@/hooks/use-chime";
import { useClockText } from "@/hooks/use-clock-text";
import { useFullscreen } from "@/hooks/use-fullscreen";
import { useGroupCameras } from "@/hooks/use-group-cameras";
import { useGroupStreams } from "@/hooks/use-group-streams";
import { useIsIdle } from "@/hooks/use-is-idle";
import useKeyboardListener from "@/hooks/use-keyboard-listener";
import {
  useSearchEffect,
  useUserPersistedOverlayState,
} from "@/hooks/use-overlay-state";
import { usePageVisible } from "@/hooks/use-page-visible";
import { useScreenAwake } from "@/hooks/use-screen-awake";
import { useServerPulse } from "@/hooks/use-server-pulse";
import { useUnusualText } from "@/hooks/use-unusual-text";
import { useUserPersistence } from "@/hooks/use-user-persistence";
import { Happening } from "@/lib/auto-view/happenings";
import { arrange } from "@/lib/auto-view/layout";
import { serverClock } from "@/lib/auto-view/serverClock";
import { AutoViewSettings, DEFAULT_SETTINGS } from "@/lib/auto-view/settings";
import { titleOf, titleOfReview } from "@/lib/auto-view/title";
import { reasonOf } from "@/lib/unusual";
import { cn } from "@/lib/utils";
import { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import { ReviewSegment } from "@/types/review";

/** How long the buttons stay after the last touch, in milliseconds. */
const BUTTONS_TIME = 4_000;
/** The same for the pictures, if the screen gets dark while nothing happens. */
const LIGHT_TIME = 30_000;
/** The same for a camera that somebody has put in front. */
const PINNED_TIME = 120_000;

/** So many cameras in front are still large enough, on a phone or on more than that. */
const MAX_SHOTS = 4;
const MAX_SHOTS_ON_PHONE = 2;
const PHONE_SIZE = 600;

const GAP = 6;

/** Shows the cameras where something happens large, on a tablet at the wall or on a TV. */
export default function AutoView() {
  const { t } = useTranslation(["views/live"]);
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const [cameraGroup = "default", setCameraGroup, isGroupLoaded] =
    useUserPersistedOverlayState<string>("cameraGroup", "default");
  const cameras = useGroupCameras(cameraGroup);
  const [settings, setSettings, areSettingsLoaded] =
    useUserPersistence<AutoViewSettings>("auto-view");

  useSearchEffect("group", (group) => {
    if (!config || !isGroupLoaded) {
      return false;
    }

    if (config.camera_groups[group]) {
      setCameraGroup(group, true);
    }

    return true;
  });

  useEffect(() => {
    document.title = t("autoView.documentTitle");
  }, [t]);

  if (!config || !isGroupLoaded || !areSettingsLoaded) {
    return <div className="size-full bg-black" />;
  }

  return (
    <AutoViewScreen
      cameras={cameras}
      cameraGroup={cameraGroup}
      onCameraGroupChange={setCameraGroup}
      settings={{ ...DEFAULT_SETTINGS, ...settings }}
      onSettingsChange={setSettings}
    />
  );
}

type AutoViewScreenProps = {
  cameras: CameraConfig[];
  cameraGroup: string;
  onCameraGroupChange: (group: string) => void;
  settings: AutoViewSettings;
  onSettingsChange: (settings: AutoViewSettings) => void;
};

function AutoViewScreen({
  cameras,
  cameraGroup,
  onCameraGroupChange,
  settings,
  onSettingsChange,
}: AutoViewScreenProps) {
  const { t } = useTranslation(["views/live"]);
  const { reasonText } = useUnusualText();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const stage = useRef<HTMLDivElement>(null);
  const [screen] = useResizeObserver(stage);
  const isPhone = Math.min(screen.width, screen.height) < PHONE_SIZE;
  const maxShots = isPhone ? MAX_SHOTS_ON_PHONE : MAX_SHOTS;

  const { isReady, lostAt, isOutdated } = useServerPulse();
  const { shots, happenings } = useAutoView(cameras, {
    isAlertsOnly: settings.isAlertsOnly,
    maxShots,
    isReady,
  });

  // what somebody does

  const isIdle = useIsIdle(BUTTONS_TIME);
  const isUnused = useIsIdle(LIGHT_TIME);
  const isForgotten = useIsIdle(PINNED_TIME);
  const [pinned, setPinned] = useState<string | null>(null);
  const isPinned = cameras.some(({ name }) => name === pinned);

  useEffect(() => {
    if (isForgotten) {
      setPinned(null);
    }
  }, [isForgotten]);

  const root = useRef<HTMLElement>(document.documentElement);
  const { fullscreen, toggleFullscreen, supportsFullScreen } =
    useFullscreen(root);

  useKeyboardListener(["f", "Escape"], (key, { down, repeat }) => {
    if (!down || repeat) {
      return false;
    }

    if (key === "f") {
      toggleFullscreen();
    } else {
      setPinned(null);
    }

    return true;
  });

  // the other pages have no button to get out of it
  useEffect(
    () => () => {
      if (document.fullscreenElement) {
        void document.exitFullscreen();
      }
    },
    [],
  );

  // what's on the screen

  const front = useStable(
    [
      ...(isPinned ? [pinned] : []),
      ...shots.map(({ camera }) => camera).filter((name) => name !== pinned),
    ].slice(0, maxShots),
  );
  const isQuiet = front.length === 0;
  const isDark =
    settings.whenQuiet === "dark" && isQuiet && isUnused && lostAt === null;
  const isVisible = usePageVisible();
  const isShown = isVisible && !isDark;
  const happeningsOf = useMemo(
    () =>
      new Map([
        ...cameras.map(({ name }): [string, Happening[]] => [
          name,
          happenings.filter(({ camera }) => camera === name),
        ]),
        ...shots.map((shot): [string, Happening[]] => [
          shot.camera,
          shot.happenings,
        ]),
      ]),
    [cameras, happenings, shots],
  );

  const { streams, handleError, reset } = useGroupStreams(
    cameras,
    cameraGroup,
    isShown,
  );
  const [aspects, setAspects] = useState<Record<string, number>>({});
  const noteAspect = useCallback(
    (camera: string, aspect: number) =>
      setAspects((aspects) =>
        aspects[camera] === aspect ? aspects : { ...aspects, [camera]: aspect },
      ),
    [],
  );
  const places = useMemo(
    () =>
      screen.width > 0 && cameras.length > 0
        ? arrange(
            cameras.map(
              ({ name, detect }) =>
                aspects[name] ?? detect.width / detect.height,
            ),
            cameras.flatMap(({ name }, i) => (front.includes(name) ? [i] : [])),
            screen,
            GAP,
          )
        : null,
    [cameras, aspects, front, screen],
  );

  useScreenAwake();
  const needsTouch = useChime(shots, settings.hasSound);
  const last = useLastReview(cameras, settings.isAlertsOnly, isQuiet);

  // a screen at the wall gets an update of Frigate without anybody's help
  useEffect(() => {
    if (isOutdated && isQuiet && lostAt === null) {
      window.location.reload();
    }
  }, [isOutdated, isQuiet, lostAt]);

  if (cameras.length === 0) {
    return (
      <div className="dark flex size-full items-center justify-center bg-black p-4 text-primary">
        <EmptyCard
          icon={<LuVideoOff className="size-10 text-neutral-400" />}
          title={t("autoView.noCameras.title")}
          description={t("autoView.noCameras.description")}
          buttonText={t("autoView.close")}
          link="/"
        />
      </div>
    );
  }

  let status = null;

  if (lostAt !== null) {
    status = <Lost since={lostAt} />;
  } else if (isPinned) {
    status = (
      <>
        <Button size="sm" className="shrink-0" onClick={() => setPinned(null)}>
          {t("autoView.unpin")}
        </Button>
        <span className="truncate">
          <CameraText i18nKey="autoView.pinned" camera={pinned!} />
        </span>
      </>
    );
  } else if (needsTouch) {
    // any touch does it
    status = <Button size="sm">{t("autoView.allowSound")}</Button>;
  } else if (isQuiet && isReady) {
    status = (
      <>
        <span
          className={cn("shrink-0 text-neutral-300", last && "max-sm:hidden")}
        >
          {t("autoView.quiet")}
        </span>
        {last && (
          <Link
            className="truncate rounded-sm underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white"
            to={`/review?id=${last.id}`}
          >
            <LastReview review={last} />
          </Link>
        )}
      </>
    );
  }

  return (
    <div
      className="dark relative flex size-full flex-col bg-black pb-[env(safe-area-inset-bottom)] pl-[env(safe-area-inset-left)] pr-[env(safe-area-inset-right)] pt-[env(safe-area-inset-top)] text-primary data-[idle=true]:cursor-none"
      data-idle={isIdle}
      data-testid="auto-view"
    >
      <h1 className="sr-only">{t("autoView.title")}</h1>
      <div className="flex min-h-0 flex-1 p-1.5 pb-0">
        <div ref={stage} className="relative min-h-0 min-w-0 flex-1">
          {places &&
            cameras.map((camera, i) => {
              const { name } = camera;
              const shot = shots.find((shot) => shot.camera === name);

              return (
                <AutoViewTile
                  key={name}
                  camera={camera}
                  stream={streams[name]}
                  place={places[i]}
                  screen={screen}
                  isShown={isShown}
                  isFront={front.includes(name)}
                  isAlone={front.length === 1}
                  happenings={happeningsOf.get(name)!}
                  isOver={(shot?.endedAt ?? null) !== null}
                  isAutoZoom={settings.isAutoZoom}
                  onSelect={setPinned}
                  onAspectChange={noteAspect}
                  onError={handleError}
                  onReset={reset}
                />
              );
            })}
        </div>
      </div>
      <AutoViewBar
        isIdle={isIdle}
        settings={settings}
        onSettingsChange={onSettingsChange}
        cameraGroup={cameraGroup}
        onCameraGroupChange={onCameraGroupChange}
        isFullscreen={fullscreen}
        onToggleFullscreen={supportsFullScreen ? toggleFullscreen : undefined}
      >
        {status}
      </AutoViewBar>
      <DarkScreen isShown={isDark}>
        {last && <LastReview review={last} />}
      </DarkScreen>
      <p role="status" className="sr-only">
        {shots
          .filter(({ endedAt }) => endedAt === null)
          .map(({ camera, happenings }) => {
            const reason = reasonOf(happenings);
            const texts = happenings.map(titleOf);

            if (reason) {
              texts.push(reasonText(reason));
            }

            return t("autoView.announcement", {
              title: [...new Set(texts)].join(", "),
              camera: resolveCameraName(config, camera),
            });
          })
          .join(". ")}
      </p>
    </div>
  );
}

function Lost({ since }: { since: number }) {
  const { t } = useTranslation(["views/live"]);
  const time = useClockText(since);

  return (
    <span className="flex min-w-0 items-center gap-2 text-white">
      <LuWifiOff className="size-4 shrink-0 text-danger" />
      <span className="truncate">{t("autoView.lost", { time })}</span>
    </span>
  );
}

function LastReview({ review }: { review: ReviewSegment }) {
  const { end_time, start_time, camera } = review;

  return (
    <>
      <CameraText
        i18nKey="autoView.last"
        camera={camera}
        values={{ title: titleOfReview(review) }}
      />
      <TimeAgo
        className="ml-2 opacity-80"
        time={serverClock.toDevice((end_time ?? start_time) * 1000)}
      />
    </>
  );
}

type CameraTextProps = {
  i18nKey: "autoView.last" | "autoView.pinned";
  camera: string;
  values?: Record<string, string>;
};

/** A sentence with the name of a camera, written like everywhere else. */
function CameraText({ i18nKey, camera, values }: CameraTextProps) {
  const cameraName = useCameraFriendlyName(camera);

  return (
    <Trans
      ns="views/live"
      i18nKey={i18nKey}
      values={{ ...values, camera: cameraName }}
      components={{ name: <span className="smart-capitalize" /> }}
    />
  );
}

/** What has happened last, to be told while nothing happens. */
function useLastReview(
  cameras: CameraConfig[],
  isAlertsOnly: boolean,
  isWanted: boolean,
): ReviewSegment | undefined {
  const names = cameras.map(({ name }) => name).join(",");
  const { data } = useSWR<ReviewSegment[]>(
    isWanted && names
      ? [
          "review",
          {
            cameras: names,
            limit: 1,
            ...(isAlertsOnly ? { severity: "alert" } : {}),
          },
        ]
      : null,
    { refreshInterval: 60_000 },
  );

  return data?.[0];
}

/** Keeps the same value as long as it doesn't change in substance. */
function useStable<T>(value: T): T {
  const ref = useRef(value);

  if (!isEqual(ref.current, value)) {
    ref.current = value;
  }

  return ref.current;
}
