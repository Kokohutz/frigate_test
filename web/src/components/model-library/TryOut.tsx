import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { LuImageUp } from "react-icons/lu";
import { baseUrl } from "@/api/baseUrl";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { Button } from "@/components/ui/button";
import { Slider } from "@/components/ui/slider";
import {
  type LibraryTrial,
  type TrialProblem,
  type TrialSource,
} from "@/hooks/use-library-trial";
import { useResizeObserver } from "@/hooks/resize-observer";
import type { LibraryFinding } from "@/lib/model-library/decode";
import { cn } from "@/lib/utils";
import FileDrop from "./FileDrop";

type TryOutProps = {
  cameras: string[];
  cameraText: (camera: string) => string;
  source: TrialSource | null;
  onSource: (source: TrialSource) => void;
  trial: LibraryTrial | null;
  problem: TrialProblem | null;
  onRetry: () => void;
  minScore: number;
  onMinScore: (minScore: number) => void;
  /** What something is called, by its number. */
  nameOf: (number: number) => string;
  /** Whether that's something to look for. */
  isWanted: (number: number) => boolean;
};

/** What's less sure than wanted by up to this much gets mentioned. */
const NEARLY = 0.2;
const TAG_HEIGHT = 24;
const MAX_TAG_WIDTH = 192;

type Tag = { text: string; isInside: boolean; isAtRight: boolean };
type Mark = { finding: LibraryFinding; isWanted: boolean };

/** Shows what a model finds right now, and how that changes with the slider. */
export default function TryOut({
  cameras,
  cameraText,
  source,
  onSource,
  trial,
  problem,
  onRetry,
  minScore,
  onMinScore,
  nameOf,
  isWanted,
}: TryOutProps) {
  const { t, i18n } = useTranslation(["views/modelLibrary"]);
  const picture = useRef<HTMLDivElement>(null);
  const [size] = useResizeObserver(picture);
  const [aspect, setAspect] = useState(16 / 9);
  const camera = source && "camera" in source ? source.camera : null;
  const sourceText = camera ? cameraText(camera) : t("setup.ownPicture");
  const sure = trial?.findings.filter(({ score }) => score >= minScore) ?? [];
  const nearly =
    trial?.findings.filter(
      ({ score }) => score < minScore && score >= minScore - NEARLY,
    ).length ?? 0;
  const percent = (score: number) =>
    score.toLocaleString(i18n.language, {
      style: "percent",
      maximumFractionDigits: 0,
    });

  const marks = placeTags(
    sure.map((finding) => ({
      finding,
      isWanted: isWanted(finding.number),
      text: `${nameOf(finding.number)} ${percent(finding.score)}`,
    })),
    size,
  );

  const tell = () => {
    if (!trial) {
      return null;
    }

    const facts = {
      time: Math.round(trial.runTime).toLocaleString(i18n.language),
      device: t(`setup.device.${trial.device}`),
    };
    return sure.length
      ? t("setup.found", { count: sure.length, ...facts })
      : t("setup.foundNothing", facts);
  };

  return (
    <section className="flex min-w-0 flex-col gap-3">
      <h4 className="font-medium">{t("setup.try")}</h4>
      <FileDrop
        accept="image/*"
        className="flex flex-col gap-3"
        onFile={(file) => onSource({ file })}
      >
        {(choose, isOver) => (
          <>
            <div
              role="group"
              aria-label={t("setup.source")}
              className="scrollbar-container -mx-0.5 flex gap-2 overflow-x-auto p-0.5"
            >
              <SourceTab
                text={t("setup.ownPicture")}
                isOn={!!source && "file" in source}
                onChoose={choose}
              />
              {cameras.map((name) => (
                <SourceTab
                  key={name}
                  text={cameraText(name)}
                  picture={`${baseUrl}api/${name}/latest.webp?height=72`}
                  isOn={camera === name}
                  onChoose={() => onSource({ camera: name })}
                />
              ))}
            </div>
            <div
              ref={picture}
              className={cn(
                "relative overflow-hidden rounded-lg bg-secondary outline outline-2 -outline-offset-2 transition-[outline-color] duration-150",
                isOver ? "outline-selected" : "outline-transparent",
                trial ? "self-center" : "aspect-video",
              )}

              // a picture in upright format would else fill several screens
              style={{ width: trial ? `min(100%, ${aspect * 60}vh)` : "100%" }}
            >
              {trial && (
                <img
                  src={trial.picture}
                  alt={t("setup.pictureOf", { source: sourceText })}
                  className="block w-full"
                  onLoad={({ currentTarget: image }) =>
                    setAspect(image.naturalWidth / image.naturalHeight)
                  }
                />
              )}
              {marks.map(({ finding, isWanted, tag }, index) => {
                const [left, top, right, bottom] = finding.box;

                return (
                  <span
                    key={index}
                    aria-hidden
                    data-finding={finding.number}
                    className={cn(
                      "absolute rounded border-2",
                      isWanted
                        ? "border-selected shadow-[0_0_0_1px_rgba(0,0,0,0.6)]"
                        : "border-dashed border-white/80",
                    )}
                    style={{
                      left: `${left * 100}%`,
                      top: `${top * 100}%`,
                      width: `${(right - left) * 100}%`,
                      height: `${(bottom - top) * 100}%`,
                    }}
                  >
                    {tag && (
                      <span
                        className={cn(
                          // above the boxes that come later
                          "absolute z-10 max-w-48 truncate whitespace-nowrap rounded bg-black/75 px-1.5 py-0.5 text-xs font-medium tabular-nums text-white",
                          tag.isInside ? "top-0.5" : "bottom-full mb-0.5",
                          tag.isAtRight ? "right-0" : "left-0",
                        )}
                      >
                        {tag.text}
                      </span>
                    )}
                  </span>
                );
              })}
              {!trial && !problem && (
                <p
                  role="status"
                  className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-4 text-center text-sm text-muted-foreground"
                >
                  <ActivityIndicator size={24} />
                  <span className="max-w-64 text-pretty">
                    {t("setup.loading")}
                  </span>
                </p>
              )}
              {!trial && problem && (
                <div
                  role="alert"
                  className="absolute inset-0 flex flex-col items-center justify-center gap-3 overflow-y-auto p-4 text-center text-sm"
                >
                  <p className="max-w-sm text-pretty">
                    {t(
                      problem.kind === "unfit"
                        ? "setup.unfit"
                        : camera
                          ? "setup.noPicture"
                          : "setup.badPicture",
                    )}
                  </p>
                  {problem.kind === "unfit" && (
                    <>
                      <p className="line-clamp-2 max-w-sm break-words text-muted-foreground">
                        {problem.message}
                      </p>
                      <Button onClick={onRetry}>{t("retry")}</Button>
                    </>
                  )}
                </div>
              )}
            </div>
            <p className="text-pretty text-sm text-muted-foreground">
              {trial && (
                <span data-testid="trial-result" className="text-primary">
                  {tell()}{" "}
                  {nearly > 0 && t("setup.nearly", { count: nearly })}{" "}
                </span>
              )}
              {t("setup.ownPictureHint")}
            </p>
          </>
        )}
      </FileDrop>
      <div className="flex flex-col gap-3 pt-1">
        <div className="flex items-baseline justify-between gap-4">
          <span id="library-sure" className="text-sm font-medium">
            {t("setup.sure")}
          </span>
          <output className="text-sm tabular-nums">{percent(minScore)}</output>
        </div>
        <Slider
          aria-labelledby="library-sure"
          min={10}
          max={95}
          step={5}
          value={[Math.round(minScore * 100)]}
          onValueChange={([value]) => onMinScore(value / 100)}
        />
        <p className="text-pretty text-sm text-muted-foreground">
          {t("setup.sureHint")}
        </p>
      </div>
    </section>
  );
}

