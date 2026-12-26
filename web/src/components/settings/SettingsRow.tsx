import type { ReactNode } from "react";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";

type SettingsRowProps = {
  id?: string;
  label: ReactNode;
  desc?: ReactNode;
  children: ReactNode;
  className?: string;
  stack?: boolean;
};

/**
 * Label and help text on the left, control on the right. Rows with wide
 * controls (selects, time inputs) pass `stack` so they wrap under the label on
 * phones; switches stay on the right like the rest of Settings.
 */
export default function SettingsRow({
  id,
  label,
  desc,
  children,
  className,
  stack = false,
}: SettingsRowProps) {
  return (
    <div
      className={cn(
        "flex gap-4",
        stack
          ? "flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-6"
          : "items-start justify-between sm:items-center sm:gap-6",
        className,
      )}
    >
      <div className="min-w-0 space-y-1">
        <Label htmlFor={id} className="text-sm font-medium">
          {label}
        </Label>
        {desc && (
          <p className="break-words text-sm text-muted-foreground">{desc}</p>
        )}
      </div>
      <div className="flex shrink-0 items-center gap-2">{children}</div>
    </div>
  );
}
