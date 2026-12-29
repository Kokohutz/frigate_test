import axios from "axios";
import { useEffect, useRef } from "react";

export type MotionTrial = {
  threshold: number;
  contour_area: number;
  improve_contrast: boolean;
};

// a slider moves through many values on its way
const DEBOUNCE = 150;

// the server goes back to the saved settings after 90 seconds without news
const RENEW_INTERVAL = 30_000;

/**
 * Let a camera look for motion with other settings before they are saved, for as
 * long as somebody looks at it.
 *
 * @param wanted What to try, or null to go by the saved settings
 */
export function useMotionTrial(camera: string, wanted: MotionTrial | null) {
  const isTrying = useRef(false);
  const url = `builder/motion_trial/${encodeURIComponent(camera)}`;
  const body = wanted && JSON.stringify(wanted);

  useEffect(() => {
    if (!body) {
      if (isTrying.current) {
        isTrying.current = false;
        axios.delete(url).catch(() => {});
      }
      return;
    }

    const start = () => {
      isTrying.current = true;
      // it's repeated anyway, and the picture shows whether it works
      axios.post(url, JSON.parse(body)).catch(() => {});
    };
    const timeout = setTimeout(start, DEBOUNCE);
    const interval = setInterval(start, RENEW_INTERVAL);
    return () => {
      clearTimeout(timeout);
      clearInterval(interval);
    };
  }, [url, body]);

  useEffect(
    () => () => {
      if (isTrying.current) {
        isTrying.current = false;
        axios.delete(url).catch(() => {});
      }
    },
    [url],
  );
}
