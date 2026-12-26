import { useCallback } from "react";
import { useTranslation } from "react-i18next";
import { CompassPoint, compassPoint } from "@/lib/paths/direction";

/** Returns a function that names a direction, in radians clockwise from the right. */
export function useDirectionText() {
  const { t } = useTranslation(["views/paths"]);

  return useCallback(
    (angle: number): string => {
      const point: CompassPoint = compassPoint(angle);
      return t(`direction.${point}`);
    },
    [t],
  );
}
