import { type ReactNode, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  LuChevronLeft,
  LuChevronRight,
  LuHistory,
  LuImage,
  LuPlay,
} from "react-icons/lu";
import { Link } from "react-router-dom";
import { baseUrl } from "@/api/baseUrl";
import { CameraNameLabel } from "@/components/camera/FriendlyNameLabel";
import GuessQuestion from "@/components/names/GuessQuestion";
import NameForm from "@/components/names/NameForm";
import HlsVideoPlayer from "@/components/player/HlsVideoPlayer";
import { Button } from "@/components/ui/button";
import { useGuess } from "@/hooks/use-recognition";
import type { Sighting } from "@/hooks/use-sightings";
import { useTimeText } from "@/hooks/use-time-text";
import { kindOf } from "@/lib/paths/kinds";
import { REVIEW_PADDING } from "@/types/review";
import { cn } from "@/lib/utils";
import { RECORDING_REVIEW_LINK_PARAM } from "@/utils/recordingReviewUrl";

type SightingDetailsProps = {
  sighting: Sighting;
  /** Who it is, empty if nobody knows yet. */
  name: string;
  title: ReactNode;
  /** Whether somebody may change who it is. */
  canName: boolean;
  /** Whether typing goes into the field for the name right away. */
  hasFocus: boolean;
  /** Whether the picture has room next to everything else. */
  isWide: boolean;
  onName: (name: string) => Promise<boolean>;
  /** The name is right that they got by themselves. */
  onConfirm: () => Promise<boolean>;
  /** Show them with this picture from now on. */
  onUsePicture: () => Promise<boolean>;
  /** Show the one before or after it, null if there's none. */
  onPrevious: (() => void) | null;
  onNext: (() => void) | null;
  /** What else there is to say about it, above the name. */
  children?: ReactNode;
};

