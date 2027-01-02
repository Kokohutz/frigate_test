import { cn } from "@/lib/utils";

/** What a plate says, in letters that are easy to tell apart. */
export default function PlateText({
  children,
  className,
}: {
  children: string;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "font-mono font-semibold uppercase tracking-wider",
        className,
      )}
    >
      {children}
    </span>
  );
}
