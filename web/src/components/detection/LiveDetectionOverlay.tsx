import { useCallback, useEffect, useState } from "react";
import { isMobileOnly } from "react-device-detect";
import { useTranslation } from "react-i18next";
import { TbUserScan } from "react-icons/tb";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import DeviceDetectionChip from "@/components/detection/DeviceDetectionChip";
import FollowToggle from "@/components/detection/FollowToggle";
import LiveObjectCard from "@/components/detection/LiveObjectCard";
import NamePicker from "@/components/names/NamePicker";
import SmoothToggle from "@/components/smooth-video/SmoothToggle";
import { Button } from "@/components/ui/button";
import ZoomMap from "@/components/zoom/ZoomMap";
import { useIgnorePlace } from "@/hooks/use-ignore-place";
import { useIsAdmin } from "@/hooks/use-is-admin";
import type { LiveObjects } from "@/hooks/use-device-detection";
import { LiveFollow } from "@/hooks/use-live-follow";
import { useGiveName } from "@/hooks/use-names";
import type { TrackedObject } from "@/lib/browser-detection/tracker";
import { kindOf } from "@/lib/paths/kinds";
import type { Pointed } from "@/lib/people-recognition/livePeople";
import { cn } from "@/lib/utils";

type LiveDetectionOverlayProps = SelectedObjectProps & {
  className?: string;
  /** The switches are nowhere else on the page. */
  hasControls: boolean;
};

/** What this device knows about a live picture, on top of it. */
export default function LiveDetectionOverlay({
  className,
  camera,
  follow,
  hasControls,
  isBlocked,
}: LiveDetectionOverlayProps) {
  const { selectedId, isFollowingSelected } = follow;
  const isCardOpen = selectedId !== null && !isFollowingSelected;

  return (
    <div
      className={cn(
        "pointer-events-none flex items-start justify-end gap-2 *:pointer-events-auto",
        className,
      )}
    >
      {/* a phone's picture isn't high enough for both */}
      {!(isMobileOnly && isCardOpen) && (
        <ZoomMap
          // on phones, everything together would cover what's followed
          className={isMobileOnly ? "mb-auto" : undefined}
          follow={follow}
        />
      )}
      <SelectedObject camera={camera} follow={follow} isBlocked={isBlocked} />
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

type SelectedObjectProps = {
  camera: string;
  follow: LiveFollow;
  /** The picture has to stay as it is. */
  isBlocked: boolean;
};

/** More about the object that somebody has tapped. */
export function SelectedObject({
  camera,
  follow,
  isBlocked,
}: SelectedObjectProps) {
  const { t } = useTranslation(["views/live"]);
  const { liveObjects, selectedId, select, isFollowingSelected } = follow;
  const deselect = useCallback(() => select(null), [select]);
  const [isNaming, setIsNaming] = useState(false);

  return liveObjects && selectedId !== null ? (
    <LiveObjectCard
      className="w-full max-w-80"
      tracker={liveObjects.tracker}
      element={liveObjects.element}
      objectId={selectedId}
      isCompact={isMobileOnly && isFollowingSelected}
      onClose={deselect}
      isKept={isNaming}
      more={(object) => (
        <Corrections
          camera={camera}
          object={object}
          liveObjects={liveObjects}
          onNaming={setIsNaming}
          onSelect={select}
        />
      )}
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
  ) : null;
}

type CorrectionsProps = {
  camera: string;
  object: TrackedObject;
  liveObjects: LiveObjects;
  onNaming: (isNaming: boolean) => void;
  /** @param id - The object to go on with, null if there's none */
  onSelect: (id: number | null) => void;
};

/** Whom a name is about. */
type Target = { id: string; name: string | null; pointed?: Pointed };

/** What only a human knows about an object. */
function Corrections({
  camera,
  object,
  liveObjects: { tracker, people },
  onNaming,
  onSelect,
}: CorrectionsProps) {
  const { t } = useTranslation(["views/live", "components/names"]);
  const { label, name, box, eventId } = object;
  const isAdmin = useIsAdmin();
  const ignore = useIgnorePlace(camera);
  const giveName = useGiveName();
  const [isSaving, setIsSaving] = useState(false);
  // while somebody enters the name, this may turn out to be another object
  const [target, setTarget] = useState<Target | null>(null);
  const pointed = target?.pointed;

  useEffect(() => pointed?.release, [pointed]);

  if (!isAdmin) {
    return null;
  }

  const onOpenChange = (isOpen: boolean) => {
    if (!isOpen) {
      pointed?.release();
    } else if (eventId) {
      const pointed = people?.point(object, eventId);
      setTarget({ id: eventId, name, pointed });
    }

    onNaming(isOpen);
  };
  const { id, name: formerName } = target ?? { id: eventId, name };

  /** Go on with whoever has got the name, as somebody else may be in the box by now. */
  const onNamed = async (name: string) => {
    const boxId = await pointed?.name(name);
    const named = tracker
      .at()
      .find((found) =>
        boxId === undefined ? found.id === object.id : found.boxId === boxId,
      );
    onSelect(named?.id ?? null);
  };

  const onIgnore = async () => {
    setIsSaving(true);

    if (await ignore(label, box)) {
      onSelect(null);
    }

    setIsSaving(false);
  };
  const whoIsThis = (
    <Button
      size="sm"
      // it's a name for what is saved
      disabled={!eventId}
      title={eventId ? undefined : t("deviceDetection.object.nameLater")}
    >
      {name
        ? t("change", { ns: "components/names" })
        : t("title.person", { ns: "components/names" })}
    </Button>
  );

  return (
    <>
      {kindOf(label) === "people" &&
        (id ? (
          <NamePicker
            ids={[id]}
            label={label}
            name={formerName}
            picture={pointed?.picture}
            // it's also about how they look right now, so tapping them again corrects it
            giveName={(ids, name) => giveName(ids, name, { isFinal: true })}
            onNamed={(name) => void onNamed(name)}
            onOpenChange={onOpenChange}
          >
            {whoIsThis}
          </NamePicker>
        ) : (
          whoIsThis
        ))}
      <Button
        size="sm"
        className="gap-2"
        disabled={isSaving}
        title={t("deviceDetection.object.ignoreHint")}
        onClick={() => void onIgnore()}
      >
        {isSaving && <ActivityIndicator className="shrink-0" size={16} />}
        {t(
          `deviceDetection.object.ignore.${label === "person" ? "person" : "other"}`,
        )}
      </Button>
    </>
  );
}