/** One picture of somebody, large enough to tell who it is. */
export default function SightingDetails({
  sighting,
  name,
  title,
  canName,
  hasFocus,
  isWide,
  onName,
  onConfirm,
  onUsePicture,
  onPrevious,
  onNext,
  children,
}: SightingDetailsProps) {
  const { t, i18n } = useTranslation(["views/people", "components/names"]);
  const timeText = useTimeText();
  const { id, label, camera, start_time, has_clip, has_snapshot, score } =
    sighting;
  const isPerson = kindOf(label) === "people";
  const isByItself = !!name && typeof score === "number" && score < 1;
  const guess = useGuess(canName && !name && isPerson ? id : null);
  const [isBusy, setIsBusy] = useState(false);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isWrong, setIsWrong] = useState(false);

  const wait = async (saving: Promise<boolean>) => {
    setIsBusy(true);
    await saving;
    setIsBusy(false);
  };

  // the buttons come and go, and the focus with them, so it's for the whole page
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const { target, key, altKey, ctrlKey, metaKey, shiftKey } = event;
      const step =
        key === "ArrowLeft" ? onPrevious : key === "ArrowRight" ? onNext : null;

      // in a word, they move the cursor, and in a video, the time
      if (
        step &&
        !(altKey || ctrlKey || metaKey || shiftKey) &&
        !(target instanceof HTMLInputElement && target.value) &&
        !(target instanceof HTMLVideoElement)
      ) {
        event.preventDefault();
        step();
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onPrevious, onNext]);

  return (
    <div
      className={cn("flex", isWide ? "items-start gap-6" : "flex-col gap-3")}
    >
      <div
        className={cn(
          "relative aspect-square overflow-hidden rounded-lg bg-secondary",
          isWide
            ? "sticky top-0 w-[min(24rem,60dvh)] shrink-0"
            : "mx-auto w-full max-w-[36dvh] md:max-w-none",
        )}
      >
        {isPlaying ? (
          <SightingVideo sighting={sighting} />
        ) : (
          <SightingPicture id={id} hasSnapshot={has_snapshot} />
        )}
        {!isPlaying && has_clip && (
          <PictureButton
            className="bottom-2 left-1/2 -translate-x-1/2"
            label={t("sighting.play")}
            onClick={() => setIsPlaying(true)}
          >
            <LuPlay className="ml-0.5 size-5 fill-current" />
          </PictureButton>
        )}
        {isPlaying && (
          <PictureButton
            className="right-2 top-2"
            label={t("sighting.stop")}
            onClick={() => setIsPlaying(false)}
          >
            <LuImage className="size-5" />
          </PictureButton>
        )}
        {!isPlaying && onPrevious && (
          <PictureButton
            className="left-2 top-1/2 -translate-y-1/2"
            label={t("sighting.previous")}
            onClick={onPrevious}
          >
            <LuChevronLeft className="size-5" />
          </PictureButton>
        )}
        {!isPlaying && onNext && (
          <PictureButton
            className="right-2 top-1/2 -translate-y-1/2"
            label={t("sighting.next")}
            onClick={onNext}
          >
            <LuChevronRight className="size-5" />
          </PictureButton>
        )}
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-3">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            {title}
            <p className="text-sm tabular-nums text-muted-foreground">
              {t("time.day", {
                day: timeText(start_time, "day"),
                time: timeText(start_time, "second"),
              })}
              <CameraNameLabel
                className="block truncate font-normal leading-normal smart-capitalize"
                camera={camera}
              />
            </p>
          </div>
          <Button asChild size="sm" className="shrink-0 gap-2">
            <Link
              to={`/review?${RECORDING_REVIEW_LINK_PARAM}=${camera}_${Math.floor(start_time)}`}
            >
              <LuHistory className="size-4" />
              {t("sighting.history")}
            </Link>
          </Button>
        </div>
        {children}
        {isByItself && !isWrong && (
          <p className="text-pretty text-sm">
            {t("sighting.byItself", {
              certainty: score.toLocaleString(i18n.language, {
                style: "percent",
              }),
            })}
          </p>
        )}
        {guess && (
          <GuessQuestion
            id={id}
            guess={guess}
            isBusy={isBusy}
            onYes={() => void wait(onName(guess.name))}
          />
        )}
        {canName && (!name || isWrong) && (
          <NameForm
            label={label}
            name={name}
            isBusy={isBusy}
            hasFocus={hasFocus || isWrong}
            onSave={(name) => void wait(onName(name))}
          />
        )}
        {canName && name && (
          <div className="flex flex-wrap gap-2">
            {isWrong ? (
              <Button
                className="-mx-2 h-10 px-2 text-danger"
                size="sm"
                variant="ghost"
                disabled={isBusy}
                onClick={() => void wait(onName(""))}
              >
                {t("remove", { ns: "components/names" })}
              </Button>
            ) : (
              <>
                {isByItself && (
                  <Button
                    size="sm"
                    variant="select"
                    disabled={isBusy}
                    onClick={() => void wait(onConfirm())}
                  >
                    {t("sighting.right")}
                  </Button>
                )}
                <Button
                  size="sm"
                  disabled={isBusy}
                  onClick={() => setIsWrong(true)}
                >
                  {t(
                    isPerson ? "sighting.wrong.person" : "sighting.wrong.other",
                  )}
                </Button>
                <Button
                  size="sm"
                  disabled={isBusy}
                  onClick={() => void wait(onUsePicture())}
                >
                  {t("sighting.usePicture")}
                </Button>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

type PictureButtonProps = {
  /** Where it is on the picture. */
  className: string;
  label: string;
  onClick: () => void;
  children: ReactNode;
};

function PictureButton({
  className,
  label,
  onClick,
  children,
}: PictureButtonProps) {
  return (
    <button
      type="button"
      className={cn(
        "absolute z-10 flex size-11 items-center justify-center rounded-full bg-black/60 text-white outline-none transition-colors duration-150 hover:bg-black/80 focus-visible:ring-2 focus-visible:ring-white",
        className,
      )}
      aria-label={label}
      title={label}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

/** The small picture is there at once, and the sharp one comes on top of it. */
function SightingPicture({
  id,
  hasSnapshot,
}: {
  id: string;
  hasSnapshot: boolean;
}) {
  const [isSharp, setIsSharp] = useState(false);

  return (
    <>
      <img
        className="absolute inset-0 size-full object-cover"
        src={`${baseUrl}api/events/${id}/thumbnail.webp`}
        alt=""
      />
      {hasSnapshot && (
        <img
          className={cn(
            "absolute inset-0 size-full object-cover transition-opacity duration-200",
            !isSharp && "opacity-0",
          )}
          src={`${baseUrl}api/events/${id}/snapshot.jpg?crop=1&bbox=0&timestamp=0&quality=90`}
          alt=""
          onLoad={() => setIsSharp(true)}
        />
      )}
    </>
  );
}

function SightingVideo({
  sighting: { camera, start_time, end_time },
}: {
  sighting: Sighting;
}) {
  const video = useRef<HTMLVideoElement | null>(null);
  const [source] = useState(() => {
    const start = start_time - REVIEW_PADDING;
    const end = (end_time ?? Date.now() / 1000) + REVIEW_PADDING;
    return {
      playlist: `${baseUrl}vod/${camera}/start/${start}/end/${end}/index.m3u8`,
    };
  });

  return (
    <div className="absolute inset-0 flex items-center bg-black">
      <div className="relative aspect-video w-full">
        <HlsVideoPlayer
          videoRef={video}
          currentSource={source}
          hotKeys={false}
          visible
          frigateControls={false}
          fullscreen={false}
          supportsFullscreen={false}
        />
      </div>
    </div>
  );
}
