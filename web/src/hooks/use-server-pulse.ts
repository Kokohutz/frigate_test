import axios from "axios";
import { useEffect, useRef, useState } from "react";
import { useSWRConfig } from "swr";
import {
  requestCameraActivityResync,
  useIsWsConnected,
  useWsUpdate,
} from "@/api/ws";
import { serverClock } from "@/lib/auto-view/serverClock";

const INTERVAL = 60_000;
const TIMEOUT = 10_000;
/** If the server is back this soon, that's not worth a word. */
const GRACE_TIME = 5_000;

/**
 * For a page that stays open for months: sees every minute, and whenever the connection
 * comes or goes, whether the server is still there. That also keeps the login alive and
 * the server's clock known.
 */
export function useServerPulse() {
  const isConnected = useIsWsConnected();
  const send = useWsUpdate();
  const { onError } = useSWRConfig();
  const [isReady, setIsReady] = useState(false);
  const [isAnswering, setIsAnswering] = useState(true);
  const [isOutdated, setIsOutdated] = useState(false);
  const [lostAt, setLostAt] = useState<number | null>(null);
  const version = useRef<string | null>(null);
  const wasThere = useRef(true);

  useEffect(() => {
    const check = async () => {
      let isThere = true;

      try {
        const { data, headers } = await axios.get<string>("version", {
          timeout: TIMEOUT,
        });
        serverClock.adjust(headers.date);

        if (version.current !== null && version.current !== data) {
          setIsOutdated(true);
        }

        version.current = data;
      } catch (error) {
        const status = axios.isAxiosError(error) && error.response?.status;
        isThere = status !== false && status !== undefined && status < 500;

        if (status === 401) {
          // leads to the login
          onError(error, "version", {} as Parameters<typeof onError>[2]);
        }
      }

      if (isThere && !wasThere.current) {
        // news may have been missed. If the connection for them is dead, this shows
        requestCameraActivityResync(() =>
          send({ topic: "onConnect", payload: "", retain: false }),
        );
      }

      wasThere.current = isThere;
      setIsAnswering(isThere);
      setIsReady(true);
    };
    const checkIfVisible = () => {
      if (document.visibilityState === "visible") {
        void check();
      }
    };

    void check();
    const timer = window.setInterval(check, INTERVAL);
    document.addEventListener("visibilitychange", checkIfVisible);

    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", checkIfVisible);
    };
    // what SWR has in its settings stays the same
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [send, isConnected]);

  const isLost = !isConnected || !isAnswering;

  useEffect(() => {
    if (isLost) {
      const time = serverClock.now();
      const timer = window.setTimeout(() => setLostAt(time), GRACE_TIME);

      return () => {
        window.clearTimeout(timer);
        setLostAt(null);
      };
    }
  }, [isLost]);

  return {
    /** The first answer is there, so the server's clock is known. */
    isReady,
    /** Since when there's been no word from the server, null if everything is fine. */
    lostAt,
    /** Frigate has got an update since the page was loaded. */
    isOutdated,
  };
}