/** Name the things in a picture, except where that would cover another name. */
function placeTags(
  marks: (Mark & { text: string })[],
  { width, height }: { width: number; height: number },
): (Mark & { tag: Tag | null })[] {
  const taken: { left: number; top: number; width: number }[] = [];

  return marks
    .sort(
      (a, b) =>
        Number(b.isWanted) - Number(a.isWanted) ||
        b.finding.score - a.finding.score,
    )
    .map(({ text, ...mark }) => {
      const [left, top, right] = mark.finding.box;
      const tagWidth = Math.min(MAX_TAG_WIDTH, 16 + text.length * 7);
      const isInside = top * height < TAG_HEIGHT;
      const isAtRight = left * width + tagWidth > width;
      const place = {
        left: isAtRight ? right * width - tagWidth : left * width,
        top: top * height - (isInside ? 0 : TAG_HEIGHT),
        width: tagWidth,
      };
      const isFree = taken.every(
        (other) =>
          place.left >= other.left + other.width ||
          other.left >= place.left + place.width ||
          Math.abs(place.top - other.top) >= TAG_HEIGHT,
      );

      if (isFree) {
        taken.push(place);
      }

      return { ...mark, tag: isFree ? { text, isInside, isAtRight } : null };
    });
}

type SourceTabProps = {
  text: string;
  /** Null for the user's own picture. */
  picture?: string;
  isOn: boolean;
  onChoose: () => void;
};

function SourceTab({ text, picture, isOn, onChoose }: SourceTabProps) {
  return (
    <button
      type="button"
      aria-pressed={isOn}
      onClick={onChoose}
      className={cn(
        "flex min-h-12 shrink-0 items-center gap-2.5 rounded-lg border-2 bg-secondary p-1 pr-3 text-sm font-medium transition-colors duration-150",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-selected",
        isOn
          ? "border-selected"
          : "border-transparent hover:border-secondary-highlight",
      )}
    >
      {picture ? (
        <img
          alt=""
          loading="lazy"
          src={picture}
          className="h-9 w-14 rounded object-cover"
        />
      ) : (
        <LuImageUp aria-hidden className="ml-2 size-4" />
      )}
      <span className="max-w-40 truncate">{text}</span>
    </button>
  );
}
