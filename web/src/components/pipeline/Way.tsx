import { FaTriangleExclamation } from "react-icons/fa6";
import {
  LuArrowDown,
  LuArrowLeft,
  LuArrowRight,
  LuArrowUp,
} from "react-icons/lu";
import { cn } from "@/lib/utils";

export type Direction = "right" | "left" | "down" | "up";

/**
 * What goes along a way: something right now, nothing at the moment, nothing because
 * something is wrong, or nothing at all because it's turned off.
 */
export type Flow = "moving" | "still" | "broken" | "off";

const ARROWS = {
  right: LuArrowRight,
  left: LuArrowLeft,
  down: LuArrowDown,
  up: LuArrowUp,
};

type WayProps = {
  /** Its place on the map. */
  area: string;
  direction: Direction;
  flow: Flow;
  /** Where it comes from or leads to, if that's not next to it. */
  label?: string;
};

/** What connects two stations. The stations themselves tell in words how they are doing. */
export default function Way({ area, direction, flow, label }: WayProps) {
  const isUpright = direction === "down" || direction === "up";
  const isBackwards = direction === "left" || direction === "up";
  const Arrow = ARROWS[direction];

  return (
    <div
      className={cn(
        "flex items-center justify-center",
        isUpright ? "min-h-11 flex-col py-1" : "px-1",
      )}
      style={{ gridArea: area }}
      data-testid={`way-${area}`}
      data-flow={flow}
    >
      {label && <p className="pb-0.5 text-xs text-muted-foreground">{label}</p>}
      <div
        aria-hidden
        className={cn(
          "flex flex-1 items-center",
          isUpright
            ? isBackwards
              ? "flex-col-reverse"
              : "flex-col"
            : isBackwards
              ? "flex-row-reverse"
              : "flex-row",
        )}
      >
        <div
          className={cn(
            "relative [container-type:size]",
            // the dots can't tell how far they have to go if it's stretched upwards
            isUpright ? "h-6 w-1.5" : "h-1.5 min-w-4 flex-1",
          )}
        >
          <span
            className={cn(
              "absolute",
              isUpright
                ? "inset-y-0 left-1/2 -translate-x-1/2 border-l"
                : "inset-x-0 top-1/2 -translate-y-1/2 border-t",
              "border-muted-foreground/60",
              (flow === "off" || flow === "broken") && "border-dashed",
              // for everybody who doesn't want things to move
              flow === "moving" &&
                "motion-reduce:border-[#257de0] motion-reduce:dark:border-[#338ced]",
            )}
          />
          {flow === "moving" &&
            [0, 1].map((index) => (
              <span
                key={index}
                className={cn(
                  "absolute left-0 top-0 size-1.5 animate-travel rounded-full bg-[#257de0] motion-reduce:hidden dark:bg-[#338ced]",
                  isBackwards && "[animation-direction:reverse]",
                )}
                style={{ animationDelay: `${index * -0.9}s` }}
              />
            ))}
        </div>
        {flow === "broken" ? (
          <FaTriangleExclamation className="m-0.5 size-3.5 shrink-0 text-yellow-500" />
        ) : (
          <Arrow
            className={cn(
              "size-4 shrink-0 text-muted-foreground",
              {
                right: "-ml-1.5",
                left: "-mr-1.5",
                down: "-mt-1.5",
                up: "-mb-1.5",
              }[direction],
            )}
          />
        )}
      </div>
    </div>
  );
}
