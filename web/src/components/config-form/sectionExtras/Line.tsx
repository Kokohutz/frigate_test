import type { ReactNode } from "react";
import type { IconType } from "react-icons";

/** A link within a line. */
export const LINE_LINK =
  "rounded-sm text-primary underline underline-offset-4 outline-none focus-visible:ring-2 focus-visible:ring-selected";

type LineProps = { icon: IconType; children: ReactNode };

/** One thing to know about a setting, in a list of them. */
export function Line({ icon: Icon, children }: LineProps) {
  return (
    <li className="flex items-start gap-3">
      <Icon
        className="mt-0.5 size-4 shrink-0 text-muted-foreground"
        aria-hidden
      />
      <div className="min-w-0 flex-1 text-pretty">{children}</div>
    </li>
  );
}
