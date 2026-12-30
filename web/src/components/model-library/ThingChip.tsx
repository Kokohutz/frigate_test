import { LuCheck } from "react-icons/lu";
import { cn } from "@/lib/utils";

type ThingChipProps = {
  text: string;
  isOn: boolean;
  onToggle: () => void;
};

/** One of several that can be chosen. */
export default function ThingChip({ text, isOn, onToggle }: ThingChipProps) {
  return (
    <button
      type="button"
      aria-pressed={isOn}
      onClick={onToggle}
      className={cn(
        "flex min-h-10 max-w-full items-center gap-1.5 rounded-md border px-3 py-1.5 text-left text-sm transition-colors duration-150",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected",
        isOn
          ? "border-selected bg-selected/15 text-primary"
          : "border-secondary-highlight text-primary-variant hover:bg-secondary",
      )}
    >
      {isOn && <LuCheck aria-hidden className="size-4 shrink-0" />}
      <span className="min-w-0 break-words">{text}</span>
    </button>
  );
}
