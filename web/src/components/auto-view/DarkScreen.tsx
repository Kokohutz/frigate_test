import { ReactNode } from "react";
import { useClockText } from "@/hooks/use-clock-text";
import { useWallClock } from "@/hooks/use-wall-clock";
import { cn } from "@/lib/utils";

const MINUTE = 60_000;

type DarkScreenProps = {
  isShown: boolean;
  /** What to tell below the time. */
  children: ReactNode;
};

/** A dim clock in front of the pictures, while nothing happens there. */
export default function DarkScreen({ isShown, children }: DarkScreenProps) {
  const time = useWallClock(MINUTE);
  const text = useClockText(time);
  const minute = Math.floor(time / MINUTE);

  return (
    <div
      className={cn(
        "absolute inset-0 z-30 flex items-center justify-center bg-black transition-[opacity,visibility] duration-700",
        // it's there until it has faded, so a touch wakes the screen and nothing else
        !isShown && "invisible opacity-0",
      )}
      data-testid="auto-view-dark"
    >
      <div
        className="flex max-w-full flex-col items-center gap-3 px-6 text-center text-neutral-500 transition-transform duration-1000"
        // some screens keep a trace of what never moves
        style={{
          transform: `translate(${Math.sin(minute * 0.7) * 6}%, ${Math.cos(minute * 0.43) * 40}%)`,
        }}
      >
        <time className="text-[min(20vw,10rem)] font-light tabular-nums leading-none">
          {text}
        </time>
        <div className="text-base md:text-lg">{children}</div>
      </div>
    </div>
  );
}
