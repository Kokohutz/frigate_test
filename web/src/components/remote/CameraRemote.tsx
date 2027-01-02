import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { IconType } from "react-icons";
import {
  LuBookmark,
  LuChevronDown,
  LuChevronLeft,
  LuChevronRight,
  LuChevronUp,
  LuFocus,
  LuMic,
  LuMinus,
  LuPlus,
  LuZoomIn,
} from "react-icons/lu";
import { TbViewfinder } from "react-icons/tb";
import useSWR from "swr";
import { usePtzCommand } from "@/api/ws";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import useKeyboardListener from "@/hooks/use-keyboard-listener";
import type { Say } from "@/hooks/use-say";
import { Talk } from "@/hooks/use-talk";
import { cn } from "@/lib/utils";
import { CameraPtzInfo } from "@/types/ptz";
import HoldButton from "./HoldButton";
import SayButton from "./SayButton";
import TalkButton from "./TalkButton";

const PRESET_KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "9"];
/** A camera that was just set up needs a moment until it answers. */
const ASK_AGAIN = 2000;
const MAX_QUESTIONS = 5;

type CameraRemoteProps = {
  /** In a card on the picture, or as wide as everything else below it. */
  layout: "card" | "wide";
  camera: string;
  /** Whether it can be moved at all, which it has to tell itself then. */
  isMovable: boolean;
  /** Null if it has no speaker. */
  talk: Talk | null;
  say: Say;
  canTalk: boolean;
  /** Null if there's nothing to set up for talking. */
  onSetUpTalk: (() => void) | null;
  /** Without it, only the keys work. */
  isOpen: boolean;
  disabled: boolean;
  clickOverlay: boolean;
  setClickOverlay: React.Dispatch<React.SetStateAction<boolean>>;
};

