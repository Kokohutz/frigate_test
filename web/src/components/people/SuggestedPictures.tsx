import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { baseUrl } from "@/api/baseUrl";
import { useResizeObserver } from "@/hooks/resize-observer";
import type { Sighting } from "@/hooks/use-sightings";
import { choosePictures } from "@/lib/people-recognition/suggestions";
import { cn } from "@/lib/utils";

/** In pixels, as in the styles below. */
const SIZE = 56;
const GAP = 6;

type SuggestedPicturesProps = {
  /** The best one first. */
  sightings: Sighting[];
  /** The address of all of them. */
  to: string;
  className?: string;
};

/** Some of the pictures, as many as fit, and how many more there are. */
export default function SuggestedPictures({
  sightings,
  to,
  className,
}: SuggestedPicturesProps) {
  const { t, i18n } = useTranslation(["views/people"]);
  // it can only be measured once it's there, and that has to be noticed
  const [row, setRow] = useState<HTMLAnchorElement | null>(null);
  const [{ width }] = useResizeObserver({ current: row });
  const [shown, setShown] = useState<string[]>([]);
  const ids = useMemo(() => sightings.map(({ id }) => id), [sightings]);
  const room = Math.floor((width + GAP) / (SIZE + GAP));
  // the last place is for how many more there are
  const next = choosePictures(
    shown,
    ids,
    ids.length > room ? Math.max(room - 1, 0) : room,
  );
  const more = ids.length - next.length;

  if (next.join() !== shown.join()) {
    setShown(next);
  }

  return (
    <Link
      ref={setRow}
      to={to}
      className={cn(
        "flex h-14 min-w-0 gap-1.5 rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-selected focus-visible:ring-offset-2 focus-visible:ring-offset-background",
        className,
      )}
      aria-label={t("suggestions.show", { count: ids.length })}
      title={t("suggestions.show", { count: ids.length })}
    >
      {width > 0 &&
        next.map((id) => (
          <img
            key={id}
            className="size-14 shrink-0 rounded-lg bg-secondary object-cover"
            src={`${baseUrl}api/events/${id}/thumbnail.webp`}
            alt=""
          />
        ))}
      {width > 0 && more > 0 && (
        <span className="flex size-14 shrink-0 items-center justify-center rounded-lg bg-secondary text-sm font-medium tabular-nums text-primary">
          {`+${more.toLocaleString(i18n.language)}`}
        </span>
      )}
    </Link>
  );
}
