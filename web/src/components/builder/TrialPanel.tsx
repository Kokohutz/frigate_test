import { useTranslation } from "react-i18next";
import { LuCheck, LuTriangleAlert } from "react-icons/lu";
import type { DraftState } from "@/hooks/use-builder";
import type { BlockKind } from "@/lib/builder/blocks";
import { cn } from "@/lib/utils";
import BlockIcon from "./BlockIcon";

export type TrialPanelProps = {
  kind: BlockKind;
  title: string;
  state: DraftState;
  share: number;
  text: string;
  className?: string;
};

/** At the picture: how the block that was just put there is doing. */
export default function TrialPanel({
  kind,
  title,
  state,
  share,
  text,
  className,
}: TrialPanelProps) {
  const { t } = useTranslation(["views/builder"]);
  const isRunning = state === "building" || state === "testing";

  return (
    // the card next to it tells the same to screen readers
    <div
      aria-hidden
      className={cn(
        "flex flex-col gap-1.5 rounded-lg px-3 py-2 text-sm text-white duration-200 animate-in fade-in motion-reduce:animate-none",
        className,
      )}
    >
      <p className="flex items-center gap-2 font-medium">
        <BlockIcon kind={kind} className="size-4" />
        <span className="min-w-0 flex-1 truncate">{title}</span>
        <span
          className={cn(
            "flex shrink-0 items-center gap-1",
            state === "good" && "text-green-400",
            state === "bad" && "text-red-300",
          )}
        >
          {state === "good" && <LuCheck className="size-4" />}
          {state === "bad" && <LuTriangleAlert className="size-4" />}
          {t(`state.${state}`)}
        </span>
      </p>
      <span className="h-1.5 overflow-hidden rounded-full bg-white/20">
        <span
          className={cn(
            "block h-full rounded-full transition-[width] duration-300",
            state === "good"
              ? "bg-green-400"
              : state === "bad"
                ? "bg-red-400"
                : "bg-selected",
          )}
          style={{ width: `${isRunning ? Math.max(6, share * 100) : 100}%` }}
        />
      </span>
      <p className="line-clamp-3 text-pretty text-white/90">{text}</p>
    </div>
  );
}
