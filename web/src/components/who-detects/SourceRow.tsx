import type { PointerEvent, ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { IconType } from "react-icons";
import {
  LuArrowDown,
  LuArrowUp,
  LuCheck,
  LuCloud,
  LuGripVertical,
  LuMonitorSmartphone,
  LuServer,
  LuTriangleAlert,
} from "react-icons/lu";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import type { Source } from "@/lib/who-detects/plan";
import { cn } from "@/lib/utils";

const ICONS: Record<Source, IconType> = {
  device: LuMonitorSmartphone,
  modal: LuCloud,
  server: LuServer,
};

export type RowState = "off" | "untested" | "running" | "good" | "poor" | "bad";

type SourceRowProps = {
  source: Source;
  about: string;
  state: RowState;
  /** What came out of the test, or how far it is. */
  result: ReactNode;
  isFirst: boolean;
  isLast: boolean;
  isHeld: boolean;
  /** How far it's from its place while it's dragged, or makes room. */
  offset: number;
  handle: {
    onPointerDown: (event: PointerEvent<HTMLElement>) => void;
    onPointerMove: (event: PointerEvent<HTMLElement>) => void;
    onPointerUp: () => void;
    onPointerCancel: () => void;
  };
  onMove: (by: -1 | 1) => void;
  children: ReactNode;
};

/** Somebody who can find objects, with a handle to drag them to another place. */
export default function SourceRow({
  source,
  about,
  state,
  result,
  isFirst,
  isLast,
  isHeld,
  offset,
  handle,
  onMove,
  children,
}: SourceRowProps) {
  const { t } = useTranslation(["views/whoDetects"]);
  const name = t(`source.${source}`);
  const Icon = ICONS[source];

  return (
    <li
      data-source={source}
      style={{ transform: offset ? `translateY(${offset}px)` : undefined }}
      className={cn(
        "relative flex gap-1 rounded-lg border border-secondary-highlight bg-background py-3 pr-3",
        // whoever makes room glides, and what's dragged sticks to the pointer
        isHeld
          ? "z-20 border-selected shadow-lg"
          : "transition-transform duration-200 motion-reduce:transition-none",
      )}
    >
      <span
        aria-hidden
        {...handle}
        className={cn(
          "-my-3 flex w-11 shrink-0 touch-none select-none items-center justify-center rounded-l-lg text-muted-foreground transition-colors hover:text-primary",
          isHeld ? "cursor-grabbing text-primary" : "cursor-grab",
        )}
      >
        <LuGripVertical className="size-5" />
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <div className="flex items-center gap-3">
          <Icon
            aria-hidden
            className={cn(
              "size-5 shrink-0",
              state === "off" && "text-muted-foreground",
            )}
          />
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-0.5">
            <h4 className="font-medium">{name}</h4>
            <State state={state} />
          </div>
          <div className="-mr-1 -mt-1.5 flex shrink-0">
            {([-1, 1] as const).map((by) => (
              <Button
                key={by}
                variant="ghost"
                className="size-10 p-0"
                aria-label={t(by < 0 ? "action.up" : "action.down", { name })}
                disabled={by < 0 ? isFirst : isLast}
                onClick={() => onMove(by)}
              >
                {by < 0 ? (
                  <LuArrowUp className="size-4" />
                ) : (
                  <LuArrowDown className="size-4" />
                )}
              </Button>
            ))}
          </div>
        </div>
        <p className="-mt-2 text-pretty text-sm text-muted-foreground sm:pl-8">
          {about}
        </p>
        <div
          role="status"
          className="flex flex-col gap-1 text-pretty text-sm empty:hidden sm:pl-8"
        >
          {result}
        </div>
        <div className="flex flex-wrap gap-2 empty:hidden sm:pl-8">
          {children}
        </div>
      </div>
    </li>
  );
}

function State({ state }: { state: RowState }) {
  const { t } = useTranslation(["views/whoDetects"]);

  return (
    <span
      className={cn(
        "flex items-center gap-1 text-sm",
        state === "off" || state === "untested"
          ? "text-muted-foreground"
          : "text-primary",
      )}
    >
      {state === "running" && <ActivityIndicator size={14} />}
      {state === "good" && (
        <LuCheck aria-hidden className="size-4 text-success" />
      )}
      {(state === "bad" || state === "poor") && (
        <LuTriangleAlert
          aria-hidden
          className={cn(
            "size-4",
            state === "bad" ? "text-danger" : "text-orange-500",
          )}
        />
      )}
      {t(`state.${state}`)}
    </span>
  );
}
