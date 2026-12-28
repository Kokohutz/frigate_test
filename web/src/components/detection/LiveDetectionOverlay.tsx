import { useCallback } from "react";
import { isMobileOnly } from "react-device-detect";
import { useTranslation } from "react-i18next";
import { TbUserScan } from "react-icons/tb";
import DeviceDetectionChip from "@/components/detection/DeviceDetectionChip";
import FollowMap from "@/components/detection/FollowMap";
import FollowToggle from "@/components/detection/FollowToggle";
import LiveObjectCard from "@/components/detection/LiveObjectCard";
import SmoothToggle from "@/components/smooth-video/SmoothToggle";
import { Button } from "@/components/ui/button";
import { LiveFollow } from "@/hooks/use-live-follow";
import { cn } from "@/lib/utils";

type LiveDetectionOverlayProps = {
  className?: string;
  camera: string;
  follow: LiveFollow;
  /** The switches are nowhere else on the page. */
  hasControls: boolean;
  /** The picture has to stay as it is. */
  isBlocked: boolean;
};

/** What this device knows about a live picture, on top of it. */
export default function LiveDetectionOverlay({
  className,
  camera,
  follow,
  hasControls,
  isBlocked,
}: LiveDetectionOverlayProps) {
  const { t } = useTranslation(["views/live"]);
  const { liveObjects, selectedId, select, isFollowingSelected } = follow;
  const deselect = useCallback(() => select(null), [select]);

  return (
    <div
      className={cn(
        "pointer-events-none flex items-start justify-end gap-2 *:pointer-events-auto",
        className,
      )}
    >
      {liveObjects && follow.isZoomed && (
        <FollowMap
          // on phones, everything together would cover what's followed
          className={isMobileOnly ? "mb-auto" : undefined}
          liveObjects={liveObjects}
          view={follow.view}
          onClose={follow.showAll}
        />
      )}
      {liveObjects && selectedId !== null && (
        <LiveObjectCard
          className="w-full max-w-80"
          tracker={liveObjects.tracker}
          element={liveObjects.element}
          objectId={selectedId}
          isCompact={isMobileOnly && isFollowingSelected}
          onClose={deselect}
        >
          <Button
            size="sm"
            className="gap-2"
            variant={isFollowingSelected ? "select" : "default"}
            aria-pressed={isFollowingSelected}
            disabled={isBlocked}
            onClick={() => follow.setIsFollowingSelected(!isFollowingSelected)}
          >
            <TbUserScan className="size-4 shrink-0" />
            {t("deviceDetection.follow.object")}
          </Button>
        </LiveObjectCard>
      )}
      {hasControls && (
        <div className="flex flex-wrap gap-2">
          <DeviceDetectionChip variant="overlay" />
          <FollowToggle
            variant="overlay"
            camera={camera}
            follow={follow}
            disabled={isBlocked}
          />
          <SmoothToggle variant="overlay" />
        </div>
      )}
    </div>
  );
}
