import { useState } from "react";
import { baseUrl } from "@/api/baseUrl";
import { cn } from "@/lib/utils";

type PlatePictureProps = {
  /** Of the vehicle. */
  id: string;
  /** What to say about it, if nothing next to it does. */
  alt?: string;
  className?: string;
};

/** The plate itself, cut out of the picture of a camera. */
export default function PlatePicture({
  id,
  alt = "",
  className,
}: PlatePictureProps) {
  const [isBroken, setIsBroken] = useState(false);

  // it may have been deleted since
  return isBroken ? null : (
    <img
      className={cn("rounded bg-secondary object-contain", className)}
      src={`${baseUrl}api/plates/sightings/${id}/picture`}
      alt={alt}
      loading="lazy"
      onError={() => setIsBroken(true)}
    />
  );
}
