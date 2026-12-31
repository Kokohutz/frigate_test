import { cn } from "@/lib/utils";

type ComparisonProps = {
  /** What it takes without what is shown here. */
  before: number;
  /** Undefined as long as that isn't known. */
  now?: number;
  /** What the whole width stands for. */
  max?: number;
  className?: string;
  /** What the part for now looks like. */
  nowClassName?: string;
};

/** What something takes now, in front of what it would take. Numbers next to it tell the same. */
export function Comparison({
  before,
  now,
  max = Math.max(before, now ?? 0) || 1,
  className,
  nowClassName = "bg-selected",
}: ComparisonProps) {
  return (
    <div
      className={cn(
        "relative h-2 overflow-hidden rounded-full bg-secondary",
        className,
      )}
      aria-hidden
    >
      <div
        className="absolute inset-y-0 left-0 bg-[linear-gradient(135deg,#8a8f98_12%,transparent_12%_50%,#8a8f98_50%_62%,transparent_62%)] bg-[length:6px_6px]"
        style={{ width: `${(100 * before) / max}%` }}
      />
      {now !== undefined && (
        <div
          className={cn(
            "absolute inset-y-0 left-0 rounded-full transition-[width] duration-200 motion-reduce:transition-none",
            nowClassName,
          )}
          style={{ width: `${(100 * now) / max}%` }}
        />
      )}
    </div>
  );
}
