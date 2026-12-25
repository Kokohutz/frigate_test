import { useCallback, useMemo } from "react";
import axios from "axios";
import useSWR from "swr";
import { UnusualReason } from "@/lib/unusual";

/** What one kind of objects usually does in front of a camera. */
export type Habit = {
  /** On how many of the last days it would have been seen, for each hour in UTC. */
  watched: number[];
  /** On how many of them there was one. */
  seen: number[];
  /** What somebody has called normal, and until when that counts for others, too. */
  accepted: { id: string; reason: UnusualReason; until: number }[];
};

export type CameraHabits = {
  enabled: boolean;
  /** Whether the server has read everything that it has about the last weeks. */
  ready: boolean;
  /** How many days it has to know before it can tell what's unusual. */
  days_needed: number;
  /** For each kind of objects. */
  objects: Record<string, Habit>;
};

/** For each camera. */
export type Habits = Record<string, CameraHabits>;

/** What usually happens in front of the cameras, and what somebody has called normal. */
export function useHabits(refreshInterval = 0) {
  const { data, error, mutate } = useSWR<Habits>("habits", {
    revalidateOnFocus: false,
    refreshInterval,
  });

  /** Until when, by the objects' ids. Undefined as long as that isn't known. */
  const normal = useMemo<ReadonlyMap<string, number> | undefined>(() => {
    if (!data) {
      return error ? new Map() : undefined;
    }

    return new Map(
      Object.values(data).flatMap(({ objects }) =>
        Object.values(objects).flatMap(({ accepted }) =>
          accepted.map(({ id, until }) => [id, until] as const),
        ),
      ),
    );
  }, [data, error]);

  const callNormal = useCallback(
    async (id: string) => {
      await axios.post("habits/accepted", { id });
      await mutate();
    },
    [mutate],
  );
  const callUnusual = useCallback(
    async (id: string) => {
      await axios.delete(`habits/accepted/${id}`);
      await mutate();
    },
    [mutate],
  );
  const startAnew = useCallback(
    async (camera: string) => {
      await axios.delete(`habits/${camera}`);
      await mutate();
    },
    [mutate],
  );

  return { habits: data, normal, callNormal, callUnusual, startAnew };
}
