import { LuArrowRight } from "react-icons/lu";
import { cn } from "@/lib/utils";

type DirectionArrowProps = {
  className?: string;
  /** In radians, clockwise from the right. */
  angle: number;
};

export default function DirectionArrow({
  className,
  angle,
}: DirectionArrowProps) {
  return (
    <LuArrowRight
      className={cn("size-4 shrink-0", className)}
      style={{ transform: `rotate(${angle}rad)` }}
      aria-hidden
    />
  );
}
