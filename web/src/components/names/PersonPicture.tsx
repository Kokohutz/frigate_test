import { useState } from "react";
import { baseUrl } from "@/api/baseUrl";
import type { KnownName } from "@/hooks/use-names";
import { cn } from "@/lib/utils";
import { getIconForLabel } from "@/utils/iconUtil";

type PersonPictureProps = {
  person: Pick<KnownName, "label" | "picture" | "last_id">;
  /** Has to say how large it is. */
  className: string;
};

/** What somebody looks like who has a name. */
export default function PersonPicture({
  person: { label, picture, last_id },
  className,
}: PersonPictureProps) {
  const [broken, setBroken] = useState<string[]>([]);
  const source = [
    picture && `names/${picture}/picture.webp`,
    // that's as good as it gets without a snapshot
    last_id && `events/${last_id}/thumbnail.webp`,
  ].find((source) => source && !broken.includes(source));

  if (!source) {
    return (
      <span
        className={cn(
          "flex shrink-0 items-center justify-center rounded-full bg-secondary text-secondary-foreground",
          className,
        )}
      >
        {getIconForLabel(label, "object", "size-1/2")}
      </span>
    );
  }

  return (
    <img
      className={cn(
        "shrink-0 rounded-full bg-secondary object-cover",
        className,
      )}
      src={`${baseUrl}api/${source}`}
      alt=""
      loading="lazy"
      // somebody may want to drop a picture on it, not to drag it
      draggable={false}
      onError={() => setBroken([...broken, source])}
    />
  );
}
