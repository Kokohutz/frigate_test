import { cn } from "@/lib/utils";

/** What the server's CPU time goes to. */
export type CostPart = "video" | "look" | "follow" | "rest" | "others" | "free";

/** The same thing has the same color, wherever it's shown. */
const COLORS: Record<CostPart, string> = {
  video: "bg-[#257de0] dark:bg-[#338ced]",
  look: "bg-[#e2601f] dark:bg-[#e76624]",
  follow: "bg-[#00a07f] dark:bg-[#00a888]",
  rest: "bg-[#8a8f98]",
  // not a part of Frigate, so it doesn't look like one
  others:
    "bg-[linear-gradient(135deg,#8a8f98_18%,transparent_18%_50%,#8a8f98_50%_68%,transparent_68%)] bg-[length:6px_6px]",
  free: "bg-secondary",
};

export function Swatch({ part }: { part: CostPart }) {
  return (
    <span
      className={cn(
        "inline-block size-2.5 shrink-0 rounded-[3px]",
        COLORS[part],
        part === "free" && "border border-input",
      )}
      aria-hidden
    />
  );
}

type CostBarProps = {
  costs: [CostPart, number][];
  /** What the whole width stands for. */
  max: number;
  className?: string;
};

/** How much goes to what. Numbers next to it tell the same. */
export function CostBar({ costs, max, className }: CostBarProps) {
  const total = costs.reduce((sum, [, cost]) => sum + cost, 0);

  return (
    <div
      className={cn(
        "flex h-2 gap-0.5 overflow-hidden rounded-full bg-secondary",
        className,
      )}
      aria-hidden
    >
      {costs
        .filter(([, cost]) => cost > 0)
        .map(([part, cost]) => (
          <div
            key={part}
            className={cn(
              "min-w-0.5 basis-0 transition-[flex-grow] duration-200 motion-reduce:transition-none",
              COLORS[part],
            )}
            style={{ flexGrow: cost }}
          />
        ))}
      {total < max && (
        <div className="basis-0" style={{ flexGrow: max - total }} />
      )}
    </div>
  );
}
