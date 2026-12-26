import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR from "swr";
import CamerasStation from "@/components/pipeline/CamerasStation";
import DetectionStation from "@/components/pipeline/DetectionStation";
import FoundStation from "@/components/pipeline/FoundStation";
import MessagesStation from "@/components/pipeline/MessagesStation";
import RecordingsStation from "@/components/pipeline/RecordingsStation";
import SecondLookStation from "@/components/pipeline/SecondLookStation";
import Way, { type Direction, type Flow } from "@/components/pipeline/Way";
import Heading from "@/components/ui/heading";
import { isCameraOffline } from "@/hooks/use-camera-activity";
import { useCamerasNow } from "@/hooks/use-cameras-now";
import { useMediaQuery } from "@/hooks/use-media-query";
import { type Messages, useMessages } from "@/hooks/use-messages";
import { useSecondDisk } from "@/hooks/use-second-disk";
import { useAutoFrigateStats } from "@/hooks/use-stats";
import type { FrigateConfig } from "@/types/frigateConfig";
import type {
  CameraStorage,
  DetectionWorkers,
  FrigateStats,
  SecondLookProgress,
} from "@/types/stats";
import { isMqttBlocked } from "@/lib/localMode";
import { isReplayCamera } from "@/utils/cameraUtil";
import { countHelpers, getRate } from "@/utils/detectionUtil";

const FAST_INTERVAL = 2000;
const INTERVAL = 5000;
const STORAGE_INTERVAL = 60_000;
/** For how long something shows that happens in a moment, in milliseconds. */
const SHOW_TIME = 8000;

type WayName =
  | "toDetection"
  | "toFound"
  | "toMessages"
  | "toRecordings"
  | "toSecondLook"
  | "toFoundAgain";

type Layout = {
  areas: string;
  columns: string;
  rows?: string;
  directions: Partial<Record<WayName, Direction>>;
};

const CARD = "minmax(0, 1fr)";
const GAP = "2.75rem";

/** All of it at a glance. */
const WIDE: Layout = {
  areas: `
    "cameras toDetection  detection  toFound      found        toMessages messages"
    "cameras .            .          .            toFoundAgain .          messages"
    "cameras toRecordings recordings toSecondLook secondLook   .          messages"`,
  columns: [CARD, CARD, CARD, CARD].join(` ${GAP} `),
  rows: `auto ${GAP} 1fr`,
  directions: {
    toDetection: "right",
    toFound: "right",
    toMessages: "right",
    toRecordings: "right",
    toSecondLook: "right",
    toFoundAgain: "up",
  },
};

/** For tablets and small windows: the same from the top to the bottom. */
const MEDIUM: Layout = {
  areas: `
    "cameras     cameras      cameras"
    "toDetection .            toRecordings"
    "detection   .            recordings"
    "toFound     .            toSecondLook"
    "found       toFoundAgain secondLook"
    "toMessages  .            ."
    "messages    messages     messages"`,
  columns: [CARD, CARD].join(` ${GAP} `),
  directions: {
    toDetection: "down",
    toFound: "down",
    toMessages: "down",
    toRecordings: "down",
    toSecondLook: "down",
    toFoundAgain: "left",
  },
};

/** For phones: one way after the other. */
const NARROW: Layout = {
  areas: `
    "cameras" "toDetection" "detection" "toFound" "found" "toMessages" "messages"
    "toRecordings" "recordings" "toSecondLook" "secondLook"`,
  columns: CARD,
  directions: {
    toDetection: "down",
    toFound: "down",
    toMessages: "down",
    toRecordings: "down",
    toSecondLook: "down",
  },
};

