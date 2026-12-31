import type { ReactNode } from "react";

type PickBarProps = {
  /** How many are picked, or what to do. */
  text: string;
  /** What can be done with them. */
  children: ReactNode;
};

/** Stays at the bottom while somebody picks pictures. */
export default function PickBar({ text, children }: PickBarProps) {
  return (
    <div className="sticky bottom-0 z-20 -mx-2 flex shrink-0 flex-wrap items-center gap-2 border-t border-secondary-highlight bg-background px-2 py-2 md:mx-0">
      <span className="min-w-0 flex-1 basis-40 text-sm" aria-live="polite">
        {text}
      </span>
      {children}
    </div>
  );
}
