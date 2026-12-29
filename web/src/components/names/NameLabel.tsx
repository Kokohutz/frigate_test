import { useMemo } from "react";
import { LuUser } from "react-icons/lu";
import useSWR from "swr";
import { namesOf } from "@/lib/names";
import { cn } from "@/lib/utils";
import { FrigateConfig } from "@/types/frigateConfig";
import { ReviewSegment } from "@/types/review";
import { getAttributeLabels } from "@/utils/iconUtil";

type NameLabelProps = {
  className?: string;
  review: ReviewSegment;
};

/** Says who was there, if somebody has told Frigate their names. */
export default function NameLabel({ className, review }: NameLabelProps) {
  const { data: config } = useSWR<FrigateConfig>("config");
  const names = useMemo(
    () => namesOf(review, config ? getAttributeLabels(config) : []),
    [review, config],
  );

  if (names.length === 0) {
    return null;
  }

  return (
    <div
      className={cn(
        "flex min-w-0 items-center gap-1.5 text-xs font-medium",
        className,
      )}
    >
      <LuUser className="size-3 shrink-0" />
      <span className="truncate">{names.join(", ")}</span>
    </div>
  );
}
