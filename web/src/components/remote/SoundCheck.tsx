import { useTranslation } from "react-i18next";
import { LuVolume2 } from "react-icons/lu";
import { Button } from "@/components/ui/button";
import { ALMOST_SILENT, useSoundCheck } from "@/hooks/use-sound-check";
import { cn } from "@/lib/utils";

/** The quietest that the meter shows, in decibels. The loudest possible is 0. */
const LOWEST = -80;

type SoundCheckProps = {
  camera: string;
  /** Whether the live view plays the sound of this camera. */
  isHeard: boolean;
};

/** Shows how loud a camera is, for somebody who can't tell whether it has sound. */
export default function SoundCheck({ camera, isHeard }: SoundCheckProps) {
  const { t } = useTranslation(["components/camera"]);
  const { isListening, level, loudest, verdict, start } = useSoundCheck(camera);

  return (
    <section
      className="flex flex-col gap-3 text-sm"
      aria-label={t("sound.title")}
    >
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <div className="min-w-40 flex-1">
          <h3 className="font-medium text-primary">{t("sound.title")}</h3>
          <p className="text-pretty text-xs text-muted-foreground">
            {isListening && level === null
              ? t("sound.connecting")
              : isListening
                ? t("sound.speak")
                : t("sound.description")}
          </p>
        </div>
        <Button size="sm" disabled={isListening} onClick={() => void start()}>
          <LuVolume2 className="mr-2 size-4" />
          {verdict ? t("sound.again") : t("sound.start")}
        </Button>
      </div>
      {(isListening || loudest !== null) && (
        <Meter level={isListening ? level : null} loudest={loudest} />
      )}
      <p
        className="text-pretty text-primary-variant empty:hidden"
        role="status"
        data-testid="sound-verdict"
      >
        {verdict && t(`sound.verdict.${verdict}`)}
        {verdict === "sound" && !isHeard && ` ${t("sound.notInLive")}`}
      </p>
    </section>
  );
}

type MeterProps = { level: number | null; loudest: number | null };

function Meter({ level, loudest }: MeterProps) {
  const { t } = useTranslation(["components/camera"]);
  const part = (value: number | null) =>
    Math.min(1, Math.max(0, ((value ?? LOWEST) - LOWEST) / -LOWEST));

  return (
    <div
      className="relative h-3 overflow-hidden rounded-full bg-secondary"
      role="meter"
      aria-label={t("sound.level")}
      aria-valuemin={LOWEST}
      aria-valuemax={0}
      aria-valuenow={level ?? loudest ?? LOWEST}
      aria-valuetext={t("sound.decibels", {
        value: Math.round(level ?? loudest ?? LOWEST),
      })}
    >
      <span
        className={cn(
          "absolute inset-0 origin-left rounded-full transition-transform duration-100 ease-out motion-reduce:transition-none",
          (level ?? LOWEST) > ALMOST_SILENT
            ? "bg-selected"
            : "bg-muted-foreground",
        )}
        style={{ transform: `scaleX(${part(level).toFixed(3)})` }}
      />
      {loudest !== null && (
        <span
          className="absolute inset-y-0 w-0.5 bg-primary"
          style={{ left: `calc(${(part(loudest) * 100).toFixed(1)}% - 2px)` }}
          title={t("sound.loudest")}
        />
      )}
    </div>
  );
}