/** Moves a camera and talks through it, with buttons and with keys. */
export default function CameraRemote({
  layout,
  camera,
  isMovable,
  talk,
  say,
  canTalk,
  onSetUpTalk,
  isOpen,
  disabled,
  clickOverlay,
  setClickOverlay,
}: CameraRemoteProps) {
  const { t } = useTranslation(["views/live"]);
  const { data: ptz, mutate } = useSWR<CameraPtzInfo>(
    isMovable && !disabled ? `${camera}/ptz/info` : null,
  );
  const [questions, setQuestions] = useState(0);
  const isUnknown = ptz !== undefined && !ptz.features;

  useEffect(() => {
    if (isUnknown && questions < MAX_QUESTIONS) {
      const timer = window.setTimeout(() => {
        setQuestions(questions + 1);
        void mutate();
      }, ASK_AGAIN);
      return () => window.clearTimeout(timer);
    }
  }, [isUnknown, questions, mutate]);

  const { send } = usePtzCommand(camera);
  const stop = useCallback(() => send("STOP"), [send]);
  const features = ptz?.features ?? [];
  const presets = ptz?.presets ?? [];
  const canClick = features.includes("pt-r-fov");

  useMoveKeys({ send, presets, isActive: isMovable && !disabled });

  if (!isOpen || (!talk && features.length === 0)) {
    return null;
  }

  const hold = (command: string, label: string, Icon: IconType) => (
    <MoveButton
      Icon={Icon}
      label={label}
      disabled={disabled}
      onPress={() => send(command)}
      onRelease={stop}
    />
  );

  return (
    <div
      className={cn(
        "flex select-none items-center gap-3",
        layout === "card"
          ? "max-w-full rounded-2xl bg-background/85 p-3 shadow-lg backdrop-blur-sm"
          : "flex-wrap justify-center py-1",
      )}
      role="group"
      aria-label={t("remote.label")}
      data-testid="camera-remote"
    >
      {features.includes("pt") && (
        <div className="grid shrink-0 grid-cols-3 rounded-full bg-secondary p-1">
          <span className="col-start-2">
            {hold("MOVE_UP", t("ptz.move.up.label"), LuChevronUp)}
          </span>
          <span className="col-start-1 row-start-2">
            {hold("MOVE_LEFT", t("ptz.move.left.label"), LuChevronLeft)}
          </span>
          <span className="col-start-2 row-start-2 size-11">
            {canClick && (
              <ClickToMove
                hasZoom={features.includes("zoom-r")}
                isOn={clickOverlay}
                disabled={disabled}
                onClick={() => setClickOverlay(!clickOverlay)}
              />
            )}
          </span>
          <span className="col-start-3 row-start-2">
            {hold("MOVE_RIGHT", t("ptz.move.right.label"), LuChevronRight)}
          </span>
          <span className="col-start-2 row-start-3">
            {hold("MOVE_DOWN", t("ptz.move.down.label"), LuChevronDown)}
          </span>
        </div>
      )}
      {features.includes("zoom") && (
        <Rocker Icon={LuZoomIn} name={t("remote.zoom")}>
          {hold("ZOOM_IN", t("ptz.zoom.in.label"), LuPlus)}
          {hold("ZOOM_OUT", t("ptz.zoom.out.label"), LuMinus)}
        </Rocker>
      )}
      {features.includes("focus") && (
        <Rocker Icon={LuFocus} name={t("remote.focus")}>
          {hold("FOCUS_IN", t("ptz.focus.in.label"), LuPlus)}
          {hold("FOCUS_OUT", t("ptz.focus.out.label"), LuMinus)}
        </Rocker>
      )}
      {(presets.length > 0 || talk || onSetUpTalk) && (
        <div
          className={cn(
            "flex min-w-0 flex-col justify-center gap-2",
            layout === "wide" && "min-w-44 flex-1",
          )}
        >
          {presets.length > 0 && (
            <DropdownMenu>
              <DropdownMenuTrigger
                className="flex h-11 items-center justify-center gap-2 rounded-full bg-secondary px-4 text-sm text-primary outline-none transition-colors duration-150 hover:bg-secondary-highlight focus-visible:ring-2 focus-visible:ring-selected disabled:opacity-50"
                aria-label={t("ptz.presets")}
                disabled={disabled}
              >
                <LuBookmark className="size-4" />
                {t("remote.places")}
              </DropdownMenuTrigger>
              <DropdownMenuContent
                className="scrollbar-container max-h-[40dvh] overflow-y-auto"
                onCloseAutoFocus={(event) => event.preventDefault()}
              >
                {presets.map((preset, index) => (
                  <DropdownMenuItem
                    key={preset}
                    className="flex cursor-pointer justify-between gap-4"
                    aria-label={preset}
                    onSelect={() => send(`preset_${preset}`)}
                  >
                    {preset}
                    {index < PRESET_KEYS.length && (
                      <Key className="hidden md:inline">
                        {PRESET_KEYS[index]}
                      </Key>
                    )}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          )}
          {talk && (
            <div className="flex gap-2">
              <TalkButton
                className="min-w-0 flex-1"
                talk={talk}
                disabled={disabled || !canTalk}
              />
              <SayButton say={say} disabled={disabled || !canTalk} />
            </div>
          )}
          {!talk && onSetUpTalk && (
            <button
              type="button"
              className="flex h-11 items-center justify-center gap-2 whitespace-nowrap rounded-full bg-secondary px-4 text-sm text-primary outline-none transition-colors duration-150 hover:bg-secondary-highlight focus-visible:ring-2 focus-visible:ring-selected"
              onClick={onSetUpTalk}
            >
              <LuMic className="size-4" />
              {t("remote.talk.setUp")}
            </button>
          )}
          {talk && layout === "card" && (
            <p className="hidden text-center text-xs text-muted-foreground lg:block">
              {t("remote.talk.keyHint")} <Key>T</Key>
            </p>
          )}
        </div>
      )}
    </div>
  );
}

type MoveKeysOptions = {
  send: (command: string) => void;
  presets: string[];
  isActive: boolean;
};

const MOVE_KEYS: Record<string, string> = {
  ArrowLeft: "MOVE_LEFT",
  ArrowRight: "MOVE_RIGHT",
  ArrowUp: "MOVE_UP",
  ArrowDown: "MOVE_DOWN",
};

function useMoveKeys({ send, presets, isActive }: MoveKeysOptions) {
  const [isMoving, setIsMoving] = useState(false);

  // without a window, nobody tells that the key was let go
  useEffect(() => {
    if (isMoving) {
      const stop = () => {
        send("STOP");
        setIsMoving(false);
      };
      window.addEventListener("blur", stop);
      return () => window.removeEventListener("blur", stop);
    }
  }, [isMoving, send]);

  useKeyboardListener(
    [...Object.keys(MOVE_KEYS), "+", "-", ...PRESET_KEYS],
    (key, { down, repeat, shift }) => {
      if (!isActive || !key) {
        return false;
      }

      const place = PRESET_KEYS.indexOf(key);

      if (place >= 0) {
        if (down && !repeat && place < presets.length) {
          send(`preset_${presets[place]}`);
        }

        return true;
      }

      if (repeat) {
        return true;
      }

      if (!down) {
        send("STOP");
        setIsMoving(false);
        return true;
      }

      const lens = `${shift ? "FOCUS" : "ZOOM"}_${key === "+" ? "IN" : "OUT"}`;
      send(MOVE_KEYS[key] ?? lens);
      setIsMoving(true);
      return true;
    },
  );
}

type MoveButtonProps = {
  Icon: IconType;
  label: string;
  disabled: boolean;
  onPress: () => void;
  onRelease: () => void;
};

function MoveButton({ Icon, label, ...props }: MoveButtonProps) {
  return (
    <HoldButton
      className="flex size-11 items-center justify-center rounded-full text-primary transition-colors duration-150 hover:bg-secondary-highlight active:bg-selected active:text-white"
      aria-label={label}
      title={label}
      {...props}
    >
      <Icon className="size-6" />
    </HoldButton>
  );
}

type RockerProps = { Icon: IconType; name: string; children: React.ReactNode };

/** Two buttons, one for more of something and one for less. */
function Rocker({ Icon, name, children }: RockerProps) {
  const [more, less] = children as [React.ReactNode, React.ReactNode];

  return (
    <div
      className="flex shrink-0 flex-col items-center justify-between self-stretch rounded-full bg-secondary p-1"
      role="group"
      aria-label={name}
    >
      {more}
      <Icon className="my-1 size-4 text-muted-foreground" />
      {less}
    </div>
  );
}

type ClickToMoveProps = {
  hasZoom: boolean;
  isOn: boolean;
  disabled: boolean;
  onClick: () => void;
};

function ClickToMove({ hasZoom, isOn, disabled, onClick }: ClickToMoveProps) {
  const { t } = useTranslation(["views/live"]);

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          className={cn(
            "flex size-11 items-center justify-center rounded-full outline-none transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-selected disabled:opacity-50",
            isOn
              ? "bg-selected text-white"
              : "text-primary hover:bg-secondary-highlight",
          )}
          aria-label={t("ptz.move.clickMove.label")}
          aria-pressed={isOn}
          disabled={disabled}
          onClick={onClick}
        >
          <TbViewfinder className="size-5" />
        </button>
      </TooltipTrigger>
      <TooltipContent>
        {isOn
          ? t("ptz.move.clickMove.disable")
          : hasZoom
            ? t("ptz.move.clickMove.enableWithZoom")
            : t("ptz.move.clickMove.enable")}
      </TooltipContent>
    </Tooltip>
  );
}

function Key({ className, children }: React.ComponentProps<"kbd">) {
  return (
    <kbd
      className={cn(
        "rounded border border-secondary-highlight bg-secondary px-1.5 py-0.5 font-sans text-xs text-primary-variant",
        className,
      )}
    >
      {children}
    </kbd>
  );
}
