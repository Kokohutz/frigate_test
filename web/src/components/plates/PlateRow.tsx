import { useState } from "react";
import { useTranslation } from "react-i18next";
import { baseUrl } from "@/api/baseUrl";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import { useTimeText } from "@/hooks/use-time-text";
import { tileIdOf } from "@/lib/people";
import { cn } from "@/lib/utils";
import type { PlateSighting } from "@/types/plates";
import { getIconForLabel } from "@/utils/iconUtil";
import PlatePicture from "./PlatePicture";
import PlateText from "./PlateText";

type PlateRowProps = {
  sighting: PlateSighting;
  /** Whether it matters which camera it was. */
  hasCamera: boolean;
  isOpened: boolean;
  onOpen: (id: string) => void;
};

/** One vehicle: its picture, what the plate says, when and where that was. */
export default function PlateRow({
  sighting,
  hasCamera,
  isOpened,
  onOpen,
}: PlateRowProps) {
  const { t } = useTranslation(["views/plates"]);
  const timeText = useTimeText();
  const { id, name, plate, is_sure, camera, start_time } = sighting;

  return (
    <li>
      <button
        id={tileIdOf(id)}
        className={cn(
          "flex w-full scroll-my-12 items-center gap-3 rounded-lg px-2 py-2 text-left outline-none transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-selected md:px-1",
          isOpened
            ? "bg-secondary"
            : "[@media(hover:hover)]:hover:bg-secondary/60",
        )}
        aria-haspopup="dialog"
        aria-expanded={isOpened}
        onClick={() => onOpen(id)}
      >
        <VehiclePicture sighting={sighting} className="size-16" />
        <span className="min-w-0 flex-1">
          <PlateText
            className={cn(
              "block truncate text-lg leading-6",
              is_sure ? "text-primary" : "text-muted-foreground",
            )}
          >
            {plate}
          </PlateText>
          {(name || !is_sure) && (
            <span className="block truncate text-sm font-medium text-primary">
              {name || t("unsure")}
            </span>
          )}
          <span className="flex text-xs text-muted-foreground">
            <span className="shrink-0 whitespace-pre tabular-nums">
              {timeText(start_time, "minute")}
              {hasCamera && ", "}
            </span>
            {hasCamera && (
              <CameraNameLabel
                className="cursor-[inherit] truncate leading-4 smart-capitalize"
                camera={camera}
              />
            )}
          </span>
        </span>
        {sighting.has_plate_picture && (
          <PlatePicture id={id} className="h-10 max-w-24 shrink-0" />
        )}
      </button>
    </li>
  );
}

/** What the vehicle looks like, or what kind it is if that picture is gone. */
export function VehiclePicture({
  sighting: { id, label },
  className,
}: {
  sighting: PlateSighting;
  className: string;
}) {
  const [isBroken, setIsBroken] = useState(false);

  return (
    <span
      className={cn(
        "flex shrink-0 items-center justify-center overflow-hidden rounded-lg bg-secondary text-secondary-foreground",
        className,
      )}
    >
      {isBroken ? (
        getIconForLabel(label, "object", "size-6")
      ) : (
        <img
          className="size-full object-cover"
          src={`${baseUrl}api/events/${id}/thumbnail.webp`}
          alt=""
          loading="lazy"
          onError={() => setIsBroken(true)}
        />
      )}
    </span>
  );
}
