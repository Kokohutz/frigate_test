import { useCallback } from "react";
import { isMobileOnly } from "react-device-detect";
import { useTranslation } from "react-i18next";
import { TbUserScan } from "react-icons/tb";
import FollowMap from "@/components/detection/FollowMap";
import LiveObjectCard from "@/components/detection/LiveObjectCard";
import { Button } from "@/components/ui/button";
import { RecordingDetection } from "@/hooks/use-recording-detection";

type RecordingOverlayProps = {
  recordingDetection: RecordingDetection;
};

/** What this device knows about the picture of a recording, on top of it. */
export default function RecordingOverlay({
  recordingDetection: { objects, follow, save },
}: RecordingOverlayProps) {
  const { t } = useTranslation(["views/live"]);
  const { selectedId, select, isFollowingSelected } = follow;
  const deselect = useCallback(() => select(null), [select]);

  if (!objects) {
    return null;
  }

  return (
    <div className="pointer-events-none absolute inset-x-2 top-2 z-40 flex items-start gap-2 *:pointer-events-auto md:inset-x-3 md:top-3">
      {selectedId !== null && (
        <LiveObjectCard
          className="w-full md:max-w-80"
          tracker={objects.tracker}
          element={objects.element}
          objectId={selectedId}
          isRecording
          onSave={save}
          // there, the picture isn't much larger than the whole card
          isCompact={isMobileOnly}
          onClose={deselect}
        >
          <Button
            size="sm"
            className="gap-2"
            variant={isFollowingSelected ? "select" : "default"}
            aria-pressed={isFollowingSelected}
            onClick={() => follow.setIsFollowingSelected(!isFollowingSelected)}
          >
            <TbUserScan className="size-4 shrink-0" />
            {t("deviceDetection.follow.object")}
          </Button>
        </LiveObjectCard>
      )}
      {follow.isZoomed && !(isMobileOnly && selectedId !== null) && (
        <FollowMap
          className="ml-auto shrink-0"
          liveObjects={objects}
          view={follow.view}
          onClose={follow.showAll}
        />
      )}
    </div>
  );
}
