import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { LuMic } from "react-icons/lu";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Talk } from "@/hooks/use-talk";
import { cn } from "@/lib/utils";
import HoldButton from "./HoldButton";

type TalkButtonProps = {
  className?: string;
  talk: Talk;
  disabled: boolean;
};

/** Hold it to talk, like with a walkie-talkie, or tap it to keep talking. */
export default function TalkButton({
  className,
  talk,
  disabled,
}: TalkButtonProps) {
  const { t } = useTranslation(["views/live"]);
  const { status, isHeld, sound, press, release, stop } = talk;

  return (
    <HoldButton
      className={cn(
        "relative flex h-12 items-center justify-center gap-2 overflow-hidden whitespace-nowrap rounded-full px-5 text-sm font-medium transition-colors duration-150",
        status === "off"
          ? "bg-secondary text-primary hover:bg-secondary-highlight"
          : "bg-selected text-white",
        className,
      )}
      aria-label={t("remote.talk.label")}
      aria-pressed={status !== "off"}
      disabled={disabled}
      onPress={press}
      onRelease={release}
      onCancel={stop}
    >
      {status === "on" && sound && <Loudness sound={sound} />}
      <span className="relative flex items-center gap-2">
        {status === "connecting" ? (
          <ActivityIndicator size={20} />
        ) : (
          <LuMic className="size-5" />
        )}
        <span aria-live="polite">
          {status === "off"
            ? t("remote.talk.hold")
            : status === "connecting"
              ? t("remote.talk.connecting")
              : isHeld
                ? t("remote.talk.speak")
                : t("remote.talk.stop")}
        </span>
      </span>
    </HoldButton>
  );
}

/** Shows that the microphone hears something, by filling the button from the left. */
function Loudness({ sound }: { sound: MediaStream }) {
  const bar = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const context = new AudioContext();
    const analyser = context.createAnalyser();
    analyser.fftSize = 512;
    context.createMediaStreamSource(sound).connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    let level = 0;
    let frame = 0;

    const draw = () => {
      analyser.getFloatTimeDomainData(samples);
      const power = samples.reduce((sum, x) => sum + x * x, 0) / samples.length;
      // from -50 to -10 dB, which is a whisper up to a shout
      const loud = (10 * Math.log10(power + 1e-9) + 50) / 40;
      level = Math.max(Math.min(1, Math.max(0, loud)), level * 0.9);

      if (bar.current) {
        bar.current.style.transform = `scaleX(${level.toFixed(3)})`;
      }

      frame = requestAnimationFrame(draw);
    };

    draw();
    return () => {
      cancelAnimationFrame(frame);
      void context.close();
    };
  }, [sound]);

  return (
    <span
      ref={bar}
      className="absolute inset-0 origin-left scale-x-0 bg-black/20"
      data-testid="loudness"
    />
  );
}