/** The way of the pictures from the cameras to people, and how it's doing right now. */
export default function PipelineView() {
  const { t } = useTranslation(["views/pipeline"]);
  const isWide = useMediaQuery("(min-width: 1280px)");
  const isMedium = useMediaQuery("(min-width: 768px)");
  const { areas, columns, rows, directions } = isWide
    ? WIDE
    : isMedium
      ? MEDIUM
      : NARROW;

  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const cameras = useMemo(
    () =>
      Object.values(config?.cameras ?? {})
        .filter(({ name }) => !isReplayCamera(name))
        .sort((a, b) => a.ui.order - b.ui.order),
    [config],
  );
  const now = useCamerasNow(cameras);
  const stats = useAutoFrigateStats();
  const { data: workers, error: workersError } = useSWR<DetectionWorkers>(
    "browser_detection/devices",
    { refreshInterval: FAST_INTERVAL },
  );
  const messages = useMessages();
  // here, somebody wants to see it when a message is sent
  useSWR("messages", { refreshInterval: INTERVAL });
  const { disks, error: disksError } = useSecondDisk();
  const { data: storage } = useSWR<CameraStorage>("recordings/storage", {
    refreshInterval: STORAGE_INTERVAL,
  });
  const { data: secondLook, error: secondLookError } =
    useSWR<SecondLookProgress>("second_look", { refreshInterval: INTERVAL });

  const isOn = Object.values(now);
  const working = cameras.filter(({ name }) => !isCameraOffline(stats, name));
  const helpers = countHelpers(secondLook, workers);
  const isTracking = isOn.some(({ objects }) =>
    objects.some(({ isStill }) => !isStill),
  );
  const isSearching = isOn.some(({ isSearched }) => isSearched);
  const isFindingMore = useHasGrown(secondLook?.total_found);
  const flows: Record<WayName, Flow> = {
    toDetection: !isSearching
      ? "off"
      : !working.some(({ name }) => now[name]?.isSearched)
        ? "broken"
        : workers && getRate(workers) > 0
          ? "moving"
          : "still",
    toFound: !isSearching ? "off" : isTracking ? "moving" : "still",
    toMessages: useMessagesFlow(messages, stats, isTracking),
    toRecordings: !isOn.some(({ isRecorded }) => isRecorded)
      ? "off"
      : working.some(({ name }) => now[name]?.isRecorded)
        ? "moving"
        : "broken",
    toSecondLook: !secondLook?.enabled
      ? "off"
      : helpers > 0 || secondLook.kaggle.run
        ? "moving"
        : "still",
    toFoundAgain: !secondLook?.enabled
      ? "off"
      : isFindingMore
        ? "moving"
        : "still",
  };

  return (
    <div className="scrollbar-container size-full overflow-y-auto p-2 md:p-4">
      <div className="mb-5 px-1 md:px-0">
        <Heading as="h3" className="mb-0">
          {t("title")}
        </Heading>
        <p className="text-pretty text-sm text-muted-foreground">
          {t("description")}
        </p>
      </div>
      <div
        className="grid"
        style={{
          gridTemplateAreas: areas,
          gridTemplateColumns: columns,
          gridTemplateRows: rows,
        }}
      >
        <CamerasStation cameras={cameras} now={now} stats={stats} />
        <DetectionStation
          config={config}
          cameras={cameras.filter(({ name }) => now[name]?.isSearched)}
          others={cameras.filter(
            ({ name }) => now[name]?.isOn && !now[name].isSearched,
          )}
          workers={workers}
          hasFailed={!!workersError}
          stats={stats}
        />
        <FoundStation config={config} cameras={cameras} />
        <MessagesStation messages={messages} stats={stats} />
        <RecordingsStation
          cameras={cameras}
          now={now}
          storage={storage}
          disks={disks}
          hasFailed={!!disksError}
          stats={stats}
        />
        <SecondLookStation
          progress={secondLook}
          helpers={helpers}
          hasFailed={!!secondLookError}
        />
        {(Object.keys(directions) as WayName[]).map((name) => (
          <Way
            key={name}
            area={name}
            direction={directions[name]!}
            flow={isOn.length === 0 ? "still" : flows[name]}
            label={
              name === "toRecordings" && !isMedium
                ? t("fromCameras")
                : undefined
            }
          />
        ))}
      </div>
    </div>
  );
}

/** Whether news go out at the moment, to people or to other systems. */
function useMessagesFlow(
  { config, status }: Messages,
  stats: FrigateStats | undefined,
  isTracking: boolean,
): Flow {
  const channels = Object.values(status?.channels ?? {}).filter(
    ({ is_ready, is_blocked }) => is_ready && !is_blocked,
  );
  const isSent = useHasGrown(
    status && Math.max(0, ...channels.map(({ last_sent }) => last_sent ?? 0)),
  );
  const open = channels.filter(({ problem }) => !problem);
  const hasMqtt = !!config?.mqtt.enabled && !isMqttBlocked(config, stats);
  const isMqttFine = hasMqtt && stats?.service.mqtt_connected !== false;

  if (!hasMqtt && channels.length === 0) {
    return "off";
  }

  if (!isMqttFine && open.length === 0) {
    return "broken";
  }

  return isSent ||
    open.some(({ waiting }) => waiting > 0) ||
    // everything that's tracked is told there
    (isMqttFine && isTracking)
    ? "moving"
    : "still";
}

/** Whether a number has grown a moment ago, while somebody was looking. */
function useHasGrown(value: number | undefined): boolean {
  const [isGrowing, setIsGrowing] = useState(false);
  const last = useRef(value);

  useEffect(() => {
    if (
      value !== undefined &&
      last.current !== undefined &&
      value > last.current
    ) {
      setIsGrowing(true);
    }

    last.current = value;
  }, [value]);

  useEffect(() => {
    if (isGrowing) {
      const timeout = window.setTimeout(() => setIsGrowing(false), SHOW_TIME);
      return () => window.clearTimeout(timeout);
    }
  }, [isGrowing, value]);

  return isGrowing;
}
