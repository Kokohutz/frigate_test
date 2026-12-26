import type { ReactNode } from "react";
import { FaTriangleExclamation } from "react-icons/fa6";
import { LuInfo } from "react-icons/lu";

type HintProps = {
  /** Whether something should be done about it. */
  isWarning?: boolean;
  children: ReactNode;
};

/** A line that says what to know about the things around it. */
export default function Hint({ isWarning = false, children }: HintProps) {
  return (
    <p className="flex items-start gap-2 text-sm">
      {isWarning ? (
        <FaTriangleExclamation
          aria-hidden
          className="mt-0.5 size-4 shrink-0 text-yellow-500"
        />
      ) : (
        <LuInfo
          aria-hidden
          className="mt-0.5 size-4 shrink-0 text-muted-foreground"
        />
      )}
      <span className="text-pretty">{children}</span>
    </p>
  );
}
