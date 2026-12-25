import * as Slider from "@radix-ui/react-slider";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";

type PartSliderProps = {
  /** How many bars there are above. */
  count: number;
  /** The first bar that's chosen. */
  from: number;
  /** The first one after it that isn't. */
  to: number;
  onChange: (from: number, to: number, isDone: boolean) => void;
  /** Tells what's at one of the edges between the bars. */
  textAt: (edge: number) => string;
};

/** Two handles below the bars, exactly at the edges between them. */
export default function PartSlider({
  count,
  from,
  to,
  onChange,
  textAt,
}: PartSliderProps) {
  const { t } = useTranslation(["views/paths"]);
  const isAll = from === 0 && to === count;

  return (
    <Slider.Root
      // the handles stay within the slider, so it has to be wider than the bars
      className="relative -mx-2 flex h-6 touch-none items-center"
      min={0}
      max={count}
      step={1}
      minStepsBetweenThumbs={1}
      value={[from, to]}
      onValueChange={([from, to]) => onChange(from, to, false)}
      onValueCommit={([from, to]) => onChange(from, to, true)}
    >
      <Slider.Track className="relative mx-2 h-1 grow rounded-full bg-secondary">
        <Slider.Range
          className={cn(
            "absolute h-full rounded-full",
            isAll ? "bg-muted-foreground/50" : "bg-selected",
          )}
        />
      </Slider.Track>
      {[from, to].map((edge, i) => (
        <Slider.Thumb
          key={i}
          className={cn(
            "relative block size-4 cursor-col-resize rounded-full border-2 border-background transition-colors",
            // a finger needs more room
            "after:absolute after:-inset-3",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            isAll ? "bg-muted-foreground" : "bg-selected",
          )}
          aria-label={i === 0 ? t("timeline.from") : t("timeline.to")}
          aria-valuetext={textAt(edge)}
        />
      ))}
    </Slider.Root>
  );
}
