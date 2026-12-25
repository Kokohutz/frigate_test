import { isEqual } from "lodash";
import { useEffect, useRef, useState } from "react";
import useSWR from "swr";
import {
  getWsTopicValue,
  requestCameraActivityResync,
  subscribeWsTopic,
  useWsUpdate,
} from "@/api/ws";
import useDeepMemo from "@/hooks/use-deep-memo";
import { useHabits } from "@/hooks/use-habits";
import { Director, Shot } from "@/lib/auto-view/director";
import { Happening, Happenings } from "@/lib/auto-view/happenings";
import { serverClock } from "@/lib/auto-view/serverClock";
import { CameraConfig, FrigateConfig } from "@/types/frigateConfig";
import {
  FrigateCameraState,
  FrigateEvent,
  FrigateReview,
  FrigateSounds,
} from "@/types/ws";
import { getAttributeLabels } from "@/utils/iconUtil";

/** Even without news, some things are over after a while. */
const INTERVAL = 500;
/** Somebody may call things normal elsewhere, while this page is open for months. */
const HABITS_INTERVAL = 60_000;

type AutoViewOptions = {
  /** What isn't an alert doesn't count. */
  isAlertsOnly: boolean;
  /** How many cameras may be in front at once. */
  maxShots: number;
  /** The server's clock is known. */
  isReady: boolean;
};

type AutoViewState = {
  /** The cameras in front, in the order of all cameras. */
  shots: Shot[];
  /** Everything that goes on. */
  happenings: Happening[];
};

/** Decides which cameras to show in front, by what goes on there right now. */
export function useAutoView(
  cameras: CameraConfig[],
  { isAlertsOnly, maxShots, isReady }: AutoViewOptions,
): AutoViewState {
  const send = useWsUpdate();
  const [state, setState] = useState<AutoViewState>({
    shots: [],
    happenings: [],
  });
  const update = useRef<() => void>(() => undefined);
  const { normal } = useHabits(HABITS_INTERVAL);
  const options = useRef({ isAlertsOnly, maxShots, normal });
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  const attributes = useDeepMemo(getAttributeLabels(config));

  useEffect(() => {
    options.current = { isAlertsOnly, maxShots, normal };
    update.current();
  }, [isAlertsOnly, maxShots, normal]);

  useEffect(() => {
    if (!isReady) {
      return;
    }

    const happenings = new Happenings(cameras, attributes);
    const director = new Director(cameras.map(({ name }) => name));

    update.current = () => {
      const { isAlertsOnly, maxShots, normal } = options.current;
      const now = serverClock.now();
      const current = happenings
        .at(now)
        .filter(({ severity }) => !isAlertsOnly || severity === "alert")
        .map((one) =>
          // nothing stands out until it's known what doesn't
          (normal?.has(one.id) ?? true) ? { ...one, unusual: null } : one,
        );
      const shots = director.next(current, maxShots, now);
      const state = { shots, happenings: current };
      setState((last) => (isEqual(last, state) ? last : state));
    };

    /** Takes in each message, even if several arrive at once. */
    function listen<T>(topic: string, take: (news: T, now: number) => void) {
      return subscribeWsTopic(topic, () => {
        const news = getWsTopicValue(topic);
        take(
          (typeof news === "string" ? JSON.parse(news) : news) as T,
          serverClock.now(),
        );
        update.current();
      });
    }

    const unsubscribes = [
      listen<FrigateEvent>("events", (event, now) =>
        happenings.noteObject(event, now),
      ),
      listen<FrigateReview>("reviews", (review, now) =>
        happenings.noteReview(review, now),
      ),
      listen<FrigateSounds>("audio_detections", (sounds, now) =>
        happenings.noteSounds(sounds, now),
      ),
      ...cameras.map(({ name }) =>
        listen<FrigateCameraState>(`camera_activity/${name}`, (state, now) =>
          happenings.noteState(name, state, now),
        ),
      ),
    ];
    // what goes on already
    requestCameraActivityResync(() =>
      send({ topic: "onConnect", payload: "", retain: false }),
    );
    const timer = window.setInterval(() => update.current(), INTERVAL);

    return () => {
      unsubscribes.forEach((unsubscribe) => unsubscribe());
      window.clearInterval(timer);
      update.current = () => undefined;
    };
  }, [cameras, attributes, isReady, send]);

  return state;
}
